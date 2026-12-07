"""
Celery tasks for the vision endpoints.

These back a *synchronous* HTTP contract: a caller is holding a connection open
while the task runs. Three consequences shape everything here.

1. ``max_retries=0``. A retry cannot help a caller who is already waiting; it
   can only guarantee the 504.
2. The tasks carry their own ``time_limit``/``soft_time_limit``, deliberately
   about double the API's request deadline. When a request times out the task
   keeps running to completion, the job reaches ``completed``, and the caller
   picks the result up from ``/jobs/{job_id}/result`` - the codebase's normal
   async contract. The task is NOT revoked on timeout.
3. Typed failures are RETURNED, not raised. A raised exception reaches the API
   as an opaque traceback string; a returned dict survives the JSON result
   serializer with its error code and HTTP status intact, so a missing model
   stays a 503 that says how to fix it instead of becoming a generic 500.

Task names are given explicitly. With ``task_acks_late`` and
``task_reject_on_worker_lost`` both on, an unregistered name is not a one-off
error - the message is redelivered forever.

The task also owns the END of the image's life. The API writes the bytes to
``<temp_storage_path>/images/<job_id>/`` and hands over a path; the task deletes
that directory in a ``finally``, whatever happened. It cannot be the route's
job: a request may walk away with a 504 while the inference is still running
(that is the endpoint's contract), so a route-side cleanup would either delete
the file out from under a live task or skip the case that leaks most.

Capabilities are published as a HEARTBEAT rather than answered by a queued
probe - see ``publish_vision_heartbeat`` for why.
"""

import logging
import json
from pathlib import Path
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional

from celery.signals import worker_process_init

from shared.config import get_settings
from shared.database import SessionLocal
# Only the two module-level constants; `get_redis_client` stays a function-local
# import in the call sites below, so a Redis that is not there cannot take the
# module down at import time.
from shared.redis_client import VISION_HEARTBEAT_TTL_SECONDS
from workers.celery_app import celery_app
from workers.vision.errors import VisionError
from workers.vision.factory import (
    get_available_providers,
    get_image_describer,
    peek_image_describer,
)
from workers.vision.image_input import discard_image_handoff

logger = logging.getLogger(__name__)

settings = get_settings()

# Soft limit fires first so a task gets a chance to fail cleanly before the
# hard limit kills the worker process out from under it.
_TASK_TIME_LIMIT = settings.vision_task_timeout_seconds
_TASK_SOFT_TIME_LIMIT = max(settings.vision_task_timeout_seconds - 15, 1)

# How often a vision worker republishes what it can do. The lifetime itself is
# `VISION_HEARTBEAT_TTL_SECONDS`, defined next to the key in
# `shared/redis_client.py` so writer and reader cannot drift apart; refreshing
# at a third of it means two missed refreshes (a GC pause, a slow Redis) do not
# make a live worker look dead, while a worker that actually died stops being
# reported within the TTL.
HEARTBEAT_TTL_SECONDS = VISION_HEARTBEAT_TTL_SECONDS
HEARTBEAT_INTERVAL_SECONDS = max(HEARTBEAT_TTL_SECONDS // 3, 1)


@celery_app.task(
    bind=True,
    max_retries=0,
    name="workers.vision_tasks.describe_image_task",
    time_limit=_TASK_TIME_LIMIT,
    soft_time_limit=_TASK_SOFT_TIME_LIMIT,
)
def describe_image_task(self, job_id: str, image_path: str, task: str, usage_id: Optional[int] = None) -> dict:
    """Caption one image. See module docstring for the failure contract."""
    return _run("describe", job_id, image_path, {"task": task} if task else None, usage_id=usage_id)


@celery_app.task(
    bind=True,
    max_retries=0,
    name="workers.vision_tasks.ocr_image_task",
    time_limit=_TASK_TIME_LIMIT,
    soft_time_limit=_TASK_SOFT_TIME_LIMIT,
)
def ocr_image_task(self, job_id: str, image_path: str, usage_id: Optional[int] = None) -> dict:
    """Read text out of one image, with per-line regions."""
    return _run("ocr", job_id, image_path, None, usage_id=usage_id)


@celery_app.task(bind=True, max_retries=0, name="workers.vision_tasks.analyze_image_task",
                 time_limit=_TASK_TIME_LIMIT, soft_time_limit=_TASK_SOFT_TIME_LIMIT)
def analyze_image_task(self, job_id: str, image_path: str, options: dict, usage_id: Optional[int] = None) -> dict:
    return _run("analyze", job_id, image_path, options, usage_id=usage_id)


@celery_app.task(
    name="workers.vision_tasks.vision_capabilities_task",
    expires=HEARTBEAT_TTL_SECONDS,
    time_limit=30,
    soft_time_limit=20,
)
def vision_capabilities_task() -> dict:
    """Report what this worker can actually do.

    NO LONGER ON THE HOT PATH. ``GET /images/capabilities`` reads the heartbeat
    key instead of queueing this - see ``publish_vision_heartbeat``. It stays
    registered for two reasons, both about not breaking:

      - a straggler message from an API instance that predates the heartbeat
        would hit ``NotRegistered``, and with ``task_acks_late`` +
        ``task_reject_on_worker_lost`` that message is redelivered forever;
      - it is the manual probe (``celery call``) when someone wants an answer
        from one specific worker.

    ``expires`` is the guard for that first case: a probe that has been sitting
    behind a 120s inference is already answering about a moment that has passed,
    so the broker discards it instead of spending the one vision slot on it.
    """
    return capabilities_report()


def capabilities_report() -> Dict[str, Any]:
    """What this process can do, as the ``/images/capabilities`` body.

    Computed in the worker, never in the API: the only answer worth having
    describes the process that loads the model, and computing it in the API
    would force a torch import there.
    """
    from shared.device import device_report
    from workers.vision.download import model_is_cached

    report = device_report()
    from workers.vision.faces import capabilities as facial_capabilities
    faces = facial_capabilities()
    providers = get_available_providers()
    provider = settings.vision_provider
    probe = providers.get(provider, {"available": False, "reason": f"unknown provider '{provider}'"})

    model_loaded = False
    instance = None
    reason: Optional[str] = probe.get("reason") or report.get("reason")
    try:
        instance = peek_image_describer()
        if instance is None:
            # Nothing built yet, so nothing is loaded. Build a THROWAWAY anyway:
            # it costs no weights and it is what surfaces a DEVICE the box
            # cannot satisfy as a `reason` instead of as a failed request later.
            # `force_provider` is what keeps this off the process-wide cache -
            # this runs on a background thread, and a probe must never repoint
            # (or race with) the instance holding the loaded model.
            get_image_describer(force_provider=provider)
        else:
            model_loaded = bool(instance.is_loaded)
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"

    return {
        "faces": faces,
        "enabled": settings.enable_image_description,
        "provider": provider,
        "model_id": settings.vision_model_id,
        "revision": settings.vision_model_revision,
        "device_requested": report.get("requested"),
        "device_resolved": report.get("resolved"),
        "torch_available": report.get("torch_available", False),
        "cuda_available": report.get("cuda_available", False),
        "cuda_device_name": report.get("cuda_device_name"),
        "dependencies_installed": bool(probe.get("available")),
        "model_downloaded": model_is_cached(
            settings.vision_model_id,
            settings.vision_model_revision,
            settings.vision_model_cache_dir,
        ),
        "model_loaded": model_loaded,
        "trust_remote_code": settings.vision_trust_remote_code,
        "reason": reason,
        "generation_defaults": {"max_new_tokens": getattr(instance, "max_new_tokens", settings.vision_max_new_tokens),
                                "num_beams": getattr(instance, "num_beams", settings.vision_num_beams)},
    }


def _run(
    operation: str,
    job_id: str,
    image_path: str,
    options: Optional[Dict[str, Any]],
    usage_id: Optional[int] = None,
) -> dict:
    """Shared body for both vision tasks: run it, record it, report it, bin it."""
    holder = None
    backlog = False
    if usage_id is not None:
        holder, backlog, skipped = _claim(usage_id, job_id)
        if skipped is not None:
            return skipped
    _set_status(job_id, "processing", progress=10, started_at=datetime.utcnow())
    try:
        if holder is not None:
            return _run_accounted(operation, job_id, image_path, options, usage_id, holder, backlog)
        return _run_inner(operation, job_id, image_path, options)
    except Exception as exc:
        _set_status(job_id, "failed", error=str(exc), completed_at=datetime.utcnow())
        raise
    finally:
        # EVERY exit: success, typed failure, crash, SoftTimeLimitExceeded.
        # This is the only cleanup that runs in the normal case - the sweeper in
        # `workers/monitoring.cleanup_old_jobs` is a periodic backstop for the
        # hard-kill case, and periodic cannot bound a tight upload loop.
        # A backlog item's every failure is terminal (see _run_accounted), so this
        # never removes the image of an item that will run again.
        release_job(job_id)


def release_job(job_id: str) -> None:
    """
    The end of a job's image once the job is settled for good: the handoff goes,
    then purge_source applies, so `source_deleted_at` is only recorded once nothing
    of the original remains. Never raises. Also run by worker-remote when a remote
    vision item settles for good (never when it goes back to the backlog).
    """
    discard_image_handoff(settings.temp_storage_path, job_id)
    _purge_source_if_requested(job_id)


def fail_job(job_id: str, error_code: str, http_status: int, message: str) -> None:
    """
    A typed failure, recorded exactly as the local task records a VisionError: the
    bare message as the job's error, the code and HTTP status in its Redis status
    (what a request waiting on the backlog answers with).
    """
    _set_status(job_id, "failed", error=message, completed_at=datetime.utcnow(),
                details={"error_code": error_code, "http_status": http_status})


def _usage_subject(usage_id: int) -> Optional[str]:
    """subject_type of a usage row: "vision_request" (placed inline) or "job" (backlog)"""
    from shared import database
    from shared.models import EngineUsage

    with database.SessionLocal() as db:  # read at call time, like the ledger's own sessions
        usage = db.get(EngineUsage, usage_id)
        return usage.subject_type if usage is not None else None


def _claim(usage_id: int, job_id: str):
    """
    Take the reservation before anything is written. Returns (holder, backlog, skipped):
    `holder` when claimed; `skipped` (the task's return value) when this message must
    not run at all.

    Two kinds of reservation reach this task:
      - "vision_request": /images/analyze placed inline by the API (spec 0003, 4.14).
        A caller is waiting and there is no backlog to return to, so a lost claim (a
        lapsed reservation, a redelivery) still runs - outside the accounting.
      - "job": a /images/describe or /images/ocr request the dispatcher placed from
        the vision backlog. A lost claim means another attempt owns the item (or it
        went back to the queue): acknowledge and leave, like _run_routed_transcription,
        and keep the image for the attempt that will run. A job already completed or
        closed is settled by the claim itself; its image is no longer needed.
    """
    from shared.engines import dispatch as engine_dispatch
    from shared.engines import ledger
    from workers.engines.local import worker_name

    holder = ledger.holder_id()
    try:
        subject = _usage_subject(usage_id)
    except Exception as exc:  # unknown: behave as before the backlog existed
        logger.warning("vision: could not read usage %s of job %s: %s", usage_id, job_id, type(exc).__name__)
        subject = None
    backlog = subject == "job"
    try:
        outcome, _ = ledger.claim(usage_id, holder, worker=worker_name())
    except Exception as exc:  # accounting must never cost an inline caller the answer
        logger.warning("vision: could not claim usage %s for job %s: %s", usage_id, job_id, exc)
        outcome = ledger.LOST
    if outcome == ledger.CLAIMED:
        return holder, backlog, None
    if not backlog:
        logger.info("vision: usage %s of job %s is %s; running outside the accounting", usage_id, job_id, outcome)
        return None, False, None
    logger.info("vision: usage %s of job %s is %s - acknowledged without running", usage_id, job_id, outcome)
    if outcome != ledger.LOST:
        discard_image_handoff(settings.temp_storage_path, job_id)
        engine_dispatch.kick(celery_app)
    return None, True, {"job_id": job_id, "status": outcome}


def _purge_source_if_requested(job_id: str) -> None:
    from shared.job_source import purge_source_if_requested
    from shared.minio_client import get_minio_client

    purge_source_if_requested(job_id, session_factory=SessionLocal, minio_factory=get_minio_client)


def _purge_requested(job_id: str) -> bool:
    """Did the job ask for purge_source? Durable, from the DB; unknown reads as
    False (the purge strips the stored result anyway when it runs)."""
    from shared.job_source import purge_requested
    from shared.models import Job

    try:
        with SessionLocal() as db:
            return purge_requested(db.get(Job, job_id))
    except Exception as exc:  # noqa: BLE001
        logger.warning("vision: could not read purge_source of job %s: %s", job_id, type(exc).__name__)
        return False


def _run_accounted(
    operation: str,
    job_id: str,
    image_path: str,
    options: Optional[Dict[str, Any]],
    usage_id: int,
    holder: str,
    backlog: bool = False,
) -> dict:
    """
    Run a claimed reservation: heartbeat it while the model runs, settle it.

    Every failure is terminal, inline or from the backlog: a typed failure is the
    input's or the deploy's fault (it would fail again), and a crash has always
    been final for vision (max_retries=0). Only an attempt whose worker died
    (the sweeper's `lost`) or a reservation nobody claimed goes back to the
    backlog. A backlog item asks the dispatcher for its next placement at once.
    """
    from shared.engines import dispatch as engine_dispatch
    from shared.engines import ledger
    from workers.engines.local import UsageHeartbeat

    def settle(succeeded: bool, code: str = "INTERNAL", detail: str = "") -> None:
        try:
            if succeeded:
                ledger.settle_succeeded(usage_id, holder, measured_seconds=round(time.monotonic() - started, 3))
            else:
                # The job's FAILED state (DB and Redis) was already written by this task,
                # with the error code the waiting route reads: no job change to mirror
                ledger.settle_failed(usage_id, holder, error_code=code[:32], detail=detail, counts=False,
                                     terminal=True, measured_seconds=round(time.monotonic() - started, 3))
        except Exception as exc:  # the sweeper settles a silent row; the caller still gets the answer
            logger.warning("vision: could not settle usage %s: %s", usage_id, exc)
        if backlog:
            engine_dispatch.kick(celery_app)

    heartbeat = UsageHeartbeat(usage_id, holder).start()
    started = time.monotonic()
    try:
        payload = _run_inner(operation, job_id, image_path, options)
    except BaseException as exc:
        heartbeat.stop()
        settle(False, detail=f"{type(exc).__name__}: {exc}")
        raise
    heartbeat.stop()
    if payload.get("ok") is False:
        settle(False, str(payload.get("error_code") or "INTERNAL"), str(payload.get("detail") or ""))
    else:
        settle(True)
    return payload


def _run_inner(
    operation: str,
    job_id: str,
    image_path: str,
    options: Optional[Dict[str, Any]],
) -> dict:
    try:
        describer = get_image_describer()
        if operation == "describe":
            result = describer.describe(image_path, options)
        elif operation == "analyze":
            result = describer.analyze(image_path, options)
        else:
            result = describer.ocr(image_path, options)

        info = describer.info()
    except VisionError as exc:
        # Returned, not raised - see the module docstring.
        logger.warning(
            "vision %s failed for job %s: %s: %s",
            operation,
            job_id,
            exc.error_code,
            exc,
        )
        # The code and status travel with the job too: a request waiting on the
        # vision backlog reads them from the job's status, not from this return value
        _set_status(job_id, "failed", error=str(exc), completed_at=datetime.utcnow(),
                    details={"error_code": exc.error_code, "http_status": exc.http_status})
        return {
            "ok": False,
            "job_id": job_id,
            "error_code": exc.error_code,
            "http_status": exc.http_status,
            "detail": str(exc),
        }
    except Exception as exc:
        # Genuinely unexpected: let it raise and become a 500 with a traceback
        # in the worker log, which is where an unknown failure belongs.
        logger.exception("vision %s crashed for job %s", operation, job_id)
        _set_status(job_id, "failed", error=str(exc), completed_at=datetime.utcnow())
        raise

    return complete_job(operation, job_id, image_path, result, info)


def complete_job(operation: str, job_id: str, image_path: str, result: Dict[str, Any],
                 info: Dict[str, Any]) -> dict:
    """
    Store a successful describe/ocr/analyze result and mark the job completed.

    `result` is the describer's output and `info` its model description
    (model_id, revision, device, dtype). The local task and worker-remote
    (workers/engines/remote_vision.py, a remote Florence-2 run) both end here, so a
    job reads the same whichever engine ran it.
    """
    payload = {
        "ok": True,
        "job_id": job_id,
        **result,
        "model": {
            "model_id": info.get("model_id"),
            "revision": info.get("revision"),
            "device": info.get("device"),
            "dtype": info.get("dtype"),
        },
    }

    from shared.vision_results import vision_result
    from workers.vision.image_input import sniff_image_mime
    image_bytes = Path(image_path).read_bytes()
    # purge_source: the stored result (Redis + MinIO) never carries the image
    payload = vision_result(payload, operation=operation, image_bytes=image_bytes,
                            mime=sniff_image_mime(image_bytes), filename=Path(image_path).name,
                            embed_image=not _purge_requested(job_id))
    _store_result(job_id, payload)
    _set_status(job_id, "completed", progress=100, completed_at=datetime.utcnow())
    # The return value lands in the Celery result backend, which DELETE
    # /jobs/{id}/source cannot reach: never put the image there (the waiting route
    # echoes the request's own bytes, not these)
    if isinstance(payload.get("image"), dict) and payload["image"].get("image_base64"):
        payload = {**payload, "image": {**payload["image"], "image_base64": None}}
    return payload


def _set_status(job_id: str, status: str, details: Optional[Dict[str, Any]] = None, **kwargs) -> None:
    """Record job state, tolerating a Redis that is not there.

    The inference result is the valuable thing; losing the status write must
    not lose it. Every other task in this codebase treats Redis the same way.
    `details` are extra fields of the Redis status (a failure's error_code).
    """
    try:
        from shared.redis_client import get_redis_client

        redis_client = get_redis_client()
        redis_client.set_job_status(
            job_id=job_id, job_type="main", status=status, **kwargs
        )
        if details:
            redis_client.update_job_progress(job_id, kwargs.get("progress", 0), **details)
    except Exception as exc:
        logger.warning("vision: could not set status for job %s: %s", job_id, exc)
    from shared.models import Job, JobStatus
    try:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job is not None and job.status != JobStatus.CANCELLED:
                job.status = JobStatus(status)
                for key in ("progress", "started_at", "completed_at"):
                    if key in kwargs:
                        setattr(job, key, kwargs[key])
                if "error" in kwargs:
                    job.error_message = kwargs["error"]
                db.commit()
    except Exception as exc:
        logger.warning("vision: could not persist status for job %s: %s", job_id, type(exc).__name__)


def _store_result(job_id: str, payload: dict) -> None:
    """Write the result down the normal path, so a 504'd request can poll for it."""
    try:
        from shared.redis_client import get_redis_client

        get_redis_client().set_job_result(job_id, payload)
    except Exception as exc:
        logger.warning("vision: could not store result for job %s: %s", job_id, exc)
    # Preserve the original and configuration after cache expiry. The temporary
    # handoff is still removed by the task; the object follows job retention.
    from shared.models import Job
    from shared.minio_client import get_minio_client
    try:
        storage = get_minio_client()
        object_name = f"images/{job_id}/result.json"
        storage.upload_file(bucket_name=storage.bucket_results, object_name=object_name,
                            file_data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                            content_type="application/json")
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job is not None:
                job.minio_result_path = object_name
                job.char_count = len(payload["markdown"])
                db.commit()
    except Exception as exc:
        logger.warning("vision: could not persist result for job %s: %s", job_id, type(exc).__name__)


# ---------------------------------------------------------------------------
# Heartbeat: how /images/capabilities learns the truth without queueing
# ---------------------------------------------------------------------------

def consumes_vision_queue() -> bool:
    """Does THIS process actually serve ``settings.vision_queue``?

    ``workers/celery_app.py`` imports this module in every process - the API,
    beat, and the five general workers - so "I imported the vision tasks" says
    nothing about whether anyone is consuming the vision queue. A general worker
    publishing a heartbeat would be the exact lie this fix exists to remove:
    ``/images/capabilities`` would report a healthy subsystem while
    ``/images/describe`` timed out against a queue with no consumer.

    The honest source is Celery's own selection: ``celery worker -Q <queue>``
    calls ``app.amqp.queues.select()``, and ``consume_from`` is the result. With
    no ``-Q`` it is just the default queue, which is not the vision one.
    """
    try:
        consume_from = celery_app.amqp.queues.consume_from or {}
        return settings.vision_queue in set(consume_from)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("vision: could not read the consumed queues: %s", exc)
        return False


def publish_vision_heartbeat() -> bool:
    """Write this worker's capabilities to Redis under a TTL.

    ## Why a heartbeat and not a probe task

    The probe used to be a Celery task on ``settings.vision_queue``: one slot,
    ``worker_prefetch_multiplier=1``. It therefore queued behind an inference of
    up to ``vision_task_timeout_seconds``, so the endpoint answered "no vision
    worker" precisely when a worker was there and busy - the one moment somebody
    is looking. Worse, nothing bounded the backlog: polling the endpoint
    enqueued probes faster than the single slot could drain them, starving real
    inference with the ops tooling. Reading a key costs the vision worker
    nothing and cannot be starved by it.

    ## The failure mode a heartbeat brings, and how it is closed

    A heartbeat can outlive the worker that wrote it. Two things stop it:
    the Redis TTL (``HEARTBEAT_TTL_SECONDS``), and ``published_at`` inside the
    payload, which lets the reader reject a stale record even if some future
    caller writes the key without an expiry. Absence is then unambiguous, and
    the API renders it as "no worker" - never as a healthy default.

    Returns:
        True if the report was written.
    """
    try:
        from shared.redis_client import get_redis_client

        payload = capabilities_report()
        payload["published_at"] = time.time()
        return get_redis_client().set_vision_heartbeat(payload, HEARTBEAT_TTL_SECONDS)
    except Exception as exc:
        logger.warning("vision: could not publish the capabilities heartbeat: %s", exc)
        return False


def _heartbeat_loop(stop_event: threading.Event, interval: float) -> None:
    """Republish until asked to stop. Runs on a daemon thread, never in a task.

    A periodic *task* would land on the one-slot vision queue and stop being
    published for exactly as long as the worker was busy - which is the state
    the heartbeat most needs to describe.
    """
    while not stop_event.wait(interval):
        publish_vision_heartbeat()


def start_vision_heartbeat(interval: float = HEARTBEAT_INTERVAL_SECONDS):
    """Publish once, then keep publishing on a daemon thread.

    The first publish is synchronous so that a request arriving right after the
    worker boots does not read an empty key and conclude nobody is home.

    Returns:
        ``(thread, stop_event)``, or ``None`` when this process does not serve
        the vision queue.
    """
    if not consumes_vision_queue():
        return None

    publish_vision_heartbeat()

    stop_event = threading.Event()
    thread = threading.Thread(
        target=_heartbeat_loop,
        args=(stop_event, interval),
        name="vision-heartbeat",
        daemon=True,  # never hold up worker shutdown for a status write
    )
    thread.start()
    logger.info(
        "vision: publishing a capabilities heartbeat every %ss (ttl %ss)",
        interval,
        HEARTBEAT_TTL_SECONDS,
    )
    return thread, stop_event


@worker_process_init.connect
def _start_vision_heartbeat(**kwargs):
    """Start the heartbeat when a vision worker process comes up.

    Must never abort startup: a worker whose Redis is briefly unreachable still
    has to boot, and it will simply be reported as absent until it can publish.
    """
    if not consumes_vision_queue():
        return
    def start():
        try:
            start_vision_heartbeat()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("vision: could not start the capabilities heartbeat: %s", exc)
    # A first capability probe imports the device libraries. Celery kills a
    # prefork child whose init handlers block past four seconds, so the initial
    # probe must run after the signal returns, just like subsequent heartbeats.
    threading.Thread(target=start, name="vision-heartbeat-init", daemon=True).start()


# ---------------------------------------------------------------------------
# Faces worker: its own queue and its own heartbeat (vision-remote F7)
# ---------------------------------------------------------------------------

def consumes_faces_queue() -> bool:
    """Does THIS process serve ``settings.faces_queue``? Same source as the vision check."""
    try:
        consume_from = celery_app.amqp.queues.consume_from or {}
        return settings.faces_queue in set(consume_from)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("faces: could not read the consumed queues: %s", exc)
        return False


def publish_faces_heartbeat() -> bool:
    """Write this worker's facial capabilities under the faces key, with the vision TTL.

    Standalone face analysis (``image-faces-v1``) runs only on the faces queue, so its
    readiness must describe the process that serves that queue: the vision heartbeat
    describes worker-vision, whose image may lack the facial runtimes.
    """
    try:
        from shared.redis_client import get_redis_client
        from workers.vision.faces import capabilities as facial_capabilities

        payload = {"faces": facial_capabilities(), "queue": settings.faces_queue,
                   "published_at": time.time()}
        return get_redis_client().set_faces_heartbeat(payload, HEARTBEAT_TTL_SECONDS)
    except Exception as exc:
        logger.warning("faces: could not publish the capabilities heartbeat: %s", exc)
        return False


def start_faces_heartbeat(interval: float = HEARTBEAT_INTERVAL_SECONDS):
    """Publish once, then keep publishing on a daemon thread (None off the faces queue)."""
    if not consumes_faces_queue():
        return None
    publish_faces_heartbeat()
    stop_event = threading.Event()

    def loop():
        while not stop_event.wait(interval):
            publish_faces_heartbeat()

    thread = threading.Thread(target=loop, name="faces-heartbeat", daemon=True)
    thread.start()
    return thread, stop_event


@worker_process_init.connect
def _start_faces_heartbeat(**kwargs):
    """Start the faces heartbeat off the init signal, like the vision one; never aborts startup."""
    if not consumes_faces_queue():
        return
    def start():
        try:
            start_faces_heartbeat()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("faces: could not start the capabilities heartbeat: %s", exc)
    threading.Thread(target=start, name="faces-heartbeat-init", daemon=True).start()


@worker_process_init.connect
def _preload_vision_model(**kwargs):
    """Load the weights at worker start when VISION_PRELOAD_MODEL is on.

    Without this the first request pays a 5-15s CPU load inside its 60s budget,
    and a first-ever request on a cold cache pays the ~0.5GB download and 504s.

    This must never abort worker startup: a GPU-less box that turned the flag on
    by accident still has to boot.
    """
    if not consumes_vision_queue() or not get_settings().vision_preload_model:
        return
    def preload():
        try:
            get_image_describer().load()
            logger.info("vision: model preloaded at worker start")
        except VisionError as exc:
            logger.warning("vision preload failed: %s", exc)
        except Exception as exc:
            logger.warning("vision preload failed unexpectedly: %s", exc)
    threading.Thread(target=preload, name="vision-preload", daemon=True).start()
