"""
The named lock of a user on MariaDB. Opt-in: set ENGINE_CONTROL_TEST_DATABASE_URL to a
disposable database.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from shared import user_lock as module
from shared.models import Job, JobStatus
from shared.user_lock import UserLockUnavailable, user_lock
from tests.test_purge_source import ALICE, BOB, JOB_ID, add_job
from tests.test_purge_source_mysql import WAIT, Session, engine  # noqa: F401  (fixtures)

SEND, DOWNLOAD = "send", "download"


def _is_free(engine, purpose=SEND, user_id=ALICE):  # noqa: F811
    with engine.connect() as connection:
        return connection.scalar(text("SELECT IS_FREE_LOCK(:name)"), {"name": f"{purpose}:{user_id}"}) == 1


def _new_job(db, number):
    db.add(Job(id=f"{JOB_ID[:-1]}{number}", user_id=ALICE, filename="a.mp3", name="a", job_type="MAIN",
               source_type="audio", status=JobStatus.PENDING))
    db.flush()


def _count(Session):  # noqa: F811
    with Session() as db:
        return db.query(Job).count()


def test_a_new_job_not_committed_yet_stops_neither_the_lock_nor_another_job(Session):  # noqa: F811
    with Session() as slow, Session() as db:
        _new_job(slow, 1)
        started = time.monotonic()
        with user_lock(db, SEND, ALICE) as session:
            _new_job(session, 2)
            add_job(Session, job_id=f"{JOB_ID[:-1]}3")  # while the lock is held
            session.commit()
        assert time.monotonic() - started < 3
        slow.rollback()
    assert _count(Session) == 2


def test_the_next_one_waits_and_sees_what_was_committed(Session, monkeypatch):  # noqa: F811
    monkeypatch.setattr(module, "LOCK_WAIT_SECONDS", 15)
    entered = threading.Event()

    def second():
        with Session() as db, user_lock(db, SEND, ALICE) as session:
            entered.set()
            return session.query(Job).count()

    with ThreadPoolExecutor(1) as pool, Session() as db:
        with user_lock(db, SEND, ALICE) as session:
            waiting = pool.submit(second)
            assert not entered.wait(WAIT)
            _new_job(session, 1)
            session.commit()
            assert not entered.wait(WAIT)  # the commit alone does not let it in
        assert waiting.result(10) == 1


def test_another_purpose_and_another_user_do_not_wait(Session):  # noqa: F811
    with Session() as a, Session() as b, Session() as c:
        started = time.monotonic()
        with user_lock(a, SEND, ALICE), user_lock(b, DOWNLOAD, ALICE), user_lock(c, SEND, BOB):
            assert time.monotonic() - started < 3


@pytest.mark.parametrize("end", ["commit", "nothing", "error", "database error"])
def test_the_lock_is_free_with_the_connection_back_in_the_pool(Session, engine, end):  # noqa: F811
    try:
        with Session() as db, user_lock(db, SEND, ALICE) as session:
            assert not _is_free(engine)
            _new_job(session, 1)
            if end == "commit":
                session.commit()
            elif end == "error":
                raise KeyError(end)
            elif end == "database error":
                session.execute(text("SELECT * FROM no_such_table"))
    except Exception:
        assert end.endswith("error")
    assert engine.pool.checkedin() > 0 and _is_free(engine)
    assert _count(Session) == (end == "commit")


def test_a_wait_that_ends_leaves_nothing_behind(Session, engine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(module, "LOCK_WAIT_SECONDS", 1)
    with Session() as holder, user_lock(holder, SEND, ALICE):
        with pytest.raises(UserLockUnavailable), Session() as db, user_lock(db, SEND, ALICE):
            pytest.fail("entered without the lock")
        assert not _is_free(engine)  # still of the first
    assert _is_free(engine)


def test_a_connection_lost_inside_frees_the_lock(Session, engine):  # noqa: F811
    with pytest.raises(Exception), Session() as db, user_lock(db, SEND, ALICE) as session:
        lost = session.scalar(text("SELECT CONNECTION_ID()"))
        with engine.connect() as other:
            other.execute(text(f"KILL {int(lost)}"))
        session.execute(text("SELECT 1"))
    deadline = time.monotonic() + 5
    while not _is_free(engine) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert _is_free(engine)
