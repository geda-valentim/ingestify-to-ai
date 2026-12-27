"""
Which jobs are transcriptions, for authorization (spec 0028).

One rule, in Python and in SQL; the two are tested on the same rows:

    source_type = 'audio'
    OR is_transcription
    OR (transcript_attempt_id IS NOT NULL AND status = 'completed'
        AND is_transcription IS NULL)

- `source_type = 'audio'`: `/transcribe` and live sessions, from their creation.
- `is_transcription`: written by the worker, true once the file is proven to be media
  and false when it ended with no decoded audio (workers/engines/transcription_marker.py).
- `transcript_attempt_id` is set before the file is decoded, so it only counts on a
  completed job. It covers whisperx transcriptions older than the marker, hence the
  NULL: a job marked false must not come back through it.

The MIME type is left out on purpose: the client declares it. `GET /jobs?kind=`
(narrower: `source_type` only) and the admin statistics (broader: the MIME type too)
keep their own definitions, which authorize nothing.
"""

import logging
from typing import Optional

from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.exc import OperationalError, ProgrammingError

from shared.models import Job, JobStatus

logger = logging.getLogger(__name__)

# Not an attribute of Job: a worker may run before the API adds the column
IS_TRANSCRIPTION = Job.__table__.c.is_transcription


def is_transcription_job(job: Job, marker: Optional[bool]) -> bool:
    """`marker` is the job's `is_transcription` column, read apart (it is not mapped)"""
    return bool(
        job.source_type == "audio"
        or marker
        or (marker is None and job.transcript_attempt_id is not None and job.status == JobStatus.COMPLETED)
    )


def transcription_jobs_clause():
    """The same rule as a WHERE clause on `jobs`. Never NULL, so it can be negated.

    It names the table itself: a query over an alias of Job needs its own version.
    Check `marker_available()` first: without the column the query fails.
    """
    return func.coalesce(
        or_(
            Job.source_type == "audio",
            IS_TRANSCRIPTION.is_(True),
            and_(IS_TRANSCRIPTION.is_(None), Job.transcript_attempt_id.isnot(None),
                 Job.status == JobStatus.COMPLETED),
        ),
        false(),
    )


def _column_is_missing(exc: Exception) -> bool:
    """MySQL/MariaDB error 1054, or SQLite's text; any other database error is not ours"""
    args = getattr(exc.orig, "args", ())
    return bool(args) and (args[0] == 1054 or "no such column" in str(args[0]))


def _read_marker(db, statement):
    """(the column exists, first value)"""
    try:
        return True, db.execute(statement).scalar()
    except (OperationalError, ProgrammingError) as exc:
        if not _column_is_missing(exc):
            raise
        logger.error("jobs.is_transcription does not exist yet: a scoped API key reads no job")
        return False, None


def marker_available(db) -> bool:
    """Whether the column exists: nothing can be told apart without it"""
    return _read_marker(db, select(IS_TRANSCRIPTION).limit(0))[0]


def is_transcription_row(db, job: Job) -> bool:
    """The rule for one job, reading its marker. False while the column does not exist."""
    available, marker = _read_marker(db, select(IS_TRANSCRIPTION).where(Job.id == job.id))
    return available and is_transcription_job(job, marker)
