"""
Feature routes: the user's ordered rule for where a feature's work runs.

A route is a list of steps; the order is the priority. A step names one engine
or a group of equivalent engines (strategy `priority` or `fill_first`) and may
carry conditions (`when.min_wait_seconds` / `when.min_backlog`, combined with OR)
and a `spend_cap`. With a route, every item of the feature goes through the
durable backlog (job_dispatches) and the dispatcher places it; without one -
the default - nothing here is consulted and the code runs as it always did
(spec 0003, sections 4.4-4.5).

Reading a route never fails a request: any error reads as "no route" (today's
path), cached for 5 s.
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, FrozenSet, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from shared import service_tiers
from shared.engines.capacity import bindings
from shared.engines.features import FEATURES, get_feature
from shared.models import AdminAudit, Engine, FeatureRoute

logger = logging.getLogger(__name__)

CACHE_SECONDS = 5.0
DEFAULT_SCALE_OUT_AFTER_SECONDS = 300
# Longest an item waits in a route's backlog (probing/waiting) when the route does
# not set max_wait_seconds: past it the item fails with QUEUE_WAIT_EXCEEDED, whatever
# kept it there (workers/engines/sweeper.py)
DEFAULT_MAX_WAIT_SECONDS = 6 * 3600
MAX_STEPS = 10

# Remote adapters with an executor (workers/engines/executors.py). A remote engine
# joins a route only when it is active, healthy, deployed and budgeted, and while a
# worker-remote is alive to run it (spec 0003, slice 4a)
REMOTE_ADAPTERS = frozenset({"modal"})
# Adapters that work in blocks inside a short-lived session paid by a plan's monthly
# credits (spec 0026): only the flex tier may use them, so their step must say
# tiers=["flex"] - never standard or priority, and never every tier (no `tiers`)
FLEX_ONLY_ADAPTERS = frozenset({"colab"})
BAD_HEALTH = ("unhealthy", "exhausted", "degraded")
# Threads of worker-remote kept for control tasks (test, cancel, reconcile)
REMOTE_CONTROL_THREADS = 2
# Every feature has a routed entry point (spec 0003, slice 8): transcription jobs,
# document pages and /images/describe|ocr through the backlog (dispatch.submit),
# /images/analyze inline in the API (dispatch.place_now). Every one takes remote
# steps: worker-remote runs vision items on the ingestify-vision Modal app
# (vision-remote F5) and document pages on ingestify-docling (docling-remote D4).
# Standalone faces (POST /images/faces) runs through the backlog too (faces-remote FC4)
# and on ingestify-faces (FC5-FC6). The face image is biometric data leaving the host:
# accepted as LGPD debt (docs/runbooks/faces-remote.md), remote_allowed_for=admins by default.
ROUTABLE_FEATURES = frozenset({"transcription", "document_conversion", "vision", "faces"})
REMOTE_ROUTABLE_FEATURES = frozenset({"transcription", "document_conversion", "vision", "faces"})
# Vision overflows to remote engines only (vision-remote decision 5): a remote step
# of a vision route saved without `when` gets this backlog threshold, so describe/OCR
# go to Modal only while at least this many vision items wait for the local worker.
# The operator sets another one per route with the step option min_backlog=N.
VISION_OVERFLOW_MIN_BACKLOG = 15
# Document pages overflow the same way (docling-remote D5): 2 local GPU slots at about
# 0.70 s per page (split, convert, publish) drain 260 waiting pages in about 90 s, the
# cold start a Modal container is assumed to need (X0 measurements, 2026-12-07). Below
# that backlog a remote call would not finish a page sooner than the local workers.
DOCLING_OVERFLOW_MIN_BACKLOG = 260
# Features whose remote steps only overflow: a remote step saved without `when` gets the
# feature's threshold, the route needs a local step, and a step never mixes local and
# remote engines (the threshold would hold back the local engine too)
# Faces overflow the same way (faces-remote FC6): worker-faces takes about 0.1 s per image
# (10 ms detection, 24 ms movements, 77 ms expression per face, measured), so below 20
# waiting runs it finishes them before a Modal container's cold start (about 30 s)
FACES_OVERFLOW_MIN_BACKLOG = 20
OVERFLOW_MIN_BACKLOG = {"vision": VISION_OVERFLOW_MIN_BACKLOG,
                        "document_conversion": DOCLING_OVERFLOW_MIN_BACKLOG,
                        "faces": FACES_OVERFLOW_MIN_BACKLOG}
# Why such a route needs a local step (the refusal's text, per feature)
_LOCAL_STEP_REQUIRED = {
    # /images/analyze is placed inline (place_now) and only on local engines: without a
    # local step it would answer 503 to everyone
    "vision": "A vision route with a remote step needs a local step: /images/analyze runs "
              "on local engines only",
    # Pages with image assets or figure texts, page retries (the whole PDF) and the
    # pages a remote engine refuses run on local engines only
    "document_conversion": "A document_conversion route with a remote step needs a local step: pages with "
                           "image assets or figure texts and page retries run on local engines only",
    # Runs recorded with other face models than the account serves run on local engines only
    "faces": "A faces route with a remote step needs a local step: runs recorded with other face models "
             "than the remote app serves run on local engines only",
}


class When(BaseModel):
    # Unknown keys are refused (spec 0025 §4.3): a per-tier rule written inside `when`
    # would be silently dropped here and applied to every tier by an older image
    model_config = ConfigDict(extra="forbid")

    min_wait_seconds: Optional[int] = Field(None, ge=0, le=7 * 86400)
    min_backlog: Optional[int] = Field(None, ge=1, le=100_000)

    @model_validator(mode="after")
    def _something(self):
        if self.min_wait_seconds is None and self.min_backlog is None:
            raise ValueError("when needs min_wait_seconds and/or min_backlog")
        return self


class SpendCap(BaseModel):
    usd: Decimal = Field(gt=0, max_digits=12, decimal_places=6)
    window: Literal["day", "period"]


# Factory values per service tier (spec 0025 §4.2) where the route sets none.
# max_wait_seconds None = the route's own max_wait_seconds (DEFAULT_MAX_WAIT_SECONDS)
TIER_CAP_WEIGHT = {"priority": Decimal("2"), "standard": Decimal("1"), "flex": Decimal("1")}
TIER_MAX_WAIT_SECONDS = {"priority": None, "standard": None, "flex": 12 * 3600}
MAX_REMOTE_QUEUE_AHEAD = 4
# Features whose flex items may queue ahead in a remote account (spec 0025 §4.7): the
# reservation adds Q x image_seconds, so the feature needs a per-image price; the
# other features keep Q = 0 (transcription, documents and faces change only priority,
# route and deadline)
QUEUE_AHEAD_FEATURES = frozenset({"vision"})
TierName = Literal["priority", "standard", "flex"]
# Tiers a step's tier_rules may override: the step's base `when` is standard's, so an
# image from before spec 0025 (which ignores tier_rules) applies to everyone exactly
# what standard gets today (CA3b)
RuleTier = Literal["priority", "flex"]


class TierRule(BaseModel):
    """One tier's rules on one remote step (spec 0025 §4.3)"""
    model_config = ConfigDict(extra="forbid")

    # Replaces the step's base `when` for this tier
    when: Optional[When] = None
    # flex items a remote account may hold beyond its capacity (flex bursts, slice F3)
    remote_queue_ahead: Optional[int] = Field(None, ge=0, le=MAX_REMOTE_QUEUE_AHEAD)

    @model_validator(mode="after")
    def _something(self):
        if self.when is None and self.remote_queue_ahead is None:
            raise ValueError("a tier rule needs when and/or remote_queue_ahead")
        return self


class TierSettings(BaseModel):
    """Route-wide values of one tier (FeatureRoute.tiers); unset = the factory value"""
    model_config = ConfigDict(extra="forbid")

    cap_weight: Optional[Decimal] = Field(None, ge=1, le=10, max_digits=6, decimal_places=3)
    max_wait_seconds: Optional[int] = Field(None, ge=300, le=30 * 86400)


class RouteStep(BaseModel):
    # Unknown keys are refused (spec 0025 §4.3); routes stored so far went through
    # model_dump, so none carries one
    model_config = ConfigDict(extra="forbid")

    position: Optional[int] = None  # assigned from the order on save
    engine_ids: List[str] = Field(min_length=1, max_length=20)  # ids or slugs; stored as ids
    group_strategy: Literal["priority", "fill_first"] = "priority"
    scale_out_after_seconds: Optional[int] = Field(None, ge=0, le=86400)
    when: Optional[When] = None
    spend_cap: Optional[SpendCap] = None
    # Remote steps only (spec 0025): the tiers that may use the step (None = all) and
    # per-tier rules. Since spec 0026 §4.2 `tiers` may leave standard out (a flex-only
    # step, the only kind a colab engine may join): every image in production reads
    # `tiers` (1.21.0+), and with ENGINE_SERVICE_TIERS_ENABLED off the dispatcher skips
    # such a step instead of applying it to everyone
    tiers: Optional[List[TierName]] = Field(None, min_length=1, max_length=3)
    tier_rules: Optional[Dict[RuleTier, TierRule]] = None

    @model_validator(mode="after")
    def _tiers(self):
        if self.tiers is not None:
            if len(set(self.tiers)) != len(self.tiers):
                raise ValueError("tiers lists a tier more than once")
        if self.tier_rules is not None and not self.tier_rules:
            raise ValueError("tier_rules is empty: leave it out")
        rules = self.tier_rules or {}
        if rules.get("priority") is not None and rules["priority"].remote_queue_ahead:
            raise ValueError("remote_queue_ahead applies to flex only")
        return self


class RouteSpec(BaseModel):
    steps: List[RouteStep] = Field(min_length=1, max_length=MAX_STEPS)
    on_no_engine: Literal["hold", "fail"] = "hold"
    fail_after_seconds: Optional[int] = Field(None, ge=0, le=30 * 86400)
    max_attempts: int = Field(3, ge=1, le=10)
    remote_allowed_for: Literal["admins", "all"] = "admins"
    user_period_limit_usd: Optional[Decimal] = Field(None, ge=0, max_digits=12, decimal_places=6)
    remote_data_notice: Optional[str] = Field(None, max_length=2000)
    dispatcher_fallback: Literal["local_direct", "hold"] = "local_direct"
    dispatcher_down_seconds: int = Field(120, ge=30, le=3600)
    # Longest wait of an item in the backlog before it fails (QUEUE_WAIT_EXCEEDED);
    # None = DEFAULT_MAX_WAIT_SECONDS (6 h)
    max_wait_seconds: Optional[int] = Field(None, ge=300, le=30 * 86400)
    # Route-wide values per service tier (spec 0025 §4.3); None = the factory values
    tiers: Optional[Dict[TierName, TierSettings]] = None

    @model_validator(mode="after")
    def _fail_needs_a_deadline(self):
        if self.on_no_engine == "fail" and self.fail_after_seconds is None:
            raise ValueError("on_no_engine=fail needs fail_after_seconds")
        return self


class RouteError(ValueError):
    """A route that cannot be saved; `status` is the HTTP status the API answers with"""

    def __init__(self, message: str, status: int = 422, code: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.code = code  # catalog code the API answers with; None = ROUTE_REJECTED


class VersionConflict(Exception):
    """The route changed since the caller read it"""


@dataclass(frozen=True)
class RouteSnapshot:
    """A route as the hot paths see it: plain values, safe to cache and share"""
    feature: str
    state: str
    steps: Tuple[Dict[str, Any], ...]
    on_no_engine: str
    fail_after_seconds: Optional[int]
    max_attempts: int
    remote_allowed_for: str
    user_period_limit_usd: Optional[Decimal]
    dispatcher_fallback: str
    dispatcher_down_seconds: int
    version: int
    local_engine_ids: FrozenSet[str] = field(default_factory=frozenset)
    max_wait_seconds: Optional[int] = None  # as stored; None = DEFAULT_MAX_WAIT_SECONDS
    tiers: Optional[Dict[str, Dict[str, Any]]] = None  # FeatureRoute.tiers as stored

    @property
    def active(self) -> bool:
        return self.state == "active"

    @property
    def wait_limit_seconds(self) -> int:
        """How long an item may wait in this route's backlog before it fails"""
        return self.max_wait_seconds or DEFAULT_MAX_WAIT_SECONDS

    def _tier_value(self, tier: str, key: str):
        return ((self.tiers or {}).get(tier) or {}).get(key)

    def tier_wait_limit_seconds(self, tier: str) -> int:
        """How long an item of `tier` may wait (spec 0025 §4.2): the route's tiers, else the factory value"""
        tier = service_tiers.of(tier)
        return int(self._tier_value(tier, "max_wait_seconds") or TIER_MAX_WAIT_SECONDS[tier]
                   or self.wait_limit_seconds)

    def cap_weight(self, tier: str) -> Decimal:
        """The weight of an item's spend on its user's remote cap (spec 0025 CA11)"""
        tier = service_tiers.of(tier)
        value = self._tier_value(tier, "cap_weight")
        return Decimal(str(value)) if value is not None else TIER_CAP_WEIGHT[tier]

    def has_local_step(self) -> bool:
        return any(set(s["engine_ids"]) & self.local_engine_ids for s in self.steps)

    def engine_ids(self) -> List[str]:
        return [e for s in self.steps for e in s["engine_ids"]]


def snapshot(route: FeatureRoute, local_engine_ids) -> RouteSnapshot:
    return RouteSnapshot(
        feature=route.feature, state=route.state, steps=tuple(route.steps or ()),
        on_no_engine=route.on_no_engine, fail_after_seconds=route.fail_after_seconds,
        max_attempts=route.max_attempts or 3, remote_allowed_for=route.remote_allowed_for,
        user_period_limit_usd=route.user_period_limit_usd, dispatcher_fallback=route.dispatcher_fallback,
        dispatcher_down_seconds=route.dispatcher_down_seconds or 120, version=route.version or 0,
        local_engine_ids=frozenset(local_engine_ids), max_wait_seconds=route.max_wait_seconds,
        tiers=route.tiers or None,
    )


def load_route(db: Session, feature: str) -> Optional[RouteSnapshot]:
    """The route of a feature straight from the database (no cache)"""
    route = db.query(FeatureRoute).filter(FeatureRoute.feature == feature).first()
    if route is None:
        return None
    ids = {e for s in (route.steps or []) for e in s.get("engine_ids", [])}
    local = {e.id for e in db.query(Engine).filter(Engine.id.in_(ids), Engine.adapter_type == "local")} if ids else set()
    return snapshot(route, local)


def load_routes(db: Session) -> List[RouteSnapshot]:
    return [r for r in (load_route(db, f) for f, in db.query(FeatureRoute.feature).all()) if r is not None]


# --- cached read for the request and task hot paths ---------------------------------

_cache: Dict[str, Tuple[float, Optional[RouteSnapshot]]] = {}
_cache_lock = threading.Lock()


def _default_session_factory():
    from shared.database import SessionLocal
    return SessionLocal()


def get_route(feature: str, session_factory=None, clock=time.monotonic) -> Optional[RouteSnapshot]:
    """
    The feature's route, cached for 5 s. Any error reading it counts as "no route",
    so a database hiccup sends work down today's path instead of failing it.
    """
    now = clock()
    with _cache_lock:
        hit = _cache.get(feature)
        if hit and hit[0] > now:
            return hit[1]
    try:
        db = (session_factory or _default_session_factory)()
        try:
            route = load_route(db, feature)
        finally:
            db.close()
    except Exception as e:
        logger.warning(f"[ENGINES] Could not read the {feature} route, using the default path: {type(e).__name__}")
        route = None
    with _cache_lock:
        _cache[feature] = (now + CACHE_SECONDS, route)
    return route


def invalidate_cache() -> None:
    with _cache_lock:
        _cache.clear()


# --- validation and changes ---------------------------------------------------------


def _resolve(db: Session, ref: str) -> Engine:
    engine = db.query(Engine).filter((Engine.id == ref) | (Engine.slug == ref)).first()
    if engine is None:
        raise RouteError(f"No engine {ref!r}")
    return engine


def _remote_worker_alive() -> bool:
    try:
        from shared.engines.liveness import remote_worker
        from shared.redis_client import get_redis_client
        return bool(remote_worker(get_redis_client().client))
    except Exception:
        return False


def remote_problems(engine: Engine, feature: str, fingerprint_of=None, now: Optional[datetime] = None) -> List[str]:
    """Why a remote engine cannot be routed now (empty when it can)"""
    from shared.engines.capacity import deploy_state

    now = now or datetime.utcnow()
    problems = []
    from workers.engines import executors
    if executors.get(engine.adapter_type) is None:
        problems.append(f"adapter {engine.adapter_type!r} has no executor")
    if engine.status != "active":
        problems.append("it is not active (POST /admin/engines/{id}/activate)")
    if engine.health in BAD_HEALTH and (engine.health_until is None or engine.health_until > now):
        problems.append(f"its health is {engine.health} ({engine.health_reason or 'no reason recorded'})")
    from shared.engines import feature_health
    from sqlalchemy.orm import object_session
    db = object_session(engine)
    blocked = feature_health.problem(db, engine.id, feature, now) if db is not None else None
    if blocked:
        problems.append(f"{feature} is unhealthy on it ({blocked})")
    if engine.limit_usd is None:
        problems.append("it has no budget (limit_usd)")
    binding = bindings(engine.config or {}).get(feature)
    if binding is not None:
        expected = fingerprint_of(engine, feature, binding) if fingerprint_of else None
        state = deploy_state(engine.adapter_type, engine.deployments, feature, binding, expected)
        if state != "deployed":
            problems.append(f"{feature} is {state} (engines.py modal-deploy --engine {engine.slug})")
        elif feature == "document_conversion" and engine.adapter_type in REMOTE_ADAPTERS:
            from workers.engines import remote_docling
            mismatch = remote_docling.version_problem(engine)
            if mismatch:
                problems.append(f"{mismatch} (engines.py modal-deploy --engine {engine.slug} "
                                f"--feature document_conversion)")
        elif feature == "faces" and engine.adapter_type in REMOTE_ADAPTERS:
            from workers.engines import remote_faces
            mismatch = remote_faces.version_problem(engine)
            if mismatch:
                problems.append(f"{mismatch} (engines.py modal-deploy --engine {engine.slug} --feature faces)")
    return problems


def flex_queue_ahead(step: Dict[str, Any]) -> int:
    """
    Q of a stored step: the flex items each of its remote accounts may hold beyond its
    capacity (tier_rules.flex.remote_queue_ahead, spec 0025 CA14). 0 when unset or when
    the step's `tiers` leave flex out. Never a factory value: a route without the rule
    keeps today's capacity, flag or not.
    """
    tiers = step.get("tiers")
    if tiers and service_tiers.FLEX not in tiers:
        return 0
    rule = (step.get("tier_rules") or {}).get(service_tiers.FLEX) or {}
    return max(int(rule.get("remote_queue_ahead") or 0), 0)


def remote_capacity(db: Session, steps: List[Dict[str, Any]], overrides: Optional[Dict[str, dict]] = None,
                    feature: Optional[str] = None) -> int:
    """
    Sum of the remote capacity a set of steps can keep in flight (each remote item holds a
    worker-remote thread). A remote account of a step taking flex bursts (spec 0025 §4.7)
    holds more: flex fills it up to capacity + Q counting everything in flight, and the
    faster tiers still get their `capacity` counting only what is not flex (CA14), so up
    to 2 x capacity + Q of the route's `feature` (without it, of its largest binding).
    """
    total = 0
    for step in steps:
        ahead = flex_queue_ahead(step)
        for engine_id in step.get("engine_ids", []):
            engine = db.get(Engine, engine_id)
            from shared.engine_control.registry import execution_mode
            mode = execution_mode(engine.adapter_type) if engine is not None else None
            if mode == "block_session":
                # A colab engine (spec 0026): one manager thread runs its blocks, whatever their size
                total += 1
                continue
            if mode != 'remote_runner':
                continue
            config = (overrides or {}).get(engine_id, engine.config or {})
            own = bindings(config)
            total += sum(b.capacity for b in own.values())
            if ahead:
                bursting = own.get(feature) if feature else None
                total += ahead + (bursting.capacity if bursting is not None
                                  else max((b.capacity for b in own.values()), default=0))
    return total


def remote_threads_available() -> int:
    from shared.config import get_settings
    return get_settings().remote_worker_concurrency - REMOTE_CONTROL_THREADS


def validate(db: Session, feature: str, spec: RouteSpec, *, fingerprint_of=None,
             remote_worker_alive=None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    Check a route against the engines it names. Returns the steps to store (engine
    ids resolved, positions assigned) and the warnings to show; raises RouteError.
    `fingerprint_of(engine, feature, binding)` (from workers/engines/remote.py) lets
    a remote engine whose deployed code is stale be refused like a stale binding.
    """
    try:
        get_feature(feature)
    except ValueError as e:
        raise RouteError(str(e))
    if feature not in ROUTABLE_FEATURES:
        raise RouteError(f"{feature} cannot be routed yet (spec 0003, slice 8); "
                         f"routable: {', '.join(sorted(ROUTABLE_FEATURES))}")

    steps, seen, has_local, has_remote = [], set(), False, False
    remote_engines = []
    for position, step in enumerate(spec.steps, start=1):
        ids, step_local, step_remote = [], False, False
        for ref in step.engine_ids:
            engine = _resolve(db, ref)
            if engine.id in seen:
                raise RouteError(f"Engine {engine.slug} appears more than once in the route")
            seen.add(engine.id)
            if feature not in bindings(engine.config or {}):
                raise RouteError(
                    f"Engine {engine.slug} has no capacity for {feature}: "
                    f"set it first (PUT /admin/engines/{engine.slug}/features/{feature})"
                )
            if engine.adapter_type in FLEX_ONLY_ADAPTERS and step.tiers != [service_tiers.FLEX]:
                # Before the readiness checks (CA3): the shape of the step is wrong whatever
                # the engine's state, and it must never save as a step every tier may use
                raise RouteError(f"Step {position}: engine {engine.slug} ({engine.adapter_type}) takes flex items "
                                 f"only: its step needs tiers=flex (spec 0026)")
            from shared.engine_control.registry import external_data
            if not external_data(engine.adapter_type):
                has_local = step_local = True
            else:
                if feature not in REMOTE_ROUTABLE_FEATURES:
                    raise RouteError(f"Engine {engine.slug} is remote; {feature} runs on local engines only "
                                     f"(no remote adapter for it yet)")
                has_remote = step_remote = True
                remote_engines.append(engine)
            ids.append(engine.id)
        if (step.tiers is not None or step.tier_rules is not None) and (step_local or not step_remote):
            # A local step takes every tier (spec 0025 CA9): place_now, page retries and
            # everything a remote engine refuses must always find a local engine
            raise RouteError(f"Step {position}: tiers and tier_rules apply to remote steps only "
                             "(a local step takes every tier)")
        flex_rule = (step.tier_rules or {}).get(service_tiers.FLEX)
        if flex_rule is not None and flex_rule.remote_queue_ahead and feature not in QUEUE_AHEAD_FEATURES:
            # The burst's reservation adds Q x image_seconds: only a feature priced per image has it
            raise RouteError(f"Step {position}: remote_queue_ahead applies to "
                             f"{', '.join(sorted(QUEUE_AHEAD_FEATURES))} only (spec 0025 §4.7)")
        if feature in OVERFLOW_MIN_BACKLOG and step_local and step_remote:
            # The overflow threshold of a remote step would also hold back the local engine
            raise RouteError(f"A {feature} step cannot mix local and remote engines: put the remote engines "
                             "in their own step after the local one")
        raw = step.model_dump(mode="json", exclude_none=True)
        raw.update(position=position, engine_ids=ids)
        if step.group_strategy == "fill_first" and step.scale_out_after_seconds is None:
            raw["scale_out_after_seconds"] = DEFAULT_SCALE_OUT_AFTER_SECONDS
        if feature in OVERFLOW_MIN_BACKLOG and step_remote and step.when is None:
            raw["when"] = {"min_backlog": OVERFLOW_MIN_BACKLOG[feature]}
        steps.append(raw)

    if feature in OVERFLOW_MIN_BACKLOG and has_remote and not has_local:
        raise RouteError(_LOCAL_STEP_REQUIRED[feature])
    if has_remote and spec.remote_allowed_for == "admins" and not has_local:
        raise RouteError("A route with a remote step and remote_allowed_for=admins needs a local step "
                         "(otherwise nobody else's work could run)")
    if spec.remote_allowed_for == "all" and (spec.user_period_limit_usd is None or not spec.remote_data_notice):
        raise RouteError("remote_allowed_for=all needs user_period_limit_usd and remote_data_notice")
    if has_remote:
        broken = {e.slug: remote_problems(e, feature, fingerprint_of) for e in remote_engines}
        broken = {slug: p for slug, p in broken.items() if p}
        if broken:
            raise RouteError("Remote engines not ready: " + "; ".join(
                f"{slug}: {', '.join(p)}" for slug, p in broken.items()), status=409)
        from shared.engine_control.registry import execution_mode
        needs_remote_worker = any(execution_mode(e.adapter_type) in ("remote_runner", "block_session")
                                  for e in remote_engines)
        if needs_remote_worker and not (remote_worker_alive or _remote_worker_alive)():
            raise RouteError("No worker-remote is running to execute remote steps: "
                             "docker compose --profile engines up -d worker-remote", status=409,
                             code="REMOTE_WORKER_NOT_RUNNING")
        needed, available = remote_capacity(db, steps, feature=feature), remote_threads_available()
        if needed > available:
            raise RouteError(f"The route's remote capacity ({needed}) exceeds what worker-remote can hold "
                             f"(REMOTE_WORKER_CONCURRENCY - {REMOTE_CONTROL_THREADS} = {available})", status=409)

    warnings = []
    first_ids = set(steps[0]["engine_ids"])
    from shared.engine_control.registry import external_data
    first_is_remote = not any(not external_data(_resolve(db,i).adapter_type) for i in first_ids)
    if first_is_remote and spec.dispatcher_fallback == "local_direct":
        warnings.append("The first step is remote but dispatcher_fallback=local_direct: while the dispatcher "
                        "is down new items go to the local workers, against the order. Use hold to keep it.")
    return steps, warnings


def _audit(db: Session, *, actor_user_id, auth_method, ip, action, feature, before, after) -> None:
    db.add(AdminAudit(actor_user_id=actor_user_id, auth_method=auth_method, ip=ip, action=action,
                      target_type="route", target_id=feature, before=before, after=after))


def route_values(route: Optional[FeatureRoute]) -> Optional[Dict[str, Any]]:
    if route is None:
        return None
    return {
        "state": route.state, "steps": route.steps, "on_no_engine": route.on_no_engine,
        "fail_after_seconds": route.fail_after_seconds, "max_attempts": route.max_attempts,
        "remote_allowed_for": route.remote_allowed_for,
        "user_period_limit_usd": float(route.user_period_limit_usd) if route.user_period_limit_usd is not None else None,
        "remote_data_notice": route.remote_data_notice, "dispatcher_fallback": route.dispatcher_fallback,
        "dispatcher_down_seconds": route.dispatcher_down_seconds,
        "max_wait_seconds": route.max_wait_seconds, "tiers": route.tiers, "version": route.version,
    }


def _stored_tiers(spec: RouteSpec) -> Optional[Dict[str, Dict[str, Any]]]:
    """FeatureRoute.tiers as JSON (only the values set); None when no tier sets any"""
    stored = {tier: values.model_dump(mode="json", exclude_none=True) for tier, values in (spec.tiers or {}).items()}
    stored = {tier: values for tier, values in stored.items() if values}
    return stored or None


def put_route(db: Session, feature: str, spec: RouteSpec, *, version: Optional[int], actor_user_id: Optional[str],
              auth_method: str, ip: Optional[str] = None, fingerprint_of=None,
              remote_worker_alive=None) -> Tuple[FeatureRoute, List[str]]:
    """Create or replace a feature's route (active); validated, versioned and audited"""
    steps, warnings = validate(db, feature, spec, fingerprint_of=fingerprint_of,
                               remote_worker_alive=remote_worker_alive)
    route = db.query(FeatureRoute).filter(FeatureRoute.feature == feature).with_for_update().first()
    if route is not None and version is not None and version != route.version:
        raise VersionConflict(f"The {feature} route is at version {route.version}, not {version}; re-read it")
    before = route_values(route)
    if route is None:
        route = FeatureRoute(feature=feature, version=0)
        db.add(route)
    route.state = "active"
    route.steps = steps
    for name in ("on_no_engine", "fail_after_seconds", "max_attempts", "remote_allowed_for",
                 "user_period_limit_usd", "remote_data_notice", "dispatcher_fallback", "dispatcher_down_seconds",
                 "max_wait_seconds"):
        setattr(route, name, getattr(spec, name))
    route.tiers = _stored_tiers(spec)
    route.version = (route.version or 0) + 1
    route.updated_by = actor_user_id
    route.updated_at = datetime.utcnow()
    db.flush()
    _audit(db, actor_user_id=actor_user_id, auth_method=auth_method, ip=ip, action="route.set",
           feature=feature, before=before, after=route_values(route))
    db.commit()
    invalidate_cache()
    return route, warnings


def drain_route(db: Session, feature: str, *, actor_user_id: Optional[str], auth_method: str,
                ip: Optional[str] = None) -> FeatureRoute:
    """
    Remove a route without stranding its backlog: it turns `draining`, new items
    take today's path at once, and the dispatcher hands the queued ones back in
    batches; the row disappears when nothing is left (spec 0003, Appendix E).
    """
    route = db.query(FeatureRoute).filter(FeatureRoute.feature == feature).with_for_update().first()
    if route is None:
        raise LookupError(f"No route for {feature}")
    before = route_values(route)
    route.state = "draining"
    route.version = (route.version or 0) + 1
    route.updated_by = actor_user_id
    route.updated_at = datetime.utcnow()
    _audit(db, actor_user_id=actor_user_id, auth_method=auth_method, ip=ip, action="route.drain",
           feature=feature, before=before, after=route_values(route))
    db.commit()
    invalidate_cache()
    return route


def describe(route: Optional[FeatureRoute], engines_by_id: Dict[str, Engine], feature: str) -> Dict[str, Any]:
    """A route for the admin API; a feature without one shows the implicit "today's path" route"""
    if route is None:
        return {"feature": feature, "implicit": True, "state": "active", "steps": [],
                "description": "no route: today's path (the feature's own queue, no backlog, no dispatcher)",
                "version": 0, "updated_at": None, "updated_by": None}
    steps = []
    for s in route.steps or []:
        step = dict(s)
        step["engines"] = [{"id": i, "slug": engines_by_id[i].slug if i in engines_by_id else None,
                            "adapter_type": engines_by_id[i].adapter_type if i in engines_by_id else None}
                           for i in s.get("engine_ids", [])]
        steps.append(step)
    values = route_values(route)
    values.update(feature=feature, implicit=False, steps=steps,
                  updated_at=route.updated_at.isoformat() if route.updated_at else None,
                  updated_by=route.updated_by)
    return values


def parse_step(text: str) -> RouteStep:
    """
    A step as the CLI writes it: engines (comma-separated slugs) then options, e.g.
    "local" or "modal_1,modal_2 fill_first min_wait=600 min_backlog=20 scale_out=300 cap=1.50/day"
    Service tiers (spec 0025, remote steps): "tiers=standard,priority" and per-tier rules
    "rule.priority.min_backlog=1 rule.flex.min_wait=60 rule.flex.remote_queue_ahead=2"
    """
    parts = text.split()
    if not parts:
        raise ValueError("Empty step")
    step: Dict[str, Any] = {"engine_ids": [p for p in parts[0].split(",") if p]}
    when: Dict[str, int] = {}
    rules: Dict[str, Dict[str, Any]] = {}
    for option in parts[1:]:
        key, _, value = option.partition("=")
        if key.startswith("rule."):
            _rule_option(rules, key, value, option)
        elif key == "tiers" and value:
            step["tiers"] = [t for t in value.split(",") if t]
        elif key in ("priority", "fill_first") and not value:
            step["group_strategy"] = key
        elif key == "min_wait":
            when["min_wait_seconds"] = int(value)
        elif key == "min_backlog":
            when["min_backlog"] = int(value)
        elif key == "scale_out":
            step["scale_out_after_seconds"] = int(value)
        elif key == "cap":
            usd, _, window = value.partition("/")
            step["spend_cap"] = {"usd": usd, "window": window or "day"}
        else:
            raise ValueError(f"Unknown step option {option!r}")
    if when:
        step["when"] = when
    if rules:
        step["tier_rules"] = rules
    return RouteStep(**step)


_RULE_WHEN = {"min_wait": "min_wait_seconds", "min_backlog": "min_backlog"}


def _rule_option(rules: Dict[str, Dict[str, Any]], key: str, value: str, option: str) -> None:
    """One "rule.<tier>.<name>=<n>" option of parse_step"""
    _, _, rest = key.partition(".")
    tier, _, name = rest.partition(".")
    if not tier or not value or (name not in _RULE_WHEN and name != "remote_queue_ahead"):
        raise ValueError(f"Unknown step option {option!r} (rule.<tier>.min_wait|min_backlog|remote_queue_ahead=N)")
    rule = rules.setdefault(tier, {})
    if name == "remote_queue_ahead":
        rule["remote_queue_ahead"] = int(value)
    else:
        rule.setdefault("when", {})[_RULE_WHEN[name]] = int(value)


def parse_tier(text: str) -> Tuple[str, Dict[str, Any]]:
    """
    A route-wide tier as the CLI writes it (spec 0025): the tier then its values, e.g.
    "priority cap_weight=2" or "flex max_wait=43200"
    """
    parts = text.split()
    if not parts:
        raise ValueError("Empty tier")
    values: Dict[str, Any] = {}
    for option in parts[1:]:
        key, _, value = option.partition("=")
        if key == "cap_weight" and value:
            values["cap_weight"] = value
        elif key == "max_wait" and value:
            values["max_wait_seconds"] = int(value)
        else:
            raise ValueError(f"Unknown tier option {option!r} (cap_weight=N, max_wait=SECONDS)")
    return parts[0], values


def all_features() -> List[str]:
    return list(FEATURES)
