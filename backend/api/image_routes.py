"""
Endpoints de visão (Florence-2): descrição de imagem e OCR com regiões.

## Por que síncrono, se todo o resto do sistema é assíncrono

O contrato pedido é "manda a imagem, recebe a descrição": um `job_id` e dois
polls seriam outro produto. Mas o modelo **não** roda neste processo. A API
continua fazendo o que faz em todas as outras rotas — validar, persistir e
enfileirar — e apenas *espera* o resultado com um prazo:

  - o modelo no processo da API bloquearia o event loop por segundos, seria
    multiplicado por `api_workers`, e tornaria o torch uma dependência dura da
    API exatamente quando o empacotamento está tornando o torch opcional;
  - a espera **não** usa `AsyncResult.get()`, que é um poll bloqueante do
    Kombu: o laço abaixo usa `ready()` (um GET no Redis) com
    `await asyncio.sleep`, deixando o event loop livre;
  - as tasks vão para uma fila dedicada (`settings.vision_queue`), servida por
    um worker de concorrência 1. Na fila compartilhada, uma requisição de 60s
    ficaria atrás de conversões de PDF de vários minutos e daria 504 por
    motivos que não têm nada a ver com visão.

## Com uma rota de visão: o backlog

`/images/describe` e `/images/ocr` entram no backlog da rota `vision`
(`job_dispatches`, subject_type `job`), como `/transcribe`: o dispatcher coloca
cada pedido num engine pela rota, com as checagens de orçamento, e o worker de
visão local reivindica a reserva. A rota espera pelo job (status e resultado no
Redis) em vez do `AsyncResult`, com o mesmo prazo e o mesmo 504. Sem rota, nada
muda. `wait=false` devolve 202 com o `job_id` na hora. `/images/analyze` continua
colocado na hora (`place_now`).

## O 504 não perde trabalho

Antes de despachar, a rota cria um job de verdade (Redis + MySQL, dono
incluído) do mesmo jeito que `/transcribe`. `vision_task_timeout_seconds`
(120s) é o dobro de `vision_request_timeout_seconds` (60s) de propósito: a task
sobrevive à requisição, então o 504 carrega `job_id`, `poll_url` e
`result_url`, e o chamador cai no contrato de polling que todas as outras
operações já usam. A task **não** é revogada no timeout.

## Autorização

Nada aqui é anônimo. Toda rota de criação declara `require("images.analyze")` (spec 0014;
`POST /images/{job_id}/cancel` declara `authorized(Job, "jobs.cancel")`, só o dono),
que autentica por `get_current_active_user` — Bearer JWT ou `X-API-Key`, como
`/upload` e `/transcribe` — e libera todo usuário ativo (criar no próprio espaço). As rotas não são endereçadas por `job_id`, então nada de
`api/deps.py` se aplica — a posse é *escrita* aqui, antes do despacho, o que é
o que faz `/jobs/{job_id}` e `/jobs/{job_id}/result` funcionarem depois sem
nenhum caso especial.
"""

import asyncio
import base64
import logging
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session

from shared.iam.remote import can_use_remote
from api.iam_deps import authorized, require
from shared.config import get_settings
from shared.error_catalog import render
from shared.database import SessionLocal, get_db
from shared.engines import dispatch as engine_dispatch
from shared.models import Job, JobStatus as DBJobStatus, User
from shared.redis_client import VISION_HEARTBEAT_TTL_SECONDS, get_redis_client
from shared.schemas import (
    IMAGE_ANALYZE_PURGE_SOURCE_DESCRIPTION,
    IMAGE_PURGE_SOURCE_DESCRIPTION,
    ImageAnalyzeRequest,
    ImageFullAnalyzeRequest,
    ImageFullAnalyzeResponse,
    ImageFullQueuedResponse,
    ImageFullOptions,
    ImageAnalyzeOptions,
    ImageAnalyzeResponse,
    JobCreatedResponse,
    DEFAULT_VISION_CAPTION_TASK,
    VISION_CAPTION_TASKS,
    IMAGE_OUTPUT_FORMAT_DESCRIPTION,
    IMAGE_OUTPUT_FORMAT_IDEMPOTENCY,
    IMAGE_WAIT_DESCRIPTION,
    ImageDescribeRequest,
    ImageDescribeResponse,
    ImageOutputFormat,
    ImageOcrRequest,
    ImageOcrResponse,
    OcrLine,
    VisionCapabilitiesResponse,
    VisionModelInfo,
)
from shared.vision_capabilities import VisionTask
from shared import service_tiers
from starlette.responses import JSONResponse, Response
from shared import vision_markdown
from shared.tags import set_job_tags
from shared.utils import calculate_file_checksum
from api.tag_routes import TAGS_FORM_DESCRIPTION, parse_tags_or_422 as _parse_tags
from api.projects_api import (
    LocationError,
    LocationFields,
    UploadLocation,
    UploadPlan,
    prepare_upload_location,
    resolve_upload_location,
    upload_location_form,
)
# As regras de entrada de imagem (decode, limite de tamanho, magic bytes) moram
# em `workers/vision/image_input.py` e em lugar nenhum mais. Importar daqui é de
# graça: aquele módulo puxa apenas base64/re e os erros tipados de visão — nada
# de torch, transformers ou PIL (garantido por `test_vision_import_safety.py`).
from workers.vision.errors import VisionError
from workers.vision.image_input import (
    decode_base64_image,
    discard_image_handoff,
    ensure_within_size_limit,
    extension_for_mime,
    image_handoff_dir,
    sniff_image_mime,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/images", tags=["Vision"])
settings = get_settings()


# Uma flag só cobre `/images/describe` e `/images/ocr`: é um modelo atrás de um
# carregador, e duas flags permitiriam um estado que não existe.
# Idade máxima aceitável do heartbeat do worker de visão. Vem do mesmo lugar em
# que a chave e o TTL são definidos (`shared/redis_client.py`), para que leitor e
# escritor não possam discordar sobre o que ainda é "recente".
HEARTBEAT_MAX_AGE_SECONDS = VISION_HEARTBEAT_TTL_SECONDS



def no_vision_worker_reason() -> str:
    """`reason` of a capabilities answer with no worker heartbeat, in the request language."""
    return render("VISION_NO_WORKER", seconds=HEARTBEAT_MAX_AGE_SECONDS)

# Intervalo entre dois `ready()`. Cada iteração é um GET no Redis; 250ms é
# barato o suficiente para não aparecer no perfil e curto o suficiente para não
# somar latência perceptível ao final da inferência.
POLL_INTERVAL_SECONDS = 0.25

SUPPORTED_IMAGE_FORMATS = "PNG, JPEG, WEBP, BMP, GIF, TIFF"


def markdown_response(markdown: str) -> Response:
    """A successful result rendered as Markdown (`output_format=markdown`)."""
    return Response(content=markdown, status_code=200, media_type=vision_markdown.RESPONSE_MEDIA_TYPE)


def markdown_responses(description: str = "Sucesso") -> Dict[Any, Any]:
    """OpenAPI: the 200 of an image route is JSON (padrão) or Markdown (`output_format=markdown`)."""
    return {200: {"description": description + ". Com `output_format=markdown`, o mesmo resultado "
                  "como `text/markdown; charset=utf-8`.",
                  "content": {"text/markdown": {"schema": {"type": "string"},
                                                "example": "# Descrição da imagem\n\nA red car parked on a street.\n"}}}}


# ============================================
# Erros
# ============================================

def _error(
    status_code: int,
    error_code: str,
    job_id: Optional[str] = None,
    *,
    key: Optional[str] = None,
    text: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    **params: Any,
) -> HTTPException:
    """
    Todo corpo não-2xx daqui é `{"detail": {"error_code", "message", "job_id"}}`.

    O `error_code` existe para o cliente ramificar sem casar string de mensagem,
    e `job_id` é o que transforma um 504 em "continue pelo polling" em vez de
    "o trabalho evaporou".

    A mensagem vem do catálogo bilíngue, na língua da requisição: `key` (padrão:
    o próprio `error_code`) escolhe a entrada e `params` preenche os `{campos}`.
    `text` é uma mensagem já pronta (de um erro que a rota apenas repassa);
    `extra` são campos a mais do envelope (`poll_url`, `retry_after`, ...).
    """
    detail: Dict[str, Any] = {
        "error_code": error_code,
        "message": text if text is not None else render(key or error_code, **{"job_id": job_id, **params}),
        "job_id": job_id,
    }
    detail.update(extra or {})
    return HTTPException(status_code=status_code, detail=detail, headers=headers)


def parse_tags_or_422(raw) -> List[str]:
    """Tags in this module's envelope: 422 `{"error_code", "message", "job_id"}` with error_code INVALID_TAGS."""
    try:
        return _parse_tags(raw)
    except HTTPException as exc:
        raise _error(exc.status_code, exc.detail["code"], text=exc.detail["message"])


def _require_vision_enabled() -> None:
    if not settings.enable_image_description:
        raise _error(503, "VISION_DISABLED")


def resolve_service_tier(http_request: Optional[Request], user: User, db: Session, requested,
                         wait: bool) -> "service_tiers.Resolution":
    """
    The request's service tier (spec 0025), in this module's envelope: 422/403 with
    `error_code` SERVICE_TIER_*. Called before anything is written (job, image,
    project get-or-add), so a refused tier leaves nothing behind.
    """
    state = getattr(http_request, "state", None)
    try:
        return service_tiers.resolve(
            requested, api_key=getattr(state, "api_key", None), wait=wait is True,
            allowed=lambda: service_tiers.can_request_priority(db, user))
    except service_tiers.ServiceTierError as exc:
        raise _error(exc.status_code, exc.code) from None


def _tier_fields(tier: Optional["service_tiers.Resolution"]) -> Dict[str, Any]:
    """The response fields of a resolved tier (none when the caller resolved nothing)"""
    if tier is None:
        return {}
    return {"service_tier_requested": tier.requested, "service_tier": tier.applied}


def _location_step(fn, *args):
    """
    Run a project/folder step (api/projects_api.py) and put its failure in this
    module's error envelope, so `/images/*` answers `{"detail": {"error_code",
    "message", "job_id"}}` for a missing project too.
    """
    try:
        return fn(*args)
    except LocationError as exc:
        raise _error(exc.status_code, exc.error_code, text=exc.message)
    except HTTPException as exc:  # limits (422) and database errors (503) of get-or-add
        if isinstance(exc.detail, dict):  # FOLDER_LIMIT / PROJECT_LIMIT
            raise _error(exc.status_code, exc.detail["code"], text=exc.detail["message"])
        code = "DATABASE_UNAVAILABLE" if exc.status_code == 503 else "INVALID_LOCATION"
        raise _error(exc.status_code, code, text=str(exc.detail))


def _plan_location(db: Session, user: User, http_request: Request, fields: LocationFields) -> UploadPlan:
    """Parse and plan the location before touching the image (nothing is written on 422/404)."""
    return _location_step(prepare_upload_location, db, user, http_request, fields)


# ============================================
# Validação da imagem
# ============================================

def _as_http_error(exc: VisionError) -> HTTPException:
    """
    Fronteira entre o erro tipado de visão e o envelope HTTP desta rota.

    Cada `VisionError` já carrega o seu `error_code` e o seu `http_status`; aqui
    eles só viram `HTTPException`. Nenhuma regra é reimplementada — é o que
    permite que `workers/vision/image_input.py` seja a única implementação de
    decode/tamanho/formato, usada igualmente pela rota JSON, pela multipart e
    por quem mais precisar validar bytes de imagem.
    """
    if exc.catalog_code:
        return _error(exc.http_status, exc.error_code, key=exc.catalog_code, **exc.params)
    return _error(exc.http_status, exc.error_code, text=str(exc))


def _decode_base64_image(payload: str) -> bytes:
    """Decode do corpo JSON. A regra é de `image_input`; aqui só o status HTTP.

    Tolera o prefixo `data:...;base64,` que todo `canvas.toDataURL()` produz e
    as quebras de linha que `base64 arquivo.png`, `base64.encodebytes()`,
    `openssl base64` e `Base64.getMimeEncoder()` inserem a cada 64/76 colunas.
    """
    try:
        return decode_base64_image(payload)
    except VisionError as exc:
        raise _as_http_error(exc)


def _validate_image_bytes(image_bytes: bytes) -> str:
    """
    Tamanho e formato, nesta ordem. Devolve o mime detectado.

    O limite é o de imagem (`vision_max_image_size_mb`, 10MB), nunca o de
    upload de documento (50MB): o custo aqui é de inferência, não de disco.
    """
    try:
        ensure_within_size_limit(image_bytes, settings.vision_max_image_size_mb)
        return sniff_image_mime(image_bytes)
    except VisionError as exc:
        raise _as_http_error(exc)


def _safe_filename(filename: Optional[str], mime: str) -> str:
    """
    Nome de arquivo seguro para o disco e para o MinIO.

    `filename` vem do chamador (campo JSON ou nome do multipart), então
    `Path(...).name` é obrigatório: sem ele, `../../etc/cron.d/x` viraria um
    caminho de escrita real dentro do worker.
    """
    candidate = Path(filename or "").name.strip() if filename else ""
    if not candidate or candidate in {".", ".."}:
        candidate = f"image{extension_for_mime(mime)}"
    return candidate[:200]


# ============================================
# Despacho para o worker de visão (seams de teste)
# ============================================

def _dispatch_vision_task(kind: str, **kwargs: Any):
    """
    Enfileira a task de visão e devolve o `AsyncResult`.

    Importa `workers.vision_tasks` aqui dentro, como `/transcribe` faz com
    `workers.tasks`: a imagem da API não precisa das dependências do worker, e
    a ausência delas tem que virar um 503 legível, não um ImportError no boot.
    O roteamento para `settings.vision_queue` vem de `task_routes` no
    `celery_app`, não daqui.
    """
    from workers.vision_tasks import describe_image_task, ocr_image_task, analyze_image_task

    task = {"describe": describe_image_task, "ocr": ocr_image_task, "analyze": analyze_image_task}[kind]
    return task.delay(**kwargs)


def _place_vision(job_id: str, current_user: User) -> "engine_dispatch.Placement":
    """
    A vision route's placement for this request (spec 0003, 4.14). Any failure to
    read or place reads as "today's path": routing never fails a request that
    would have run without it.
    """
    try:
        return engine_dispatch.place_now(
            feature="vision", subject_id=job_id, job_id=job_id, user_id=current_user.id,
            remote_use=lambda: can_use_remote(current_user, session_factory=SessionLocal),
            session_factory=SessionLocal,
        )
    except Exception as e:
        logger.warning(f"Vision placement for job {job_id} failed, using the vision queue: {type(e).__name__}: {e}")
        return engine_dispatch.Placement("today")


def _engine_celery():
    """The Celery app routed work is published with (by task name, see shared/engines/dispatch.py)"""
    from workers.celery_app import celery_app
    return celery_app


def _submit_vision(kind: str, kwargs: Dict[str, Any], current_user: User, media_bytes: int,
                   service_tier: Optional[str] = None):
    """
    Hand a describe/OCR request to the vision route's backlog (spec 0003, 4.3).

    Returns (outcome, async_result). Without an active vision route submit() calls
    today(): the exact dispatch the route always made, whose `AsyncResult` the
    request waits on. With one the item joins `job_dispatches` (or, dispatcher
    down, goes straight to the local workers with a reservation); the dispatcher
    places it with its budget checks, and the request waits on the job instead.
    """
    sent: Dict[str, Any] = {}

    def today():
        sent["result"] = _dispatch_vision_task(kind, **kwargs)

    payload = engine_dispatch.vision_payload(
        job_id=kwargs["job_id"], operation=kind, image_path=kwargs["image_path"], task=kwargs.get("task"),
        today_queue=settings.vision_queue)
    outcome = engine_dispatch.submit(
        feature="vision", job_id=kwargs["job_id"], user_id=current_user.id,
        remote_use=lambda: can_use_remote(current_user, session_factory=SessionLocal),
        payload=payload, today=today, celery=_engine_celery(), media_bytes=media_bytes,
        session_factory=SessionLocal, service_tier=service_tier,
    )
    return outcome, sent.get("result")


def _job_outcome(job_id: str) -> Optional[Any]:
    """
    A backlog item's answer, read from the job (Redis only: the wait must not hold a
    database connection). None while it is not settled, or when the cache cannot
    tell: the caller keeps waiting and ends in the usual 504 with `job_id`.

    The task writes the result before it marks the job completed, and a typed
    failure's `error_code`/`http_status` into the failed status, so both read here
    exactly as the task's return value reads on the direct path. A failure
    without a code (a crash, the backlog giving up) is a 500, like a task that raised.
    """
    try:
        redis_client = get_redis_client()
        status = redis_client.get_job_status(job_id) or {}
        state = status.get("status")
        if state == "completed":
            result = redis_client.get_job_result(job_id)
            return result if isinstance(result, dict) else None
    except Exception as e:
        logger.warning(f"Could not read vision job {job_id} from Redis: {type(e).__name__}")
        return None
    if state in ("failed", "cancelled"):
        if status.get("error_code"):
            return {"ok": False, "error_code": status["error_code"],
                    "http_status": status.get("http_status") or 500, "detail": status.get("error")}
        return RuntimeError(status.get("error") or state)
    return None


async def _wait_for_job(job_id: str, timeout_seconds: float) -> Optional[Any]:
    """`_wait_for_result` for a request that went through the backlog: same budget, same polling"""
    deadline = time.monotonic() + timeout_seconds
    while True:
        outcome = _job_outcome(job_id)
        if outcome is not None:
            return outcome
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


def _read_capabilities_heartbeat() -> Optional[Dict[str, Any]]:
    """
    Lê o último heartbeat do worker de visão. Nunca enfileira nada.

    Ver `workers/vision_tasks.publish_vision_heartbeat` para o porquê de ser um
    heartbeat e não uma sonda enfileirada. Aqui fica só a metade que fecha o
    modo de falha do heartbeat: **um registro velho não vale**. O TTL do Redis
    já apagaria a chave, mas a idade é reconferida com `published_at` para que a
    resposta não dependa de uma política de expiração escrita em outro processo.

    Devolve `None` para "nenhum worker de visão" — sem distinguir "nunca
    existiu" de "morreu": nenhum dos dois é evidência de que a visão funciona.
    """
    return _fresh(get_redis_client().get_vision_heartbeat())


def _read_faces_heartbeat() -> Optional[Dict[str, Any]]:
    """The latest faces worker (FACES_QUEUE) heartbeat, under the same age rule."""
    return _fresh(get_redis_client().get_faces_heartbeat())


def _fresh(payload) -> Optional[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return None

    published_at = payload.get("published_at")
    if not isinstance(published_at, (int, float)):
        logger.warning("Vision heartbeat has no usable published_at; treating it as stale")
        return None

    age = time.time() - float(published_at)
    if age > HEARTBEAT_MAX_AGE_SECONDS:
        logger.warning(
            f"Vision heartbeat is {age:.0f}s old (limit {HEARTBEAT_MAX_AGE_SECONDS}s); "
            f"treating the vision worker as absent."
        )
        return None

    return payload


async def _wait_for_result(async_result, timeout_seconds: float) -> Optional[Any]:
    """
    Espera o resultado sem bloquear o event loop.

    `ready()` é um GET rápido no backend de resultado; o `await asyncio.sleep`
    entre os polls é o que deixa a API continuar servindo `/health` e
    `/jobs/*`. Um `AsyncResult.get()` aqui bloquearia o loop inteiro, e um
    `run_in_threadpool` colocaria estas requisições disputando o pool de 40
    threads do anyio com todas as outras dependências bloqueantes.

    Devolve `None` quando o prazo estoura — o chamador decide o que isso
    significa (504 na inferência, degradação em capacidades).
    """
    deadline = time.monotonic() + timeout_seconds
    while not async_result.ready():
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
    return async_result.result


# ============================================
# Job (Redis + MySQL) e persistência da imagem
# ============================================

def _create_vision_job(
    job_id: str,
    filename: str,
    mime: str,
    image_bytes: bytes,
    checksum: str,
    current_user: User,
    db: Session,
    tags: Optional[List[str]] = None,
    location: Optional[UploadLocation] = None,
    configuration: Optional[dict] = None,
    purge_source: bool = False,
    output_format: str = "json",
    service_tier: Optional[str] = None,
) -> Job:
    """
    Cria o job antes do despacho, exatamente como `/transcribe`.

    É isto que faz o 504 ser recuperável e o que faz `api/deps.get_owned_job`
    autorizar o job depois sem nenhuma alteração: a posse está no MySQL (fonte
    da verdade) e no Redis (cache). `Job.source_type` é texto livre
    (`String(50)`), então "image" não precisa de migração.
    """
    created_at = datetime.utcnow()

    db_job = Job(
        id=job_id,
        user_id=current_user.id,
        filename=filename,
        name=filename,
        source_type="image",
        file_size_bytes=len(image_bytes),
        mime_type=mime,
        file_checksum=checksum,
        status=DBJobStatus.PENDING,
        job_type="MAIN",
        created_at=created_at,
        project_id=location.project_id if location else None,
        folder_id=location.folder_id if location else None,
        service_tier=service_tier,
    )
    try:
        db.add(db_job)
        if configuration is not None:
            from shared.job_configuration import save_configuration
            save_configuration(db, db_job, operation='image', options=configuration,
                               provider=settings.vision_provider, model=settings.vision_model_id)
        if purge_source:
            # Durable on the job (and in its requested configuration): the worker
            # writes the result without the image and the purge runs when it settles
            from shared.job_source import save_purge_option
            save_purge_option(db, db_job)
        # The default of GET /jobs/{id}/result (only `markdown` is written)
        from shared.job_source import save_output_format_option
        save_output_format_option(db, db_job, output_format)
        set_job_tags(db_job, tags or [])
        db.commit()
    except Exception as e:
        logger.error(f"Error creating image job in MySQL: {e}", exc_info=True)
        db.rollback()
        raise _error(503, "JOB_PERSISTENCE_UNAVAILABLE") from e

    # SQL owns both the job and its configuration. A cache outage must not lose
    # that durable request or prevent the worker from processing it.
    try:
        redis_client = get_redis_client()
        redis_client.set_job_status(
            job_id=job_id, job_type="main", status="queued", progress=0, name=filename,
        )
        redis_client.set_job_owner(job_id, current_user.id)
        redis_client.add_job_to_user(current_user.id, job_id)
    except Exception:
        logger.warning("Could not cache image job %s; SQL configuration is saved", job_id, exc_info=True)

    return db_job


def _mark_job_failed(job_id: str, db: Session, db_job: Optional[Job], error: str) -> None:
    try:
        get_redis_client().set_job_status(
            job_id=job_id,
            job_type="main",
            status="failed",
            progress=0,
            error=error,
        )
    except Exception as e:  # pragma: no cover - Redis indisponível
        logger.warning(f"Não foi possível marcar o job {job_id} como falho no Redis: {e}")

    if db_job is None:
        return
    try:
        db_job.status = DBJobStatus.FAILED
        db_job.error_message = error
        # Every caller already discarded the handoff, the only copy there was: the
        # job settled, and purge_source says nothing of the original remains
        from shared.job_source import purge_requested
        if purge_requested(db_job) and db_job.source_deleted_at is None:
            db_job.source_deleted_at = datetime.utcnow()
        db.commit()
    except Exception:
        db.rollback()


def _persist_image(job_id: str, filename: str, image_bytes: bytes, mime: str) -> Path:
    """
    Grava a imagem no disco compartilhado — e **em nenhum outro lugar**.

    Os bytes **não** viajam pelo broker: base64 nos kwargs da task colocaria
    ~13MB por requisição dentro de uma mensagem do Redis. O worker lê o
    caminho; o bind mount `./tmp:/tmp/ingestify` (presente no compose base e no
    de produção) é o que faz a passagem funcionar.

    ## Por que não há mais uma cópia no MinIO

    Esta rota gravava também `images/{job_id}/{filename}` no bucket de uploads,
    sob o rótulo de "retenção". Não era retenção — era vazamento:

      - **ninguém lê esse objeto.** O worker lê o disco; a resposta devolve os
        bytes inline em `image_base64`; `/jobs/{job_id}/result` devolve o JSON
        da inferência. Nenhuma rota, nenhuma task e nenhum admin baixam esse
        prefixo;
      - **nada aponta para ele.** Diferente de `/upload` e `/transcribe`, o
        caminho nunca era gravado em `Job.minio_upload_path`, então o objeto era
        irreferenciável: nem servível, nem varrível depois;
      - **ele não tinha fim.** Sem TTL e sem política de lifecycle no bucket, um
        laço autenticado enchia o object storage exatamente como enchia o disco
        — só que sem conserto possível, por falta de referência;
      - **ele custava latência.** Um PUT de até 10MB dentro do orçamento de 60s
        de uma requisição *síncrona*, no caminho quente, por resultado nenhum.

    O ciclo de vida certo para uma cópia sem leitor é não existir.
    """
    temp_dir = image_handoff_dir(settings.temp_storage_path, job_id)
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / filename
    temp_path.write_bytes(image_bytes)
    return temp_path


def _discard_image(job_id: str) -> None:
    """
    Apaga o handoff em disco **quando a task não vai rodar**.

    Só isso. Quando a task *foi* despachada, quem apaga é ela, no `finally` de
    `workers/vision_tasks._run`: a requisição pode ir embora com 504 enquanto a
    inferência continua (é o contrato desta rota), e apagar aqui puxaria o
    arquivo debaixo de uma task viva.
    """
    discard_image_handoff(settings.temp_storage_path, job_id)


# ============================================
# Leitura do resultado da task
# ============================================

def _model_info(payload: Dict[str, Any]) -> VisionModelInfo:
    """
    Qual modelo respondeu. O worker manda; a configuração é só o fallback para
    o caso de um worker mais antigo não mandar (não vale um 500).
    """
    raw = payload.get("model") or {}
    return VisionModelInfo(
        model_id=raw.get("model_id", settings.vision_model_id),
        revision=raw.get("revision", settings.vision_model_revision),
        device=raw.get("device", payload.get("device", "unknown")),
        dtype=raw.get("dtype", payload.get("dtype", "unknown")),
    )


def _unwrap_task_payload(payload: Any, job_id: str, required: tuple) -> Dict[str, Any]:
    """
    Traduz o resultado da task em payload de sucesso ou em HTTPException.

    As tasks **retornam** a falha (`{"ok": False, "error_code", "http_status",
    "detail"}`) em vez de levantar, porque uma exceção não sobrevive ao
    serializador JSON de resultado do Celery com o código intacto. Aqui esse
    dicionário vira o status e o código que o chamador vê — sem stack trace, e
    com a mensagem acionável que o worker escreveu.
    """
    if not isinstance(payload, dict):
        # `AsyncResult.result` de uma task que levantou é a própria exceção.
        logger.error(f"Vision task for job {job_id} failed: {payload!r}")
        raise _error(500, "VISION_INFERENCE_FAILED", job_id)

    if payload.get("ok") is False:
        # `detail` is what the vision worker wrote (English, like its logs).
        raise _error(
            int(payload.get("http_status", 503)),
            str(payload.get("error_code", "VISION_ERROR")),
            job_id,
            key="VISION_ERROR",
            text=str(payload["detail"]) if payload.get("detail") else None,
        )

    missing = [key for key in required if key not in payload]
    if missing:
        logger.error(
            f"Vision task for job {job_id} returned an unexpected payload "
            f"(missing {missing}): {sorted(payload)}"
        )
        raise _error(500, "VISION_INFERENCE_FAILED", job_id, key="VISION_RESULT_INCOMPLETE",
                     missing=", ".join(missing))

    return payload


# ============================================
# Caminho comum das quatro rotas de inferência
# ============================================

async def _run_vision(
    kind: str,
    image_bytes: bytes,
    filename: Optional[str],
    task: Optional[str],
    current_user: User,
    db: Session,
    tags: Optional[List[str]] = None,
    plan: Optional[UploadPlan] = None,
    path: str = "",
    options: Optional[dict] = None,
    wait: bool = True,
    purge_source: bool = False,
    output_format: str = "json",
    tier: Optional["service_tiers.Resolution"] = None,
) -> Dict[str, Any]:
    """
    Valida, cria o job, despacha e espera — para os quatro pontos de entrada.

    As rotas JSON e multipart delegam para cá justamente para não poderem
    divergir: uma correção de validação vale para as duas por construção.
    Devolve os campos comuns da resposta; cada rota acrescenta os seus.
    """
    mime = _validate_image_bytes(image_bytes)
    safe_name = _safe_filename(filename, mime)
    checksum = calculate_file_checksum(image_bytes)

    # Get-or-add only once the image is known to be valid
    location = (
        _location_step(resolve_upload_location, db, current_user, plan, path) if plan is not None else None
    )

    job_id = str(uuid4())
    db_job = _create_vision_job(
        job_id=job_id,
        filename=safe_name,
        mime=mime,
        image_bytes=image_bytes,
        checksum=checksum,
        current_user=current_user,
        db=db,
        tags=tags,
        location=location,
        configuration=options if kind == 'analyze' else {'task': task or (DEFAULT_VISION_CAPTION_TASK if kind == 'describe' else '<OCR_WITH_REGION>')},
        purge_source=purge_source,
        output_format=output_format,
        service_tier=tier.applied if tier is not None else None,
    )

    logger.info(
        f"VISION {kind.upper()} JOB created: {job_id} | user: {current_user.username} "
        f"| {safe_name} ({len(image_bytes)} bytes, {mime})"
    )

    try:
        image_path = _persist_image(job_id, safe_name, image_bytes, mime)
    except OSError as e:
        logger.error(f"Failed to persist image for job {job_id}: {e}", exc_info=True)
        # mkdir pode ter passado e o write falhado: o diretório meio-criado é
        # exatamente o lixo que ninguém mais viria recolher.
        _discard_image(job_id)
        _mark_job_failed(job_id, db, db_job, str(e))
        raise _error(500, "VISION_INFERENCE_FAILED", job_id, key="VISION_IMAGE_WRITE_FAILED", error=e)

    kwargs: Dict[str, Any] = {"job_id": job_id, "image_path": str(image_path)}
    if kind == "describe":
        kwargs["task"] = task or DEFAULT_VISION_CAPTION_TASK
    elif kind == "analyze":
        kwargs["options"] = options

    if kind in ("describe", "ocr"):
        return await _run_backlogged(kind, kwargs, job_id, image_bytes, mime, checksum, safe_name,
                                     current_user, db, db_job, location, wait, tier)

    # /images/analyze: with a vision route (spec 0003, slice 8) the request is placed
    # right here, without a backlog: a free slot becomes a reservation the worker
    # claims; no slot and a local step, the vision queue as today; nothing that takes
    # it now, 503 with Retry-After. Without a route none of this is consulted.
    placement = _place_vision(job_id, current_user)
    if placement.outcome == "unavailable":
        _discard_image(job_id)
        _mark_job_failed(job_id, db, db_job, "No vision engine can take this request now")
        raise HTTPException(
            status_code=503,
            detail={
                "error_code": "VISION_ENGINE_UNAVAILABLE",
                "message": render("VISION_ENGINE_UNAVAILABLE"),
                "job_id": job_id,
                "retry_after": placement.retry_after,
            },
            headers={"Retry-After": str(placement.retry_after)},
        )
    if placement.outcome == "placed":
        kwargs["usage_id"] = placement.usage_id

    try:
        if placement.outcome == "placed":
            async_result = engine_dispatch.publish_sync(
                SessionLocal, placement.usage_id, lambda: _dispatch_vision_task(kind, **kwargs))
        else:
            async_result = _dispatch_vision_task(kind, **kwargs)
    except ImportError as e:
        logger.error(f"Vision tasks not available: {e}")
        # Nenhuma task foi enfileirada, então ninguém mais vai apagar isto.
        _discard_image(job_id)
        _mark_job_failed(job_id, db, db_job, render("CELERY_UNAVAILABLE", lang="en"))  # stored job error: English
        raise _error(503, "CELERY_UNAVAILABLE", job_id, key="VISION_TASKS_UNAVAILABLE")
    except Exception as e:
        # kombu.exceptions.OperationalError (broker fora do ar) e afins.
        logger.error(f"Error enqueueing vision job {job_id}: {e}", exc_info=True)
        _discard_image(job_id)
        _mark_job_failed(job_id, db, db_job, str(e))
        raise _error(503, "CELERY_UNAVAILABLE", job_id, key="VISION_ENQUEUE_FAILED", error=e)

    # /images/analyze ignores the tier (place_now: local slots only, no `when`); it is
    # recorded on the job for display only (spec 0025 §4.4)
    return await _answer(kind, job_id, image_bytes, mime, checksum, safe_name, db, db_job, location, wait,
                         lambda: _wait_for_result(async_result, settings.vision_request_timeout_seconds), tier)


async def _run_backlogged(kind, kwargs, job_id, image_bytes, mime, checksum, safe_name, current_user, db,
                          db_job, location, wait, tier=None) -> Dict[str, Any]:
    """
    describe/OCR: through the vision route's backlog when there is one, the vision
    queue as today when there is none. No 503 here: nothing is refused at the door,
    the item waits for an engine (and the route's on_no_engine decides how long).
    """
    try:
        outcome, async_result = _submit_vision(kind, kwargs, current_user, len(image_bytes),
                                               service_tier=tier.applied if tier is not None else None)
    except ImportError as e:
        logger.error(f"Vision tasks not available: {e}")
        _discard_image(job_id)
        _mark_job_failed(job_id, db, db_job, render("CELERY_UNAVAILABLE", lang="en"))  # stored job error: English
        raise _error(503, "CELERY_UNAVAILABLE", job_id, key="VISION_TASKS_UNAVAILABLE")
    except Exception as e:
        # The broker or the backlog could not take it (submit undid its own rows)
        logger.error(f"Error enqueueing vision job {job_id}: {e}", exc_info=True)
        _discard_image(job_id)
        _mark_job_failed(job_id, db, db_job, str(e))
        raise _error(503, "CELERY_UNAVAILABLE", job_id, key="VISION_ENQUEUE_FAILED", error=e)

    if async_result is not None:
        def wait_for():
            return _wait_for_result(async_result, settings.vision_request_timeout_seconds)
    else:
        logger.info(f"Vision {kind} job {job_id} handed to the vision route ({outcome})")

        def wait_for():
            return _wait_for_job(job_id, settings.vision_request_timeout_seconds)
    return await _answer(kind, job_id, image_bytes, mime, checksum, safe_name, db, db_job, location, wait,
                         wait_for, tier)


async def _answer(kind, job_id, image_bytes, mime, checksum, safe_name, db, db_job, location, wait,
                  wait_for, tier=None) -> Dict[str, Any]:
    """wait=false: the job, at once. wait=true: the result, or 504 with the job to poll"""
    if not wait:
        return {"job_id": job_id, "status": "queued",
                "created_at": db_job.created_at if db_job else datetime.utcnow(),
                "message": render("IMAGE_ANALYSIS_QUEUED"),
                "project": location.project_info() if location else None,
                "folder": location.folder_info() if location else None,
                **_tier_fields(tier)}

    # Read what the response needs from the session now, then end its transaction so the
    # connection goes back to the pool: the wait below can last
    # vision_request_timeout_seconds, and holding a connection through it let a burst of
    # wait=true calls exhaust the pool for the whole API (2026-10-08). Nothing below
    # touches the database, so no connection is checked out again during the wait.
    project_info = location.project_info() if location else None
    folder_info = location.folder_info() if location else None
    db.commit()

    result = await wait_for()

    if result is None:
        # A task NÃO é revogada: `vision_task_timeout_seconds` é o dobro deste
        # prazo justamente para que ela termine e o resultado seja buscável.
        logger.warning(
            f"Vision job {job_id} exceeded the {settings.vision_request_timeout_seconds}s "
            f"request budget; the task keeps running."
        )
        raise _error(
            504,
            "VISION_TIMEOUT",
            job_id,
            seconds=settings.vision_request_timeout_seconds,
            extra={"poll_url": f"/jobs/{job_id}", "result_url": f"/jobs/{job_id}/result"},
        )

    required = ("description",) if kind == "describe" else ("text",)
    payload = _unwrap_task_payload(result, job_id, required + ("width", "height"))

    return {
        "job_id": job_id,
        "status": "completed",
        "image_base64": base64.b64encode(image_bytes).decode("ascii"),
        "image_mime_type": mime,
        "image_bytes": len(image_bytes),
        "image_sha256": checksum,
        "width": payload["width"],
        "height": payload["height"],
        "model": _model_info(payload),
        "duration_ms": int(payload.get("duration_ms", 0)),
        "project": project_info,
        "folder": folder_info,
        **_tier_fields(tier),
        "_payload": payload,
        "_filename": safe_name,
    }


def _json_location(body) -> LocationFields:
    return LocationFields(project=body.project, project_id=body.project_id,
                          folder=body.folder, folder_id=body.folder_id)


def _rendered(response, operation: str, filename: Optional[str], output_format: str):
    """The JSON model as built today, or that same data rendered as Markdown."""
    if output_format != "markdown":
        return response
    return markdown_response(vision_markdown.render_image(
        response.model_dump(mode="json"), operation=operation, job_id=response.job_id, filename=filename))


def _queued(common: Dict[str, Any]) -> JSONResponse:
    """wait=false: 202 with the job (JSON whatever output_format; the format is the result's)"""
    return JSONResponse(status_code=202, content=JobCreatedResponse(**common).model_dump(mode="json"))


def _describe_response(common: Dict[str, Any], requested_task: str, output_format: str = "json",
                       wait: bool = True):
    if not wait:
        return _queued(common)
    payload = common.pop("_payload")
    filename = common.pop("_filename", None)
    response = ImageDescribeResponse(
        description=payload["description"],
        task=payload.get("task", requested_task),
        **common,
    )
    return _rendered(response, "describe", filename, output_format)


def _ocr_response(common: Dict[str, Any], output_format: str = "json", wait: bool = True):
    if not wait:
        return _queued(common)
    payload = common.pop("_payload")
    filename = common.pop("_filename", None)
    lines = [OcrLine(**line) for line in payload.get("lines", [])]
    return _rendered(ImageOcrResponse(text=payload["text"], lines=lines, **common), "ocr", filename, output_format)


# ============================================
# Rotas
# ============================================

@router.post(
    "/describe",
    response_model=ImageDescribeResponse,
    responses={**markdown_responses("A descrição"), 202: {"model": JobCreatedResponse}},
    summary="Descrever imagem (JSON base64)",
)
async def describe_image(
    request: ImageDescribeRequest,
    http_request: Request,
    current_user: User = Depends(require("images.analyze")),
    db: Session = Depends(get_db),
):
    """
    Descreve uma imagem enviada em base64 e devolve a mesma imagem de volta.

    ## Corpo
    - `image_base64`: bytes da imagem em base64 (o prefixo `data:image/...;base64,`
      é aceito e removido)
    - `filename`: nome opcional, usado no job e no storage
    - `task`: `<MORE_DETAILED_CAPTION>` (padrão), `<DETAILED_CAPTION>` ou `<CAPTION>`
    - `project` / `project_id` (obrigatório, salvo API key vinculada a um projeto),
      `folder` / `folder_id` (opcional): onde o job fica
    - `output_format`: `json` (padrão) ou `markdown`

    ## Retorno
    A descrição, os metadados da imagem e o eco de `image_base64` — os bytes
    exatos que você enviou, re-codificados, nunca uma re-compressão.

    Com `output_format=markdown`: `text/markdown; charset=utf-8` com
    `# Descrição da imagem`, a descrição e uma lista de metadados (arquivo,
    dimensões, modelo, tarefa, job). O formato fica gravado no job e é o padrão
    de `GET /jobs/{job_id}/result`.

    ## Timeout e `wait`
    Se a inferência passar de `VISION_REQUEST_TIMEOUT_SECONDS`, a resposta é
    504 com `job_id`/`poll_url`: a task continua e o resultado sai em
    `/jobs/{job_id}/result`. Com `wait=false` a resposta é 202 com `job_id` na
    hora (sempre JSON), e o resultado sai pelo mesmo polling.
    """
    _require_vision_enabled()

    tier = resolve_service_tier(http_request, current_user, db, request.service_tier, request.wait)
    tags = parse_tags_or_422(request.tags)
    plan = _plan_location(db, current_user, http_request, _json_location(request))
    image_bytes = _decode_base64_image(request.image_base64)
    common = await _run_vision(
        kind="describe",
        image_bytes=image_bytes,
        filename=request.filename,
        task=request.task,
        current_user=current_user,
        db=db,
        tags=tags,
        plan=plan,
        path=http_request.url.path,
        purge_source=request.purge_source,
        output_format=request.output_format,
        wait=request.wait,
        tier=tier,
    )
    return _describe_response(common, request.task, request.output_format, request.wait)


def _analyze_response(common: Dict[str, Any], wait: bool, output_format: str = "json"):
    if not wait:
        return _queued(common)
    payload = common.pop("_payload")
    filename = common.pop("_filename", None)
    response = ImageAnalyzeResponse(task=payload["task"], text=payload["text"],
        output=payload["output"], regions=payload["regions"], request=payload["request"], **common)
    return _rendered(response, "analyze", filename, output_format)


@router.post("/analyze", response_model=ImageAnalyzeResponse | ImageFullAnalyzeResponse | ImageFullQueuedResponse | JobCreatedResponse,
             responses={**markdown_responses("Resultado (wait=true)"), 202: {"model": ImageFullQueuedResponse | JobCreatedResponse}},
             summary="Executar tarefa de visão (JSON base64)")
async def analyze_image(request: ImageFullAnalyzeRequest | ImageAnalyzeRequest, http_request: Request,
                        idempotency_key: Optional[str] = Header(None, max_length=128, description="Obrigatória somente em mode=full; repetir mesma solicitação devolve o mesmo job."),
                        current_user: User = Depends(require("images.analyze")), db: Session = Depends(get_db)):
    """Todas as tarefas do Florence integrado, descobríveis em GET /images/capabilities.

    Captions/OCR/detecção/propostas não recebem entradas adicionais. Grounding,
    detecção por vocabulário e segmentação por expressão exigem text_input.
    Tarefas REGION_TO_* exigem region=[x_min,y_min,x_max,y_max] normalizada (0..1).
    generation controla a decodificação. Parâmetros incompatíveis são rejeitados.

    Por padrão retorna 202 com job_id; consulte /jobs/{job_id}/result. wait=true
    retorna o resultado completo ou 504 com o mesmo job_id, sem cancelar a tarefa.
    A resposta preserva output do modelo e regions em pixels da imagem original.

    mode=full executa as 15famílias num único job, com entradas derivadas da
    imagem. Idempotency-Key é obrigatória; full_options aceita queries (até 3),
    regions (até 4), generation e deadline_seconds (até 900, incluindo fila).
    Full rejeita task/text_input/region/generation na raiz. datalake opcional
    recebe Destination com partitioning/partition_values. Resultado full possui
    coverage/results/resolved_inputs e pode terminar partial/failed/cancelled.

    output_format=markdown (com wait=true) devolve o resultado como
    text/markdown: a tarefa e o texto, com tabela de regiões quando houver; em
    mode=full, descrição, OCR, detecções, rostos (v2) e o estado de cada tarefa.
    O formato fica gravado no job (padrão de /jobs/{job_id}/result); 202, 504 e
    erros continuam JSON. Não entra na Idempotency-Key.
    """
    _require_vision_enabled()
    tier = resolve_service_tier(http_request, current_user, db, request.service_tier, request.wait)
    if isinstance(request, ImageFullAnalyzeRequest):
        from api.image_full_routes import run_full
        tags = parse_tags_or_422(request.tags)
        plan = _plan_location(db, current_user, http_request, _json_location(request))
        return await run_full(request, http_request, _decode_base64_image(request.image_base64), request.filename,
                              current_user, db, tags, plan, tier=tier)
    options = ImageAnalyzeOptions.model_validate(request.model_dump(include=set(ImageAnalyzeOptions.model_fields)))
    tags = parse_tags_or_422(request.tags)
    plan = _plan_location(db, current_user, http_request, _json_location(request))
    common = await _run_vision(kind="analyze", image_bytes=_decode_base64_image(request.image_base64),
        filename=request.filename, task=request.task, current_user=current_user, db=db, tags=tags,
        plan=plan, path=http_request.url.path, options=options.model_dump(), wait=request.wait,
        purge_source=request.purge_source, output_format=request.output_format, tier=tier)
    return _analyze_response(common, request.wait, request.output_format)


@router.post("/analyze/upload", response_model=ImageAnalyzeResponse | ImageFullAnalyzeResponse | ImageFullQueuedResponse | JobCreatedResponse,
             responses={**markdown_responses("Resultado (wait=true)"), 202: {"model": ImageFullQueuedResponse | JobCreatedResponse}},
             summary="Executar tarefa de visão (multipart)")
async def analyze_image_upload(
    mode: Literal["single", "full"] = Form("single"),
    idempotency_key: Optional[str] = Header(None, max_length=128, description="Obrigatória somente em mode=full (1..128 caracteres)."),
    full_options: Optional[str] = Form(None, description="JSON ImageFullOptions para mode=full"),
    datalake: Optional[str] = Form(None, description="JSON Destination opcional para mode=full"),
    file: UploadFile = File(..., description="Imagem PNG, JPEG, WEBP, BMP, GIF ou TIFF"),
    task: VisionTask = Form(DEFAULT_VISION_CAPTION_TASK),
    text_input: Optional[str] = Form(None, max_length=2000),
    region: Optional[str] = Form(None, description="Array JSON [x_min,y_min,x_max,y_max], normalizado entre 0 e 1."),
    generation: Optional[str] = Form(None, description="Objeto JSON conforme VisionGenerationOptions; omitido usa os padrões do worker."),
    wait: bool = Form(False, description="false retorna 202 com job_id; true espera pelo resultado."),
    tags: Optional[str] = Form(None, description=TAGS_FORM_DESCRIPTION),
    purge_source: bool = Form(False, description=IMAGE_ANALYZE_PURGE_SOURCE_DESCRIPTION),
    output_format: ImageOutputFormat = Form("json", description=IMAGE_OUTPUT_FORMAT_DESCRIPTION + IMAGE_OUTPUT_FORMAT_IDEMPOTENCY),
    service_tier: Optional[str] = Form("auto", description=service_tiers.DESCRIPTION),
    http_request: Request = None,
    location: LocationFields = Depends(upload_location_form),
    current_user: User = Depends(require("images.analyze")), db: Session = Depends(get_db),
):
    """Mesmas tarefas/validações do JSON /images/analyze. region e generation são JSON nos campos multipart.

    Para regiões, 0 representa esquerda/topo e 1 direita/base. Não aceita regiões
    invertidas/vazias nem texto em tarefas que não o utilizam. Nenhum job é criado
    quando as opções são inválidas. Front e integração podem consultar o catálogo
    de tarefas e o schema de geração em /images/capabilities.

    mode=full: header Idempotency-Key obrigatório, full_options e datalake
    codificados como JSON. task, text_input, region e generation na raiz são
    incompatíveis com full, mesmo quando explicitamente vazios/padrão.
    """
    _require_vision_enabled()
    if mode not in ('single', 'full'):
        raise _error(422, 'INVALID_VISION_OPTIONS', key='IMAGE_MODE_INVALID')
    tier = resolve_service_tier(http_request, current_user, db, service_tier, wait)
    if mode == 'full':
        from api.image_full_routes import run_full
        fields = await http_request.form()
        allowed = {'file', 'mode', 'full_options', 'datalake', 'wait', 'tags', 'purge_source', 'output_format', 'project', 'project_id', 'folder', 'folder_id', 'service_tier'}
        if set(fields) - allowed:
            raise _error(422, 'INVALID_VISION_OPTIONS', key='IMAGE_FIELDS_INCOMPATIBLE_FULL',
                         fields=', '.join(sorted(set(fields)-allowed)))
        try:
            full = ImageFullAnalyzeRequest(mode='full', image_base64='multipart', filename=file.filename,
                full_options=json.loads(full_options) if full_options else {},
                datalake=json.loads(datalake) if datalake else None, wait=wait, purge_source=purge_source,
                output_format=output_format,
                **{key: getattr(location, key) for key in ("project", "project_id", "folder", "folder_id")})
        except (ValueError, TypeError) as exc:
            raise _error(422, 'INVALID_VISION_OPTIONS', detail=str(exc)) from exc
        plan = _plan_location(db, current_user, http_request, location)
        data = await file.read(settings.vision_max_image_size_mb * 1024 * 1024 + 1)
        return await run_full(full, http_request, data, file.filename, current_user, db, parse_tags_or_422(tags), plan,
                              tier=tier)
    if full_options is not None or datalake is not None:
        raise _error(422, 'INVALID_VISION_OPTIONS', key='IMAGE_OPTIONS_REQUIRE_FULL')
    try:
        options = ImageAnalyzeOptions(task=task, text_input=text_input,
            region=json.loads(region) if region else None,
            generation=json.loads(generation) if generation else {})
    except (ValueError, TypeError) as exc:
        raise _error(422, "INVALID_VISION_OPTIONS", detail=str(exc)) from exc
    tag_list = parse_tags_or_422(tags)
    plan = _plan_location(db, current_user, http_request, location)
    image_bytes = await file.read(settings.vision_max_image_size_mb * 1024 * 1024 + 1)
    common = await _run_vision(kind="analyze", image_bytes=image_bytes, filename=file.filename,
        task=options.task, current_user=current_user, db=db, tags=tag_list,
        plan=plan, path=http_request.url.path, options=options.model_dump(), wait=wait,
        purge_source=purge_source, output_format=output_format, tier=tier)
    return _analyze_response(common, wait, output_format)


@router.post(
    "/describe/upload",
    response_model=ImageDescribeResponse,
    responses={**markdown_responses("A descrição"), 202: {"model": JobCreatedResponse}},
    summary="Descrever imagem (multipart)",
)
async def describe_image_upload(
    file: UploadFile = File(..., description="Imagem (PNG, JPEG, WEBP, BMP, GIF, TIFF)"),
    task: str = Form(
        DEFAULT_VISION_CAPTION_TASK,
        description="<MORE_DETAILED_CAPTION>, <DETAILED_CAPTION> ou <CAPTION>",
    ),
    tags: Optional[str] = Form(None, description=TAGS_FORM_DESCRIPTION),
    purge_source: bool = Form(False, description=IMAGE_PURGE_SOURCE_DESCRIPTION),
    output_format: ImageOutputFormat = Form("json", description=IMAGE_OUTPUT_FORMAT_DESCRIPTION),
    wait: bool = Form(True, description=IMAGE_WAIT_DESCRIPTION),
    service_tier: Optional[str] = Form("auto", description=service_tiers.DESCRIPTION),
    http_request: Request = None,
    location: LocationFields = Depends(upload_location_form),
    current_user: User = Depends(require("images.analyze")),
    db: Session = Depends(get_db),
):
    """
    Igual a `POST /images/describe`, com a imagem em `multipart/form-data`.

    Existe como caminho irmão porque o FastAPI não hospeda um corpo JSON e
    parâmetros `File`/`Form` na mesma operação — e sniffar o content-type
    produziria uma única operação ilegível no OpenAPI.
    """
    _require_vision_enabled()

    # O multipart não passa pelo `Literal` do modelo JSON, então a mesma
    # restrição é aplicada à mão — senão este caminho aceitaria um prompt
    # arbitrário que o caminho JSON recusa.
    if task not in VISION_CAPTION_TASKS:
        raise _error(422, "UNSUPPORTED_CAPTION_TASK", task=task)

    tier = resolve_service_tier(http_request, current_user, db, service_tier, wait)
    tag_list = parse_tags_or_422(tags)
    plan = _plan_location(db, current_user, http_request, location)
    image_bytes = await file.read()
    common = await _run_vision(
        kind="describe",
        image_bytes=image_bytes,
        filename=file.filename,
        task=task,
        current_user=current_user,
        db=db,
        tags=tag_list,
        plan=plan,
        path=http_request.url.path if http_request is not None else "",
        purge_source=purge_source,
        output_format=output_format,
        wait=wait,
        tier=tier,
    )
    return _describe_response(common, task, output_format, wait)


@router.post("/ocr", response_model=ImageOcrResponse,
             responses={**markdown_responses("O texto"), 202: {"model": JobCreatedResponse}},
             summary="OCR de imagem (JSON base64)")
async def ocr_image(
    request: ImageOcrRequest,
    http_request: Request,
    current_user: User = Depends(require("images.analyze")),
    db: Session = Depends(get_db),
):
    """
    Extrai o texto de uma imagem com `<OCR_WITH_REGION>` do Florence-2.

    Devolve o texto completo e, por linha, o quadrilátero detectado
    (`quad_box`, 8 valores) e o retângulo derivado (`bbox`, 4 valores), em
    pixels absolutos da imagem original.

    Uma imagem sem texto detectável é 200 com `text: ""` e `lines: []` — nunca
    um 4xx.

    Com `output_format=markdown`: `text/markdown; charset=utf-8` com
    `# Texto da imagem` e uma linha por linha detectada ("Nenhum texto
    detectado." quando vazio), seguido dos metadados.

    Com `wait=false`: 202 com `job_id` na hora (sempre JSON); o resultado sai em
    `GET /jobs/{job_id}/result`, como depois de um 504.
    """
    _require_vision_enabled()

    tier = resolve_service_tier(http_request, current_user, db, request.service_tier, request.wait)
    tags = parse_tags_or_422(request.tags)
    plan = _plan_location(db, current_user, http_request, _json_location(request))
    image_bytes = _decode_base64_image(request.image_base64)
    common = await _run_vision(
        kind="ocr",
        image_bytes=image_bytes,
        filename=request.filename,
        task=None,
        current_user=current_user,
        db=db,
        tags=tags,
        plan=plan,
        path=http_request.url.path,
        purge_source=request.purge_source,
        output_format=request.output_format,
        wait=request.wait,
        tier=tier,
    )
    return _ocr_response(common, request.output_format, request.wait)


@router.post("/ocr/upload", response_model=ImageOcrResponse,
             responses={**markdown_responses("O texto"), 202: {"model": JobCreatedResponse}},
             summary="OCR de imagem (multipart)")
async def ocr_image_upload(
    file: UploadFile = File(..., description="Imagem (PNG, JPEG, WEBP, BMP, GIF, TIFF)"),
    tags: Optional[str] = Form(None, description=TAGS_FORM_DESCRIPTION),
    purge_source: bool = Form(False, description=IMAGE_PURGE_SOURCE_DESCRIPTION),
    output_format: ImageOutputFormat = Form("json", description=IMAGE_OUTPUT_FORMAT_DESCRIPTION),
    wait: bool = Form(True, description=IMAGE_WAIT_DESCRIPTION),
    service_tier: Optional[str] = Form("auto", description=service_tiers.DESCRIPTION),
    http_request: Request = None,
    location: LocationFields = Depends(upload_location_form),
    current_user: User = Depends(require("images.analyze")),
    db: Session = Depends(get_db),
):
    """Igual a `POST /images/ocr`, com a imagem em `multipart/form-data`."""
    _require_vision_enabled()

    tier = resolve_service_tier(http_request, current_user, db, service_tier, wait)
    tag_list = parse_tags_or_422(tags)
    plan = _plan_location(db, current_user, http_request, location)
    image_bytes = await file.read()
    common = await _run_vision(
        kind="ocr",
        image_bytes=image_bytes,
        filename=file.filename,
        task=None,
        current_user=current_user,
        db=db,
        tags=tag_list,
        plan=plan,
        path=http_request.url.path if http_request is not None else "",
        purge_source=purge_source,
        output_format=output_format,
        wait=wait,
        tier=tier,
    )
    return _ocr_response(common, output_format, wait)


@router.get(
    "/capabilities",
    response_model=VisionCapabilitiesResponse,
    summary="Estado do subsistema de visão",
)
async def vision_capabilities(
    current_user: User = Depends(require("images.analyze")),
):
    """
    O que o worker de visão consegue fazer *neste* deploy.

    A resposta vem do worker, não da API: a única resposta que vale alguma
    coisa descreve o processo que de fato carrega o modelo, e calcular isso
    aqui obrigaria a API a importar torch.

    ## Lê, não enfileira

    A sonda **não** é uma task. Uma task de sonda ia para `settings.vision_queue`
    — uma vaga só, `worker_prefetch_multiplier=1` — e portanto ficava atrás de
    uma inferência de até `vision_task_timeout_seconds`. Consequência: este
    endpoint respondia "nenhum worker de visão" exatamente quando havia um
    worker *ocupado*, ou seja, no único momento em que alguém consulta. E, pior,
    nada limitava a fila: quem batesse aqui em laço enfileirava sondas mais
    rápido do que a vaga única drenava, matando a inferência de verdade com a
    própria ferramenta de diagnóstico.

    Agora o worker publica um heartbeat com TTL no Redis
    (`workers/vision_tasks.publish_vision_heartbeat`, em uma thread daemon que
    continua rodando durante a inferência) e esta rota faz um GET. Os quatro
    estados ficam distinguíveis:

    | estado                                  | resposta                                             |
    |-----------------------------------------|------------------------------------------------------|
    | nenhum worker rodando                   | `dependencies_installed=false` + `reason` de ausência |
    | worker rodando e ocioso                 | o relatório do worker                                 |
    | worker rodando e **ocupado**            | o relatório do worker — ocupado não é ausente         |
    | worker rodando **sem as dependências**  | `dependencies_installed=false` + o `reason` do worker |

    Sempre 200: uma sonda de ops não pode dar 5xx quando aquilo que ela sonda
    está fora do ar.
    """
    _require_vision_enabled()

    # Só o que a API sabe sem importar torch; o worker sobrescreve o resto.
    degraded = VisionCapabilitiesResponse(
        enabled=True,
        provider=settings.vision_provider,
        model_id=settings.vision_model_id,
        revision=settings.vision_model_revision,
        device_requested=settings.device,
        device_resolved="unknown",
        torch_available=False,
        cuda_available=False,
        cuda_device_name=None,
        dependencies_installed=False,
        model_downloaded=False,
        model_loaded=False,
        trust_remote_code=settings.vision_trust_remote_code,
        reason=no_vision_worker_reason(),
        max_image_size_mb=settings.vision_max_image_size_mb,
        full_limits={"max_queries": 3, "max_regions": 4, "max_calls": 32, "deadline_seconds": min(settings.vision_full_task_timeout_seconds, 900)},
    )

    try:
        heartbeat = _read_capabilities_heartbeat()
    except Exception as e:
        # Redis fora do ar: não sabemos nada sobre o worker, e é isso que a
        # resposta tem que dizer — nunca o padrão otimista.
        logger.warning(f"Could not read the vision capabilities heartbeat: {e}")
        return degraded.model_copy(
            update={"reason": render("VISION_HEARTBEAT_UNREADABLE", error=e)}
        )

    if heartbeat is None:
        return degraded

    merged = degraded.model_dump()
    merged.update({k: v for k, v in heartbeat.items() if k in merged})
    merged["enabled"] = True
    # O worker respondeu: o `reason` de degradação não vale mais, e um worker
    # saudável simplesmente não manda `reason`.
    merged["reason"] = heartbeat.get("reason")
    from api.face_routes import face_capabilities
    from shared.face_analysis import FullFaceOptions
    facial = face_capabilities()
    merged["faces"] = facial
    merged["full_profiles"] = [
        {"profile": "image-full-v1", "ready": bool(merged["dependencies_installed"] and merged["model_downloaded"]), "families": 15, "max_calls": 32, "max_faces": 0},
        {"profile": "image-full-v2", "ready": bool(merged["dependencies_installed"] and merged["model_downloaded"] and facial["ready"]), "families": 18, "max_calls": 54, "max_faces": 5, "face_options_schema": FullFaceOptions.model_json_schema()},
    ]
    return VisionCapabilitiesResponse(**merged)


def full_analysis_not_found_detail() -> str:
    """The 404 text of a missing and of a foreign Full Analysis: one function, one body."""
    return render("FULL_ANALYSIS_NOT_FOUND")


@router.post('/{job_id}/cancel', summary="Cancelar análise composta de imagem")
def cancel_full_image(
    job_id: str,
    # Owner only (spec 0014); missing and someone else's keep this route's own 404.
    owned_job: Optional[Job] = Depends(authorized(
        Job, "jobs.cancel", not_found=lambda: HTTPException(404, full_analysis_not_found_detail()))),
    db: Session = Depends(get_db),
):
    from shared.models import ImageAnalysisRun
    # Only the job's own row counts: a child job (authorized through its MAIN job) or
    # a Redis-only job has no Full Analysis run, the same 404 as before. The row must
    # also carry its own owner: main matched the caller against this very row only,
    # while the shared job rule also authorizes a NULL user_id through its parent.
    # With user_id set, the allow above already means it is the caller.
    job = None
    if owned_job is not None and owned_job.id == job_id and owned_job.user_id is not None:
        job = db.query(Job).filter(Job.id == job_id).with_for_update().first()
    run = db.get(ImageAnalysisRun, job_id) if job else None
    if run is None:
        raise HTTPException(404, full_analysis_not_found_detail())
    from shared.image_full import TERMINAL
    terminal = run.status in TERMINAL
    if not terminal:
        run.cancel_requested = True
        db.commit()
    return JSONResponse(status_code=200 if terminal else 202,
        content={'job_id': job_id, 'status': run.status, 'cancel_requested': run.cancel_requested})
