"""
Schema of the per-user statistics rollup: the index ix_jobs_user_type_created on
jobs and the five user_stats_* tables (shared/models.py).

One implementation, three callers:

- `scripts/migrate_user_stats.py` - the ONLY path in production (no alembic there),
  run with the old code still deployed, before the backfill and the deploy.
- `alembic/versions/d4a30031b2c3_user_stats_rollup.py` - dev databases managed by
  alembic converge (skips what already exists).
- tests.

MariaDB 10.11 (production): `CREATE INDEX ... WAIT 5 ALGORITHM=INPLACE LOCK=NONE`
(writes to jobs go on while it builds; the metadata-lock wait is bounded by WAIT 5
and lock_wait_timeout=5, retried up to 5 times 30 s apart, then the run aborts
cleanly). The index is never created at API boot (shared.database._ADDED_INDEXES).
Every step looks at the live schema first: running it twice changes nothing.
"""

import time
from typing import Callable, List, Tuple

from sqlalchemy import inspect
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import OperationalError

from shared.migration_0004 import (DDL_ATTEMPTS, DDL_RETRY_INTERVAL_SECONDS, LOCK_WAIT_SECONDS, MigrationAborted,
                                   _connection, _is_lock_timeout, is_mysql, long_transactions)
from shared.models import JOBS_USER_STATS_INDEX, JOBS_USER_STATS_INDEX_COLUMNS, USER_STATS_TABLES

Out = Callable[[str], None]


def sql_create_index(mysql: bool) -> str:
    cols = ", ".join(JOBS_USER_STATS_INDEX_COLUMNS)
    if mysql:
        return (f"CREATE INDEX {JOBS_USER_STATS_INDEX} ON jobs ({cols}) "
                f"WAIT {LOCK_WAIT_SECONDS} ALGORITHM=INPLACE LOCK=NONE")
    return f"CREATE INDEX {JOBS_USER_STATS_INDEX} ON jobs ({cols})"


def sql_drop_index(mysql: bool) -> str:
    if mysql:
        return f"DROP INDEX {JOBS_USER_STATS_INDEX} ON jobs WAIT {LOCK_WAIT_SECONDS} ALGORITHM=INPLACE LOCK=NONE"
    return f"DROP INDEX {JOBS_USER_STATS_INDEX}"


def _snapshot(bind):
    with _connection(bind) as conn:
        insp = inspect(conn)
        tables = set(insp.get_table_names())
        indexes = {i["name"] for i in insp.get_indexes("jobs")} if "jobs" in tables else set()
    return tables, indexes


def missing_schema(bind) -> List[str]:
    """What the rollup needs and the database does not have yet (empty = OK)"""
    tables, indexes = _snapshot(bind)
    missing = [f"table {t.name}" for t in USER_STATS_TABLES if t.name not in tables]
    if JOBS_USER_STATS_INDEX not in indexes:
        missing.append(f"index jobs.{JOBS_USER_STATS_INDEX}")
    return missing


def ddl_plan(bind) -> List[Tuple[str, Callable[[Connection], None]]]:
    """The steps still needed, as (label, action): the index first (the long one), then the tables"""
    tables, indexes = _snapshot(bind)
    mysql = is_mysql(bind)
    plan: List[Tuple[str, Callable[[Connection], None]]] = []
    if "jobs" in tables and JOBS_USER_STATS_INDEX not in indexes:
        sql = sql_create_index(mysql)
        plan.append((sql, lambda conn, s=sql: conn.exec_driver_sql(s)))
    for table in USER_STATS_TABLES:
        if table.name not in tables:
            plan.append((f"CREATE TABLE {table.name}", lambda conn, t=table: t.create(conn, checkfirst=True)))
    return plan


def _run(bind, plan, *, attempts: int, interval: float, sleep, out: Out) -> List[str]:
    applied = []
    with _connection(bind) as conn:
        if is_mysql(conn):
            conn.exec_driver_sql(f"SET SESSION lock_wait_timeout = {LOCK_WAIT_SECONDS}")
        for label, action in plan:
            for attempt in range(1, attempts + 1):
                started = time.monotonic()
                try:
                    action(conn)
                    if isinstance(bind, Engine):
                        conn.commit()
                    break
                except OperationalError as e:
                    if isinstance(bind, Engine):
                        conn.rollback()
                    if not _is_lock_timeout(e):
                        raise
                    out(f"LOCK TIMEOUT ({attempt}/{attempts}) on: {label}")
                    if attempt == attempts:
                        for trx in long_transactions(bind, 0):
                            out(f"  holding: {trx}")
                        raise MigrationAborted(
                            f"Gave up after {attempts} lock timeouts on: {label}. Nothing was left half-done. "
                            "Wait for the long transactions above and run again.") from e
                    sleep(interval)
            applied.append(label)
            out(f"OK   {label} ({time.monotonic() - started:.1f} s)")
    return applied


def apply_ddl(bind, *, attempts: int = DDL_ATTEMPTS, interval: float = DDL_RETRY_INTERVAL_SECONDS,
              sleep: Callable[[float], None] = time.sleep, out: Out = print) -> List[str]:
    """Create the index and the tables that are missing. Idempotent; returns the labels applied."""
    plan = ddl_plan(bind)
    if not plan:
        out("DDL: nothing to do (schema already migrated)")
        return []
    return _run(bind, plan, attempts=attempts, interval=interval, sleep=sleep, out=out)


def downgrade(bind, *, out: Out = print, attempts: int = DDL_ATTEMPTS,
              interval: float = DDL_RETRY_INTERVAL_SECONDS, sleep: Callable[[float], None] = time.sleep) -> List[str]:
    """Drop the tables and the index (derived data only: the backfill rebuilds it)"""
    tables, indexes = _snapshot(bind)
    plan: List[Tuple[str, Callable[[Connection], None]]] = []
    for table in reversed(USER_STATS_TABLES):
        if table.name in tables:
            plan.append((f"DROP TABLE {table.name}", lambda conn, t=table: t.drop(conn, checkfirst=True)))
    if JOBS_USER_STATS_INDEX in indexes:
        sql = sql_drop_index(is_mysql(bind))
        plan.append((sql, lambda conn, s=sql: conn.exec_driver_sql(s)))
    if not plan:
        out("Downgrade: nothing to do")
        return []
    return _run(bind, plan, attempts=attempts, interval=interval, sleep=sleep, out=out)
