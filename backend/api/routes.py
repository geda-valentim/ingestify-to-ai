from starlette.responses import JSONResponse
import json
import threading
import anyio
import anyio.to_thread
import functools
import time
from fastapi.encoders import jsonable_encoder
from shared.job_configuration import job_configuration
from shared import conversion_assets, webhooks
from shared.job_source import (
    DUPLICATE_ALREADY_GONE,
    DUPLICATE_KEPT,
    DUPLICATE_PURGED,
    DUPLICATE_SCHEDULED,
    SourceDeleteError,
    apply_purge_to_duplicate,
    delete_source,
    has_pending_work,
    lock_job,
    save_purge_option,
    source_available,
    source_deleted_at,
)
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Header, Body, Depends, Request, Query
from fastapi.responses import Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
from typing import Literal, Optional, List, Tuple
from pathlib import Path
import hashlib
import os
import shutil
from uuid import uuid4
from datetime import datetime, timedelta, timezone
import logging

from shared.schemas import (
    DoclingPresetName,
    ConvertRequest,
    JobCreatedResponse,
    JobStatusResponse,
    JobResultResponse,
    JobPagesResponse,
    PageStatus,
    PageJobInfo,
    HealthCheckResponse,
    ConversionOptions,
    JobType,
    JobStatus,
    ChildJobs,
    PartialTranscriptResponse,
    SourceDeletedResponse,
)
from shared.error_catalog import render
from shared.i18n import api_error
from shared.redis_client import get_redis_client
from shared.elasticsearch_client import get_es_client, SearchUnavailable
from shared.minio_client import get_minio_client
from shared.transcripts import TRANSCRIPT_CONTENT_TYPES, TRANSCRIPT_FORMATS, transcript_object_name
from shared.database import SessionLocal, get_db
from shared.models import Folder, Job, JobTag, Page, Project, JobStatus as DBJobStatus, User
from shared.config import get_settings
from shared.utils import calculate_file_checksum
from shared.auth import get_current_active_user
from api.deps import (
    job_not_found_detail,
    job_not_found_or_expired_detail,
    owned_folder_or_404,
    owned_project_or_404,
)
from api.iam_deps import Scope, authorized, owned_page, platform_view, request_decider, request_principal, require, visible
from shared.utils import sanitize_upload_filename
from shared.tags import set_job_tags
from shared.iam.remote import can_use_remote
from shared.engines import dispatch as engine_dispatch
from shared.engines import usage_stats
from shared.iam.decide import Decider
from shared import page_retry
from shared import service_tiers
from shared import user_stats_rollup
from shared.transcription import is_media_filename
from api.transcription_options import admission as transcription_admission, media_input_kind
from api.openapi_docs import API_VERSION, job_creation_responses
from api.tag_routes import TAGS_FORM_DESCRIPTION, add_tags_to_existing_job, parse_tags_or_422
from api import transcribe_duplicates
from api.existing_location import only_existing_for_scoped_key
from api.projects_api import (
    LocationFields,
    existing_job_location,
    find_duplicate_job,
    conversion_operation_key,
    save_operation_key,
    prepare_upload_location,
    resolve_upload_location,
    upload_location_form,
)
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Conversion"])
settings = get_settings()

# Job authorization (spec 0014 §4.4). The page dependencies build on the job one,
# so a route that takes both the job and its page shares one `authorized(...)`
# object (FastAPI resolves it once; the route declares it once).
_job_read = authorized(Job, "jobs.read")
_job_retry = authorized(Job, "jobs.retry")
_page_read = owned_page(_job_read)
_page_retry = owned_page(_job_retry)

# Validade da URL pré-assinada do PDF de uma página.
#
# 15 minutos é o meio-termo entre dois erros: um TTL curto demais faz o PDF
# falhar no meio do carregamento (arquivos grandes, conexão ruim, o pdf.js
# refazendo requisições de range) e obriga o usuário a recarregar; um TTL longo
# transforma a URL — que trafega em JSON, fica no histórico do navegador, em
# logs de proxy e no Referer — num link público de longa duração, que é
# exatamente o problema que estamos fechando. 15 min cobre com folga o
# carregamento e a leitura de uma página, e o front pede outra URL ao trocar de
# página, então a renovação é transparente.
PAGE_PDF_URL_TTL_SECONDS = 15 * 60


PURGE_SOURCE_FORM_DESCRIPTION = (
    "Se true, apaga os arquivos de origem do job — o arquivo enviado (MinIO e cópia "
    "local) e, num PDF dividido, os PDFs por página — quando o job termina: "
    "`completed`, ou `failed`/`partial` depois de esgotadas as tentativas automáticas "
    "(nunca enquanto houver retry ou página na fila). O resultado (markdown, "
    "markdown por página) fica. Depois disso o retry manual de página não é mais "
    "possível. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. "
    "Arquivo repetido no mesmo projeto: com true o job existente é devolvido "
    "(`duplicate: true`) e passa a apagar a origem (na hora, se já terminou); com "
    "false um job existente cuja origem foi (ou será) apagada não é reaproveitado e "
    "um job novo é criado. Padrão false (mantém). Para apagar depois: "
    "DELETE /jobs/{job_id}/source"
)


CALLBACK_URL_FORM_DESCRIPTION = (
    "URL https que recebe um POST assinado quando o job principal termina "
    "(`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o "
    "markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em "
    "`X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts "
    "locais, redes privadas e credenciais na URL são recusados (422 "
    "`INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET "
    "/jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL "
    "(na hora, se já terminou). Detalhes: docs/features/webhooks.md"
)


IMAGE_MODE_FORM_DESCRIPTION = (
    "Imagens do documento (PDF, DOCX...). `none` (padrão): como sempre, o markdown "
    "traz `<!-- image -->` no lugar de cada figura e nenhuma imagem é guardada. "
    "`referenced`: cada figura vira um PNG (`assets` em GET /jobs/{job_id}/result, "
    "kind `picture`, com página, bbox, sha256 e tamanho) e o markdown a referencia: "
    "`![Image](/jobs/{job_id}/assets/{name})`. Baixe com GET /jobs/{job_id}/assets/{name}. "
    "Figuras menores que CONVERSION_ASSET_MIN_PX ou além dos limites do job "
    "(CONVERSION_ASSET_MAX_COUNT, CONVERSION_ASSET_MAX_TOTAL_MB) ficam como placeholder "
    "e são contadas em `assets_skipped`. Com purge_source=true as imagens ficam "
    "ASSET_RETENTION_SECONDS (padrão 3600) depois do fim do job e então são apagadas"
)
PAGE_IMAGES_FORM_DESCRIPTION = (
    "Se true (só PDF), cada página é renderizada como PNG (CONVERSION_PAGE_IMAGE_DPI, "
    "padrão 150) e entra em `assets` com kind `page`; não aparece no markdown. "
    "Funciona com ou sem image_mode. Mesmas regras de retenção de image_mode. Padrão false"
)


DESCRIBE_IMAGES_FORM_DESCRIPTION = (
    "Se true, cada figura do documento (PictureItem do Docling; nunca as páginas "
    "renderizadas) é descrita pelo modelo de visão Florence-2 e a descrição entra no "
    "markdown logo depois da figura, num blockquote `> **Figure (description, English):** ...`. "
    "As descrições saem em INGLÊS por enquanto. Funciona com image_mode `none` (o "
    "placeholder `<!-- image -->` é trocado pelo blockquote) ou `referenced` (a referência "
    "à imagem fica e o blockquote vem em seguida). Imagens iguais (mesmo sha256) são "
    "descritas uma vez; figuras menores que CONVERSION_ASSET_MIN_PX ou além de "
    "CONVERSION_FIGURE_MAX_COUNT por documento são puladas. O job fica `processing` até o "
    "texto entrar no markdown. Contagens em `figures_described` / `figures_skipped` de "
    "GET /jobs/{job_id}/result. Padrão false"
)
OCR_IMAGES_FORM_DESCRIPTION = (
    "Se true, o texto dentro de cada figura é lido (Florence-2 `<OCR>`) e entra no "
    "markdown depois da figura: `> **Text in figure (OCR):** ...`. Mesmas regras de "
    "describe_images (pode ser usado junto ou sozinho). Contagem em `figures_ocr`. Padrão false"
)


def _figure_options(describe_images, ocr_images) -> Tuple[bool, bool]:
    """(describe_images, ocr_images) of a request; direct Python callers pass the Form() defaults."""
    from fastapi.params import Body, Param

    describe_images = False if isinstance(describe_images, (Param, Body)) else describe_images is True
    ocr_images = False if isinstance(ocr_images, (Param, Body)) else ocr_images is True
    return describe_images, ocr_images


def _image_options(image_mode, page_images) -> Tuple[str, bool]:
    """(image_mode, page_images) of a request; direct Python callers pass the Form() defaults."""
    from fastapi.params import Body, Param

    image_mode = None if isinstance(image_mode, (Param, Body)) else image_mode
    page_images = False if isinstance(page_images, (Param, Body)) else page_images
    return conversion_assets.normalize_options(image_mode, page_images)


def _checked_callback_url(callback_url) -> Optional[str]:
    """The `callback_url` form field, validated (422 INVALID_CALLBACK_URL), or None when it was not sent"""
    if not isinstance(callback_url, str) or not callback_url.strip():  # not a str: called directly (tests)
        return None
    try:
        return webhooks.validate_callback_url(callback_url)
    except webhooks.InvalidCallbackUrl as e:
        raise HTTPException(status_code=422, detail={"code": "INVALID_CALLBACK_URL", "message": str(e)}) from None


def _service_tier(request, current_user: User, db: Session, requested, *, wait: bool = False):
    """
    The request's service tier (spec 0025), refused in this family's envelope:
    `{"detail": {"code": "SERVICE_TIER_*", "message"}}`. Called before anything is
    written, so a refused tier leaves no job, file or project behind.
    """
    state = getattr(request, "state", None)
    try:
        return service_tiers.resolve(
            requested, api_key=getattr(state, "api_key", None), wait=wait is True,
            allowed=lambda: service_tiers.can_request_priority(db, request_principal(request, current_user)))
    except service_tiers.ServiceTierError as exc:
        raise _coded(exc.status_code, exc.code) from None


def _tier_fields(tier, job: Optional[Job] = None) -> dict:
    """
    service_tier_requested / service_tier of a job-creating answer. A duplicate is not
    processed again, so it reports the tier of the existing job.
    """
    if tier is None:
        return {}
    applied = service_tiers.of(getattr(job, "service_tier", None)) if job is not None else tier.applied
    return {"service_tier_requested": tier.requested, "service_tier": applied}


def _duplicate_response(db: Session, existing_job: Job, upload_location, message: str,
                        purge_source: bool, callback_url: Optional[str] = None,
                        tier=None) -> JobCreatedResponse:
    """
    The answer to a request for a file already processed in this project: the
    existing job. With `purge_source=true` the option is recorded on that job and,
    when it already completed, its original is deleted now (best effort; never
    fails the request). `find_duplicate_job` already refused to reuse a job whose
    original is gone when the request keeps it. A `callback_url` makes the existing
    job notify that URL (last request wins) and, when it already finished, sends
    its terminal event now.
    """
    from shared import error_catalog

    if purge_source is True:
        outcome = apply_purge_to_duplicate(db, existing_job, get_minio_client)
        message += {
            DUPLICATE_PURGED: render("DUPLICATE_NOTE_PURGED"),
            DUPLICATE_SCHEDULED: render("DUPLICATE_NOTE_SCHEDULED"),
            DUPLICATE_ALREADY_GONE: render("DUPLICATE_NOTE_ALREADY_GONE"),
            DUPLICATE_KEPT: ". " + (error_catalog.describe("SOURCE_DELETE_FAILED")[0] or ""),
        }[outcome]
    if callback_url:
        webhooks.attach_callback(db, existing_job, callback_url)
        db.commit()
    return JobCreatedResponse(
        job_id=existing_job.id,
        status="queued",
        created_at=existing_job.created_at,
        message=message,
        duplicate=True,
        source_available=source_available(existing_job),
        **existing_job_location(db, existing_job, upload_location),
        **_tier_fields(tier, existing_job),
    )


def _request_path(request) -> str:
    url = getattr(request, "url", None)
    return getattr(url, "path", "") or ""


@router.post("/upload", response_model=JobCreatedResponse, summary="Enviar e converter arquivo", responses=job_creation_responses("upload"))
async def upload_and_convert(
    file: UploadFile = File(..., description="Arquivo para conversão (PDF, DOCX, HTML, etc.)"),
    name: Optional[str] = Form(None, description="Nome de identificação (opcional, padrão: nome do arquivo)"),
    tags: Optional[str] = Form(None, description=TAGS_FORM_DESCRIPTION),
    docling_preset: Optional[DoclingPresetName] = Form(
        "fast",
        description="Quality/speed preset for PDF conversion: 'fast' (~35s/MB, text-only), 'balanced' (~70-105s/MB, with images), 'quality' (~350s/MB, with OCR)"
    ),
    diarize: Optional[bool] = Form(None, description="Identificar falantes; omitido usa o padrão do provider"),
    min_speakers: Optional[int] = Form(None, ge=1, le=20),
    max_speakers: Optional[int] = Form(None, ge=1, le=20),
    language: Optional[str] = Form(None, description="Idioma para áudio/vídeo; omitido detecta automaticamente"),
    include_word_timestamps: Optional[bool] = Form(None),
    purge_source: bool = Form(
        False,
        description=PURGE_SOURCE_FORM_DESCRIPTION,
    ),
    callback_url: Optional[str] = Form(None, description=CALLBACK_URL_FORM_DESCRIPTION),
    image_mode: Literal["none", "referenced"] = Form("none", description=IMAGE_MODE_FORM_DESCRIPTION),
    page_images: bool = Form(False, description=PAGE_IMAGES_FORM_DESCRIPTION),
    describe_images: bool = Form(False, description=DESCRIBE_IMAGES_FORM_DESCRIPTION),
    ocr_images: bool = Form(False, description=OCR_IMAGES_FORM_DESCRIPTION),
    service_tier: Optional[str] = Form("auto", description=service_tiers.DESCRIPTION),
    request: Request = None,
    location: LocationFields = Depends(upload_location_form),
    current_user: User = Depends(require("documents.convert")),
    db: Session = Depends(get_db),
):
    """
    Upload direto de arquivo para conversão

    Este endpoint é dedicado exclusivamente para upload de arquivos.
    Use os outros endpoints para converter de URL, Google Drive ou Dropbox.

    ## Parâmetros:
    - `file`: Arquivo para upload
    - `name`: Nome de identificação opcional (se não fornecido, usa o nome do arquivo)
    - `docling_preset`: Quality/speed preset (apenas para PDFs):
      - **fast** (padrão): Conversão rápida, apenas texto (~35s/MB)
        - OCR: Desligado | Images: Desligadas | Tables: Ligadas
      - **balanced**: Velocidade moderada, extrai imagens (~70-105s/MB)
        - OCR: Desligado | Images: Ligadas | Tables: Ligadas
      - **quality**: Máxima qualidade, inclui OCR para documentos escaneados (~350s/MB)
        - OCR: Ligado | Images: Ligadas | Tables: Ligadas
    - `purge_source`: Se `true`, apaga os arquivos de origem (o arquivo enviado e os
      PDFs por página) quando o job termina — `completed`, ou `failed`/`partial` depois
      das tentativas automáticas — e fica só o resultado. Veja "Arquivos de origem".
    - `image_mode`: `none` (padrão) ou `referenced` (figuras viram PNGs referenciados
      no markdown). Veja "Imagens".
    - `page_images`: `true` renderiza cada página do PDF como PNG. Veja "Imagens".

    ## Imagens (`image_mode`, `page_images`)
    - `image_mode=referenced`: cada figura encontrada pelo Docling vira um PNG e o
      markdown troca o placeholder `<!-- image -->` por
      `![Image](/jobs/{job_id}/assets/p0001-img01-<sha12>.png)` (caminho relativo na API).
    - `page_images=true`: cada página do PDF vira um PNG (kind `page`), fora do markdown.
    - `GET /jobs/{job_id}/result` traz `assets` (`name`, `kind`, `page`, `bbox`, `sha256`,
      `mime`, `width`, `height`, `size_bytes`, `url`), em ordem de página, e
      `assets_skipped` (figuras pequenas demais ou além dos limites do job).
    - Baixe cada uma com `GET /jobs/{job_id}/assets/{name}` (mesma autenticação).
    - PDF de várias páginas: as imagens de todas as páginas ficam no job principal.
    - Com `purge_source=true` as imagens não são apagadas no fim do job: ficam
      `ASSET_RETENTION_SECONDS` (padrão 1 h; `GET /jobs/{job_id}` informa
      `assets_expire_at`) e então são apagadas; `DELETE /jobs/{job_id}/source` apaga na hora.
    - O mesmo arquivo com outro `image_mode`/`page_images` é outro job (não é duplicata).

    ```bash
    curl -X POST http://localhost:8000/upload \\
      -H "X-API-Key: your-api-key" \\
      -F "file=@apostila.pdf" -F "project=Cursos" \\
      -F "image_mode=referenced" -F "page_images=true" -F "purge_source=true"
    ```

    ## Descrição e OCR das figuras (`describe_images`, `ocr_images`)
    - `describe_images=true`: cada figura (PictureItem do Docling; nunca as páginas
      renderizadas) é descrita pelo Florence-2 no worker de visão. **As descrições saem
      em inglês** por enquanto. `ocr_images=true`: o texto dentro da figura é lido (`<OCR>`).
    - No markdown, na posição de cada figura (ordem do documento):
      ```
      ![Image](/jobs/{job_id}/assets/p0001-img01-<sha12>.png)   (só com image_mode=referenced)

      > **Figure (description, English):** A bar chart comparing ...
      > **Text in figure (OCR):** Revenue 2024
      ```
      Com `image_mode=none` o placeholder `<!-- image -->` é trocado pelo blockquote.
      Linha sem texto é omitida; figura sem nenhum texto fica como estava.
    - Imagens idênticas (mesmo sha256, no documento inteiro) vão ao modelo uma vez só.
      Figuras menores que `CONVERSION_ASSET_MIN_PX`, além de `CONVERSION_FIGURE_MAX_COUNT`
      (padrão 50 imagens únicas) ou cuja análise falhou ficam sem texto e são contadas
      em `figures_skipped`; nunca derrubam o job.
    - O job fica `processing` (progresso acima de 90%) até o texto entrar no markdown.
      `GET /jobs/{job_id}/result` traz `figures_described`, `figures_ocr`,
      `figures_skipped` e, em cada item de `assets`, `description` / `ocr_text`.
    - `purge_source` só roda depois disso. Outra combinação dessas opções é outro job
      (não é duplicata).

    ```bash
    curl -X POST http://localhost:8000/upload \\
      -H "X-API-Key: your-api-key" \\
      -F "file=@relatorio.pdf" -F "project=Relatórios" \\
      -F "image_mode=referenced" -F "describe_images=true" -F "ocr_images=true"
    ```

    ## Arquivos de origem (`purge_source`)
    - O que é apagado: o arquivo enviado (MinIO `uploads/...` e cópia local) e, num
      PDF de várias páginas, os PDFs por página (`/jobs/{job_id}/pages/{n}/pdf`
      passa a responder 410 `SOURCE_PURGED`). O markdown (inteiro e por página) fica.
    - Quando: ao terminar `completed`, ou `failed`/`partial` depois de esgotados os
      retries automáticos; nunca enquanto houver retry ou página na fila. Depois
      disso o retry manual de página responde 409 `SOURCE_NOT_AVAILABLE`.
    - `GET /jobs/{job_id}` informa `source_available`, `source_deleted_at` e
      `source_deletable`. Para apagar depois: `DELETE /jobs/{job_id}/source`.
    - Arquivo repetido no mesmo projeto: com `purge_source=true` a resposta traz o
      job existente com `duplicate: true` e ele passa a apagar a origem (na hora, se
      já terminou; `source_available` diz o resultado). Com `false`, um job existente
      cuja origem foi (ou será) apagada não é reaproveitado: um job novo é criado.

    ```bash
    curl -X POST http://localhost:8000/upload \\
      -H "X-API-Key: your-api-key" \\
      -F "file=@contrato.pdf" \\
      -F "project=Cliente X" \\
      -F "purge_source=true"
    ```

    ## Formatos suportados
    PDF, DOCX, DOC, HTML, PPTX, XLSX, RTF, ODT

    ## Retorno
    Retorna imediatamente um `job_id` para consultar o progresso via `/jobs/{job_id}`,
    e onde o job ficou (`project`, `folder`)

    ## Erros
    Toda recusa traz `{"detail": {"code", "message"}}`; decida pelo `code` (lista
    completa por status em *Responses*, abaixo). Só `QUEUE_UNAVAILABLE` e
    `JOB_CREATE_FAILED` vêm depois de o job existir; ele fica `failed`.
    - 422 `INVALID_FILE_FORMAT`: o conteúdo contradiz a extensão (PDF sem `%PDF-` no
      primeiro 1 KB; DOCX/PPTX/XLSX/ODT/ODS/ODP que não é ZIP; DOC/PPT/XLS que não é
      OLE; RTF sem `{\\rtf`). Reenviar o mesmo arquivo não adianta.
    - 422 `FILE_MISSING` (validação do FastAPI: `{"detail": [...], "code": "FILE_MISSING"}`):
      o campo `file` não chegou, em geral um upload cortado no meio. Reenvie.
    - 422 `FOLDER_LIMIT` / `PROJECT_LIMIT`: teto de `MAX_FOLDERS_PER_PROJECT` (padrão
      10000) / `MAX_PROJECTS_PER_USER` atingido.
    - 400 `FILE_EMPTY`, 413 `FILE_TOO_LARGE` (`MAX_FILE_SIZE_MB`).
    - 503 `QUEUE_UNAVAILABLE` / `DATABASE_UNAVAILABLE`: temporário, tente de novo.

    ## Exemplos:
    ```bash
    # Fast mode (default)
    curl -X POST http://localhost:8000/upload \
      -H "X-API-Key: your-api-key" \
      -F "file=@documento.pdf" \
      -F "project=Cliente X"

    # Quality mode with OCR
    curl -X POST http://localhost:8000/upload \
      -H "X-API-Key: your-api-key" \
      -F "file=@documento_escaneado.pdf" \
      -F "docling_preset=quality"
    ```
    """
    tag_list = parse_tags_or_422(tags)
    callback_url = _checked_callback_url(callback_url)
    tier = _service_tier(request, current_user, db, service_tier)
    # Where the job goes, decided before anything is written (422/404 here leave no file behind)
    plan = prepare_upload_location(db, current_user, request, location)
    redis_client = get_redis_client()

    filename = sanitize_upload_filename(file.filename)

    known_media = media_input_kind(filename, file.content_type)
    image_mode, page_images = _image_options(image_mode, page_images)
    describe_images, ocr_images = _figure_options(describe_images, ocr_images)
    image_options = conversion_assets.requested_options(image_mode, page_images, describe_images, ocr_images)
    options, transcription_profile, transcription_profile_hash = transcription_admission(
        settings, known_media=known_media, base_options={"docling_preset": docling_preset, **image_options},
        language=language, diarize=diarize, min_speakers=min_speakers,
        max_speakers=max_speakers, include_word_timestamps=include_word_timestamps)

    # Stream the upload to disk in chunks (size limit + checksum) instead of reading it into memory
    staging_path = _upload_staging_path(filename)
    try:
        file_size_bytes, file_checksum = await _stream_upload_to_file(file, staging_path, settings.max_file_size_mb)
        _ensure_document_format(staging_path, filename)
        file_size_mb = file_size_bytes / (1024 * 1024)

        logger.info(f"File uploaded: {filename} ({file_size_mb:.2f}MB)")
        logger.info(f"File checksum: {file_checksum}")

        upload_location = resolve_upload_location(db, current_user, plan, _request_path(request))

        # Check if file already processed by this user in this project
        operation_key = None if transcription_profile_hash else conversion_operation_key(
            docling_preset, image_mode, page_images, describe_images, ocr_images)
        existing_job, reprocess_note = find_duplicate_job(
            db, current_user.id, file_checksum, upload_location,
            transcription_profile_hash=transcription_profile_hash,
            purge_source=purge_source is True, operation_key=operation_key,
            assets_requested=bool(image_options))

        if existing_job:
            logger.info(f"Duplicate file detected! Returning existing job: {existing_job.id}")
            add_tags_to_existing_job(db, existing_job, tag_list)
            return _duplicate_response(
                db, existing_job, upload_location,
                render("DUPLICATE_DOCUMENT", job_id=existing_job.id),
                purge_source, callback_url, tier)

        # Generate job ID for new file
        job_id = uuid4()
        created_at = datetime.utcnow()

        # Determine job name (use provided name or filename)
        job_name = name if name else filename

        # Detect MIME type
        mime_type = file.content_type or "application/octet-stream"

        # Store initial job status in Redis
        redis_client.set_job_status(
            job_id=str(job_id),
            job_type="main",
            status="queued",
            progress=0,
            name=job_name,
        )

        # Set job ownership
        redis_client.set_job_owner(str(job_id), current_user.id)
        redis_client.add_job_to_user(current_user.id, str(job_id))

        # Create Job record in MySQL
        try:
            db_job = Job(
                id=str(job_id),
                user_id=current_user.id,
                filename=filename,
                name=job_name,  # Save user-friendly name
                source_type="file",
                file_size_bytes=file_size_bytes,
                mime_type=mime_type,
                file_checksum=file_checksum,  # Save checksum for deduplication
                status=DBJobStatus.PENDING,
                job_type="MAIN",
                created_at=created_at,
                project_id=upload_location.project_id,
                folder_id=upload_location.folder_id,
                transcription_profile=transcription_profile,
                transcription_profile_hash=transcription_profile_hash,
                callback_url=callback_url,
                service_tier=tier.applied,
            )
            db.add(db_job)
            set_job_tags(db_job, tag_list)
            if purge_source is True:
                save_purge_option(db, db_job)
            if operation_key is not None:
                save_operation_key(db, db_job, operation_key)
            if known_media is not True:  # a document, or a source not known yet
                conversion_assets.save_options(db, db_job, image_mode, page_images, describe_images, ocr_images)
            db.commit()
            logger.info(f"Job {job_id} created in MySQL with name: {job_name} and checksum: {file_checksum}")
        except Exception as e:
            logger.error(f"Error creating job in MySQL: {e}", exc_info=True)
            db.rollback()
            _discard_uncommitted_job(redis_client, current_user.id, str(job_id))
            raise _coded(503, "DATABASE_UNAVAILABLE") from None

        logger.info(f"MAIN JOB created: {job_id} | user: {current_user.username} | source_type: file")

        # Save file to MinIO and temporarily to filesystem
        try:
            from workers.tasks import process_conversion

            # Move the streamed upload to the job's directory (read by the worker)
            temp_file_path = _move_upload_to_job_dir(staging_path, job_id, filename)
            logger.info(f"File saved to filesystem: {temp_file_path}")

            # Save to MinIO (streamed from disk)
            minio_client = get_minio_client()
            minio_object_name = f"uploads/{job_id}/{filename}"
            try:
                await _minio_upload(
                    minio_client,
                    bucket_name=minio_client.bucket_uploads,
                    object_name=minio_object_name,
                    file_path=str(temp_file_path),
                    content_type=file.content_type or "application/octet-stream",
                )
                logger.info(f"File uploaded to MinIO: {minio_object_name}")

                # Update MySQL job with MinIO path
                try:
                    db_job.minio_upload_path = minio_object_name
                    db.commit()
                except Exception as e:
                    logger.warning(f"Failed to update job MinIO path in MySQL: {e}")
                    db.rollback()
            except Exception as e:
                logger.error(f"Failed to upload file to MinIO: {e}")
                # Continue with filesystem fallback

            # Enqueue task
            def enqueue():
                process_conversion.delay(
                    job_id=str(job_id),
                    source_type="file",
                    source=str(temp_file_path),
                    options=options,
                )

            _enqueue_maybe_routed(filename, job_id, temp_file_path, current_user, file_size_bytes, enqueue, options=options,
                                  known_media=known_media, service_tier=tier.applied)
            logger.info(f"MAIN JOB {job_id} enqueued to Celery successfully")

        except ImportError as e:
            logger.error(f"Celery tasks not available: {e}")
            redis_client.set_job_status(
                job_id=str(job_id),
                job_type="main",
                status="failed",
                progress=0,
                error=render("QUEUE_UNAVAILABLE", lang="en")
            )
            # Update MySQL
            try:
                db_job.status = DBJobStatus.FAILED
                db_job.error_message = render("QUEUE_UNAVAILABLE", lang="en")
                db.commit()
            except Exception:
                db.rollback()
            raise _coded(503, "QUEUE_UNAVAILABLE")
        except Exception as e:
            logger.error(f"Error enqueueing job {job_id}: {e}", exc_info=True)
            redis_client.set_job_status(
                job_id=str(job_id),
                job_type="main",
                status="failed",
                progress=0,
                error=str(e)
            )
            # Update MySQL
            try:
                db_job.status = DBJobStatus.FAILED
                db_job.error_message = str(e)
                db.commit()
            except Exception:
                db.rollback()
            raise _coded(500, "JOB_CREATE_FAILED")

        return JobCreatedResponse(
            job_id=job_id,
            status="queued",
            created_at=created_at,
            message=reprocess_note or render("JOB_QUEUED"),
            project=upload_location.project_info(),
            folder=upload_location.folder_info(),
            **_tier_fields(tier),
        )
    finally:
        # Remove the staged upload unless it was moved to the job directory
        staging_path.unlink(missing_ok=True)


def _discard_uncommitted_job(cache, user_id, job_id):
    """No background task may refer to a job whose authoritative commit failed."""
    try:
        cache.delete_job(job_id)
        cache.remove_job_from_user(user_id, job_id)
        cache.client.delete(f"job:{job_id}:owner", f"job:{job_id}:output_format")
    except Exception:
        logger.warning("Could not clean cache for uncommitted job %s", job_id)


def _engine_celery():
    """The Celery app routed work is published with (by task name, see shared/engines/dispatch.py)"""
    from workers.celery_app import celery_app
    return celery_app


def _enqueue_maybe_routed(filename, job_id, file_path, user, file_size_bytes, enqueue,
                          *, options=None, known_media=None, service_tier=None) -> None:
    """
    Send known audio/video through Compute with the durable admission options.
    Unknown sources are classified after download, using their stored snapshot.
    """
    if known_media is not True and not is_media_filename(filename):
        enqueue()
        return
    queue = settings.celery_task_default_queue
    if (options or {}).get("transcriber_provider") == "whisperx":
        # The general document image does not contain WhisperX. Preserve the
        # same dedicated queue even when no Compute route has been configured.
        from workers.tasks import process_conversion
        queue = settings.transcription_queue

        def enqueue():
            process_conversion.apply_async(
                kwargs={"job_id": str(job_id), "source_type": "file",
                        "source": str(file_path), "options": options},
                queue=queue,
            )

    engine_dispatch.submit(
        feature="transcription", job_id=str(job_id), user_id=user.id,
        remote_use=lambda: can_use_remote(user, session_factory=SessionLocal),
        payload=engine_dispatch.transcription_payload(job_id, file_path,
                                                      {**engine_dispatch.DEFAULT_TRANSCRIPTION_OPTIONS, **(options or {})},
                                                      queue),
        today=enqueue, celery=_engine_celery(), media_bytes=file_size_bytes, session_factory=SessionLocal,
        service_tier=service_tier,
    )


TRANSCRIPT_OUTPUT_FORMATS = ["markdown", "vtt", "srt", "txt", "json"]

AUDIO_MIME_TYPES = [
    "audio/mpeg", "audio/mp3", "audio/wav", "audio/wave", "audio/x-wav",
    "audio/m4a", "audio/x-m4a", "audio/mp4", "audio/flac", "audio/ogg",
    "audio/opus", "audio/webm", "audio/wma", "audio/x-ms-wma", "audio/aac", "audio/x-aac",
]
AUDIO_EXTENSIONS = ['.mp3', '.wav', '.m4a', '.flac', '.ogg', '.opus', '.webm', '.wma', '.aac', '.oga', '.spx']

VIDEO_MIME_TYPES = [
    "video/mp4", "video/x-m4v", "video/x-matroska", "video/quicktime", "video/x-msvideo",
    "video/webm", "video/x-ms-wmv", "video/x-flv", "video/mpeg", "video/mp2t", "video/3gpp",
]
VIDEO_EXTENSIONS = ['.mp4', '.m4v', '.mkv', '.mov', '.avi', '.webm', '.wmv', '.flv', '.mpeg', '.mpg', '.ts', '.3gp']


UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1MB


STAGING_MAX_SUFFIX_BYTES = 16


def _upload_staging_path(filename: str, area: str = "uploads") -> Path:
    """
    Temporary location for an upload before its job exists (unique per request).

    Only a short extension is kept (the name is a UUID), so the staging name stays
    far below the 255-byte filename limit even for long sanitized names.
    """
    suffix = Path(filename).suffix
    if len(suffix.encode("utf-8")) > STAGING_MAX_SUFFIX_BYTES:
        suffix = ""
    return Path(settings.temp_storage_path) / area / ".staging" / f"{uuid4()}{suffix}"


def _move_upload_to_job_dir(staging_path: Path, job_id, filename: str) -> Path:
    """Move a streamed upload to {temp}/uploads/{job_id}/, where the worker reads it"""
    temp_dir = Path(settings.temp_storage_path) / "uploads" / str(job_id)
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_file_path = temp_dir / filename
    os.replace(staging_path, temp_file_path)
    return temp_file_path


def _coded(status_code: int, code: str, **params) -> HTTPException:
    """A refusal of the job-creating routes: `{"detail": {"code", "message"}}`.

    The code is for clients; the message is the catalog text in the request language."""
    return api_error(status_code, code, **params)


async def _stream_upload_to_file(file: UploadFile, destination: Path, max_size_mb: int) -> Tuple[int, str]:
    """
    Copy an upload to disk in chunks, enforcing the size limit and computing its SHA256.

    Returns:
        (size in bytes, sha256 hex digest)
    """
    max_bytes = max_size_mb * 1024 * 1024
    hasher = hashlib.sha256()
    size = 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(destination, "wb") as out:
            while chunk := await file.read(UPLOAD_CHUNK_SIZE):
                size += len(chunk)
                if size > max_bytes:
                    raise _coded(413, "FILE_TOO_LARGE", max_size_mb=max_size_mb)
                hasher.update(chunk)
                out.write(chunk)
        if size == 0:
            raise _coded(400, "FILE_EMPTY")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return size, hasher.hexdigest()


# Extension -> accepted leading signatures. Only formats with a fixed signature
# are checked; anything else (HTML, TXT, CSV, media, unknown) goes on as before.
_DOCUMENT_SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".docx": (b"PK\x03\x04",), ".pptx": (b"PK\x03\x04",), ".xlsx": (b"PK\x03\x04",),
    ".odt": (b"PK\x03\x04",), ".ods": (b"PK\x03\x04",), ".odp": (b"PK\x03\x04",),
    ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",), ".ppt": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".rtf": (b"{\\rtf",),
}
# Readers tolerate junk before "%PDF-" in the first 1024 bytes (PDF 1.7 annex H)
_PDF_HEADER_WINDOW = 1024


def _ensure_document_format(path: Path, filename: str) -> None:
    """
    422 INVALID_FILE_FORMAT when the bytes contradict the extension
    (an HTML error page saved as .pdf, say), before any job exists.

    A cut multipart upload never gets here: FastAPI answers it with its own 422
    (`body.file` missing), so the code tells the two apart.
    """
    ext = Path(filename).suffix.lower()
    signatures = _DOCUMENT_SIGNATURES.get(ext)
    if not signatures:
        return
    with open(path, "rb") as f:
        head = f.read(_PDF_HEADER_WINDOW)
    if ext == ".pdf":
        valid = signatures[0] in head
    else:
        valid = head.startswith(signatures)
    if not valid:
        raise _coded(422, "INVALID_FILE_FORMAT", kind=ext[1:].upper())


@router.post("/transcribe", response_model=JobCreatedResponse, summary="Transcrever áudio ou vídeo (STT, legendas VTT/SRT)", responses=job_creation_responses("transcribe"))
async def transcribe_audio(
    file: UploadFile = File(..., description="Arquivo de áudio (MP3, WAV, M4A, FLAC, OGG...) ou vídeo (MP4, MKV, MOV, WEBM, AVI...)"),
    name: Optional[str] = Form(None, description="Nome de identificação (opcional, padrão: nome do arquivo)"),
    tags: Optional[str] = Form(None, description=TAGS_FORM_DESCRIPTION),
    language: Optional[str] = Form(None, description="Código do idioma (ex: 'en', 'pt'). Auto-detectar se não fornecido"),
    include_timestamps: bool = Form(True, description="Incluir marcadores de tempo na transcrição"),
    include_word_timestamps: bool = Form(False, description="Incluir timestamps em nível de palavra (mais detalhado)"),
    output_format: str = Form(
        "markdown",
        description="Formato padrão do resultado em /jobs/{job_id}/result: markdown, vtt, srt, txt ou json",
    ),
    purge_source: bool = Form(
        False,
        description="Apagar o áudio/vídeo enviado quando a transcrição terminar (com sucesso, ou com falha depois das tentativas automáticas); guarda só o texto",
    ),
    callback_url: Optional[str] = Form(None, description=CALLBACK_URL_FORM_DESCRIPTION),
    diarize: Optional[bool] = Form(None, description="Identificar falantes; omitido usa o padrão do provider"),
    min_speakers: Optional[int] = Form(None, ge=1, le=20),
    max_speakers: Optional[int] = Form(None, ge=1, le=20),
    service_tier: Optional[str] = Form("auto", description=service_tiers.DESCRIPTION),
    request: Request = None,
    location: LocationFields = Depends(upload_location_form),
    current_user: User = Depends(require("audio.transcribe")),
    db: Session = Depends(get_db),
):
    """
    Transcrever áudio ou vídeo para texto usando Whisper (STT)

    Aceita áudio ou vídeo (só a faixa de áudio do vídeo é transcrita).
    O job entra na fila própria de transcrição (`ingestify-audio`), consumida por
    workers dedicados, e não disputa vaga com a conversão de documentos.

    ## Autenticação
    Obrigatória: header `X-API-Key: <chave>` ou `Authorization: Bearer <token JWT>`.
    Sem ele a resposta é 401.

    Todos os formatos são gerados: Markdown, legendas WebVTT e SRT, texto puro e
    JSON com segmentos. Escolha o formato em `GET /jobs/{job_id}/result?format=vtt`
    (ou defina o padrão com `output_format`).

    ## Parâmetros:
    - `file`: Arquivo de áudio ou vídeo para transcrição
    - `name`: Nome de identificação opcional
    - `tags`: Tags do job, separadas por vírgula (ex: `focus,aula`)
    - `language`: Código de idioma (ex: 'en', 'pt', 'es'); outro valor: 422 `AUDIO_LANGUAGE_INVALID`. Auto-detecta se não fornecido
    - `include_timestamps`: Adicionar marcadores de tempo [MM:SS] na transcrição
    - `include_word_timestamps`: Adicionar timestamps em cada palavra (mais detalhado)
    - `output_format`: Formato padrão do resultado (`markdown`, `vtt`, `srt`, `txt`, `json`)
    - `purge_source`: Se `true`, apaga o arquivo enviado (disco e MinIO) quando o job
      termina (com sucesso, ou com falha depois das tentativas automáticas); ficam só
      as transcrições. `GET /jobs/{job_id}` informa `source_deleted_at`. `DELETE /jobs/{job_id}` também
      apaga o arquivo de origem e as transcrições

    ## Projeto
    Todo job pertence a um projeto: envie `project` (nome; criado se não existir) ou
    `project_id`, e opcionalmente `folder`/`folder_id`. Uma API key vinculada a um
    projeto dispensa o campo. Sem projeto: 422.

    ## Arquivo repetido
    Reenviar um arquivo idêntico (mesmo SHA-256) que já tem job **não falho** no mesmo
    projeto devolve esse job em vez de criar outro: as tags novas são somadas às dele e o
    `output_format` enviado passa a ser o padrão do resultado. Se o job anterior
    falhou, o reenvio cria um job novo; é assim que se tenta de novo.

    ## Formatos suportados
    - Áudio: MP3, WAV, M4A, FLAC, OGG, OPUS, WEBM, WMA, AAC
    - Vídeo: MP4, M4V, MKV, MOV, AVI, WEBM, WMV, FLV, MPEG, TS, 3GP

    ## Limite de tamanho
    - Áudio: até 50MB (MAX_AUDIO_FILE_SIZE_MB)
    - Vídeo: até 500MB (MAX_VIDEO_FILE_SIZE_MB)

    ## Tempo limite
    Definido pelo worker de transcrição (`TRANSCRIPTION_TIMEOUT_SECONDS`, padrão 3h),
    independente do `CONVERSION_TIMEOUT_SECONDS` dos documentos. Um job que estoura o
    tempo falha sem novas tentativas automáticas.

    ## Retorno
    Retorna imediatamente um `job_id` para consultar o progresso via `/jobs/{job_id}`

    ## Erros
    Toda recusa traz `{"detail": {"code", "message"}}` (lista por status em *Responses*):
    - 401: sem autenticação
    - 413 `FILE_TOO_LARGE`: arquivo acima do limite
    - 422 `UNSUPPORTED_MEDIA_FORMAT`, `INVALID_OUTPUT_FORMAT`, `INVALID_TAGS`,
      `FOLDER_LIMIT`, `PROJECT_REQUIRED`...; `FILE_MISSING` quando o `file` não chegou
    - 503 `TRANSCRIPTION_DISABLED` (transcrição desligada) ou `QUEUE_UNAVAILABLE`

    ## Exemplos:
    ```bash
    curl -X POST http://localhost:8080/transcribe \\
      -H "X-API-Key: $INGESTIFY_API_KEY" \\
      -F "file=@meeting.mp3" \\
      -F "project=Reuniões" \\
      -F "language=pt" \\
      -F "include_timestamps=true"
    ```

    Vídeo com legenda SRT como padrão, tags e descarte do arquivo ao terminar:
    ```bash
    curl -X POST http://localhost:8080/transcribe \\
      -H "Authorization: Bearer $TOKEN" \\
      -F "file=@aula.mp4" \\
      -F "language=pt" \\
      -F "output_format=srt" \\
      -F "tags=focus,aula" \\
      -F "purge_source=true"
    ```

    ## Resultado
    Consulte o status em `/jobs/{job_id}` até `completed` e busque o resultado:
    - `GET /jobs/{job_id}/result`: JSON com markdown e metadados (idioma, duração, device)
    - `GET /jobs/{job_id}/result?format=vtt`: legenda WebVTT (`text/vtt`)
    - `?format=srt`, `?format=txt`, `?format=json`: SRT, texto puro, segmentos
    """
    # Check if audio transcription is enabled
    if not settings.enable_audio_transcription:
        raise _coded(503, "TRANSCRIPTION_DISABLED")

    tag_list = parse_tags_or_422(tags)
    callback_url = _checked_callback_url(callback_url)
    tier = _service_tier(request, current_user, db, service_tier)
    redis_client = get_redis_client()

    filename = sanitize_upload_filename(file.filename)

    output_format = (output_format or "markdown").lower()
    if output_format not in TRANSCRIPT_OUTPUT_FORMATS:
        raise _coded(422, "INVALID_OUTPUT_FORMAT", output_format=output_format,
                     allowed=", ".join(TRANSCRIPT_OUTPUT_FORMATS))

    # Validate media type (audio or video), by MIME type or extension
    mime_type = file.content_type or "application/octet-stream"
    file_ext = filename.lower()[filename.rfind('.'):] if '.' in filename else ''

    is_video = mime_type in VIDEO_MIME_TYPES or (
        file_ext in VIDEO_EXTENSIONS and mime_type not in AUDIO_MIME_TYPES
    )
    is_audio = mime_type in AUDIO_MIME_TYPES or file_ext in AUDIO_EXTENSIONS

    if not is_video and not is_audio:
        raise _coded(422, "UNSUPPORTED_MEDIA_FORMAT", mime_type=mime_type, extension=file_ext)

    media_kind = "video" if is_video else "audio"
    options, transcription_profile, transcription_profile_hash = transcription_admission(
        settings, known_media=True,
        base_options={"language": language, "include_timestamps": include_timestamps,
                      "include_word_timestamps": include_word_timestamps, "output_format": output_format,
                      "media_kind": media_kind, "is_audio": True, "purge_source": purge_source},
        diarize=diarize, min_speakers=min_speakers, max_speakers=max_speakers)
    max_size_mb = settings.max_video_file_size_mb if is_video else settings.max_audio_file_size_mb

    # Where the job goes, decided before anything is written (422/404 here leave no file behind)
    plan = only_existing_for_scoped_key(db, request, prepare_upload_location(db, current_user, request, location))

    # Stream the upload to disk in chunks (size limit + checksum) instead of
    # holding up to max_size_mb in memory
    staging_path = _upload_staging_path(filename, "audio")
    try:
        file_size_bytes, file_checksum = await _stream_upload_to_file(file, staging_path, max_size_mb)
        file_size_mb = file_size_bytes / (1024 * 1024)

        logger.info(f"{media_kind.capitalize()} file uploaded: {filename} ({file_size_mb:.2f}MB, {mime_type})")
        logger.info(f"Audio file checksum: {file_checksum}")

        upload_location = resolve_upload_location(db, current_user, plan, _request_path(request))

        # Check if file already processed by this user in this project
        repeat = transcribe_duplicates.resolve(
            request, db, redis_client, find_duplicate_job, user_id=current_user.id, checksum=file_checksum,
            location=upload_location, profile_hash=transcription_profile_hash,
            asked=transcribe_duplicates.Asked(output_format, tag_list, purge_source is True, callback_url))
        reprocess_note = repeat.note

        if repeat.job:
            logger.info(f"Duplicate audio file detected! Returning existing job: {repeat.job.id}")
            return _duplicate_response(
                db, repeat.job, upload_location,
                render("DUPLICATE_AUDIO", job_id=repeat.job.id),
                repeat.purge_source, repeat.callback_url, tier)

        # Generate job ID for new file
        job_id = uuid4()
        created_at = datetime.utcnow()

        # Determine job name
        job_name = name if name else filename

        # Store initial job status in Redis
        redis_client.set_job_status(
            job_id=str(job_id),
            job_type="main",
            status="queued",
            progress=0,
            name=job_name,
        )

        # Set job ownership
        redis_client.set_job_owner(str(job_id), current_user.id)
        redis_client.add_job_to_user(current_user.id, str(job_id))
        redis_client.set_job_output_format(str(job_id), output_format)

        # Create Job record in MySQL
        try:
            db_job = Job(
                id=str(job_id),
                user_id=current_user.id,
                filename=filename,
                name=job_name,  # Save user-friendly name
                source_type="audio",
                file_size_bytes=file_size_bytes,
                mime_type=mime_type,
                file_checksum=file_checksum,  # Save checksum for deduplication
                status=DBJobStatus.PENDING,
                job_type="MAIN",
                created_at=created_at,
                project_id=upload_location.project_id,
                folder_id=upload_location.folder_id,
                transcription_profile=transcription_profile,
                transcription_profile_hash=transcription_profile_hash,
                callback_url=callback_url,
                service_tier=tier.applied,
            )
            db.add(db_job)
            set_job_tags(db_job, tag_list)
            if purge_source is True:
                # Durable too (not only in the task options): a page retry, a
                # backlog re-run and dedup all read it from the job
                save_purge_option(db, db_job)
            db.commit()
            logger.info(f"Audio transcription job {job_id} created in MySQL with name: {job_name} and checksum: {file_checksum}")
        except Exception as e:
            logger.error(f"Error creating audio job in MySQL: {e}", exc_info=True)
            db.rollback()
            _discard_uncommitted_job(redis_client, current_user.id, str(job_id))
            raise _coded(503, "DATABASE_UNAVAILABLE") from None

        logger.info(f"AUDIO TRANSCRIPTION JOB created: {job_id} | user: {current_user.username}")

        # Save audio file to MinIO and temporarily to filesystem
        try:
            from workers.tasks import process_conversion

            # Move the streamed upload to the job's directory (read by the worker)
            temp_dir = Path(settings.temp_storage_path) / "audio" / str(job_id)
            temp_dir.mkdir(parents=True, exist_ok=True)
            temp_file_path = temp_dir / filename
            os.replace(staging_path, temp_file_path)
            logger.info(f"Audio file saved to filesystem: {temp_file_path}")

            # Save to MinIO (streamed from disk)
            minio_client = get_minio_client()
            minio_object_name = f"audio/{job_id}/{filename}"
            try:
                await _minio_upload(
                    minio_client,
                    bucket_name=minio_client.bucket_audio,
                    object_name=minio_object_name,
                    file_path=str(temp_file_path),
                    content_type=file.content_type or "audio/mpeg",
                )
                logger.info(f"Audio file uploaded to MinIO: {minio_object_name}")

                # Update MySQL job with MinIO path
                try:
                    db_job.minio_upload_path = minio_object_name
                    db.commit()
                except Exception as e:
                    logger.warning(f"Failed to update audio job MinIO path in MySQL: {e}")
                    db.rollback()
            except Exception as e:
                logger.error(f"Failed to upload audio file to MinIO: {e}")
                # Continue with filesystem fallback

            # Enqueue task (use 'file' source type since audio is already saved locally)
            # on the transcription queue, served by the dedicated worker-audio service
            def enqueue():
                process_conversion.apply_async(
                    kwargs=dict(
                        job_id=str(job_id),
                        source_type="file",
                        source=str(temp_file_path),
                        options=options,
                    ),
                    queue=settings.transcription_queue,
                )

            # With a transcription route the job joins the backlog instead (spec 0003);
            # without one, submit() just calls enqueue()
            engine_dispatch.submit(
                feature="transcription", job_id=str(job_id), user_id=current_user.id,
                remote_use=lambda: can_use_remote(current_user, session_factory=SessionLocal),
                payload=engine_dispatch.transcription_payload(job_id, temp_file_path, options,
                                                              settings.transcription_queue),
                today=enqueue, celery=_engine_celery(), media_bytes=file_size_bytes,
                session_factory=SessionLocal, service_tier=tier.applied,
            )
            logger.info(f"AUDIO JOB {job_id} enqueued to Celery successfully")

        except ImportError as e:
            logger.error(f"Celery tasks not available: {e}")
            redis_client.set_job_status(
                job_id=str(job_id),
                job_type="main",
                status="failed",
                progress=0,
                error=render("QUEUE_UNAVAILABLE", lang="en")
            )
            # Update MySQL
            try:
                db_job.status = DBJobStatus.FAILED
                db_job.error_message = render("QUEUE_UNAVAILABLE", lang="en")
                db.commit()
            except Exception:
                db.rollback()
            raise _coded(503, "QUEUE_UNAVAILABLE")
        except Exception as e:
            logger.error(f"Error enqueueing audio job {job_id}: {e}", exc_info=True)
            redis_client.set_job_status(
                job_id=str(job_id),
                job_type="main",
                status="failed",
                progress=0,
                error=str(e)
            )
            # Update MySQL
            try:
                db_job.status = DBJobStatus.FAILED
                db_job.error_message = str(e)
                db.commit()
            except Exception:
                db.rollback()
            raise _coded(500, "JOB_CREATE_FAILED")

        return JobCreatedResponse(
            job_id=job_id,
            status="queued",
            created_at=created_at,
            message=reprocess_note or render("TRANSCRIPTION_JOB_QUEUED"),
            project=upload_location.project_info(),
            folder=upload_location.folder_info(),
            **_tier_fields(tier),
        )
    finally:
        # Remove the staged upload unless it was moved to the job directory
        staging_path.unlink(missing_ok=True)


@router.post("/convert", summary="Converter documento (arquivo, URL, Drive ou Dropbox)", response_model=JobCreatedResponse, responses=job_creation_responses("convert"))
async def convert_document(
    source_type: str = Form(
        ...,
        description="Tipo de fonte: 'file' (upload), 'url' (URL pública), 'gdrive' (Google Drive), 'dropbox' (Dropbox)",
        example="file"
    ),
    source: Optional[str] = Form(
        None,
        description="URL, file_id (Google Drive) ou path (Dropbox). Deixe vazio para upload de arquivo",
        example="https://example.com/document.pdf"
    ),
    file: Optional[UploadFile] = File(
        None,
        description="Arquivo para upload direto (use quando source_type='file')"
    ),
    name: Optional[str] = Form(
        None,
        description="Nome de identificação opcional (padrão: nome do arquivo ou URL)"
    ),
    tags: Optional[str] = Form(None, description=TAGS_FORM_DESCRIPTION),
    docling_preset: Optional[DoclingPresetName] = Form(
        None,
        description="Preset do Docling para PDF: 'fast' (só texto, sem OCR), 'balanced' (com imagens), "
                    "'quality' (com OCR, para PDFs escaneados). Omitido: padrões do servidor (DOCLING_ENABLE_*)",
    ),
    authorization: Optional[str] = Header(
        None,
        description="Autenticação do Ingestify ('Bearer {jwt}'). Nunca é repassada a provedores externos."
    ),
    source_token: Optional[str] = Header(
        None,
        alias="X-Source-Token",
        description="Token OAuth/acesso do provedor (obrigatório para gdrive e dropbox). "
                    "Não vai na mensagem do Celery: o worker o lê de uma chave Redis com TTL e a apaga após o download.",
    ),
    diarize: Optional[bool] = Form(None, description="Identificar falantes; omitido usa o padrão do provider"),
    min_speakers: Optional[int] = Form(None, ge=1, le=20),
    max_speakers: Optional[int] = Form(None, ge=1, le=20),
    language: Optional[str] = Form(None, description="Idioma para áudio/vídeo; omitido detecta automaticamente"),
    include_word_timestamps: Optional[bool] = Form(None),
    purge_source: bool = Form(
        False,
        description=PURGE_SOURCE_FORM_DESCRIPTION,
    ),
    callback_url: Optional[str] = Form(None, description=CALLBACK_URL_FORM_DESCRIPTION),
    image_mode: Literal["none", "referenced"] = Form("none", description=IMAGE_MODE_FORM_DESCRIPTION),
    page_images: bool = Form(False, description=PAGE_IMAGES_FORM_DESCRIPTION),
    describe_images: bool = Form(False, description=DESCRIBE_IMAGES_FORM_DESCRIPTION),
    ocr_images: bool = Form(False, description=OCR_IMAGES_FORM_DESCRIPTION),
    service_tier: Optional[str] = Form("auto", description=service_tiers.DESCRIPTION),
    request: Request = None,
    location: LocationFields = Depends(upload_location_form),
    current_user: User = Depends(require("documents.convert")),
    db: Session = Depends(get_db),
):
    """
    Conversão de documentos para Markdown

    ## Opções de uso:

    ### 1. Upload de arquivo (multipart/form-data)
    - `source_type`: "file"
    - `file`: Selecione o arquivo para upload
    - `source`: Deixe vazio

    ### 2. URL pública
    - `source_type`: "url"
    - `source`: "https://example.com/document.pdf"
    - `file`: Deixe vazio

    ### 3. Google Drive
    - `source_type`: "gdrive"
    - `source`: "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms" (file ID)
    - header `X-Source-Token`: "ya29.a0AfH6SMB..." (OAuth2 token do Google)
    - `file`: Deixe vazio

    ### 4. Dropbox
    - `source_type`: "dropbox"
    - `source`: "/documents/report.pdf" (path do arquivo)
    - header `X-Source-Token`: "sl.B1a2c3..." (access token do Dropbox)

    O header `Authorization` autentica no Ingestify e nunca é repassado ao
    provedor nem colocado na mensagem do Celery (S-01).
    - `file`: Deixe vazio

    ## Projeto (obrigatório) e pasta
    `project` (nome; criado se não existir) ou `project_id`, e opcionalmente
    `folder`/`folder_id`. Uma API key vinculada a um projeto dispensa o campo
    (só sem JWT). Sem projeto: 422. Um arquivo repetido só é reaproveitado
    dentro do mesmo projeto.

    ## Arquivos de origem (`purge_source`)
    Com `purge_source=true` os arquivos de origem (o enviado, ou o baixado da URL,
    e os PDFs por página) são apagados quando o job termina: `completed`, ou
    `failed`/`partial` depois das tentativas automáticas. O resultado fica. Mesmas
    regras de `/upload` (inclusive para arquivo repetido).
    Para apagar depois: `DELETE /jobs/{job_id}/source`

    ## Imagens (`image_mode`, `page_images`)
    `image_mode=referenced` guarda cada figura como PNG e o markdown passa a
    referenciá-la (`![Image](/jobs/{job_id}/assets/{name})`); `page_images=true`
    renderiza cada página do PDF. A lista sai em `assets` de
    `GET /jobs/{job_id}/result` e cada imagem em `GET /jobs/{job_id}/assets/{name}`.
    Mesmas regras de `/upload` (retenção com purge_source, deduplicação).

    ## Descrição e OCR das figuras (`describe_images`, `ocr_images`)
    `describe_images=true` descreve cada figura com o Florence-2 (descrições em inglês);
    `ocr_images=true` lê o texto dentro dela. O texto entra no markdown, num blockquote
    logo depois da figura, e o job só termina depois disso. Mesmas regras de `/upload`.

    ## Preset (`docling_preset`)
    `fast`, `balanced` ou `quality`, como em `/upload`. Omitido: padrões do servidor.

    ## Formatos suportados
    PDF, DOCX, DOC, HTML, PPTX, XLSX, RTF, ODT

    ## Retorno
    Retorna imediatamente um `job_id` para consultar o progresso via `/jobs/{job_id}`
    """
    redis_client = get_redis_client()
    if not isinstance(source_token, str):  # called directly (tests): the Header() default
        source_token = None

    # Validate source_type
    if source_type not in ["file", "url", "gdrive", "dropbox"]:
        raise _coded(400, "INVALID_SOURCE_TYPE", source_type=source_type)

    # Validate file upload
    if source_type == "file" and not file:
        raise _coded(400, "FILE_REQUIRED")

    # For uploads the worker reads the file saved by the API. Never forward a
    # client-supplied `source`, otherwise it is used as a path on the worker.
    if source_type == "file":
        source = None

    # Validate source for non-file types
    if source_type != "file" and not source:
        raise _coded(400, "SOURCE_REQUIRED", source_type=source_type)

    tag_list = parse_tags_or_422(tags)
    callback_url = _checked_callback_url(callback_url)
    tier = _service_tier(request, current_user, db, service_tier)

    known_media = media_input_kind(sanitize_upload_filename(file.filename), file.content_type) if file else None
    image_mode, page_images = _image_options(image_mode, page_images)
    describe_images, ocr_images = _figure_options(describe_images, ocr_images)
    image_options = conversion_assets.requested_options(image_mode, page_images, describe_images, ocr_images)
    from fastapi.params import Body, Param

    if isinstance(docling_preset, (Param, Body)):  # called directly (tests): the Form() default
        docling_preset = None
    base_options = {**({"docling_preset": docling_preset} if docling_preset else {}), **image_options}
    options, transcription_profile, transcription_profile_hash = transcription_admission(
        settings, known_media=known_media, base_options=base_options or None, language=language,
        diarize=diarize, min_speakers=min_speakers, max_speakers=max_speakers,
        include_word_timestamps=include_word_timestamps)

    # The provider's own token, in its own header (S-01: the Ingestify JWT in
    # Authorization authenticates here and is never forwarded anywhere)
    if source_type in ["gdrive", "dropbox"] and not source_token:
        raise _coded(400, "SOURCE_TOKEN_REQUIRED")

    # Where the job goes, decided before anything is written (422/404 here leave no file behind)
    plan = prepare_upload_location(db, current_user, request, location)

    # Stream the uploaded file (if any) to disk in chunks (size limit + checksum)
    staging_path = None
    try:
        filename = None
        file_size_bytes = 0
        mime_type = None
        file_checksum = None

        if file:
            filename = sanitize_upload_filename(file.filename)
            mime_type = file.content_type or "application/octet-stream"

            # Rejects empty uploads (400) and files over the limit (413)
            staging_path = _upload_staging_path(filename)
            file_size_bytes, file_checksum = await _stream_upload_to_file(file, staging_path, settings.max_file_size_mb)
            _ensure_document_format(staging_path, filename)
            file_size_mb = file_size_bytes / (1024 * 1024)

            logger.info(f"File uploaded: {filename} ({file_size_mb:.2f}MB)")
            logger.info(f"File checksum: {file_checksum}")

        upload_location = resolve_upload_location(db, current_user, plan, _request_path(request))
        reprocess_note = None

        if file_checksum:
            # Check if file already processed by this user in this project
            # (a failed job does not count: sending the file again is the retry)
            existing_job, reprocess_note = find_duplicate_job(
                db, current_user.id, file_checksum, upload_location,
                transcription_profile_hash=transcription_profile_hash,
                purge_source=purge_source is True,
                operation_key=None if transcription_profile_hash else conversion_operation_key(
                    docling_preset, image_mode, page_images, describe_images, ocr_images),
                assets_requested=bool(image_options))

            if existing_job:
                logger.info(f"Duplicate file detected! Returning existing job: {existing_job.id}")
                add_tags_to_existing_job(db, existing_job, tag_list)
                return _duplicate_response(
                    db, existing_job, upload_location,
                    render("DUPLICATE_DOCUMENT", job_id=existing_job.id),
                    purge_source, callback_url, tier)

        # Generate job ID for new conversion
        job_id = uuid4()
        created_at = datetime.utcnow()

        # Determine job name (use provided name or auto-detect)
        if name:
            job_name = name
        elif filename:
            job_name = filename
        elif source:
            # Extract name from URL or path
            if source_type == "url":
                job_name = source.split('/')[-1] or source
            else:
                job_name = source.split('/')[-1] or source
        else:
            job_name = f"Job {job_id}"

        # Store initial job status in Redis
        redis_client.set_job_status(
            job_id=str(job_id),
            job_type="main",
            status="queued",
            progress=0,
            name=job_name,
        )

        # Set job ownership
        redis_client.set_job_owner(str(job_id), current_user.id)
        redis_client.add_job_to_user(current_user.id, str(job_id))

        # Create Job record in MySQL
        try:
            db_job = Job(
                id=str(job_id),
                user_id=current_user.id,
                filename=filename or job_name,
                name=job_name,  # Save user-friendly name
                source_type=source_type,
                source_url=source if source_type != "file" else None,
                service_tier=tier.applied,
                file_size_bytes=file_size_bytes if file_size_bytes > 0 else None,
                mime_type=mime_type,
                file_checksum=file_checksum,  # Save checksum for deduplication (only for file uploads)
                status=DBJobStatus.PENDING,
                job_type="MAIN",
                created_at=created_at,
                project_id=upload_location.project_id,
                folder_id=upload_location.folder_id,
                transcription_profile=transcription_profile,
                transcription_profile_hash=transcription_profile_hash,
                callback_url=callback_url,
            )
            db.add(db_job)
            set_job_tags(db_job, tag_list)
            if purge_source is True:
                save_purge_option(db, db_job)
            if file_checksum and not transcription_profile_hash:
                save_operation_key(db, db_job, conversion_operation_key(
                    docling_preset, image_mode, page_images, describe_images, ocr_images))
            if known_media is not True:  # a document, or a source not known yet
                conversion_assets.save_options(db, db_job, image_mode, page_images, describe_images, ocr_images)
            db.commit()
            checksum_info = f" and checksum: {file_checksum}" if file_checksum else ""
            logger.info(f"Job {job_id} created in MySQL with name: {job_name} (source_type: {source_type}){checksum_info}")
        except Exception as e:
            logger.error(f"Error creating job in MySQL: {e}", exc_info=True)
            db.rollback()
            _discard_uncommitted_job(redis_client, current_user.id, str(job_id))
            raise _coded(503, "DATABASE_UNAVAILABLE") from None

        logger.info(f"MAIN JOB created: {job_id} | user: {current_user.username} | source_type: {source_type}")

        # Enqueue Celery task
        try:
            from workers.tasks import process_conversion
            import os
            from pathlib import Path

            # Prepare task arguments
            task_kwargs = {
                "job_id": str(job_id),
                "source_type": source_type,
                "source": source,
                "options": options,
            }

            # The provider's token never travels in the task (broker, result backend,
            # redeliveries): the worker reads it from a short-lived key (S-01)
            if source_type in ["gdrive", "dropbox"]:
                if not redis_client.set_source_token(str(job_id), source_token):
                    raise RuntimeError("could not hand the source token to the worker")

            # Save file to MinIO and temporarily to filesystem if uploaded
            if staging_path:
                # Move the streamed upload to the job's directory (read by the worker)
                temp_file_path = _move_upload_to_job_dir(staging_path, job_id, filename)
                task_kwargs["source"] = str(temp_file_path)
                logger.info(f"File saved to filesystem: {temp_file_path}")

                # Save to MinIO (streamed from disk)
                minio_client = get_minio_client()
                minio_object_name = f"uploads/{job_id}/{filename}"
                try:
                    await _minio_upload(
                        minio_client,
                        bucket_name=minio_client.bucket_uploads,
                        object_name=minio_object_name,
                        file_path=str(temp_file_path),
                        content_type=mime_type or "application/octet-stream",
                    )
                    logger.info(f"File uploaded to MinIO: {minio_object_name}")

                    # Update MySQL job with MinIO path
                    try:
                        db_job.minio_upload_path = minio_object_name
                        db.commit()
                    except Exception as e:
                        logger.warning(f"Failed to update job MinIO path in MySQL: {e}")
                        db.rollback()
                except Exception as e:
                    logger.error(f"Failed to upload file to MinIO: {e}")
                    # Continue with filesystem fallback

            # Enqueue task
            def enqueue():
                process_conversion.delay(**task_kwargs)

            if staging_path:
                _enqueue_maybe_routed(filename, job_id, task_kwargs["source"], current_user, file_size_bytes,
                                      enqueue, options=options, known_media=known_media,
                                      service_tier=tier.applied)
            else:
                enqueue()  # URL / Drive / Dropbox: audio is only recognised once the worker downloads it
            logger.info(f"MAIN JOB {job_id} enqueued to Celery successfully")

        except ImportError as e:
            logger.error(f"Celery tasks not available: {e}")
            redis_client.set_job_status(
                job_id=str(job_id),
                job_type="main",
                status="failed",
                progress=0,
                error=render("QUEUE_UNAVAILABLE", lang="en")
            )
            # Update MySQL
            try:
                db_job.status = DBJobStatus.FAILED
                db_job.error_message = render("QUEUE_UNAVAILABLE", lang="en")
                db.commit()
            except Exception:
                db.rollback()
            raise _coded(503, "QUEUE_UNAVAILABLE")
        except Exception as e:
            logger.error(f"Error enqueueing job {job_id}: {e}", exc_info=True)
            redis_client.set_job_status(
                job_id=str(job_id),
                job_type="main",
                status="failed",
                progress=0,
                error=str(e)
            )
            # Update MySQL
            try:
                db_job.status = DBJobStatus.FAILED
                db_job.error_message = str(e)
                db.commit()
            except Exception:
                db.rollback()
            raise _coded(500, "JOB_CREATE_FAILED")

        return JobCreatedResponse(
            job_id=job_id,
            status="queued",
            created_at=created_at,
            message=reprocess_note or render("JOB_QUEUED"),
            project=upload_location.project_info(),
            folder=upload_location.folder_info(),
            **_tier_fields(tier),
        )
    finally:
        # Remove the staged upload unless it was moved to the job directory
        if staging_path:
            staging_path.unlink(missing_ok=True)


def _job_location_refs(db: Session, job: Optional[Job]) -> dict:
    """`project` / `folder` of a job as {id, name} (None when it has none)."""
    project = db.get(Project, job.project_id) if job is not None and job.project_id else None
    folder = db.get(Folder, job.folder_id) if job is not None and job.folder_id else None
    return {
        "project": {"id": project.id, "name": project.name} if project else None,
        "folder": {"id": folder.id, "name": folder.name} if folder else None,
    }


def _job_status_with_db_fallback(redis_client, job_id: str, owned_job: Optional[Job]):
    """Redis holds live progress; an expired cache must not hide a durable job.

    A child may be authorized by its parent's row, which is never its status.
    """
    full = owned_job is not None and getattr(owned_job, 'source_type', None) == 'image' and owned_job.configuration_row and owned_job.configuration_row.options.get('mode') in ('full', 'faces')
    status = None if full else redis_client.get_job_status(job_id)
    if owned_job is None or owned_job.id != job_id:
        return status
    if status and owned_job.status not in (DBJobStatus.COMPLETED, DBJobStatus.PARTIAL, DBJobStatus.FAILED, DBJobStatus.CANCELLED):
        return status
    return {
        **(status or {}),
        "type": (getattr(owned_job, "job_type", None) or "main").lower(),
        "status": owned_job.status.value,
        "progress": 100 if owned_job.status == DBJobStatus.COMPLETED else (getattr(owned_job, "progress", None) or 0),
        "error": getattr(owned_job, "error_message", None),
    }

@router.get("/jobs/{job_id}", summary="Estado do job", response_model=JobStatusResponse)
def get_job_status(
    job_id: str,
    current_user: User = Depends(get_current_active_user),
    owned_job: Optional[Job] = Depends(_job_read),
    db: Session = Depends(get_db),
    page_limit: Optional[int] = None,
    page_offset: int = 0,
):
    """
    Consultar status de qualquer tipo de job (main, split, page, merge)

    ## Pagination for pages list:
    - `page_limit`: Maximum number of pages to return (default: all pages)
    - `page_offset`: Number of pages to skip (default: 0)

    Example: GET /jobs/{job_id}?page_limit=50&page_offset=0

    ## Permissões:
    - Apenas o dono do job (verificado no MySQL) pode consultá-lo.
      Jobs de outros usuários retornam 404.
    """
    redis_client = get_redis_client()

    # Ownership já validada em authorized(Job) (MySQL como fonte da verdade)

    # Get job status from Redis (real-time data)
    status_data = _job_status_with_db_fallback(redis_client, job_id, owned_job)

    if owned_job is not None and owned_job.id == job_id:
        from shared.live.lifecycle import available
        from shared.models import LiveSession
        if available(db):
            live = db.get(LiveSession, job_id)
            if live is not None:
                status_data = {"type": "main", "status": owned_job.status.value,
                    "progress": 100 if live.state == "completed" else 0,
                    "error": live.error_code, "transcribed_seconds": live.audio_samples / 16000}
    if not status_data:
        raise HTTPException(status_code=404, detail=job_not_found_or_expired_detail())

    # Get job metadata from MySQL (child jobs não possuem linha própria)
    db_job = owned_job if (owned_job is not None and owned_job.id == job_id) else None

    # Parse timestamps
    started_at = None
    completed_at = None
    created_at = datetime.utcnow()  # Default

    if db_job:
        created_at = db_job.created_at
        started_at = db_job.started_at
        completed_at = db_job.completed_at
    else:
        # Fallback to Redis timestamps
        if "started_at" in status_data and status_data["started_at"]:
            started_at = datetime.fromisoformat(status_data["started_at"])
        if "completed_at" in status_data and status_data["completed_at"]:
            completed_at = datetime.fromisoformat(status_data["completed_at"])

    # Get job type (convert to lowercase for schema validation)
    job_type = status_data.get("type", "main").lower()

    # Build response based on job type
    from shared.image_analysis import progress as image_progress
    response_data = {
        "job_id": job_id,
        "type": job_type,
        "status": status_data.get("status", "unknown"),
        "kind": "image" if owned_job and getattr(owned_job, "source_type", None) == "image" else None,
        "configuration": job_configuration(owned_job),
        "image_analysis": image_progress(db, job_id) if owned_job and getattr(owned_job, "source_type", None) == "image" else None,
        "progress": status_data.get("progress", 0),
        "created_at": created_at,
        "started_at": started_at,
        "completed_at": completed_at,
        "error": status_data.get("error"),
        # Workers rewrite the Redis status without the name, so MySQL (where
        # /upload, /convert and /transcribe store it) is the fallback.
        "name": status_data.get("name") or (
            owned_job.name if owned_job is not None and str(owned_job.id) == job_id else None
        ),
        "tags": owned_job.tags if owned_job is not None and str(owned_job.id) == job_id else [],
        # Source files (original + split page PDFs): do they still exist, when were
        # they deleted (purge_source / DELETE /jobs/{id}/source), and may
        # DELETE /jobs/{id}/source run now (all from the DB, never from Redis)
        "source_available": source_available(db_job),
        "source_deleted_at": source_deleted_at(db_job),
        "source_deletable": bool(db_job is not None and source_available(db_job)
                                 and not has_pending_work(db, db_job)),
        # Image assets (image_mode / page_images): still downloadable, and when the
        # beat deletes them (purge_source + ASSET_RETENTION_SECONDS), from the DB
        "assets_available": conversion_assets.assets_available(db_job),
        "assets_expire_at": conversion_assets.assets_expire_at(db_job),
        # Completion webhook (callback_url): host and delivery state, MAIN jobs only
        "webhook": webhooks.public_state(db_job) if db_job is not None and job_type == "main" else None,
        # Children have no row of their own: they inherit the MAIN job's location
        **_job_location_refs(db, owned_job),
        # Applied service tier (spec 0025); children show the MAIN job's, which they run at
        "service_tier": service_tiers.of(owned_job.service_tier) if owned_job is not None else None,
    }

    # Add parent_job_id for child jobs (split, page, merge)
    if "parent_job_id" in status_data:
        response_data["parent_job_id"] = status_data["parent_job_id"]

    # Add page_number for page jobs
    if "page_number" in status_data:
        response_data["page_number"] = status_data["page_number"]

    # Transcription progress in media time (set by the audio worker as it goes)
    for field in ("transcribed_seconds", "media_duration", "phase"):
        if status_data.get(field) is not None:
            response_data[field] = status_data[field]

    # Routed work only (spec 0003): local or cloud, and why it still waits
    if db_job is not None:
        try:
            engine, queue_reason = engine_dispatch.job_signal(db, job_id)
        except Exception as e:  # informative; never fail the status over it
            logger.warning(f"Could not read the dispatch state of job {job_id}: {e}")
            db.rollback()
            engine, queue_reason = None, None
        response_data["engine"] = engine
        response_data["queue_reason"] = queue_reason

    # Add child jobs info for main jobs
    if job_type == "main":
        # Get total_pages from MySQL first, fallback to Redis
        total_pages = None
        pages_completed = 0
        pages_failed = 0

        if db_job and db_job.total_pages:
            total_pages = db_job.total_pages
            pages_completed = db_job.pages_completed or 0
            pages_failed = db_job.pages_failed or 0
        elif not response_data.get("image_analysis"):
            # Fallback to Redis
            total_pages = redis_client.get_job_pages_total(job_id)
            if total_pages:
                pages_completed = redis_client.count_completed_page_jobs(job_id)
                pages_failed = redis_client.count_failed_page_jobs(job_id)

        if total_pages:
            response_data["total_pages"] = total_pages

            # Add detailed page status for each page
            pages_status_dict = {}  # Use dict for fast lookup by page number

            # Try MySQL first with pagination
            query = db.query(Page).filter(Page.job_id == job_id).order_by(Page.page_number)

            if page_limit is not None:
                query = query.limit(page_limit).offset(page_offset)

            db_pages = query.all()

            if db_pages:
                # Use MySQL data
                for db_page in db_pages:
                    # Map database status to schema status
                    status_map = {
                        DBJobStatus.PENDING: "pending",
                        DBJobStatus.PROCESSING: "processing",
                        DBJobStatus.COMPLETED: "completed",
                        DBJobStatus.FAILED: "failed",
                        DBJobStatus.CANCELLED: "failed",
                    }
                    page_status = status_map.get(db_page.status, "pending")

                    # No fabricated ids: a page row without `page_job_id` has no
                    # page job to address, and inventing one ("page-3") both
                    # failed schema validation (500) and pointed callers at a
                    # URL that 404s. `None` says what is true; the URL falls back
                    # to the by-page-number route, which is real either way.
                    pages_status_dict[db_page.page_number] = {
                        "page_number": db_page.page_number,
                        "job_id": db_page.page_job_id,
                        "status": page_status,
                        "url": (
                            f"/jobs/{db_page.page_job_id}/result"
                            if db_page.page_job_id
                            else f"/jobs/{job_id}/pages/{db_page.page_number}/result"
                        ),
                        "error_message": db_page.error_message,
                        "retry_count": db_page.retry_count or 0,
                    }
            else:
                # Fallback to Redis
                page_job_ids = redis_client.get_page_jobs(job_id)
                for page_job_id in page_job_ids:
                    page_status_data = redis_client.get_job_status(page_job_id)
                    if page_status_data:
                        page_num = page_status_data.get("page_number", 0)
                        pages_status_dict[page_num] = {
                            "page_number": page_num,
                            "job_id": page_job_id,
                            "status": page_status_data.get("status", "pending"),
                            "url": f"/jobs/{page_job_id}/result",
                            "error_message": page_status_data.get("error"),
                            "retry_count": 0,  # Redis doesn't track retry count
                        }

            # Build complete pages list with placeholders
            # If pagination is enabled, only include pages in the requested range
            if page_limit is not None:
                start_page = page_offset + 1
                end_page = min(page_offset + page_limit, total_pages)
            else:
                start_page = 1
                end_page = total_pages

            pages_status_list = []
            for page_num in range(start_page, end_page + 1):
                if page_num in pages_status_dict:
                    pages_status_list.append(pages_status_dict[page_num])
                else:
                    # Placeholder for pages the split task has not created yet.
                    # `job_id` stays None - there is no page job to point at.
                    pages_status_list.append({
                        "page_number": page_num,
                        "job_id": None,
                        "status": "queued",
                        "url": f"/jobs/{job_id}/pages/{page_num}/result",
                        "error_message": None,
                        "retry_count": 0,
                    })

            # Only recalculate counts if not already set from database
            # (pagination would make these counts wrong)
            if not db_job or not db_job.total_pages:
                pages_completed = sum(1 for p in pages_status_list if p["status"] == "completed")
                pages_failed = sum(1 for p in pages_status_list if p["status"] == "failed")

            response_data["pages_completed"] = pages_completed
            response_data["pages_failed"] = pages_failed
            response_data["pages"] = pages_status_list

        # Add child jobs information
        if "child_job_ids" in status_data and status_data["child_job_ids"]:
            child_jobs_data = status_data["child_job_ids"]
            response_data["child_jobs"] = ChildJobs(
                split_job_id=child_jobs_data.get("split_job_id"),
                page_job_ids=child_jobs_data.get("page_job_ids", []),
                merge_job_id=child_jobs_data.get("merge_job_id"),
            )

    return JobStatusResponse(**response_data)


@router.delete("/jobs/{job_id}", summary="Excluir job")
async def delete_job(
    job_id: str,
    current_user: User = Depends(get_current_active_user),
    owned_job: Optional[Job] = Depends(authorized(Job, "jobs.delete")),
    db: Session = Depends(get_db),
):
    """
    Deletar job e todos os seus dados associados

    Remove completamente um job do sistema, incluindo:
    - Metadados do MySQL (job e pages)
    - Conteúdo do Elasticsearch (markdown)
    - Status temporário do Redis
    - O arquivo original (documento, áudio ou vídeo) no MinIO e as cópias locais
    - Para transcrições: as transcrições guardadas no MinIO

    **Atenção:** Esta operação é irreversível!

    ## Para jobs MAIN com páginas:
    - Deleta o job principal
    - Deleta todos os jobs filhos (split, pages, merge)
    - Deleta todos os registros de páginas
    - Remove todo o conteúdo markdown

    ## Permissões:
    - Apenas o dono do job (verificado no MySQL) pode deletá-lo

    ## Retorno:
    - 200: Job deletado com sucesso
    - 404: Job não encontrado (também retornado quando o job pertence a outro
      usuário, para não expor a existência do recurso)
    """
    redis_client = get_redis_client()

    # Try to get ES client (may fail if ES is not available)
    es_client = None
    try:
        es_client = get_es_client()
    except Exception as e:
        logger.info(f"Elasticsearch not available: {e}")

    # Ownership já validada em authorized(Job) (MySQL como fonte da verdade)
    status_data = redis_client.get_job_status(job_id)

    # Linha própria no MySQL (jobs filhos não são persistidos)
    db_job = owned_job if (owned_job is not None and owned_job.id == job_id) else None

    if not status_data and not db_job:
        raise HTTPException(status_code=404, detail=job_not_found_detail())

    # Revoke under the same SQL lock order as strict finalization, before any
    # external cleanup. Late writes cannot publish or recreate caches afterward.
    if db_job:
        from shared.live.lifecycle import available, terminate
        from shared.live.store import LiveStore
        if available(db):
            from shared.models import LiveSession
            if db.get(LiveSession, job_id) is not None:
                db.rollback()
                terminate(job_id, "cancelled", "LIVE_JOB_DELETED",
                          LiveStore(redis_client.client, settings.live_worker_id), redis_client)

    logger.info(f"Deleting job {job_id} for user {current_user.username}")

    if owned_job and getattr(owned_job, 'source_type', None) == 'image':
        from shared.models import ImageAnalysisRun, ImageAnalysisSubmission
        db.query(Job).filter_by(id=job_id).populate_existing().with_for_update().first()
        full_run = db.query(ImageAnalysisRun).filter_by(job_id=job_id).with_for_update().first()
        # Idempotency-Key rows point at full jobs and, since the single operations
        # honour the key too, at describe/ocr/analyze jobs: both are tombstoned, so
        # the key answers 410 and is released once the purge has run
        submissions = db.query(ImageAnalysisSubmission).filter_by(job_id=job_id).all()
        if full_run:
            full_run.fence += 1
            full_run.cancel_requested = True
            full_run.status = 'cancelled'
            full_run.holder = None
        for submission in submissions:
            submission.deleted_at = datetime.utcnow()
            submission.purge_after = datetime.utcnow() + timedelta(seconds=960)
        if full_run or submissions:
            db.commit()

    # 1. Delete from Elasticsearch (if available)
    if es_client:
        try:
            if db_job.source_type == "image":
                from shared.models import ImageAnalysisRun, ImageAnalysisStep, JobDatalakeExport, JobDatalakePartition
                for model in (ImageAnalysisStep, ImageAnalysisRun, JobDatalakePartition, JobDatalakeExport):
                    db.query(model).filter_by(job_id=job_id).delete()
            # Delete main job result
            es_client.delete_job_result(job_id)

            # Delete all page results
            es_client.delete_all_page_results(job_id)

            logger.info(f"Deleted job {job_id} from Elasticsearch")
        except Exception as e:
            # ES may not be available - that's OK
            logger.info(f"Failed to delete job {job_id} from Elasticsearch: {e}")
    else:
        logger.info(f"Elasticsearch not available, skipping content deletion for job {job_id}")

    # The original (document, audio or video) in the bucket it really lives in
    # (`uploads/...` or `audio/...`), and its local copies
    if db_job:
        try:
            delete_source(db, db_job, get_minio_client)
        except Exception as e:
            db.rollback()
            logger.warning(f"Failed to delete the original of job {job_id}: {e}")

    # Image assets of a document conversion (assets/{job_id}/ in the results bucket)
    if db_job and db_job.source_type != "image":
        try:
            storage = get_minio_client()
            storage.delete_folder(storage.bucket_results, conversion_assets.asset_prefix(job_id))
            # describe_images / ocr_images: temporary figure PNGs + pending.json
            from shared.figure_descriptions import figure_prefix

            storage.delete_folder(storage.bucket_results, figure_prefix(job_id))
        except Exception as e:
            logger.warning(f"Failed to delete the image assets of job {job_id}: {e}")

    # Transcriptions: the stored transcript formats
    if db_job and db_job.source_type == "audio":
        try:
            minio_client = get_minio_client()
            minio_client.delete_folder(minio_client.bucket_audio, f"transcripts/{job_id}/")
        except Exception as e:
            logger.warning(f"Failed to delete audio objects of job {job_id} from MinIO: {e}")

    if db_job and db_job.source_type == "image":
        try:
            storage = get_minio_client()
            storage.delete_folder(storage.bucket_results, f"images/{job_id}/")
            storage.delete_folder(storage.bucket_results, f"datalake/{job_id}/")
        except Exception:
            logger.warning("Image purge deferred: job=%s", job_id)
        shutil.rmtree(Path(settings.temp_storage_path) / "images" / job_id, ignore_errors=True)

    # 2. Delete from MySQL
    try:
        if db_job:
            # Get all child jobs (split, page, merge) to delete them too
            child_jobs = db.query(Job).filter(Job.parent_job_id == job_id).all()

            # Delete all pages associated with this job
            db.query(Page).filter(Page.job_id == job_id).delete()

            # Delete child jobs
            for child_job in child_jobs:
                db.delete(child_job)

            # Delete live facts together with the job (schema FK also cascades).
            if available(db):
                db.query(LiveSession).filter(LiveSession.job_id == job_id).delete()
            # The statistics rollup recomputes the job's day on its next round
            user_stats_rollup.mark_job_day(db, db_job.user_id, db_job.created_at)
            # Delete main job
            db.delete(db_job)
            db.commit()

            logger.info(f"Deleted job {job_id} and {len(child_jobs)} child jobs from MySQL")
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to delete job {job_id} from MySQL: {e}")
        raise _coded(500, "JOB_DELETE_DB_FAILED")

    # 3. Delete from Redis
    try:
        # Get child job IDs from Redis
        child_job_ids_data = status_data.get("child_job_ids", {}) if status_data else {}

        # Delete page jobs
        page_job_ids = child_job_ids_data.get("page_job_ids", [])
        for page_job_id in page_job_ids:
            redis_client.delete_job(page_job_id)

        # Delete split job
        split_job_id = child_job_ids_data.get("split_job_id")
        if split_job_id:
            redis_client.delete_job(split_job_id)

        # Delete merge job
        merge_job_id = child_job_ids_data.get("merge_job_id")
        if merge_job_id:
            redis_client.delete_job(merge_job_id)

        # Delete main job
        redis_client.delete_job(job_id)

        # Remove from user's job list
        redis_client.remove_job_from_user(current_user.id, job_id)

        logger.info(f"Deleted job {job_id} from Redis")
    except Exception as e:
        logger.warning(f"Failed to delete job {job_id} from Redis: {e}")

    return {
        "message": render("JOB_DELETED"),
        "job_id": job_id,
        "deleted_at": datetime.utcnow().isoformat()
    }


@router.delete("/jobs/{job_id}/source", response_model=SourceDeletedResponse,
               summary="Apagar o arquivo original do job")
async def delete_job_source(
    job_id: str,
    owned_job: Optional[Job] = Depends(authorized(Job, "jobs.delete")),
    db: Session = Depends(get_db),
):
    """
    Apaga os arquivos de origem de um job — o arquivo enviado (documento, áudio
    ou vídeo) e os PDFs por página de um PDF dividido — mantendo o job e o
    resultado (markdown, markdown por página, transcrições).

    Remove os objetos no MinIO (`uploads/...` ou `audio/...`, e `pages/{job_id}/`)
    e as cópias locais, e grava quando isso aconteceu. Depois disso
    `GET /jobs/{job_id}` responde `source_available: false` e `source_deleted_at`,
    `GET /jobs/{job_id}/pages/{n}/pdf` responde 410 `SOURCE_PURGED` e o retry de
    página responde 409 `SOURCE_NOT_AVAILABLE`.

    Job de imagem (`/images/*`): apaga toda cópia guardada da imagem original — a
    cópia local de processamento, o original e a prévia normalizada da análise
    completa/facial (`images/{job_id}/source` e `images/{job_id}/preview/` no bucket
    de resultados) e a imagem embutida no resultado guardado (`image.image_base64`
    passa a null); o resultado da inferência fica.

    Para apagar automaticamente quando o job terminar, envie `purge_source=true` em
    `/upload`, `/convert`, `/transcribe` ou em qualquer rota `/images/*`.

    Conversão com imagens (`image_mode=referenced`, `page_images=true`): apaga também
    as imagens extraídas e as páginas renderizadas (`assets_deleted: true`); depois
    disso `GET /jobs/{job_id}/assets/{name}` responde 410 `SOURCE_PURGED`. Com
    `purge_source=true` elas não somem no fim do job (ficam `ASSET_RETENTION_SECONDS`
    para o cliente baixar); esta rota as apaga antes do prazo, mesmo que o original já
    tenha sido apagado.

    ## Retorno
    - 200: `{"job_id": "...", "source_deleted": true, "source_deleted_at": "...", "assets_deleted": false}`
    - 404: job inexistente, de outro usuário, ou sem arquivos de origem nem imagens
    - 409: `{"code": "JOB_STILL_PROCESSING"}`: o job ainda está na fila ou em processamento,
      espera um retry automático, ou tem página na fila/em processamento (retry de página)
    - 503: `{"code": "SOURCE_DELETE_FAILED"}`: o armazenamento recusou; o que não foi
      apagado continua referenciado (chamar de novo termina)
    """
    from shared import error_catalog

    # Child jobs (split/page/merge) are authorized by their parent's row, but
    # have no original of their own
    db_job = owned_job if (owned_job is not None and owned_job.id == job_id) else None
    if db_job is not None:
        # Same row lock as the page retry and the worker purge: held from the check
        # below until delete_source's single commit, after every file is gone
        db_job = lock_job(db, job_id)
    has_source = db_job is not None and source_available(db_job)
    has_assets = db_job is not None and conversion_assets.assets_available(db_job)
    if not (has_source or has_assets):
        db.rollback()
        raise _coded(404, "SOURCE_NOT_FOUND")

    # Anything queued or running may still read the original: the MAIN job
    # (also while a Celery retry waits, PENDING), or a page (retry included)
    if has_pending_work(db, db_job, locked=True):
        db.rollback()
        raise HTTPException(status_code=409, detail=error_catalog.detail("JOB_STILL_PROCESSING"))

    assets_deleted = False
    try:
        if has_assets:
            # Assets first, committed on their own: once they are gone from MinIO
            # `assets_deleted_at` is recorded (410 from then on), whatever happens
            # to the source below. Calling again finishes what is left.
            assets_deleted = conversion_assets.delete_assets(db, db_job, get_minio_client, commit=True)
            if has_source:
                # The commit released the row lock: take it again and re-check
                db_job = lock_job(db, job_id)
                has_source = db_job is not None and source_available(db_job)
                if has_source and has_pending_work(db, db_job, locked=True):
                    db.rollback()
                    raise HTTPException(status_code=409, detail=error_catalog.detail("JOB_STILL_PROCESSING"))
        if has_source:
            delete_source(db, db_job, get_minio_client)
    except (SourceDeleteError, conversion_assets.AssetDeleteError) as e:
        db.rollback()
        logger.error(f"Could not delete the original of job {job_id}: {e}")
        raise HTTPException(status_code=503, detail=error_catalog.detail("SOURCE_DELETE_FAILED"))

    logger.info(f"Original file of job {job_id} deleted on request (assets: {bool(assets_deleted)})")
    return SourceDeletedResponse(job_id=job_id, source_deleted=has_source,
                                 source_deleted_at=source_deleted_at(db_job),
                                 assets_deleted=bool(assets_deleted))


IMAGE_RESULT_KINDS = {
    "describe": "descrição de imagem",
    "ocr": "OCR de imagem",
    "analyze": "tarefa de visão",
    "full": "análise completa de imagem",
    "faces": "análise facial",
}


def _image_result_kind(job: Optional[Job]) -> Optional[str]:
    """describe | ocr | analyze | full | faces for an image job (/images/*), else None."""
    if job is None or getattr(job, "source_type", None) != "image":
        return None
    row = getattr(job, "configuration_row", None)
    options = getattr(row, "options", None) if row is not None else None
    options = options if isinstance(options, dict) else {}
    if options.get("mode") in ("full", "faces"):
        return options["mode"]
    if "generation" in options:
        return "analyze"
    return "ocr" if options.get("task") == "<OCR_WITH_REGION>" else "describe"


def _result_format_error(code: str, **context) -> HTTPException:
    from shared import error_catalog

    return HTTPException(status_code=422, detail=error_catalog.detail(code, context=context))


@router.get(
    "/jobs/{job_id}/result",
    summary="Resultado do job",
    response_model=JobResultResponse,
    responses={200: {
        "description": "O resultado. JSON por padrão; `text/markdown` para `format=markdown` de um "
                       "job de imagem; `text/vtt` (vtt), `application/x-subrip` (srt), `text/plain` "
                       "(txt) ou `application/json` (json) para os formatos de transcrição.",
        "content": {"text/markdown": {"schema": {"type": "string"}},
                    "text/vtt": {"schema": {"type": "string"}},
                    "application/x-subrip": {"schema": {"type": "string"}},
                    "text/plain": {"schema": {"type": "string"}}},
    }},
)
async def get_job_result(
    job_id: str,
    format_: Optional[str] = Query(
        None,
        alias="format",
        description="Transcrições: markdown (JSON padrão), vtt, srt, txt ou json; sem este "
                    "parâmetro vale o output_format escolhido no /transcribe. Jobs de imagem "
                    "(/images/*): json ou markdown; sem este parâmetro vale o output_format "
                    "da criação (padrão json).",
    ),
    current_user: User = Depends(get_current_active_user),
    owned_job: Optional[Job] = Depends(_job_read),
    db: Session = Depends(get_db),
):
    """
    Recuperar resultado de qualquer tipo de job (main ou page individual)

    ## Permissões:
    - Apenas o dono do job (verificado no MySQL) pode acessar o resultado.
      Jobs de outros usuários retornam 404.

    Para jobs de transcrição (/transcribe), `?format=vtt|srt|txt|json` retorna o
    arquivo no formato pedido (ex.: legenda WebVTT com `Content-Type: text/vtt`).

    Para jobs de imagem (describe, ocr, analyze, full, faces), `?format=markdown`
    retorna o resultado renderizado (`text/markdown; charset=utf-8`) e
    `?format=json` o JSON (em full/faces, o relatório sem o envelope). Sem
    `?format=` vale o `output_format` com que o job foi criado (padrão json).
    Outros formatos respondem 422 `IMAGE_RESULT_FORMAT_UNSUPPORTED`.
    """
    if format_ is not None:
        format_ = format_.lower()
        if format_ not in ["markdown"] + TRANSCRIPT_FORMATS:
            raise _result_format_error("RESULT_FORMAT_INVALID", format=format_)

    image_kind = _image_result_kind(owned_job if (owned_job is not None and owned_job.id == job_id) else None)
    image_format = None
    if image_kind is not None:
        if format_ not in (None, "json", "markdown"):
            raise _result_format_error("IMAGE_RESULT_FORMAT_UNSUPPORTED",
                                       kind=IMAGE_RESULT_KINDS[image_kind], format=format_)
        from shared.job_source import requested_output_format
        image_format = format_ or requested_output_format(owned_job) or "json"

    if image_kind in ('full', 'faces'):
        from shared.image_full import TERMINAL
        if owned_job.status.value not in TERMINAL:
            return JSONResponse(status_code=202, content={'job_id': job_id, 'status': owned_job.status.value,
                'poll_url': f'/jobs/{job_id}', 'result_url': f'/jobs/{job_id}/result'})
        if not owned_job.minio_result_path:
            raise _coded(503, "IMAGE_REPORT_PENDING")
        storage = get_minio_client()
        try:
            from starlette.concurrency import run_in_threadpool
            raw = await run_in_threadpool(storage.download_file, storage.bucket_results, owned_job.minio_result_path)
            payload = json.loads(raw)
        except Exception as exc:
            raise _coded(503, "IMAGE_REPORT_UNAVAILABLE") from exc
        if format_ == 'json':
            return JSONResponse(payload, headers={'Cache-Control': 'private, no-store'})
        if image_format == 'markdown':
            return _image_markdown_response(payload, job_id)
        return {'job_id': job_id, 'type': 'main', 'status': owned_job.status.value,
                'result': payload, 'completed_at': owned_job.completed_at}

    redis_client = get_redis_client()
    es_client = get_es_client()

    # Ownership já validada em authorized(Job) (MySQL como fonte da verdade)

    # Live results require the exact durable row, including after cache expiry.
    # A cancelled/stale generation may have written external objects, but is
    # never selected for publication here.
    live_generation = None
    transcript_attempt_id = None
    durable_transcription = False
    if owned_job is not None and owned_job.id == job_id:
        profile = getattr(owned_job, "transcription_profile", None)
        durable_transcription = isinstance(profile, dict)
        if durable_transcription:
            if owned_job.status != DBJobStatus.COMPLETED:
                raise _coded(400, "TRANSCRIPT_NOT_PUBLISHED")
            transcript_attempt_id = getattr(owned_job, "transcript_attempt_id", None)
            # Unknown downloaded sources can resolve to a document. Such jobs
            # retain their admission profile without publishing a transcript.
            if not isinstance(transcript_attempt_id, str) or not transcript_attempt_id:
                transcript_attempt_id = None
        from shared.live.lifecycle import available
        from shared.models import LiveSession
        if available(db):
            live = db.get(LiveSession, job_id)
            if live is not None:
                if live.state != "completed" or owned_job.status != DBJobStatus.COMPLETED:
                    raise _coded(400, "LIVE_SESSION_NOT_COMPLETED")
                live_generation = live.generation

    # Check job status first. Redis keeps it for 24 h; after that the MySQL row of a
    # MAIN job answers (as in GET /jobs/{id}), so an old job still serves its
    # Markdown from Elasticsearch instead of a 404 the client cannot tell from "gone".
    status_data = _job_status_with_db_fallback(redis_client, job_id, owned_job)
    if live_generation is not None or (durable_transcription and owned_job.status == DBJobStatus.COMPLETED):
        status_data = {"type": "main", "status": "completed"}

    if not status_data:
        raise HTTPException(status_code=404, detail=job_not_found_or_expired_detail())

    if status_data["status"] == "processing" or status_data["status"] == "queued":
        raise _coded(400, "JOB_NOT_FINISHED")

    if status_data["status"] == "failed":
        raise _coded(500, "JOB_FAILED", error=status_data.get("error") or render("JOB_ERROR_UNKNOWN"))

    # Transcription formats (explicit ?format= or the default chosen at upload) are
    # served straight from Redis/MinIO, even if Elasticsearch has no result
    # Image jobs: json/markdown only, decided above (never a transcript format)
    requested_format = "markdown" if image_kind else (format_ or redis_client.get_job_output_format(job_id))
    if requested_format and requested_format != "markdown":
        return _transcript_response(job_id, requested_format, redis_client, live_generation, transcript_attempt_id)

    # Get job type
    job_type = status_data.get("type", "main")

    # Try to get result from Elasticsearch first
    result_data = None
    es_result = es_client.get_job_result(job_id)

    if es_result:
        logger.info(f"Retrieved job {job_id} result from Elasticsearch")
        result_data = {
            "markdown": es_result.get("markdown_content", ""),
            "metadata": es_result.get("metadata", {})
        }
    else:
        # Fallback to Redis for backwards compatibility
        logger.info(f"Result not in Elasticsearch, trying Redis for job {job_id}")
        redis_result = redis_client.get_job_result(job_id)
        if redis_result:
            from shared.figure_descriptions import public_result

            result_data = public_result(redis_result)
        else:
            raise _coded(404, "RESULT_NOT_FOUND")

    # Older transcription jobs only have their default format in the result metadata
    if not requested_format:
        default_format = (result_data.get("metadata") or {}).get("output_format") or "markdown"
        if default_format != "markdown":
            return _transcript_response(job_id, default_format, redis_client, live_generation, transcript_attempt_id)

    # Get completed_at timestamp
    completed_at = None
    db_job = owned_job if (owned_job is not None and owned_job.id == job_id) else None

    if db_job and db_job.completed_at:
        completed_at = db_job.completed_at
    elif "completed_at" in status_data and status_data["completed_at"]:
        completed_at = datetime.fromisoformat(status_data["completed_at"])
    else:
        completed_at = datetime.utcnow()

    # Image assets: the durable manifest of the MAIN job (Elasticsearch keeps only
    # the markdown; a page job's Redis result carries its own page's assets)
    if db_job is not None:
        result_data = {**result_data, **conversion_assets.result_fields(db_job)}
    elif isinstance(result_data.get("assets"), list):
        # A page job's raw Redis result: only the published fields
        result_data = {**result_data, "assets": conversion_assets.public_assets(result_data["assets"])}

    # Figure descriptions / OCR counts: kept in the metadata (Elasticsearch keeps only
    # markdown + metadata), lifted to the result's top level
    figure_counts = (result_data.get("metadata") or {}).get("figures")
    if isinstance(figure_counts, dict) and result_data.get("figures_described") is None:
        result_data = {**result_data, **{key: int(figure_counts.get(key) or 0)
                                         for key in conversion_assets.FIGURE_COUNTS}}

    # Build response
    response_data = {
        "job_id": job_id,
        "type": job_type,
        "status": "completed",
        "result": result_data,
        "completed_at": completed_at,
    }

    # Add page info for page jobs
    if job_type == "page":
        response_data["page_number"] = status_data.get("page_number")
        response_data["parent_job_id"] = status_data.get("parent_job_id")

    if image_format == "markdown":
        return _image_markdown_response(result_data, job_id)

    return JobResultResponse(**response_data)


def _image_markdown_response(result: dict, job_id: str) -> Response:
    """An image job's stored result rendered as Markdown (shared/vision_markdown.py)."""
    from shared.vision_markdown import RESPONSE_MEDIA_TYPE, render_result

    return Response(content=render_result(result, job_id=job_id), media_type=RESPONSE_MEDIA_TYPE,
                    headers={"Cache-Control": "private, no-store"})


ASSET_CHUNK_BYTES = 64 * 1024


def _raise_if_assets_purged(job: Job) -> None:
    """410 SOURCE_PURGED (cause ASSETS_PURGED): the job's image assets were deleted."""
    deleted_at = getattr(job, "assets_deleted_at", None)
    if deleted_at is None:
        return
    from shared import error_catalog

    body = error_catalog.detail("SOURCE_PURGED", cause="ASSETS_PURGED", context={
        "deleted_at": deleted_at.strftime("%d/%m/%Y %H:%M") + " UTC"})
    body["assets_deleted_at"] = deleted_at.isoformat() + "Z"
    raise HTTPException(status_code=410, detail=body)


@router.get(
    "/jobs/{job_id}/assets/{name}",
    summary="Baixar imagem extraída ou página renderizada",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"image/png": {}}, "description": "O PNG"},
        304: {"description": "If-None-Match igual ao ETag (sha256)"},
        404: {"description": "Job inexistente, de outro usuário, ou nome que não está em `assets` do job"},
        410: {"description": "`SOURCE_PURGED` (cause `ASSETS_PURGED`): as imagens já foram apagadas"},
        503: {"description": "`ASSET_STORAGE_UNAVAILABLE`: armazenamento indisponível"},
    },
)
async def get_job_asset(
    job_id: str,
    name: str,
    request: Request,
    owned_job: Optional[Job] = Depends(_job_read),
):
    """
    Devolve o PNG de uma imagem extraída (`image_mode=referenced`, kind `picture`) ou
    de uma página renderizada (`page_images=true`, kind `page`) de uma conversão.

    - `name`: exatamente um dos nomes listados em `assets` de
      `GET /jobs/{job_id}/result` (ex.: `p0001-img01-3f2a9c1b7d4e.png`). Qualquer
      outro nome (inclusive caminhos) responde 404.
    - `job_id`: sempre o job principal; num PDF de várias páginas as imagens de
      todas as páginas ficam nele (a `url` de cada asset já aponta para cá).
    - Mesma autenticação e permissão de `GET /jobs/{job_id}` (`jobs.read`); job de
      outro usuário responde 404.
    - Cabeçalhos: `Content-Type: image/png`, `ETag` = sha256 do PNG,
      `Cache-Control: private`. `If-None-Match` com o mesmo ETag responde 304.
    - Depois que as imagens são apagadas (`DELETE /jobs/{job_id}/source`, ou
      `purge_source=true` + `ASSET_RETENTION_SECONDS`): 410 `SOURCE_PURGED`.

    ```bash
    curl -H "X-API-Key: ..." -o figura.png \\
      http://localhost:8000/jobs/<job_id>/assets/p0001-img01-3f2a9c1b7d4e.png
    ```
    """
    from shared import error_catalog

    # Children (split / page / merge) are authorized by their parent but have no
    # assets of their own: everything is served under the MAIN job
    job = owned_job if (owned_job is not None and owned_job.id == job_id) else None
    asset = conversion_assets.find_asset(job, name)
    if asset is None:
        raise HTTPException(status_code=404, detail=error_catalog.detail("ASSET_NOT_FOUND"))
    _raise_if_assets_purged(job)

    etag = f'"{asset["sha256"]}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=3600",
               "X-Content-Type-Options": "nosniff"}
    if etag in [tag.strip() for tag in (request.headers.get("if-none-match") or "").split(",")]:
        return Response(status_code=304, headers=headers)

    minio_client = get_minio_client()
    object_name = conversion_assets.object_name(job_id, name)
    try:
        stream = await run_in_threadpool(minio_client.open_object, minio_client.bucket_results, object_name)
    except Exception as e:  # noqa: BLE001
        if getattr(e, "code", None) in ("NoSuchKey", "NoSuchObject") or isinstance(e, (KeyError, FileNotFoundError)):
            raise HTTPException(status_code=404, detail=error_catalog.detail("ASSET_NOT_FOUND")) from None
        logger.error(f"Could not read asset {name} of job {job_id}: {e}")
        raise HTTPException(status_code=503, detail=error_catalog.detail("ASSET_STORAGE_UNAVAILABLE")) from None

    def chunks():
        try:
            yield from stream.stream(ASSET_CHUNK_BYTES)
        finally:
            stream.close()
            release = getattr(stream, "release_conn", None)
            if release is not None:
                release()

    headers["Content-Length"] = str(asset.get("size_bytes") or "")
    if not headers["Content-Length"]:
        del headers["Content-Length"]
    return StreamingResponse(chunks(), media_type=conversion_assets.ASSET_MIME, headers=headers)


def _transcript_response(job_id: str, fmt: str, redis_client, generation=None, attempt_id=None) -> Response:
    """Return one transcript format (from Redis, or MinIO once the Redis result expired)"""
    # A schema-2 result is selected by its SQL publication fence, never by a
    # cache payload left behind by a losing attempt.
    content = None if attempt_id else ((redis_client.get_job_result(job_id) or {}).get("transcript") or {}).get(fmt)

    if content is None:
        try:
            minio_client = get_minio_client()
            data = minio_client.download_file(
                bucket_name=minio_client.bucket_audio,
                object_name=transcript_object_name(job_id, fmt, generation, attempt_id=attempt_id),
            )
            content = data.decode("utf-8") if data is not None else None
        except Exception as e:
            logger.warning(f"Transcript {fmt} for job {job_id} not available in MinIO: {e}")

    if content is None:
        raise _coded(404, "TRANSCRIPT_FORMAT_UNAVAILABLE", format=fmt, formats=", ".join(TRANSCRIPT_FORMATS))

    return Response(
        content=content,
        media_type=TRANSCRIPT_CONTENT_TYPES[fmt],
        headers={"Content-Disposition": f'inline; filename="{job_id}.{fmt}"'},
    )


@router.get("/jobs/{job_id}/transcript/partial", summary="Transcrição parcial em andamento", response_model=PartialTranscriptResponse)
def get_partial_transcript(
    job_id: str,
    since: int = Query(0, ge=0, description="Índice do primeiro segmento a retornar (o `next` da consulta anterior)"),
    current_user: User = Depends(get_current_active_user),
    owned_job: Optional[Job] = Depends(_job_read),
):
    """
    Texto de uma transcrição enquanto ela acontece

    Retorna os segmentos já transcritos a partir de `since`, e em `next` o valor de
    `since` para a próxima consulta - assim cada consulta traz só o texto novo.
    Só o provider faster-whisper transcreve em segmentos; com os providers da OpenAI
    a lista fica vazia até o fim. Quando o job termina a lista também fica vazia:
    o texto completo passa a estar em `GET /jobs/{job_id}/result`.

    ## Permissões:
    - Apenas o dono do job (verificado no MySQL) pode consultá-lo.
      Jobs de outros usuários retornam 404.
    """
    redis_client = get_redis_client()

    status_data = redis_client.get_job_status(job_id)
    if not status_data:
        raise HTTPException(status_code=404, detail=job_not_found_or_expired_detail())

    segments, total = redis_client.get_partial_transcript(job_id, since)
    return PartialTranscriptResponse(
        job_id=job_id,
        status=status_data.get("status", "pending"),
        segments=segments,
        next=total,
    )


@router.get("/jobs/{job_id}/pages", summary="Listar páginas do job", response_model=JobPagesResponse)
def get_job_pages(
    job_id: str,
    current_user: User = Depends(get_current_active_user),
    owned_job: Optional[Job] = Depends(_job_read),
    db: Session = Depends(get_db),
):
    """
    Obter progresso detalhado por página com job_id de cada página (para PDFs)

    ## Permissões:
    - Apenas o dono do job (verificado no MySQL) pode consultar as páginas.
      Jobs de outros usuários retornam 404.
    """
    redis_client = get_redis_client()

    # Ownership já validada em authorized(Job) (MySQL como fonte da verdade)

    # Try to get pages from MySQL first
    db_pages = db.query(Page).filter(Page.job_id == job_id).order_by(Page.page_number).all()

    if db_pages:
        logger.info(f"Retrieved {len(db_pages)} pages from MySQL for job {job_id}")
        pages_list = []
        for db_page in db_pages:
            # Map database status to schema status
            status_map = {
                DBJobStatus.PENDING: "pending",
                DBJobStatus.PROCESSING: "processing",
                DBJobStatus.COMPLETED: "completed",
                DBJobStatus.FAILED: "failed",
                DBJobStatus.CANCELLED: "failed",
            }
            page_status = status_map.get(db_page.status, "pending")

            # Same rule as GET /jobs/{job_id}: never invent a page job id.
            pages_list.append(PageJobInfo(
                page_number=db_page.page_number,
                job_id=db_page.page_job_id,
                status=page_status,
                url=(
                    f"/jobs/{db_page.page_job_id}/result"
                    if db_page.page_job_id
                    else f"/jobs/{job_id}/pages/{db_page.page_number}/result"
                ),
                error_message=db_page.error_message,
                retry_count=db_page.retry_count or 0,
            ))

        total_pages = len(db_pages)
        pages_completed = sum(1 for p in db_pages if p.status == DBJobStatus.COMPLETED)
        pages_failed = sum(1 for p in db_pages if p.status == DBJobStatus.FAILED)

        return JobPagesResponse(
            job_id=job_id,
            total_pages=total_pages,
            pages_completed=pages_completed,
            pages_failed=pages_failed,
            pages=pages_list,
        )

    # Fallback to Redis
    logger.info(f"No pages in MySQL, trying Redis for job {job_id}")
    total_pages = redis_client.get_job_pages_total(job_id)

    if not total_pages:
        raise _coded(404, "JOB_NO_PAGES")

    # Get page job IDs from main job
    page_job_ids = redis_client.get_page_jobs(job_id)

    if not page_job_ids:
        # Edge case: total_pages exists but no page jobs were created
        # This happens when PDF was processed as a single document without splitting
        logger.warning(f"Job {job_id} has total_pages={total_pages} but no page jobs found")
        return JobPagesResponse(
            job_id=job_id,
            total_pages=total_pages,
            pages_completed=0,
            pages_failed=0,
            pages=[],
        )

    # Build page info list
    pages_list = []
    for page_job_id in page_job_ids:
        page_status_data = redis_client.get_job_status(page_job_id)

        if page_status_data:
            page_num = page_status_data.get("page_number", 0)
            pages_list.append(PageJobInfo(
                page_number=page_num,
                job_id=page_job_id,
                status=page_status_data.get("status", "pending"),
                url=f"/jobs/{page_job_id}/result",
                error_message=page_status_data.get("error"),
                retry_count=0,  # Redis doesn't track retry count
            ))

    # Sort by page number
    pages_list.sort(key=lambda p: p.page_number)

    # Calculate stats
    pages_completed = sum(1 for p in pages_list if p.status == "completed")
    pages_failed = sum(1 for p in pages_list if p.status == "failed")

    return JobPagesResponse(
        job_id=job_id,
        total_pages=total_pages,
        pages_completed=pages_completed,
        pages_failed=pages_failed,
        pages=pages_list,
    )


@router.get("/jobs/{job_id}/pages/{page_number}/status", summary="Estado de uma página")
async def get_page_status_by_number(
    job_id: str,
    page_number: int,
    current_user: User = Depends(get_current_active_user),
    db_page: Optional[Page] = Depends(_page_read),
    db: Session = Depends(get_db),
):
    """
    Consulta o status de uma página específica usando o número da página

    ## Parâmetros:
    - `job_id`: ID do job principal
    - `page_number`: Número da página (1, 2, 3, ...)

    ## Retorno:
    Status da página específica

    ## Exemplo:
    ```
    GET /jobs/550e8400-e29b-41d4-a716-446655440000/pages/5/status
    ```

    Retorna o status da página 5 do job especificado.

    ## Permissões:
    - Apenas o dono do job (verificado no MySQL) pode consultar a página.
      Jobs de outros usuários retornam 404.
    """
    redis_client = get_redis_client()

    # Ownership já validada em owned_page -> authorized(Job) (spec 0014)
    # (MySQL como fonte da verdade). db_page vem da mesma dependência.

    if db_page:
        # Map database status to schema status
        status_map = {
            DBJobStatus.PENDING: "pending",
            DBJobStatus.PROCESSING: "processing",
            DBJobStatus.COMPLETED: "completed",
            DBJobStatus.FAILED: "failed",
            DBJobStatus.CANCELLED: "failed",
        }

        return {
            "job_id": db_page.page_job_id or f"page-{page_number}",
            "parent_job_id": job_id,
            "type": "page",
            "page_number": page_number,
            "status": status_map.get(db_page.status, "pending"),
            "started_at": db_page.created_at,
            "completed_at": db_page.completed_at,
            "error": db_page.error_message,
        }

    # Fallback to Redis
    page_job_id = redis_client.get_page_job_id_by_number(job_id, page_number)

    if not page_job_id:
        raise _coded(404, "PAGE_NOT_FOUND_IN_JOB", page_number=page_number, job_id=job_id)

    # Buscar status do page job
    page_status = redis_client.get_job_status(page_job_id)

    if not page_status:
        raise _coded(404, "PAGE_STATUS_NOT_FOUND")

    # Parse timestamps
    started_at = None
    completed_at = None

    if "started_at" in page_status and page_status["started_at"]:
        started_at = datetime.fromisoformat(page_status["started_at"])

    if "completed_at" in page_status and page_status["completed_at"]:
        completed_at = datetime.fromisoformat(page_status["completed_at"])

    return {
        "job_id": page_job_id,
        "parent_job_id": job_id,
        "type": "page",
        "page_number": page_number,
        "status": page_status.get("status"),
        "started_at": started_at,
        "completed_at": completed_at,
        "error": page_status.get("error"),
    }


@router.get("/jobs/{job_id}/pages/{page_number}/result", summary="Resultado de uma página")
async def get_page_result_by_number(
    job_id: str,
    page_number: int,
    current_user: User = Depends(get_current_active_user),
    db_page: Optional[Page] = Depends(_page_read),
    db: Session = Depends(get_db),
):
    """
    Recupera o resultado (markdown) de uma página específica usando o número da página

    ## Parâmetros:
    - `job_id`: ID do job principal
    - `page_number`: Número da página (1, 2, 3, ...)

    ## Retorno:
    Markdown da página específica

    ## Exemplo:
    ```
    GET /jobs/550e8400-e29b-41d4-a716-446655440000/pages/5/result
    ```

    Retorna o markdown da página 5 do job especificado.

    ## Vantagem:
    Não precisa conhecer o `page_job_id` - basta usar o job principal + número da página!

    ## Permissões:
    - Apenas o dono do job (verificado no MySQL) pode acessar o resultado.
      Jobs de outros usuários retornam 404.
    """
    redis_client = get_redis_client()
    es_client = get_es_client()

    # Ownership já validada em owned_page -> authorized(Job) (spec 0014)
    # (MySQL como fonte da verdade). db_page vem da mesma dependência.

    # Try to get page from Elasticsearch first
    es_page_result = es_client.get_page_result(job_id, page_number)

    if es_page_result:
        logger.info(f"Retrieved page {page_number} from Elasticsearch for job {job_id}")

        # Check status
        if db_page:
            if db_page.status == DBJobStatus.FAILED:
                raise _coded(500, "PAGE_FAILED", page_number=page_number,
                             error=db_page.error_message or render("JOB_ERROR_UNKNOWN"))

            return {
                "job_id": db_page.page_job_id or f"page-{page_number}",
                "parent_job_id": job_id,
                "type": "page",
                "page_number": page_number,
                "status": "completed",
                "result": {
                    "markdown": es_page_result.get("markdown_content", ""),
                    "metadata": es_page_result.get("metadata", {})
                },
                "completed_at": db_page.completed_at or datetime.utcnow(),
            }
        else:
            # ES has data but MySQL doesn't - return ES data
            return {
                "job_id": f"page-{page_number}",
                "parent_job_id": job_id,
                "type": "page",
                "page_number": page_number,
                "status": "completed",
                "result": {
                    "markdown": es_page_result.get("markdown_content", ""),
                    "metadata": es_page_result.get("metadata", {})
                },
                "completed_at": es_page_result.get("created_at") or datetime.utcnow(),
            }

    # Fallback to Redis
    logger.info(f"Page {page_number} not in Elasticsearch, trying Redis for job {job_id}")
    page_job_id = redis_client.get_page_job_id_by_number(job_id, page_number)

    if not page_job_id:
        raise _coded(404, "PAGE_NOT_FOUND_IN_JOB", page_number=page_number, job_id=job_id)

    # Verificar status primeiro
    page_status = redis_client.get_job_status(page_job_id)

    if not page_status:
        raise _coded(404, "PAGE_STATUS_NOT_FOUND")

    if page_status["status"] in ["processing", "queued"]:
        raise _coded(400, "PAGE_NOT_FINISHED", page_number=page_number, status=page_status["status"])

    if page_status["status"] == "failed":
        raise _coded(500, "PAGE_FAILED", page_number=page_number,
                     error=page_status.get("error") or render("JOB_ERROR_UNKNOWN"))

    # Buscar resultado (sem os campos internos do merge: `_figures`, `_figure_markdown`)
    from shared.figure_descriptions import public_result

    result_data = public_result(redis_client.get_job_result(page_job_id))

    if not result_data:
        raise _coded(404, "PAGE_RESULT_NOT_FOUND", page_number=page_number)

    completed_at = None
    if "completed_at" in page_status and page_status["completed_at"]:
        completed_at = datetime.fromisoformat(page_status["completed_at"])

    return {
        "job_id": page_job_id,
        "parent_job_id": job_id,
        "type": "page",
        "page_number": page_number,
        "status": "completed",
        "result": result_data,
        "completed_at": completed_at or datetime.utcnow(),
    }


# `kind` of a job, derived from Job.source_type: what the user sees it as.
JOB_KINDS = ("document", "transcription", "image")
_KIND_SOURCE_TYPES = {"transcription": "audio", "image": "image"}

# MySQL's PENDING is the API's "queued".
_DB_TO_API_STATUS = {
    DBJobStatus.PENDING: "queued",
    DBJobStatus.PROCESSING: "processing",
    DBJobStatus.COMPLETED: "completed",
    DBJobStatus.FAILED: "failed",
    DBJobStatus.CANCELLED: "cancelled",
    DBJobStatus.PARTIAL: "partial",
}
_API_TO_DB_STATUS = {api: db for db, api in _DB_TO_API_STATUS.items()}


def job_kind(source_type: Optional[str]) -> str:
    for kind, st in _KIND_SOURCE_TYPES.items():
        if source_type == st:
            return kind
    return "document"


@router.get("/jobs", summary="Listar jobs do usuário (ou de todos, para administradores)")
async def list_jobs(
    request: Request,
    limit: int = 50,
    offset: int = 0,
    status: Optional[str] = None,
    job_type: str = "main",
    tag: Optional[List[str]] = Query(None, description="Só jobs com esta tag. Repita para exigir várias (E)."),
    q: Optional[str] = Query(None, description="Busca no nome e no nome do arquivo (não no conteúdo; para isso use /search)."),
    kind: Optional[str] = Query(None, description="document, transcription ou image"),
    project_id: Optional[str] = Query(None, description="Só jobs deste projeto."),
    folder_id: Optional[str] = Query(
        None, description="Só jobs desta pasta, ou `root` para os jobs do projeto que não estão em pasta nenhuma "
                          "(`root` exige `project_id`)."),
    engine: Optional[str] = Query(
        None, max_length=64,
        description="Só administradores (`platform.routing.read`): jobs com ao menos uma tentativa nesta engine "
                    "(slug: `local`, `modal_1`...). Sem a permissão: 403 `JOB_FILTER_FORBIDDEN`."),
    worker: Optional[str] = Query(
        None, max_length=128,
        description="Só administradores (`platform.routing.read`): jobs com ao menos uma tentativa neste worker "
                    "(nó Celery local ou container remoto, como em `GET /admin/engines/workers`). "
                    "Sem a permissão: 403 `JOB_FILTER_FORBIDDEN`."),
    owner: Optional[str] = Query(
        None, max_length=64,
        description="`me` (padrão): só os seus jobs. `all`: os jobs de todos os usuários, cada um com "
                    "`owner: {id, email}`; só administradores (`platform.routing.read`), sem a permissão: "
                    "403 `JOB_FILTER_FORBIDDEN`. Outro valor: 422 `JOB_OWNER_INVALID`."),
    # The route declares the owner-only listing scope like every list. `owner=all`
    # below is a separate, permission-gated branch (platform.routing.read, the
    # engine_usage reads' permission): a metadata listing for platform operators.
    # It is not an ownership bypass: detail, result, download and every write route
    # keep their own authorized(Job, ...) check, so another user's job still 404s there.
    scope: Scope = Depends(visible(Job, "jobs.read")),
    decider: Decider = Depends(request_decider),
    db: Session = Depends(get_db),
):
    """
    Lista os jobs do usuário autenticado (ou, com `owner=all`, de todos os
    usuários, só para administradores), do mais recente para o mais antigo.

    A lista vem do MySQL (fonte da verdade); o Redis só complementa o status e
    o progresso ao vivo dos jobs em andamento.

    ## Parâmetros:
    - `limit`: Máximo de jobs (padrão: 50, máximo: 100)
    - `offset`: Quantos pular (paginação)
    - `status`: queued, processing, completed, failed ou cancelled
    - `tag`: Filtra por tag; `?tag=a&tag=b` exige as duas
    - `q`: Texto no nome do job ou do arquivo
    - `kind`: `document`, `transcription` ou `image`
    - `project_id`: só jobs do projeto (projeto alheio: 404)
    - `folder_id`: só jobs da pasta (pasta alheia: 404), ou `root` com `project_id`
      para os jobs sem pasta. Sem `project_id`, o projeto é o da pasta.
    - `job_type`: `main` (padrão) ou `all`
    - `engine`, `worker`: só para quem tem `platform.routing.read` (administradores):
      jobs com ao menos uma tentativa registrada (`engine_usage`) nessa engine e/ou
      nesse worker; os dois juntos valem para a mesma tentativa. Quem não tem a
      permissão recebe 403 `JOB_FILTER_FORBIDDEN`. O filtro só estreita a lista.
    - `owner`: `me` (padrão) lista só os jobs do próprio usuário. `all` lista os
      jobs de todos os usuários e exige `platform.routing.read` (sem ela: 403
      `JOB_FILTER_FORBIDDEN`); os demais filtros continuam valendo. `project_id`
      e `folder_id` seguem sendo um projeto ou pasta do próprio usuário (alheio:
      404). A lista ampla é só de metadados: detalhe, resultado e download de um
      job de outro usuário continuam respondendo 404.

    ## Retorno:
    `{total, limit, offset, jobs, counts}`. `total` é o total filtrado antes da
    paginação; `counts` traz quantos jobs há em cada status com os demais
    filtros aplicados (para montar os filtros da interface). Cada job traz
    `project: {id, name}` e `folder: {id, name} | null`. Para quem tem
    `platform.routing.read`, cada job traz também `ran_on`: engine e worker da
    última tentativa (`null` se o job não passou pelo roteamento de engines).
    Com `owner=all`, cada job traz `owner: {id, email}` (`null` se o dono foi
    removido); `total` e `counts` passam a ser da plataforma inteira.
    """
    limit = max(1, min(limit, 100))
    offset = max(0, offset)

    if status is not None and status not in _API_TO_DB_STATUS:
        raise _coded(422, "JOB_STATUS_INVALID", status=status)
    if kind is not None and kind not in JOB_KINDS:
        raise _coded(422, "JOB_KIND_INVALID", kind=kind, allowed=", ".join(JOB_KINDS))
    tag_filter = parse_tags_or_422(tag)
    project_id = (project_id or "").strip() or None
    folder_id = (folder_id or "").strip() or None
    engine = (engine or "").strip() or None
    worker = (worker or "").strip() or None
    owner = (owner or "").strip() or "me"
    if owner not in ("me", "all"):
        raise _coded(422, "JOB_OWNER_INVALID", owner=owner)
    all_owners = owner == "all"

    current_user = scope.user
    # Where a job ran is platform data (the engine_usage ledger): the same permission
    # as /admin/engines/usage-stats, as IAM_MODE answers it (admins outside `enforce`).
    sees_engines = "platform.routing.read" in platform_view(decider, request_principal(request, current_user)).permissions
    if (engine or worker or all_owners) and not sees_engines:
        raise _coded(403, "JOB_FILTER_FORBIDDEN")
    query = db.query(Job)
    if not all_owners:
        query = query.filter(scope.predicate)
    if engine or worker:
        query = query.filter(usage_stats.ran_on_filter(Job.id, engine=engine, worker=worker))
    # Location filters, ownership checked against MySQL (404 for unknown and foreign alike)
    project = owned_project_or_404(db, project_id, current_user) if project_id else None
    if folder_id == "root":
        if project is None:
            raise _coded(422, "FOLDER_ROOT_NEEDS_PROJECT")
        query = query.filter(Job.project_id == project.id, Job.folder_id.is_(None))
    elif folder_id:
        folder = owned_folder_or_404(db, folder_id, current_user)
        if project is not None and folder.project_id != project.id:
            raise _coded(422, "FOLDER_NOT_IN_PROJECT")
        query = query.filter(Job.project_id == folder.project_id, Job.folder_id == folder.id)
    elif project is not None:
        query = query.filter(Job.project_id == project.id)
    if job_type != "all":
        query = query.filter(func.upper(Job.job_type) == job_type.upper())
    for t in tag_filter:
        query = query.filter(Job.tag_rows.any(JobTag.tag == t))
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(or_(Job.name.ilike(like), Job.filename.ilike(like)))
    if kind == "document":
        query = query.filter(or_(Job.source_type.is_(None), Job.source_type.notin_(list(_KIND_SOURCE_TYPES.values()))))
    elif kind is not None:
        query = query.filter(Job.source_type == _KIND_SOURCE_TYPES[kind])

    counts = {"all": 0, **{api: 0 for api in _API_TO_DB_STATUS}}
    for db_status, n in query.with_entities(Job.status, func.count(Job.id)).group_by(Job.status).all():
        counts[_DB_TO_API_STATUS.get(db_status, "queued")] += n
        counts["all"] += n

    if status is not None:
        query = query.filter(Job.status == _API_TO_DB_STATUS[status])

    total = query.count()
    # One LEFT JOIN per location table for the page (no N+1)
    page_query = (
        query.outerjoin(Project, Project.id == Job.project_id)
        .outerjoin(Folder, Folder.id == Job.folder_id)
        .add_columns(Project.name, Folder.name)
    )
    if all_owners:
        # The owner of each row, in the same query (LEFT: user_id is SET NULL on delete)
        page_query = page_query.outerjoin(Job.user).add_columns(User.id, User.email)
    rows = page_query.order_by(Job.created_at.desc()).offset(offset).limit(limit).all()

    redis_client = get_redis_client()
    jobs = []
    for job, project_name, folder_name, *owner_cols in rows:
        job_id = str(job.id)
        db_status = _DB_TO_API_STATUS.get(job.status, "queued")
        live = None
        if db_status in ("queued", "processing"):
            try:
                live = redis_client.get_job_status(job_id)
            except Exception as e:
                logger.warning(f"Redis unavailable for job {job_id} status: {e}")

        item = {
            "job_id": job_id,
            "type": (job.job_type or "main").lower(),
            "status": (live or {}).get("status") or db_status,
            "progress": (live or {}).get("progress", 100 if db_status == "completed" else (job.progress or 0)),
            "name": job.name or job.filename,
            "filename": job.filename,
            "kind": job_kind(job.source_type),
            "source_type": job.source_type,
            "mime_type": job.mime_type,
            "file_size_bytes": job.file_size_bytes,
            "tags": job.tags,
            "project": {"id": job.project_id, "name": project_name} if project_name is not None else None,
            "folder": {"id": job.folder_id, "name": folder_name} if folder_name is not None else None,
            "error": job.error_message,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            "service_tier": service_tiers.of(job.service_tier),  # spec 0025; old jobs read standard
        }
        if job.total_pages:
            item["total_pages"] = job.total_pages
            item["pages_completed"] = job.pages_completed or 0
        if all_owners:
            owner_id, owner_email = owner_cols
            item["owner"] = {"id": owner_id, "email": owner_email} if owner_id is not None else None
        jobs.append(item)

    if sees_engines:
        # One grouped query for the page, never one per row
        ran_on = usage_stats.last_attempts(db, [item["job_id"] for item in jobs])
        for item in jobs:
            item["ran_on"] = ran_on.get(item["job_id"])

    return {"total": total, "limit": limit, "offset": offset, "jobs": jobs, "counts": counts}


@router.get("/search", summary="Buscar jobs por conteúdo",
            responses={503: {"description": "Elasticsearch indisponível: `{\"detail\": {\"code\": \"SEARCH_UNAVAILABLE\", \"message\"}}`."}})
async def search_jobs(
    query: str,
    limit: int = 10,
    scope: Scope = Depends(visible(Job, "search.query")),
    db: Session = Depends(get_db),
):
    """
    Buscar jobs por conteúdo do markdown usando Elasticsearch

    ## Parâmetros:
    - `query`: Texto a buscar no conteúdo dos documentos
    - `limit`: Número máximo de resultados (padrão: 10, máximo: 100)

    ## Retorno:
    Lista de jobs que contêm o texto buscado no conteúdo convertido

    ## Exemplos:
    - `/search?query=relatório financeiro` - Busca jobs contendo "relatório financeiro"
    - `/search?query=invoice&limit=20` - Busca jobs contendo "invoice", até 20 resultados
    """
    unavailable = _coded(503, "SEARCH_UNAVAILABLE")
    try:
        es_client = get_es_client()
    except Exception as e:
        # The client creates its indices on first use: Elasticsearch down fails here
        logger.error(f"Search backend unavailable: {e}", exc_info=True)
        raise unavailable

    # Validate limit
    if limit > 100:
        limit = 100

    try:
        # Search in Elasticsearch, filtered by current user
        results = es_client.search_jobs(
            query=query,
            # Elasticsearch is not SQL: the scope's owner is passed as its filter.
            user_id=scope.user.id,
            limit=limit
        )

        # Live indexing happens before its strict SQL publication. ES is not
        # the authority for a live generation (nor for a cancelled/deleted job).
        # Resolve only marked live hits, in one query; preserve batch behavior.
        live_ids = {result.get("job_id") for result in results
                    if (result.get("metadata") or {}).get("input_mode") == "live"}
        published_live = {}
        if live_ids:
            from shared.live.lifecycle import available
            from shared.models import LiveSession
            if available(db):
                published_live = dict(db.query(Job.id, LiveSession.generation)
                    .join(LiveSession, LiveSession.job_id == Job.id)
                    .filter(Job.id.in_(live_ids), scope.predicate,
                            Job.status == DBJobStatus.COMPLETED, LiveSession.state == "completed").all())

        # Format results
        formatted_results = []
        for result in results:
            metadata = result.get("metadata") or {}
            if metadata.get("input_mode") == "live":
                generation = metadata.get("generation")
                if type(generation) is not int or published_live.get(result.get("job_id")) != generation:
                    continue
            formatted_results.append({
                "job_id": result.get("job_id"),
                "filename": result.get("filename"),
                "total_pages": result.get("total_pages"),
                "char_count": result.get("char_count"),
                "created_at": result.get("created_at"),
                "preview": result.get("markdown_content", "")[:200] + "..."  # First 200 chars as preview
            })

        return {
            "query": query,
            "total": len(formatted_results),
            "limit": limit,
            "results": formatted_results,
        }

    except SearchUnavailable:
        raise unavailable
    except Exception as e:
        logger.error(f"Error searching jobs: {e}", exc_info=True)
        raise _coded(500, "SEARCH_FAILED")


@router.post("/jobs/{job_id}/pages/{page_number}/retry", summary="Refazer página com falha")
async def retry_failed_page(
    job_id: str,
    page_number: int,
    current_user: User = Depends(get_current_active_user),
    owned_job: Optional[Job] = Depends(_job_retry),
    db_page: Optional[Page] = Depends(_page_retry),
    db: Session = Depends(get_db),
):
    """
    Tenta reprocessar uma página que falhou

    ## Parâmetros:
    - `job_id`: ID do job principal
    - `page_number`: Número da página que falhou

    ## Retorno:
    Novo job_id da página em retry

    ## Exemplo:
    ```
    POST /jobs/550e8400-e29b-41d4-a716-446655440000/pages/5/retry
    ```

    Reprocessa a página 5 do job especificado.

    ## Permissões:
    - Apenas o dono do job (verificado no MySQL) pode reprocessar a página.
      Jobs de outros usuários retornam 404.
    """
    redis_client = get_redis_client()

    # Ownership já validada em owned_page -> authorized(Job) (spec 0014)
    # (MySQL como fonte da verdade). db_page vem da mesma dependência.

    # If page doesn't exist in MySQL, try to get it from Redis (backwards compatibility)
    if not db_page:
        # Try to find the page job in Redis
        page_job_id = redis_client.get_page_job_id_by_number(job_id, page_number)

        if page_job_id:
            # Get page status from Redis
            page_status = redis_client.get_job_status(page_job_id)

            if not page_status or page_status.get("status") != "failed":
                raise _coded(400, "PAGE_NOT_FAILED", page_number=page_number,
                             status=page_status.get("status") if page_status else "unknown")

            # Create the page record in MySQL for future tracking
            try:
                from uuid import uuid4
                db_page = Page(
                    id=str(uuid4()),
                    job_id=job_id,
                    page_number=page_number,
                    page_job_id=page_job_id,
                    status=DBJobStatus.FAILED,
                    error_message=page_status.get("error", "Unknown error")
                )
                db.add(db_page)
                db.commit()
                logger.info(f"Created Page record in MySQL for page {page_number} (migrated from Redis)")
            except Exception as e:
                logger.error(f"Failed to create Page record: {e}")
                db.rollback()
                # Continue anyway - we can still retry using Redis data
        else:
            raise _coded(404, "PAGE_NOT_FOUND_IN_JOB", page_number=page_number, job_id=job_id)
    else:
        # Check if page actually failed
        if db_page.status != DBJobStatus.FAILED:
            raise _coded(400, "PAGE_NOT_FAILED", page_number=page_number, status=db_page.status.value)

        # Check retry limit (max 3 attempts)
        if db_page.retry_count >= 3:
            raise _coded(400, "PAGE_RETRY_LIMIT", page_number=page_number)

    # Get main job info to access original file
    db_job = owned_job if (owned_job is not None and owned_job.id == job_id) else None
    if not db_job:
        raise _coded(404, "MAIN_JOB_NOT_FOUND")

    from shared import error_catalog

    # Lock the MAIN job row: DELETE /jobs/{id}/source takes the same lock, so the
    # original cannot be deleted between finding it here and the retry being queued
    db_job = lock_job(db, job_id)
    if db_job is None:
        raise _coded(404, "MAIN_JOB_NOT_FOUND")
    try:
        db.refresh(db_page, with_for_update=True)
    except Exception:  # a page migrated from Redis whose row could not be saved
        pass
    if db_page.status != DBJobStatus.FAILED:
        db.rollback()
        raise _coded(400, "PAGE_NOT_FAILED", page_number=page_number, status=db_page.status.value)

    logger.info(f"Retrying page {page_number} of job {job_id} for user {current_user.username}")

    try:
        from workers.tasks import process_page
    except ImportError as e:
        logger.error(f"Celery tasks not available: {e}")
        db.rollback()
        raise _coded(503, "QUEUE_UNAVAILABLE")

    # Same path as the admin bulk retry and the monitoring auto-retry: the original
    # is located first (nothing is changed when it is gone), then the page waits
    # for its retry and the MAIN job is open again, all under the job's row lock
    settings = get_settings()
    try:
        queued, failed = page_retry.requeue_pages(
            db, db_job, [db_page], user_id=current_user.id,
            remote_use=lambda: can_use_remote(current_user, session_factory=SessionLocal),
            enqueue=process_page.delay, celery=_engine_celery(),
            minio_factory=lambda: get_minio_client(), temp_root=settings.temp_storage_path,
            today_queue=settings.celery_task_default_queue, redis_client=redis_client,
            session_factory=SessionLocal,
        )
    except page_retry.SourceNotAvailable:
        raise HTTPException(status_code=409, detail=error_catalog.detail("SOURCE_NOT_AVAILABLE"))
    except Exception as e:
        db.rollback()
        logger.error(f"Could not queue the retry of page {page_number} of job {job_id}: {e}")
        raise _coded(503, "DATABASE_UNAVAILABLE") from None
    if failed or not queued:
        # Nothing was queued: the page and the MAIN job were put back as they were
        raise _coded(500, "PAGE_RETRY_FAILED")
    new_page_job_id = queued[0][1]
    db.refresh(db_page)

    logger.info(f"Page {page_number} of job {job_id} enqueued for retry with new job_id {new_page_job_id}")

    return {
        "message": render("PAGE_RETRY_QUEUED", page_number=page_number, attempt=db_page.retry_count),
        "job_id": job_id,
        "page_number": page_number,
        "new_page_job_id": new_page_job_id,
        "status": "queued",
        "retry_count": db_page.retry_count,
        "retry_limit": 3,
    }


def _raise_if_source_purged(job: Optional[Job]) -> None:
    """410 SOURCE_PURGED: the job's source files (original + page PDFs) were deleted."""
    deleted_at = source_deleted_at(job)
    if deleted_at is None:
        return
    from shared import error_catalog

    body = error_catalog.detail("SOURCE_PURGED", context={
        "deleted_at": deleted_at.strftime("%d/%m/%Y %H:%M") + " UTC"})
    body["source_deleted_at"] = deleted_at.isoformat() + "Z"
    raise HTTPException(status_code=410, detail=body)


@router.get("/jobs/{job_id}/pages/{page_number}/pdf", summary="URL temporária do PDF de uma página")
async def get_page_pdf(
    job_id: str,
    page_number: int,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db_page: Optional[Page] = Depends(_page_read),
):
    """
    Devolve uma **URL pré-assinada de curta duração** para o PDF de uma página.

    ## Autenticação
    Obrigatória. Só o dono do job (verificado no MySQL) recebe a URL; jobs de
    outros usuários retornam 404, igual aos demais endpoints de job.

    Este endpoint já foi público e redirecionava (307) para uma URL pública do
    MinIO — quem tivesse um UUID de job lia o PDF de qualquer usuário. Agora o
    bucket é privado e o acesso é sempre por URL assinada com TTL curto.

    ## Parâmetros:
    - `job_id`: ID do job principal
    - `page_number`: Número da página (1-indexed)

    ## Retorno (JSON, não é mais um redirect):
    ```json
    {
      "job_id": "550e8400-e29b-41d4-a716-446655440000",
      "page_number": 5,
      "url": "http://127.0.0.1:9000/ingestify-pages/pages/<job_id>/page_0005.pdf?X-Amz-...",
      "expires_in": 900,
      "expires_at": "2026-08-26T12:15:00+00:00"
    }
    ```

    - `url`: URL assinada, para ser buscada **diretamente** pelo navegador. Não
      aceita header `Authorization` (e não precisa dele).
    - `expires_in`: validade em segundos a partir de agora.
    - `expires_at`: instante de expiração em UTC (ISO-8601). O cliente deve
      pedir uma URL nova depois disso em vez de reutilizar a antiga.

    Um redirect não serviria: o header `Authorization` do chamador não sobrevive
    ao salto para o MinIO, e o cliente precisa saber quando a URL expira.

    ## Atenção
    A query string faz parte da assinatura — acrescentar qualquer parâmetro
    (`?t=<timestamp>`, por exemplo) invalida a URL e gera 403 no MinIO.
    """
    # Ownership já validada em owned_page -> authorized(Job) (spec 0014)
    # (MySQL como fonte da verdade).
    if not db_page:
        raise _coded(404, "PAGE_NOT_FOUND", page_number=page_number)
    _raise_if_source_purged(db_page.job)

    minio_client = get_minio_client()

    # If page has MinIO path stored, use it
    if db_page.minio_page_path:
        minio_object_path = db_page.minio_page_path
    else:
        # Fallback to expected path pattern
        minio_object_path = f"pages/{job_id}/page_{page_number:04d}.pdf"

    # Check if file exists in MinIO
    if not minio_client.file_exists(minio_client.bucket_pages, minio_object_path):
        raise _coded(404, "PAGE_PDF_NOT_FOUND", page_number=page_number)

    # O host da requisição serve para descobrir o endereço do MinIO visível pelo
    # navegador quando MINIO_PUBLIC_ENDPOINT não está configurado. A assinatura
    # cobre esse host, por isso ele precisa ser o mesmo que o navegador usará.
    request_host = request.headers.get("host")

    expires = timedelta(seconds=PAGE_PDF_URL_TTL_SECONDS)
    expires_at = datetime.now(timezone.utc) + expires

    try:
        presigned_url = minio_client.get_presigned_url(
            minio_client.bucket_pages,
            minio_object_path,
            expires=expires,
            request_host=request_host,
        )
    except Exception as e:
        logger.error(
            f"Failed to sign URL for page {page_number} of job {job_id}: {e}",
            exc_info=True,
        )
        raise _coded(503, "FILE_STORAGE_UNAVAILABLE")

    logger.info(
        f"Issued presigned PDF URL for page {page_number} of job {job_id} "
        f"to user {current_user.id} (ttl {PAGE_PDF_URL_TTL_SECONDS}s)"
    )

    return {
        "job_id": job_id,
        "page_number": page_number,
        "url": presigned_url,
        "expires_in": PAGE_PDF_URL_TTL_SECONDS,
        "expires_at": expires_at.isoformat(),
    }


# Big MinIO uploads get their own small pool so they cannot starve auth in the default one.
_upload_limiter = None  # created lazily: anyio 3 needs a running loop


async def _minio_upload(client, **kwargs):
    global _upload_limiter
    if _upload_limiter is None:
        _upload_limiter = anyio.CapacityLimiter(8)
    return await anyio.to_thread.run_sync(
        functools.partial(client.upload_file, **kwargs), limiter=_upload_limiter
    )


HEALTH_CACHE_SECONDS = 5.0
_health_lock = threading.Lock()
_health_cache: dict = {"at": 0.0, "payload": None}


def _compute_health() -> HealthCheckResponse:
    redis_client = get_redis_client()
    es_client = get_es_client()

    # Check Redis
    redis_ok = redis_client.ping()

    # Check Elasticsearch
    es_ok = es_client.health_check()

    # Check Celery workers
    worker_count = 0
    try:
        from workers.celery_app import celery_app
        inspect = celery_app.control.inspect(timeout=1.0)
        stats = inspect.stats()
        worker_count = len(stats) if stats else 0
    except Exception as e:
        logger.warning(f"Could not check Celery workers: {e}")

    # Determine overall status
    if redis_ok and es_ok and worker_count > 0:
        status = "healthy"
    elif redis_ok and worker_count > 0:
        status = "degraded"  # ES down but can still work
    else:
        status = "unhealthy"

    return HealthCheckResponse(
        status=status,
        version=API_VERSION,
        redis=redis_ok,
        workers={
            "active": worker_count,
            "available": worker_count,
            "elasticsearch": es_ok,
        },
        timestamp=datetime.utcnow(),
    )


@router.get("/health", summary="Verificar saúde da API", response_model=HealthCheckResponse)
def health_check():
    """Health check endpoint"""
    # Sync on purpose: the Celery inspect blocks for ~1-2 s, and FastAPI runs a plain def
    # in its threadpool. As async def it froze the event loop on every container
    # healthcheck and dropped live sessions with LIVE_BACKPRESSURE.
    # Single-flight + short cache: callers that find a probe in flight never wait on the
    # lock (that would pin a threadpool token each); they get the last result, even
    # stale, or 503 if there is none yet.
    if not _health_lock.acquire(blocking=False):
        response = _health_cache["payload"]
        if response is None:
            # Cold start: same status body as any other 503, flagged as not yet probed
            response = HealthCheckResponse(
                status="unhealthy", version=API_VERSION, redis=False,
                workers={"active": 0, "available": 0, "elasticsearch": False, "probe_in_progress": True},
                timestamp=datetime.utcnow())
    else:
        try:
            response = _health_cache["payload"]
            if response is None or time.monotonic() - _health_cache["at"] >= HEALTH_CACHE_SECONDS:
                response = _compute_health()
                _health_cache["payload"] = response
                _health_cache["at"] = time.monotonic()
        finally:
            _health_lock.release()

    # Return 503 if unhealthy (the timestamp is a datetime: encode before HTTPException)
    if response.status == "unhealthy":
        raise HTTPException(status_code=503, detail=jsonable_encoder(response))

    return response
