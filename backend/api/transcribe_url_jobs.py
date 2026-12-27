"""
The job of `POST /transcribe/url` in the database: the one a repeated request gets back, or
a new one (spec 0029).

Two equal requests at the same time create one job. Each locks the user's row first and
looks for the other's job only then: InnoDB takes the snapshot of a transaction at its first
plain read, so a read before the lock would not show what was committed during the wait.
The jobs themselves are read without a lock, which a worker may be holding.
"""

from datetime import datetime, timedelta
from typing import List, NamedTuple, Optional

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from shared.job_configuration import configuration_fingerprint, save_configuration
from shared.job_source import OUTPUT_FORMAT_OPTION, PURGE_OPTION, purge_requested, requested_output_format
from shared.models import Job, JobStatus, User
from shared.tags import set_job_tags

OPERATION = "transcribe_url"
REPEATED_WITHIN = timedelta(minutes=10)  # for a job that is over; one still to finish always answers


class Wanted(NamedTuple):
    """A validated request, in plain values: reading an ORM object would open the transaction"""
    user_id: str
    project_id: str
    folder_id: Optional[str]
    url: str
    name: str
    filename: str
    include_timestamps: bool
    profile: dict
    profile_hash: str
    output_format: str
    tags: List[str]
    callback_url: Optional[str]
    purge_source: bool
    service_tier: Optional[str]

    @property
    def operation_key(self) -> str:
        """What makes two requests the same transcription. A digest: the URL may carry a credential."""
        return configuration_fingerprint(OPERATION, {
            "url": self.url, "transcription_profile_hash": self.profile_hash,
            "include_timestamps": self.include_timestamps})


def lock_user(db: Session, user_id: str) -> None:
    """Start a transaction that holds the user's row: the next equal request waits here"""
    db.rollback()
    db.get(User, user_id, with_for_update=True)


def _already_has(job: Job, wanted: Wanted) -> bool:
    """Whether answering with `job` gives everything asked without changing it"""
    if wanted.purge_source:
        same_original = purge_requested(job)
    else:
        same_original = not purge_requested(job) and job.source_deleted_at is None
    return bool(
        same_original
        and requested_output_format(job) == wanted.output_format
        and set(wanted.tags) <= set(job.tags)
        and (not wanted.callback_url or wanted.callback_url == job.callback_url)
    )


def find_repeated(db: Session, wanted: Wanted) -> Optional[Job]:
    """The latest job that answers the request. Call it with the user locked."""
    jobs = db.query(Job).filter_by(user_id=wanted.user_id).filter(
        Job.project_id == wanted.project_id,
        Job.operation_key == wanted.operation_key,
        Job.job_type == "MAIN",
        or_(Job.status.in_([JobStatus.PENDING, JobStatus.PROCESSING]),
            and_(Job.status == JobStatus.COMPLETED, Job.created_at >= datetime.utcnow() - REPEATED_WITHIN)),
    ).order_by(Job.created_at.desc()).populate_existing()
    return next((job for job in jobs if _already_has(job, wanted)), None)


def create(db: Session, job_id: str, wanted: Wanted, created_at: datetime) -> None:
    """Commits, which also lets the next equal request go on"""
    job = Job(
        id=job_id,
        user_id=wanted.user_id,
        filename=wanted.filename,
        name=wanted.name,
        source_type="audio",
        source_url=wanted.url.partition("#")[0].partition("?")[0],
        status=JobStatus.PENDING,
        job_type="MAIN",
        created_at=created_at,
        project_id=wanted.project_id,
        folder_id=wanted.folder_id,
        transcription_profile=wanted.profile,
        transcription_profile_hash=wanted.profile_hash,
        operation_key=wanted.operation_key,
        callback_url=wanted.callback_url,
        service_tier=wanted.service_tier,
        purge_source=True if wanted.purge_source else None,
    )
    db.add(job)
    set_job_tags(job, wanted.tags)
    # Both in the one row a job has, where the next equal request compares them
    options = {OUTPUT_FORMAT_OPTION: wanted.output_format}
    if wanted.purge_source:
        options[PURGE_OPTION] = True
    save_configuration(db, job, operation=OPERATION, options=options)
    db.commit()


def fail_unpublished(db: Session, job_id: str, error: str) -> bool:
    """
    The job could not be handed to a worker. False when a worker had it all the same (the
    publication only seemed to fail): it is not pending, or is again, with the file stored.
    """
    db.rollback()
    job = db.query(Job).filter(Job.id == job_id).with_for_update().populate_existing().first()
    failed = job is not None and job.status == JobStatus.PENDING and not job.minio_upload_path
    if failed:
        job.status = JobStatus.FAILED
        job.error_message = error
        job.completed_at = datetime.utcnow()
    db.commit()
    return failed
