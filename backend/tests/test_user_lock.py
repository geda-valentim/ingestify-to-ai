"""shared/user_lock.py without a database server: SQLite with GET_LOCK and RELEASE_LOCK of its own."""

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from shared import user_lock as module
from shared.user_lock import UserLockUnavailable, user_lock


class Server:
    """Who has each lock: a connection, as in MariaDB, which frees it when it closes"""

    def __init__(self):
        self.holders, self.calls, self.answer = {}, [], None

    def get(self, connection, name, seconds):
        self.calls.append(("get", name, seconds))
        if self.answer is not None:
            return self.answer()
        return int(self.holders.setdefault(name, connection) is connection)

    def release(self, connection, name):
        self.calls.append(("release", name))
        if self.holders.get(name) is not connection:
            return None
        del self.holders[name]
        return 1

    def closed(self, connection):
        self.holders = {name: holder for name, holder in self.holders.items() if holder is not connection}


@pytest.fixture
def server():
    return Server()


@pytest.fixture
def Session(tmp_path, server, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/t.db", pool_size=1, max_overflow=0, pool_timeout=1,
                           connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _functions(connection, _record):
        connection.create_function("get_lock", 2, lambda *a: server.get(connection, *a))
        connection.create_function("release_lock", 1, lambda *a: server.release(connection, *a))

    @event.listens_for(engine, "close")
    def _closed(connection, _record):
        server.closed(connection)

    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE t (n INTEGER)"))
    monkeypatch.setattr(module, "_has_named_locks", lambda connection: True)
    yield sessionmaker(bind=engine)
    engine.dispose()


def _rows(Session):
    with Session() as db:
        return db.scalar(text("SELECT COUNT(*) FROM t"))


def _insert(session):
    session.execute(text("INSERT INTO t VALUES (1)"))


def test_the_lock_is_held_until_after_the_commit_and_then_free(Session, server):
    with Session() as db:
        db.execute(text("SELECT 1"))  # its connection goes back to a pool of one, or the lock would never come
        with user_lock(db, "send", "u1") as session:
            _insert(session)
            session.commit()
            assert list(server.holders) == ["send:u1"]
    assert server.holders == {} and _rows(Session) == 1
    assert server.calls == [("get", "send:u1", 5), ("release", "send:u1")]


def test_what_was_not_committed_is_rolled_back(Session, server):
    with Session() as db, user_lock(db, "send", "u1") as session:
        _insert(session)
    assert server.holders == {} and _rows(Session) == 0


def test_an_error_inside_passes_and_frees_the_lock(Session, server):
    with pytest.raises(KeyError), Session() as db, user_lock(db, "send", "u1") as session:
        _insert(session)
        raise KeyError("x")
    assert server.holders == {} and _rows(Session) == 0


@pytest.mark.parametrize("answer", [0, None])
def test_only_1_is_the_lock(Session, server, answer):
    server.answer = lambda: answer
    with pytest.raises(UserLockUnavailable), Session() as db, user_lock(db, "send", "u1"):
        pytest.fail("entered without the lock")
    server.answer = None
    with Session() as db, user_lock(db, "send", "u1"):
        pass


class TimeLimit(BaseException):
    pass


@pytest.mark.parametrize("error", [SQLAlchemyError, TimeLimit])
@pytest.mark.parametrize("step", ["get_lock", "after get_lock", "inside", "release_lock", "after release_lock"])
def test_a_connection_that_may_have_the_lock_is_closed(Session, server, monkeypatch, step, error):
    real, engine, held, closed = module.select, Session.kw["bind"], [], []

    def select(function):
        if function.name == step:
            server.holders["send:u1"] = held[-1]  # it came, and then the answer was lost
            raise error("lost")
        return real(function)

    def rolled_back(connection):
        if step in ("after get_lock", "after release_lock") and server.calls:
            if server.calls.pop()[0] == step.removeprefix("after ").removesuffix("_lock"):
                raise error("lost")

    event.listen(engine, "checkout", lambda connection, *a: held.append(connection))
    event.listen(engine, "close", lambda connection, record: closed.append(connection))
    event.listen(engine, "rollback", rolled_back)
    monkeypatch.setattr(module, "select", select)
    try:
        with Session() as db, user_lock(db, "send", "u1") as session:
            assert "get_lock" not in step
            _insert(session)
            if step == "inside":
                raise error("lost")
            session.commit()
    except error:
        assert "release_lock" not in step or error is TimeLimit
    else:
        assert "release_lock" in step and error is SQLAlchemyError  # the work was committed
    assert server.holders == {} and closed == held[-1:]
    monkeypatch.undo()
    assert _rows(Session) == ("release_lock" in step)


def test_a_lock_lost_before_its_release_is_logged(Session, server, caplog):
    with Session() as db, user_lock(db, "send", "u1") as session:
        _insert(session)
        session.commit()
        server.holders.clear()
    assert "lost before its release" in caplog.text and _rows(Session) == 1


def test_the_name_separates_purposes_and_users_and_fits(Session, server):
    with Session() as db:
        for purpose, user in (("send", "u1"), ("download", "u1"), ("send", "u2")):
            with user_lock(db, purpose, user):
                pass
        with pytest.raises(ValueError), user_lock(db, "p" * 28, "u" * 36):
            pass
    assert [c[1] for c in server.calls if c[0] == "get"] == ["send:u1", "download:u1", "send:u2"]


def test_sqlite_gets_only_a_session(Session, server, monkeypatch):
    monkeypatch.undo()
    with Session() as db, user_lock(db, "send", "u1") as session:
        _insert(session)
        session.commit()
    assert server.calls == [] and _rows(Session) == 1
