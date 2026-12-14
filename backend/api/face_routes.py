"""Dedicated facial APIs reuse the durable image submission contract."""
import json
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session
from shared import service_tiers
from shared.config import get_settings
from shared.database import get_db
from shared.error_catalog import render
from shared.models import User
from shared.schemas import (CALLBACK_URL_DESCRIPTION, FACE_PURGE_SOURCE_DESCRIPTION, IMAGE_OUTPUT_FORMAT_DESCRIPTION, IMAGE_OUTPUT_FORMAT_IDEMPOTENCY,
                            FaceAnalyzeRequest, FaceAnalyzeResponse, ImageFullQueuedResponse, ImageOutputFormat)
from shared.face_analysis import FaceOptions, FaceRequestOptions, FullFaceOptions
from api.iam_deps import require
from api.image_routes import _error, markdown_responses

router = APIRouter(prefix='/images/faces', tags=['Vision'])


def face_capabilities(lane='faces'):
    """Facial readiness of the worker that runs the job.

    Standalone faces (lane ``faces``) runs on the faces worker (FACES_QUEUE) and reads
    its heartbeat; Full ``image-full-v2`` runs its facial stages inside worker-vision
    (lane ``vision``) and reads the vision heartbeat. A queue shared by both workers
    (FACES_QUEUE equal to VISION_QUEUE, the rollback) keeps reading the vision one.
    """
    from api.image_routes import _read_capabilities_heartbeat, _read_faces_heartbeat
    settings = get_settings()
    shared_queue = settings.faces_queue == settings.vision_queue
    try:
        heartbeat = (_read_faces_heartbeat() if lane == 'faces' and not shared_queue
                     else _read_capabilities_heartbeat()) or {}
    except Exception:
        heartbeat = {}
    native = heartbeat.get('faces', {}) if settings.face_analysis_enabled else {}
    return {**native, 'enabled': settings.face_analysis_enabled,
            'ready': bool(settings.face_analysis_enabled and native.get('ready')),
            'reason': None if native.get('ready') and settings.face_analysis_enabled else ('disabled' if not settings.face_analysis_enabled else 'worker_unavailable'),
            'stages': native.get('stages', {}), 'models': native.get('models', []),
            'options_schema': FaceRequestOptions.model_json_schema(),
            'full_options_schema': FullFaceOptions.model_json_schema(),
            'defaults': FaceRequestOptions().effective(), 'max_image_size_mb': settings.vision_max_image_size_mb,
            'max_image_pixels': settings.vision_max_image_pixels}


def require_faces(mode, lane='faces'):
    capabilities = face_capabilities(lane)
    tasks = ['face_detection'] + (['face_movements', 'face_expression_classification'] if mode == 'expressions' else [])
    if not capabilities['enabled'] or not all(capabilities['stages'].get(task, {}).get('ready') for task in tasks):
        raise HTTPException(503, {'error_code': 'FACE_UNAVAILABLE', 'message': render('FACE_UNAVAILABLE'),
                                  'stages': capabilities['stages']})
    return capabilities


@router.get('/capabilities', summary="Modelos, parâmetros e prontidão da análise facial")
def capabilities(user: User = Depends(require("images.analyze"))):
    return face_capabilities()


@router.post('', response_model=FaceAnalyzeResponse | ImageFullQueuedResponse, status_code=202,
             responses=markdown_responses("Relatório facial (wait=true com output_format=markdown)"),
             summary="Detectar rostos e expressões (JSON base64)")
async def analyze(request: FaceAnalyzeRequest, http_request: Request,
                  user: User = Depends(require("images.analyze")), db: Session = Depends(get_db),
                  idempotency_key: str = Header(..., min_length=1, max_length=128)):
    from api.image_routes import (_checked_callback_url, _decode_base64_image, _plan_location, _json_location,
                                  parse_tags_or_422, resolve_service_tier)
    from api.image_full_routes import run_full
    request.callback_url = _checked_callback_url(request.callback_url)
    tier = resolve_service_tier(http_request, user, db, request.service_tier, request.wait)
    plan = _plan_location(db, user, http_request, _json_location(request))
    return await run_full(request, http_request, _decode_base64_image(request.image_base64), request.filename,
                          user, db, parse_tags_or_422(request.tags), plan, tier=tier)


@router.post('/upload', response_model=FaceAnalyzeResponse | ImageFullQueuedResponse, status_code=202,
             responses=markdown_responses("Relatório facial (wait=true com output_format=markdown)"),
             summary="Detectar rostos e expressões (multipart)")
async def upload(http_request: Request, file: UploadFile = File(...), face_options: str | None = Form(None),
                 wait: bool = Form(False), project: str | None = Form(None), project_id: str | None = Form(None),
                 folder: str | None = Form(None), folder_id: str | None = Form(None), tags: str | None = Form(None),
                 datalake: str | None = Form(None),
                 purge_source: bool = Form(False, description=FACE_PURGE_SOURCE_DESCRIPTION),
                 output_format: ImageOutputFormat = Form(
                     'json', description=IMAGE_OUTPUT_FORMAT_DESCRIPTION + IMAGE_OUTPUT_FORMAT_IDEMPOTENCY),
                 service_tier: str | None = Form('auto', description=service_tiers.DESCRIPTION),
                 callback_url: str | None = Form(None, description=CALLBACK_URL_DESCRIPTION),
                 idempotency_key: str = Header(..., min_length=1, max_length=128),
                 user: User = Depends(require("images.analyze")), db: Session = Depends(get_db)):
    from api.image_routes import _checked_callback_url, _plan_location, _json_location, resolve_service_tier
    from api.image_full_routes import run_full
    from shared.tags import parse_tags
    from pydantic import ValidationError
    fields = await http_request.form()
    allowed = {'file', 'face_options', 'wait', 'project', 'project_id', 'folder', 'folder_id', 'tags', 'datalake', 'purge_source', 'output_format', 'service_tier', 'callback_url'}
    if set(fields)-allowed or any(len(fields.getlist(name)) != 1 for name in fields):
        raise _error(422, 'FACE_UPLOAD_FIELDS_INVALID')
    callback_url = _checked_callback_url(callback_url)
    try:
        request = FaceAnalyzeRequest(image_base64='multipart', filename=file.filename,
            project=project, project_id=project_id, folder=folder, folder_id=folder_id, wait=wait,
            purge_source=purge_source, output_format=output_format, callback_url=callback_url,
            face_options=json.loads(face_options) if face_options else {}, datalake=json.loads(datalake) if datalake else None)
        parsed_tags = parse_tags(tags)
    except (ValueError, TypeError, ValidationError) as exc:
        raise _error(422, 'FACE_REQUEST_INVALID') from exc
    tier = resolve_service_tier(http_request, user, db, service_tier, wait)
    plan = _plan_location(db, user, http_request, _json_location(request))
    return await run_full(request, http_request, await file.read(get_settings().vision_max_image_size_mb * 1024 * 1024 + 1), file.filename, user, db, parsed_tags, plan, tier=tier)
