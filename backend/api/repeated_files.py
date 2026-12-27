"""The user's jobs that processed the same bytes: where every search for a duplicate starts."""

from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from shared.models import Job, JobStatus as DBJobStatus


def same_file_jobs(db: Session, user_id: str, checksum: str, transcription_profile_hash: Optional[str]) -> Query:
    """
    MAIN jobs of the user with this checksum and transcription profile (None = document
    conversions), in any project, that a repeated request may be answered with.
    """
    base = db.query(Job).filter(
        Job.user_id == user_id,
        Job.file_checksum == checksum,
        Job.job_type == "MAIN",
        # A failed job must not swallow a resubmission: sending the file again is the retry
        Job.status.notin_([DBJobStatus.FAILED, DBJobStatus.PARTIAL]),
        # Vision jobs (describe, OCR, analyze, faces) are other operations on the same bytes
        or_(Job.source_type.is_(None), Job.source_type != "image"),
    )
    # Media results are reusable only with the same durable processing profile.
    # A legacy NULL profile must not swallow a new request for speaker labels.
    if transcription_profile_hash is not None:
        return base.filter(Job.transcription_profile_hash == transcription_profile_hash,
                           Job.status != DBJobStatus.CANCELLED)
    # A document conversion is never answered by a transcription of the same file
    return base.filter(Job.transcription_profile_hash.is_(None))
