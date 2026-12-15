"""
Per-user statistics rollup: the aggregates GET /admin/users/{user_id}/stats reads,
computed ahead of time per user and local day (America/Sao_Paulo) so that opening
the page never scans the user's jobs.

Tables (shared/models.py): user_stats_daily (facts), user_stats_duration_daily
(duration histogram), user_stats_engine_daily (engine ledger), user_stats_days
(state per user/day) and user_stats_state (state per user).

Who writes, always holding the user's lock (Redis `user:{user_id}:stats:lock`), so
two delete+insert of the same user never interleave:
    workers.user_stats_tasks.rollup_dirty   the shared beat, every 30 min
    workers.user_stats_tasks.refresh_user   "Forçar atualização" on the admin page
    scripts/backfill_user_stats.py          the history, day by day, resumable

Which days a round recomputes (`plan_round`), never using jobs.updated_at (not
indexed, ORM-only, blind to deletes and to job_dispatches/live_sessions/engine_usage):
    window   today and yesterday (from the day before the user's last computed_at
             when the beat was down), for users with a MAIN job or a ledger row in it;
             a probe per user on ix_jobs_user_type_created, O(log n). After an outage
             longer than MAX_RUN_DAYS a round covers MAX_RUN_DAYS days from where the
             user stopped and computed_at moves only to the end of them (`Window`):
             the next rounds go on from there, no day is skipped
    open     days of the last OPEN_DAYS_WINDOW days with a pending/processing job
             or an attempt in flight, until they close (older open days: reconcile)
    marked   days with dirty_at: a closed job retried (shared/page_retry.py, the
             ledger requeue) or deleted (DELETE /jobs/{id}) marks the day of its
             created_at, in the transaction of the change (`mark_job_day`)
    reconcile once a day, marks the last N days and every open day (drift that no
             path above sees: manual SQL, a ledger amount adjusted after settling)

Each (user, run of days) is read in one short read-only transaction (three GROUP BY
queries on the indexes: jobs by ix_jobs_user_type_created, the ledger by user and
period or created_at) and written in another one on the rollup tables only: delete
then insert, idempotent. The read starts with the run's marks (dirty_at per day) and
the write clears a mark only when it still holds the value that read saw
(compare-and-clear): a mark committed after the read began, even one written
before it by a transaction still open then, survives for the next round, with no
time constant to tune. All timestamps come from Python (UTC), never NOW().

Local days: a run is consecutive days with one UTC offset (bucketed by
admin_user_stats.bucket_expr) or a single day whose offset changes (bucketed by a
literal); its UTC limits are the exact local midnights (ZoneInfo), so the days of
São Paulo before 2019 (DST) are exact too.

Durations go to fixed buckets (DURATION_BOUNDS) with count, sum, min and max per
bucket: the mean is exact; p50/p90 are read from the summed histogram of the
period, exact up to 10 s and within one bucket width above (see `percentile`).
"""

import logging
import math
import time
import uuid
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, func, literal, or_, true
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from shared import admin_user_stats as live
from shared.admin_users import _status
from shared.engines.budget import IN_FLIGHT
from shared.models import (EngineUsage, Job, JobStatus, User, UserStatsDay, UserStatsDaily, UserStatsDurationDaily,
                           UserStatsEngineDaily, UserStatsState)

logger = logging.getLogger(__name__)

TZ_NAME = "America/Sao_Paulo"
ZONE = ZoneInfo(TZ_NAME)
MAX_RUN_DAYS = 31
OPEN_DAYS_WINDOW = 30
STATEMENT_SECONDS = 120

# Duration buckets (seconds): 0..10 one by one, then ceil(2^(i/4)) for i = 14..80
# (12, 14, 16, 20, 23, 27, 32, 39, ... 1048576). Bucket b holds [B[b], B[b+1]); the
# last one is open (>= ~12.1 days); a negative duration (clock skew) goes to 0.
DURATION_BOUNDS: Tuple[int, ...] = tuple(range(0, 11)) + tuple(math.ceil(2 ** (i / 4)) for i in range(14, 81))
MEASURES = ("total", "execution")

LOCK_KEY = "user:{user_id}:stats:lock"
LOCK_MS = 600_000  # covers one run: three reads of at most STATEMENT_SECONDS each plus the write
ROUND_LOCK_KEY = "stats:rollup:lock"
ROUND_LOCK_MS = 1_200_000
# First user the last round deferred for lack of budget: the next round starts there
ROUND_CURSOR_KEY = "stats:rollup:cursor"
ROUND_CURSOR_SECONDS = 86_400

_UTC = timezone.utc


def utcnow() -> datetime:
    return datetime.utcnow()


# --- duration buckets ------------------------------------------------------------------


def duration_bucket(seconds) -> int:
    """Index of the bucket of a duration in seconds (negative -> 0)"""
    return max(0, bisect_right(DURATION_BOUNDS, seconds) - 1)


def bucket_case(seconds):
    """duration_bucket in SQL: a CASE over the bounds (portable: MariaDB, SQLite)"""
    whens = [(seconds < DURATION_BOUNDS[b + 1], b) for b in range(len(DURATION_BOUNDS) - 1)]
    return case(*whens, else_=len(DURATION_BOUNDS) - 1)


def percentile(buckets: Sequence[Tuple[int, int, float, float, float]], pct: int) -> Optional[float]:
    """
    Nearest-rank percentile from a histogram [(bucket, jobs, seconds_sum, min, max)]:
    the bucket that holds rank ceil(n * pct / 100), then a linear interpolation by
    the rank's position between the bucket's min and max. A bucket with one job
    answers its exact value, one whose min equals its max (every bucket up to 10 s,
    whole seconds) too. Otherwise the error is below the bucket's width.
    """
    rows = sorted((b for b in buckets if b[1]), key=lambda b: b[0])
    n = sum(b[1] for b in rows)
    if not n:
        return None
    rank = -(-n * pct // 100)  # ceil without floats
    seen = 0
    for _bucket, count, total, low, high in rows:
        if seen + count >= rank:
            k = rank - seen
            if count == 1:
                return float(total)
            return float(low) + (float(high) - float(low)) * (k - 1) / (count - 1)
        seen += count
    return float(rows[-1][4])


# --- local days ------------------------------------------------------------------------


def day_start_utc(day: date) -> datetime:
    """Naive UTC instant of local midnight of `day` (the first instant of a missing midnight)"""
    return datetime(day.year, day.month, day.day, tzinfo=ZONE).astimezone(_UTC).replace(tzinfo=None)


def local_day(instant: datetime) -> date:
    """Local day of a naive UTC instant"""
    return instant.replace(tzinfo=_UTC).astimezone(ZONE).date()


def local_today(now: Optional[datetime] = None) -> date:
    return local_day(now or utcnow())


def _offset_minutes(instant: datetime) -> int:
    return int(instant.replace(tzinfo=_UTC).astimezone(ZONE).utcoffset().total_seconds() // 60)


@dataclass(frozen=True)
class Run:
    """Consecutive local days read by one query each; offset None: one day bucketed by a literal"""
    first: date
    last: date
    start_utc: datetime
    end_utc: datetime
    offset_minutes: Optional[int]

    @property
    def days(self) -> List[date]:
        return [self.first + timedelta(days=i) for i in range((self.last - self.first).days + 1)]


def _uniform_offset(day: date) -> Optional[int]:
    start, end = day_start_utc(day), day_start_utc(day + timedelta(days=1))
    first, last = _offset_minutes(start), _offset_minutes(end - timedelta(microseconds=1))
    return first if end - start == timedelta(days=1) and first == last else None


def day_runs(days: Iterable[date], max_days: int = MAX_RUN_DAYS) -> List[Run]:
    """Runs of consecutive days with one offset, at most `max_days` long"""
    runs: List[Run] = []
    current: List[date] = []
    current_offset: Optional[int] = None

    def close():
        if current:
            runs.append(Run(current[0], current[-1], day_start_utc(current[0]),
                            day_start_utc(current[-1] + timedelta(days=1)), current_offset))

    for day in sorted(set(days)):
        offset = _uniform_offset(day)
        if (current and offset is not None and offset == current_offset and len(current) < max_days
                and day == current[-1] + timedelta(days=1)):
            current.append(day)
            continue
        close()
        current, current_offset = [day], offset
        if offset is None:
            close()
            current = []
    close()
    return runs


# --- reading one run -------------------------------------------------------------------


def _is_mysql(db: Session) -> bool:
    return db.get_bind().dialect.name in ("mysql", "mariadb")


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _bucket(dialect: str, column, run: Run):
    if run.offset_minutes is None:
        return literal(run.first.isoformat())
    return live.bucket_expr(dialect, column, run.offset_minutes)


@dataclass
class RunData:
    facts: Dict[tuple, Dict[str, float]] = field(default_factory=dict)
    durations: Dict[tuple, List[float]] = field(default_factory=dict)
    engines: Dict[tuple, List] = field(default_factory=dict)
    days: Dict[date, Dict[str, int]] = field(default_factory=dict)
    marks: Dict[date, datetime] = field(default_factory=dict)  # dirty_at seen by the read, per marked day
    jobs: int = 0


def _day_state(data: RunData, day: date) -> Dict[str, int]:
    return data.days.setdefault(day, {"jobs": 0, "open_jobs": 0, "open_attempts": 0})


def read_run(db: Session, user_id: str, run: Run) -> RunData:
    """
    The run's marks, then the three GROUP BY of the run (facts, durations, ledger),
    aggregated per rollup key. The marks are read first: a mark committed between
    them and the GROUP BY then makes write_run keep it (one extra recompute), never
    the other way round, whatever the isolation level.
    """
    dialect = db.get_bind().dialect.name
    data = RunData()
    for day, dirty_at in db.query(UserStatsDay.day, UserStatsDay.dirty_at).filter(
            UserStatsDay.user_id == user_id, UserStatsDay.day >= run.first, UserStatsDay.day <= run.last,
            UserStatsDay.dirty_at.isnot(None)):
        data.marks[_as_date(day)] = dirty_at
    period = {"start_utc": run.start_utc, "end_utc": run.end_utc}
    j = live._jobs_subquery(db, dialect, user_id, period, bucket=_bucket(dialect, Job.created_at, run))

    dims = (j.c.bucket, j.c.kind, j.c.status, j.c.source_type, j.c.tier, j.c.project_id, j.c.img_mode,
            j.c.ocr_task, j.c.has_generation, j.c.describe_images, j.c.ocr_images, j.c.live)
    for (bucket, kind, status, source, tier, project_id, img_mode, ocr_task, has_generation, describe, ocr,
         is_live, n, size, sized, pages, media, timed, live_secs) in db.query(
            *dims, func.count(j.c.id), func.sum(j.c.size), func.count(j.c.size), func.sum(j.c.pages),
            func.sum(j.c.media), func.count(j.c.media), func.sum(j.c.live_seconds)).group_by(*dims).all():
        day = _as_date(bucket)
        kind = kind if kind in live.KINDS else "document"
        op = live.classify_operation(kind, mode=img_mode, ocr_task=bool(ocr_task),
                                     has_generation=bool(has_generation), describe_images=describe,
                                     ocr_images=ocr, live=bool(is_live))
        api_status = _status(status)
        key = (day, kind, op, api_status, source or "unknown", tier or "standard", project_id or "")
        f = data.facts.setdefault(key, {"jobs": 0, "bytes": 0, "bytes_known_jobs": 0, "pages": 0,
                                        "media_seconds": Decimal(0), "media_known_jobs": 0,
                                        "live_seconds": Decimal(0)})
        n = int(n or 0)
        f["jobs"] += n
        f["bytes"] += int(size or 0)
        f["bytes_known_jobs"] += int(sized or 0)
        f["pages"] += int(pages or 0)
        f["media_seconds"] += Decimal(str(media or 0))
        f["media_known_jobs"] += int(timed or 0)
        f["live_seconds"] += Decimal(str(round(float(live_secs or 0), 3)))
        state = _day_state(data, day)
        state["jobs"] += n
        data.jobs += n
        if api_status in ("queued", "processing"):
            state["open_jobs"] += n

    for measure in MEASURES:
        start = j.c.started_at if measure == "execution" else j.c.created_at
        secs = live.seconds_between(dialect, start, j.c.completed_at)
        b = bucket_case(secs)
        timed = and_(j.c.status == JobStatus.COMPLETED, j.c.completed_at.isnot(None), start.isnot(None))
        for bucket, kind, dbucket, n, total, low, high in (
                db.query(j.c.bucket, j.c.kind, b, func.count(j.c.id), func.sum(secs), func.min(secs), func.max(secs))
                .filter(timed).group_by(j.c.bucket, j.c.kind, b).all()):
            kind = kind if kind in live.KINDS else "document"
            key = (_as_date(bucket), kind, measure, int(dbucket))
            d = data.durations.get(key)
            if d is None:
                data.durations[key] = [int(n), int(total or 0), int(low or 0), int(high or 0)]
            else:  # a kind outside KINDS folded into document
                d[0] += int(n)
                d[1] += int(total or 0)
                d[2] = min(d[2], int(low or 0))
                d[3] = max(d[3], int(high or 0))

    u = EngineUsage
    ubucket = _bucket(dialect, u.created_at, run)
    settled = case((u.status == "settled", func.coalesce(u.actual_usd, 0)), else_=0)
    in_flight = case((u.status.in_(IN_FLIGHT), func.coalesce(u.reserved_usd, 0)), else_=0)
    group = (ubucket, u.feature, u.service_tier, u.engine_id, u.status, u.outcome, u.error_code)
    for bucket, feature, tier, engine_id, status, outcome, error_code, n, usd, flight in (
            db.query(*group, func.count(u.id), func.sum(settled), func.sum(in_flight))
            .filter(u.user_id == user_id, u.kind == "job",
                    # period_start is the first day of the engine's budget period (about a
                    # month) and created_at the attempt: either index narrows the read
                    u.period_start >= run.start_utc.date() - live.PERIOD_START_SLACK,
                    u.period_start <= run.end_utc.date() + timedelta(days=1),
                    u.created_at >= run.start_utc, u.created_at < run.end_utc)
            .group_by(*group).all()):
        day = _as_date(bucket)
        code = (error_code or "UNKNOWN") if status == "settled" and outcome in live.FAILED_OUTCOMES else ""
        key = (day, feature, tier or "standard", engine_id, status, outcome or "", code)
        e = data.engines.setdefault(key, [0, Decimal(0), Decimal(0)])
        e[0] += int(n or 0)
        e[1] += Decimal(str(usd or 0))
        e[2] += Decimal(str(flight or 0))
        state = _day_state(data, day)
        if status in IN_FLIGHT:
            state["open_attempts"] += int(n or 0)
    return data


# --- writing one run -------------------------------------------------------------------


def _insert(db: Session):
    if _is_mysql(db):
        from sqlalchemy.dialects.mysql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert


def _upsert(db: Session, table, rows: List[dict], update: Callable[[object], dict]) -> None:
    """INSERT ... ON DUPLICATE KEY UPDATE (MySQL) / ON CONFLICT DO UPDATE (SQLite)"""
    if not rows:
        return
    insert = _insert(db)
    stmt = insert(table).values(rows)
    if _is_mysql(db):
        stmt = stmt.on_duplicate_key_update(**update(stmt.inserted))
    else:
        stmt = stmt.on_conflict_do_update(index_elements=[c.name for c in table.primary_key.columns],
                                          set_=update(stmt.excluded))
    db.execute(stmt)


def write_run(db: Session, user_id: str, run: Run, data: RunData, *, now: datetime) -> int:
    """
    Replace the rollup rows of (user, run days); returns the rows written. The caller
    commits. A day's mark is cleared (or its empty row dropped) only when dirty_at
    still equals what read_run saw (`data.marks`): any other value is a mark made by
    a change that read may have missed, kept for the next round. The UPDATE and
    DELETE below are locking reads, so a mark still uncommitted makes them wait for
    it and then see it.
    """
    first, last = run.first, run.last
    for model in (UserStatsDaily, UserStatsDurationDaily, UserStatsEngineDaily):
        db.query(model).filter(model.user_id == user_id, model.day >= first, model.day <= last).delete(
            synchronize_session=False)
    facts = [{"user_id": user_id, "day": k[0], "kind": k[1], "operation": k[2], "status": k[3],
              "source_type": k[4][:50], "service_tier": k[5][:16], "project_id": k[6], **v}
             for k, v in data.facts.items()]
    durations = [{"user_id": user_id, "day": k[0], "kind": k[1], "measure": k[2], "bucket": k[3], "jobs": v[0],
                  "seconds_sum": v[1], "seconds_min": v[2], "seconds_max": v[3]} for k, v in data.durations.items()]
    engines = [{"user_id": user_id, "day": k[0], "feature": k[1], "service_tier": k[2], "engine_id": k[3],
                "status": k[4], "outcome": k[5], "error_code": k[6][:32], "attempts": v[0], "settled_usd": v[1],
                "in_flight_usd": v[2]} for k, v in data.engines.items()]
    for model, rows in ((UserStatsDaily, facts), (UserStatsDurationDaily, durations), (UserStatsEngineDaily, engines)):
        if rows:
            db.execute(model.__table__.insert(), rows)

    days_table = UserStatsDay.__table__
    engine_days = {k[0] for k in data.engines}
    keep = [{"user_id": user_id, "day": d, "jobs": s["jobs"], "open_jobs": s["open_jobs"],
             "open_attempts": s["open_attempts"], "dirty_at": None, "computed_at": now}
            for d, s in sorted(data.days.items()) if s["jobs"] or d in engine_days]
    # An existing row keeps its dirty_at here (a new row starts unmarked); the marks
    # this read covered are cleared just below
    _upsert(db, days_table, keep, lambda new: {
        "jobs": new.jobs, "open_jobs": new.open_jobs, "open_attempts": new.open_attempts,
        "computed_at": new.computed_at,
    })
    kept = {r["day"] for r in keep}
    seen = [(d, at) for d, at in sorted(data.marks.items()) if d in kept]
    if seen:
        db.query(UserStatsDay).filter(
            UserStatsDay.user_id == user_id,
            or_(*[and_(UserStatsDay.day == d, UserStatsDay.dirty_at == at) for d, at in seen]),
        ).update({UserStatsDay.dirty_at: None}, synchronize_session=False)
    # Days left with nothing (every job deleted) drop their row, unless marked since the read
    empty = [d for d in run.days if d not in kept]
    if empty:
        unmarked = [d for d in empty if d not in data.marks]
        conditions = [and_(UserStatsDay.day == d, or_(UserStatsDay.dirty_at.is_(None), UserStatsDay.dirty_at == at))
                      for d, at in sorted(data.marks.items()) if d in empty]
        if unmarked:
            conditions.append(and_(UserStatsDay.day.in_(unmarked), UserStatsDay.dirty_at.is_(None)))
        db.query(UserStatsDay).filter(UserStatsDay.user_id == user_id, or_(*conditions)).delete(
            synchronize_session=False)
    return len(facts) + len(durations) + len(engines)


# --- locks -----------------------------------------------------------------------------


class Lock:
    """A Redis lock by token: SET NX PX, renewed with PEXPIRE, released only by its holder"""

    def __init__(self, redis, key: str, ttl_ms: int):
        self.redis, self.key, self.ttl_ms = redis, key, ttl_ms
        self.token = uuid.uuid4().hex
        self.held = False

    def acquire(self) -> bool:
        self.held = bool(self.redis.set(self.key, self.token, nx=True, px=self.ttl_ms))
        return self.held

    def _mine(self) -> bool:
        held = self.redis.get(self.key)
        return held is not None and (held.decode() if isinstance(held, bytes) else held) == self.token

    def renew(self) -> bool:
        """Extend the lock; False when it was lost (expired and taken by someone else)"""
        if not self.held:
            return False
        if self._mine():
            self.redis.pexpire(self.key, self.ttl_ms)
            return True
        if self.redis.set(self.key, self.token, nx=True, px=self.ttl_ms):
            return True  # expired, nobody took it: take it back
        self.held = False
        return False

    def release(self) -> None:
        if self.held and self._mine():
            self.redis.delete(self.key)
        self.held = False


class LockLost(RuntimeError):
    """The user's lock expired and another writer took it: stop writing this user"""


def user_lock(redis, user_id: str) -> Lock:
    return Lock(redis, LOCK_KEY.format(user_id=user_id), LOCK_MS)


# --- one user --------------------------------------------------------------------------


@dataclass
class UserResult:
    user_id: str
    days: int = 0
    rows: int = 0
    jobs: int = 0
    first_read_started: Optional[datetime] = None


def _set_statement_limit(db: Session, seconds: Optional[int]) -> None:
    """MariaDB: bound each statement of this session (0/None: back to the server default)"""
    sql = (f"SET SESSION max_statement_time = {int(seconds)}" if seconds
           else "SET SESSION max_statement_time = DEFAULT")
    db.connection().exec_driver_sql(sql)


def recompute_days(session_factory, user_id: str, days: Iterable[date], *, lock: Optional[Lock] = None,
                   statement_seconds: Optional[int] = STATEMENT_SECONDS,
                   now_fn: Callable[[], datetime] = utcnow) -> UserResult:
    """
    Recompute the rollup of `days` of one user, one run at a time: a read-only
    transaction, then a short write transaction on the rollup tables. The caller
    holds the user's lock; it is renewed before each run (LockLost if it was taken).
    """
    out = UserResult(user_id)
    for run in day_runs(days):
        if lock is not None and not lock.renew():
            raise LockLost(user_id)
        with session_factory() as db:
            limited = bool(statement_seconds) and _is_mysql(db)
            try:
                if limited:
                    _set_statement_limit(db, statement_seconds)
                read_started = now_fn()
                data = read_run(db, user_id, run)
            finally:
                if limited:
                    try:  # never hand a pooled connection back with the limit on
                        _set_statement_limit(db, None)
                    except Exception:
                        db.invalidate()
                db.rollback()  # ends the snapshot; nothing was written
        if lock is not None and not lock.renew():
            raise LockLost(user_id)
        with session_factory() as db:
            out.rows += write_run(db, user_id, run, data, now=now_fn())
            db.commit()
        out.days += len(run.days)
        out.jobs += data.jobs
        if out.first_read_started is None:
            out.first_read_started = read_started
    return out


def has_main_since(db: Session, user_id: str, since: datetime) -> bool:
    """O(log n) on ix_jobs_user_type_created"""
    return db.query(Job.id).filter(Job.user_id == user_id, Job.job_type == "MAIN",
                                   Job.created_at >= since).limit(1).first() is not None


def has_main_before(db: Session, user_id: str, before: datetime) -> bool:
    return db.query(Job.id).filter(Job.user_id == user_id, Job.job_type == "MAIN",
                                   Job.created_at < before).limit(1).first() is not None


def _ledger(db: Session, user_id: str):
    return db.query(EngineUsage.id).filter(EngineUsage.user_id == user_id, EngineUsage.kind == "job")


def has_history_before(db: Session, user_id: str, before: datetime) -> bool:
    """
    A MAIN job or a job ledger row created before `before` (the rollup buckets both by
    created_at): the user's jobs may be deleted while their attempts stay. Only asked
    for users without a state row, so the ledger probe on ix_usage_user_period is rare.
    """
    return (has_main_before(db, user_id, before)
            or _ledger(db, user_id).filter(EngineUsage.created_at < before).limit(1).first() is not None)


def has_activity_since(db: Session, user_id: str, since: datetime) -> bool:
    return (has_main_since(db, user_id, since)
            or _ledger(db, user_id).filter(EngineUsage.created_at >= since).limit(1).first() is not None)


def first_last(db: Session, user_id: str) -> Tuple[Optional[datetime], Optional[datetime]]:
    """MIN/MAX(created_at) of the user's MAIN jobs: two index dives on ix_jobs_user_type_created"""
    first, last = db.query(func.min(Job.created_at), func.max(Job.created_at)).filter(
        Job.user_id == user_id, Job.job_type == "MAIN").one()
    return live._as_datetime(first), live._as_datetime(last)


def save_user_state(db: Session, user_id: str, *, now: datetime, window_start: Optional[date] = None,
                    computed_at: Optional[datetime] = None) -> None:
    """
    first/last activity of the user; a user without a state row whose jobs all fall
    in the window (nothing older to backfill) starts with its history complete.
    `computed_at` only moves forward. The caller commits.
    """
    first, last = first_last(db, user_id)
    state = db.get(UserStatsState, user_id)
    if state is None:
        complete = window_start is not None and not has_history_before(db, user_id, day_start_utc(window_start))
        state = UserStatsState(user_id=user_id, backfill_completed_at=now if complete else None)
        db.add(state)
    state.first_job_at, state.last_job_at = first, last
    if computed_at is not None and state.backfill_completed_at is not None and (
            state.computed_at is None or state.computed_at < computed_at):
        state.computed_at = computed_at


# --- which days changed ----------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    """
    The days of one user a round or a refresh covers: yesterday, or from the day before
    the last computed instant when the beat was down, up to today, at most MAX_RUN_DAYS
    days. A window cut short of today (a long outage) is a slice of the backlog: then
    computed_at moves only to `watermark`, the local midnight after its last day (every
    job created before it was read later than it), and the next window starts there.
    """
    start: date
    end: date
    today: date

    @property
    def cut(self) -> bool:
        return self.end < self.today

    @property
    def watermark(self) -> datetime:
        return day_start_utc(self.end + timedelta(days=1))

    def days(self) -> Set[date]:
        return {self.start + timedelta(days=i) for i in range((self.end - self.start).days + 1)}


def window_for(state_computed_at: Optional[datetime], today: date) -> Window:
    start = today - timedelta(days=1)
    if state_computed_at is not None:
        start = min(start, local_day(state_computed_at) - timedelta(days=1))
    return Window(start, min(today, start + timedelta(days=MAX_RUN_DAYS - 1)), today)


def user_days(db: Session, user_id: str, *, now: datetime,
              include_old_open: bool = False) -> Tuple[Set[date], date, Optional[datetime]]:
    """
    The days of one user that may have changed (the forced refresh), the user's window
    start and, when the window is a slice of a longer backlog, the computed_at it earns
    (None: valid up to the first read)
    """
    today = local_today(now)
    state = db.get(UserStatsState, user_id)
    window = window_for(state.computed_at if state else None, today)
    start, watermark = window.start, None
    if window.cut and has_activity_since(db, user_id, day_start_utc(window.start)):
        days, watermark = window.days(), window.watermark
    elif window.cut:  # nothing created since the user stopped: the backlog is empty
        days = {today - timedelta(days=1), today}
    else:
        days = window.days()
    q = db.query(UserStatsDay.day).filter(UserStatsDay.user_id == user_id, or_(
        UserStatsDay.dirty_at.isnot(None),
        and_(or_(UserStatsDay.open_jobs > 0, UserStatsDay.open_attempts > 0),
             true() if include_old_open else UserStatsDay.day >= today - timedelta(days=OPEN_DAYS_WINDOW))))
    days |= {_as_date(d) for (d,) in q.all()}
    return days, start, watermark


@dataclass
class Plan:
    """What a round recomputes: [(user_id, days)] in order, each user's window start and
    the computed_at of the users whose window is a slice of a longer backlog"""
    users: List[Tuple[str, List[date]]]
    starts: Dict[str, date]
    watermarks: Dict[str, datetime]


def plan_round(db: Session, now: datetime, cursor: Optional[str] = None) -> Plan:
    """
    The users to recompute this round: marked days first, then from `cursor` (the first
    user the last round deferred) on, wrapping around, so a budget smaller than the work
    never leaves the same users behind round after round. Users are the rows of `users`
    (a deleted user's rows stay as they are: the endpoint answers 404 for it).
    """
    today = local_today(now)
    states = {uid: computed for uid, computed in db.query(UserStatsState.user_id, UserStatsState.computed_at)}
    users = [uid for (uid,) in db.query(User.id).order_by(User.id)]
    plan: Dict[str, Set[date]] = {}
    windows: Dict[str, Window] = {}
    active: Set[str] = set()
    marked: Set[str] = set()

    for uid in users:
        window = windows[uid] = window_for(states.get(uid), today)
        if has_main_since(db, uid, day_start_utc(window.start)):
            active.add(uid)
    # One ledger scan over at most the last MAX_RUN_DAYS days; a user stopped longer ago (an
    # outage, a user that fails every round) gets its own probe instead of dragging it back
    scan_from = max(min((w.start for w in windows.values()), default=today), today - timedelta(days=MAX_RUN_DAYS))
    for (uid,) in db.query(EngineUsage.user_id).filter(
            EngineUsage.created_at >= day_start_utc(scan_from), EngineUsage.kind == "job",
            EngineUsage.user_id.isnot(None)).distinct():
        if uid in windows and windows[uid].start >= scan_from:
            active.add(uid)
    for uid, window in windows.items():
        if uid not in active and window.start < scan_from and has_activity_since(db, uid, day_start_utc(window.start)):
            active.add(uid)
    watermarks: Dict[str, datetime] = {}
    for uid in active:
        plan.setdefault(uid, set()).update(windows[uid].days())
        if windows[uid].cut:
            watermarks[uid] = windows[uid].watermark
    starts = {uid: w.start for uid, w in windows.items()}
    for uid, day in db.query(UserStatsDay.user_id, UserStatsDay.day).filter(
            or_(UserStatsDay.open_jobs > 0, UserStatsDay.open_attempts > 0),
            UserStatsDay.day >= today - timedelta(days=OPEN_DAYS_WINDOW)):
        if uid in windows:
            plan.setdefault(uid, set()).add(_as_date(day))
    for uid, day in db.query(UserStatsDay.user_id, UserStatsDay.day).filter(UserStatsDay.dirty_at.isnot(None)):
        if uid in windows:
            plan.setdefault(uid, set()).add(_as_date(day))
            marked.add(uid)
    ordered = sorted(plan, key=lambda u: (u not in marked, cursor is not None and u < cursor, u))
    return Plan([(uid, sorted(plan[uid])) for uid in ordered], starts, watermarks)


# --- the beat round --------------------------------------------------------------------


@dataclass
class RoundResult:
    ran: bool = False
    users: int = 0
    user_days: int = 0
    rows: int = 0
    skipped: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)
    deferred: int = 0
    seconds: float = 0.0
    reason: str = ""


def run_round(session_factory, redis, *, budget_seconds: float = 600, now_fn: Callable[[], datetime] = utcnow,
              clock: Callable[[], float] = time.monotonic,
              statement_seconds: Optional[int] = STATEMENT_SECONDS) -> RoundResult:
    """One beat round (workers.user_stats_tasks.rollup_dirty); see the module docstring"""
    out = RoundResult()
    round_lock = Lock(redis, ROUND_LOCK_KEY, ROUND_LOCK_MS)
    try:
        if not round_lock.acquire():
            out.reason = "busy"
            return out
    except Exception as e:  # without Redis there is no lock: never run unserialized
        out.reason = f"redis: {type(e).__name__}"
        return out
    started = clock()
    run_started = now_fn()
    try:
        cursor = _read_cursor(redis)
        with session_factory() as db:
            planned = plan_round(db, run_started, cursor)
            db.commit()
        plan, starts = planned.users, planned.starts
        out.ran = True
        next_cursor = None
        for index, (user_id, days) in enumerate(plan):
            if clock() - started >= budget_seconds:
                out.deferred = len(plan) - index
                out.skipped.extend(uid for uid, _ in plan[index:])
                next_cursor = user_id
                break
            round_lock.renew()
            lock = user_lock(redis, user_id)
            if not lock.acquire():
                out.skipped.append(user_id)  # a refresh or the backfill is on it
                continue
            try:
                result = recompute_days(session_factory, user_id, days, lock=lock,
                                        statement_seconds=statement_seconds, now_fn=now_fn)
                with session_factory() as db:
                    # A slice of a longer backlog: valid only up to the end of its days
                    save_user_state(db, user_id, now=now_fn(), window_start=starts.get(user_id),
                                    computed_at=planned.watermarks.get(user_id))
                    db.commit()
                out.users += 1
                out.user_days += result.days
                out.rows += result.rows
            except Exception as e:
                out.failed.append(user_id)
                logger.warning(f"[USER_STATS] user {user_id} failed: {type(e).__name__}: {e}")
            finally:
                try:
                    lock.release()
                except Exception:
                    pass
        # Everyone not skipped or failed is complete up to the start of the round: a
        # user without a changed day did not change
        with session_factory() as db:
            _close_round(db, run_started, set(out.skipped) | set(out.failed) | set(planned.watermarks), starts)
            db.commit()
        _write_cursor(redis, next_cursor)
    finally:
        out.seconds = round(clock() - started, 3)
        try:
            round_lock.release()
        except Exception:
            pass
    return out


def _read_cursor(redis) -> Optional[str]:
    try:
        value = redis.get(ROUND_CURSOR_KEY)
    except Exception:
        return None  # lost: the round starts from the first user again
    return value.decode() if isinstance(value, bytes) else value


def _write_cursor(redis, user_id: Optional[str]) -> None:
    try:
        if user_id is None:
            redis.delete(ROUND_CURSOR_KEY)
        else:
            redis.set(ROUND_CURSOR_KEY, user_id, ex=ROUND_CURSOR_SECONDS)
    except Exception as e:
        logger.warning(f"[USER_STATS] could not save the round cursor: {type(e).__name__}")


def _close_round(db: Session, run_started: datetime, excluded: Set[str], starts: Dict[str, date]) -> None:
    known = {uid for (uid,) in db.query(UserStatsState.user_id)}
    for uid, start in starts.items():
        if uid not in known and uid not in excluded:
            # A user never computed: complete at once when nothing predates the window
            # (a user created after the backfill), otherwise left to the backfill
            if not has_history_before(db, uid, day_start_utc(start)):
                first, last = first_last(db, uid)
                db.add(UserStatsState(user_id=uid, first_job_at=first, last_job_at=last, computed_at=run_started,
                                      backfill_completed_at=run_started))
    q = db.query(UserStatsState).filter(
        UserStatsState.backfill_completed_at.isnot(None),
        or_(UserStatsState.computed_at.is_(None), UserStatsState.computed_at < run_started))
    if excluded:
        q = q.filter(UserStatsState.user_id.notin_(sorted(excluded)))
    q.update({UserStatsState.computed_at: run_started}, synchronize_session=False)


def refresh_user(session_factory, redis, user_id: str, *, now_fn: Callable[[], datetime] = utcnow,
                 statement_seconds: Optional[int] = STATEMENT_SECONDS) -> Optional[UserResult]:
    """
    The forced refresh of one user: its window, open and marked days (never the whole
    history: that is the backfill's job). None when another writer holds the user.
    """
    lock = user_lock(redis, user_id)
    if not lock.acquire():
        return None
    try:
        started = now_fn()
        with session_factory() as db:
            # Open days older than OPEN_DAYS_WINDOW wait for the daily reconcile, as in the round:
            # stuck jobs spread over a long history would turn a click into a full rebuild
            days, start, watermark = user_days(db, user_id, now=started)
            db.commit()
        result = recompute_days(session_factory, user_id, days, lock=lock, statement_seconds=statement_seconds,
                                now_fn=now_fn)
        with session_factory() as db:
            # Days not recomputed did not change: everything is valid as of the first read
            # (only up to the end of the slice when the backlog is longer than one window)
            save_user_state(db, user_id, now=now_fn(), window_start=start,
                            computed_at=watermark or result.first_read_started or started)
            db.commit()
        return result
    finally:
        lock.release()


def mark_reconcile(db: Session, *, now: datetime, days: int) -> int:
    """Daily: mark the last `days` local days and every open day for the next round. The caller commits."""
    since = local_today(now) - timedelta(days=days - 1)
    return db.query(UserStatsDay).filter(or_(
        UserStatsDay.day >= since, UserStatsDay.open_jobs > 0, UserStatsDay.open_attempts > 0,
    )).update({UserStatsDay.dirty_at: now}, synchronize_session=False)


# --- marks from the write paths --------------------------------------------------------


def mark_job_day(db: Session, user_id: Optional[str], created_at: Optional[datetime],
                 now: Optional[datetime] = None) -> None:
    """
    Mark the local day of a job's created_at for the next round, in the caller's
    transaction: a closed job that reopens or is deleted changes a day that no window
    covers (today and yesterday need no mark). Inside a savepoint: a failure never
    breaks the caller's change (table missing before the migration; on MariaDB 11.6+
    with innodb_snapshot_isolation, error 1020 when a round rewrote that very row
    since the caller's snapshot began: the daily reconcile then covers the last days).
    """
    if not user_id or created_at is None:
        return
    now = now or utcnow()
    days = [local_day(created_at)]
    try:
        with db.begin_nested():
            _upsert(db, UserStatsDay.__table__,
                    [{"user_id": user_id, "day": d, "jobs": 0, "open_jobs": 0, "open_attempts": 0, "dirty_at": now,
                      "computed_at": None} for d in days],
                    lambda new: {"dirty_at": new.dirty_at})
    except (OperationalError, ProgrammingError) as e:
        logger.warning(f"[USER_STATS] could not mark user {user_id}: {type(e).__name__}")
    except Exception as e:  # the stats never break a retry or a delete
        logger.warning(f"[USER_STATS] could not mark user {user_id}: {type(e).__name__}: {e}")


def table_missing(exc: BaseException) -> bool:
    """MariaDB 1146 / SQLite 'no such table'"""
    orig = getattr(exc, "orig", None)
    code = orig.args[0] if orig is not None and getattr(orig, "args", None) else None
    return code == 1146 or "no such table" in str(exc).lower()
