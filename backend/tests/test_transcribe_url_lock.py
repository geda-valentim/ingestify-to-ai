"""
POST /transcribe/url, two equal requests at the same time: one job (spec 0029, CA9).

InnoDB only (SQLite ignores FOR UPDATE), but for the order of the statements, which runs on
both: set ENGINE_CONTROL_TEST_DATABASE_URL to a disposable database, like the other gates.
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime

import pytest
from sqlalchemy import event, select

from api import transcribe_url_jobs as url_jobs
from shared.models import Job, JobStatus, User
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
    """The first request stops before it writes the job, with the user's row locked"""
    entered, go_on, real = threading.Event(), threading.Event(), url_jobs.create

    def create(*args):
        entered.set()
        assert go_on.wait(20)
        return real(*args)

    monkeypatch.setattr(url_jobs, "create", create)
    yield entered, go_on
    go_on.set()


def test_nothing_is_read_between_the_start_of_the_transaction_and_the_lock(api):  # noqa: F811
    with _statements(api.world.engine) as seen:
        api.created()
    search = next(i for i, s in enumerate(seen) if "operation_key = " in s and s.startswith("SELECT"))
    lock = seen[search - 1]
    assert lock.startswith("SELECT users.id") and " JOIN " not in lock
    assert api.world.engine.dialect.name == "sqlite" or lock.endswith("FOR UPDATE")
    assert seen[search - 2] == "ROLLBACK"
    assert "FOR UPDATE" not in seen[search]


def _wait_for_locks(engine, seconds):  # noqa: F811
    @event.listens_for(engine, "checkout")
    def _set(dbapi_connection, *_):
        with dbapi_connection.cursor() as cursor:
            cursor.execute(f"SET SESSION innodb_lock_wait_timeout = {seconds}")


@on_innodb
@pytest.mark.parametrize("asked", [{}, {"purge_source": True}])
def test_two_equal_requests_at_the_same_time_create_one_job(api, held_create, asked, monkeypatch):  # noqa: F811
    entered, go_on = held_create
    _wait_for_locks(api.world.engine, 15)
    at_the_lock, lock_user = threading.Semaphore(0), url_jobs.lock_user

    def lock(*args):
        at_the_lock.release()
        lock_user(*args)

    monkeypatch.setattr(url_jobs, "lock_user", lock)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(api.ask, headers=PLAIN, **asked)
        assert entered.wait(10)
        entered.clear()
        second = pool.submit(api.ask, headers=SCOPED, **asked)
        assert at_the_lock.acquire(timeout=10) and at_the_lock.acquire(timeout=10)
        assert not entered.wait(WAIT) and not second.done()  # it waits, and creates nothing of its own
        go_on.set()
        first, second = first.result(20).json(), second.result(20).json()

    assert first["job_id"] == second["job_id"]
    assert (first["duplicate"], second["duplicate"]) == (False, True)
    with api.world.Session() as db:
        assert db.query(Job).filter(Job.operation_key.isnot(None)).count() == 1
    assert len(api.published) == 1


@on_innodb
def test_a_job_a_worker_holds_does_not_make_the_request_wait(api):  # noqa: F811
    job_id = api.created()
    with api.world.Session() as worker:
        worker.query(Job).filter(Job.id == job_id).with_for_update().one()
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(api.ask).result(5).json()["job_id"] == job_id
        worker.rollback()


@on_innodb
def test_a_lock_that_does_not_come_is_a_503_with_a_code(api):  # noqa: F811
    _wait_for_locks(api.world.engine, 1)
    with api.world.Session() as other:
        other.execute(select(User.id).where(User.id == OWNER).with_for_update())
        answer = api.ask()
        other.rollback()
    assert code(answer) == (503, "DATABASE_UNAVAILABLE")
    assert api.published == [] and api.ask().status_code == 200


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
