"""
Execution statistics of the ledger (engine_usage, kind=job) for the admin
"Execuções" page: per engine, or per worker/container, over a period.

Who ran an attempt:
    remote (Modal)  container_id = the container (`ta-...`), filled at settle
    local           container_id = the Celery node (`ingestify-audio@<hostname>`),
                    filled at claim; rows settled before that change only have
                    `holder` = `<hostname>:<pid>`, so their hostname is used

Durations (all from the ledger, never recomputed):
    measured_seconds   local: claim -> settle of the worker (file, model, outputs);
                       remote: spawn -> result on worker-remote's clock (cold start,
                       transfer and queueing at the provider included)
    reported_seconds   remote only: the execution the container reported
    speed              media seconds / measured seconds (wall clock of the attempt)
    exec_speed         media seconds / (reported_seconds, else measured_seconds)

Media seconds come from units.media_seconds, else from the backlog row of the
subject (job_dispatches.media_seconds), as shared.engines.speed does.

Everything is aggregated in SQL with a fixed number of queries (three), whatever
the number of engines or workers; the period filter uses ix_usage_created_feature.
Only routed work is in the ledger: today's direct path (no route) is not counted.
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, case, func, null, or_, true, tuple_
from sqlalchemy.orm import Session

from shared.models import Engine, EngineUsage, JobDispatch

PERIODS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
GROUP_BY = ("engine", "worker")
OPEN = ("reserved", "spawning", "running")
FAILED = ("failed", "lost")
DEFAULT_JOB_ATTEMPTS = 100  # one page of a job's attempts
MAX_JOB_ATTEMPTS = 200
MAX_GROUPS = 200  # rows of one answer: the groups with the most attempts; `truncated` says more exist


def _worker_key():
    """The worker/container label of a row, in SQL (see the module docstring)"""
    host = func.nullif(func.substr(EngineUsage.holder, 1, func.instr(EngineUsage.holder, ":") - 1), "")
    return func.coalesce(EngineUsage.container_id, case((Engine.adapter_type == "local", host), else_=None))


def worker_of(usage: EngineUsage, adapter_type: Optional[str]) -> Optional[str]:
    """The same label as _worker_key, for one row already loaded"""
    if usage.container_id:
        return usage.container_id
    if adapter_type == "local" and usage.holder and ":" in usage.holder:
        return usage.holder.split(":", 1)[0] or None
    return None


def _media():
    return func.coalesce(EngineUsage.units["media_seconds"].as_float(), JobDispatch.media_seconds)


def _rows(db: Session, *, feature: Optional[str], since: datetime, by_worker: bool):
    """
    One row per attempt of the period, with its group (engine, worker) and the
    values the aggregates read. Grouping and windowing over this subquery's plain
    columns keeps every GROUP BY / PARTITION BY free of expressions.
    """
    media = _media()
    ok = and_(EngineUsage.status == "settled", EngineUsage.outcome == "succeeded")
    query = (db.query(
                Engine.id.label("engine_id"), Engine.slug.label("slug"), Engine.display_name.label("name"),
                Engine.adapter_type.label("adapter"),
                # '' rather than NULL: a group key that compares equal (IN, joins) in every query
                (func.coalesce(_worker_key(), "") if by_worker else null()).label("worker"),
                EngineUsage.id.label("id"), EngineUsage.status.label("status"),
                EngineUsage.outcome.label("outcome"), EngineUsage.error_code.label("error_code"),
                case((ok, 1), else_=0).label("ok"),
                EngineUsage.measured_seconds.label("measured"), EngineUsage.reported_seconds.label("reported"),
                EngineUsage.cold_start_seconds.label("cold"), media.label("media"),
                EngineUsage.actual_usd.label("usd"), EngineUsage.created_at.label("created_at"))
             .select_from(EngineUsage)
             .join(Engine, Engine.id == EngineUsage.engine_id)
             .outerjoin(JobDispatch, and_(JobDispatch.subject_type == EngineUsage.subject_type,
                                          JobDispatch.subject_id == EngineUsage.subject_id))
             .filter(EngineUsage.created_at >= since, EngineUsage.kind == "job"))
    if feature:
        query = query.filter(EngineUsage.feature == feature)
    return query.subquery("attempts")


def _num(value) -> Optional[float]:
    return float(value) if value is not None else None


def _round(value, digits: int = 3) -> Optional[float]:
    return round(float(value), digits) if value is not None else None


def _ratio(numerator, denominator) -> Optional[float]:
    if numerator is None or not denominator:
        return None
    return round(float(numerator) / float(denominator), 2)


def _nearest_rank(rn, n, pct: int):
    """True for the row at rank ceil(n * pct / 100), in integer arithmetic (SQL or Python)"""
    return and_(rn * 100 >= n * pct, (rn - 1) * 100 < n * pct)


def stats(db: Session, *, period: str = "24h", feature: Optional[str] = None, group_by: str = "engine",
          now: Optional[datetime] = None) -> Dict[str, Any]:
    if period not in PERIODS:
        raise ValueError(f"period must be one of {', '.join(PERIODS)}")
    if group_by not in GROUP_BY:
        raise ValueError(f"group_by must be one of {', '.join(GROUP_BY)}")
    now = now or datetime.utcnow()
    since = now - PERIODS[period]
    by_worker = group_by == "worker"
    a = _rows(db, feature=feature, since=since, by_worker=by_worker)

    ok = a.c.ok == 1
    settled = a.c.status == "settled"
    executed = func.coalesce(a.c.reported, a.c.measured)
    timed = and_(ok, a.c.media.isnot(None), a.c.measured.isnot(None))
    timed_exec = and_(ok, a.c.media.isnot(None), executed.isnot(None))
    group = [a.c.engine_id, a.c.slug, a.c.name, a.c.adapter] + ([a.c.worker] if by_worker else [])
    key_of = (lambda engine_id, label: (engine_id, label if by_worker else None))

    def count(condition):
        return func.sum(case((condition, 1), else_=0))

    def when(condition, value):
        return case((condition, value), else_=None)

    # 1: counts, averages and sums per group
    rows = db.query(
        *group,
        count(settled), count(ok), count(and_(settled, a.c.outcome.in_(FAILED))),
        count(and_(settled, a.c.outcome == "cancelled")), count(a.c.status.in_(OPEN)),
        count(a.c.status == "released"),
        func.avg(when(ok, a.c.measured)), func.avg(when(ok, a.c.reported)), func.avg(when(ok, a.c.cold)),
        func.sum(when(ok, a.c.media)),
        func.sum(when(timed, a.c.media)), func.sum(when(timed, a.c.measured)),
        func.sum(when(timed_exec, a.c.media)), func.sum(when(timed_exec, executed)),
        func.sum(when(settled, a.c.usd)), func.max(a.c.created_at),
    ).group_by(*group).order_by(func.count(a.c.id).desc(), a.c.engine_id).limit(MAX_GROUPS + 1).all()
    # A Modal container lives minutes: per worker, a long period has thousands of them
    truncated = len(rows) > MAX_GROUPS
    rows = rows[:MAX_GROUPS]

    error_group = [a.c.engine_id] + ([a.c.worker] if by_worker else [])
    kept = true()
    if truncated:
        kept = (tuple_(a.c.engine_id, a.c.worker).in_([(r[0], r[4]) for r in rows]) if by_worker
                else a.c.engine_id.in_([r[0] for r in rows]))

    # 2: failures per error code
    errors: Dict[Tuple, Dict[str, int]] = {}
    for row in (db.query(*error_group, a.c.error_code, func.count(a.c.id))
                .filter(settled, a.c.outcome.in_(FAILED), kept).group_by(*error_group, a.c.error_code).all()):
        engine_id, label = row[0], (row[1] if by_worker else None)
        code, n = row[-2], row[-1]
        errors.setdefault(key_of(engine_id, label), {})[code or "UNKNOWN"] = int(n)

    # 3: p50 / p95 of measured_seconds by nearest rank: window functions (MariaDB, MySQL 8, SQLite)
    ranked = (db.query(
        a.c.engine_id, a.c.worker, a.c.measured,
        func.row_number().over(partition_by=error_group, order_by=(a.c.measured, a.c.id)).label("rn"),
        func.count(a.c.id).over(partition_by=error_group).label("n"),
    ).filter(ok, a.c.measured.isnot(None), kept).subquery("ranked"))
    percentiles: Dict[Tuple, Dict[str, float]] = {}
    for engine_id, label, seconds, rn, n in db.query(
            ranked.c.engine_id, ranked.c.worker, ranked.c.measured, ranked.c.rn, ranked.c.n).filter(
            or_(_nearest_rank(ranked.c.rn, ranked.c.n, 50), _nearest_rank(ranked.c.rn, ranked.c.n, 95))).all():
        slot = percentiles.setdefault(key_of(engine_id, label), {})
        for pct in (50, 95):
            if rn * 100 >= n * pct and (rn - 1) * 100 < n * pct:
                slot[f"p{pct}"] = _round(seconds)

    out: List[Dict[str, Any]] = []
    for row in rows:
        engine_id, slug, name, adapter = row[:4]
        label = row[4] if by_worker else None
        (attempts, succeeded, failed, cancelled, in_flight, released, avg_measured, avg_reported, avg_cold,
         media_total, media_timed, measured_timed, media_exec, exec_total, usd, last_at) = row[len(group):]
        key = key_of(engine_id, label)
        out.append({
            "engine": slug,
            "engine_name": name,
            "adapter_type": adapter,
            "worker": label or None,
            "attempts": int(attempts or 0),
            "succeeded": int(succeeded or 0),
            "failed": int(failed or 0),
            "cancelled": int(cancelled or 0),
            "in_flight": int(in_flight or 0),
            "released": int(released or 0),
            "failed_by_code": dict(sorted(errors.get(key, {}).items(), key=lambda kv: (-kv[1], kv[0]))),
            "avg_measured_seconds": _round(avg_measured),
            "p50_measured_seconds": percentiles.get(key, {}).get("p50"),
            "p95_measured_seconds": percentiles.get(key, {}).get("p95"),
            "avg_reported_seconds": _round(avg_reported),
            "avg_cold_start_seconds": _round(avg_cold),
            "media_seconds": _round(media_total, 1),
            "speed": _ratio(media_timed, measured_timed),
            "exec_speed": _ratio(media_exec, exec_total),
            "actual_usd": f"{float(usd or 0):.6f}",
            "last_attempt_at": _iso(_as_datetime(last_at)),
        })
    out.sort(key=lambda r: (r["adapter_type"] != "local", r["engine"], r["worker"] or ""))
    return {"period": period, "since": since.isoformat(), "until": now.isoformat(), "feature": feature,
            "group_by": group_by, "rows": out, "truncated": truncated, "max_groups": MAX_GROUPS}


def _as_datetime(value):
    """MAX() over a subquery column comes back as text on SQLite"""
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return value



def job_attempts(db: Session, job_id: str, *, limit: int = DEFAULT_JOB_ATTEMPTS,
                 cursor: Optional[int] = None) -> Dict[str, Any]:
    """
    The attempts of one job, oldest first (by usage id), one page at a time: the job's
    own rows and its pages' (job_id is the parent), or, given a page job id, that
    page's rows. `cursor` is the `next_cursor` of the previous page; `total` counts
    every attempt of the job, so a caller can say "N of M". Three queries at most.
    """
    limit = min(max(int(limit), 1), MAX_JOB_ATTEMPTS)
    columns = (EngineUsage, Engine.slug, Engine.adapter_type, JobDispatch.media_seconds)
    own = and_(EngineUsage.kind == "job", EngineUsage.job_id == job_id)
    total = db.query(func.count(EngineUsage.id)).filter(own).scalar() or 0
    if not total:
        own = and_(EngineUsage.kind == "job", EngineUsage.subject_type == "page", EngineUsage.subject_id == job_id)
        total = db.query(func.count(EngineUsage.id)).filter(own).scalar() or 0
    rows = []
    if total:
        query = (db.query(*columns).select_from(EngineUsage).join(Engine, Engine.id == EngineUsage.engine_id)
                 .outerjoin(JobDispatch, and_(JobDispatch.subject_type == EngineUsage.subject_type,
                                              JobDispatch.subject_id == EngineUsage.subject_id))
                 .filter(own))
        if cursor is not None:
            query = query.filter(EngineUsage.id > cursor)
        rows = query.order_by(EngineUsage.id).limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    return {
        "attempts": [_attempt_view(u, slug, adapter, media) for u, slug, adapter, media in rows],
        "total": int(total),
        "has_more": has_more,
        "next_cursor": rows[-1][0].id if has_more else None,
    }




def _iso(value) -> Optional[str]:
    return value.isoformat() if value else None


def _attempt_view(u: EngineUsage, slug: str, adapter: str, dispatch_media) -> Dict[str, Any]:
    media = (u.units or {}).get("media_seconds") if isinstance(u.units, dict) else None
    if media is None:
        media = dispatch_media
    wait = (u.exec_started_at - u.created_at).total_seconds() if u.exec_started_at and u.created_at else None
    return {
        "usage_id": u.id,
        "feature": u.feature,
        "subject_type": u.subject_type,
        "subject_id": u.subject_id,
        "attempt": u.attempt,
        "engine": slug,
        "adapter_type": adapter,
        "worker": worker_of(u, adapter),
        "holder": u.holder,
        "placed_by": u.placed_by,
        "gpu_type": u.gpu_type,
        "status": u.status,
        "outcome": u.outcome,
        "created_at": _iso(u.created_at),
        "exec_started_at": _iso(u.exec_started_at),
        "exec_ended_at": _iso(u.exec_ended_at),
        "finished_at": _iso(u.finished_at),
        "wait_seconds": _round(wait),
        "measured_seconds": _num(u.measured_seconds),
        "reported_seconds": _num(u.reported_seconds),
        "cold_start_seconds": _num(u.cold_start_seconds),
        "media_seconds": _round(media, 3),
        "actual_usd": str(u.actual_usd) if u.actual_usd is not None else None,
        "reserved_usd": str(u.reserved_usd) if u.reserved_usd is not None else None,
        "error_code": u.error_code,
        "error_detail": u.error_detail,
    }
