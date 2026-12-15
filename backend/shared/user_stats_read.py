"""
GET /admin/users/{user_id}/stats from the rollup (shared/user_stats_rollup.py): a
fixed number of GROUP BY queries over the rollup rows of the period, each on the
primary key range (user_id, day). The jobs table is never read here.

The response keeps the shape of the live aggregation (shared/admin_user_stats.py,
which stays as the reference the tests and `backfill_user_stats.py --verify` compare
with) and adds when the aggregates were computed. Days are local days of
America/Sao_Paulo (the only zone the rollup keeps). Durations: the mean is exact,
p50/p90 come from the histogram (exact up to 10 s, within one bucket above).
"""

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from shared import admin_user_stats as live
from shared.admin_users import _iso
from shared.models import (APIKey, Engine, UserStatsDay, UserStatsDaily, UserStatsDurationDaily, UserStatsEngineDaily,
                           UserStatsState)
from shared.user_stats_rollup import TZ_NAME, day_start_utc, local_today, percentile

KINDS, STATUSES, FINISHED, TIERS = live.KINDS, live.STATUSES, live.FINISHED, live.TIERS


def resolve_period(start: Optional[date], end: Optional[date], now: Optional[datetime] = None) -> Tuple[date, date]:
    """The local dates of a request (InvalidStatsRange): `end` defaults to today, `start` to `end` - 29 days"""
    now = now or datetime.utcnow()
    try:
        end = end or local_today(now)
        start = start or end - timedelta(days=live.DEFAULT_DAYS - 1)
    except OverflowError as e:
        raise live.InvalidStatsRange("dates out of range") from e
    if start > end:
        raise live.InvalidStatsRange("from must be on or before to")
    if (end - start).days >= live.MAX_DAYS:
        raise live.InvalidStatsRange(f"the period spans at most {live.MAX_DAYS} days")
    if start < live.MIN_DAY or end > live.MAX_DAY:
        raise live.InvalidStatsRange(f"dates must fall between {live.MIN_DAY} and {live.MAX_DAY}")
    return start, end


def _f(value) -> float:
    return float(value or 0)


def _i(value) -> int:
    return int(value or 0)


def _day(value) -> str:
    return str(value)[:10]


def _durations(rows) -> Dict[str, Dict[str, Any]]:
    """{kind or 'all': {n, avg_seconds, p50_seconds, p90_seconds}} from (kind, bucket, n, sum, min, max)"""
    per: Dict[str, Dict[int, List[float]]] = {}
    for kind, bucket, n, total, low, high in rows:
        for key in (kind if kind in KINDS else "document", "all"):
            b = per.setdefault(key, {}).setdefault(int(bucket), [0, 0.0, None, None])
            b[0] += _i(n)
            b[1] += _f(total)
            b[2] = _f(low) if b[2] is None else min(b[2], _f(low))
            b[3] = _f(high) if b[3] is None else max(b[3], _f(high))
    out = {}
    for key, buckets in per.items():
        hist = [(b, v[0], v[1], v[2], v[3]) for b, v in buckets.items()]
        n = sum(h[1] for h in hist)
        total = sum(h[2] for h in hist)
        p50, p90 = percentile(hist, 50), percentile(hist, 90)
        out[key] = {"n": n, "avg_seconds": live._round(total / n) if n else None,
                    "p50_seconds": live._round(p50), "p90_seconds": live._round(p90)}
    return out


def state_view(db: Session, user_id: str) -> Dict[str, Any]:
    state = db.get(UserStatsState, user_id)
    return {
        "computed_at": _iso(state.computed_at) if state and state.backfill_completed_at else None,
        "history_complete": bool(state and state.backfill_completed_at),
        "first_job_at": _iso(state.first_job_at) if state else None,
        "last_job_at": _iso(state.last_job_at) if state else None,
    }


def read_stats(db: Session, user_id: str, *, start: Optional[date] = None, end: Optional[date] = None,
               granularity: str = "day", now: Optional[datetime] = None) -> Dict[str, Any]:
    """The aggregated usage of one user in the period, from the rollup. Raises InvalidStatsRange."""
    if granularity not in live.GRANULARITIES:
        raise live.InvalidStatsRange(f"granularity must be one of {', '.join(live.GRANULARITIES)}")
    now = now or datetime.utcnow()
    start, end = resolve_period(start, end, now)
    D = UserStatsDaily
    in_period = (D.user_id == user_id, D.day >= start, D.day <= end)

    # 1: totals and every dimension of the period
    totals = {"jobs": 0, "by_status": {s: 0 for s in STATUSES}, "bytes": 0, "bytes_known_jobs": 0, "pages": 0,
              "media_seconds": 0.0, "media_seconds_known_jobs": 0, "transcription_jobs": 0, "live_seconds": 0.0}
    by_kind = {k: {"kind": k, "jobs": 0, "by_status": {s: 0 for s in STATUSES}, "bytes": 0, "pages": 0,
                   "media_seconds": 0.0} for k in KINDS}
    by_operation: Dict[Tuple[str, str], Dict[str, Any]] = {}
    by_source = {s: 0 for s in live.SOURCE_TYPES}
    by_source["unknown"] = 0
    by_tier = {t: 0 for t in TIERS}
    dims = (D.kind, D.operation, D.status, D.source_type, D.service_tier)
    for kind, op, status, source, tier, n, size, sized, pages, media, timed, live_secs in db.query(
            *dims, func.sum(D.jobs), func.sum(D.bytes), func.sum(D.bytes_known_jobs), func.sum(D.pages),
            func.sum(D.media_seconds), func.sum(D.media_known_jobs), func.sum(D.live_seconds)
    ).filter(*in_period).group_by(*dims).all():
        n = _i(n)
        kind = kind if kind in KINDS else "document"
        totals["jobs"] += n
        totals["by_status"][status] = totals["by_status"].get(status, 0) + n
        totals["bytes"] += _i(size)
        totals["bytes_known_jobs"] += _i(sized)
        totals["pages"] += _i(pages)
        totals["media_seconds"] += _f(media)
        totals["media_seconds_known_jobs"] += _i(timed)
        totals["live_seconds"] += _f(live_secs)
        if kind == "transcription":
            totals["transcription_jobs"] += n
        k = by_kind[kind]
        k["jobs"] += n
        k["by_status"][status] = k["by_status"].get(status, 0) + n
        k["bytes"] += _i(size)
        k["pages"] += _i(pages)
        k["media_seconds"] += _f(media) + _f(live_secs)
        o = by_operation.setdefault((kind, op), {"kind": kind, "operation": op, "jobs": 0, "completed": 0,
                                                 "failed": 0})
        o["jobs"] += n
        if status == "completed":
            o["completed"] += n
        elif status == "failed":
            o["failed"] += n
        by_source[source] = by_source.get(source, 0) + n
        by_tier[tier] = by_tier.get(tier, 0) + n
    finished = sum(totals["by_status"].get(s, 0) for s in FINISHED)
    totals["success_rate"] = live._ratio(totals["by_status"]["completed"], finished)
    totals["media_seconds"] = round(totals["media_seconds"], 1)
    totals["live_seconds"] = round(totals["live_seconds"], 1)
    for k in by_kind.values():
        k["media_seconds"] = round(k["media_seconds"], 1)

    # 2: the series, per local day, kind and status
    keys = live._buckets(start, end, granularity)
    series = {key: {"bucket": key, "jobs": 0, "completed": 0, "failed": 0, "by_kind": {k: 0 for k in KINDS},
                    "bytes": 0, "pages": 0, "remote_usd": 0.0} for key in keys}
    for day, kind, status, n, size, pages in db.query(
            D.day, D.kind, D.status, func.sum(D.jobs), func.sum(D.bytes), func.sum(D.pages)
    ).filter(*in_period).group_by(D.day, D.kind, D.status).all():
        point = series.get(live._bucket_key(_day(day), granularity))
        if point is None:
            continue
        n = _i(n)
        point["jobs"] += n
        point["by_kind"][kind if kind in KINDS else "document"] += n
        if status == "completed":
            point["completed"] += n
        elif status == "failed":
            point["failed"] += n
        point["bytes"] += _i(size)
        point["pages"] += _i(pages)

    # 3: durations of completed jobs, from the histogram
    H = UserStatsDurationDaily
    hist = {m: [] for m in ("total", "execution")}
    for measure, kind, bucket, n, total, low, high in db.query(
            H.measure, H.kind, H.bucket, func.sum(H.jobs), func.sum(H.seconds_sum), func.min(H.seconds_min),
            func.max(H.seconds_max)
    ).filter(H.user_id == user_id, H.day >= start, H.day <= end).group_by(H.measure, H.kind, H.bucket).all():
        if measure in hist:
            hist[measure].append((kind, bucket, n, total, low, high))
    total_d, exec_d = _durations(hist["total"]), _durations(hist["execution"])
    empty = live._empty_duration
    totals["duration"] = {"total": total_d.get("all", empty()), "execution": exec_d.get("all", empty())}
    for kind, k in by_kind.items():
        k["duration"] = {"total": total_d.get(kind, empty()), "execution": exec_d.get(kind, empty())}

    # 4: per project ('' is no project)
    by_project = [{"project_id": project_id or None, "jobs": _i(n)} for project_id, n in
                  db.query(D.project_id, func.sum(D.jobs)).filter(*in_period).group_by(D.project_id).all()]
    by_project.sort(key=lambda p: (-p["jobs"], p["project_id"] or ""))

    # 5, 6: remote engine spend of the period and its series
    E = UserStatsEngineDaily
    remote = {"settled_usd": 0.0, "in_flight_usd": 0.0, "attempts": 0, "in_flight": 0, "succeeded": 0, "failed": 0,
              "failed_by_code": {}, "by_feature": [], "by_engine": [], "by_service_tier": {t: 0.0 for t in TIERS}}
    features: Dict[str, Dict[str, Any]] = {}
    engines: Dict[str, Dict[str, Any]] = {}
    group = (E.feature, E.service_tier, E.engine_id, Engine.slug, Engine.adapter_type, E.status, E.outcome,
             E.error_code)
    for feature, tier, engine_id, slug, adapter, status, outcome, code, n, usd, in_flight in db.query(
            *group, func.sum(E.attempts), func.sum(E.settled_usd), func.sum(E.in_flight_usd)
    ).outerjoin(Engine, Engine.id == E.engine_id).filter(
            E.user_id == user_id, E.day >= start, E.day <= end).group_by(*group).all():
        n, usd = _i(n), _f(usd)
        ran = n if status == "settled" else 0
        remote["attempts"] += ran
        remote["settled_usd"] += usd
        remote["in_flight_usd"] += _f(in_flight)
        if status in live.IN_FLIGHT:
            remote["in_flight"] += n
        if status == "settled" and outcome == "succeeded":
            remote["succeeded"] += n
        elif status == "settled" and outcome in live.FAILED_OUTCOMES:
            remote["failed"] += n
            code = code or "UNKNOWN"
            remote["failed_by_code"][code] = remote["failed_by_code"].get(code, 0) + n
        f = features.setdefault(feature, {"feature": feature, "settled_usd": 0.0, "attempts": 0})
        f["settled_usd"] += usd
        f["attempts"] += ran
        name = slug or engine_id  # an engine removed since: its id
        e = engines.setdefault(name, {"engine": name, "adapter_type": adapter or "unknown", "settled_usd": 0.0,
                                      "attempts": 0})
        e["settled_usd"] += usd
        e["attempts"] += ran
        remote["by_service_tier"][tier] = remote["by_service_tier"].get(tier, 0.0) + usd
    remote["settled_usd"] = live._usd(remote["settled_usd"])
    remote["in_flight_usd"] = live._usd(remote["in_flight_usd"])
    remote["by_service_tier"] = {t: live._usd(v) for t, v in remote["by_service_tier"].items()}
    remote["failed_by_code"] = dict(sorted(remote["failed_by_code"].items(), key=lambda kv: (-kv[1], kv[0])))
    remote["by_feature"] = sorted(({**f, "settled_usd": live._usd(f["settled_usd"])} for f in features.values()),
                                  key=lambda f: (-f["settled_usd"], -f["attempts"], f["feature"]))
    remote["by_engine"] = sorted(({**e, "settled_usd": live._usd(e["settled_usd"])} for e in engines.values()),
                                 key=lambda e: (e["adapter_type"] == "local", -e["settled_usd"], e["engine"]))
    for day, usd in db.query(E.day, func.sum(E.settled_usd)).filter(
            E.user_id == user_id, E.day >= start, E.day <= end, E.status == "settled").group_by(E.day).all():
        point = series.get(live._bucket_key(_day(day), granularity))
        if point is not None:
            point["remote_usd"] += _f(usd)
    for point in series.values():
        point["remote_usd"] = live._usd(point["remote_usd"])

    # 7, 8: lifetime (every day of the rollup) and the state
    jobs_total = db.query(func.sum(UserStatsDay.jobs)).filter(UserStatsDay.user_id == user_id).scalar()
    state = state_view(db, user_id)

    # 9: keys last used in the period (a job does not record its key)
    keys_used = (db.query(func.count(APIKey.id))
                 .filter(APIKey.user_id == user_id, APIKey.last_used_at >= day_start_utc(start),
                         APIKey.last_used_at < day_start_utc(end + timedelta(days=1))).scalar())

    return {
        "user_id": user_id,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "granularity": granularity,
        "tz": TZ_NAME,
        "computed_at": state["computed_at"],
        "history_complete": state["history_complete"],
        "lifetime": {"jobs_total": _i(jobs_total), "first_job_at": state["first_job_at"],
                     "last_job_at": state["last_job_at"]},
        "totals": totals,
        "by_kind": [by_kind[k] for k in KINDS],
        "by_operation": sorted(by_operation.values(),
                               key=lambda o: (KINDS.index(o["kind"]), -o["jobs"], o["operation"])),
        "by_source_type": by_source,
        "by_service_tier": by_tier,
        "by_project": by_project,
        "series": [series[key] for key in keys],
        "remote": remote,
        "api_keys": {"used_in_period": _i(keys_used)},
    }


# --- GET /admin/users/{user_id} from the rollup (the detail page) ------------------------


def detail_usage(db: Session, user_id: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """
    The job totals, usage and per-project counts of GET /admin/users/{user_id} from the
    rollup, once the user's history is complete (None: the caller computes them live).
    `last_30_days` is the last 30 local days, today included.
    """
    state = db.get(UserStatsState, user_id)
    if state is None or state.backfill_completed_at is None:
        return None
    now = now or datetime.utcnow()
    D = UserStatsDaily
    totals = {"jobs_total": 0, "jobs_by_status": {}, "bytes_uploaded": 0, "pages_total": 0,
              "last_job_at": state.last_job_at}
    by_source: Dict[str, int] = {}
    for status, source, n, size, pages in db.query(
            D.status, D.source_type, func.sum(D.jobs), func.sum(D.bytes), func.sum(D.pages)
    ).filter(D.user_id == user_id).group_by(D.status, D.source_type).all():
        n = _i(n)
        totals["jobs_total"] += n
        totals["jobs_by_status"][status] = totals["jobs_by_status"].get(status, 0) + n
        totals["bytes_uploaded"] += _i(size)
        totals["pages_total"] += _i(pages)
        by_source[source] = by_source.get(source, 0) + n
    since = local_today(now) - timedelta(days=29)
    count, size, pages = db.query(func.sum(D.jobs), func.sum(D.bytes), func.sum(D.pages)).filter(
        D.user_id == user_id, D.day >= since).one()
    projects = {project_id or None: _i(n) for project_id, n in
                db.query(D.project_id, func.sum(D.jobs)).filter(D.user_id == user_id).group_by(D.project_id).all()}
    return {
        "jobs": totals,
        "usage": {"by_source_type": {k: v for k, v in by_source.items() if v},
                  "last_30_days": {"jobs": _i(count), "bytes": _i(size), "pages": _i(pages)}},
        "projects": projects,
    }
