"""
POST /transcribe/url: transcribe the audio or video a public URL delivers (spec 0029).

The URL may carry a credential in its query (signed links). It goes to the worker through
Redis (shared/media_url.py) and is left out of the database, the logs, the message of the
queue and every answer, the refusals of the request's own body included.
"""

import logging
import re
from datetime import datetime
from typing import List, Optional
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException  # FastAPI's is a subclass, and a bad body raises this one

from api import routes as job_routes
from api import transcribe_url_jobs as url_jobs
from api.deps import LocationError
from api.existing_location import only_existing_for_scoped_key
from api.iam_deps import require
from api.projects_api import (
    FOLDER_FORM_DESCRIPTION, FOLDER_ID_FORM_DESCRIPTION, PROJECT_FORM_DESCRIPTION, PROJECT_ID_FORM_DESCRIPTION,
    LocationFields, existing_job_location, prepare_upload_location, resolve_upload_location,
)
from api.tag_routes import parse_tags_or_422
from api.transcription_options import admission
from shared.config import get_settings
from shared.database import get_db
from shared.error_catalog import render
from shared.i18n import api_error
from shared.job_source import source_available
from shared.media_url import drop_media_url, save_media_url
from shared.models import User
from shared.redis_client import get_redis_client
from shared.schemas import JobCreatedResponse
from shared.user_lock import user_lock
from shared.utils import sanitize_upload_filename

logger = logging.getLogger(__name__)

DOWNLOAD_TASK = "workers.media_download.download_media"
MAX_MEDIA_URL_LENGTH = 2048
MAX_NAME_LENGTH = 1000  # jobs.name

_CODES = {
    400: ["USER_INACTIVE", "VALIDATION_ERROR"],
    401: ["NOT_AUTHENTICATED"],
    403: ["SERVICE_TIER_NOT_ALLOWED", "API_KEY_SCOPE_DENIED"],
    404: ["PROJECT_NOT_FOUND", "FOLDER_NOT_FOUND"],
    422: ["INVALID_MEDIA_URL", "INVALID_OUTPUT_FORMAT", "INVALID_TAGS", "PROJECT_REQUIRED", "PROJECT_ARCHIVED",
          "PROJECT_LIMIT", "FOLDER_LIMIT", "INVALID_LOCATION", "AUDIO_LANGUAGE_INVALID",
          "INVALID_TRANSCRIPTION_OPTIONS", "INVALID_CALLBACK_URL", "SERVICE_TIER_INVALID"],
    429: ["REQUEST_RATE_LIMITED"],
    503: ["TRANSCRIPTION_DISABLED", "DIARIZATION_NOT_READY", "QUEUE_UNAVAILABLE", "DATABASE_UNAVAILABLE"],
}
RESPONSES = {status: {"description": '`{"detail": {"code", "message"}}`. `code`: ' + ", ".join(f"`{c}`" for c in codes)}
             for status, codes in _CODES.items()}
RESPONSES[422]["description"] += '. Corpo inválido: `{"detail": [...], "code": "VALIDATION_ERROR"}`'


_CODE_OF_TEXT = {400: "VALIDATION_ERROR", 503: "DATABASE_UNAVAILABLE"}


def _without_content(error: dict) -> dict:
    """`input` is the value refused, and for a missing or unknown field near the whole body. Its name stays."""
    loc = [part if isinstance(part, int) or re.fullmatch(r"\w{1,64}", part) else "?" for part in error["loc"]]
    return {"type": error["type"], "loc": loc, "msg": error["msg"]}


class _CodedRoute(APIRoute):
    """Every refusal of this route has a `code`, and none repeats the URL"""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def coded(request: Request):
            try:
                return await handler(request)
            except LocationError as exc:
                exc.detail = {"code": exc.error_code, "message": exc.message}  # a 404 is plain text elsewhere
                raise
            except HTTPException as exc:
                # Plain text elsewhere: a body that cannot be decoded, a project that could not be created
                if isinstance(exc.detail, str) and exc.status_code in _CODE_OF_TEXT:
                    exc.detail = {"code": _CODE_OF_TEXT[exc.status_code], "message": exc.detail}
                raise
            except RequestValidationError as exc:
                raise RequestValidationError([_without_content(error) for error in exc.errors()]) from None

        return coded


router = APIRouter(route_class=_CodedRoute, tags=["Conversion"])
_HALF_CHARACTER = re.compile("[\ud800-\udfff]")


class TranscribeUrlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(..., description=(
        f"URL http(s) pública do arquivo de áudio ou vídeo, até {MAX_MEDIA_URL_LENGTH} caracteres. Tem de entregar o "
        "próprio arquivo, não uma página com player. A query e o fragmento não são gravados no job; o resto da URL "
        "é, inclusive um token que esteja no caminho"))
    name: Optional[str] = Field(None, max_length=MAX_NAME_LENGTH,
                                description="Nome de identificação (padrão: nome do arquivo na URL)")
    tags: Optional[List[str]] = Field(None, description="Tags do job. Viram minúsculas")
    language: Optional[str] = Field(None, description="Código do idioma (ex.: 'pt'). Omitido: detecta")
    include_timestamps: bool = Field(True, description="Incluir marcadores de tempo na transcrição")
    include_word_timestamps: bool = Field(False, description="Incluir o tempo de cada palavra")
    output_format: str = Field("markdown", description="Formato padrão do resultado: markdown, vtt, srt, txt ou json")
    purge_source: bool = Field(False, description="Apagar o arquivo baixado quando a transcrição terminar")
    callback_url: Optional[str] = Field(None, description=(
        "URL https que recebe um POST assinado quando o job termina, só com metadados. Hosts locais, redes privadas e "
        "credenciais na URL são recusados. Um pedido repetido com outra URL cria outro job. "
        "Detalhes: docs/features/webhooks.md"))
    diarize: Optional[bool] = Field(None, description="Identificar falantes; omitido usa o padrão do servidor")
    min_speakers: Optional[int] = Field(None, ge=1, le=20)
    max_speakers: Optional[int] = Field(None, ge=1, le=20)
    service_tier: Optional[str] = Field("auto", description=(
        "Nível de serviço: `auto` (padrão: o da API key, senão `standard`), `standard`, `priority` ou `flex`. "
        "`priority` exige permissão (403 `SERVICE_TIER_NOT_ALLOWED`). A resposta diz o aplicado"))
    project: Optional[str] = Field(None, description=PROJECT_FORM_DESCRIPTION)
    project_id: Optional[str] = Field(None, description=PROJECT_ID_FORM_DESCRIPTION)
    folder: Optional[str] = Field(None, description=FOLDER_FORM_DESCRIPTION)
    folder_id: Optional[str] = Field(None, description=FOLDER_ID_FORM_DESCRIPTION)

    @field_validator("*", mode="before")
    @classmethod
    def _is_text(cls, value):
        """JSON can carry half of an emoji, which no answer and no column can"""
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, str) and _HALF_CHARACTER.search(item):
                raise ValueError("invalid character")
        return value


def _checked_media_url(value: str) -> str:
    """The URL without the spaces around it. Whether its host is public is the worker's to check."""
    url = value.strip()
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises for one that is not a number
        valid = (parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc
                 and len(url) <= MAX_MEDIA_URL_LENGTH and url.isprintable() and " " not in url)
    except ValueError:
        valid = False
    if not valid:
        raise api_error(422, "INVALID_MEDIA_URL", max=MAX_MEDIA_URL_LENGTH)
    return url


def _filename_of(url: str) -> str:
    """The last part of the path, or the host: never the query"""
    parts = urlsplit(url)
    return sanitize_upload_filename(unquote(parts.path.rstrip("/").rpartition("/")[2]) or parts.hostname)


def _publish(job_id: str, options: dict) -> None:
    from workers.celery_app import celery_app

    celery_app.send_task(DOWNLOAD_TASK, kwargs={"job_id": job_id, "options": options},
                         queue=get_settings().media_queue)


def _hand_over(db: Session, redis_client, job_id: str, wanted: url_jobs.Wanted, options: dict) -> None:
    """To the worker, or the job fails with the 503. The row is committed: nothing here can undo it."""
    stored = False
    try:
        # First, so that a Redis that does not answer is waited for once
        stored = save_media_url(redis_client, job_id, wanted.url)
        if not stored:
            raise ConnectionError("the URL could not be stored")
        # What is read before the worker's first update; the database has the job either way
        redis_client.set_job_status(job_id=job_id, job_type="main", status="queued", progress=0, name=wanted.name)
        redis_client.set_job_owner(job_id, wanted.user_id)
        redis_client.add_job_to_user(wanted.user_id, job_id)
        redis_client.set_job_output_format(job_id, wanted.output_format)
        _publish(job_id, options)
    except Exception as e:  # noqa: BLE001 - Redis or the queue, whatever the client raises
        logger.error(f"Transcription job {job_id} could not be queued: {type(e).__name__}")
        error = render("QUEUE_UNAVAILABLE", lang="en")
        try:
            if not url_jobs.fail_unpublished(db, job_id, error):
                return  # a worker had the job: it may still need the URL, which expires by itself
            if stored:
                drop_media_url(redis_client, job_id)
                redis_client.set_job_status(job_id=job_id, job_type="main", status="failed", progress=0, error=error)
        except Exception as failure:  # noqa: BLE001 - the monitor fails a pending job nothing runs
            logger.error(f"Transcription job {job_id} was left pending: {type(failure).__name__}")
        raise api_error(503, "QUEUE_UNAVAILABLE") from None


@router.post("/transcribe/url", response_model=JobCreatedResponse, summary="Transcrever áudio ou vídeo de uma URL",
             responses=RESPONSES)
def transcribe_media_url(
    body: TranscribeUrlRequest,
    request: Request,
    current_user: User = Depends(require("audio.transcribe")),
    db: Session = Depends(get_db),
):
    """
    Transcrever o áudio ou vídeo que uma URL pública entrega.

    A resposta traz o `job_id` na hora; o servidor baixa o arquivo depois. Acompanhe em
    `GET /jobs/{job_id}` e leia o texto em `GET /jobs/{job_id}/result`, como num job do
    `POST /transcribe`. Um arquivo que não pôde ser baixado, que passa do limite de tamanho
    ou que não é áudio nem vídeo faz o job terminar `failed`, com o motivo em `error`.

    ## URL
    Tem de entregar o arquivo de mídia. Páginas com player (YouTube, Drive, Dropbox) não
    funcionam, nem endereços que não são públicos. Uma URL assinada é aceita: a query não é
    gravada com o job nem aparece nas respostas.

    ## Pedido repetido
    O mesmo pedido (URL, projeto e opções) devolve o job que já existe, sem mudá-lo, com
    `duplicate: true`, enquanto ele não termina ou se foi criado há menos de 10 minutos. `name`,
    pasta e `service_tier` não contam: valem os do job que já existe. Um job que falhou ou foi
    cancelado não conta: o reenvio cria outro.

    ## Erros
    Toda recusa traz um `code`. Um campo desconhecido responde 422.
    """
    settings, user_id = get_settings(), current_user.id
    if not settings.enable_audio_transcription:
        raise api_error(503, "TRANSCRIPTION_DISABLED")

    # Every refusal comes before `resolve_upload_location`, which may create the project
    url = _checked_media_url(body.url)
    tags = parse_tags_or_422(body.tags)
    callback_url = job_routes._checked_callback_url(body.callback_url)
    output_format = (body.output_format or "markdown").lower()
    if output_format not in job_routes.TRANSCRIPT_OUTPUT_FORMATS:
        raise api_error(422, "INVALID_OUTPUT_FORMAT", output_format=output_format,
                        allowed=", ".join(job_routes.TRANSCRIPT_OUTPUT_FORMATS))
    tier = job_routes._service_tier(request, current_user, db, body.service_tier)
    options, profile, profile_hash = admission(
        settings, known_media=True,
        base_options={"language": body.language, "include_timestamps": body.include_timestamps,
                      "include_word_timestamps": body.include_word_timestamps, "output_format": output_format,
                      "media_kind": "audio", "is_audio": True, "purge_source": body.purge_source},
        diarize=body.diarize, min_speakers=body.min_speakers, max_speakers=body.max_speakers)
    fields = LocationFields(project=body.project, project_id=body.project_id, folder=body.folder,
                            folder_id=body.folder_id)
    plan = only_existing_for_scoped_key(db, request, prepare_upload_location(db, current_user, request, fields))
    location = resolve_upload_location(db, current_user, plan, request.url.path)

    filename = _filename_of(url)
    wanted = url_jobs.Wanted(
        user_id=user_id, project_id=location.project_id, folder_id=location.folder_id, url=url,
        name=body.name or filename, filename=filename, include_timestamps=body.include_timestamps,
        profile=profile, profile_hash=profile_hash, output_format=output_format, tags=tags,
        callback_url=callback_url, purge_source=body.purge_source, service_tier=tier.applied)
    job_id, created_at = str(uuid4()), datetime.utcnow()
    try:
        with user_lock(db, url_jobs.OPERATION, user_id) as session:
            repeated = url_jobs.find_repeated(session, wanted)
            if repeated is not None:
                return JobCreatedResponse(
                    job_id=repeated.id, status="queued", created_at=repeated.created_at, duplicate=True,
                    message=render("DUPLICATE_MEDIA_URL", job_id=repeated.id),
                    source_available=source_available(repeated),
                    **existing_job_location(session, repeated, location), **job_routes._tier_fields(tier, repeated))
            url_jobs.create(session, job_id, wanted, created_at)
    except SQLAlchemyError as e:  # UserLockUnavailable too
        logger.error(f"Transcription job of a URL could not be created: {type(e).__name__}")
        raise api_error(503, "DATABASE_UNAVAILABLE") from None

    _hand_over(db, get_redis_client(), job_id, wanted, options)
    logger.info(f"Transcription job {job_id} created from a URL")
    return JobCreatedResponse(
        job_id=job_id, status="queued", created_at=created_at, message=render("TRANSCRIPTION_JOB_QUEUED"),
        project=location.project_info(), folder=location.folder_info(), **job_routes._tier_fields(tier))
