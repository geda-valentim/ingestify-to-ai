"""
The sweeper: recovers routed items through the backlog, never through broker
redelivery (spec 0003, Appendix E). Every action is conditional, so two sweepers
(the dispatcher's and the API watchdog's) cannot double up.

    local `reserved`, never published, for 60 s       -> publish the local task
    local `reserved` for local_claim_timeout_seconds    -> `released`; the subject goes back
      after being published (default 120)                  to `waiting` (no attempt counted)
    local `running` without a heartbeat for             -> job COMPLETED: settled/succeeded;
      local_stale_seconds (default 90)                     otherwise settled/lost (US$ 0,
                                                           counts) and back to the backlog
    `probing` for 60 s                                  -> republish probe_media (3 tries,
                                                           then `waiting` without a duration)
    vision request `reserved`, never published, 60 s    -> `released` (the API request that placed
                                                           it is gone; there is no backlog)

Remote rows (slice 4a) are never settled while their call may still finish -
the sweeper only republishes execute_remote, whose next holder resumes the
recorded call (or cancels it past its deadline):

    remote `reserved`, never published, for 60 s       -> publish execute_remote
    remote `reserved` with no claim for 5 min           -> republish; after 3 -> `released`
    remote `spawning`/`running` silent for 120 s        -> republish (republish_count++)
    remote `running` past deadline_at + 60 s            -> cancel_remote on the control lane
    remote with republish_count >= 5 and still silent   -> settled/lost charging the whole
                                                           reservation; back to the backlog
    `benchmark` rows silent for 15 min (CLI died)        -> settled/lost charging the reservation

The backlog of every active route, whatever kept an item there (no engine, no room,
a reservation, skips):

    `waiting`/`probing` longer than the route's         -> failed QUEUE_WAIT_EXCEEDED (Redis
      max_wait_seconds (default 6 h)                       mirror, purge_source, webhook)
    oldest item waiting longer than                     -> alert backlog_stalled, at most once
      ENGINES_BACKLOG_ALERT_MINUTES (default 30)           per feature per hour

With service tiers on (spec 0025 CA12) the limit is the item's tier's
(FeatureRoute.tiers, else flex 12 h and the route's for the others), and both reads
run tier by tier: hours-old flex items, still within their limit, never fill the
batch and hide a standard item past its own. The alert horizon of a tier whose limit
is longer than the route's grows with it (flex: 12 h / 6 h -> 60 min), and each tier
has its own hourly dedup: a flex alert never silences a standard or priority stall.

The wait counts from the latest of: the row's enqueue, the end of its last attempt
(a requeued item starts waiting again) and its backoff (not_before).

A redelivered message of an item handled here finds its row out of `reserved`
and is acknowledged without running.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import exists, func, or_, update
from sqlalchemy.orm import Session

from shared import service_tiers
from shared.config import get_settings
from shared.engines import alerts, dispatch, ledger, routing
from shared.models import Engine, EngineUsage, JobDispatch

logger = logging.getLogger(__name__)

PUBLISH_AFTER_SECONDS = 60
PROBE_RETRY_SECONDS = 60
PROBE_MAX_TRIES = 3
LOCAL_CLAIM_TIMEOUT_SECONDS = 120
LOCAL_STALE_SECONDS = 90
REMOTE_UNCLAIMED_SECONDS = 300
REMOTE_UNCLAIMED_REPUBLISH = 3
REMOTE_SILENT_SECONDS = 120
REMOTE_MAX_REPUBLISH = 5
REMOTE_CANCEL_GRACE_SECONDS = 60
BENCHMARK_STALE_SECONDS = 900  # the benchmark CLI heartbeats its rows every 15 s
QUEUE_WAIT_EXCEEDED = "QUEUE_WAIT_EXCEEDED"
WAIT_BATCH = 200  # oldest backlog rows examined per feature and sweep
STARTED_ATTEMPT = ("spawning", "running", "settled")  # `released` was never claimed: not an attempt
BACKLOG_ALERT_EVERY_SECONDS = 3600
BACKLOG_ALERT_KEY = "engines:backlog_alert:{feature}"  # SET NX EX: one alert per feature per hour
# Service tiers on: priority and flex dedup apart (standard keeps the key above)
BACKLOG_ALERT_TIER_KEY = "engines:backlog_alert:{feature}:{tier}"


def _session(session_factory) -> Session:
    if session_factory is not None:
        return session_factory()
    from shared.database import SessionLocal
    return SessionLocal()


def sweep(*, celery, session_factory=None, now: Optional[datetime] = None, redis_client=None) -> Dict[str, int]:
    now = now or datetime.utcnow()
    counts = {"published": 0, "released": 0, "lost": 0, "succeeded": 0, "probes": 0, "remote_republished": 0,
              "remote_cancelled": 0, "benchmarks_lost": 0, "wait_exceeded": 0, "backlog_alerts": 0}
    changes = []
    db = _session(session_factory)
    try:
        local = {e.id: e for e in db.query(Engine).filter(Engine.adapter_type == "local")}
        if local:
            _publish_unpublished(db, celery, session_factory, local, now, counts)
            for engine in local.values():
                config = engine.config or {}
                claim_timeout = config.get("local_claim_timeout_seconds", LOCAL_CLAIM_TIMEOUT_SECONDS)
                stale = config.get("local_stale_seconds", LOCAL_STALE_SECONDS)

                unclaimed = [u for u, in db.query(EngineUsage.id).filter(
                    EngineUsage.engine_id == engine.id, EngineUsage.kind == "job", EngineUsage.status == "reserved",
                    EngineUsage.published_at.isnot(None),
                    EngineUsage.published_at < now - timedelta(seconds=claim_timeout))]
                for usage_id in unclaimed:
                    released, change = ledger.release(usage_id, session_factory=session_factory, now=now)
                    if released:
                        counts["released"] += 1
                        changes.append(change)
                        logger.warning(f"[ENGINES] Usage {usage_id} not claimed within {claim_timeout}s: "
                                       f"released, its item is back in the backlog")

                dead = [u for u, in db.query(EngineUsage.id).filter(
                    EngineUsage.engine_id == engine.id, EngineUsage.kind == "job", EngineUsage.status == "running",
                    EngineUsage.heartbeat_at < now - timedelta(seconds=stale))]
                for usage_id in dead:
                    outcome, change = ledger.mark_lost(usage_id, stale_before=now - timedelta(seconds=stale),
                                                       session_factory=session_factory, now=now)
                    if outcome:
                        counts["succeeded" if outcome == "succeeded" else "lost"] += 1
                        changes.append(change)
                        logger.warning(f"[ENGINES] Usage {usage_id}: no heartbeat for {stale}s -> {outcome}")
        db.commit()
        remote_ids = [e for e, in db.query(Engine.id).filter(Engine.adapter_type != "local")]
        db.commit()
        if remote_ids:
            _sweep_remote(db, celery, session_factory, remote_ids, now, counts, changes)
        _republish_probes(db, celery, now, counts)
        _sweep_benchmarks(db, now, counts)
        try:
            _normalize_requeued(db)
        except Exception as e:  # ordering only: never at the cost of the rest of the sweep
            db.rollback()
            logger.error(f"[ENGINES] Requeue priority check failed: {type(e).__name__}: {e}")
        try:
            redis_client = _backlog_waits(db, now, counts, changes, redis_client)
        except Exception as e:  # never at the cost of the rest of the sweep (its changes are mirrored below)
            db.rollback()
            logger.error(f"[ENGINES] Backlog wait check failed: {type(e).__name__}: {e}")
    finally:
        db.close()

    if redis_client is None and any(changes):
        try:
            from shared.redis_client import get_redis_client
            redis_client = get_redis_client()
        except Exception:
            redis_client = None
    for change in changes:
        ledger.apply_job_change(redis_client, change)
    if counts["released"] or counts["lost"]:
        dispatch.kick(celery, redis_client)
    return counts


def _duration(seconds: float) -> str:
    """6 h, 90 min: the same in English and Portuguese"""
    if seconds >= 3600:
        return f"{seconds / 3600:.3g} h"
    return f"{max(round(seconds / 60), 1)} min"


def _waiting_since(db: Session, rows: List[JobDispatch]) -> Dict[int, datetime]:
    """
    Since when each backlog row has been waiting: the latest of its enqueue, the end
    of its subject's last attempt that actually started and its backoff. Without the
    attempt a requeued item that ran for hours would read as having waited all that
    time. A reservation released unclaimed (`released`: no worker ever took it) is
    not an attempt and never resets the clock, or an item bouncing placed -> released
    would never time out. One grouped read for the rows that were placed before;
    none when no row was.
    """
    placed = [d for d in rows if d.placements]
    last_attempt: Dict[Tuple[str, str], datetime] = {}
    if placed:
        ended = func.max(func.coalesce(EngineUsage.finished_at, EngineUsage.created_at))
        for subject_type, subject_id, at in (
                db.query(EngineUsage.subject_type, EngineUsage.subject_id, ended)
                .filter(EngineUsage.kind == "job", EngineUsage.status.in_(STARTED_ATTEMPT),
                        EngineUsage.subject_id.in_({d.subject_id for d in placed}))
                .group_by(EngineUsage.subject_type, EngineUsage.subject_id)):
            if at is not None:
                last_attempt[(subject_type, subject_id)] = at
    since = {}
    for d in rows:
        moments = [d.enqueued_at, last_attempt.get((d.subject_type, d.subject_id)), d.not_before]
        since[d.id] = max(m for m in moments if m is not None)
    return since


def _waiting_before(db: Session, feature: str, horizon: datetime, tier: Optional[str] = None) -> List[JobDispatch]:
    """
    The oldest WAIT_BATCH backlog rows of `feature` waiting since before `horizon`,
    selected by their effective wait (_waiting_since) in SQL: enqueued, out of
    backoff and with no started attempt of their subject ending, before the horizon.
    A row whose wait restarted (a recent attempt, a backoff) is not selected, so it
    never fills the batch and hides later rows that are past the horizon.
    `tier` (service tiers on) reads only that tier's rows, for the same reason.
    """
    restarted = exists().where(
        EngineUsage.subject_type == JobDispatch.subject_type, EngineUsage.subject_id == JobDispatch.subject_id,
        EngineUsage.kind == "job", EngineUsage.status.in_(STARTED_ATTEMPT),
        func.coalesce(EngineUsage.finished_at, EngineUsage.created_at) > horizon)
    q = (db.query(JobDispatch)
         .filter(JobDispatch.feature == feature, JobDispatch.state.in_(("probing", "waiting")),
                 JobDispatch.enqueued_at <= horizon,
                 or_(JobDispatch.not_before.is_(None), JobDispatch.not_before <= horizon),
                 ~restarted))
    if tier is not None:
        q = q.filter(JobDispatch.service_tier == tier)
    return q.order_by(JobDispatch.enqueued_at, JobDispatch.id).limit(WAIT_BATCH).all()


def _backlog_waits(db: Session, now: datetime, counts: Dict[str, int], changes: list, redis_client):
    """
    The backlog of every active route: items waiting longer than the route's limit
    fail for good (QUEUE_WAIT_EXCEEDED), through the same path as every terminal
    backlog failure (ledger.fail_dispatch; the caller mirrors the change to Redis,
    which also applies purge_source; the job's webhook fires on its status change).
    The oldest item left waiting past ENGINES_BACKLOG_ALERT_MINUTES raises one alert
    per feature per hour (per feature and tier with service tiers on, each tier with
    its own horizon: _alert_horizon). Returns the Redis client it may have opened.

    Per feature: two reads of at most WAIT_BATCH rows selected by their effective
    wait (past the limit, then past the alert horizon), each with one grouped read
    when some of them ran before (per tier, with service tiers on). Never on the
    dispatcher's tick.
    """
    alert_after = max(get_settings().engines_backlog_alert_minutes, 1) * 60
    # Service tiers off: one pass over the whole backlog with the route's limit, as before
    tiers = service_tiers.TIERS if service_tiers.enabled() else (None,)
    for route in routing.load_routes(db):
        if not route.active:
            continue  # a draining route hands its backlog back to today's path
        for tier in tiers:
            limit = route.tier_wait_limit_seconds(tier) if tier else route.wait_limit_seconds
            _fail_expired(db, route, tier, limit, now, counts, changes)
            horizon = _alert_horizon(alert_after, limit, route.wait_limit_seconds)
            if horizon >= limit:
                continue  # every item past the alert horizon has just failed
            stalled = _waiting_before(db, route.feature, now - timedelta(seconds=horizon), tier)
            since = _waiting_since(db, stalled) if stalled else {}
            db.commit()
            oldest = max(((now - since[d.id]).total_seconds() for d in stalled), default=0.0)
            if oldest >= horizon:
                redis_client = _alert_stalled(db, route, oldest, limit, horizon, now, counts, redis_client, tier)
    return redis_client


def _alert_horizon(alert_after: int, limit: int, route_limit: int) -> int:
    """
    How long an item of a tier waits before it is a stall worth an alert (CA12):
    ENGINES_BACKLOG_ALERT_MINUTES, grown in proportion for a tier allowed to wait
    longer than the route (flex: 12 h of 6 h, so 60 min instead of 30). Never shorter:
    a tier with a tighter limit is alerted as every other.
    """
    if limit <= route_limit:
        return alert_after
    return int(alert_after * limit / route_limit)


def _fail_expired(db: Session, route, tier: Optional[str], limit: int, now: datetime, counts: Dict[str, int],
                  changes: list) -> None:
    """Fail the backlog items (of `tier`, or all with tiers off) that waited longer than `limit`"""
    from shared import error_catalog

    expired = _waiting_before(db, route.feature, now - timedelta(seconds=limit), tier)
    since = _waiting_since(db, expired) if expired else {}
    # The versions read with `since`: each commit below expires the rows, so a later
    # `d.version` would be the refreshed one of an item requeued in between (its wait
    # restarted) and the failure would pass against it. The selected version fails the CAS.
    selected = [(d, d.id, d.version) for d in expired]
    for d, dispatch_id, version in selected:
        waited = (now - since[dispatch_id]).total_seconds()
        if waited < limit:
            continue  # an attempt ended in between: waiting again
        message = error_catalog.describe(QUEUE_WAIT_EXCEEDED, limit=_duration(limit))[0]
        change = ledger.fail_dispatch(db, d, QUEUE_WAIT_EXCEEDED, message, now,
                                      from_states=("probing", "waiting"), version=version)
        db.commit()
        if change:
            counts["wait_exceeded"] += 1
            changes.append(change)
            logger.warning(f"[ENGINES] {route.feature} item {d.id} (job {d.job_id}"
                           f"{f', {tier}' if tier else ''}) waited "
                           f"{_duration(waited)} in the backlog (limit {_duration(limit)}, state {d.state}, "
                           f"placements {d.placements}, skips {d.skip_count}, reserved "
                           f"{d.blocked_engine_id or 'nothing'}): failed {QUEUE_WAIT_EXCEEDED}")
    db.commit()


def _alert_stalled(db: Session, route, oldest: float, limit: int, alert_after: int, now: datetime,
                   counts: Dict[str, int], redis_client, tier: Optional[str] = None):
    """
    One backlog_stalled alert per feature per hour (Redis SET NX EX); the warning is
    always logged. With service tiers on, priority and flex keep their own hour
    (BACKLOG_ALERT_TIER_KEY), so the flex items of a bulk run never take the hour a
    standard or priority stall needs; standard keeps the key of every alert before.
    """
    waiting = db.query(func.count(JobDispatch.id)).filter(
        JobDispatch.feature == route.feature, JobDispatch.state.in_(("probing", "waiting"))).scalar() or 0
    db.commit()
    if redis_client is None:
        try:
            from shared.redis_client import get_redis_client
            redis_client = get_redis_client()
        except Exception:
            redis_client = None
    try:
        key = (BACKLOG_ALERT_KEY.format(feature=route.feature) if tier in (None, service_tiers.STANDARD)
               else BACKLOG_ALERT_TIER_KEY.format(feature=route.feature, tier=tier))
        first = redis_client.client.set(key, now.isoformat(), nx=True, ex=BACKLOG_ALERT_EVERY_SECONDS)
    except Exception as e:  # cannot deduplicate: stay quiet rather than alert every 30 s
        logger.warning(f"[ENGINES] backlog_stalled alert of {route.feature} skipped, Redis unavailable "
                       f"({type(e).__name__}): the oldest backlog item has waited {_duration(oldest)}")
        return redis_client
    if first:
        logger.warning(f"[ENGINES] {route.feature}: the oldest backlog item has waited {_duration(oldest)} "
                       f"({waiting} waiting; alert after {_duration(alert_after)}, fail after {_duration(limit)})")
        counts["backlog_alerts"] += 1
        details = {"feature": route.feature, "oldest_wait_seconds": round(oldest), "waiting": waiting,
                   "alert_after_seconds": alert_after, "max_wait_seconds": limit}
        if tier not in (None, service_tiers.STANDARD):
            # Service tiers on: the limit above is this tier's (CA12). Absent = standard,
            # the payload of every alert before service tiers
            details["service_tier"] = tier
        alerts.alert(alerts.BACKLOG_STALLED, None,
                     f"{route.feature}: the oldest backlog item{f' ({tier})' if tier else ''} has waited "
                     f"{_duration(oldest)}; items fail after {_duration(limit)}",
                     details, now=now)
    return redis_client


def _normalize_requeued(db: Session) -> int:
    """
    Backlog rows an image from before spec 0025 handed back with priority 0 (its
    ledger.requeue; a rolling deploy or a rollback window) get their tier's requeue
    priority (2/4/6, CA8b). Left at 0, a flex row would sort ahead of every priority
    item once service tiers are on. Nothing else writes below 2; one UPDATE that
    matches nothing on every sweep after the old image is gone. The row's version is
    not bumped: only the order changes, and a placement in flight must not conflict.
    """
    from sqlalchemy import case

    n = db.execute(
        update(JobDispatch)
        .where(JobDispatch.priority < min(service_tiers.requeue_priority_of(t) for t in service_tiers.TIERS),
               JobDispatch.state.in_(("probing", "waiting")))
        .values(priority=case(*((JobDispatch.service_tier == t, service_tiers.requeue_priority_of(t))
                                for t in (service_tiers.PRIORITY, service_tiers.FLEX)),
                              else_=service_tiers.requeue_priority_of(service_tiers.STANDARD)))
        .execution_options(synchronize_session=False)).rowcount
    db.commit()
    if n:
        logger.info(f"[ENGINES] {n} backlog rows requeued by an older image moved to their tier's requeue priority")
    return n


def _sweep_benchmarks(db: Session, now: datetime, counts: Dict[str, int]) -> None:
    """
    A benchmark whose CLI died stops heartbeating; its ephemeral app went with it
    (the provider stops an ephemeral app when its client disconnects). Settle it
    `lost`, charging the whole reservation on a remote engine (conservative, like a
    lost remote attempt) so the money is not held forever.
    """
    rows = db.query(EngineUsage).filter(
        EngineUsage.kind == "benchmark", EngineUsage.status.in_(ledger.IN_FLIGHT),
        EngineUsage.heartbeat_at < now - timedelta(seconds=BENCHMARK_STALE_SECONDS)).all()
    for usage in rows:
        charge = usage.reserved_usd if usage.rate_usd_per_s and usage.rate_usd_per_s > 0 else 0
        n = db.execute(update(EngineUsage).where(EngineUsage.id == usage.id, EngineUsage.status == usage.status,
                                                 EngineUsage.heartbeat_at == usage.heartbeat_at)
                       .values(status="settled", outcome="lost", actual_usd=charge, cost_basis="reserved",
                               finished_at=now, error_code="BENCHMARK_LOST")
                       .execution_options(synchronize_session=False)).rowcount
        db.commit()
        if n:
            counts["benchmarks_lost"] += 1
            logger.warning(f"[ENGINES] Benchmark usage {usage.id} silent for {BENCHMARK_STALE_SECONDS}s: "
                           f"settled lost, charged US$ {charge}")


def _publish_unpublished(db: Session, celery, session_factory, local: Dict[str, Engine], now: datetime,
                         counts: Dict[str, int]) -> None:
    """A reservation whose publish never happened (crash, broker hiccup between commit and send)"""
    rows = db.query(EngineUsage).filter(
        EngineUsage.engine_id.in_(list(local)), EngineUsage.kind == "job", EngineUsage.status == "reserved",
        EngineUsage.published_at.is_(None),
        EngineUsage.created_at < now - timedelta(seconds=PUBLISH_AFTER_SECONDS)).all()
    for usage in rows:
        if usage.subject_type == "vision_request":
            # Placed inline by an API request that never sent it (it crashed in between):
            # nobody is waiting for it any more, so give the slot back
            if ledger.release(usage.id, error_code="NEVER_PUBLISHED", session_factory=session_factory, now=now)[0]:
                counts["released"] += 1
            continue
        d = db.query(JobDispatch).filter(JobDispatch.subject_type == usage.subject_type,
                                         JobDispatch.subject_id == usage.subject_id).first()
        if d is None or d.usage_id != usage.id:
            continue
        claimed = db.execute(
            update(EngineUsage).where(EngineUsage.id == usage.id, EngineUsage.status == "reserved",
                                      EngineUsage.published_at.is_(None))
            .values(published_at=now, republish_count=EngineUsage.republish_count + 1)
            .execution_options(synchronize_session=False)).rowcount
        db.commit()
        if not claimed:
            continue
        try:
            dispatch.publish_local(celery, d.feature, d.payload, usage.id)
            counts["published"] += 1
        except Exception as e:  # the claim timeout releases it if this never arrives
            logger.error(f"[ENGINES] Could not publish usage {usage.id}: {e}")


def _republish_probes(db: Session, celery, now: datetime, counts: Dict[str, int]) -> None:
    rows = db.query(JobDispatch).filter(
        JobDispatch.state == "probing",
        JobDispatch.updated_at < now - timedelta(seconds=PROBE_RETRY_SECONDS)).limit(100).all()
    for d in rows:
        payload = dict(d.payload or {})
        tries = int(payload.get("probe_tries", 0)) + 1
        payload["probe_tries"] = tries
        if tries > PROBE_MAX_TRIES:
            # Give up measuring: the item can still run on local steps (remote ones need a duration)
            ledger.cas_dispatch(db, d, ("probing",), now, state="waiting", payload=payload)
            db.commit()
            dispatch.kick(celery)
            continue
        if not ledger.cas_dispatch(db, d, ("probing",), now, payload=payload):
            db.rollback()
            continue
        db.commit()
        try:
            celery.send_task(dispatch.PROBE_TASK, args=[d.id], queue=get_settings().dispatch_queue)
            counts["probes"] += 1
        except Exception as e:
            logger.error(f"[ENGINES] Could not republish the probe of item {d.id}: {e}")


def _send_remote(celery, task: str, usage_id: int, queue: str) -> bool:
    try:
        celery.send_task(task, args=[usage_id], queue=queue)
        return True
    except Exception as e:
        logger.error(f"[ENGINES] Could not send {task} for usage {usage_id}: {e}")
        return False


def _mark_sent(db: Session, usage: EngineUsage, now: datetime, **extra) -> bool:
    """Conditional bump of a row about to be (re)published: two sweepers never both send"""
    n = db.execute(update(EngineUsage)
                   .where(EngineUsage.id == usage.id, EngineUsage.status == usage.status,
                          EngineUsage.republish_count == usage.republish_count)
                   .values(published_at=now, **extra).execution_options(synchronize_session=False)).rowcount
    db.commit()
    return n == 1


def _sweep_remote(db: Session, celery, session_factory, remote_ids, now: datetime, counts: Dict[str, int],
                  changes: list) -> None:
    from workers.engines.remote import CANCEL_TASK, EXECUTE_TASK

    settings = get_settings()
    rows = db.query(EngineUsage).filter(EngineUsage.engine_id.in_(remote_ids), EngineUsage.kind == "job",
                                        EngineUsage.status.in_(("reserved", "spawning", "running"))).all()
    db.commit()
    for usage in rows:
        if usage.status == "reserved":
            if usage.published_at is None and usage.created_at < now - timedelta(seconds=PUBLISH_AFTER_SECONDS):
                if _mark_sent(db, usage, now, republish_count=EngineUsage.republish_count + 1) and \
                        _send_remote(celery, EXECUTE_TASK, usage.id, settings.remote_queue):
                    counts["published"] += 1
            elif usage.published_at is not None and \
                    usage.published_at < now - timedelta(seconds=REMOTE_UNCLAIMED_SECONDS):
                if usage.republish_count >= REMOTE_UNCLAIMED_REPUBLISH:
                    released, change = ledger.release(usage.id, error_code="REMOTE_UNCLAIMED",
                                                      session_factory=session_factory, now=now)
                    if released:
                        counts["released"] += 1
                        changes.append(change)
                        logger.warning(f"[ENGINES] Remote usage {usage.id} never claimed (is worker-remote up?): "
                                       f"released, its item is back in the backlog")
                elif _mark_sent(db, usage, now, republish_count=EngineUsage.republish_count + 1) and \
                        _send_remote(celery, EXECUTE_TASK, usage.id, settings.remote_queue):
                    counts["remote_republished"] += 1
            continue

        silent = usage.heartbeat_at is None or usage.heartbeat_at < now - timedelta(seconds=REMOTE_SILENT_SECONDS)
        resent_recently = usage.published_at is not None and \
            usage.published_at >= now - timedelta(seconds=REMOTE_SILENT_SECONDS)
        cancel_after = usage.deadline_at + timedelta(seconds=REMOTE_CANCEL_GRACE_SECONDS) if usage.deadline_at else None
        if usage.status == "running" and cancel_after is not None and now > cancel_after:
            # published_at doubles as "cancel sent at": once per REMOTE_SILENT_SECONDS
            cancel_sent = usage.published_at is not None and usage.published_at > cancel_after and resent_recently
            if not cancel_sent and _mark_sent(db, usage, now) and \
                    _send_remote(celery, CANCEL_TASK, usage.id, settings.remote_ctl_queue):
                counts["remote_cancelled"] += 1
                logger.warning(f"[ENGINES] Remote usage {usage.id} is past its deadline: cancel requested")
        if not silent or resent_recently:  # a live holder settles it; a dead one needs a new executor
            continue
        if usage.republish_count >= REMOTE_MAX_REPUBLISH:
            outcome, change = ledger.settle_remote_lost(usage.id, session_factory=session_factory, now=now)
            if outcome:
                counts["succeeded" if outcome == "succeeded" else "lost"] += 1
                changes.append(change)
                logger.error(f"[ENGINES] ALERT remote usage {usage.id}: no executor after {usage.republish_count} "
                             f"republishes -> {outcome}, reservation charged in full")
            continue
        if _mark_sent(db, usage, now, republish_count=EngineUsage.republish_count + 1) and \
                _send_remote(celery, EXECUTE_TASK, usage.id, settings.remote_queue):
            counts["remote_republished"] += 1
            logger.warning(f"[ENGINES] Remote usage {usage.id} silent for {REMOTE_SILENT_SECONDS}s: republished")
