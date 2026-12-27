"""
The monitor's cleanup of unrecorded originals on InnoDB (SQLite ignores FOR UPDATE and SKIP
LOCKED). Opt-in: set ENGINE_CONTROL_TEST_DATABASE_URL to a disposable database.
"""

import threading
import time

from shared.audio_originals import delete_unrecorded_originals
from shared.job_source import lock_job
from shared.models import JobStatus
from tests.test_audio_originals import AUDIO, Bucket
from tests.test_purge_source import JOB_ID, add_job
from tests.test_purge_source_mysql import WAIT, Session, engine  # noqa: F401  (fixtures)

SECOND = f"{JOB_ID[:-1]}8"
FIRST_ORIGINAL, SECOND_ORIGINAL = (AUDIO, f"audio/{JOB_ID}/a.mp3"), (AUDIO, f"audio/{SECOND}/a.mp3")


def _failed(Session, *job_ids):  # noqa: F811
    for job_id in job_ids:
        add_job(Session, job_id=job_id, source_type="audio", status=JobStatus.FAILED, path=None)


def _bucket(*objects):
    bucket = Bucket()
    bucket.objects = set(objects)
    return bucket


def test_a_row_someone_else_holds_is_skipped_without_waiting(Session):  # noqa: F811
    _failed(Session, JOB_ID, SECOND)
    bucket = _bucket(FIRST_ORIGINAL, SECOND_ORIGINAL)
    with Session() as other:
        lock_job(other, JOB_ID)
        started = time.monotonic()
        delete_unrecorded_originals([JOB_ID, SECOND], Session, lambda: bucket)
        assert time.monotonic() - started < WAIT
        other.rollback()
    assert bucket.objects == {FIRST_ORIGINAL}


def test_a_worker_that_wants_the_row_waits_for_the_delete(Session):  # noqa: F811
    _failed(Session, JOB_ID)
    bucket, locked = _bucket(FIRST_ORIGINAL), threading.Event()

    def worker():
        with Session() as db:
            lock_job(db, JOB_ID)
            locked.set()

    thread = threading.Thread(target=worker, daemon=True)

    def while_deleting(prefix):
        thread.start()
        assert not locked.wait(WAIT)

    bucket.before_folder_delete = while_deleting
    delete_unrecorded_originals([JOB_ID], Session, lambda: bucket)

    assert locked.wait(5) and bucket.objects == set()
    thread.join(5)
