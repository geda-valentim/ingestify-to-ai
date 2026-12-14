"""
The dispatcher: places backlog items on engines by each feature's route
(spec 0003, section 4.4).

One tick, as the leader of the epoch-fenced lease:

    for each feature with an active route:
      candidates = head 20 `waiting` (not_before passed) UNION head 20 that may go
                   remote, in FIFO order (priority, enqueued_at) - so items that
                   can only run locally never hide the ones the cloud could take
      for each candidate:
        for each step, in order, whose conditions hold for it:
          for each engine of the step, in the group's order:
            eligible? (active, healthy, deployed, not excluded, fits max_media_seconds,
                       remote => the item may go remote and its user's spend limit is
                       not 0, not reserved by an earlier blocking candidate)
            under the engine's row lock: in_flight < capacity and the money fits
            -> reserve (engine_usage), CAS waiting->assigned, COMMIT, then publish
        nothing fits -> unplaceable_since; on_no_engine=fail fails it after a while
      skip rule (R7): an earlier candidate passed over while a later one took engine
        M counts a skip only if it could run on M once M's work settled; at 10 it
        reserves M (blocked_engine_id) - every other candidate of the tick, requeued
        ones included, stops going to M; others go on. A reservation
        that has not placed its item after 30 more skips or 30 minutes is released
    routes being removed (`draining`) hand their backlog back to today's path

Service tiers (spec 0025), only with ENGINE_SERVICE_TIERS_ENABLED (read once per
tick); with the flag off every line below is skipped and the route runs as before,
except that a step whose `tiers` leave standard out (flex only, spec 0026 CA2) is
skipped for every item, never applied to all:

    order          priority 3 < standard 5 < flex 7 (submit), requeued at the tier's
                   priority - 1 (ledger.requeue, flag or not)
    candidates     + up to 4 x (capacity + Q) flex items that may go remote, when
                   the faster tiers fill the head
    a step         its `tiers` must hold the item's tier (else refusal "tier");
                   its `when` is tier_rules[tier].when, else the step's base `when`
    min_backlog    items waiting of the same or a faster tier, counted at tick start;
                   placing a tier-N item lowers the counts of N and the slower tiers
    reservations   judged by the holder's tier's steps and rules (R7), and never
                   hold an engine against an item of a faster tier
    user cap       spend weighted by each tier's cap_weight (budget.user_committed_weighted),
                   estimate x the item's cap_weight
    flex bursts    on a remote step with tier_rules.flex.remote_queue_ahead = Q > 0, by
                   class: a flex item fits while in_flight(all) < capacity + Q, any other
                   while in_flight(not flex) < capacity, so flex in flight never makes a
                   faster tier "full"; only the other tiers set or clear full_since; a
                   flex item's reservation (and so its deadline) adds Q x image_seconds

Capacity is configured slots minus in-flight ledger rows (reserved/spawning/running,
fallback rows included) - never heartbeats. Heartbeats only decide health. A local
engine also takes its queue-ahead (capacity.queue_ahead): items published to the
feature's Celery queue beyond the running slots, so its workers never idle between
items while the backlog has work.

Ticks of one worker-dispatch container are serialized (run_serialized): the lease
holder is the container, so whichever prefork child receives a tick can lead, and a
tick that finds another running asks it for one more round instead of being lost.
"""

import logging
import socket
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Callable, Dict, List, Optional, Set, Tuple

from sqlalchemy import func, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from shared import service_tiers
from shared.engines import budget, dispatch, feature_health, ledger, pricing, routing, user_limits
from shared.engines.capacity import bindings, deploy_state, placement_limit
from shared.engines.store import in_flight
from shared.models import AdminAudit, Engine, EngineFeatureState, EngineUsage, FeatureRoute, JobDispatch
from workers.engines import executors, lease

logger = logging.getLogger(__name__)

HEAD = 20
SKIP_LIMIT = 10
# Safety net of a reservation (blocked_engine_id) that does not place its item.
# Skips keep counting while an item holds a reservation: each one is a later item
# placed on an engine this one could run on. 30 more skips (three times what earned
# the reservation) mean the engines kept freeing up and this item still was not
# placed. 30 minutes matches the backlog alert and is far above the routed
# transcriptions seen so far (production, last 30 days: about 2 s on average, 18 s
# at most - short clips, so not a bound for long media). Releasing early for a long
# job is harmless: the item loses no place in the queue, the engine just stops being
# held for it, and it earns a new reservation after 10 more skips.
RESERVATION_MAX_SKIPS = 30
RESERVATION_MAX_SECONDS = 1800
DRAIN_BATCH = 100
BAD_HEALTH = ("unhealthy", "exhausted", "degraded")
LOCAL_UNHEALTHY_AFTER_SECONDS = 180
# The media of a remote item travels in the call (MinIO is not reachable from the
# provider): larger files stay on local steps. Overridable per engine (max_input_bytes)
DEFAULT_MAX_INPUT_BYTES = 512 * 1024 * 1024

# Refusals that only mean "not now": they never make an item unplaceable
TRANSIENT_REFUSALS = {"full", "conditions", "blocked", "conflict"}
MONEY_REFUSALS = {"budget", "spend_cap", "user_cap"}

# This process's leadership, kept between ticks (prefork: one per child)
_leadership: Dict[str, int] = {}


class Fenced(Exception):
    """Our epoch is no longer current: another leader took over; stop writing"""


@dataclass
class TickResult:
    led: bool = False
    epoch: Optional[int] = None
    placed: List[Tuple[int, str, int]] = field(default_factory=list)  # (dispatch id, engine slug, step)
    failed: List[int] = field(default_factory=list)
    drained: List[int] = field(default_factory=list)
    job_changes: list = field(default_factory=list)


@dataclass
class _Tick:
    celery: object
    session_factory: object
    epoch: int
    placed_by: str
    now: datetime
    local_only: bool
    alive: Callable[[str], Optional[int]]
    result: TickResult
    local_unhealthy: Dict[Tuple[str, str], bool] = field(default_factory=dict)
    # A remote engine whose app of this feature is blocked (feature_health), read once per tick
    feature_unhealthy: Dict[Tuple[str, str], bool] = field(default_factory=dict)
    # engines.remote.use of each item's user, decided at most once per tick (spec 0014 §4.6)
    remote_use: Dict[Optional[str], bool] = field(default_factory=dict)
    # users.remote_spend_limit_usd of each item's user, read at most once per tick
    spend_override: Dict[Optional[str], Optional[Decimal]] = field(default_factory=dict)
    # ENGINE_SERVICE_TIERS_ENABLED, read once per tick (spec 0025): off = tiers ignored
    tiers_on: bool = False
    # Tier rank of each candidate holding a reservation (blocked_engine_id): a
    # reservation never holds an engine against a faster tier (CA10b)
    holder_rank: Dict[int, int] = field(default_factory=dict)
    # placement_limit of each (engine, feature), read once per tick: a colab engine's
    # depends on its session record in Redis (spec 0026), never read under a row lock
    limits: Dict[Tuple[str, str], int] = field(default_factory=dict)


def _placement_limit(tick: _Tick, engine: Engine, feature: str, binding) -> int:
    key = (engine.id, feature)
    if key not in tick.limits:
        tick.limits[key] = placement_limit(engine.adapter_type, feature, binding, engine=engine)
    return tick.limits[key]


@dataclass
class _Backlog:
    """
    The `min_backlog` count of a feature, read once at the start of its tick (CA10).
    Without tiers: every waiting item, as before. With them: the items waiting of
    the item's tier or a faster one, so 500 flex items never push 3 standard ones
    over a standard threshold. Placing an item lowers its tier's raw count, so the
    counts of that tier and of every slower one drop by one.
    """
    total: int
    by_tier: Dict[str, int]
    tiers_on: bool

    def for_item(self, cand: JobDispatch) -> int:
        if not self.tiers_on:
            return self.total
        return self._up_to(service_tiers.rank_of(cand.service_tier))

    def for_step(self, step: dict, cand: JobDispatch) -> int:
        """
        The count the step's `when` for this item is judged with. A rule of the item's
        own tier (tier_rules[tier].when): its tier's count (for_item). The base `when`
        is standard's (§4.3), so it is judged with the count of standard or of the
        item's tier, whichever is slower: on a route saved before service tiers a
        priority item sees the standard items too and is never passed by them (CA2),
        while flex items still never push standard over its threshold (CA10).
        """
        if not self.tiers_on or _tier_rule_when(step, cand):
            return self.for_item(cand)
        return self._up_to(max(service_tiers.rank_of(cand.service_tier),
                               service_tiers.rank_of(service_tiers.STANDARD)))

    def _up_to(self, rank: int) -> int:
        return sum(n for tier, n in self.by_tier.items() if service_tiers.rank_of(tier) <= rank)

    def placed(self, cand: JobDispatch) -> None:
        self.total -= 1
        tier = service_tiers.of(cand.service_tier)
        self.by_tier[tier] = self.by_tier.get(tier, 0) - 1


def _read_backlog(db: Session, feature: str, tiers_on: bool) -> _Backlog:
    if not tiers_on:
        total = db.query(func.count(JobDispatch.id)).filter(
            JobDispatch.feature == feature, JobDispatch.state == "waiting").scalar() or 0
        return _Backlog(total, {}, False)
    by_tier: Dict[str, int] = {}
    for tier, n in (db.query(JobDispatch.service_tier, func.count(JobDispatch.id))
                    .filter(JobDispatch.feature == feature, JobDispatch.state == "waiting")
                    .group_by(JobDispatch.service_tier)):
        by_tier[service_tiers.of(tier)] = by_tier.get(service_tiers.of(tier), 0) + (n or 0)
    return _Backlog(sum(by_tier.values()), by_tier, True)


def _session(session_factory) -> Session:
    if session_factory is not None:
        return session_factory()
    from shared.database import SessionLocal
    return SessionLocal()


# Heartbeats are written every 10 s and only decide health (180 s threshold): a tick
# reuses a count up to this old instead of scanning Redis again. The scan runs inside
# the leader's tick, before any placement, so its cost delays every routed item.
ALIVE_CACHE_SECONDS = 5.0
_alive_cache: Dict[str, Tuple[float, int]] = {}
_alive_lock = threading.Lock()


def reset_alive_cache() -> None:
    with _alive_lock:
        _alive_cache.clear()


def _default_alive(feature: str, clock=time.monotonic) -> Optional[int]:
    """Live local workers of a feature (heartbeats, cached 5 s); None when Redis cannot tell"""
    now = clock()
    with _alive_lock:
        hit = _alive_cache.get(feature)
        if hit and hit[0] > now:
            return hit[1]
    try:
        from shared.engines.liveness import alive
        from shared.redis_client import get_redis_client
        count = len(alive(feature, get_redis_client().client))
    except Exception:
        return None  # never cached: the next tick asks again
    with _alive_lock:
        _alive_cache[feature] = (now + ALIVE_CACHE_SECONDS, count)
    return count


def _lead(db: Session, holder: str, kind: str, now: datetime) -> Optional[int]:
    epoch = _leadership.get(holder)
    if epoch is not None and kind == "dispatcher":
        if lease.renew(db, epoch, holder, kind, now):
            return epoch
        logger.warning(f"[ENGINES] {holder} lost the dispatcher lease (epoch {epoch})")
        _leadership.pop(holder, None)
    epoch = lease.acquire(db, holder, kind, now)
    if epoch is None and kind == "dispatcher":
        # Another prefork child of this container leads: same holder, same epoch. Safe
        # only because the container's ticks never overlap (run_serialized)
        epoch = lease.adopt(db, holder, now)
    if epoch is not None:
        _leadership[holder] = epoch
    return epoch


def dispatcher_holder() -> str:
    """
    The lease holder of worker-dispatch: the container (its hostname), not the
    process. With --concurrency=2 a tick lands on either prefork child; a holder per
    process left every tick of the non-leader child doing nothing.
    """
    return f"dispatcher:{socket.gethostname()}"


def run_tick(*, celery, session_factory=None, holder: Optional[str] = None, kind: str = "dispatcher",
             now: Optional[datetime] = None, local_only: bool = False,
             alive: Optional[Callable[[str], Optional[int]]] = None, redis_client=None,
             only_features: Optional[Set[str]] = None) -> TickResult:
    """
    One dispatcher round. `kind=watchdog` (the API's fallback) takes the lease for
    this round only and places on local steps only (of `only_features`); the rest
    stays in the backlog.
    """
    now = now or datetime.utcnow()
    holder = holder or (dispatcher_holder() if kind == "dispatcher" else f"{kind}:{ledger.holder_id()}")
    result = TickResult()
    db = _session(session_factory)
    try:
        epoch = _lead(db, holder, kind, now)
        if epoch is None:
            return result
        result.led, result.epoch = True, epoch
        tick = _Tick(celery, session_factory, epoch, "watchdog" if kind == "watchdog" else "dispatcher", now,
                     local_only, alive or _default_alive, result, tiers_on=service_tiers.enabled())
        try:
            routes = routing.load_routes(db)
            db.commit()
            for route in routes:
                if route.active and (only_features is None or route.feature in only_features):
                    _place_feature(tick, route)
            _drain(tick, db, {r.feature: r for r in routes})
        except Fenced:
            logger.warning(f"[ENGINES] {holder}: epoch {epoch} superseded mid-tick; nothing more is placed")
            _leadership.pop(holder, None)
        finally:
            if kind == "watchdog":
                lease.release(db, epoch)
                _leadership.pop(holder, None)
    finally:
        db.close()
    _mirror(result.job_changes, redis_client)
    return result


# --- one tick at a time per container ------------------------------------------------

TICK_LOCK_KEY = "engines:tick:lock"
TICK_AGAIN_KEY = "engines:tick:again"
# Longer than dispatch_tick's time_limit (60 s): a running tick never loses the lock.
# A child killed mid-tick (OOM) holds it until it expires; ticks resume after that.
TICK_LOCK_MS = 65_000
# Rounds one task may run for ticks requested while it ticked; then it hands over
TICK_MAX_ROUNDS = 20
TICK_MAX_SECONDS = 30.0


def _release_tick_lock(redis, token: str) -> None:
    held = redis.get(TICK_LOCK_KEY)
    if held is not None and (held.decode() if isinstance(held, bytes) else held) == token:
        redis.delete(TICK_LOCK_KEY)


@dataclass
class SerializedTicks:
    rounds: int = 0
    deferred: bool = False  # another tick was running: it was asked for one more round
    placed: int = 0
    failed: int = 0
    drained: int = 0
    led: bool = False
    epoch: Optional[int] = None


def run_serialized(*, celery, redis=None, tick: Optional[Callable[[], TickResult]] = None,
                   clock=time.monotonic) -> SerializedTicks:
    """
    worker-dispatch's tick: at most one at a time across the container's processes,
    and never lost. A tick that finds another running sets TICK_AGAIN_KEY and returns;
    the running one does one more round for it (rounds coalesce). The lock fails
    closed: without Redis there is no tick (and no broker to deliver one either).
    """
    tick = tick or (lambda: run_tick(celery=celery))
    out = SerializedTicks()
    try:
        if redis is None:
            from shared.redis_client import get_redis_client
            redis = get_redis_client().client
        token = uuid.uuid4().hex
        if not redis.set(TICK_LOCK_KEY, token, nx=True, px=TICK_LOCK_MS):
            redis.set(TICK_AGAIN_KEY, "1", px=TICK_LOCK_MS)
            # The holder may have checked TICK_AGAIN_KEY and released just before the
            # set above: try once more, so the request is never left without a ticker
            if not redis.set(TICK_LOCK_KEY, token, nx=True, px=TICK_LOCK_MS):
                out.deferred = True
                return out
    except Exception as e:
        logger.warning(f"[ENGINES] Tick skipped: the tick lock could not be read ({type(e).__name__})")
        return out
    started = clock()
    try:
        while True:
            redis.delete(TICK_AGAIN_KEY)  # this round serves every request made so far
            result = tick()
            out.rounds += 1
            out.placed += len(result.placed)
            out.failed += len(result.failed)
            out.drained += len(result.drained)
            out.led, out.epoch = result.led, result.epoch
            if not redis.get(TICK_AGAIN_KEY):
                _release_tick_lock(redis, token)
                # A request may land between the check and the release: take it back
                if not redis.get(TICK_AGAIN_KEY) or not redis.set(TICK_LOCK_KEY, token, nx=True, px=TICK_LOCK_MS):
                    return out
            if out.rounds >= TICK_MAX_ROUNDS or clock() - started >= TICK_MAX_SECONDS:
                _release_tick_lock(redis, token)
                dispatch.kick(celery)  # the pending request goes on in a fresh task
                return out
            redis.pexpire(TICK_LOCK_KEY, TICK_LOCK_MS)
    except BaseException:
        try:
            _release_tick_lock(redis, token)
        except Exception:
            pass
        raise


def _mirror(changes, redis_client) -> None:
    if not changes:
        return
    if redis_client is None:
        try:
            from shared.redis_client import get_redis_client
            redis_client = get_redis_client()
        except Exception:
            return
    for change in changes:
        ledger.apply_job_change(redis_client, change)


# --- one feature ---------------------------------------------------------------------


def _candidates(db: Session, feature: str, now: datetime, with_remote: bool, flex_limit: int = 0) -> List[JobDispatch]:
    base = (db.query(JobDispatch)
            .filter(JobDispatch.feature == feature, JobDispatch.state == "waiting",
                    or_(JobDispatch.not_before.is_(None), JobDispatch.not_before <= now))
            .order_by(JobDispatch.priority, JobDispatch.enqueued_at, JobDispatch.id))
    head = base.limit(HEAD).all()
    rows = {d.id: d for d in head}
    if with_remote:
        for d in base.filter(JobDispatch.remote_allowed.is_(True)).limit(HEAD).all():
            rows.setdefault(d.id, d)
    if (flex_limit and len(head) >= HEAD
            and sum(service_tiers.of(d.service_tier) == service_tiers.FLEX for d in rows.values()) < flex_limit):
        # The faster tiers fill the head (spec 0025 §4.7 item 5): without this, flex
        # items that only the remote steps would take wait until the head drains,
        # however idle those steps are. Their own query, bounded by what the remote
        # steps open to flex can hold (4 x (capacity + remote_queue_ahead)). It runs
        # while fewer flex rows than that were read: one or two flex items in the head
        # must not cap a burst at those
        for d in (base.filter(JobDispatch.remote_allowed.is_(True),
                              JobDispatch.service_tier == service_tiers.FLEX).limit(flex_limit).all()):
            rows.setdefault(d.id, d)
    return sorted(rows.values(), key=lambda d: (d.priority, d.enqueued_at, d.id))


def _flex_limit(tick: _Tick, route: routing.RouteSnapshot, engines: Dict[str, Engine]) -> int:
    """How many flex candidates the extra query reads: 4 x (capacity + Q) of the remote steps open to flex"""
    if not tick.tiers_on or tick.local_only:
        return 0
    total = 0
    for step in route.steps:
        if not _tier_allowed(step, service_tiers.FLEX):
            continue
        ahead = routing.flex_queue_ahead(step)
        for engine_id in step["engine_ids"]:
            engine = engines.get(engine_id)
            executor = executors.get(engine.adapter_type) if engine is not None else None
            binding = bindings(engine.config or {}).get(route.feature) if engine is not None else None
            if executor is None or binding is None or not _remote(engine, executor):
                continue
            total += _placement_limit(tick, engine, route.feature, binding) + ahead
    return 4 * total


def _place_feature(tick: _Tick, route: routing.RouteSnapshot) -> None:
    db = _session(tick.session_factory)
    try:
        engines = {e.id: e for e in db.query(Engine).filter(Engine.id.in_(route.engine_ids()))}
        from shared.engine_control.registry import external_data
        with_remote = any(external_data(e.adapter_type) for e in engines.values())
        for engine in engines.values():
            if engine.adapter_type == "local":
                tick.local_unhealthy[(engine.id, route.feature)] = _local_health(tick, db, engine, route.feature)
            else:
                tick.feature_unhealthy[(engine.id, route.feature)] = bool(
                    feature_health.problem(db, engine.id, route.feature, tick.now))
        candidates = _candidates(db, route.feature, tick.now, with_remote, _flex_limit(tick, route, engines))
        if not candidates:
            return
        backlog = _read_backlog(db, route.feature, tick.tiers_on)
        db.commit()

        blocked = _reservations(tick, db, route, candidates, engines)  # engine id -> the candidate holding it
        unplaced: List[JobDispatch] = []
        for cand in candidates:
            placed_on, refusals = _try_place(tick, db, route, cand, engines, backlog, blocked)
            if placed_on is not None:
                backlog.placed(cand)
                for engine_id in [e for e, holder in blocked.items() if holder == cand.id]:
                    del blocked[engine_id]  # placed (there or elsewhere): its reservation is gone
                for earlier in unplaced:
                    _count_skip(tick, db, route, earlier, placed_on, engines, blocked, backlog)
            else:
                unplaced.append(cand)
                _unplaceable(tick, db, route, cand, refusals)
    finally:
        db.close()


def _tier_allowed(step: dict, tier: str) -> bool:
    """A step's `tiers` (spec 0025 CA9): absent = every tier; validation keeps it off local steps"""
    tiers = step.get("tiers")
    return not tiers or tier in tiers


def _step_open(tick: _Tick, step: dict, cand: JobDispatch) -> bool:
    """
    May the item use the step at all, by its `tiers`? With service tiers on, by the
    item's tier (spec 0025 CA9). With them off every item runs as standard, so a step
    whose `tiers` leave standard out (a flex-only step, spec 0026 CA2) is skipped
    for every item: turning the flag off never sends standard work to it.
    """
    if tick.tiers_on:
        return _tier_allowed(step, service_tiers.of(cand.service_tier))
    return _tier_allowed(step, service_tiers.STANDARD)


def _conditions_hold(step: dict, cand: JobDispatch, backlog: int, now: datetime,
                     tiers_on: bool = False) -> Optional[str]:
    """
    Which condition lets the item use this step ("order" without conditions); None if none holds.
    With service tiers on, the item's tier rule (`tier_rules[tier].when`) replaces the
    step's base `when`, which is standard's (spec 0025 §4.3); `backlog` is then the
    count that `when` is judged with (_Backlog.for_step).
    """
    when = (_tier_rule_when(step, cand) if tiers_on else None) or step.get("when") or {}
    if not when:
        return "order"
    if when.get("min_wait_seconds") is not None and (now - cand.enqueued_at).total_seconds() >= when["min_wait_seconds"]:
        return "min_wait"
    if when.get("min_backlog") is not None and backlog >= when["min_backlog"]:
        return "min_backlog"
    return None


def _tier_rule_when(step: dict, cand: JobDispatch) -> Optional[dict]:
    """The `when` of the item's own tier on this step (tier_rules[tier].when), None without one"""
    rule = (step.get("tier_rules") or {}).get(service_tiers.of(cand.service_tier)) or {}
    return rule.get("when") or None


def _excluded(cand: JobDispatch, engine_id: str, now: datetime) -> bool:
    for entry in cand.exclude_engines or []:
        if entry.get("engine_id") != engine_id:
            continue
        until = entry.get("until")
        if until is None or datetime.fromisoformat(until) > now:
            return True
    return False


def _ineligible(tick: _Tick, engine: Engine, cand: JobDispatch, feature: str, blocked: Dict[str, int],
                db: Optional[Session] = None, route=None) -> Optional[str]:
    if engine.status != "active":
        return "paused"
    if engine.health in BAD_HEALTH and (engine.health_until is None or engine.health_until > tick.now):
        return "unhealthy"
    binding = bindings(engine.config or {}).get(feature)
    if binding is None or binding.capacity <= 0:
        return "no_binding"
    executor = executors.get(engine.adapter_type)
    if executor is None:
        return "no_executor"
    state = (executor.deploy_state(engine, feature, binding) if hasattr(executor, "deploy_state")
             else deploy_state(engine.adapter_type, engine.deployments, feature, binding))
    if state in ("needs_redeploy", "not_deployed"):
        return "not_deployed"
    if tick.local_unhealthy.get((engine.id, feature)) or tick.feature_unhealthy.get((engine.id, feature)):
        return "unhealthy"
    if _excluded(cand, engine.id, tick.now):
        return "excluded"
    if db is not None and route is not None and _remote(engine, executor) and not _may_use_remote(tick, db, route, cand):
        # Before every transient refusal ("blocked", "full"): an item that may never
        # use this engine is not waiting for its capacity, on_no_engine decides (CA9).
        return "not_remote_allowed"
    if db is not None and route is not None and executor.remote and _remote_blocked_by_cap(tick, db, route, cand):
        # A user limit of 0: never remote, also before the transient refusals
        return "user_cap"
    from shared.engine_control.registry import external_data
    if external_data(engine.adapter_type) and not cand.remote_allowed:
        return 'not_remote_allowed'
    options = (((cand.payload or {}).get('kwargs') or {}).get('options') or {})
    if feature == 'transcription' and options.get('transcriber_provider') == 'whisperx':
        if executor.remote:
            capabilities = ((engine.deployments or {}).get(feature) or {}).get('capabilities', [])
            if not {'whisperx', 'diarization', 'transcript_schema_2'} <= set(capabilities):
                return 'diarization_not_ready'
        else:
            from shared.config import get_settings
            if not get_settings().whisperx_diarization_ready:
                return 'diarization_not_ready'
        # The fixed 3 GB legacy footprint cannot qualify this pipeline.
        if not binding.vram_override_gb:
            return 'whisperx_footprint_required'
    if executor.remote:
        max_bytes = ((engine.config or {}).get("max_input_bytes") or getattr(executor, "max_input_bytes", None)
                     or DEFAULT_MAX_INPUT_BYTES)
        if cand.media_bytes and int(cand.media_bytes) > int(max_bytes):
            return "too_large"
        if tick.local_only:
            return "local_only"
        if not cand.remote_allowed:
            return "not_remote_allowed"
        refusal = dispatch.remote_refusal(feature, cand.payload, cand.media_bytes)
        if refusal:
            return refusal  # a page that only the local worker can run (assets, page retry)
        if _unprobed(cand):
            return "not_probed"
        if cand.solo and binding.executions_per_worker > 1:
            return "solo"
    max_media = (engine.config or {}).get("max_media_seconds")
    if max_media and cand.media_seconds is not None and float(cand.media_seconds) > float(max_media):
        return "too_long"
    if _blocked_for(tick, blocked, engine.id, cand):
        return "blocked"
    return None


def _blocked_for(tick: _Tick, blocked: Dict[str, int], engine_id: str, cand: JobDispatch) -> bool:
    """
    Another candidate's reservation holds the engine against this one. Never against
    an item of a faster tier (spec 0025 CA10b): a flex item that earned a reservation
    must not keep a priority item off the engine.
    """
    holder = blocked.get(engine_id)
    if holder in (None, cand.id):
        return False
    if tick.tiers_on:
        rank = service_tiers.rank_of(cand.service_tier)
        if rank < tick.holder_rank.get(holder, rank):
            return False
    return True


def _estimate(executor, engine: Engine, binding, cand: JobDispatch, db: Session, queue_ahead: int = 0) -> Decimal:
    """
    The executor's reservation for the item; remote ones read the key's learned speed
    through `db`. `queue_ahead` (a flex burst's Q, spec 0025 CA15b) is passed only when
    above 0, so an executor that never bursts keeps its signature.
    """
    extra = {"queue_ahead": queue_ahead} if queue_ahead else {}
    if getattr(executor, "wants_db", False):
        return executor.estimate(engine, binding, cand, db=db, **extra)
    return executor.estimate(engine, binding, cand, **extra)


def _bursts(tick: _Tick, step: dict, executor) -> bool:
    """
    The step sends flex bursts to this engine (spec 0025 CA14): service tiers on, a
    remote executor that takes them (`queues_ahead`: the Modal one) and
    tier_rules.flex.remote_queue_ahead > 0. Everywhere else the
    engine keeps one in-flight count for every tier, as before: with Q = 0 a split by
    class would let a remote account run twice its capacity, and a local engine's
    capacity is its hardware.
    """
    return bool(tick.tiers_on and getattr(executor, "remote", False) and getattr(executor, "queues_ahead", False)
                and routing.flex_queue_ahead(step) > 0)


def _queue_ahead(tick: _Tick, step: dict, executor, cand: JobDispatch) -> int:
    """Q of this placement: the step's flex queue-ahead for a flex item of a bursting step, else 0"""
    if not _bursts(tick, step, executor) or service_tiers.of(cand.service_tier) != service_tiers.FLEX:
        return 0
    return routing.flex_queue_ahead(step)


def _latest_job_rows(db: Session, engines: List[Engine], feature: str, now: datetime) -> Dict[str, datetime]:
    """Each engine's latest kind=job row in its current budget period (probes, benchmarks and tails never count)"""
    latest = {}
    for engine in engines:
        start = budget.period_start(engine, now)
        at = (db.query(func.max(EngineUsage.created_at))
              .filter(EngineUsage.engine_id == engine.id, EngineUsage.feature == feature, EngineUsage.kind == "job",
                      EngineUsage.period_start == start).scalar())
        if at is not None:
            latest[engine.id] = at
    return latest


def _group_order(tick: _Tick, db: Session, step: dict, engines: List[Engine], cand, feature, blocked,
                 route=None) -> List[Engine]:
    """
    priority: as listed. fill_first: the current engine first - the eligible one
    with the latest kind=job row of its period, else the first listed - then the
    rest in the group's order after it (spec 0003, 4.5)
    """
    if step.get("group_strategy") != "fill_first" or len(engines) < 2:
        return engines
    latest = _latest_job_rows(db, engines, feature, tick.now)
    eligible = [e for e in engines if latest.get(e.id) and _ineligible(tick, e, cand, feature, blocked, db, route) is None]
    if not eligible:
        return engines
    current = max(eligible, key=lambda e: latest[e.id])
    i = engines.index(current)
    return engines[i:] + engines[:i]


def _try_place(tick: _Tick, db: Session, route, cand: JobDispatch, engines: Dict[str, Engine], backlog: "_Backlog",
               blocked: Dict[str, int]) -> Tuple[Optional[Engine], Set[str]]:
    refusals: Set[str] = set()
    for index, step in enumerate(route.steps):
        step_engines = [engines[i] for i in step["engine_ids"] if i in engines]
        if tick.local_only:
            step_engines = [e for e in step_engines if e.adapter_type == "local"]
        if not step_engines:
            continue
        if not _step_open(tick, step, cand):
            # Not transient: the step never takes this tier (CA9), so with nothing else
            # left the item is unplaceable and on_no_engine decides
            refusals.add("tier")
            continue
        reason = _conditions_hold(step, cand, backlog.for_step(step, cand), tick.now, tick.tiers_on)
        if reason is None:
            refusals.add("conditions")
            continue
        for engine in _group_order(tick, db, step, step_engines, cand, route.feature, blocked, route):
            why = _ineligible(tick, engine, cand, route.feature, blocked, db, route)
            if why:
                refusals.add(why)
                continue
            outcome = _place(tick, db, route, cand, engine, index, step, reason)
            if outcome == "placed":
                return engine, refusals
            refusals.add(outcome)
            if outcome == "conflict":
                return None, refusals
            if (outcome == "full" and step.get("group_strategy") == "fill_first"
                    and not _scales_out(tick, db, engine, route.feature, step, cand)):
                break  # the current engine is full but not for long enough: the group waits for it
    return None, refusals


def _remote(engine: Engine, executor) -> bool:
    """Work placed here leaves the platform (a provider, or a host outside it)"""
    from shared.engine_control.registry import external_data
    return bool(executor.remote or external_data(engine.adapter_type))


def _may_use_remote(tick: _Tick, db: Session, route, cand: JobDispatch) -> bool:
    """
    engines.remote.use of the item's user (`JobDispatch.user_id`, today the job's
    owner), re-decided when a remote executor is chosen on a restricted route
    (`remote_allowed_for='admins'`, spec 0014 §4.6, CA9). `remote_allowed` frozen at
    submit is only the first filter: a revocation reaches what is already queued.

    One decision per user per tick (a primary-key read of the user and the indexed
    bindings query), never per chunk: a tick is one moment, the next one sees the
    revocation (CA11).
    """
    if route.remote_allowed_for != "admins":
        return True
    key = cand.user_id
    if key not in tick.remote_use:
        from shared.iam.remote import can_use_remote_by_id
        try:
            tick.remote_use[key] = can_use_remote_by_id(db, key)
        except Exception as e:  # cannot tell: never spend on someone we cannot vouch for
            logger.warning(f"[ENGINES] engines.remote.use of user {key} could not be decided, no remote: {e}")
            db.rollback()
            tick.remote_use[key] = False
    return tick.remote_use[key]


def _user_limit(tick: _Tick, db: Session, route, cand: JobDispatch) -> Optional[Decimal]:
    """
    The item's user's remote spend limit on this route: users.remote_spend_limit_usd
    when set, else route.user_period_limit_usd (shared.engines.user_limits). The
    override is read at most once per user per tick (one primary-key read of one
    column), like `_may_use_remote`. An item without a user has no per-user limit
    (as before the override existed: there is no one to charge it to).
    """
    key = cand.user_id
    if not key:
        return None
    if key not in tick.spend_override:
        try:
            tick.spend_override[key] = user_limits.read_override(db, key)
        except Exception as e:  # cannot tell: never spend on someone we cannot vouch for
            logger.warning(f"[ENGINES] remote spend limit of user {key} could not be read, no remote: {e}")
            db.rollback()
            tick.spend_override[key] = Decimal("0")
    return user_limits.effective_limit(tick.spend_override[key], route.user_period_limit_usd)


def _remote_blocked_by_cap(tick: _Tick, db: Session, route, cand: JobDispatch) -> bool:
    """The user's limit is 0: remote engines are never an option for this item"""
    return user_limits.blocks_remote(_user_limit(tick, db, route, cand))


def _place(tick: _Tick, db: Session, route, cand: JobDispatch, engine: Engine, index: int, step: dict,
           reason: str) -> str:
    feature = route.feature
    executor = executors.get(engine.adapter_type)
    if _remote(engine, executor) and not _may_use_remote(tick, db, route, cand):
        # As if the route had no remote executor for this item: the next engine or
        # step (the local path) is tried, else on_no_engine decides (hold or fail).
        return "not_remote_allowed"
    binding = bindings(engine.config or {})[feature]
    bursts = _bursts(tick, step, executor)
    is_flex = service_tiers.of(cand.service_tier) == service_tiers.FLEX
    ahead = _queue_ahead(tick, step, executor, cand)
    # full_since times a fill_first group's scale-out for the faster tiers: in a burst,
    # flex items neither set nor clear it (spec 0025 §4.7), or a flex placement would
    # erase the full_since a standard item set and the group would never scale out
    keeps_full = not (bursts and is_flex)
    estimate = _estimate(executor, engine, binding, cand, db, ahead)
    # Read before the engine row lock (cached per user per tick)
    user_limit = _user_limit(tick, db, route, cand) if executor.remote and cand.user_id else None
    tier = service_tiers.of(cand.service_tier)
    weight = _cap_weight(tick, route, cand)
    now = tick.now
    # Local engines also hold their queue-ahead (items waiting on the Celery queue): a
    # step after this one (overflow) is tried only beyond running + queued. A colab
    # engine holds its block capacity only while its session is warm (spec 0026)
    limit = _placement_limit(tick, engine, feature, binding)
    try:
        if not lease.holds(db, tick.epoch):
            db.rollback()
            raise Fenced()
        locked = db.query(Engine).filter(Engine.id == engine.id).with_for_update().one()
        from shared.engine_control.admission import placement_blocked
        if placement_blocked(db, locked, route.feature):
            db.rollback()
            return "maintenance"
        if not bursts:
            full = in_flight(db, locked.id, feature) >= limit
        elif is_flex:  # CA14: up to capacity + Q flex items, counting everything in flight
            full = in_flight(db, locked.id, feature) >= limit + ahead
        else:  # CA14: the faster tiers count only what is not flex
            full = in_flight(db, locked.id, feature, flex=False) >= limit
        if full:
            db.rollback()
            if keeps_full:
                _set_full(db, locked.id, feature, now)
            return "full"
        period = budget.period_start(locked, now)
        refusal = None
        if not budget.admits(db, locked, estimate, period):
            refusal = "budget"
        elif not budget.spend_cap_ok(db, locked, feature, step.get("spend_cap"), estimate, now):
            refusal = "spend_cap"
        elif (user_limit is not None
                # Every route with a remote executor, `admins` too, bootstrap not exempt (0014 CA10);
                # the user's override replaces the route's limit, 0 refuses whatever the estimate
                and user_limits.over_limit(user_limit, _user_committed(tick, db, cand.user_id, period),
                                           estimate * weight)):
            refusal = "user_cap"
        if refusal:
            db.rollback()
            if keeps_full:
                _clear_full(db, engine.id, feature)  # it has room: a later "full" starts a new full_since
            return refusal
        values = dict(
            kind="job", engine_id=locked.id, feature=feature, subject_type=cand.subject_type,
            subject_id=cand.subject_id, attempt=_next_attempt(db, cand), job_id=cand.job_id, user_id=cand.user_id,
            period_start=period, status="reserved", placed_by=tick.placed_by, dispatch_epoch=tick.epoch,
            gpu_type=binding.gpu_type or binding.gpu_ref, executions_per_worker=binding.executions_per_worker,
            estimated_usd=estimate, reserved_usd=estimate, rate_usd_per_s=0, heartbeat_at=now, created_at=now,
            # The tier and the weight its spend has on the user's cap, fixed at reservation (CA11)
            service_tier=tier, cap_weight=weight,
        )
        if hasattr(executor, "reservation_values"):  # remote: rate, price snapshot, fingerprint
            values.update(executor.reservation_values(locked, binding, feature))
        usage = EngineUsage(**values)
        db.add(usage)
        db.flush()
        usage_id = usage.id
        if not ledger.cas_dispatch(db, cand, ("waiting",), now, state="assigned", usage_id=usage_id,
                                   engine_id=locked.id, placed_step=index + 1, place_reason=reason,
                                   assigned_at=now, placements=cand.placements + 1, skip_count=0,
                                   blocked_engine_id=None, blocked_at=None, unplaceable_since=None,
                                   not_before=None):
            db.rollback()
            return "conflict"
        db.commit()
    except IntegrityError as e:
        db.rollback()
        # Never silent: a conflict is retried on every tick, so one that keeps
        # happening holds the item in the backlog with nothing else to show for it
        logger.warning(f"[ENGINES] {feature} item {cand.id} (job {cand.job_id}) could not be reserved on "
                       f"{engine.slug}: {type(getattr(e, 'orig', None) or e).__name__}")
        return "conflict"

    if keeps_full:
        _clear_full(db, engine.id, feature)
    try:
        executor.publish(tick.celery, engine, cand, usage_id)
        dispatch.mark_published(tick.session_factory, usage_id, tick.now)
    except Exception as e:  # the sweeper republishes a reservation that was never published
        logger.error(f"[ENGINES] Placed {feature} item {cand.id} on {engine.slug} but could not publish: {e}")
    tick.result.placed.append((cand.id, engine.slug, index + 1))
    logger.info(f"[ENGINES] {feature} item {cand.id} (job {cand.job_id}) -> {engine.slug}, step {index + 1} "
                f"({reason}), usage {usage_id}, epoch {tick.epoch}")
    return "placed"


def _cap_weight(tick: _Tick, route, cand: JobDispatch) -> Decimal:
    """The item's tier's cap_weight (spec 0025 CA11); 1 with service tiers off"""
    if not tick.tiers_on:
        return Decimal("1")
    return route.cap_weight(cand.service_tier)


def _user_committed(tick: _Tick, db: Session, user_id: str, period, *, include_reserved: bool = True) -> Decimal:
    """The user's spend compared with their remote cap: weighted by tier with service tiers on (CA11)"""
    if tick.tiers_on:
        return budget.user_committed_weighted(db, user_id, period, include_reserved=include_reserved)
    if include_reserved:
        return budget.user_committed(db, user_id, period)
    return budget.user_settled(db, user_id, period)


def _next_attempt(db: Session, cand: JobDispatch) -> int:
    """
    The ledger number of the attempt about to be reserved. Attempts are numbered per
    subject (uq_usage_subject_attempt), across every backlog row it ever had: a row
    re-created for the same job (a route drained, then set again) starts with
    placements=0 while attempts 1..n of the row it replaces are still in the ledger.
    Read under the engine's row lock, once the item fits: one indexed read per
    placement, never per candidate.
    """
    latest = db.query(func.max(EngineUsage.attempt)).filter(
        EngineUsage.subject_type == cand.subject_type, EngineUsage.subject_id == cand.subject_id).scalar()
    return max(cand.placements, latest or 0) + 1


# --- fill_first: how long the current engine has been full -------------------------


def _feature_state(db: Session, engine_id: str, feature: str, now: datetime) -> EngineFeatureState:
    state = db.get(EngineFeatureState, (engine_id, feature))
    if state is None:
        state = EngineFeatureState(engine_id=engine_id, feature=feature, updated_at=now)
        db.add(state)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            state = db.get(EngineFeatureState, (engine_id, feature))
    return state


def _set_full(db: Session, engine_id: str, feature: str, now: datetime) -> None:
    state = _feature_state(db, engine_id, feature, now)
    if state.full_since is None:
        state.full_since = now
        db.commit()


def _clear_full(db: Session, engine_id: str, feature: str) -> None:
    state = db.get(EngineFeatureState, (engine_id, feature))
    if state is not None and state.full_since is not None:
        state.full_since = None
        db.commit()


def _scales_out(tick: _Tick, db: Session, engine: Engine, feature: str, step: dict, cand: JobDispatch) -> bool:
    """
    May the item go past the full current engine of a fill_first group? The faster
    tiers: once the engine has been full for scale_out_after_seconds (full_since). A
    flex item of a burst neither sets nor clears full_since (spec 0025 §4.7), so it
    cannot read it either: a flex-only load would never leave the first account, and a
    full_since a standard item left would let flex scale out at once. It goes on once
    its own wait reaches scale_out_after_seconds: a burst that outgrows one account
    spreads to the next, as §4.7 expects of the 4 accounts.
    """
    if _queue_ahead(tick, step, executors.get(engine.adapter_type), cand):
        after = step.get("scale_out_after_seconds", routing.DEFAULT_SCALE_OUT_AFTER_SECONDS)
        return (tick.now - cand.enqueued_at).total_seconds() >= after
    return _scaled_out(db, engine, feature, step, tick.now)


def _scaled_out(db: Session, engine: Engine, feature: str, step: dict, now: datetime) -> bool:
    state = db.get(EngineFeatureState, (engine.id, feature))
    after = step.get("scale_out_after_seconds", routing.DEFAULT_SCALE_OUT_AFTER_SECONDS)
    return bool(state and state.full_since and (now - state.full_since).total_seconds() >= after)


# --- local health (heartbeats decide health, never capacity) -------------------------


def _local_health(tick: _Tick, db: Session, engine: Engine, feature: str) -> bool:
    """True when no worker of the lane has been seen for local_unhealthy_after_seconds"""
    state = _feature_state(db, engine.id, feature, tick.now)
    if state.workers_seen_at is None:
        state.workers_seen_at = tick.now  # first look: give the lane its grace period
    alive = tick.alive(feature)
    binding = bindings(engine.config or {}).get(feature)
    if alive:
        state.workers_seen_at = tick.now
    if alive is not None and binding is not None:
        if alive < binding.workers:
            if state.alive_below_configured_since is None:
                state.alive_below_configured_since = tick.now
            elif (tick.now - state.alive_below_configured_since).total_seconds() > 300:
                logger.warning(f"[ENGINES] {feature}: {alive} local workers alive of {binding.workers} configured "
                               f"since {state.alive_below_configured_since:%H:%M:%S}")
        else:
            state.alive_below_configured_since = None
    db.commit()
    limit = (engine.config or {}).get("local_unhealthy_after_seconds", LOCAL_UNHEALTHY_AFTER_SECONDS)
    return alive == 0 and (tick.now - state.workers_seen_at).total_seconds() > limit


# --- skips, holds and failures ------------------------------------------------------


def _unprobed(cand: JobDispatch) -> bool:
    """
    A remote reservation needs the item's size: `media_seconds` (the probed duration of
    a transcription), or for a feature sized in its payload the units there - a vision
    item's `units.images` (pricing.UNITS, remote.units_of).
    """
    if cand.media_seconds is not None:
        return False
    unit = pricing.UNITS.get(cand.feature)
    if cand.feature in dispatch.PROBED_FEATURES or not unit:
        return True
    return ((cand.payload or {}).get("units") or {}).get(unit) is None


def _could_run_on(tick: _Tick, db: Session, route, cand: JobDispatch, engine: Engine,
                  backlog: Optional[_Backlog] = None) -> bool:
    """
    Would the candidate fit on `engine` once its in-flight work settled? (R7)
    With service tiers on, by the item's own tier (CA10b): a step whose `tiers` leave
    it out, or whose rule for its tier does not hold, is not one it was passed over for.
    """
    step = next((s for s in route.steps if engine.id in s["engine_ids"]), None)
    executor = executors.get(engine.adapter_type)
    binding = bindings(engine.config or {}).get(route.feature)
    if step is None or executor is None or binding is None:
        return False
    if not _step_open(tick, step, cand):
        return False  # never placed there (a flex-only step with tiers off, spec 0026 CA2): not a skip
    if tick.tiers_on and not _tier_conditions_allow(step, cand, backlog, tick.now):
        return False
    if executor.remote and (not cand.remote_allowed or _unprobed(cand)
                            or dispatch.remote_refusal(route.feature, cand.payload, cand.media_bytes)):
        return False
    if _remote(engine, executor) and not _may_use_remote(tick, db, route, cand):
        return False  # it could never run there: passing it over is not a skip
    if executor.remote and _remote_blocked_by_cap(tick, db, route, cand):
        return False  # a user limit of 0: same, it never runs remote
    max_media = (engine.config or {}).get("max_media_seconds")
    if max_media and cand.media_seconds is not None and float(cand.media_seconds) > float(max_media):
        return False
    estimate = _estimate(executor, engine, binding, cand, db, _queue_ahead(tick, step, executor, cand))
    if not budget.could_ever_admit(db, engine, estimate, budget.period_start(engine, tick.now)):
        return False
    if executor.remote and cand.user_id:
        # Over the user's remote limit with what is already settled this period: only
        # the reserved part settles, so it cannot run here until the next period.
        # Counting it as skipped would let it reserve an engine it can never use.
        limit = _user_limit(tick, db, route, cand)
        if limit is not None and user_limits.over_limit(
                limit, _user_committed(tick, db, cand.user_id, budget.period_start(engine, tick.now),
                                       include_reserved=False),
                estimate * _cap_weight(tick, route, cand)):
            return False
    return budget.spend_cap_ok(db, engine, route.feature, step.get("spend_cap"), estimate, tick.now,
                               include_reserved=False)


def _tier_conditions_allow(step: dict, cand: JobDispatch, backlog: Optional[_Backlog], now: datetime) -> bool:
    """
    The step as the item's tier sees it, for the skip rule: its `tiers` must hold the
    tier, and its `when` must be one the item can meet.

    - A rule of the tier's own (tier_rules[tier].when) is judged in full.
    - The base `when` was never judged by the skip rule: before service tiers one
      backlog count held for every item, so the item placed instead met it, and the
      earlier one did as well. With a count per tier that is no longer true: a standard
      item below a `min_backlog` that a flex burst meets would earn a reservation of an
      engine it can never use, and hold it against the flex items (CA10b). So a base
      `min_backlog` is judged with the item's count (_Backlog.for_step). A base
      `min_wait_seconds` is still not judged: the item's own wait grows until it holds.
    """
    if not _tier_allowed(step, service_tiers.of(cand.service_tier)):
        return False
    if backlog is None:
        return True
    if _tier_rule_when(step, cand):
        return _conditions_hold(step, cand, backlog.for_step(step, cand), now, tiers_on=True) is not None
    when = step.get("when") or {}
    if when.get("min_backlog") is None or when.get("min_wait_seconds") is not None:
        return True
    return backlog.for_step(step, cand) >= when["min_backlog"]


def _count_skip(tick: _Tick, db: Session, route, earlier: JobDispatch, engine: Engine,
                engines: Dict[str, Engine], blocked: Dict[str, int], backlog: Optional[_Backlog] = None) -> None:
    if not _could_run_on(tick, db, route, earlier, engine, backlog):
        return
    db.execute(update(JobDispatch).where(JobDispatch.id == earlier.id, JobDispatch.state == "waiting")
               .values(skip_count=JobDispatch.skip_count + 1).execution_options(synchronize_session=False))
    skips = db.query(JobDispatch.skip_count).filter(JobDispatch.id == earlier.id).scalar() or 0
    if skips >= SKIP_LIMIT and engine.id not in blocked:
        n = db.execute(update(JobDispatch)
                       .where(JobDispatch.id == earlier.id, JobDispatch.state == "waiting",
                              JobDispatch.blocked_engine_id.is_(None))
                       .values(blocked_engine_id=engine.id, blocked_at=tick.now)
                       .execution_options(synchronize_session=False)).rowcount
        if n:
            blocked[engine.id] = earlier.id
            tick.holder_rank[earlier.id] = service_tiers.rank_of(earlier.service_tier)
            logger.info(f"[ENGINES] {route.feature} item {earlier.id} skipped {skips} times: "
                        f"reserves {engine.slug} until it is placed")
    db.commit()


def _keeps_reservation(tick: _Tick, db: Session, route, cand: JobDispatch, engines: Dict[str, Engine]) -> bool:
    """
    A reservation (blocked_engine_id) earned while the user had engines.remote.use
    does not survive its revocation: the remote engine would idle for an item that
    can never run there. The row's reservation and skip count are dropped (CA9).
    The same holds once the user's remote spend limit is set to 0.
    """
    engine = engines.get(cand.blocked_engine_id)
    executor = executors.get(engine.adapter_type) if engine is not None else None
    if executor is None or not _remote(engine, executor) or (
            _may_use_remote(tick, db, route, cand)
            and not (executor.remote and _remote_blocked_by_cap(tick, db, route, cand))):
        return True
    db.execute(update(JobDispatch).where(JobDispatch.id == cand.id, JobDispatch.state == "waiting",
                                         JobDispatch.blocked_engine_id == cand.blocked_engine_id)
               .values(blocked_engine_id=None, blocked_at=None, skip_count=0)
               .execution_options(synchronize_session=False))
    db.commit()
    logger.info(f"[ENGINES] {route.feature} item {cand.id}: engines.remote.use revoked or remote spend "
                f"limit 0, drops its reservation of {engine.slug}")
    return False


def _reservations(tick: _Tick, db: Session, route, candidates: List[JobDispatch],
                  engines: Dict[str, Engine]) -> Dict[str, int]:
    """
    The engines reserved by this tick's candidates (engine id -> holder), known
    before any candidate is tried. Candidates are tried by (priority, enqueued_at),
    so a requeued item (its tier's priority - 1) sorts ahead of the older item that reserved an
    engine: built while trying them, the map let it take the reserved engine every
    tick (production, 2026-12-06). The first holder in order keeps an engine; a
    later one keeps its row and gets the engine once the first is placed or released.

    Read from the candidate rows already loaded: no query unless a reservation is
    dropped (revoked remote use, or the safety net).
    """
    blocked: Dict[str, int] = {}
    for cand in candidates:
        if not cand.blocked_engine_id or cand.blocked_engine_id in blocked:
            continue
        if _reservation_expired(tick, db, route, cand, engines):
            continue
        if _keeps_reservation(tick, db, route, cand, engines):
            blocked[cand.blocked_engine_id] = cand.id
            tick.holder_rank[cand.id] = service_tiers.rank_of(cand.service_tier)
    return blocked


def _reservation_expired(tick: _Tick, db: Session, route, cand: JobDispatch, engines: Dict[str, Engine]) -> bool:
    """
    The safety net: a reservation that has not placed its item within
    RESERVATION_MAX_SKIPS further skips or RESERVATION_MAX_SECONDS is released
    (reservation and skip count reset), logged and audited. The item stays in the
    backlog and may go to any engine again. A reservation older than blocked_at
    (none recorded) is judged by its skips only.
    """
    held_for = (tick.now - cand.blocked_at).total_seconds() if cand.blocked_at else None
    extra_skips = max((cand.skip_count or 0) - SKIP_LIMIT, 0)
    if extra_skips < RESERVATION_MAX_SKIPS and (held_for is None or held_for < RESERVATION_MAX_SECONDS):
        return False
    engine = engines.get(cand.blocked_engine_id)
    slug = engine.slug if engine is not None else cand.blocked_engine_id
    n = db.execute(update(JobDispatch).where(JobDispatch.id == cand.id, JobDispatch.state == "waiting",
                                             JobDispatch.blocked_engine_id == cand.blocked_engine_id)
                   .values(blocked_engine_id=None, blocked_at=None, skip_count=0)
                   .execution_options(synchronize_session=False)).rowcount
    if n:
        # audit_auth_method is jwt|cli and is not widened for the dispatcher (as in
        # shared/iam/decide.py): no actor, "cli", and the real actor in `after`
        db.add(AdminAudit(actor_user_id=None, auth_method="cli", action="dispatch.reservation_released",
                          target_type="job_dispatch", target_id=str(cand.id),
                          before={"blocked_engine_id": cand.blocked_engine_id, "skip_count": cand.skip_count,
                                  "blocked_at": cand.blocked_at.isoformat() if cand.blocked_at else None},
                          after={"actor": "dispatcher", "engine": slug, "feature": route.feature,
                                 "held_seconds": round(held_for) if held_for is not None else None,
                                 "skips_since_reserved": extra_skips}))
    db.commit()
    if n:
        held = f"{round(held_for)}s" if held_for is not None else "an unknown time"
        logger.warning(f"[ENGINES] {route.feature} item {cand.id} (job {cand.job_id}) held its reservation of "
                       f"{slug} for {held} and {extra_skips} more skips without being placed: released, "
                       f"it may go to any engine")
    return True


def _unplaceable(tick: _Tick, db: Session, route, cand: JobDispatch, refusals: Set[str]) -> None:
    if refusals & TRANSIENT_REFUSALS or not refusals:
        return  # waiting for capacity or a condition is not "nothing can take it"
    since = cand.unplaceable_since
    if since is None:
        db.execute(update(JobDispatch).where(JobDispatch.id == cand.id, JobDispatch.state == "waiting",
                                             JobDispatch.unplaceable_since.is_(None))
                   .values(unplaceable_since=tick.now).execution_options(synchronize_session=False))
        db.commit()
        since = tick.now
    if route.on_no_engine != "fail" or route.fail_after_seconds is None:
        return
    if (tick.now - since).total_seconds() < route.fail_after_seconds:
        return
    code = "budget_exhausted" if refusals & MONEY_REFUSALS else "no_engine"
    change = ledger.fail_dispatch(db, cand, code, f"{code}: no engine of the route can run this item",
                                  tick.now, from_states=("waiting",))
    db.commit()
    if change:
        tick.result.failed.append(cand.id)
        tick.result.job_changes.append(change)


# --- routes being removed ------------------------------------------------------------


def _drain(tick: _Tick, db: Session, routes: Dict[str, routing.RouteSnapshot]) -> None:
    """
    Items of a draining route - or left behind by a route that is gone - go back
    to today's path in batches of 100; the route row is deleted once nothing of
    the feature is left in the backlog (spec 0003, Appendix E).
    """
    open_features = {f for f, in db.query(JobDispatch.feature).filter(
        JobDispatch.state.in_(ledger.OPEN_DISPATCH)).distinct()}
    draining = {f for f, r in routes.items() if not r.active} | {f for f in open_features if f not in routes}
    for feature in sorted(draining):
        rows = (db.query(JobDispatch)
                .filter(JobDispatch.feature == feature, JobDispatch.state.in_(("probing", "waiting")))
                .order_by(JobDispatch.priority, JobDispatch.enqueued_at, JobDispatch.id).limit(DRAIN_BATCH).all())
        items = [(d.id, d.version, d.payload) for d in rows]
        for item_id, version, payload in items:
            if not lease.holds(db, tick.epoch):
                db.rollback()
                raise Fenced()
            db.rollback()  # release the share lock before publishing
            try:
                dispatch.publish_today(tick.celery, feature, payload)
            except Exception as e:
                logger.error(f"[ENGINES] Could not hand {feature} item {item_id} back to today's path: {e}")
                break
            n = db.query(JobDispatch).filter(JobDispatch.id == item_id, JobDispatch.version == version,
                                             JobDispatch.state.in_(("probing", "waiting"))).delete(synchronize_session=False)
            db.commit()
            if n:
                tick.result.drained.append(item_id)
            else:
                logger.warning(f"[ENGINES] {feature} item {item_id} changed while being drained")
        route = routes.get(feature)
        if route is not None and not route.active:
            left = db.query(func.count(JobDispatch.id)).filter(
                JobDispatch.feature == feature, JobDispatch.state.in_(ledger.OPEN_DISPATCH)).scalar()
            if not left:
                db.query(FeatureRoute).filter(FeatureRoute.feature == feature, FeatureRoute.state == "draining",
                                              FeatureRoute.version == route.version).delete(synchronize_session=False)
                db.commit()
                routing.invalidate_cache()
                logger.info(f"[ENGINES] The {feature} route finished draining and was removed")
