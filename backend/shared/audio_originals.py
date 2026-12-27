"""
The original of a transcription in the audio bucket, found by its job alone.

It lives under `audio/{job_id}/`, a prefix no other job uses, and is stored before its path
is recorded in `Job.minio_upload_path`. A job that is deleted or failed in between leaves an
object that no row points to; these delete by the prefix, whether or not a path was recorded.
"""

import logging
from typing import Callable

from shared.job_source import SourceDeleteError, lock_job
from shared.models import JobStatus

logger = logging.getLogger(__name__)


def _delete_prefix(prefix: str, minio_factory: Callable) -> None:
    try:
        minio = minio_factory()
        deleted = minio.delete_folder(minio.bucket_audio, prefix)
    except Exception as e:  # noqa: BLE001 - reported to the caller as one error
        raise SourceDeleteError(f"MinIO did not delete {prefix}: {type(e).__name__}") from e
    if not deleted:
        raise SourceDeleteError(f"MinIO did not delete {prefix}")


def delete_audio_original(job_id: str, minio_factory: Callable) -> None:
    """Delete everything under the job's prefix; nothing there is fine. Raises SourceDeleteError."""
    _delete_prefix(f"audio/{job_id}/", minio_factory)


def delete_audio_of_deleted_job(job_id: str, minio_factory: Callable) -> None:
    """
    The original and the transcripts of a job whose row is gone (committed). Not before: a
    worker that stores the original finds no job from then on, and deletes what it stored.
    Never raises: the job no longer exists, whatever MinIO answers.
    """
    for prefix in (f"audio/{job_id}/", f"transcripts/{job_id}/"):
        try:
            _delete_prefix(prefix, minio_factory)
        except SourceDeleteError as e:
            logger.warning(f"Audio objects of deleted job {job_id} were left behind: {e}")


def delete_unrecorded_original(job_id: str, session_factory: Callable, minio_factory: Callable) -> None:
    """
    For whoever just failed a job: delete the original of a transcription that has no path
    recorded. A recorded one stays, for purge_source to decide. Never raises.

    Under the job's row lock until the object is gone, like `delete_source`: a path cannot be
    recorded in between, for an object that is about to go.
    """
    try:
        with session_factory() as db:
            job = lock_job(db, job_id)
            if (job is not None and job.source_type == "audio" and job.status == JobStatus.FAILED
                    and not job.minio_upload_path):
                delete_audio_original(job_id, minio_factory)
            db.rollback()
    except Exception as e:  # noqa: BLE001 - the job is failed already
        logger.warning(f"The unrecorded original of job {job_id} may have been left behind: {e}")
