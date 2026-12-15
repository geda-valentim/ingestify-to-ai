"""
History of the per-user statistics rollup (scripts/backfill_user_stats.py): every
local day of a user, oldest first, in chunks of consecutive days sized to about
`target_jobs` MAIN jobs (a covered COUNT on ix_jobs_user_type_created decides),
with a pause between chunks.

Resumable: user_stats_state.backfill_cursor is the last day written, saved after
each chunk; a new run starts the day after it. Idempotent: each chunk is the same
delete+insert the beat does (shared.user_stats_rollup.recompute_days), so an
interrupted chunk (Ctrl-C) is rolled back and simply done again. The user's lock is
held per chunk only, so the beat goes on with the other users meanwhile.

A full run (no explicit range) ends by marking the history complete
(backfill_completed_at) and computed_at = when this user's backfill started: every
job created before that instant is in the rollup. A run with an explicit range
(--from/--to: repairing drift) only rewrites those days.
"""

import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, List, Optional, Tuple

from sqlalchemy import func

from shared.models import EngineUsage, Job, UserStatsState
from shared import user_stats_rollup as rollup

DEFAULT_TARGET_JOBS = 20_000
DEFAULT_CHUNK_DAYS = 7


@dataclass
class BackfillResult:
    user_id: str
    days: int = 0
    chunks: int = 0
    jobs: int = 0
    rows: int = 0
    completed: bool = False
    skipped: str = ""
    seconds: float = 0.0
    chunk_seconds: List[float] = field(default_factory=list)


def user_range(db, user_id: str, now: datetime) -> Optional[Tuple[date, date]]:
    """(first local day with a MAIN job or a ledger row, today); None when the user has neither"""
    first, _last = rollup.first_last(db, user_id)
    # The rollup buckets an attempt by its created_at (local day), not by period_start, the first
    # day of the engine's budget period in the engine's zone: a UTC 01:00 attempt on June 1 is a
    # São Paulo May 31. The lower bound comes from the same timestamp, so no surviving attempt is
    # left out when the user's oldest jobs were deleted.
    ledger = db.query(func.min(EngineUsage.created_at)).filter(
        EngineUsage.user_id == user_id, EngineUsage.kind == "job").scalar()
    candidates = []
    if first is not None:
        candidates.append(rollup.local_day(first))
    if ledger is not None:
        candidates.append(rollup.local_day(ledger))
    if not candidates:
        return None
    return min(candidates), rollup.local_today(now)


def count_jobs(db, user_id: str, first: date, last: date) -> int:
    """MAIN jobs of [first, last]: a covered range count on ix_jobs_user_type_created"""
    return int(db.query(func.count(Job.id)).filter(
        Job.user_id == user_id, Job.job_type == "MAIN",
        Job.created_at >= rollup.day_start_utc(first),
        Job.created_at < rollup.day_start_utc(last + timedelta(days=1))).scalar() or 0)


def backfill_user(session_factory, user_id: str, *, now_fn: Callable[[], datetime] = rollup.utcnow,
                  lock_factory: Optional[Callable[[], Optional[rollup.Lock]]] = None,
                  start: Optional[date] = None, end: Optional[date] = None, restart: bool = False,
                  chunk_days: int = DEFAULT_CHUNK_DAYS, target_jobs: int = DEFAULT_TARGET_JOBS,
                  pause: float = 0.5, sleep: Callable[[float], None] = time.sleep,
                  statement_seconds: Optional[int] = rollup.STATEMENT_SECONDS, max_chunks: Optional[int] = None,
                  dry_run: bool = False, out: Callable[[str], None] = print) -> BackfillResult:
    """Backfill one user (see the module docstring). `max_chunks` stops early (tests, short runs)."""
    result = BackfillResult(user_id)
    began = time.monotonic()
    started_at = now_fn()
    repair = start is not None or end is not None
    with session_factory() as db:
        span = user_range(db, user_id, started_at)
        state = db.get(UserStatsState, user_id)
        if span is None:
            if not dry_run and not repair:
                rollup.save_user_state(db, user_id, now=started_at, window_start=rollup.local_today(started_at),
                                       computed_at=started_at)
                db.commit()
            result.skipped, result.completed = "no jobs", True
            return result
        first, today = span
        lo, hi = start or first, min(end or today, today)
        if not repair and not restart and state is not None:
            if state.backfill_completed_at is not None:
                result.skipped, result.completed = "already complete", True
                return result
            if state.backfill_cursor is not None:
                lo = max(lo, rollup._as_date(state.backfill_cursor) + timedelta(days=1))
        total = count_jobs(db, user_id, lo, hi) if lo <= hi else 0
        db.rollback()
    if dry_run:
        out(f"  {user_id}: days {lo} .. {hi} ({max(0, (hi - lo).days + 1)} days), {total} MAIN jobs")
        result.skipped = "dry run"
        return result

    day = lo
    size = max(1, min(chunk_days, rollup.MAX_RUN_DAYS))
    while day <= hi:
        if max_chunks is not None and result.chunks >= max_chunks:
            break
        last = min(hi, day + timedelta(days=size - 1))
        with session_factory() as db:
            n = count_jobs(db, user_id, day, last)
            # Shrink a chunk far above the target (a burst), grow one far below it
            while n > target_jobs and last > day:
                last = day + timedelta(days=max(0, (last - day).days // 2))
                n = count_jobs(db, user_id, day, last)
            db.rollback()
        lock = lock_factory() if lock_factory else None
        if lock is not None and not lock.acquire():
            out(f"  {user_id}: busy (the beat or a refresh holds the user), waiting 5 s")
            sleep(5)
            continue
        chunk_began = time.monotonic()
        try:
            r = rollup.recompute_days(session_factory, user_id, [day + timedelta(days=i)
                                                                 for i in range((last - day).days + 1)],
                                      lock=lock, statement_seconds=statement_seconds, now_fn=now_fn)
            if not repair:
                with session_factory() as db:
                    state = db.get(UserStatsState, user_id)
                    if state is None:
                        state = UserStatsState(user_id=user_id)
                        db.add(state)
                    state.backfill_cursor = last
                    db.commit()
        finally:
            if lock is not None:
                lock.release()
        result.chunks += 1
        result.days += r.days
        result.jobs += r.jobs
        result.rows += r.rows
        result.chunk_seconds.append(round(time.monotonic() - chunk_began, 3))
        out(f"  {user_id}: {day} .. {last}  jobs={r.jobs} rows={r.rows} {result.chunk_seconds[-1]:.2f}s")
        day = last + timedelta(days=1)
        if n < target_jobs // 4:
            size = min(rollup.MAX_RUN_DAYS, size * 2)
        elif n > target_jobs:
            size = max(1, size // 2)
        if day <= hi and pause:
            sleep(pause)

    if day > hi and not repair:
        with session_factory() as db:
            rollup.save_user_state(db, user_id, now=now_fn(), window_start=lo)
            state = db.get(UserStatsState, user_id)
            if state.backfill_completed_at is None:
                state.backfill_completed_at = now_fn()
            if state.computed_at is None or state.computed_at < started_at:
                state.computed_at = started_at
            db.commit()
        result.completed = True
    result.seconds = round(time.monotonic() - began, 3)
    return result


# --- --verify: the rollup against the live aggregation -------------------------------------

COMPARED = ("jobs", "by_status", "bytes", "bytes_known_jobs", "pages", "media_seconds", "media_seconds_known_jobs",
            "transcription_jobs", "live_seconds", "success_rate")


def compare_day(db, user_id: str, day: date) -> List[str]:
    """Differences between the rollup and the live aggregation of one local day (empty: equal)"""
    from shared import admin_user_stats, user_stats_read

    db.rollback()  # one fresh snapshot for both reads
    rolled = user_stats_read.read_stats(db, user_id, start=day, end=day)
    live = admin_user_stats.stats(db, user_id, start=day, end=day, tz=rollup.TZ_NAME)
    diffs = []
    for key in COMPARED:
        if rolled["totals"][key] != live["totals"][key]:
            diffs.append(f"totals.{key}: rollup {rolled['totals'][key]} live {live['totals'][key]}")
    for key in ("by_operation", "by_source_type", "by_service_tier", "by_project"):
        if rolled[key] != live[key]:
            diffs.append(f"{key} differs")
    for kind_r, kind_l in zip(rolled["by_kind"], live["by_kind"]):
        for key in ("jobs", "bytes", "pages", "by_status"):
            if kind_r[key] != kind_l[key]:
                diffs.append(f"by_kind.{kind_r['kind']}.{key} differs")
        for measure in ("total", "execution"):
            a, b = kind_r["duration"][measure], kind_l["duration"][measure]
            if a["n"] != b["n"] or a["avg_seconds"] != b["avg_seconds"]:
                diffs.append(f"by_kind.{kind_r['kind']}.duration.{measure} n/avg differs")
    for key in ("settled_usd", "in_flight_usd", "attempts", "in_flight", "succeeded", "failed", "failed_by_code"):
        if rolled["remote"][key] != live["remote"][key]:
            diffs.append(f"remote.{key}: rollup {rolled['remote'][key]} live {live['remote'][key]}")
    db.rollback()
    return diffs
