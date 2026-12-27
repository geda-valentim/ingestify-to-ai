"""
`jobs.is_transcription`: whether a job's file was proven to be media (spec 0028).

The declared MIME type and the file name come from the client, so they prove
nothing. The proof is audio that came out of the decoder:

- the first transcribed segment marks the job true, once per attempt;
- the end of the transcription, before COMPLETED is published, writes the answer:
  true with a duration above zero (audio without speech has one), false at zero. A
  provider that did not report a duration leaves the marker as it is.

False matters. Some files that are not media still open (text named .flac decodes
to zero samples, without an error) and end as an empty transcription. With whisperx
such a job looks like one from before the marker, which the rule accepts by its
attempt id; false tells them apart (shared/transcription_jobs.py).

A progress call at 0 seconds and a remote call's estimated progress carry no
segment and never write it.

The write uses its own session. With whisperx the callbacks run inside
`pipeline.with_transcription_attempt`, which holds the job's row FOR UPDATE, so
the write waits for that call to return: from inside, it would wait on itself.

Workers never add the column. One that starts before the API's boot or the
migration has none: the write logs a warning and the transcription goes on, as with
any other failure.
"""

import logging
from typing import Optional

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text

logger = logging.getLogger(__name__)

# Plain SQL: the column is not mapped, and `updated_at` must not move
_MARK = text("UPDATE jobs SET is_transcription = :proven WHERE id = :job_id")


def mark(job_id: str, proven: bool = True, *, session_factory=None) -> bool:
    """Record whether the job's file is media. Returns False (logged) when the write failed."""
    if session_factory is None:
        from shared.database import SessionLocal as session_factory
    try:
        with session_factory() as db:
            db.execute(_MARK, {"proven": proven, "job_id": job_id})
            db.commit()
        return True
    except SoftTimeLimitExceeded:  # the task's time limit, not a failed write
        raise
    except Exception as e:  # noqa: BLE001 - never fail a transcription over the marker
        reason = getattr(e, "orig", None) or e
        logger.warning(f"[MAIN JOB {job_id}] Could not write is_transcription: {reason}")
        return False


def mark_finished(job_id: str, result: dict, *, session_factory=None) -> bool:
    """The answer at the end: is there decoded audio behind the result (speech or not)?"""
    proven = _has_audio(job_id, result.get("duration"))
    return proven is not None and mark(job_id, proven, session_factory=session_factory)


def _has_audio(job_id: str, seconds) -> Optional[bool]:
    """Whether a decoded duration is above zero; None when there is none to compare"""
    try:
        return None if seconds is None else bool(seconds > 0)
    except TypeError:  # never fail a transcription over the marker
        logger.warning(f"[MAIN JOB {job_id}] Not a duration, is_transcription stays as it is: {type(seconds).__name__}")
        return None


def on_progress(job_id: str, callback, *, session_factory=None):
    """A local transcription's progress callback that also marks the job at the first segment"""
    first = _Once(job_id, session_factory)

    def wrapped(transcribed_seconds, total_seconds, segment=None):
        callback(transcribed_seconds, total_seconds, segment)  # raises when the attempt was superseded
        if segment is not None and _has_audio(job_id, total_seconds):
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
