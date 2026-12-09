"""Full image batches, durable checkpoints and outbox/watchdog recovery."""
import io
import logging
import math
import hashlib
import shutil
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4
from celery.worker.request import Request
from shared.database import SessionLocal
from shared.models import Job, ImageAnalysisRun as Run, ImageAnalysisStep as Step, EngineUsage
from shared.config import get_settings
from shared.minio_client import get_minio_client
from shared.image_analysis import claim, guard, next_step, save_step, resolve, resolve_faces, finish, locked, LostLease, TERMINAL
from shared import face_analysis as facial
from workers.celery_app import celery_app

logger = logging.getLogger(__name__)


class DeadlineRequest(Request):
    """Set the pool's hard timer after queue wait, before pool execution."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.limit_remaining()

    def limit_remaining(self):
        with SessionLocal() as db:
            run = db.get(Run, self.kwargs['job_id'])
            remaining = max(1, math.ceil((run.deadline_at-datetime.utcnow()).total_seconds())) if run else 1
        self.time_limits = (remaining, max(1, remaining-10))



class Control:
    """
    The run's lease, checked between steps and renewed every 5 s by a daemon thread.
    The thread also beats the attempt's accounting claim: the run's own usage_id
    (local attempts), or `beat` when the attempt keeps its claim elsewhere (a remote
    faces attempt: workers/engines/remote_faces.py).
    """
    def __init__(self, job_id, holder, fence, session_factory=None, beat=None):
        self.job_id, self.holder, self.fence = job_id, holder, fence
        self.session_factory, self.beat = session_factory, beat
        self.reason = None
        self.last = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.renew, daemon=True)

    def check(self, force=False):
        if self.reason:
            return False
        if force or time.monotonic()-self.last > .5:
            try:
                guard(self.job_id, self.holder, self.fence, self.session_factory)
                self.last = time.monotonic()
            except LostLease as exc:
                self.reason = str(exc)
            except Exception:
                self.reason = 'authority_unavailable'
        return self.reason is None

    def renew(self):
        while not self.stop.wait(5):
            if not self.check(True):
                return
            if self.beat is not None:
                try:
                    beating = self.beat()
                except Exception:  # noqa: BLE001 - the next beat retries; the lease is what counts
                    beating = True
                if not beating:
                    self.reason = 'accounting_claim_lost'
                    return
                continue
            with (self.session_factory or SessionLocal)() as db:
                run = db.get(Run, self.job_id)
                usage_id = run.usage_id if run else None
            if usage_id:
                from shared.engines import ledger
                if not ledger.heartbeat(usage_id, self.holder):
                    self.reason = 'accounting_claim_lost'
                    return


class SourceUnavailable(RuntimeError):
    """The run's durable source could not be read (storage down): nothing is wrong with the image"""


class Source:
    """What prepare_source() leaves for the steps: the normalized bitmap and its persisted preview"""
    def __init__(self, bitmap, width, height, preview_path, preview_png, native_prepared):
        self.bitmap, self.width, self.height = bitmap, width, height
        self.preview_path, self.preview_png, self.native_prepared = preview_path, preview_png, native_prepared


def prepare_source(job_id, holder, fence, options, source, storage, *, model=None, check=None, path=None,
                   session_factory=None):
    """
    Download the run's durable source, verify its checksum, decode the normalized bitmap
    (EXIF-transposed RGB, the pixel limit checked) and persist it as the run's preview,
    under the lease. Raises LostLease with the run's reason code for an image the run can
    never analyse (source_checksum_mismatch, image_pixel_limit) or a lost lease, and
    SourceUnavailable when the source cannot be read. `path` (the local worker) keeps a
    copy on disk for the Florence model; without it nothing is written to disk.
    """
    factory = session_factory or SessionLocal
    settings = get_settings()
    try:
        raw = storage.download_file(storage.bucket_results, source)
    except Exception as exc:
        raise SourceUnavailable(type(exc).__name__) from None
    with factory() as db:
        job = db.get(Job, job_id)
        expected = job.file_checksum if job else None
    if not expected or hashlib.sha256(raw).hexdigest() != expected:
        raise LostLease('source_checksum_mismatch')
    native_prepared = False
    if path is not None:
        path.write_bytes(raw)
    if facial.profile(options) == 'image-full-v1' and hasattr(model, 'prepare_full'):
        bitmap, width, height = model.prepare_full(path, check)
        native_prepared = True
    else:
        from PIL import Image, ImageOps
        try:
            with Image.open(path if path is not None else io.BytesIO(raw)) as opened:
                bitmap = ImageOps.exif_transpose(opened).convert('RGB')
        except Exception:
            # An image that cannot be decoded never will be: the reason the local task
            # always gave it (execution_interrupted), raised so every caller ends the run
            raise LostLease('execution_interrupted') from None
        width, height = bitmap.size
        if width * height > settings.vision_max_image_pixels:
            bitmap.close()
            raise LostLease('image_pixel_limit')
    del raw
    try:
        preview = io.BytesIO()
        bitmap.save(preview, format='PNG')
        preview_data = preview.getvalue()
        preview_path = f'images/{job_id}/preview/{fence}-{hashlib.sha256(preview_data).hexdigest()}.png'
        if not storage.upload_file(bucket_name=storage.bucket_results, object_name=preview_path, file_data=preview_data, content_type='image/png'):
            raise RuntimeError('Preview persistence unavailable')
        _publish_preview(job_id, holder, fence, options, storage, model, width, height, preview_path, factory)
    except BaseException:
        if not native_prepared:  # a prepared model owns its bitmap (close_full)
            bitmap.close()
        raise
    return Source(bitmap, width, height, preview_path, preview_data, native_prepared)


def _publish_preview(job_id, holder, fence, options, storage, model, width, height, preview_path, factory):
    with factory() as db:
        job, run = locked(db, job_id)
        from shared.image_analysis import check as check_lease, discard_object
        try:
            check_lease(db, job, run, holder, fence)
        except LostLease:
            # Fenced out (or the job settled and may have purged already): this
            # full-size copy of the original is nobody's preview, never keep it
            db.rollback()
            discard_object(storage, preview_path)
            raise
        run.width, run.height = width, height
        run.preview_path = preview_path
        run.options = {**run.options, 'model': model.info() if model else options['model']}
        db.commit()


def drive_steps(job_id, holder, fence, storage, control, run_step, *, session_factory=None):
    """
    The run's step loop: freeze the faces once detection is in, take the next pending
    step, run it (`run_step(item)` -> {output..., duration_ms}, or raises with an
    `error_code`) and checkpoint it, until nothing is pending. A failed step is saved
    with its code and the loop goes on; a lost lease stops it (LostLease).
    """
    while True:
        if not control.check(True):
            raise LostLease(control.reason)
        resolve_faces(job_id, holder, fence, storage, session_factory)
        item = next_step(job_id, holder, fence, session_factory)
        if item == 'limit':
            continue
        if item is None:
            if resolve(job_id, holder, fence, storage, session_factory):
                continue
            break
        step_started = time.monotonic()
        try:
            output = run_step(item)
            if not control.check(True):
                raise LostLease(control.reason)
            save_step(job_id, holder, fence, item, output, storage, session_factory=session_factory)
        except LostLease:
            raise
        except Exception as exc:
            # Preserve other independent outputs, without exposing exception internals.
            logger.warning('Full vision step failed: job=%s task=%s type=%s', job_id, item['task'], type(exc).__name__)
            duration = getattr(exc, 'replayed_duration_ms', None)  # a remote step's own time
            if duration is None:
                duration = round((time.monotonic()-step_started)*1000)
            save_step(job_id, holder, fence, item, {'duration_ms': duration}, storage,
                      reason=getattr(exc, 'error_code', 'inference_failed'), session_factory=session_factory)


def clean_after_holder(job_id, preview_path, storage, session_factory=None):
    """
    A holder is done with the run (whatever happened): a deleted job loses every object,
    a purged source its previews, and a preview this holder wrote that the run does not
    select is discarded.
    """
    with (session_factory or SessionLocal)() as db:
        job = db.get(Job, job_id)
        deleted = job is None
        purged = job is not None and job.source_deleted_at is not None
        run = db.get(Run, job_id)
        stale_preview = bool(preview_path and run is not None and run.preview_path != preview_path)
    if deleted:
        storage.delete_folder(storage.bucket_results, f'images/{job_id}/')
    elif purged:
        # The original was deleted (purge_source / DELETE /jobs/{id}/source) while
        # this holder still ran: whatever preview it wrote must go too
        storage.delete_folder(storage.bucket_results, f'images/{job_id}/preview/')
    elif stale_preview:
        from shared.image_analysis import discard_object
        discard_object(storage, preview_path)


@celery_app.task(bind=True, max_retries=0, name='workers.vision_tasks.run_full_image_task',
                 Request=DeadlineRequest, time_limit=900, soft_time_limit=890)
def run_full_image_task(self, job_id, usage_id=None):
    storage = get_minio_client()
    holder = str(uuid4())
    # The task's reservation (the backlog's, or place_now's) becomes the run's: the
    # backlog never writes run.usage_id. Without one the run's stands (place_now wrote
    # it); dispatch() clears it before sending a faces run down today's path
    claimed = claim(job_id, holder, **({'usage_id': usage_id} if usage_id else {}))
    if not claimed:
        if usage_id:
            close_unrun_attempt(usage_id, holder)
        return
    fence, options, source, deadline, usage_id = claimed
    model = None
    face_pipeline = None
    face_error = None
    native_error = None
    native_prepared = False
    bitmap = None
    control = Control(job_id, holder, fence)
    started = time.monotonic()
    accounting_claimed = False
    path = None
    preview_path = None
    try:
        if usage_id:
            from shared.engines import ledger
            from workers.engines.local import worker_name
            outcome, _ = ledger.claim(usage_id, holder, worker=worker_name())
            if outcome != ledger.CLAIMED:
                raise LostLease('accounting_claim_lost')
            accounting_claimed = True
        if not control.check(True):
            raise LostLease(control.reason)
        control.thread.start()
        from workers.vision.factory import get_image_describer
        if facial.profile(options) != 'image-faces-v1':
            try:
                model = get_image_describer()
            except Exception:
                if facial.profile(options) == 'image-full-v1':
                    raise
                native_error = 'vision_provider_unavailable'
        settings = get_settings()
        if model and (options['provider'] != settings.vision_provider or options['model']['model_id'] != settings.vision_model_id or options['model']['revision'] != settings.vision_model_revision):
            if facial.profile(options) == 'image-full-v1':
                raise LostLease('model_configuration_changed')
            native_error = 'model_configuration_changed'
        # The durable source, not a vanished handoff, is the authority.
        path = Path(settings.temp_storage_path) / 'images' / job_id / holder / 'full-source'
        path.parent.mkdir(parents=True, exist_ok=True)
        prepared = prepare_source(job_id, holder, fence, options, source, storage, model=model, check=control.check,
                                  path=path)
        bitmap, preview_path, native_prepared = prepared.bitmap, prepared.preview_path, prepared.native_prepared
        if facial.profile(options) != 'image-full-v1':
            from workers.vision.faces import FacePipeline
            try:
                face_pipeline = FacePipeline(facial.face_options(options), options['face_models'])
            except Exception as exc:
                face_error = getattr(exc, 'error_code', 'face_provider_unavailable')

        def run_step(item):
            nonlocal native_error, native_prepared
            if item['task'] in facial.FACIAL_TASKS:
                if face_error:
                    from workers.vision.faces import FaceFailure
                    raise FaceFailure(face_error)
                return face_pipeline.analyze(bitmap, item)
            native = {'task': item['task'], 'generation': options.get('full_options', {}).get('generation', {})}
            native.update({key: item['input'][key] for key in ('text_input', 'region') if key in item['input']})
            if native_error:
                from workers.vision.faces import FaceFailure
                raise FaceFailure(native_error)
            if not native_prepared and hasattr(model, 'prepare_full'):
                try:
                    model.prepare_full(path, control.check, bitmap=bitmap)
                except Exception:
                    native_error = 'vision_provider_unavailable'
                    raise
                native_prepared = True
                with SessionLocal() as db:
                    job, run = locked(db, job_id)
                    from shared.image_analysis import check
                    check(db, job, run, holder, fence)
                    run.options = {**run.options, 'model': model.info()}
                    db.commit()
            return model.analyze(path, native)

        drive_steps(job_id, holder, fence, storage, control, run_step)
        payload = finish(job_id, holder, fence, storage)
        return {'job_id': job_id, 'status': payload['image']['analysis_status'] if payload else 'unknown'}
    except BaseException as exc:
        reason = str(exc) if isinstance(exc, LostLease) else 'execution_interrupted'
        try:
            if reason == 'accounting_claim_lost':
                with SessionLocal() as db:
                    job, run = locked(db, job_id)
                    if run and run.holder == holder and run.fence == fence and run.status not in TERMINAL:
                        run.holder, run.lease_until = None, None
                        run.dispatch_after = datetime.utcnow() + timedelta(seconds=5)
                        db.commit()
            else:
                finish(job_id, holder, fence, storage, reason=reason)
        except Exception:
            logger.exception('Full vision awaits durable recovery: job=%s', job_id)
        return {'job_id': job_id, 'reason_code': reason}
    finally:
        control.stop.set()
        if control.thread.is_alive():
            control.thread.join(timeout=2)
        if face_pipeline:
            face_pipeline.close()
        if bitmap is not None and (not model or not hasattr(model, 'close_full') or not native_prepared):
            bitmap.close()
        if model and hasattr(model, 'close_full'):
            model.close_full()
        if usage_id and accounting_claimed:
            from shared.engines import ledger
            with SessionLocal() as db:
                usage = db.get(EngineUsage, usage_id)
                ours = usage and usage.status == 'running' and usage.holder == holder
                backlog = bool(ours) and usage.subject_type == 'job'  # faces through its route (FC4)
                job = db.get(Job, job_id)
                run = db.get(Run, job_id)
                persisted = bool(job and job.minio_result_path and run and run.status in TERMINAL)
                status = run.status if persisted else None
                ended_at = job.completed_at if persisted else None
                if ours and run and facial.profile(run.options) != 'image-full-v1':
                    durations = {}
                    measured_attempts = 0
                    for row in db.query(Step).filter_by(job_id=job_id):
                        durations[row.provider] = durations.get(row.provider, 0) + (row.duration_ms or 0)
                        measured_attempts += bool(row.result_path)
                    usage.units = {**(usage.units or {}), 'image_analysis': {'calls_by_provider': run.calls_by_provider,
                        'duration_by_provider_ms': durations, 'unmeasured_attempts': max(0, run.calls_started-measured_attempts)}}
                    db.commit()
            if ours:
                seconds = round(time.monotonic()-started, 3)
                if persisted and status == 'completed':
                    ledger.settle_succeeded(usage_id, holder, measured_seconds=seconds)
                elif persisted:
                    # The run wrote its partial/failed/cancelled report: the item is done.
                    # Requeueing it would reset the job and run nothing (FC4)
                    ledger.settle_closed(usage_id, holder, error_code=(control.reason or status)[:32],
                        error_detail='', outcome='cancelled' if status == 'cancelled' else 'failed',
                        counts=status != 'cancelled', measured_seconds=seconds, output_persisted_at=ended_at)
                else:
                    _, change = ledger.settle_failed(usage_id, holder, error_code=(control.reason or status or 'OUTPUT_UNAVAILABLE')[:32],
                        outcome='cancelled' if status == 'cancelled' else 'failed', counts=status != 'cancelled',
                        measured_seconds=seconds, output_persisted_at=ended_at)
                    # The backlog retries the item, or gives it up and the run ends (abandon)
                    ledger.apply_job_change(_redis(), change)
                if backlog:
                    _kick()
        if path:
            shutil.rmtree(path.parent, ignore_errors=True)
        clean_after_holder(job_id, preview_path, storage)


def full_queue(faces_only):
    """The local queue of a run: standalone faces on the faces worker, Florence work on vision"""
    settings = get_settings()
    return settings.faces_queue if faces_only else settings.vision_queue


def _redis():
    try:
        from shared.redis_client import get_redis_client
        return get_redis_client()
    except Exception:  # noqa: BLE001 - the mirror is best effort
        return None


def _kick():
    """A routed slot freed (or an item came back): the dispatcher looks again now"""
    from shared.engines import dispatch as engine_dispatch
    engine_dispatch.kick(celery_app)


def close_unrun_attempt(usage_id, holder):
    """
    The task got a reservation but not the run: someone else holds its lease, or it
    already has its report. The reservation settles without running (the ledger sees
    a run with its report as done or closed); for a live holder the backlog row is done
    and the run's reconcile places it again if that holder dies.
    """
    from shared.engines import ledger
    from workers.engines.local import worker_name
    try:
        outcome, _ = ledger.claim(usage_id, holder, worker=worker_name())
        if outcome == ledger.CLAIMED:
            ledger.settle_superseded(usage_id, holder)
    except Exception:
        logger.warning('Full image reservation left to the sweeper: usage=%s', usage_id)


def close_backlog_item(job_id, reason):
    """
    The run ended outside the backlog (deadline, cancel): its row must not be placed
    again. A placed but unclaimed reservation is released (back to waiting), and the
    waiting row fails with the run's reason (the ledger leaves the run's job as the
    report wrote it). A claimed attempt settles itself once fenced out.
    """
    from shared.engines import ledger
    with SessionLocal() as db:
        d = _open_item(db, job_id)
        # assigned by the dispatcher, or bypassed (sent straight to a local worker while it was down)
        usage_id = d.usage_id if d is not None and d.state in ('assigned', 'bypassed') else None
    if usage_id:
        ledger.release(usage_id, error_code=reason[:32])

    def work(db):
        d = _open_item(db, job_id)
        if d is not None and d.state in ('probing', 'waiting'):
            ledger.fail_dispatch(db, d, reason[:32], reason, datetime.utcnow(), from_states=('probing', 'waiting'))
    ledger.run_txn(SessionLocal, work)


def _open_item(db, job_id):
    from shared.models import JobDispatch
    return db.query(JobDispatch).filter(JobDispatch.subject_type == 'job', JobDispatch.subject_id == str(job_id)).first()


def _submit_faces(job_id, user_id, service_tier=None):
    """
    A faces run into its route's backlog (or today's path when the route went away),
    at the job's applied service tier (spec 0025), read from jobs.service_tier
    """
    from shared.engines import dispatch as engine_dispatch, routing
    from sqlalchemy.exc import IntegrityError

    def remote_use():
        from shared.iam.remote import can_use_remote
        from shared.models import User
        with SessionLocal() as db:
            user = db.get(User, user_id)
            return bool(user) and can_use_remote(user, db=db)

    payload = engine_dispatch.faces_payload(job_id=job_id, today_queue=full_queue(True))
    try:
        engine_dispatch.submit(
            feature='faces', job_id=job_id, user_id=user_id, payload=payload, celery=celery_app,
            today=lambda: run_full_image_task.apply_async(kwargs={'job_id': job_id, 'usage_id': None},
                                                          queue=full_queue(True)),
            remote_use=remote_use, allow_remote='faces' in routing.REMOTE_ROUTABLE_FEATURES,
            service_tier=service_tier)
    except IntegrityError:
        pass  # another reconcile pass queued it first (one backlog row per job)


def _reopen_faces(dispatch_id):
    """The run's row is done but the run is not (its holder gave way, then died): back to the backlog"""
    from shared.engines import ledger
    from shared.models import JobDispatch

    def work(db):
        d = db.get(JobDispatch, dispatch_id)
        if d is not None:
            ledger.requeue(db, d, ('done',), datetime.utcnow(), job_failures=d.job_failures)
    ledger.run_txn(SessionLocal, work)
    _kick()


def _dispatch_faces(db, job, run, job_id, now):
    """
    A faces run while its route is active (faces-remote FC4): the backlog places it on
    the route's engines. The run's single backlog row (one per job) decides:
    open -> the backlog has it; failed -> the backlog gave it up, the run ends;
    done -> placed again (its holder gave way and died); none -> submitted.
    Returns what to do once the run's row lock is released.
    """
    from shared.engines import ledger
    from shared.models import User
    user = db.get(User, job.user_id)
    if not user or not user.is_active:
        run.cancel_requested = True
        db.commit()
        return None
    d = _open_item(db, job_id)
    if d is not None and d.state in ledger.OPEN_DISPATCH:
        db.rollback()
        return None
    user_id, state, dispatch_id, code = job.user_id, d.state if d else None, d.id if d else None, d.error_code if d else None
    service_tier = job.service_tier
    run.dispatch_after = now + timedelta(seconds=35)
    run.dispatch_attempts += 1
    db.commit()
    if d is None:
        return lambda: _submit_faces(job_id, user_id, service_tier)
    if state == 'failed':
        from shared.image_analysis import abandon
        reason = (code or 'dispatch_failed').lower()
        return lambda: abandon(job_id, reason, storage=get_minio_client(), session_factory=SessionLocal)
    return lambda: _reopen_faces(dispatch_id)


def dispatch(job_id):
    with SessionLocal() as db:
        job, run = locked(db, job_id)
        now = datetime.utcnow()
        if not run or run.status in TERMINAL or run.dispatch_after > now or (run.lease_until and run.lease_until > now):
            return
        from shared.engines import dispatch as engine_dispatch, routing
        from shared.models import User
        # Standalone faces (image-faces-v1) never takes a vision engine slot: it runs on
        # its own local queue (FACES_QUEUE), through the faces route's backlog when one is
        # active (faces-remote FC4), never through place_now
        faces_only = facial.profile(run.options) == 'image-faces-v1'
        route = routing.get_route('faces' if faces_only else 'vision')
        if faces_only and route and route.active:
            then = _dispatch_faces(db, job, run, job_id, now)  # committed: no row lock held
            db.close()
            if then is not None:
                then()
            return
        if faces_only:
            # Today's path carries no reservation: an earlier backlog attempt's must not
            # travel with it (the task makes the run's usage_id its own)
            run.usage_id = None
            route = None
        if route and route.active:
            usage = db.get(EngineUsage, run.usage_id) if run.usage_id else None
            if usage and usage.status == 'running':
                return  # An uncertain effect is still being accounted for.
            if not usage or usage.status != 'reserved':
                user = db.get(User, job.user_id)
                if not user or not user.is_active:
                    run.cancel_requested = True
                    db.commit()
                    return
                from shared.iam.remote import can_use_remote
                # engines.remote.use through shared.iam (spec 0014 §4.6); deferred, and
                # moot while Full keeps allow_remote=False.
                placed = engine_dispatch.place_now(feature='vision', subject_id=f'{job_id}:{uuid4().hex[:26]}',
                    job_id=job_id, user_id=job.user_id, remote_use=lambda: can_use_remote(user, db=db),
                    allow_remote=False)
                if placed.outcome != 'placed':
                    run.dispatch_after = now + timedelta(seconds=10)
                    db.commit()
                    return  # Full never bypasses accounting on a configured route.
                run.usage_id = placed.usage_id
        run.dispatch_after = now + timedelta(seconds=35)
        run.dispatch_attempts += 1
        run.task_id = str(uuid4())
        task_id, usage_id = run.task_id, run.usage_id
        db.commit()
    queue = full_queue(faces_only)
    send = lambda: run_full_image_task.apply_async(kwargs={'job_id': job_id, 'usage_id': usage_id}, task_id=task_id, queue=queue)
    if usage_id:
        engine_dispatch.publish_sync(SessionLocal, usage_id, send)
    else:
        send()


# Image purges that failed (storage down when the job settled) are retried from
# this beat task, at most once a minute per process
IMAGE_PURGE_RETRY_INTERVAL_SECONDS = 60
_last_purge_retry = None


def retry_image_purges(force=False):
    """Bounded, idempotent retry of failed image purges (shared.job_source)."""
    global _last_purge_retry
    if not force and _last_purge_retry is not None and time.monotonic() - _last_purge_retry < IMAGE_PURGE_RETRY_INTERVAL_SECONDS:
        return 0
    _last_purge_retry = time.monotonic()
    from shared.job_source import retry_pending_image_purges
    return retry_pending_image_purges(SessionLocal, get_minio_client)


# Image assets of document conversions (purge_source + ASSET_RETENTION_SECONDS) are
# deleted from the same beat, at most once a minute across every process (Redis
# lock); without Redis, at most once a minute per process
ASSET_EXPIRY_INTERVAL_SECONDS = 60
ASSET_EXPIRY_LOCK = 'assets:expiry:lock'
_last_asset_expiry = None


def _asset_expiry_turn():
    """True when this process runs the expiry now (one per interval cluster-wide)."""
    global _last_asset_expiry
    try:
        from shared.redis_client import get_redis_client
        client = get_redis_client().client
        return bool(client.set(ASSET_EXPIRY_LOCK, '1', nx=True, ex=ASSET_EXPIRY_INTERVAL_SECONDS))
    except Exception:  # noqa: BLE001 - Redis down: throttle per process
        if _last_asset_expiry is not None and time.monotonic() - _last_asset_expiry < ASSET_EXPIRY_INTERVAL_SECONDS:
            return False
        _last_asset_expiry = time.monotonic()
        return True


def expire_conversion_assets(force=False):
    """Bounded, idempotent deletion of expired conversion assets (shared.conversion_assets)."""
    if not force and not _asset_expiry_turn():
        return 0
    from shared.conversion_assets import expire_due_assets
    return expire_due_assets(SessionLocal, get_minio_client)


@celery_app.task(name='workers.image_full_tasks.reconcile')
def reconcile():
    try:
        retry_image_purges()
    except Exception:
        logger.warning('Image purge retry deferred')
    try:
        expire_conversion_assets()
    except Exception:
        logger.warning('Conversion asset expiry deferred')
    now = datetime.utcnow()
    storage = get_minio_client()
    with SessionLocal() as db:
        candidates = [row.job_id for row in db.query(Run).filter(Run.status.in_(['pending', 'processing', 'finalizing']))]
    for job_id in candidates:
        try:
            with SessionLocal() as db:
                job, run = locked(db, job_id)
                if not run or run.status in TERMINAL:
                    continue
                if run.status == 'finalizing' and run.lease_until and run.lease_until > now:
                    continue
                expired = run.deadline_at <= now or run.cancel_requested
                if not expired:
                    db.rollback()
                    dispatch(job_id)
                    continue
                # Fence late writes before building the terminal result.
                from shared.image_analysis import fence_out
                reason = 'cancelled' if run.cancel_requested else 'deadline'
                holder, fence = fence_out(db, job_id, run)
                db.commit()
            payload = finish(job_id, holder, fence, storage, reason=reason, recovery=True)
            if payload:
                with SessionLocal() as db:
                    usage_id = db.get(Run, job_id).usage_id
                if usage_id:
                    from shared.engines import ledger
                    ledger.release(usage_id, error_code=reason)
                close_backlog_item(job_id, reason)
        except Exception:
            logger.exception('Full vision reconciliation deferred: job=%s', job_id)

    # Deletion tombstones outlive SQL jobs and retries. A final purge after the
    # maximum hard deadline catches uploads from already fenced processes.
    from shared.models import ImageAnalysisSubmission as Submission
    with SessionLocal() as db:
        deleted = [(row.id, row.job_id, row.purge_after) for row in db.query(Submission).filter(
            Submission.deleted_at.isnot(None), Submission.purged_at.is_(None))]
    for submission_id, job_id, purge_after in deleted:
        try:
            with SessionLocal() as db:
                if db.get(Job, job_id):
                    continue
            if storage.delete_folder(storage.bucket_results, f'images/{job_id}/') is False:
                continue
            shutil.rmtree(Path(get_settings().temp_storage_path) / 'images' / job_id, ignore_errors=True)
            if purge_after and purge_after <= datetime.utcnow():
                with SessionLocal() as db:
                    row = db.get(Submission, submission_id)
                    if row:
                        row.purged_at = datetime.utcnow()
                        db.commit()
        except Exception:
            logger.warning('Full image purge deferred: job=%s', job_id)
