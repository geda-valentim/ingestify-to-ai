#!/usr/bin/env python3
"""
Backfill of the per-user statistics rollup (shared/user_stats_backfill.py): every
local day (America/Sao_Paulo) of each user, oldest first, in chunks of about
--target-jobs MAIN jobs, with --pause seconds between chunks.

Run it after scripts/migrate_user_stats.py (index + tables) and before the deploy,
from a checkout of the new code that is NOT the bind-mounted directory. Safe to
interrupt (Ctrl-C) and run again: it resumes after the last chunk written
(user_stats_state.backfill_cursor); each chunk is an idempotent delete+insert.

Each chunk holds the user's Redis lock (user:{id}:stats:lock), the same one the beat
and the forced refresh take, so it can run while the new code is deployed. Without
Redis (--no-redis-lock) nothing else may write the rollup meanwhile: run it before
the deploy, as the runbook says.

Usage:
    python scripts/backfill_user_stats.py --database-url mysql+pymysql://USER:PASS@HOST:3306/ingestify --dry-run
    python scripts/backfill_user_stats.py --database-url ... [--user ID ...] [--pause 0.5] [--target-jobs 20000]
    python scripts/backfill_user_stats.py --database-url ... --user ID --from 2026-01-01 --to 2026-01-31  # repair
    python scripts/backfill_user_stats.py --database-url ... --verify 20       # compare 20 random days, live

DATABASE_URL / REDIS_HOST / REDIS_PORT / REDIS_PASSWORD from the environment are used
when the options are not given.
"""

import argparse
import os
import random
import sys
from datetime import date
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if BACKEND_DIR.is_dir():
    sys.path.insert(0, str(BACKEND_DIR))


def _prepare_environment(database_url):
    if database_url:
        os.environ["DATABASE_URL"] = database_url
    os.environ.setdefault("JWT_SECRET_KEY", "backfill-user-stats-script-placeholder-never-signs-anything")
    os.environ.setdefault("MINIO_ACCESS_KEY", "backfill-user-stats-unused")
    os.environ.setdefault("MINIO_SECRET_KEY", "backfill-user-stats-unused-placeholder")


def _redis(args):
    if args.no_redis_lock:
        return None
    from shared.redis_client import RedisClient

    client = RedisClient().client
    client.ping()
    return client


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database-url", help="SQLAlchemy URL (default: $DATABASE_URL)")
    parser.add_argument("--user", action="append", default=[], help="user id (repeatable; default: every user)")
    parser.add_argument("--from", dest="start", type=date.fromisoformat, help="first local day (repair mode)")
    parser.add_argument("--to", dest="end", type=date.fromisoformat, help="last local day (repair mode)")
    parser.add_argument("--chunk-days", type=int, default=7, help="initial chunk size in days (adapts; max 31)")
    parser.add_argument("--target-jobs", type=int, default=20_000, help="MAIN jobs per chunk to aim at")
    parser.add_argument("--pause", type=float, default=0.5, help="seconds between chunks")
    parser.add_argument("--max-statement-seconds", type=int, default=120, help="MariaDB max_statement_time per query")
    parser.add_argument("--restart", action="store_true", help="ignore the saved cursor and the completion mark")
    parser.add_argument("--dry-run", action="store_true", help="print the plan and the job counts; write nothing")
    parser.add_argument("--verify", type=int, default=0, metavar="N",
                        help="compare N random days per user with the live aggregation; write nothing")
    parser.add_argument("--no-redis-lock", action="store_true",
                        help="run without the per-user lock (only while nothing else writes the rollup)")
    parser.add_argument("--seed", type=int, default=None, help="random seed of --verify")
    args = parser.parse_args(argv)

    _prepare_environment(args.database_url)
    from shared.database import SessionLocal, engine
    from shared.migration_user_stats import missing_schema
    from shared.models import User, UserStatsDay
    from shared import user_stats_backfill as backfill
    from shared import user_stats_rollup as rollup

    print(f"Database: {engine.url.render_as_string(hide_password=True)}")
    missing = missing_schema(engine)
    if missing:
        print(f"FAIL missing {', '.join(missing)}: run scripts/migrate_user_stats.py first")
        return 1

    with SessionLocal() as db:
        users = args.user or [uid for (uid,) in db.query(User.id).order_by(User.id)]

    if args.verify:
        rnd = random.Random(args.seed)
        bad = 0
        with SessionLocal() as db:
            for uid in users:
                # Closed days first: an open day may change between the two reads
                rows = db.query(UserStatsDay.day, UserStatsDay.open_jobs).filter(
                    UserStatsDay.user_id == uid, UserStatsDay.jobs > 0).all()
                closed = [rollup._as_date(d) for d, n in rows if not n]
                opened = [rollup._as_date(d) for d, n in rows if n]
                sample = rnd.sample(closed, min(args.verify, len(closed)))
                sample += rnd.sample(opened, min(args.verify - len(sample), len(opened)))
                for day in sample:
                    diffs = backfill.compare_day(db, uid, day)
                    print(f"{'OK  ' if not diffs else 'DIFF'} {uid} {day}" + "".join(f"\n     {d}" for d in diffs))
                    bad += bool(diffs)
        print(f"verify: {bad} day(s) differ")
        return 1 if bad else 0

    redis = None
    if not args.dry_run:
        try:
            redis = _redis(args)
        except Exception as e:
            print(f"FAIL Redis unreachable ({type(e).__name__}): set REDIS_HOST/REDIS_PORT/REDIS_PASSWORD, or pass "
                  "--no-redis-lock when nothing else writes the rollup (before the deploy)")
            return 1
    print(f"{len(users)} user(s){' (dry run)' if args.dry_run else ''}; lock: {'redis' if redis else 'none'}")
    total_jobs = total_rows = 0
    for uid in users:
        result = backfill.backfill_user(
            SessionLocal, uid, lock_factory=(lambda u=uid: rollup.user_lock(redis, u)) if redis else None,
            start=args.start, end=args.end, restart=args.restart, chunk_days=args.chunk_days,
            target_jobs=args.target_jobs, pause=args.pause, statement_seconds=args.max_statement_seconds,
            dry_run=args.dry_run)
        total_jobs += result.jobs
        total_rows += result.rows
        if result.skipped:
            print(f"-- {uid}: {result.skipped}")
        else:
            print(f"== {uid}: {result.days} days, {result.chunks} chunks, {result.jobs} jobs, {result.rows} rows, "
                  f"{result.seconds:.1f}s{' (complete)' if result.completed else ''}")
    print(f"Done: {total_jobs} jobs, {total_rows} rollup rows.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
