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
    block has a connection to itself. It keeps the lock until after the commit; the next holder
    therefore sees the committed rows. `db` is rolled back first: a caller never holds one
    connection while it waits for another. An error of the database ends the block: let it pass,
    as the lock may have gone with the connection. Any exception costs the connection, so leave
    with a value for an expected outcome; and take plain values out of the block, not rows.

    Raises SQLAlchemyError (UserLockUnavailable when the wait ends; the wait for a connection of
    the pool comes before it). SQLite, in the tests, has no such lock: there the block only gets
    its session.
    """
    name = f"{purpose}:{user_id}"
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError("the name of the lock is too long")
    db.rollback()
    with db.get_bind().connect() as connection:
        if not _has_named_locks(connection):
            with Session(bind=connection, autoflush=False) as session:
                yield session
            return
        free = False  # until proved, the connection may have the lock: closed, never pooled
        try:
            if connection.scalar(select(func.get_lock(name, LOCK_WAIT_SECONDS))) != 1:
                free = True
                raise UserLockUnavailable("the lock of the user did not come in time")
            connection.rollback()  # the block starts its own transaction, after the wait
            with Session(bind=connection, autoflush=False) as session:
                try:
                    yield session
                except BaseException:  # a time limit too. Before the session closes: a rollback
                    connection.invalidate()  # on a broken connection would replace the error
                    raise
            free = _released(connection, name)
        finally:
            if not free:
                connection.invalidate()


def _has_named_locks(connection: Connection) -> bool:
    return connection.dialect.name in ("mysql", "mariadb")


def _released(connection: Connection, name: str) -> bool:
    """The work is committed by now, so a failure here is not one of the caller"""
    try:
        released = connection.scalar(select(func.release_lock(name))) == 1
        connection.rollback()  # ends the transaction of that SELECT here, not where it would reach the caller
        if not released:
            logger.warning("The lock of a user was lost before its release")
        return released
    except SQLAlchemyError as e:
        logger.warning(f"Connection closed to release the lock of a user: {type(e).__name__}")
        return False
