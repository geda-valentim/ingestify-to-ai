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

from typing import Optional

from sqlalchemy import and_, false, func, or_

from shared.models import Job, JobStatus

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
    """The same rule as a WHERE clause on `jobs`. Never NULL, so it can be negated."""
    return func.coalesce(
        or_(
            Job.source_type == "audio",
            IS_TRANSCRIPTION.is_(True),
            and_(IS_TRANSCRIPTION.is_(None), Job.transcript_attempt_id.isnot(None),
                 Job.status == JobStatus.COMPLETED),
        ),
        false(),
    )
