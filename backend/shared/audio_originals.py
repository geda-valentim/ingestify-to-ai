"""
The original of a transcription in the audio bucket, found by its job alone.

It lives under `audio/{job_id}/`, a prefix no other job uses, and is stored before its path
is recorded in `Job.minio_upload_path`. A job that is deleted or failed in between leaves an
object that no row points to; these delete by the prefix, whether or not a path was recorded.
"""

import functools
import logging
import shutil
import time
from typing import Callable, Iterable, Optional

import urllib3
from billiard.exceptions import SoftTimeLimitExceeded
from minio import Minio
from sqlalchemy.exc import SQLAlchemyError

from shared.config import get_settings
from shared.job_source import SourceDeleteError, local_source_dirs
from shared.minio_client import MinIOClient
from shared.models import Job, JobStatus

logger = logging.getLogger(__name__)

# For a cleanup inside a periodic task, which has other work to do: the default client waits
# minutes for a storage that does not answer, and tries again
CLEANUP_TIMEOUT = urllib3.Timeout(connect=3, read=5)
CLEANUP_BUDGET_SECONDS = 20


def _delete_prefix(prefix: str, minio_factory: Callable, bucket: str = "bucket_audio") -> None:
    try:
        minio = minio_factory()
        deleted = minio.delete_folder(getattr(minio, bucket), prefix)
    except SoftTimeLimitExceeded:  # the task is being told to stop: not a storage failure
        raise
    except Exception as e:  # noqa: BLE001
        raise SourceDeleteError(f"MinIO did not delete {prefix}: {type(e).__name__}") from e
    if not deleted:
        raise SourceDeleteError(f"MinIO did not delete {prefix}")


def delete_audio_original(job_id: str, minio_factory: Callable) -> None:
    """Delete everything under the job's prefix; nothing there is fine. Raises SourceDeleteError."""
    _delete_prefix(f"audio/{job_id}/", minio_factory)


def delete_copies_of_deleted_job(job_id: str, minio_factory: Callable) -> None:
    """
    The original, the transcripts, the pages, their text and the copy kept for the datalake,
    of a job whose row is gone (committed). Not before: a worker that stores the
    original finds no job from then on, and deletes what it stored; and a delivery that is
    waiting ends at the missing row, instead of failing for lack of its copy.
    The local copies again, and last: a worker may have made one from the object meanwhile.
    Never raises: the job no longer exists, whatever MinIO answers. When it does not answer it
    is asked once: the caller waits for every request.
    """
    for bucket, area in (("bucket_audio", "audio"), ("bucket_audio", "transcripts"),
                         ("bucket_uploads", "uploads"), ("bucket_pages", "pages"),
                         ("bucket_results", "results"), ("bucket_results", "datalake")):
        try:
            _delete_prefix(f"{area}/{job_id}/", minio_factory, bucket)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Objects of deleted job {job_id} were left behind: {e}")
            if e.__cause__ is not None:  # an error of the request, and not a refusal of this prefix
                break
    for directory in local_source_dirs(job_id):
        shutil.rmtree(directory, ignore_errors=True)


class _CleanupStorage(MinIOClient):
    """
    Gives up in seconds, at the first attempt. Without the base's checks of every bucket: they
    are a dozen requests, and this is used with a job's row locked.
    """

    def __init__(self):
        settings = get_settings()
        self.bucket_audio = settings.minio_bucket_audio
        self.client = Minio(
            endpoint=settings.minio_endpoint, access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key, secure=settings.minio_secure,
            http_client=urllib3.PoolManager(timeout=CLEANUP_TIMEOUT, retries=False))


def cleanup_client() -> MinIOClient:
    return _CleanupStorage()


def _delete_if_unrecorded(job_id: str, session_factory: Callable, minio_factory: Callable) -> None:
    """
    The job's row stays locked until the object is gone, so that a worker storing an original
    waits; it must read the status again before recording the path. A row someone else holds is
    left to them: a DELETE clears the prefix itself, and a retry needs it.
    """
    with session_factory() as db:
        job = db.query(Job).filter(Job.id == job_id).with_for_update(skip_locked=True).first()
        if job is None:
            logger.warning(f"Unrecorded original of job {job_id} not checked: its row is locked or gone")
        elif (job.source_type == "audio" and job.status == JobStatus.FAILED
              and not job.minio_upload_path):
            delete_audio_original(job_id, minio_factory)
        db.rollback()


def delete_unrecorded_originals(job_ids: Iterable[str], session_factory: Callable,
                                minio_factory: Optional[Callable] = None) -> None:
    """
    For whoever just failed these jobs: delete the originals of the transcriptions that have no
    path recorded. A recorded one stays, for purge_source to decide.

    Best effort, in a bounded time: it stops at the first failure, since a storage that is
    down is down for the next job too. Raises only what interrupts the task itself.
    """
    job_ids = list(job_ids)
    minio_factory = functools.cache(minio_factory or cleanup_client)
    started = time.monotonic()
    for done, job_id in enumerate(job_ids):
        reason = "out of time"
        if time.monotonic() - started < CLEANUP_BUDGET_SECONDS:
            try:
                _delete_if_unrecorded(job_id, session_factory, minio_factory)
                continue
            except (SourceDeleteError, SQLAlchemyError) as e:
                reason = str(e) if isinstance(e, SourceDeleteError) else type(e).__name__
        logger.warning(f"Unrecorded originals not checked, {reason}: failed jobs {', '.join(job_ids[done:])}")
        return
