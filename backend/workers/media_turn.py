"""
The turn of a download of media by URL (spec 0029, 4.5): what a delivery of the task has to do,
decided in the database alone. Two downloads of one user never run together, and a job waits for
its turn, or for disk space, for a limited time.

A download may be alive for as long as the time limit of the task. Until then only the delivery
that started it changes the job, fails it or touches its files: any other one waits.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Union

from shared import job_source
from shared.database import SessionLocal
from shared.engines.ledger import run_txn
from shared.media_settings import MEDIA_TASK_TIME_LIMIT_SECONDS
from shared.models import Job, JobDispatch, JobStatus
from shared.user_lock import user_lock
from workers import media_file

MAX_WAIT = timedelta(hours=2)  # since the job was created
ALIVE = timedelta(seconds=MEDIA_TASK_TIME_LIMIT_SECONDS)
DOWNLOADS_AT_ONCE = 2  # slots of the worker that serves the queue: the disk must hold them all

OPEN = (JobStatus.PENDING, JobStatus.PROCESSING)

CLEAN, NOTHING, WAIT, DOWNLOAD, HAND_OVER = "clean", "nothing", "wait", "download", "hand_over"


class Refused(Exception):
    """It would fail again: the job fails with this message"""

    def __init__(self, code: str, **params):
        self.code, self.params = code, params
        super().__init__(code)


class Busy(Exception):
    """Another delivery may still be downloading the job: come back in `seconds`"""

    def __init__(self, seconds: int):
        self.seconds = seconds
        super().__init__(seconds)


class Interrupted(Exception):
    """The worker that was downloading the job is gone: that was one of its attempts"""


@dataclass
class Turn:
    """What one delivery holds: the `started_at` of the download it started, if it did"""
    started_at: Optional[datetime] = None

    def check(self, job: Job) -> None:
        """Raises Busy while the job is of another delivery. Under the job's row lock, before any change"""
        now = datetime.utcnow()
        if _is_downloading(job) and job.started_at != self.started_at and job.started_at > now - ALIVE:
            raise Busy(int((job.started_at + ALIVE - now).total_seconds()) + 1)


def _is_downloading(job: Job) -> bool:
    return bool(job.status == JobStatus.PROCESSING and not job.minio_upload_path and job.started_at)


def next_step(job_id: str, turn: Turn, *, has_url: bool) -> str:
    """
    What this delivery has to do; DOWNLOAD takes the user's turn. Two downloads of one user
    decide one after the other, so the second counts what the first one committed.
    Raises Refused, Busy or Interrupted.
    """
    has_room = media_file.disk_has_room(DOWNLOADS_AT_ONCE)  # outside the locks
    with SessionLocal() as db:
        owner = db.query(Job.user_id).filter(Job.id == job_id).first()
        if owner is None:
            return CLEAN
        with user_lock(db, "download_media", owner.user_id) as session:
            step = _decide(session, job_id, turn, has_url, has_room)
            session.commit()
    if isinstance(step, Exception):  # raised in the block, it would cost the connection
        raise step
    return step


def _decide(db, job_id: str, turn: Turn, has_url: bool, has_room: bool) -> Union[str, Exception]:
    """The table of workers/media_download.py, under the job's row lock"""
    job = job_source.lock_job(db, job_id)
    if job is None or (job.status not in OPEN and not job.minio_upload_path):
        return CLEAN
    if job.status not in OPEN:
        return NOTHING
    if job.minio_upload_path:
        waiting = job.status == JobStatus.PENDING and has_url and not in_backlog(db, job_id)
        return HAND_OVER if waiting else NOTHING
    try:
        turn.check(job)
    except Busy as busy:
        return busy
    if not has_url:
        return Refused("MEDIA_URL_UNAVAILABLE")
    if _is_downloading(job):
        return Interrupted()
    now = datetime.utcnow().replace(microsecond=0)  # what the column keeps: `turn` is compared with it
    if _user_is_downloading(db, job, now) or not has_room:
        if now - job.created_at > MAX_WAIT:
            return Refused("QUEUE_UNAVAILABLE")
        job.status, job.started_at = JobStatus.PENDING, None
        return WAIT
    job.status, job.started_at = JobStatus.PROCESSING, now
    turn.started_at = now  # before the commit: its answer may be lost
    return DOWNLOAD


def in_backlog(db, job_id: str) -> bool:
    return db.query(JobDispatch.id).filter(JobDispatch.job_id == job_id).first() is not None


def _user_is_downloading(db, job: Job, now: datetime) -> bool:
    return db.query(Job.id).filter(
        Job.user_id == job.user_id, Job.id != job.id, Job.status == JobStatus.PROCESSING,
        Job.source_type == "audio", Job.source_url.isnot(None), Job.minio_upload_path.is_(None),
        Job.started_at > now - ALIVE,
    ).first() is not None


def exists(job_id: str) -> bool:
    return run_txn(SessionLocal, lambda db: db.query(Job.id).filter(Job.id == job_id).scalar()) is not None


def waited_too_long(job_id: str) -> bool:
    """For a turn or for disk space. A job with its original on record has already had its turn"""
    created_at = run_txn(SessionLocal, lambda db: db.query(Job.created_at).filter(
        Job.id == job_id, Job.minio_upload_path.is_(None)).scalar())
    return created_at is not None and datetime.utcnow() - created_at > MAX_WAIT
