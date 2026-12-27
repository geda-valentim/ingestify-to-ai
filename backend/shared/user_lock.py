"""
One operation of a user at a time, across processes: a named lock of the database (spec 0029).

Not a lock on the user's row: every new job of the user has to share that row, so whoever
waited for it would make the user's other requests wait too.
"""

import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import func, select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

LOCK_WAIT_SECONDS = 5
MAX_NAME_LENGTH = 64


class UserLockUnavailable(SQLAlchemyError):
    """The lock did not come in time: nothing was read or written"""


@contextmanager
def user_lock(db: Session, purpose: str, user_id: str) -> Iterator[Session]:
    """
    A session in which no other `purpose` of the user runs until the block is left.

    The lock belongs to a connection, and a session gives its own back at every commit, so the
    block has a connection to itself. It keeps the lock until after the commit, or the rollback
    of what was not committed; the next holder therefore sees the committed rows. `db` is rolled
    back first: a caller never holds one connection while it waits for another. Take plain values
    out of the block, not rows. Raises SQLAlchemyError (UserLockUnavailable when the wait ends).
    SQLite, in the tests, has no such lock: there the block only gets its session.
    """
    name = f"{purpose}:{user_id}"
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError("the name of the lock is too long")
    db.rollback()
    with db.get_bind().connect() as connection:
        named = _has_named_locks(connection)
        if named:
            _acquire(connection, name)
        try:
            with Session(bind=connection, autoflush=False) as session:
                yield session
        finally:
            if named:
                _release(connection, name)


def _has_named_locks(connection: Connection) -> bool:
    return connection.dialect.name in ("mysql", "mariadb")


def _acquire(connection: Connection, name: str) -> None:
    try:
        got = connection.scalar(select(func.get_lock(name, LOCK_WAIT_SECONDS)))
        connection.rollback()  # the block starts its own transaction, after the wait
    except BaseException:  # a task's time limit too: the lock may have come
        connection.invalidate()
        raise
    if got != 1:
        raise UserLockUnavailable("the lock of the user did not come in time")


def _release(connection: Connection, name: str) -> None:
    """A connection that may still have the lock is closed, which releases it: never pooled"""
    try:
        released = connection.scalar(select(func.release_lock(name)))
    except SQLAlchemyError as e:
        logger.warning(f"Connection closed to release the lock of a user: {type(e).__name__}")
        connection.invalidate()
    except BaseException:
        connection.invalidate()
        raise
    else:
        if released != 1:
            connection.invalidate()
