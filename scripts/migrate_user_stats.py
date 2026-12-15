#!/usr/bin/env python3
"""
Per-user statistics rollup - the ONLY schema path in production (no alembic there).

Creates, when missing:
  - the index ix_jobs_user_type_created on jobs (user_id, job_type, created_at),
    online: WAIT 5 ALGORITHM=INPLACE LOCK=NONE, lock timeouts retried 5 x 30 s;
  - the tables user_stats_daily, user_stats_duration_daily, user_stats_engine_daily,
    user_stats_days and user_stats_state.

Run it with the OLD code still deployed (the old code never reads these), from a
checkout of the new code that is NOT the directory bind-mounted into the
containers, then run scripts/backfill_user_stats.py, then deploy.

Steps (stops at the first FAIL):
  0  pre-flight: server version (MariaDB 10.11), size of jobs and the estimated
     size of the index, innodb_online_alter_log_max_size and tmpdir, long InnoDB
     transactions (> 30 s), jobs created per hour (UTC, last 7 days: pick a quiet one)
  1  DDL (asks for confirmation; --yes skips it)
  2  check: everything present -> OK / FAIL

Usage:
    python scripts/migrate_user_stats.py --database-url mysql+pymysql://USER:PASS@HOST:3306/ingestify --check
    python scripts/migrate_user_stats.py --database-url ... [--yes]
    python scripts/migrate_user_stats.py --database-url ... --downgrade     # drop the tables and the index

DATABASE_URL from the environment is used when --database-url is not given.
"""

import argparse
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if BACKEND_DIR.is_dir():
    sys.path.insert(0, str(BACKEND_DIR))

EXPECTED_SERVER = ("MariaDB", "10.11.")


def _prepare_environment(database_url):
    """shared.config validates secrets this script never uses; process-local placeholders sign nothing"""
    if database_url:
        os.environ["DATABASE_URL"] = database_url
    os.environ.setdefault("JWT_SECRET_KEY", "migrate-user-stats-script-placeholder-never-signs-anything")
    os.environ.setdefault("MINIO_ACCESS_KEY", "migrate-user-stats-unused")
    os.environ.setdefault("MINIO_SECRET_KEY", "migrate-user-stats-unused-placeholder")


def _ok(msg):
    print(f"OK   {msg}")


def _fail(msg):
    print(f"FAIL {msg}")
    return 1


def preflight(engine, allow_long_transactions=False, skip_version_check=False):
    """Step 0. Returns 0 when everything is OK, 1 otherwise."""
    from sqlalchemy import text

    from shared.migration_0004 import is_mysql, long_transactions

    print("== 0. Pre-flight")
    if not is_mysql(engine):
        _ok(f"dialect {engine.dialect.name}: MariaDB-only checks skipped")
        return 0
    with engine.connect() as conn:
        version = conn.execute(text("SELECT VERSION()")).scalar() or ""
        if EXPECTED_SERVER[0].lower() in version.lower() and version.startswith(EXPECTED_SERVER[1]):
            _ok(f"server {version}")
        elif skip_version_check:
            print(f"WARN server {version} (expected MariaDB {EXPECTED_SERVER[1]}x) - check skipped")
        else:
            return _fail(f"server {version}; expected MariaDB {EXPECTED_SERVER[1]}x (or pass --skip-version-check)")
        rows, data, index = conn.execute(text(
            "SELECT TABLE_ROWS, DATA_LENGTH, INDEX_LENGTH FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'jobs'")).one()
        # Secondary index entry: user_id (UUID, 36) + job_type ("MAIN", 4) + created_at (5) + PK id (UUID,
        # 36), ~1 byte per char, plus ~15 bytes of record overhead; a sorted build fills the pages (~94%).
        # Measured on a test copy: 50 MiB for 1.2M rows whose ids had 8-10 characters.
        estimate = int((rows or 0) * 96 / 0.94)
        print(f"     jobs: ~{rows} rows, data {int(data or 0) / 2**20:.0f} MiB, indexes {int(index or 0) / 2**20:.0f} MiB")
        print(f"     estimated size of the new index: ~{estimate / 2**20:.0f} MiB (check `df -h /` on the host "
              "and the tmpdir below: the sort spills there)")
        log_max, tmpdir = conn.execute(text("SELECT @@innodb_online_alter_log_max_size, @@tmpdir")).one()
        print(f"     innodb_online_alter_log_max_size {int(log_max) / 2**20:.0f} MiB (writes to jobs during the "
              f"build must fit, or the build fails cleanly and is retried later); tmpdir {tmpdir}")
        per_hour = {int(h): int(n) for h, n in conn.execute(text(
            "SELECT HOUR(created_at) AS h, COUNT(*) AS n FROM jobs "
            "WHERE created_at >= UTC_TIMESTAMP() - INTERVAL 7 DAY GROUP BY HOUR(created_at)")).all()}
    print("     jobs created per hour (UTC, last 7 days):")
    peak = max(per_hour.values(), default=0) or 1
    for hour in range(24):
        n = per_hour.get(hour, 0)
        print(f"       {hour:02d}h {n:8d} {'#' * round(40 * n / peak)}")
    trx = long_transactions(engine, 30)
    if trx:
        for t in trx:
            print(f"     open: {t}")
        if not allow_long_transactions:
            return _fail(f"{len(trx)} InnoDB transactions open for more than 30 s: the index would wait for "
                         "them. Wait, or pass --allow-long-transactions.")
        print(f"WARN {len(trx)} long transactions (allowed by flag)")
    else:
        _ok("no InnoDB transaction open for more than 30 s")
    return 0


def check(engine):
    from shared.migration_user_stats import missing_schema

    print("== 2. Check")
    missing = missing_schema(engine)
    if missing:
        for item in missing:
            print(f"FAIL missing {item}")
        return 1
    _ok("index ix_jobs_user_type_created and the five user_stats_* tables are present")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database-url", help="SQLAlchemy URL (default: $DATABASE_URL)")
    parser.add_argument("--check", action="store_true", help="steps 0 and 2 only; writes nothing")
    parser.add_argument("--downgrade", action="store_true", help="drop the five tables and the index")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    parser.add_argument("--allow-long-transactions", action="store_true")
    parser.add_argument("--skip-version-check", action="store_true", help="dev/test databases only")
    parser.add_argument("--retry-interval", type=float, default=None,
                        help="seconds between lock-timeout retries (default 30)")
    args = parser.parse_args(argv)

    _prepare_environment(args.database_url)
    from shared.database import engine
    from shared.migration_0004 import DDL_RETRY_INTERVAL_SECONDS, MigrationAborted
    from shared.migration_user_stats import apply_ddl, downgrade

    print(f"Database: {engine.url.render_as_string(hide_password=True)}")
    interval = DDL_RETRY_INTERVAL_SECONDS if args.retry_interval is None else args.retry_interval

    if args.downgrade:
        if not args.yes and input("Drop the user statistics tables and index? [y/N] ").lower() != "y":
            print("Aborted.")
            return 1
        try:
            downgrade(engine, interval=interval)
        except MigrationAborted as e:
            return _fail(str(e))
        return 0

    if preflight(engine, args.allow_long_transactions, args.skip_version_check):
        return 1
    if args.check:
        return 1 if check(engine) else 0
    if not args.yes and input("Apply step 1 (index + tables) now? [y/N] ").lower() != "y":
        print("Aborted.")
        return 1
    print("== 1. DDL")
    try:
        apply_ddl(engine, interval=interval)
    except MigrationAborted as e:
        return _fail(str(e))
    if check(engine):
        return 1
    print("Done. Next: scripts/backfill_user_stats.py, then deploy the new code.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
