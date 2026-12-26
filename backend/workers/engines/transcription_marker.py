"""
`jobs.is_transcription`: the worker's proof that a job's file is media (spec 0028).

The declared MIME type and the file name come from the client, so they prove
nothing. The marker is written only once audio came out of the decoder:

- when the first segment is transcribed, once per attempt;
- when the transcription ends, before COMPLETED is published. This covers audio
  without speech and a first write that failed.

A duration above zero is part of the proof. Some files that are not media still
open (text named .flac decodes to zero samples, without an error) and end as an
empty transcription: those stay unmarked.

A progress call at 0 seconds and a remote call's estimated progress carry no
segment and never write it.

The write uses its own session. With whisperx the callbacks run inside
`pipeline.with_transcription_attempt`, which holds the job's row FOR UPDATE, so
the write waits for that call to return: from inside, it would wait on itself.

Workers never add the column. One that starts before the API's boot or the
migration has none: the write logs a warning and the transcription goes on, as with any other failure.
"""

import logging

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text

logger = logging.getLogger(__name__)

# Plain SQL: the column is not mapped, and `updated_at` must not move
_MARK = text("UPDATE jobs SET is_transcription = :proven WHERE id = :job_id")


def mark(job_id: str, *, session_factory=None) -> bool:
    """Record that the job's file is media. False (logged) when it could not be written."""
    if session_factory is None:
        from shared.database import SessionLocal as session_factory
    try:
        with session_factory() as db:
            db.execute(_MARK, {"proven": True, "job_id": job_id})
            db.commit()
        return True
    except SoftTimeLimitExceeded:  # the task's time limit, not a failed write
        raise
    except Exception as e:  # noqa: BLE001 - never fail a transcription over the marker
        reason = getattr(e, "orig", None) or e
        logger.warning(f"[MAIN JOB {job_id}] Could not mark the job as a transcription: {reason}")
        return False


def mark_finished(job_id: str, result: dict, *, session_factory=None) -> bool:
    """The mark at the end, for a result that has decoded audio behind it (speech or not)"""
    return (result.get("duration") or 0) > 0 and mark(job_id, session_factory=session_factory)


def on_progress(job_id: str, callback, *, session_factory=None):
    """A local transcription's progress callback that also marks the job at the first segment"""
    first = _Once(job_id, session_factory)

    def wrapped(transcribed_seconds, total_seconds, segment=None):
        callback(transcribed_seconds, total_seconds, segment)  # raises when the attempt was superseded
        if segment is not None and total_seconds > 0:
            first.mark()
    return wrapped


def on_segments(job_id: str, callback, *, session_factory=None):
    """
    A remote attempt's live-captions callback that also marks the job at the first
    segments. The fenced callback (whisperx) returns False when the attempt is no
    longer the job's: then nothing is marked.
    """
    first = _Once(job_id, session_factory)

    def wrapped(segments):
        if callback(segments) is not False and segments:
            first.mark()
    return wrapped


class _Once:
    """One write per attempt, even if it fails: the end of the transcription writes again"""

    def __init__(self, job_id, session_factory):
        self.job_id, self.session_factory, self.done = job_id, session_factory, False

    def mark(self) -> None:
        if not self.done:
            self.done = True
            mark(self.job_id, session_factory=self.session_factory)
