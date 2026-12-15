"""
Aggregated usage of one user over a period, for the admin user profile
(GET /admin/users/{user_id}/stats).

Everything is aggregated in the database with a fixed number of queries, whatever
the number of jobs or days: the user's MAIN jobs of the period (the rows GET /jobs
and the directory count) go through one subquery `j`, and every aggregate groups
its plain columns. Child jobs (SPLIT, PAGE, MERGE, DOWNLOAD) are never counted as
requests. Only aggregates leave this module: no file name, job name, URL, error
text, tag or callback is read.

Period: `from`/`to` are local dates in `tz` (IANA). Both limits and every bucket use
one fixed UTC offset, the zone's offset at noon of `to`, so the period filter reads
the raw `created_at` (index friendly) and every job of the period falls in a bucket
of the series. Months are summed in Python from the daily buckets (at most 366).
This is exact only while the zone keeps one offset over the period: the admin page
always sends the platform zone (America/Sao_Paulo, no DST since 2019). Any other
zone is accepted, but in a zone with DST the days on the other side of a change
are shifted by the difference (one hour), and so are São Paulo periods before 2019.

Kind of work (`kind_expr`, `classify_operation`):
    image          source_type "image" (/images/*); the operation mirrors
                   api.routes._image_result_kind: describe | ocr | analyze | full | faces
    transcription  source_type "audio", or a transcription attempt, an audio/video
                   MIME type, or a transcription backlog row; operation live | file
    document       everything else; operation plain | describe_images | ocr_images |
                   describe_ocr_images (the figure options of the conversion)
Known misses: a media URL/Drive source without a MIME type that ran on the direct
path (no route) counts as a document, and so does an old /upload transcription with
a generic MIME type (application/octet-stream). This is broader than
api.routes.job_kind (the `kind=` filter of GET /jobs), which reads source_type only:
an audio file sent through /upload is "transcription" here and "document" there.

Partial data, by design:
    bytes    file_size_bytes is NULL for URL/cloud sources (`bytes_known_jobs`)
    pages    total_pages exists for PDFs only
    media    job_dispatches.media_seconds: routed transcriptions only
    remote   engine_usage (kind=job): routed work only; it outlives deleted jobs,
             so spend can exceed what the jobs of the period suggest
    keys     a job does not record the key that created it: only last use
"""

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, case, func, literal_column, or_
from sqlalchemy.orm import Session

from shared.admin_users import _iso, _status
from shared.engines.budget import IN_FLIGHT
from shared.engines.usage_stats import _as_datetime, _nearest_rank
from shared.models import APIKey, Engine, EngineUsage, Job, JobConfiguration, JobDispatch, JobStatus, LiveSession

DEFAULT_TZ = "America/Sao_Paulo"
DEFAULT_DAYS = 30
MAX_DAYS = 366  # inclusive: from .. to spans at most 366 local days
GRANULARITIES = ("day", "month")

KINDS = ("document", "transcription", "image")
STATUSES = ("completed", "failed", "cancelled", "partial", "processing", "queued")
FINISHED = ("completed", "failed", "cancelled", "partial")
SOURCE_TYPES = ("file", "url", "gdrive", "dropbox", "audio", "image")
TIERS = ("standard", "priority", "flex")
MIN_DAY = date(2000, 1, 1)
MAX_DAY = date(9998, 12, 31)
FAILED_OUTCOMES = ("failed", "lost")
OCR_TASK = "<OCR_WITH_REGION>"
# engine_usage.period_start is the first day of the engine's budget period (about a
# month): a row created on day D has period_start in (D - 32 days, D]. Bounding it
# narrows ix_usage_user_period to the period instead of the user's whole history.
PERIOD_START_SLACK = timedelta(days=32)


class InvalidStatsRange(ValueError):
    """from/to/tz of a stats request that cannot be served (422 INVALID_STATS_RANGE)"""


# --- period ------------------------------------------------------------------------


def resolve_period(start: Optional[date], end: Optional[date], tz: Optional[str],
                   now: Optional[datetime] = None) -> Dict[str, Any]:
    """
    The local dates, the fixed UTC offset and the UTC limits [start_utc, end_utc) of
    a request. `end` defaults to today in `tz`, `start` to `end` - 29 days.
    """
    name = (tz or DEFAULT_TZ).strip()
    try:
        zone = ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as e:
        raise InvalidStatsRange(f"unknown time zone {name!r}") from e
    now = now or datetime.utcnow()
    try:
        if end is None:
            end = now.replace(tzinfo=timezone.utc).astimezone(zone).date()
        if start is None:
            start = end - timedelta(days=DEFAULT_DAYS - 1)
        if start > end:
            raise InvalidStatsRange("from must be on or before to")
        if (end - start).days >= MAX_DAYS:
            raise InvalidStatsRange(f"the period spans at most {MAX_DAYS} days")
        # Far dates would overflow the arithmetic below and fall outside DATETIME on MariaDB
        if start < MIN_DAY or end > MAX_DAY:
            raise InvalidStatsRange(f"dates must fall between {MIN_DAY} and {MAX_DAY}")
        offset = zone.utcoffset(datetime(end.year, end.month, end.day, 12)) or timedelta(0)
        start_utc = datetime.combine(start, datetime.min.time()) - offset
        end_utc = datetime.combine(end + timedelta(days=1), datetime.min.time()) - offset
    except OverflowError as e:
        raise InvalidStatsRange("dates out of range") from e
    return {
        "from": start, "to": end, "tz": name, "utc_offset_minutes": int(offset.total_seconds() // 60),
        "start_utc": start_utc, "end_utc": end_utc,
        # engine_usage.period_start is a local day of the engine's own zone: one day of
        # slack at the top for an engine ahead of the viewer's zone
        "period_start_min": start_utc.date() - PERIOD_START_SLACK,
        "period_start_max": end_utc.date() + timedelta(days=1),
    }


# --- dialect-dependent SQL ----------------------------------------------------------


def _dialect(db: Session) -> str:
    return db.get_bind().dialect.name


def _is_mysql(dialect: str) -> bool:
    return dialect in ("mysql", "mariadb")


def seconds_between(dialect: str, start, end):
    """Whole seconds from `start` to `end` (MySQL/MariaDB TIMESTAMPDIFF; SQLite julianday, rounded)"""
    if _is_mysql(dialect):
        return func.timestampdiff(literal_column("SECOND"), start, end)
    return func.round((func.julianday(end) - func.julianday(start)) * 86400)


def bucket_expr(dialect: str, column, offset_minutes: int):
    """The local day ("YYYY-MM-DD"; MySQL returns a date) of a naive UTC timestamp"""
    if _is_mysql(dialect):
        return func.date(func.timestampadd(literal_column("MINUTE"), offset_minutes, column))
    return func.date(column, f"{offset_minutes:+d} minutes")


def _has_key(dialect: str, column, key: str):
    """The JSON object has `key`, even with a null value (as `key in options` in Python)"""
    if _is_mysql(dialect):
        return func.json_contains_path(column, "one", f"$.{key}") == 1
    return func.json_type(column, f"$.{key}").isnot(None)


# --- kind of work -------------------------------------------------------------------


def kind_expr():
    """document | transcription | image of a job, in SQL (needs the job_dispatches join)"""
    return case(
        (Job.source_type == "image", "image"),
        (or_(Job.source_type == "audio",
             Job.transcript_attempt_id.isnot(None),
             Job.mime_type.like("audio/%"),
             Job.mime_type.like("video/%"),
             JobDispatch.feature == "transcription"), "transcription"),
        else_="document",
    )


def _truthy(value) -> bool:
    """A JSON boolean as either dialect returns it: 'true' (MariaDB), 1 (SQLite)"""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1")
    return bool(value)


def classify_operation(kind: str, *, mode: Optional[str] = None, ocr_task: bool = False,
                       has_generation: bool = False, describe_images=None, ocr_images=None,
                       live: bool = False) -> str:
    """The operation within a kind; for images, the same answer as api.routes._image_result_kind"""
    if kind == "image":
        if mode in ("full", "faces"):
            return mode
        if has_generation:
            return "analyze"
        return "ocr" if ocr_task else "describe"
    if kind == "transcription":
        return "live" if live else "file"
    describe, ocr = _truthy(describe_images), _truthy(ocr_images)
    if describe and ocr:
        return "describe_ocr_images"
    if describe:
        return "describe_images"
    return "ocr_images" if ocr else "plain"


# --- helpers ------------------------------------------------------------------------


def _int(value) -> int:
    return int(value or 0)


def _float(value) -> float:
    return float(value or 0)


def _usd(value) -> float:
    return round(float(value or 0), 6)


def _day(value) -> Optional[str]:
    """A bucket as "YYYY-MM-DD" (MySQL returns a date, SQLite text)"""
    return str(value)[:10] if value is not None else None


def _ratio(numerator: int, denominator: int) -> Optional[float]:
    return round(numerator / denominator, 4) if denominator else None


def _empty_duration() -> Dict[str, Any]:
    return {"n": 0, "avg_seconds": None, "p50_seconds": None, "p90_seconds": None}


def _round(value, digits: int = 1) -> Optional[float]:
    return round(float(value), digits) if value is not None else None


def _buckets(start: date, end: date, granularity: str) -> List[str]:
    out: List[str] = []
    day = start
    while day <= end:
        key = day.isoformat() if granularity == "day" else day.strftime("%Y-%m")
        if not out or out[-1] != key:
            out.append(key)
        day += timedelta(days=1)
    return out


def _bucket_key(day: str, granularity: str) -> str:
    return day if granularity == "day" else day[:7]


# --- queries ------------------------------------------------------------------------


def _jobs_subquery(db: Session, dialect: str, user_id: str, period: Dict[str, Any], bucket=None):
    """
    One row per MAIN job of the user in the period, with plain columns for every
    aggregate. `bucket` replaces the local-day expression (the rollup passes a literal
    day for a day whose UTC offset changes; shared/user_stats_rollup.py).
    """
    if bucket is None:
        bucket = bucket_expr(dialect, Job.created_at, period["utc_offset_minutes"])
    options = JobConfiguration.options
    mode = options["mode"].as_string()
    return (db.query(
                Job.id.label("id"), Job.status.label("status"), Job.source_type.label("source_type"),
                Job.service_tier.label("tier"), Job.project_id.label("project_id"),
                Job.file_size_bytes.label("size"), Job.total_pages.label("pages"),
                Job.created_at.label("created_at"), Job.started_at.label("started_at"),
                Job.completed_at.label("completed_at"),
                kind_expr().label("kind"),
                # Image operation inputs, reduced to low-cardinality flags (never free text)
                case((mode.in_(("full", "faces")), mode), else_=None).label("img_mode"),
                case((options["task"].as_string() == OCR_TASK, 1), else_=0).label("ocr_task"),
                case((_has_key(dialect, options, "generation"), 1), else_=0).label("has_generation"),
                # Conversion figure options: JSON booleans ('true'/'false' or 1/0), normalised in Python
                options["describe_images"].as_string().label("describe_images"),
                options["ocr_images"].as_string().label("ocr_images"),
                case((LiveSession.job_id.isnot(None), 1), else_=0).label("live"),
                JobDispatch.media_seconds.label("media"),
                (LiveSession.audio_samples * 1.0 / func.nullif(LiveSession.sample_rate, 0)).label("live_seconds"),
                bucket.label("bucket"),
            )
            .select_from(Job)
            # job_configurations and live_sessions are keyed by job_id, and
            # uq_dispatch_subject keeps one backlog row per job: no fan-out
            .outerjoin(JobConfiguration, JobConfiguration.job_id == Job.id)
            .outerjoin(JobDispatch, and_(JobDispatch.subject_type == "job", JobDispatch.subject_id == Job.id))
            .outerjoin(LiveSession, LiveSession.job_id == Job.id)
            .filter(Job.user_id == user_id, Job.job_type == "MAIN",
                    Job.created_at >= period["start_utc"], Job.created_at < period["end_utc"])
            .subquery("j"))


def _durations(db: Session, j, dialect: str, *, execution: bool, per_kind: bool) -> Dict[str, Dict[str, Any]]:
    """
    {kind: {n, avg, p50, p90}} (per_kind) or {"all": {...}} of COMPLETED jobs:
    created -> completed (total) or started -> completed (execution), with
    nearest-rank percentiles by window functions.

    One ordering per query, on purpose: MariaDB 11.8 numbers a second
    row_number() whose window orders differently in the order of the first
    window (seen with PARTITION BY kind next to an unpartitioned window).
    count/sum over the same partition do not depend on the order.
    """
    start = j.c.started_at if execution else j.c.created_at
    timed = and_(j.c.status == JobStatus.COMPLETED, j.c.completed_at.isnot(None), start.isnot(None))
    d = (db.query(j.c.id.label("id"), j.c.kind.label("kind"),
                  seconds_between(dialect, start, j.c.completed_at).label("secs"))
         .filter(timed).subquery("d"))
    partition = d.c.kind if per_kind else None
    ranked = (db.query(
        d.c.kind.label("kind"), d.c.secs.label("secs"),
        func.row_number().over(partition_by=partition, order_by=(d.c.secs, d.c.id)).label("rn"),
        func.count(d.c.id).over(partition_by=partition).label("n"),
        func.sum(d.c.secs).over(partition_by=partition).label("total"),
    ).subquery("ranked"))
    r = ranked.c
    out: Dict[str, Dict[str, Any]] = {}
    for kind, secs, rn, n, total in db.query(r.kind, r.secs, r.rn, r.n, r.total).filter(
            or_(_nearest_rank(r.rn, r.n, 50), _nearest_rank(r.rn, r.n, 90))).all():
        s = out.setdefault(kind if per_kind else "all", _empty_duration())
        s["n"] = _int(n)
        s["avg_seconds"] = _round(float(total) / float(n)) if n else None
        for pct in (50, 90):
            if rn * 100 >= n * pct and (rn - 1) * 100 < n * pct:
                s[f"p{pct}_seconds"] = _round(secs)
    return out


def _remote(db: Session, dialect: str, user_id: str, period: Dict[str, Any]):
    """The ledger rows (kind=job) of the user's attempts created in the period, as a subquery"""
    return (db.query(
                EngineUsage.id.label("id"), EngineUsage.feature.label("feature"),
                EngineUsage.service_tier.label("tier"), EngineUsage.status.label("status"),
                EngineUsage.outcome.label("outcome"), EngineUsage.error_code.label("error_code"),
                EngineUsage.actual_usd.label("actual"), EngineUsage.reserved_usd.label("reserved"),
                Engine.slug.label("engine"), Engine.adapter_type.label("adapter"),
                bucket_expr(dialect, EngineUsage.created_at, period["utc_offset_minutes"]).label("bucket"),
            )
            .select_from(EngineUsage)
            .join(Engine, Engine.id == EngineUsage.engine_id)
            .filter(EngineUsage.user_id == user_id, EngineUsage.kind == "job",
                    EngineUsage.period_start >= period["period_start_min"],
                    EngineUsage.period_start <= period["period_start_max"],
                    EngineUsage.created_at >= period["start_utc"], EngineUsage.created_at < period["end_utc"])
            .subquery("u"))


def stats(db: Session, user_id: str, *, start: Optional[date] = None, end: Optional[date] = None,
          granularity: str = "day", tz: Optional[str] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The aggregated usage of one user in the period (see the module docstring). Raises InvalidStatsRange."""
    if granularity not in GRANULARITIES:
        raise InvalidStatsRange(f"granularity must be one of {', '.join(GRANULARITIES)}")
    now = now or datetime.utcnow()
    period = resolve_period(start, end, tz, now)
    dialect = _dialect(db)
    j = _jobs_subquery(db, dialect, user_id, period)

    # 1: totals and every dimension of the period, one GROUP BY over plain columns
    dims = (j.c.kind, j.c.status, j.c.source_type, j.c.tier, j.c.img_mode, j.c.ocr_task, j.c.has_generation,
            j.c.describe_images, j.c.ocr_images, j.c.live)
    totals = {"jobs": 0, "by_status": {s: 0 for s in STATUSES}, "bytes": 0, "bytes_known_jobs": 0, "pages": 0,
              "media_seconds": 0.0, "media_seconds_known_jobs": 0, "transcription_jobs": 0, "live_seconds": 0.0}
    by_kind = {k: {"kind": k, "jobs": 0, "by_status": {s: 0 for s in STATUSES}, "bytes": 0, "pages": 0,
                   "media_seconds": 0.0} for k in KINDS}
    by_operation: Dict[Tuple[str, str], Dict[str, Any]] = {}
    by_source = {s: 0 for s in SOURCE_TYPES}
    by_source["unknown"] = 0
    by_tier = {t: 0 for t in TIERS}
    for (kind, status, source, tier, img_mode, ocr_task, has_generation, describe, ocr, live,
         n, size, sized, pages, media, timed, live_secs) in db.query(
            *dims, func.count(j.c.id), func.sum(j.c.size), func.count(j.c.size), func.sum(j.c.pages),
            func.sum(j.c.media), func.count(j.c.media), func.sum(j.c.live_seconds)).group_by(*dims).all():
        n, status = _int(n), _status(status)
        kind = kind if kind in KINDS else "document"
        totals["jobs"] += n
        totals["by_status"][status] = totals["by_status"].get(status, 0) + n
        totals["bytes"] += _int(size)
        totals["bytes_known_jobs"] += _int(sized)
        totals["pages"] += _int(pages)
        totals["media_seconds"] += _float(media)
        totals["media_seconds_known_jobs"] += _int(timed)
        totals["live_seconds"] += _float(live_secs)
        if kind == "transcription":
            totals["transcription_jobs"] += n
        k = by_kind[kind]
        k["jobs"] += n
        k["by_status"][status] = k["by_status"].get(status, 0) + n
        k["bytes"] += _int(size)
        k["pages"] += _int(pages)
        k["media_seconds"] += _float(media) + _float(live_secs)
        op = classify_operation(kind, mode=img_mode, ocr_task=bool(ocr_task), has_generation=bool(has_generation),
                                describe_images=describe, ocr_images=ocr, live=bool(live))
        o = by_operation.setdefault((kind, op), {"kind": kind, "operation": op, "jobs": 0, "completed": 0,
                                                 "failed": 0})
        o["jobs"] += n
        if status == "completed":
            o["completed"] += n
        elif status == "failed":
            o["failed"] += n
        source = source or "unknown"
        by_source[source] = by_source.get(source, 0) + n
        tier = tier or "standard"
        by_tier[tier] = by_tier.get(tier, 0) + n

    finished = sum(totals["by_status"].get(s, 0) for s in FINISHED)
    totals["success_rate"] = _ratio(totals["by_status"]["completed"], finished)
    totals["media_seconds"] = round(totals["media_seconds"], 1)
    totals["live_seconds"] = round(totals["live_seconds"], 1)
    for k in by_kind.values():
        k["media_seconds"] = round(k["media_seconds"], 1)

    # 2: the series: per local day, kind and status
    keys = _buckets(period["from"], period["to"], granularity)
    series = {key: {"bucket": key, "jobs": 0, "completed": 0, "failed": 0, "by_kind": {k: 0 for k in KINDS},
                    "bytes": 0, "pages": 0, "remote_usd": 0.0} for key in keys}
    for bucket, kind, status, n, size, pages in db.query(
            j.c.bucket, j.c.kind, j.c.status, func.count(j.c.id), func.sum(j.c.size), func.sum(j.c.pages)
    ).group_by(j.c.bucket, j.c.kind, j.c.status).all():
        day = _day(bucket)
        point = series.get(_bucket_key(day, granularity)) if day else None
        if point is None:  # cannot happen with one fixed offset; never fail the page over it
            continue
        n, status = _int(n), _status(status)
        point["jobs"] += n
        point["by_kind"][kind if kind in KINDS else "document"] += n
        if status == "completed":
            point["completed"] += n
        elif status == "failed":
            point["failed"] += n
        point["bytes"] += _int(size)
        point["pages"] += _int(pages)

    # 3-6: durations of completed jobs (total, execution), per kind and overall
    total_d = {**_durations(db, j, dialect, execution=False, per_kind=True),
               **_durations(db, j, dialect, execution=False, per_kind=False)}
    exec_d = {**_durations(db, j, dialect, execution=True, per_kind=True),
              **_durations(db, j, dialect, execution=True, per_kind=False)}
    totals["duration"] = {"total": total_d.get("all", _empty_duration()),
                          "execution": exec_d.get("all", _empty_duration())}
    for kind, k in by_kind.items():
        k["duration"] = {"total": total_d.get(kind, _empty_duration()),
                         "execution": exec_d.get(kind, _empty_duration())}

    # 7: per project
    by_project = [{"project_id": project_id, "jobs": _int(n)} for project_id, n in
                  db.query(j.c.project_id, func.count(j.c.id)).group_by(j.c.project_id).all()]
    by_project.sort(key=lambda p: (-p["jobs"], p["project_id"] or ""))

    # 8: lifetime, the same filter as the directory's jobs_total
    count, first, last = (db.query(func.count(Job.id), func.min(Job.created_at), func.max(Job.created_at))
                          .filter(Job.user_id == user_id, Job.job_type == "MAIN").one())

    # 9, 10: remote engine spend of the period (the ledger) and its series
    u = _remote(db, dialect, user_id, period)
    settled = u.c.status == "settled"
    amount_settled = case((settled, func.coalesce(u.c.actual, 0)), else_=0)
    amount_in_flight = case((u.c.status.in_(IN_FLIGHT), func.coalesce(u.c.reserved, 0)), else_=0)
    # attempts = settled attempts, as on the Execuções page; in-flight ones are counted
    # apart and released reservations (never ran) only add nothing
    remote = {"settled_usd": 0.0, "in_flight_usd": 0.0, "attempts": 0, "in_flight": 0, "succeeded": 0, "failed": 0,
              "failed_by_code": {}, "by_feature": [], "by_engine": [], "by_service_tier": {t: 0.0 for t in TIERS}}
    features: Dict[str, Dict[str, Any]] = {}
    engines: Dict[str, Dict[str, Any]] = {}
    rgroup = (u.c.feature, u.c.tier, u.c.engine, u.c.adapter, u.c.status, u.c.outcome, u.c.error_code)
    for feature, tier, engine, adapter, status, outcome, error_code, n, usd, in_flight in db.query(
            *rgroup, func.count(u.c.id), func.sum(amount_settled), func.sum(amount_in_flight)
    ).group_by(*rgroup).all():
        n, usd = _int(n), _float(usd)
        ran = n if status == "settled" else 0
        remote["attempts"] += ran
        remote["settled_usd"] += usd
        remote["in_flight_usd"] += _float(in_flight)
        if status in IN_FLIGHT:
            remote["in_flight"] += n
        if status == "settled" and outcome == "succeeded":
            remote["succeeded"] += n
        elif status == "settled" and outcome in FAILED_OUTCOMES:
            remote["failed"] += n
            code = error_code or "UNKNOWN"
            remote["failed_by_code"][code] = remote["failed_by_code"].get(code, 0) + n
        f = features.setdefault(feature, {"feature": feature, "settled_usd": 0.0, "attempts": 0})
        f["settled_usd"] += usd
        f["attempts"] += ran
        e = engines.setdefault(engine, {"engine": engine, "adapter_type": adapter, "settled_usd": 0.0, "attempts": 0})
        e["settled_usd"] += usd
        e["attempts"] += ran
        tier = tier or "standard"
        remote["by_service_tier"][tier] = remote["by_service_tier"].get(tier, 0.0) + usd
    remote["settled_usd"] = _usd(remote["settled_usd"])
    remote["in_flight_usd"] = _usd(remote["in_flight_usd"])
    remote["by_service_tier"] = {t: _usd(v) for t, v in remote["by_service_tier"].items()}
    remote["failed_by_code"] = dict(sorted(remote["failed_by_code"].items(), key=lambda kv: (-kv[1], kv[0])))
    remote["by_feature"] = sorted(({**f, "settled_usd": _usd(f["settled_usd"])} for f in features.values()),
                                  key=lambda f: (-f["settled_usd"], -f["attempts"], f["feature"]))
    remote["by_engine"] = sorted(({**e, "settled_usd": _usd(e["settled_usd"])} for e in engines.values()),
                                 key=lambda e: (e["adapter_type"] == "local", -e["settled_usd"], e["engine"]))
    for bucket, usd in db.query(u.c.bucket, func.sum(amount_settled)).filter(settled).group_by(u.c.bucket).all():
        day = _day(bucket)
        point = series.get(_bucket_key(day, granularity)) if day else None
        if point is not None:
            point["remote_usd"] += _float(usd)
    for point in series.values():
        point["remote_usd"] = _usd(point["remote_usd"])

    # 11: keys last used in the period (a job does not record its key)
    keys_used = (db.query(func.count(APIKey.id))
                 .filter(APIKey.user_id == user_id, APIKey.last_used_at >= period["start_utc"],
                         APIKey.last_used_at < period["end_utc"]).scalar())

    return {
        "user_id": user_id,
        "from": period["from"].isoformat(),
        "to": period["to"].isoformat(),
        "granularity": granularity,
        "tz": period["tz"],
        "utc_offset_minutes": period["utc_offset_minutes"],
        "generated_at": now.isoformat(),
        "lifetime": {"jobs_total": _int(count), "first_job_at": _iso(_as_datetime(first)),
                     "last_job_at": _iso(_as_datetime(last))},
        "totals": totals,
        "by_kind": [by_kind[k] for k in KINDS],
        "by_operation": sorted(by_operation.values(),
                               key=lambda o: (KINDS.index(o["kind"]), -o["jobs"], o["operation"])),
        "by_source_type": by_source,
        "by_service_tier": by_tier,
        "by_project": by_project,
        "series": [series[key] for key in keys],
        "remote": remote,
        "api_keys": {"used_in_period": _int(keys_used)},
    }
