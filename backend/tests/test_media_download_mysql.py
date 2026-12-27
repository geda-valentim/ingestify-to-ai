"""
The row locks of workers.media_download on InnoDB (SQLite ignores FOR UPDATE).

Opt-in like the other InnoDB gates: set ENGINE_CONTROL_TEST_DATABASE_URL to a disposable
database named engine_control_test_*. Its tables are dropped.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

pytest.importorskip("av")

from shared.job_source import lock_job  # noqa: E402
from shared.models import Job, JobStatus  # noqa: E402
from shared.user_lock import user_lock  # noqa: E402
from tests.test_media_download import JOB, ORIGINAL, USER, clean, server, world  # noqa: F401,E402
from tests.test_purge_source_mysql import engine, first_then_second  # noqa: F401,E402
from workers import media_download, media_turn  # noqa: E402

HELD = 1.0  # seconds the other session keeps the row


class Gate:
    def __init__(self):
        self.entered, self.release = threading.Event(), threading.Event()


@pytest.fixture
def gate(monkeypatch):
    """Stops the first next_step with the user's turn taken, before the state is written"""
    gate, ask = Gate(), media_turn._user_is_downloading

    def stop_the_first(*args):
        if not gate.entered.is_set():
            gate.entered.set()
            assert gate.release.wait(20)
        return ask(*args)

    monkeypatch.setattr(media_turn, "_user_is_downloading", stop_the_first)
    return gate


def new_job(world, job_id):  # noqa: F811
    """A job of the same user, in a transaction of its own that is left open"""
    db = world.Session()
    db.add(Job(id=job_id, user_id=USER, filename="a.pdf", name="a.pdf", job_type="MAIN", source_type="file",
               status=JobStatus.PENDING))
    db.flush()
    return db


def test_two_downloads_of_one_user_decide_one_after_the_other(world, gate):  # noqa: F811
    world.add()
    world.add("other")
    steps = first_then_second(lambda: media_turn.next_step(JOB, media_turn.Turn(), has_url=True),
                              lambda: media_turn.next_step("other", media_turn.Turn(), has_url=True), gate)
    assert steps == (media_turn.DOWNLOAD, media_turn.WAIT)
    assert (world.job().status, world.job("other").status) == (JobStatus.PROCESSING, JobStatus.PENDING)


def test_the_turn_neither_waits_for_a_new_job_of_the_user_nor_makes_one_wait(world, gate):  # noqa: F811
    world.add()
    with new_job(world, "before") as before, ThreadPoolExecutor(max_workers=1) as pool:
        turn = pool.submit(media_turn.next_step, JOB, media_turn.Turn(), has_url=True)
        assert gate.entered.wait(3)  # the insert is still open
        started = time.monotonic()
        with new_job(world, "after") as after:
            after.commit()
        assert time.monotonic() - started < HELD
        gate.release.set()
        assert turn.result(timeout=10) == media_turn.DOWNLOAD
        before.commit()


def test_a_turn_that_does_not_come_goes_back_to_the_queue(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shared.user_lock.LOCK_WAIT_SECONDS", 1)
    world.add()
    with world.Session() as db, user_lock(db, "download_media", USER):
        assert world.run(attempt=2) is None
        assert world.retries[-1].kwargs["attempt"] == 2 and world.server.seen == []
    assert world.run(attempt=2) == "done"


def test_a_failed_download_knows_the_job_it_started(world):  # noqa: F811
    world.add(path="/status/503")
    assert world.run() is None and world.server.seen == ["/status/503"]
    assert (world.job().status, world.job().started_at) == (JobStatus.PENDING, None)


@pytest.mark.parametrize("outcome", ["deleted", "cancelled", "failed", "kept"])
def test_the_original_is_recorded_only_after_whoever_holds_the_job(world, outcome):  # noqa: F811
    """The row is taken between the upload and the record, and let go a second later"""
    world.add()
    held, threads = threading.Event(), []

    def hold():
        with world.Session() as db:
            job = lock_job(db, JOB)
            if outcome == "deleted":
                db.delete(job)
            elif outcome != "kept":
                job.status = JobStatus(outcome)
            db.flush()
            held.set()
            time.sleep(HELD)
            db.commit()

    def take_the_row():
        threads.append(threading.Thread(target=hold))
        threads[0].start()
        assert held.wait(10)

    world.minio.after_upload = take_the_row
    started = time.monotonic()
    assert world.run() == "done"
    threads[0].join()
    assert time.monotonic() - started >= HELD
    if outcome == "kept":
        assert world.job().minio_upload_path == ORIGINAL and len(world.sent) == 1
    else:
        assert clean(world) and world.sent == []
        assert (world.job() is None) if outcome == "deleted" else (world.job().minio_upload_path is None)


def test_a_job_is_not_failed_under_a_transcription_that_is_starting(world):  # noqa: F811
    world.add(minio_upload_path=ORIGINAL)
    held = threading.Event()

    def start():
        with world.Session() as db:
            lock_job(db, JOB).status = JobStatus.PROCESSING
            db.flush()
            held.set()
            time.sleep(HELD)
            db.commit()

    thread = threading.Thread(target=start)
    thread.start()
    assert held.wait(10)
    media_download._fail(JOB, media_turn.Turn(), "QUEUE_UNAVAILABLE")
    thread.join()
    assert world.job().status == JobStatus.PROCESSING and world.url()
