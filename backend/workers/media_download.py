"""
The media of a transcription asked by URL (spec 0029, 4.5): download it, check it, keep the
original in MinIO and hand the job to the transcription, by its route or its queue.

The message carries the job and the options, never the URL (shared/media_url.py). A
message delivered again resumes from what the job already has, not from its status:

    job gone, or settled without an original         clean what was left
    no original, being downloaded by another         wait until that one is over
    no original, URL expired                         fail
    no original, its worker is gone                  a failed attempt
    no original, URL at hand                         download
    original, PENDING, URL at hand, no backlog row   hand over
    original, otherwise                              nothing: it was handed over, or is settled

The original and PENDING are written together, so an original on a PROCESSING job means the
transcription has it. While it waits - for a turn, for disk space, for another attempt or for the
transcription - the job is PENDING, so the monitor does not take it for a stuck one.

An original whose URL is gone, or cannot be read, may already be with the transcription: such a
job is never failed here, the monitor of orphaned jobs settles it. With the broker down there is
nowhere to keep another attempt, so the first failure is the last.

The text of an exception may quote the URL: only its type is logged, and what the job
records comes from the catalog.
"""

import asyncio
import errno
import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from celery.exceptions import Retry

from shared import error_catalog, job_source
from shared.audio_originals import delete_audio_original
from shared.config import get_settings
from shared.database import SessionLocal
from shared.engines import dispatch as engine_dispatch
from shared.engines.ledger import run_txn
from shared.iam.remote import remote_use_of
from shared.media_settings import MEDIA_TASK_SOFT_LIMIT_SECONDS, MEDIA_TASK_TIME_LIMIT_SECONDS
from shared.media_url import drop_media_url, load_media_url, save_media_url
from shared.minio_client import get_minio_client
from shared.models import JobStatus
from shared.redis_client import get_redis_client
from shared.user_lock import UserLockUnavailable
from workers import media_file
from workers.celery_app import celery_app
from workers.media_turn import (
    CLEAN, DOWNLOAD, NOTHING, OPEN, WAIT, Busy, Interrupted, Refused, Turn, exists, in_backlog, next_step,
    waited_too_long,
)
from workers.public_http import FetchError, FetchTooLarge, fetch_to_file

logger = logging.getLogger(__name__)

ATTEMPTS = 3
RETRY_COUNTDOWNS = (30, 120)
WAIT_COUNTDOWN = 30


class _TryAgain(Exception):
    """`code` is what the job says when there is no attempt left"""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass
class _Outcome:
    status: str  # done | wait | busy (another delivery has it) | full (disk) | no_turn (to decide) | again | failed
    code: str = ""
    params: dict = field(default_factory=dict)
    countdown: int = WAIT_COUNTDOWN


@celery_app.task(bind=True, name="workers.media_download.download_media", max_retries=None,
                 soft_time_limit=MEDIA_TASK_SOFT_LIMIT_SECONDS, time_limit=MEDIA_TASK_TIME_LIMIT_SECONDS)
def download_media(self, job_id: str, options: Optional[dict] = None, attempt: int = 1):
    """
    `attempt` counts the tries that failed; waiting for a turn is not one. It goes up only in a
    new message: one delivered again always brings the same number.
    """
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs every URL it requests
    options = dict(options or {})
    # Everything below runs outside the `except` blocks: an error raised there would carry
    # the download's own exception, and its text, into the worker's log
    turn = Turn()
    outcome = _attempt(job_id, options, turn)
    if outcome.status == "again" and attempt >= ATTEMPTS:
        outcome.status = "failed"
    recorded = outcome.status in ("done", "wait", "busy") or _recorded(job_id, outcome, turn)
    if recorded and outcome.status in ("done", "failed"):
        return {"job_id": job_id, "status": outcome.status}
    countdown = outcome.countdown
    if recorded and outcome.status == "again":
        countdown = RETRY_COUNTDOWNS[attempt - 1]
        attempt += 1
    # Not recorded: the database is down. The same attempt comes back; to it, a download of this
    # delivery is one of another, so it waits for its time to be over
    try:
        # job_id first: the monitor looks for it in the messages of the broker
        raise self.retry(args=(), countdown=countdown,
                         kwargs={"job_id": job_id, "options": options, "attempt": attempt})
    except Retry:
        raise
    except Exception as e:  # noqa: BLE001 - broker down: nothing would ever run it again
        logger.error("[MEDIA %s] Could not schedule another attempt: %s", job_id, type(e).__name__)
    try:
        if outcome.status != "busy":
            _fail(job_id, turn, "QUEUE_UNAVAILABLE")
            return {"job_id": job_id, "status": "failed"}
    except Busy:
        pass
    return {"job_id": job_id, "status": "busy"}  # the job is of the other delivery, or of the monitor


def _recorded(job_id: str, outcome: _Outcome, turn: Turn) -> bool:
    try:
        if outcome.status in ("full", "no_turn") and waited_too_long(job_id):
            outcome.status = "failed"
        if outcome.status == "failed":
            _fail(job_id, turn, outcome.code, **outcome.params)
        # Without a turn nothing was read or written
        elif outcome.status != "no_turn" and not _back_to_pending(job_id, turn):
            outcome.status = _cleaned_up(job_id) or outcome.status
        return True
    except Busy as e:  # nothing was changed, and what went wrong here is not an attempt of the job
        outcome.status, outcome.countdown = "busy", e.seconds
        return True
    except Exception as e:  # noqa: BLE001
        logger.error("[MEDIA %s] Could not record the attempt: %s", job_id, type(e).__name__)
        return False


def _cleaned_up(job_id: str) -> Optional[str]:
    """"done", or None when something was left: that counts as a failed attempt, so it ends too"""
    try:
        _clean(job_id, get_redis_client())
        return "done"
    except Exception as e:  # noqa: BLE001
        logger.error("[MEDIA %s] Could not remove what the download left: %s", job_id, type(e).__name__)
        return None


def _attempt(job_id: str, options: dict, turn: Turn) -> _Outcome:
    try:
        return _Outcome(_run(job_id, options, turn))
    except Busy as e:
        return _Outcome("busy", countdown=e.seconds)
    except Interrupted:
        return _Outcome("again", "QUEUE_UNAVAILABLE")
    except Refused as e:
        return _Outcome("failed", e.code, e.params)
    except _TryAgain as e:
        return _Outcome("again", e.code)
    except UserLockUnavailable:
        return _Outcome("no_turn", "QUEUE_UNAVAILABLE")
    except Exception as e:  # noqa: BLE001 - database, Redis, MinIO, disk, broker or the soft time limit
        logger.error("[MEDIA %s] Attempt failed: %s", job_id, type(e).__name__)
        full = isinstance(e, OSError) and e.errno == errno.ENOSPC
        return _Outcome("full" if full else "again", "QUEUE_UNAVAILABLE")


def _run(job_id: str, options: dict, turn: Turn) -> str:
    redis_client = get_redis_client()
    url = load_media_url(redis_client, job_id)  # raises when Redis cannot tell: not the same as expired
    step = next_step(job_id, turn, has_url=url is not None)
    if step == NOTHING:
        return "done"
    if step == WAIT:
        save_media_url(redis_client, job_id, url)
        _mirror(redis_client, job_id, "queued")
        return "wait"
    if step == DOWNLOAD:
        _mirror(redis_client, job_id, "processing", progress=5)
        if not _store(job_id, turn, _download(job_id, url)):
            step = CLEAN
    if step == CLEAN or not _hand_over(job_id, options, redis_client):
        _clean(job_id, redis_client)
    return "done"


def _download(job_id: str, url: str) -> media_file.MediaFile:
    folder = media_file.folder(job_id)
    shutil.rmtree(folder, ignore_errors=True)  # what an earlier attempt left
    folder.mkdir(parents=True)
    declared = {"type": "", "max_mb": 0}

    def limit_for(response) -> int:
        if response.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
            raise Refused("MEDIA_URL_UNAVAILABLE")  # not what was asked for: it would be stored compressed
        declared["type"] = media_file.declared_type(response.headers)
        declared["max_mb"] = media_file.download_limit_mb(declared["type"])
        return declared["max_mb"] * 1024 * 1024

    try:
        asyncio.run(fetch_to_file(url, folder / media_file.DOWNLOAD_NAME, limit_for, as_sent=True,
                                  total_seconds=get_settings().media_download_timeout_seconds))
        return media_file.inspect(folder, media_file.file_name(url, declared["type"]), declared["type"])
    except media_file.NotMedia:
        raise Refused("MEDIA_URL_NOT_MEDIA") from None
    except media_file.MediaTooLarge as e:
        raise Refused("FILE_TOO_LARGE", max_size_mb=e.max_mb) from None
    except FetchTooLarge:
        raise Refused("FILE_TOO_LARGE", max_size_mb=declared["max_mb"]) from None
    except FetchError as e:
        logger.warning("[MEDIA %s] Download failed: %s", job_id, e)  # type, status and host only
        raise (_TryAgain if e.retryable else Refused)("MEDIA_URL_UNAVAILABLE") from None


def _store(job_id: str, turn: Turn, media: media_file.MediaFile) -> bool:
    """
    Keep the original: from here on the job waits for the transcription. False when it was
    deleted or settled meanwhile: the caller cleans.
    """
    minio_client = get_minio_client()
    object_name = f"audio/{job_id}/{media.path.name}"
    minio_client.upload_file(bucket_name=minio_client.bucket_audio, object_name=object_name,
                             file_path=str(media.path), content_type=media.mime_type)

    def work(db):
        job = job_source.lock_job(db, job_id)
        if job is None or job.status not in OPEN:
            return False
        turn.check(job)
        job.status, job.started_at = JobStatus.PENDING, None
        job.minio_upload_path = object_name
        job.file_checksum = media.checksum
        job.file_size_bytes = media.size
        job.mime_type = media.mime_type
        return True

    return run_txn(SessionLocal, work)


def _hand_over(job_id: str, options: dict, redis_client) -> bool:
    """To the transcription, as an upload would go. False when the job was deleted: the caller cleans"""
    def work(db):
        job = job_source.lock_job(db, job_id)
        if job is None:
            return None
        return {"waiting": job.status == JobStatus.PENDING, "user_id": job.user_id, "service_tier": job.service_tier,
                "original": job.minio_upload_path, "mime_type": job.mime_type or ""}

    job = run_txn(SessionLocal, work)
    if job is None:
        return False
    if not job["waiting"]:
        return True
    path = media_file.local_copy(job_id, job["original"], get_minio_client)
    options = dict(options, is_audio=True, media_kind="video" if job["mime_type"].startswith("video/") else "audio")
    queue = get_settings().transcription_queue
    _mirror(redis_client, job_id, "queued")  # before: the transcription writes the next status

    def enqueue():
        celery_app.send_task(engine_dispatch.PROCESS_CONVERSION, queue=queue, kwargs={
            "job_id": job_id, "source_type": "file", "source": str(path), "options": options})

    outcome = engine_dispatch.submit(
        feature="transcription", job_id=job_id, user_id=job["user_id"],
        remote_use=remote_use_of(job["user_id"], session_factory=SessionLocal),
        payload=engine_dispatch.transcription_payload(job_id, path, options, queue),
        today=enqueue, celery=celery_app, media_bytes=path.stat().st_size, session_factory=SessionLocal,
        service_tier=job["service_tier"],
    )
    try:
        drop_media_url(redis_client, job_id)
        logger.info("[MEDIA %s] Handed to the transcription (%s)", job_id, outcome)
        return exists(job_id)  # a delete may have removed the local files before local_copy brought one back
    except Exception as e:  # noqa: BLE001 - the soft time limit too: it was handed over all the same
        logger.warning("[MEDIA %s] Handed over, then: %s", job_id, type(e).__name__)
        drop_media_url(redis_client, job_id)
        return True


def _back_to_pending(job_id: str, turn: Turn) -> bool:
    """False when the job was deleted or settled meanwhile, with nothing on record: the caller cleans. Raises Busy"""
    def work(db):
        job = job_source.lock_job(db, job_id)
        if job is not None and job.minio_upload_path:
            return NOTHING  # _store has already set it
        if job is None or job.status not in OPEN:
            return CLEAN
        turn.check(job)
        job.status, job.started_at = JobStatus.PENDING, None
        return WAIT

    result = run_txn(SessionLocal, work)
    if result == WAIT:
        turn.started_at = None
        _mirror(get_redis_client(), job_id, "queued")
    return result != CLEAN


def _fail(job_id: str, turn: Turn, code: str, **params) -> None:
    """Settle the job for good, unless the transcription has it. Raises Busy when another delivery does"""
    redis_client = get_redis_client()
    message = f"{code}: {error_catalog.render(code, **params)}"  # the webhook takes the code from it
    has_url = _still_has_url(redis_client, job_id)
    now = datetime.utcnow()

    def work(db):
        job = job_source.lock_job(db, job_id)
        if job is None:
            return CLEAN
        stored = bool(job.minio_upload_path)
        if job.status not in OPEN:
            return NOTHING if stored else CLEAN
        turn.check(job)
        if stored and (job.status != JobStatus.PENDING or not has_url or in_backlog(db, job_id)):
            return NOTHING
        job.status, job.error_message, job.completed_at = JobStatus.FAILED, message, now
        return "failed_with_original" if stored else "failed"

    result = run_txn(SessionLocal, work)
    if result == NOTHING:
        return
    if result != CLEAN:
        _mirror(redis_client, job_id, "failed", error=message, completed_at=now)
    if result == "failed_with_original":
        drop_media_url(redis_client, job_id)
        shutil.rmtree(media_file.folder(job_id), ignore_errors=True)
        job_source.purge_source_if_requested(job_id, session_factory=SessionLocal, minio_factory=get_minio_client)
        if exists(job_id):
            return
    _cleaned_up(job_id)  # the job is settled all the same


def _still_has_url(redis_client, job_id: str) -> bool:
    try:
        return load_media_url(redis_client, job_id) is not None
    except Exception:  # noqa: BLE001 - unknown counts as handed over
        return False


def _clean(job_id: str, redis_client) -> None:
    """Remove the files, the URL and any original of a job that has none on record"""
    shutil.rmtree(media_file.folder(job_id), ignore_errors=True)
    drop_media_url(redis_client, job_id)
    delete_audio_original(job_id, get_minio_client)
    if not exists(job_id):
        redis_client.delete_job(job_id)  # a status written while it was being deleted


def _mirror(redis_client, job_id: str, status: str, progress: int = 0, **values) -> None:
    redis_client.set_job_status(job_id=job_id, job_type="main", status=status, progress=progress, **values)
