"""Full image submission and cancellation; native image endpoints stay intact."""
import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from shared.models import Job, JobStatus, ImageAnalysisRun as Run, ImageAnalysisSubmission as Submission
from shared.config import get_settings
from shared.image_full import fingerprint, TERMINAL
from shared.job_configuration import save_configuration
from shared.minio_client import get_minio_client
from shared.tags import set_job_tags
from shared.schemas import ImageFullAnalyzeResponse
from shared.datalake.errors import DatalakeError
from shared.datalake.service import prepare_destination, bind_destination
from shared.error_catalog import render


def _error(*args, **kwargs):
    # api.image_routes imports this module lazily: import it lazily too.
    from api.image_routes import _error as envelope
    return envelope(*args, **kwargs)


class _AttemptRace(Exception):
    """Another request started the next attempt of this Idempotency-Key first."""


@dataclass
class Previous:
    """The latest attempt recorded for one (user, Idempotency-Key)."""
    row: Submission
    job_id: str
    attempt: int
    failed: bool  # FAILED for good: the same key starts the next attempt


def lookup(db, user_id, key_hash, request_hash):
    """
    The latest attempt of a key (None when the key is new). 410 when its job was
    deleted, 409 when the key was used for another request.

    Idempotency-Key covers one *attempt*: while the latest attempt is queued,
    running or settled other than FAILED, the same key replays it; once it FAILED
    for good, the same key starts attempt+1 (a new job), so a retry with the same
    key never returns the failed job.
    """
    row = db.query(Submission).filter_by(user_id=user_id, key_hash=key_hash).first()
    if row is None:
        return None
    job = db.get(Job, row.job_id) if row.job_id else None
    if row.deleted_at or job is None:
        if row.deleted_at and row.purged_at and row.deleted_at < datetime.utcnow()-timedelta(hours=24):
            db.delete(row)
            db.commit()
            return None
        raise _error(410, 'IMAGE_JOB_DELETED')
    if row.request_hash != request_hash:
        raise _error(409, 'IMAGE_IDEMPOTENCY_KEY_REUSED')
    return Previous(row=row, job_id=row.job_id, attempt=row.attempt or 1, failed=job.status == JobStatus.FAILED)


def _attach_callback(db, job_id, callback_url, wait=False):
    """
    A replay's `callback_url` (validated by the route) on the job it returns, as
    /upload does for a duplicate: last URL wins, a finished job sends its event to a
    new URL now, the same URL never gets it twice (shared.webhooks.attach_callback).
    """
    if not callback_url:
        return
    from shared import service_tiers, webhooks
    job = db.get(Job, job_id)
    # wait=true on a flex job is refused by run_full (REQUIRES_ASYNC): it changes nothing
    if job is not None and not (wait and service_tiers.of(job.service_tier) == service_tiers.FLEX):
        webhooks.attach_callback(db, job, callback_url)
        db.commit()


def replay(db, user_id, key_hash, request_hash):
    """The job a repeated request returns, or None when it must create one."""
    previous = lookup(db, user_id, key_hash, request_hash)
    return previous.job_id if previous is not None and not previous.failed else None


def submit(request, http_request, image_bytes, filename, current_user, db, tags, plan, service_tier=None):
    from api.image_routes import _validate_image_bytes, _safe_filename, _location_step
    from api.projects_api import resolve_upload_location
    settings = get_settings()
    key = http_request.headers.get('Idempotency-Key')
    if not key or not key.strip() or len(key) > 128:
        raise _error(422, 'IMAGE_IDEMPOTENCY_KEY_REQUIRED')
    mime = _validate_image_bytes(image_bytes)
    name = _safe_filename(filename, mime)
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    standalone_faces = hasattr(request, 'face_options')
    mode = 'faces' if standalone_faces else 'full'
    raw_options = request.face_options.effective() if standalone_faces else request.full_options.model_dump(mode='json')
    request_hash = fingerprint({'image_sha256': hashlib.sha256(image_bytes).hexdigest(), 'filename': name,
        'mode': mode, 'options': raw_options, 'location': {'project': request.project, 'project_id': request.project_id,
        'folder': request.folder, 'folder_id': request.folder_id}, 'tags': tags,
        'datalake': request.datalake.model_dump(mode='json') if request.datalake else None})
    # purge_source is deliberately not part of request_hash: a replay of the key
    # returns the existing attempt unchanged, whatever purge_source it carries (it
    # neither turns purging on nor off for that job: DELETE /jobs/{id}/source does).
    # Neither is output_format: it only chooses how this response is rendered (the
    # default stored on the job is the one of the request that created it). Nor
    # service_tier (spec 0025): keys from before it must keep replaying, and a replay
    # answers with the tier its job already has. Nor callback_url (spec 0027): a replay
    # that brings one attaches it to the existing job (_attach_callback)
    callback_url = getattr(request, 'callback_url', None)
    previous = lookup(db, current_user.id, key_hash, request_hash)
    if previous is not None and not previous.failed:
        _attach_callback(db, previous.job_id, callback_url, getattr(request, 'wait', False))
        return previous.job_id, previous.attempt
    face_models = []
    if standalone_faces or raw_options.get('profile') == 'image-full-v2':
        from api.face_routes import require_faces
        face_models = require_faces(raw_options['mode'] if standalone_faces else 'expressions',
                                    'faces' if standalone_faces else 'vision')['models']
        if not standalone_faces:
            from api.image_routes import _read_capabilities_heartbeat
            try:
                native = _read_capabilities_heartbeat() or {}
            except Exception:
                native = {}
            if not native.get('dependencies_installed') or not native.get('model_downloaded'):
                raise _error(503, 'FLORENCE_NOT_READY')
    try:
        destination = prepare_destination(db, current_user.id, request.datalake)
    except LookupError as exc:
        # Same text for a missing and a foreign connection (non-disclosure 404).
        # Same text for a missing and a foreign connection (non-disclosure 404).
        raise _error(404, 'DATALAKE_NOT_FOUND') from exc
    except DatalakeError as exc:
        raise _error(422, exc.code, text=str(exc)) from exc  # rendered in the request language
    except ValueError as exc:
        raise _error(422, 'DATALAKE_DESTINATION_REJECTED') from exc
    except Exception as exc:
        raise _error(502, 'DATALAKE_DESTINATION_UNREACHABLE') from exc
    location = _location_step(resolve_upload_location, db, current_user, plan, http_request.url.path)
    job_id = str(uuid4())
    storage = get_minio_client()
    source_path = f'images/{job_id}/source'
    options = dict(raw_options)
    if not standalone_faces:
        options['generation']['max_new_tokens'] = options['generation']['max_new_tokens'] or settings.vision_max_new_tokens
        options['generation']['num_beams'] = options['generation']['num_beams'] or settings.vision_num_beams
    now = datetime.utcnow()
    deadline_seconds = min(options['deadline_seconds'], 300 if standalone_faces else settings.vision_full_task_timeout_seconds, 300 if standalone_faces else 900)
    options['deadline_seconds'] = deadline_seconds
    configuration = {'mode': mode, ('face_options' if standalone_faces else 'full_options'): options, 'provider': settings.vision_provider,
                     'model': {'model_id': settings.vision_model_id, 'revision': settings.vision_model_revision,
                               'device': 'pending', 'dtype': 'pending'}}
    if face_models:
        configuration['face_models'] = face_models
    try:
        job = Job(id=job_id, user_id=current_user.id, filename=name, name=name, source_type='image',
            mime_type=mime, file_size_bytes=len(image_bytes), file_checksum=hashlib.sha256(image_bytes).hexdigest(),
            job_type='MAIN', status=JobStatus.PENDING, created_at=now,
            project_id=location.project_id, folder_id=location.folder_id, service_tier=service_tier,
            callback_url=callback_url)
        db.add(job)
        db.flush()
        set_job_tags(job, tags)
        save_configuration(db, job, operation='image', options=configuration, provider='facial' if standalone_faces else settings.vision_provider, model='enet_b0_8_best_afew' if standalone_faces else settings.vision_model_id)
        bind_destination(db, job, destination)
        if getattr(request, 'purge_source', False):
            # Durable on the job: finish() writes the report without the image and
            # the purge runs once the job settles (shared.job_source, "Image jobs")
            from shared.job_source import save_purge_option
            save_purge_option(db, job)
        from shared.job_source import save_output_format_option
        save_output_format_option(db, job, getattr(request, 'output_format', 'json'))
        if previous is None:
            attempt = 1
            db.add(Submission(user_id=current_user.id, key_hash=key_hash, request_hash=request_hash,
                              job_id=job_id, attempt=attempt))
        else:
            # Compare-and-set on the key's row: only one request moves it from the
            # failed attempt to the next one (the loser replays the winner's job)
            attempt = previous.attempt + 1
            moved = db.query(Submission).filter(
                Submission.id == previous.row.id, Submission.attempt == previous.attempt,
                Submission.job_id == previous.job_id,
            ).update({'attempt': attempt, 'job_id': job_id}, synchronize_session=False)
            if moved != 1:
                raise _AttemptRace()
        from shared.face_analysis import profile
        db.add(Run(job_id=job_id, profile=profile(configuration), options=configuration, source_path=source_path,
                   deadline_at=now+timedelta(seconds=deadline_seconds), dispatch_after=now))
        db.flush()  # Unique idempotency key owns this transaction before object write.
        if not storage.upload_file(bucket_name=storage.bucket_results, object_name=source_path,
            file_data=image_bytes, content_type=mime):
            raise RuntimeError('Source persistence unavailable')
        if hashlib.sha256(storage.download_file(storage.bucket_results, source_path)).hexdigest() != job.file_checksum:
            raise RuntimeError('Source checksum mismatch')
        db.commit()  # Source + key + configuration + outbox/run are ready together.
    except (IntegrityError, _AttemptRace):
        db.rollback()
        db.expire_all()
        previous = lookup(db, current_user.id, key_hash, request_hash)
        if previous is None or previous.failed:
            raise _error(503, 'IMAGE_SUBMISSION_CONFLICT')
        _attach_callback(db, previous.job_id, callback_url, getattr(request, 'wait', False))
        return previous.job_id, previous.attempt
    except Exception as exc:
        db.rollback()
        storage.delete_folder(storage.bucket_results, f'images/{job_id}/')
        raise _error(503, 'IMAGE_PERSIST_FAILED') from exc
    from workers.image_full_tasks import dispatch
    try:
        dispatch(job_id)
    except Exception:
        # Durable outbox is recovered by beat. Never lose the owned request.
        pass
    return job_id, attempt


def _terminal_job(bind, job_id):
    """A short-lived read of the job: (status, result path) once it has a result, else None."""
    from sqlalchemy.orm import Session

    with Session(bind=bind) as s:
        job = s.get(Job, job_id)
        if job and job.status.value in TERMINAL and job.minio_result_path:
            return job.status.value, job.minio_result_path
    return None


def _tier_fields(db, job_id, tier):
    """
    service_tier_requested / service_tier of the answer (spec 0025): the applied tier
    is the job's own, so a replayed Idempotency-Key reports the tier its job runs at
    """
    if tier is None:
        return {}
    from shared import service_tiers
    job = db.get(Job, job_id)
    return {'service_tier_requested': tier.requested,
            'service_tier': service_tiers.of(job.service_tier if job is not None else tier.applied)}


def _flex_job(db, job_id) -> bool:
    from shared import service_tiers
    job = db.get(Job, job_id)
    return job is not None and service_tiers.of(job.service_tier) == service_tiers.FLEX


async def run_full(request, http_request, image_bytes, filename, user, db, tags, plan, tier=None):
    job_id, attempt = await run_in_threadpool(submit, request, http_request, image_bytes, filename, user, db, tags,
                                              plan, tier.applied if tier is not None else None)
    tier_fields = await run_in_threadpool(_tier_fields, db, job_id, tier)
    if request.wait and await run_in_threadpool(_flex_job, db, job_id):
        # A replayed Idempotency-Key: the request resolved to a synchronous tier, but the
        # job it returns runs at flex and may wait hours in the backlog. Waiting on it
        # would sidestep CA7; the job stays queued and is polled with its id
        from shared import service_tiers
        raise _error(422, service_tiers.REQUIRES_ASYNC, job_id)
    if request.wait:
        # Give the request's connection back while waiting (up to the vision timeout):
        # holding it, and polling it on the event loop, exhausted the pool under load.
        # commit() ends the transaction (releasing the connection); polling below uses
        # its own short-lived sessions off the event loop.
        bind = db.get_bind()
        db.commit()
        deadline = asyncio.get_running_loop().time()+get_settings().vision_request_timeout_seconds
        while asyncio.get_running_loop().time() < deadline:
            settled = await run_in_threadpool(_terminal_job, bind, job_id)
            if settled:
                status, result_path = settled
                storage = get_minio_client()
                try:
                    payload = json.loads(await run_in_threadpool(storage.download_file, storage.bucket_results, result_path))
                except Exception:
                    # The report can move (DELETE /jobs/{id}/source rewrites it under a
                    # new hash, then deletes the old one): re-read the path and retry
                    await asyncio.sleep(.25)
                    continue
                if getattr(request, 'output_format', 'json') == 'markdown':
                    from api.image_routes import markdown_response
                    from shared.vision_markdown import render_result
                    return markdown_response(render_result(payload, job_id=job_id))
                from shared.schemas import FaceAnalyzeResponse
                response = FaceAnalyzeResponse if hasattr(request, 'face_options') else ImageFullAnalyzeResponse
                # The result body keeps its exact keys (spec 0025 CA4a): the tier is in the
                # 202 and in GET /jobs/{id}
                return response(job_id=job_id, status=status, attempt=attempt, **payload)
            await asyncio.sleep(.25)
        raise HTTPException(504, {'error_code': 'VISION_TIMEOUT', 'message': render('VISION_TIMEOUT_FULL'),
            'job_id': job_id, 'poll_url': f'/jobs/{job_id}', 'result_url': f'/jobs/{job_id}/result'})
    job = db.get(Job, job_id)
    return JSONResponse(status_code=202, content={'job_id': job_id, 'status': 'queued' if job.status == JobStatus.PENDING else job.status.value,
        'created_at': job.created_at.isoformat()+'Z', 'message': render('IMAGE_FULL_ANALYSIS_QUEUED'), 'attempt': attempt,
        'poll_url': f'/jobs/{job_id}', 'result_url': f'/jobs/{job_id}/result', **tier_fields})
