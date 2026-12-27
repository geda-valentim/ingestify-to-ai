"""
POST /transcribe/url, two equal requests at the same time: one job (spec 0029, CA9).

MariaDB only (SQLite has no GET_LOCK), but for the order of the statements, which runs on
both: set ENGINE_CONTROL_TEST_DATABASE_URL to a disposable database, like the other gates.
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime

import pytest
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError

from api import transcribe_url_jobs as url_jobs
from shared import user_lock as user_lock_module
from shared.models import Job, JobStatus
from shared.user_lock import user_lock
from tests.test_key_scope import OWNER, PLAIN, SCOPED, code, engine, world  # noqa: F401
from tests.test_transcribe_url import api  # noqa: F401

on_innodb = pytest.mark.parametrize("engine", ["mysql"], indirect=True)
WAIT = 0.5  # how long "the other request is blocked" is checked for


@contextmanager
def _statements(engine):  # noqa: F811
    seen = []

    def note(conn, cursor, statement, *args):
        seen.append(" ".join(statement.split()))

    def end(conn):
        seen.append("ROLLBACK")

    event.listen(engine, "before_cursor_execute", note)
    event.listen(engine, "rollback", end)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", note)
        event.remove(engine, "rollback", end)


@pytest.fixture
def held_create(monkeypatch):
    """The first request stops before it writes the job, with the lock of the user"""
    entered, go_on, real = threading.Event(), threading.Event(), url_jobs.create

    def create(*args):
        entered.set()
        assert go_on.wait(20)
        return real(*args)

    monkeypatch.setattr(url_jobs, "create", create)
    yield entered, go_on
    go_on.set()


def test_nothing_is_read_between_the_lock_and_the_search(api):  # noqa: F811
    with _statements(api.world.engine) as seen:
        api.created()
    search = next(i for i, s in enumerate(seen) if "operation_key = " in s and s.startswith("SELECT"))
    assert seen[search - 1] == "ROLLBACK" and not any("FOR UPDATE" in s for s in seen)
    if api.world.engine.dialect.name != "sqlite":
        assert "get_lock(" in seen[search - 2]
        assert next(i for i, s in enumerate(seen) if s.startswith("INSERT INTO jobs ")) < next(
            i for i, s in enumerate(seen) if "release_lock(" in s)


@on_innodb
@pytest.mark.parametrize("asked", [{}, {"purge_source": True}])
def test_two_equal_requests_at_the_same_time_create_one_job(api, held_create, asked, monkeypatch):  # noqa: F811
    entered, go_on = held_create
    monkeypatch.setattr(user_lock_module, "LOCK_WAIT_SECONDS", 15)
    at_the_lock = threading.Semaphore(0)

    @event.listens_for(api.world.engine, "before_cursor_execute")
    def _note(conn, cursor, statement, *args):
        if "get_lock(" in statement:
            at_the_lock.release()

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(api.ask, headers=PLAIN, **asked)
        assert entered.wait(10)
        entered.clear()
        second = pool.submit(api.ask, headers=SCOPED, **asked)
        assert at_the_lock.acquire(timeout=10) and at_the_lock.acquire(timeout=10)
        assert not entered.wait(WAIT) and not second.done()  # it waits, and creates nothing of its own
        _new_job(api, "upload-meanwhile")  # and no other new job of the user waits with it
        go_on.set()
        first, second = first.result(20).json(), second.result(20).json()

    assert first["job_id"] == second["job_id"]
    assert (first["duplicate"], second["duplicate"]) == (False, True)
    with api.world.Session() as db:
        assert db.query(Job).filter(Job.operation_key.isnot(None)).count() == 1
    assert len(api.published) == 1


def _new_job(api, job_id, commit=True):  # noqa: F811
    db = api.world.Session()
    db.add(Job(id=job_id, user_id=OWNER, filename="a.pdf", source_type="file", job_type="MAIN",
               status=JobStatus.PENDING))
    db.flush()
    if commit:
        db.commit()
        db.close()
    return db


@on_innodb
def test_a_new_job_not_committed_yet_stops_nobody(api):  # noqa: F811
    """/images/* keeps its new job uncommitted while it talks to the storage"""
    slow = _new_job(api, "slow", commit=False)
    try:
        with ThreadPoolExecutor(2) as pool:
            asked = pool.submit(api.ask)
            upload = pool.submit(_new_job, api, "upload")
            assert asked.result(5).status_code == 200
            upload.result(5)
    finally:
        slow.rollback()
        slow.close()


@on_innodb
def test_a_job_a_worker_holds_does_not_make_the_request_wait(api):  # noqa: F811
    job_id = api.created()
    with api.world.Session() as worker:
        worker.query(Job).filter(Job.id == job_id).with_for_update().one()
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(api.ask).result(5).json()["job_id"] == job_id
        worker.rollback()


@on_innodb
def test_a_lock_that_does_not_come_is_a_503_with_a_code(api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(user_lock_module, "LOCK_WAIT_SECONDS", 1)
    with api.world.Session() as db, user_lock(db, url_jobs.OPERATION, OWNER):
        assert code(api.ask()) == (503, "DATABASE_UNAVAILABLE")
    assert api.published == [] and api.ask().status_code == 200


@on_innodb
def test_an_error_inside_releases_the_lock(api, monkeypatch):  # noqa: F811
    def broken(*args):
        raise SQLAlchemyError("broken")

    with monkeypatch.context() as patch:
        patch.setattr(url_jobs, "create", broken)
        assert code(api.ask()) == (503, "DATABASE_UNAVAILABLE")
    monkeypatch.setattr(user_lock_module, "LOCK_WAIT_SECONDS", 2)  # for the server to notice the close
    with ThreadPoolExecutor(1) as pool:  # at the same time as another, so not by the same connection
        with api.world.engine.connect():
            assert pool.submit(api.ask).result(5).status_code == 200


@on_innodb
def test_a_failed_publication_does_not_deadlock_with_the_worker(api, monkeypatch):  # noqa: F811
    """The worker took the job and holds its row while the API gives up on it"""
    done = threading.Event()

    def take_it_and_break(name, kwargs, **kw):
        started = threading.Event()

        def worker():
            with api.world.Session() as db:
                job = db.query(Job).filter(Job.id == kwargs["job_id"]).with_for_update().one()
                started.set()
                done.wait(WAIT)
                job.status, job.started_at = JobStatus.PROCESSING, datetime.utcnow()
                db.commit()

        threading.Thread(target=worker, daemon=True).start()
        assert started.wait(5)
        raise ConnectionError("lost while waiting for the answer")

    monkeypatch.setattr("workers.celery_app.celery_app.send_task", take_it_and_break)
    job_id = api.created()
    assert api.redis.client.get(f"job:{job_id}:media_url")
    with api.world.Session() as db:
        assert db.query(Job.status).filter(Job.operation_key.isnot(None)).scalar() == JobStatus.PROCESSING
