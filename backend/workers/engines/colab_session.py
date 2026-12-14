"""
The session manager of a `colab` engine (spec 0026, §4.1 and §4.4-§4.7), in worker-remote.

One supervisor thread per worker-remote process starts one manager thread per colab
engine. A manager works only while it holds the engine's lease
(engines:colab:{engine_id}:lease, Redis SET NX, renewed): two processes never drive
the same engine. Its cycle:

    no session  open one only when the engine may take work (active, healthy, a budget
                that fits an opening and a block, service tiers on, the engine in a
                flex step of the vision route) and the routable flex backlog has
                start_min_items items or its oldest item waited start_max_wait_seconds
                (CA4, CA5, CA12). Opening: the session is recorded as owned (name and
                notebook hash) before Colab assigns it, the runtime is connected, one
                cell writes florence_core + colab_runner, installs the pins and loads
                the model; then the record turns `ready` and the dispatcher reserves
                up to the block capacity (shared/engines/colab.py)
    session     claim up to block_max_items reserved items -> one block, one remote
                execution (CA6) -> each item ends like a Modal vision item: the job
                completes or fails with its Florence code (CA9), the ledger row
                settles with cost_basis=shared, the block's time split by each image's
                duration_ms (CA11). Nothing to claim for idle_stop_seconds, the session
                near max_session_seconds, the engine paused, unhealthy or out of
                budget -> stop (CA7)
    stop        record `stopping` (capacity 0), give back the reservations nobody
                claimed, unassign the session by its recorded endpoint - only sessions
                named ingestify-<slug>- that this engine recorded, never every session
                (CA8) - and write the session's idle_tail row: the billed time not
                charged to any item (the opening, the gaps, the idle tail, the rounding)
    lost        the websocket or the kernel gone mid-block: the items without a result
                go back to the backlog, uncharged (their time stays in the idle_tail);
                one reconnect, else the session is stopped (CA10). A manager that dies
                leaves its rows silent: the sweeper's execute_remote finds them here
                (on_execute_message) and requeues them; the next manager stops (or
                adopts) the sessions the engine owns
    usage       `colab usage` every 10 min with a session, every hour without (CA13):
                the balance drops seen while this engine's session ran (shared with the
                other assignments by rate) become provider_reported_usd

Failures to open: CAPACITY/TRANSIENT/INTERNAL -> unhealthy for 15 min, doubling up to
2 h (the enum has no `unavailable`); AUTH -> unhealthy until a new test; no compute
units left -> exhausted until the period ends. A session that served no item also
backs off, so an unplaceable flex backlog never reopens sessions in a loop.
"""

import base64
import logging
import os
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from shared import service_tiers
from shared.engines import alerts, budget, budget_watch, colab, dispatch, feature_health, ledger, routing
from shared.engines.capacity import bindings
from shared.engines.redact import redact
from shared.models import Engine, EngineUsage, JobDispatch
from workers.engines import remote, remote_vision
from workers.engines.base import EngineError, ErrorCode, Usage

logger = logging.getLogger(__name__)

LEASE_MS = 60_000
SERVE_POLL_SECONDS = 2.0  # a warm session looks for reservations this often
IDLE_POLL_SECONDS = 10.0  # no session: the open decision this often
HEARTBEAT_SECONDS = 15.0  # the block's rows (the sweeper calls a row silent after 120 s)
USAGE_WITH_SESSION_SECONDS = 600
USAGE_WITHOUT_SESSION_SECONDS = 3600
BACKOFF_BASE_SECONDS = 15 * 60
BACKOFF_MAX_SECONDS = 2 * 3600
MAX_BLOCK_FAILURES = 2  # consecutive failed blocks (not lost sessions) before the session is stopped
SUPERVISOR_SECONDS = 15.0
# The ledger and the balance drop may differ by this much before cost_divergence fires
# (once per period), and only once either side reached DIVERGENCE_MIN_USD (0.5 CU)
DIVERGENCE_RATIO = Decimal("0.2")
DIVERGENCE_MIN_USD = Decimal("0.05")
BAD_HEALTH = ("unhealthy", "exhausted", "degraded")
VISION = colab.FEATURE


# Waiting flex items read to decide an opening (more than any start_min_items needs)
BACKLOG_SCAN = 20_000


def _excludes(entries, engine_id: str, now: datetime) -> bool:
    """dispatcher._excluded on the stored list: an entry for this engine with no end or one still ahead"""
    for entry in entries or []:
        if entry.get("engine_id") != engine_id:
            continue
        until = entry.get("until")
        if until is None or datetime.fromisoformat(until) > now:
            return True
    return False


def _user_may_go_remote(db, route, user_id, engine=None, now=None) -> bool:
    """
    The dispatcher's per-user gates of a remote engine, decided once per user: engines.remote.use on
    a route for admins (dispatcher._may_use_remote) and a remote spend limit that is not 0
    (dispatcher._remote_blocked_by_cap). Cannot tell: no (never a paid session on a guess).
    """
    from shared.engines import user_limits
    try:
        if route is not None and route.remote_allowed_for == "admins":
            from shared.iam.remote import can_use_remote_by_id
            if not can_use_remote_by_id(db, user_id):
                return False
        if user_id:
            limit = user_limits.effective_limit(user_limits.read_override(db, user_id),
                                                route.user_period_limit_usd if route is not None else None)
            if user_limits.blocks_remote(limit):
                return False
            if limit is not None and engine is not None:
                # Over a positive limit already: the dispatcher's user_cap refusal (weighted by flex)
                period = budget.period_start(engine, now or datetime.utcnow())
                weight = route.cap_weight(service_tiers.FLEX) if route is not None else Decimal("1")
                committed = budget.user_committed_weighted(db, user_id, period)
                if user_limits.over_limit(limit, committed, colab.estimate(engine.config, 1) * weight):
                    return False
        return True
    except Exception:  # noqa: BLE001
        db.rollback()
        return False


def _session(session_factory):
    if session_factory is not None:
        return session_factory()
    from shared.database import SessionLocal
    return SessionLocal()


def _iso(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat()


@dataclass
class Prepared:
    usage_id: int
    job_id: str
    operation: str
    path: Path
    data: bytes
    options: Dict[str, Any]


class Manager:
    """One colab engine's session, driven from one thread while this process holds the engine's lease"""

    def __init__(self, engine_id: str, *, session_factory=None, redis_client=None, celery=None,
                 adapter_factory: Optional[Callable] = None, clock: Callable[[], float] = time.time,
                 utcnow: Callable[[], datetime] = datetime.utcnow, monotonic: Callable[[], float] = time.monotonic,
                 holder: Optional[str] = None, sleep: Callable[[float], None] = time.sleep):
        self.engine_id = engine_id
        self.session_factory = session_factory
        self._redis_client = redis_client
        self.celery = celery
        self.adapter_factory = adapter_factory
        self.clock, self.utcnow, self.monotonic, self.sleep = clock, utcnow, monotonic, sleep
        self.holder = holder or f"{socket.gethostname()}:{os.getpid()}:colab:{engine_id[:8]}"
        self.adapter = None
        self._adapter_key = None
        self.handle = None
        self.started_unix = 0.0
        self.started_utc: Optional[datetime] = None
        self.last_item_unix = 0.0
        self.block_seconds = 0.0
        self.attributed_usd = Decimal("0")
        self.items = 0
        self.blocks = 0
        self.block_failures = 0
        self.rate = Decimal("0")
        self.info: Dict[str, Any] = {}
        self.gpu = "T4"
        self.opening_name: Optional[str] = None
        self._usage_checked = 0.0
        self._session_since_reading = False

    # --- plumbing -----------------------------------------------------------------------

    @property
    def redis_client(self):
        if self._redis_client is None:
            from shared.redis_client import get_redis_client
            self._redis_client = get_redis_client()
        return self._redis_client

    @property
    def redis(self):
        return self.redis_client.client

    def _engine(self) -> Optional[Engine]:
        db = _session(self.session_factory)
        try:
            engine = db.get(Engine, self.engine_id)
            if engine is not None:
                db.expunge(engine)
            return engine
        finally:
            db.close()

    def _build_adapter(self, engine: Engine):
        transport = colab.settings(engine.config).transport
        key = (engine.credentials_updated_at, transport)
        credentials_changed = self._adapter_key is not None and key[0] != self._adapter_key[0]
        # A transport change (colab.transport, the plan-B CLI) applies from the next session: the live
        # one keeps the transport that opened it
        transport_waits = (self._adapter_key is not None and not credentials_changed and self.handle is not None)
        if self.adapter is None or (key != self._adapter_key and not transport_waits):
            if self.adapter is not None and self.handle is not None:
                # New credentials (maybe another account): the live session is stopped with the
                # adapter that opened it, the only one that can reach its runtime
                self.stop(engine, "the engine's credentials changed")
            factory = self.adapter_factory or remote.adapter_factory
            self.adapter = factory(engine, remote.open_credentials(engine))
            self._adapter_key = key
        else:
            self.adapter.config = dict(engine.config or {})
            self.adapter.settings = colab.settings(engine.config)
        return self.adapter

    def lease(self) -> bool:
        key = colab.LEASE_KEY.format(engine_id=self.engine_id)
        try:
            if self.redis.set(key, self.holder, nx=True, px=LEASE_MS):
                return True
            return self._if_holder(key, lambda pipe: pipe.pexpire(key, LEASE_MS))
        except Exception as e:  # fail closed: without Redis no manager drives the engine
            logger.warning(f"[ENGINES] colab {self.engine_id}: lease unreadable ({type(e).__name__})")
            return False

    def _if_holder(self, key: str, action) -> bool:
        """Run `action` on the lease only if this process still holds it, atomically (WATCH/MULTI):
        a lease that expired and went to another process between the read and the write is left alone"""
        from redis.exceptions import WatchError

        with self.redis.pipeline() as pipe:
            try:
                pipe.watch(key)
                held = pipe.get(key)
                if (held.decode() if isinstance(held, bytes) else held) != self.holder:
                    pipe.unwatch()
                    return False
                pipe.multi()
                action(pipe)
                return bool(pipe.execute()[0])
            except WatchError:
                return False

    def release_lease(self) -> None:
        key = colab.LEASE_KEY.format(engine_id=self.engine_id)
        try:
            self._if_holder(key, lambda pipe: pipe.delete(key))
        except Exception:
            pass

    def _record(self, state: str, **extra) -> None:
        handle = self.handle
        record = {"name": extra.pop("name", handle.name if handle else self.opening_name), "state": state,
                  "holder": self.holder, "started_at": _iso(self.started_utc) if self.started_utc else None,
                  "last_item_unix": self.last_item_unix, "items": self.items, **extra}
        try:
            colab.write_session(self.redis, self.engine_id, record)
        except Exception as e:
            logger.warning(f"[ENGINES] colab {self.engine_id}: session record not written ({type(e).__name__})")

    def _owned_entry(self, **extra) -> Dict[str, Any]:
        handle = self.handle
        return {"nbh": handle.nbh if handle else extra.pop("nbh", None),
                "endpoint": handle.endpoint if handle else extra.pop("endpoint", None),
                "kernel_id": handle.kernel_id if handle else None,
                "started_at": _iso(self.started_utc) if self.started_utc else None,
                "block_seconds": round(self.block_seconds, 3), "attributed_usd": str(self.attributed_usd),
                "items": self.items, "rate": str(self.rate), "updated_at": _iso(self.utcnow()), **extra}

    # --- the loop -----------------------------------------------------------------------

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                wait = self.cycle()
            except Exception as e:  # noqa: BLE001 - the manager never dies of one cycle
                logger.error(f"[ENGINES] colab {self.engine_id}: cycle failed: {redact(str(e))[:300]}", exc_info=True)
                wait = IDLE_POLL_SECONDS
            if wait is None:
                return  # the engine is gone
            stop.wait(wait)
        self.shutdown()

    def shutdown(self) -> None:
        """worker-remote is stopping: a paid session never outlives the process that drives it"""
        if self.handle is not None and self.lease():
            try:
                self.stop(None, "worker-remote is shutting down")
            except Exception as e:  # noqa: BLE001 - the owned entry stays: the next manager stops it
                logger.warning(f"[ENGINES] colab {self.engine_id}: stop at shutdown failed: {type(e).__name__}")
        self.release_lease()

    def cycle(self) -> Optional[float]:
        engine = self._engine()
        if engine is None:
            if self.handle is not None:
                self.stop(None, "the engine was deleted")
            self.release_lease()
            return None
        if not self.lease():
            if self.handle is not None:  # another process took over: it adopts the session
                self.adapter.transport.disconnect(self.handle)
                self.handle = None
            return IDLE_POLL_SECONDS
        if not engine.credentials_sealed:
            if self.handle is not None and self.adapter is not None:
                # Credentials removed mid-session: the adapter still holds the old ones in memory,
                # enough to stop the paid runtime now instead of leaving it to Colab's own limits
                self.stop(engine, "the engine's credentials were removed")
            return IDLE_POLL_SECONDS
        if (engine.status != "active" and self.handle is None
                and not colab.read_owned(self.redis, self.engine_id)):
            return IDLE_POLL_SECONDS  # a paused engine with nothing to stop: no Colab call at all
        try:
            self._build_adapter(engine)
        except EngineError as e:
            self._backoff(engine, e.code, e.detail)
            return IDLE_POLL_SECONDS
        self.track_usage(engine)
        if self.handle is None:
            self.recover(engine)
        if self.handle is not None:
            return self.serve(engine)
        if colab.read_owned(self.redis, self.engine_id):
            # A session this engine owns is still unresolved (assignments unreadable, a stop that
            # failed): never open a second paid one meanwhile; recover() tries again next cycle
            return IDLE_POLL_SECONDS
        if self.should_open(engine):
            self.open(engine)
            return 0.0
        return IDLE_POLL_SECONDS

    # --- deciding (CA4, CA5, CA7, CA12) ------------------------------------------------------

    def problem(self, engine: Engine, has_work: bool = False) -> Optional[str]:
        """Why the engine must not hold a session now (None: it may)"""
        now = self.utcnow()
        if engine.status != "active":
            return f"the engine is {engine.status}"
        if engine.health in BAD_HEALTH and (engine.health_until is None or engine.health_until > now):
            return f"the engine is {engine.health}"
        if VISION not in bindings(engine.config or {}):
            return "the engine has no vision binding"
        if not service_tiers.enabled():
            return "service tiers are off (the flex-only step is skipped)"
        db = _session(self.session_factory)
        try:
            if feature_health.problem(db, engine.id, VISION, now):
                return "vision is unhealthy on the engine"
            route = routing.load_route(db, VISION)
            if route is None or not route.active or not any(
                    engine.id in s.get("engine_ids", []) and service_tiers.FLEX in (s.get("tiers") or ())
                    for s in route.steps):
                return "the engine is not in a flex step of the vision route"
            room = budget.headroom(db, engine, budget.period_start(engine, now))
        finally:
            db.close()
        rate = colab.rate_usd_per_s(engine.config)
        s = colab.settings(engine.config)
        if self.handle is None:
            # An opening, then what a live session needs (below) right after it: the idle window
            # and one item - so a session that opens is never stopped before its first block
            need = (colab.round_up((Decimal(str(s.open_seconds)) + Decimal(s.idle_stop_seconds)) * rate)
                    + colab.estimate(engine.config, 1))
        else:
            # The live session's time not charged to an item yet (its idle_tail is booked at the stop)
            # and the idle time it may still spend before stopping, plus one item (CA12)
            accrued = max(Decimal(str(max(self.clock() - self.started_unix, 0.0))) * self.rate - self.attributed_usd,
                          Decimal("0"))
            if has_work:
                # Reservations are waiting: they are already funded (headroom counts them), so only
                # the time not charged yet must fit; the idle window is asked for once they ran
                need = colab.round_up(accrued)
            else:
                need = (colab.round_up(accrued + Decimal(s.idle_stop_seconds) * rate)
                        + colab.estimate(engine.config, 1))
        if room is None or room < need:
            return "the engine's budget for the period is used up"  # CA12
        return None

    def backlog(self, engine: Optional[Engine] = None) -> tuple:
        """
        (count, oldest enqueued_at) of the flex vision items waiting that this engine could take:
        remote allowed, out of backoff, and within the image size the dispatcher lets through
        (a backlog of images too large for a block must never open a paid session)
        """
        from workers.engines.colab_executor import ColabExecutor
        now = self.utcnow()
        max_bytes = int(((engine.config or {}) if engine is not None else {}).get("max_input_bytes")
                        or ColabExecutor.max_input_bytes)
        db = _session(self.session_factory)
        try:
            rows = (db.query(JobDispatch.enqueued_at, JobDispatch.exclude_engines, JobDispatch.user_id)
                    .filter(JobDispatch.feature == VISION, JobDispatch.state == "waiting",
                            JobDispatch.service_tier == service_tiers.FLEX,
                            JobDispatch.remote_allowed.is_(True),
                            or_(JobDispatch.not_before.is_(None), JobDispatch.not_before <= now),
                            or_(JobDispatch.media_bytes.is_(None), JobDispatch.media_bytes <= max_bytes))
                    .order_by(JobDispatch.enqueued_at).limit(BACKLOG_SCAN).all())
            # The dispatcher's exclusion rule (an engine error keeps an item off this engine for a while)
            route = routing.load_route(db, VISION)
            allowed: Dict[Any, bool] = {}
            usable = []
            for at, excluded, user_id in rows:
                if _excludes(excluded, self.engine_id, now):
                    continue
                if user_id not in allowed:
                    allowed[user_id] = _user_may_go_remote(db, route, user_id, engine, now)
                if allowed[user_id]:
                    usable.append(at)
            return len(usable), (usable[0] if usable else None)
        finally:
            db.close()

    def _backing_off(self) -> bool:
        try:
            return bool(self.redis.exists(colab.BACKOFF_KEY.format(engine_id=self.engine_id)))
        except Exception:
            return True

    def should_open(self, engine: Engine) -> bool:
        if self.problem(engine) or self._backing_off():
            return False
        s = colab.settings(engine.config)
        count, oldest = self.backlog(engine)
        if not count or not self._step_condition_holds(engine, oldest):
            return False  # the dispatcher would not place them here yet: no paid session for nothing
        if count >= s.start_min_items:
            return True
        return bool(oldest is not None and (self.utcnow() - oldest).total_seconds() >= s.start_max_wait_seconds)

    def _step_condition_holds(self, engine: Engine, oldest: Optional[datetime]) -> bool:
        """
        The colab step's condition for flex (tier_rules.flex.when, else its `when`), as the
        dispatcher judges it: min_backlog against the vision items waiting (flex counts every
        faster tier too), min_wait_seconds against the oldest flex item; either one (OR)
        """
        db = _session(self.session_factory)
        try:
            route = routing.load_route(db, VISION)
            step = next((st for st in (route.steps if route else ()) if engine.id in st.get("engine_ids", [])), None)
            if step is None:
                return False
            cap = step.get("spend_cap")
            if cap and not budget.spend_cap_ok(db, engine, VISION, cap, colab.estimate(engine.config, 1),
                                               self.utcnow()):
                return False  # the dispatcher refuses every reservation while the step's cap is spent
            rule = ((step.get("tier_rules") or {}).get(service_tiers.FLEX) or {}).get("when")
            when = rule or step.get("when") or {}
            if not when:
                return True
            if when.get("min_wait_seconds") is not None and oldest is not None and \
                    (self.utcnow() - oldest).total_seconds() >= when["min_wait_seconds"]:
                return True
            if when.get("min_backlog") is not None:
                waiting = db.query(func.count(JobDispatch.id)).filter(
                    JobDispatch.feature == VISION, JobDispatch.state == "waiting").scalar() or 0
                return waiting >= when["min_backlog"]
            return False
        finally:
            db.close()

    # --- opening -------------------------------------------------------------------------

    def open(self, engine: Engine) -> bool:
        adapter = self.adapter
        transport = adapter.transport
        s = colab.settings(engine.config)
        gpu = bindings(engine.config or {})[VISION].gpu_type or "T4"
        name, nbh = adapter.new_name(self.utcnow()), str(uuid.uuid4())
        self.gpu = gpu
        self.opening_name = name
        self.started_unix, self.started_utc = self.clock(), self.utcnow()
        self.block_seconds, self.attributed_usd, self.items, self.blocks, self.block_failures = 0.0, Decimal("0"), 0, 0, 0
        self.last_item_unix = self.clock()
        self.rate = colab.rate_usd_per_s(engine.config)
        # A fresh baseline before the session: whatever the account spent while this engine was idle
        # (another project) is never attributed to it
        self.track_usage(engine, force=True, ours=False)
        self._session_since_reading = True
        self._record("starting", name=name)
        # Owned before Colab assigns it: a crash right after the assignment still leaves
        # the notebook hash that finds it again (CA8, §4.7)
        colab.write_owned(self.redis, self.engine_id, name,
                          self._owned_entry(nbh=nbh, endpoint=None, gpu=gpu))
        handle = None
        # The opening may take minutes (assignment, pins, model): the lease is renewed meanwhile,
        # so no other process takes the engine over and adopts or stops this session halfway
        beat = _Beat(self, [], state="starting")
        beat.start()
        try:
            handle = transport.assign(name, nbh, gpu)
            self.handle = handle
            colab.write_owned(self.redis, self.engine_id, name, self._owned_entry(gpu=gpu))
            transport.connect(handle)
            payload = transport.execute(handle, adapter_module().bootstrap_code(transport.cli),
                                        timeout=adapter_module().BOOTSTRAP_TIMEOUT_SECONDS)
            info = payload.get("bootstrap") or {}
            if info.get("fingerprint") != adapter_module().fingerprint() or not info.get("loaded"):
                raise EngineError(ErrorCode.COLD_START_FAILED, "the session did not load this engine's runner")
        except Exception as e:  # noqa: BLE001
            beat.stop()
            code, detail = adapter_module().classify(e)
            logger.warning(f"[ENGINES] colab {engine.slug}: session {name} did not open: {code} {detail}")
            self.handle = handle
            if handle is None:
                # Never assigned - or assigned and not answered: the notebook hash finds it
                unknown = False
                try:
                    endpoint = transport.find(nbh, gpu)
                except Exception:
                    endpoint, unknown = None, True
                if endpoint:
                    self.handle = adapter_module().Handle(name=name, nbh=nbh, endpoint=endpoint)
            else:
                unknown = False
            if self.handle is not None:
                self._stop_session(engine, f"the opening failed ({code})", backoff=False)
            elif unknown:
                # Colab may have assigned it: the owned entry (its notebook hash) stays, recover() looks
                # again, and no other session opens until it is resolved
                self._drop_record()
                logger.warning(f"[ENGINES] colab {engine.slug}: {name} may exist; kept as owned for recovery")
            else:
                colab.drop_owned(self.redis, self.engine_id, name)
                self._drop_record()
            self._backoff(engine, code, detail)
            return False
        beat.stop()
        if beat.lost or not self.lease():
            # Another process holds the engine now: it adopts (or stops) the owned session
            logger.warning(f"[ENGINES] colab {engine.slug}: lease lost while opening {name}; left to its holder")
            transport.disconnect(handle)
            self.handle = None
            return False
        self.info = info
        colab.write_owned(self.redis, self.engine_id, name, self._owned_entry(gpu=gpu))
        self.last_item_unix = self.clock()
        self._record("ready", ready_at=_iso(self.utcnow()), gpu=info.get("gpu"), torch=info.get("torch"))
        logger.info(f"[ENGINES] colab {engine.slug}: session {name} ready in "
                    f"{self.clock() - self.started_unix:.0f}s ({gpu}, torch {info.get('torch')}, "
                    f"model load {info.get('load_seconds')}s); blocks of up to {s.block_max_items}")
        return True

    def _backoff(self, engine: Engine, code: str, detail: str) -> None:
        now = self.utcnow()
        if code == ErrorCode.AUTH:
            remote._mark_engine(self.session_factory, engine.id, ErrorCode.AUTH, detail, now)
            return
        if code == ErrorCode.QUOTA_EXHAUSTED:
            self._set_health(engine.id, "exhausted", f"QUOTA_EXHAUSTED: {detail}", budget.period_end(engine, now))
            return
        key = colab.BACKOFF_KEY.format(engine_id=self.engine_id)
        try:
            level = int(self.redis.get(key + ":level") or 0)
        except Exception:
            level = 0
        seconds = min(BACKOFF_BASE_SECONDS * 2 ** level, BACKOFF_MAX_SECONDS)
        try:
            self.redis.set(key, code, ex=int(seconds))
            self.redis.set(key + ":level", level + 1, ex=int(BACKOFF_MAX_SECONDS * 3))
        except Exception:
            pass
        if code != "NO_ITEMS":
            self._set_health(engine.id, "unhealthy", f"COLAB_UNAVAILABLE {code}: {detail}",
                             now + timedelta(seconds=seconds))

    def _clear_backoff(self) -> None:
        key = colab.BACKOFF_KEY.format(engine_id=self.engine_id)
        try:
            self.redis.delete(key, key + ":level")
        except Exception:
            pass

    def _set_health(self, engine_id: str, health: str, reason: str, until: Optional[datetime]) -> None:
        def work(db):
            row = db.query(Engine).filter(Engine.id == engine_id).with_for_update().one()
            row.health, row.health_reason, row.health_until = health, redact(reason)[:1000], until
        try:
            ledger.run_txn(self.session_factory, work)
        except Exception as e:
            logger.warning(f"[ENGINES] colab {engine_id}: health not recorded ({type(e).__name__})")

    # --- serving -------------------------------------------------------------------------

    def serve(self, engine: Engine) -> float:
        s = colab.settings(engine.config)
        problem = self.problem(engine, has_work=bool(self.reserved_ids(1)))
        if problem:
            self.stop(engine, problem)
            return IDLE_POLL_SECONDS
        if self.started_utc is not None and \
                budget.period_start(engine, self.utcnow()) != budget.period_start(engine, self.started_utc):
            # A new budget period: this session's overhead (its idle_tail) belongs to the old one;
            # the queue opens a session of the new period on the next decision
            self.stop(engine, "the budget period changed")
            return 0.0
        age = self.clock() - self.started_unix
        if age + colab.block_deadline_seconds(engine.config, s.block_max_items) >= s.max_session_seconds:
            # CA7: stopped before the limit, with room for a whole block; a queue still
            # waiting opens a new session on the next decision
            self.stop(engine, "the session reached its maximum length")
            return 0.0
        ids = self.reserved_ids(s.block_max_items)
        if ids:
            self.run_block(engine, ids)
            return 0.0
        self._record("ready")
        if self.clock() - self.last_item_unix >= s.idle_stop_seconds:
            self.stop(engine, f"no item for {s.idle_stop_seconds}s")
            return IDLE_POLL_SECONDS
        return SERVE_POLL_SECONDS

    def reserved_ids(self, limit: int) -> List[int]:
        db = _session(self.session_factory)
        try:
            return [u for u, in db.query(EngineUsage.id).filter(
                EngineUsage.engine_id == self.engine_id, EngineUsage.kind == "job",
                EngineUsage.status == "reserved").order_by(EngineUsage.id).limit(limit)]
        finally:
            db.close()

    def _read(self, usage_id: int):
        db = _session(self.session_factory)
        try:
            usage = db.get(EngineUsage, usage_id)
            d = ledger.dispatch_of(db, usage) if usage is not None else None
            for row in (usage, d):
                if row is not None:
                    db.expunge(row)
            return usage, d
        finally:
            db.close()

    def _requeue(self, usage_id: int, code: str, detail: str, seconds: float, *, counts: bool = False,
                 actual: Decimal = Decimal("0")) -> None:
        """The item goes back to the backlog, uncharged unless `actual`: its time stays in the idle_tail"""
        usage, _ = self._read(usage_id)
        if usage is not None and settle_if_terminal(usage, self.holder, self.session_factory):
            return  # cancelled or completed meanwhile: never requeued
        _, change = ledger.settle_failed(usage_id, self.holder, error_code=code[:32], detail=detail, counts=counts,
                                         terminal=False, session_factory=self.session_factory, actual_usd=actual,
                                         cost_basis="shared", measured_seconds=round(max(seconds, 0.0), 3),
                                         container_id=self.handle.name if self.handle else None)
        ledger.apply_job_change(self.redis_client, change)

    def _claim(self, usage_ids: List[int], beating: Optional[List[int]] = None) -> List[int]:
        claimed = beating if beating is not None else []
        for usage_id in usage_ids:
            now = self.utcnow()
            outcome, reason, change = ledger.claim_remote(usage_id, self.holder, str(uuid.uuid4()),
                                                          remote.claim_check(VISION, now),
                                                          session_factory=self.session_factory, now=now,
                                                          local_only=remote.LOCAL_ONLY_REFUSALS)
            if outcome == ledger.CLAIMED:
                claimed.append(usage_id)  # heartbeated from now on when it is the beat's list
            else:
                ledger.apply_job_change(self.redis_client, change)
                if reason:
                    logger.info(f"[ENGINES] colab usage {usage_id} refused at claim: {reason}; requeued")
        return list(claimed)

    def _prepare(self, engine: Engine, usage_ids: List[int], max_bytes: int) -> List[Prepared]:
        prepared, total = [], 0
        for usage_id in usage_ids:
            usage, d = self._read(usage_id)
            try:
                if usage is None or d is None or not d.payload:
                    raise EngineError(ErrorCode.INTERNAL, "the backlog row of this attempt is gone")
                operation = remote_vision.operation_of(d.payload)
                path = remote_vision.resolve_image(usage.job_id, d.payload)
                if not remote._job_open(self.session_factory, usage.job_id):
                    _, change = ledger.settle_failed(usage_id, self.holder, error_code="CANCELLED",
                                                     detail="job no longer open", counts=False, terminal=True,
                                                     outcome="cancelled", session_factory=self.session_factory)
                    ledger.apply_job_change(self.redis_client, change)
                    remote_vision.release(usage.job_id)
                    continue
                data = path.read_bytes()
                if prepared and total + len(data) > max_bytes:
                    self._requeue(usage_id, "BLOCK_FULL", "the block reached its byte limit", 0.0)
                    continue
                remote._set_processing(self.session_factory, self.redis_client, usage.job_id)
                prepared.append(Prepared(usage_id, usage.job_id, operation, path, data,
                                         remote_vision.request_options(operation, d.payload)))
                total += len(data)
            except EngineError as e:
                if usage is None:
                    continue
                change = remote._fail(usage, engine, self.holder, e, None, Decimal("0"), self.monotonic(),
                                      self.session_factory, self.utcnow)
                ledger.apply_job_change(self.redis_client, change)
                if change is not None and change.status == "failed" and usage is not None:
                    remote_vision.release(usage.job_id)
        return prepared

    def run_block(self, engine: Engine, usage_ids: List[int]) -> None:
        s = colab.settings(engine.config)
        transport, handle = self.adapter.transport, self.handle
        # One beat for the whole block, from the first claim to the last settle: the lease and every
        # claimed row stay ours while a large block is claimed and read, run, and stored
        beat = _Beat(self, [])
        beat.start()
        failure, items, block_id = None, [], None
        try:
            claimed = self._claim(usage_ids, beat.usage_ids)
            items = self._prepare(engine, claimed, s.max_block_bytes)
            if not items:
                return
            if beat.lost and not self.lease():
                for item in items:  # another process drives the engine now: nothing was sent
                    self._requeue(item.usage_id, ErrorCode.TRANSIENT, "colab lease lost before the block", 0.0)
                return
            self.blocks += 1
            block_id = f"{handle.name}#{self.blocks}"
            deadline = colab.block_deadline_seconds(engine.config, len(items))
            spawned = self.utcnow()
            for item in items:
                ledger.record_call(item.usage_id, self.holder, block_id, spawned,
                                   spawned + timedelta(seconds=deadline + 60), session_factory=self.session_factory)
            block = {"protocol": runner_module().PROTOCOL_VERSION, "block_id": block_id,
                     "items": [{"id": str(item.usage_id), "operation": item.operation,
                                "suffix": item.path.suffix.lower(), "options": item.options,
                                "data": base64.b64encode(item.data).decode()} for item in items]}
            started = self.monotonic()
            try:
                payload = transport.execute(handle, adapter_module().block_code(block, transport.cli),
                                            timeout=deadline)
                results = parse_block(payload, block_id, {str(item.usage_id) for item in items})
            except Exception as e:  # noqa: BLE001
                failure = e
                seconds = self.monotonic() - started
                code, detail = adapter_module().classify(e)
                logger.warning(f"[ENGINES] colab {engine.slug}: block {block_id} of {len(items)} failed after "
                               f"{seconds:.0f}s: {code} {detail}; its items go back to the backlog")
                for item in items:
                    self._requeue(item.usage_id, ErrorCode.TRANSIENT, f"colab block lost: {code}", seconds)
            else:
                self.block_failures = 0
                self._settle_block(engine, items, results, self.monotonic() - started, block_id)
        finally:
            # Always: a beat left running would keep failed rows alive for ever (the sweeper never
            # recovers them) and keep announcing a session that may be gone
            beat.stop()
        if failure is not None:
            self._after_failed_block(engine, failure)
            self._kick()
            return
        if beat.lost and not self.lease():
            logger.warning(f"[ENGINES] colab {engine.slug}: lease lost during block {block_id}; session left "
                           f"to its holder")
            transport.disconnect(handle)
            self.handle = None

    def _after_failed_block(self, engine: Engine, exc: BaseException) -> None:
        """A lost session gets one reconnect; a block that failed otherwise twice in a row stops it"""
        transport, handle = self.adapter.transport, self.handle
        lost = isinstance(exc, (adapter_module().SessionLost, TimeoutError))
        if not lost:
            self.block_failures += 1
            if self.block_failures < MAX_BLOCK_FAILURES and adapter_module().NOT_LOADED not in str(exc):
                return
            self.stop(engine, f"{self.block_failures} blocks failed in a row")
            return
        try:
            transport.connect(handle)
            payload = transport.execute(handle, adapter_module().ping_code(transport.cli),
                                        timeout=adapter_module().PING_TIMEOUT_SECONDS)
            if payload.get("loaded") and payload.get("fingerprint") == adapter_module().fingerprint():
                logger.info(f"[ENGINES] colab {engine.slug}: session {handle.name} reconnected")
                return
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[ENGINES] colab {engine.slug}: reconnect failed: {adapter_module().classify(e)[1]}")
        self.stop(engine, "the session was lost mid-block")

    def _settle_block(self, engine: Engine, items: List[Prepared], results: Dict[str, Dict[str, Any]],
                      seconds: float, block_id: str) -> None:
        """Each item ends like a Modal vision item; the block's time is shared by duration_ms (CA11)"""
        usage_info = results.pop("__usage__", {})
        done = [item for item in items if str(item.usage_id) in results]
        durations = {item.usage_id: max(int(results[str(item.usage_id)].get("duration_ms") or 0), 0)
                     for item in done}
        total_ms = sum(durations.values())
        ended = self.utcnow()
        started_at = ended - timedelta(seconds=seconds)
        any_ok = False
        for item in items:
            if item not in done:
                self._requeue(item.usage_id, ErrorCode.TRANSIENT, "no result for the item in its block", seconds)
                continue
            share = (durations[item.usage_id] / total_ms) if total_ms else 1.0 / len(done)
            item_seconds = seconds * share
            actual = colab.round_down(Decimal(str(item_seconds)) * self.rate)
            self.attributed_usd += actual
            entry = results[str(item.usage_id)]
            units = {"images": 1, "compute_type": usage_info.get("compute_type"), "colab_session": self.handle.name,
                     "block": block_id, "torch": usage_info.get("torch"), "gpu": usage_info.get("gpu")}
            used = Usage(measured_seconds=round(item_seconds, 3), reported_seconds=durations[item.usage_id] / 1000.0,
                         container_id=self.handle.name, exec_started_at=started_at, exec_ended_at=ended, units=units)
            try:
                any_ok |= self._finish_item(engine, item, entry, usage_info, actual, used)
            except Exception as e:  # noqa: BLE001 - one item's storage failure never loses the others
                logger.error(f"[ENGINES] colab usage {item.usage_id}: finishing failed: "
                             f"{redact(str(e))[:200]}", exc_info=True)
                usage, _ = self._read(item.usage_id)
                if usage is not None and settle_if_terminal(usage, self.holder, self.session_factory):
                    continue  # the result was stored (or the job ended): never run again
                _, change = ledger.settle_failed(item.usage_id, self.holder, error_code=ErrorCode.INTERNAL,
                                                 detail=f"{type(e).__name__}", counts=True, terminal=False,
                                                 session_factory=self.session_factory, actual_usd=actual,
                                                 cost_basis="shared", measured_seconds=used.measured_seconds,
                                                 container_id=self.handle.name)
                ledger.apply_job_change(self.redis_client, change)
        self.block_seconds += seconds
        self.items += len(done)
        self.last_item_unix = self.clock()
        if done:
            self._clear_backoff()
        if any_ok:
            remote._mark_engine(self.session_factory, engine.id, None, "", self.utcnow(), feature=VISION)
        colab.write_owned(self.redis, self.engine_id, self.handle.name, self._owned_entry())
        self._record("ready")
        logger.info(f"[ENGINES] colab {engine.slug}: block {block_id}: {len(done)} of {len(items)} items in "
                    f"{seconds:.1f}s")
        budget_watch.check(engine.id, session_factory=self.session_factory, now=self.utcnow())
        self._kick()

    def _finish_item(self, engine: Engine, item: Prepared, entry: Dict[str, Any], usage_info: Dict[str, Any],
                     actual: Decimal, used: Usage) -> bool:
        basis = {"cost_basis": "shared"}
        if not remote._job_open(self.session_factory, item.job_id):
            ledger.settle_failed(item.usage_id, self.holder, error_code="CANCELLED", detail="job no longer open",
                                 counts=False, terminal=True, outcome="cancelled",
                                 session_factory=self.session_factory, actual_usd=actual,
                                 container_id=used.container_id, measured_seconds=used.measured_seconds, **basis)
            remote_vision.release(item.job_id)
            return False
        # The block names items by usage id; remote_vision.finish expects the job's id, as Modal sends it
        output = {"images": [{**{k: v for k, v in entry.items() if k != "duration_ms"}, "id": item.job_id}],
                  "model": usage_info.get("model"), "revision": usage_info.get("revision"),
                  "device": f"colab:{self.gpu}"}
        item_error = remote_vision.finish(item.job_id, item.operation, item.path, output, used.units)
        if item_error is not None:
            remote._settle_item_error(item.usage_id, engine, self.holder, item_error, actual, used,
                                      remote.REMOTE_FEATURES[VISION], self.session_factory, self.utcnow,
                                      redis_client=self.redis_client, **basis)
            remote_vision.release(item.job_id)
            return False
        ledger.settle_succeeded(item.usage_id, self.holder, measured_seconds=used.measured_seconds,
                                session_factory=self.session_factory, actual_usd=actual,
                                reported_seconds=round(used.reported_seconds or 0, 3), container_id=used.container_id,
                                exec_started_at=used.exec_started_at, exec_ended_at=used.exec_ended_at,
                                units=used.units, **basis)
        remote_vision.release(item.job_id)
        return True

    def _kick(self) -> None:
        if self.celery is not None:
            try:
                dispatch.kick(self.celery, self.redis_client)
            except Exception:
                pass

    # --- stopping (CA7, CA8) -------------------------------------------------------------------

    def stop(self, engine: Optional[Engine], reason: str) -> None:
        engine = engine or self._engine()
        self._stop_session(engine, reason, backoff=True)

    def _stop_session(self, engine: Optional[Engine], reason: str, backoff: bool) -> None:
        handle = self.handle
        if handle is None:
            return
        # Under the lease, renewed, and checked again before the session is unassigned and its
        # records dropped: a session another process has taken over is never torn down from here
        beat = _Beat(self, [], state="stopping")
        beat.start()
        try:
            self._stop_owned(engine, handle, reason, backoff, beat)
        finally:
            beat.stop()

    def _stop_owned(self, engine: Optional[Engine], handle, reason: str, backoff: bool, beat) -> None:
        self._record("stopping")
        # Reservations nobody claimed go back to the backlog before the session goes
        for usage_id in self.reserved_ids(10_000):
            _, change = ledger.release(usage_id, error_code="COLAB_STOPPED", session_factory=self.session_factory)
            ledger.apply_job_change(self.redis_client, change)
        if engine is not None and self.adapter is not None:
            # The session's last stretch, read at its boundary while it is still assigned (its rate is
            # still the account's own); the drops after it are not this engine's
            self.track_usage(engine, force=True, ours=True)
        if beat.lost or not self.lease():
            logger.warning(f"[ENGINES] colab {self.engine_id}: lease lost while stopping {handle.name}; "
                           f"left to its holder")
            self.adapter.transport.disconnect(handle)
            self.handle = None
            return
        stopped = self._unassign(handle)
        if stopped:
            # The boundary sample above was the session's last: later drops are not this engine's
            self._session_since_reading = False
        ended = self.utcnow()
        if stopped:
            if engine is not None:
                self.write_idle_tail(engine, handle.name, self.started_utc or ended, ended, self.attributed_usd,
                                     self.block_seconds, self.rate, self.items)
                self._recheck_divergence(engine)
            colab.drop_owned(self.redis, self.engine_id, handle.name)
        else:  # kept as owned: the next recover() tries again
            colab.write_owned(self.redis, self.engine_id, handle.name, self._owned_entry(stop_failed=_iso(ended)))
        self._drop_record()
        logger.info(f"[ENGINES] colab {getattr(engine, 'slug', self.engine_id)}: session {handle.name} "
                    f"{'stopped' if stopped else 'NOT stopped'} ({reason}); {self.items} items in {self.blocks} "
                    f"blocks, {self.block_seconds:.0f}s of blocks in {(ended - (self.started_utc or ended)).total_seconds():.0f}s")
        served = self.items
        self.handle = None
        self._kick()
        if backoff and engine is not None and not served:
            self._backoff(engine, "NO_ITEMS", "the session served no item")

    def _recheck_divergence(self, engine: Engine) -> None:
        """
        The ledger against the balance once the session's idle_tail is booked: the boundary reading
        was taken while it ran (no comparison then), and a paused engine takes no later reading
        """
        if not getattr(self, "_last_read_ok", False):
            return  # the boundary reading failed: the stored balance predates the session's end
        try:
            tracked = ((self._engine() or engine).config or {}).get("colab_usage") or {}
            if tracked.get("last_balance") is None:
                return
            record_usage(engine.id, float(tracked["last_balance"]), float(tracked.get("last_rate") or 0),
                         int(tracked.get("last_count") or 0), ours=False, our_rate=colab.cu_per_hour(engine.config),
                         session_factory=self.session_factory, now=self.utcnow(), live=False)
        except Exception as e:  # noqa: BLE001 - an alert never fails a stop
            logger.warning(f"[ENGINES] colab {engine.slug}: divergence check failed: {type(e).__name__}")

    def _unassign(self, handle) -> bool:
        if not self.adapter.owns(handle.name):  # CA8: never a session without this engine's prefix
            logger.error(f"[ENGINES] colab {self.engine_id}: refusing to stop {handle.name!r} (not this engine's)")
            return False
        try:
            self.adapter.transport.unassign(handle)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[ENGINES] colab {self.engine_id}: stop of {handle.name} failed: "
                           f"{adapter_module().classify(e)[1]}")
            return False

    def _drop_record(self) -> None:
        try:
            colab.drop_session(self.redis, self.engine_id)
        except Exception:
            pass

    def write_idle_tail(self, engine: Engine, name: str, started: datetime, ended: datetime,
                        attributed: Decimal, block_seconds: float, rate: Decimal, items: int) -> Optional[int]:
        """
        The session's billed time not charged to an item (CA11): items + this row = the
        session's whole time x rate. One row per session (container_id = name,
        segment_start = its start: a second write is a no-op).
        """
        # Whole seconds, as the owned entry stores it (_iso): a recovery writing the same session's
        # tail hits the same (container_id, kind, segment_start) key and is a no-op, never a second charge
        started = started.replace(microsecond=0)
        billed = max((ended - started).total_seconds(), 0.0)
        total = colab.round_up(Decimal(str(billed)) * rate)
        # What the session's items paid, from the ledger: a snapshot in Redis may predate the
        # last settles of a manager that died (the items would be charged again here)
        attributed = self._items_usd(engine.id, name)  # committed item charges only, never a running total
        idle = max(total - attributed, Decimal("0"))
        now = self.utcnow()

        def work(db):
            row = EngineUsage(kind="idle_tail", engine_id=engine.id, feature=VISION,
                              period_start=budget.period_start(engine, started), status="settled",
                              outcome="succeeded", counts_toward_attempts=False, container_id=name[:128],
                              segment_start=started, exec_started_at=started, exec_ended_at=ended,
                              measured_seconds=round(max(billed - block_seconds, 0.0), 3), actual_usd=idle,
                              cost_basis="shared", rate_usd_per_s=rate, estimated_usd=0, reserved_usd=0,
                              created_at=now, finished_at=now, placed_by="dispatcher",
                              units={"session_seconds": round(billed, 3), "block_seconds": round(block_seconds, 3),
                                     "items": items, "billed_usd": str(total), "items_usd": str(attributed)})
            db.add(row)
            db.flush()
            return row.id
        try:
            return ledger.run_txn(self.session_factory, work)
        except IntegrityError:
            return None  # already written for this session

    def _items_usd(self, engine_id: str, name: str) -> Decimal:
        db = _session(self.session_factory)
        try:
            value = db.query(func.sum(EngineUsage.actual_usd)).filter(
                EngineUsage.engine_id == engine_id, EngineUsage.kind == "job", EngineUsage.status == "settled",
                EngineUsage.container_id == name[:128]).scalar()
            return Decimal(str(value)) if value is not None else Decimal("0")
        finally:
            db.close()

    # --- recovery (§4.7) -------------------------------------------------------------------------

    def recover(self, engine: Engine) -> None:
        """Sessions this engine owns but no manager holds: adopt the live one if it may serve, stop the rest"""
        owned = colab.read_owned(self.redis, self.engine_id)
        if not owned:
            return
        # The lease is renewed while sessions are adopted or stopped (each may take a minute), and
        # checked again before either: a session another process took over is never touched
        beat = _Beat(self, [], state="recovering")
        beat.start()
        try:
            self._recover(engine, owned, beat)
        finally:
            beat.stop()

    def _still_ours(self, beat) -> bool:
        return not beat.lost and self.lease()

    def _recover(self, engine: Engine, owned: Dict[str, Dict[str, Any]], beat) -> None:
        transport = self.adapter.transport
        record = colab.read_session(self.redis, self.engine_id) or {}
        try:
            assigned = transport.assigned()
        except Exception as e:  # noqa: BLE001 - try again on the next cycle
            logger.warning(f"[ENGINES] colab {engine.slug}: assignments unreadable: {adapter_module().classify(e)[1]}")
            return
        for name, entry in owned.items():
            if not self._still_ours(beat):
                if self.handle is not None:
                    transport.disconnect(self.handle)
                    self.handle = None
                return
            if not self.adapter.owns(name):
                continue  # CA8: never touched
            gpu = entry.get("gpu") or "T4"
            endpoint = entry.get("endpoint")
            if not endpoint and entry.get("nbh"):
                try:
                    endpoint = transport.find(entry["nbh"], gpu)
                except Exception:
                    continue
            started = datetime.fromisoformat(entry["started_at"]) if entry.get("started_at") else self.utcnow()
            attributed = Decimal(str(entry.get("attributed_usd") or 0))
            rate = Decimal(str(entry.get("rate") or colab.rate_usd_per_s(engine.config)))
            block_seconds, items = float(entry.get("block_seconds") or 0), int(entry.get("items") or 0)
            if not endpoint or (assigned is not None and endpoint not in assigned):
                if endpoint:  # it ended without us (Colab stopped it): bill up to our last trace of it
                    ended = datetime.fromisoformat(entry.get("updated_at")) if entry.get("updated_at") else started
                    self.write_idle_tail(engine, name, started, ended, attributed, block_seconds, rate, items)
                colab.drop_owned(self.redis, self.engine_id, name)
                continue
            handle = adapter_module().Handle(name=name, nbh=entry.get("nbh") or "", endpoint=endpoint,
                                             kernel_id=entry.get("kernel_id"))
            attributed = self._items_usd(engine.id, name)
            if (self.handle is None and record.get("name") == name and self.problem(engine) is None
                    and self._adopt(handle) and self._still_ours(beat)):
                self.handle, self.started_utc = handle, started
                self.started_unix = self.clock() - (self.utcnow() - started).total_seconds()
                self.block_seconds, self.attributed_usd, self.rate = block_seconds, attributed, rate
                self.items, self.blocks, self.block_failures = items, 0, 0
                self.last_item_unix, self.gpu = self.clock(), gpu
                self._record("ready")
                logger.info(f"[ENGINES] colab {engine.slug}: adopted session {name}")
                continue
            if not self._still_ours(beat):
                transport.disconnect(handle)
                return
            self._stop_orphan(engine, handle, started, attributed, block_seconds, rate, items)

    def _stop_orphan(self, engine: Engine, handle, started: datetime, attributed: Decimal, block_seconds: float,
                     rate: Decimal, items: int) -> None:
        """An owned session no manager holds and that will not be adopted: stopped and billed (CA8)"""
        if self.handle is None:
            # No session of ours is live: what the dead one reserved goes back to the backlog
            for usage_id in self.reserved_ids(10_000):
                _, change = ledger.release(usage_id, error_code="COLAB_STOPPED", session_factory=self.session_factory)
                ledger.apply_job_change(self.redis_client, change)
            self._drop_record()
        if self._unassign(handle):
            self.write_idle_tail(engine, handle.name, started, self.utcnow(), attributed, block_seconds, rate, items)
            colab.drop_owned(self.redis, self.engine_id, handle.name)
            logger.info(f"[ENGINES] colab {engine.slug}: stopped orphaned session {handle.name}")

    def _adopt(self, handle) -> bool:
        transport = self.adapter.transport
        try:
            if not transport.refresh(handle):
                return False
            transport.connect(handle)
            payload = transport.execute(handle, adapter_module().ping_code(transport.cli),
                                        timeout=adapter_module().PING_TIMEOUT_SECONDS)
            return bool(payload.get("loaded")) and payload.get("fingerprint") == adapter_module().fingerprint()
        except Exception:  # noqa: BLE001
            return False

    # --- `colab usage` (CA13) --------------------------------------------------------------------

    def track_usage(self, engine: Engine, *, force: bool = False, ours: Optional[bool] = None) -> None:
        """`colab usage` on its cadence; `force` at a session's boundaries, `ours` saying whose the drop is"""
        interval = USAGE_WITH_SESSION_SECONDS if self.handle is not None else USAGE_WITHOUT_SESSION_SECONDS
        now = self.clock()
        if not force and now - self._usage_checked < interval:
            return
        self._usage_checked = now
        self._last_read_ok = False
        try:
            balance, rate, count = self.adapter.transport.usage()
        except Exception as e:  # noqa: BLE001 - next interval
            logger.warning(f"[ENGINES] colab {engine.slug}: usage unreadable: {adapter_module().classify(e)[1]}")
            return
        self._last_read_ok = True
        if ours is None:
            ours = self._session_since_reading or self.handle is not None
        self._session_since_reading = self.handle is not None
        record_usage(engine.id, balance, rate, count, ours=ours, our_rate=colab.cu_per_hour(engine.config),
                     session_factory=self.session_factory, now=self.utcnow(),
                     # An owned session not recovered yet counts as live: its opening and idle time are
                     # not booked until recover() stops it (no divergence comparison before that)
                     live=self.handle is not None, pending=bool(colab.read_owned(self.redis, self.engine_id)))


def record_usage(engine_id: str, balance: float, rate: float, count: int, *, ours: bool, our_rate: Decimal,
                 session_factory=None, now: Optional[datetime] = None, live: bool = False,
                 pending: bool = False) -> Dict[str, Any]:
    # `live`: this engine's session is assigned right now (the rate may be learned only then, and the
    # ledger is not compared with the balance: the session's idle_tail is booked only at its stop)
    """
    Fold one `colab usage` reading into config["colab_usage"] and provider_reported_usd (CA13).
    A drop of the balance counts only when this engine had a session since the previous
    reading, shared by rate when other sessions ran on the account (count > 1). A rise
    (the monthly renewal) never counts. The rate is learned while ours was alone.
    """
    now = now or datetime.utcnow()

    def work(db):
        row = db.query(Engine).filter(Engine.id == engine_id).with_for_update().one()
        config = dict(row.config or {})
        tracked = dict(config.get("colab_usage") or {})
        start = budget.period_start(row, now)
        if tracked.get("period") != start.isoformat():
            tracked = {"period": start.isoformat(), "consumed_cu": "0", "last_balance": tracked.get("last_balance")}
        consumed = Decimal(str(tracked.get("consumed_cu") or 0))
        previous = tracked.get("last_balance")
        if ours and previous is not None and balance < float(previous):
            drop = Decimal(str(float(previous) - balance))
            share = Decimal("1") if count <= 1 else (
                min(Decimal("1"), our_rate / Decimal(str(rate))) if rate > 0 else Decimal("0"))
            consumed += drop * share
        if live and count == 1 and rate > 0:  # the only assignment is ours: its rate is ours
            tracked["cu_per_hour"] = str(round(rate, 4))
        tracked.update(consumed_cu=str(consumed), last_balance=balance, last_rate=rate, last_count=count,
                       last_at=_iso(now))
        reported = colab.round_down(consumed * colab.settings(config).usd_per_cu)
        if row.provider_reported_period == start and row.provider_reported_usd is not None:
            reported = max(reported, Decimal(str(row.provider_reported_usd)))
        row.provider_reported_usd, row.provider_reported_period, row.provider_reported_at = reported, start, now
        if balance <= 0:
            row.health, row.health_reason = "exhausted", "QUOTA_EXHAUSTED: the Colab account has no compute units left"
            row.health_until = budget.period_end(row, now)
        # §4.6: the ledger against the balance drop, once per period when they differ by more than 20 %
        alert = None
        booked = budget.settled(db, row.id, start)
        larger = max(booked, reported)
        # Only once a drop was attributed: before it (the period's first reading) there is nothing to compare
        # Nor while a session runs: its opening and idle time are booked (idle_tail) only when it stops
        # `pending`: an owned session not recovered yet - its costs are unbooked too, but it may already be
        # gone, so it never lets the rate be learned (only `live` does)
        if (not live and not pending and reported > 0 and larger >= DIVERGENCE_MIN_USD and abs(booked - reported) > DIVERGENCE_RATIO * larger
                and tracked.get("divergence_alerted") != start.isoformat()):
            tracked["divergence_alerted"] = start.isoformat()
            alert = {"slug": row.slug, "ledger_usd": str(booked), "reported_usd": str(reported),
                     "consumed_cu": str(consumed), "period": start.isoformat()}
        # One assignment of a new dict, after every read: an in-place change of the loaded
        # JSON would not be seen as a change once the session autoflushed it
        row.config = {**config, "colab_usage": dict(tracked)}
        return tracked, alert
    tracked, alert = ledger.run_txn(session_factory, work)
    if alert is not None:
        alerts.alert(alerts.COST_DIVERGENCE, alert["slug"],
                     f"colab: the ledger booked US$ {alert['ledger_usd']} this period, the Colab balance dropped "
                     f"US$ {alert['reported_usd']} ({alert['consumed_cu']} CU) while its sessions ran",
                     {k: v for k, v in alert.items() if k != "slug"}, now=now)
    return tracked


class _Beat(threading.Thread):
    """Renews the block's rows, the session record and the lease while the block runs"""

    def __init__(self, manager: Manager, usage_ids: List[int], state: str = "ready"):
        super().__init__(name=f"colab-beat-{manager.engine_id[:8]}", daemon=True)
        self.manager, self.usage_ids, self.state = manager, usage_ids, state
        self.lost = False  # the lease went to another process meanwhile
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.wait(HEARTBEAT_SECONDS):
            for usage_id in self.usage_ids:
                try:
                    ledger.heartbeat(usage_id, self.manager.holder, session_factory=self.manager.session_factory)
                except Exception:
                    pass
            if not self.manager.lease():
                self.lost = True
                continue
            self.manager._record(self.state, busy=True)

    def stop(self) -> None:
        self._stop.set()


def parse_block(payload: Dict[str, Any], block_id: str, ids: set) -> Dict[str, Dict[str, Any]]:
    """id -> validated entry of a block's result (vision_protocol's checks), plus "__usage__"; raises on a bad shape"""
    from workers.engines.modal_apps import vision_protocol

    if payload.get("protocol") != runner_module().PROTOCOL_VERSION or payload.get("block_id") != block_id:
        raise EngineError(ErrorCode.INTERNAL, "invalid block result: protocol or block id")
    items = payload.get("items")
    if not isinstance(items, list):
        raise EngineError(ErrorCode.INTERNAL, "invalid block result: items")
    out: Dict[str, Dict[str, Any]] = {}
    for index, raw in enumerate(items):
        if not isinstance(raw, dict) or str(raw.get("id")) not in ids:
            continue
        try:
            entry = vision_protocol._image_result({k: raw.get(k) for k in ("id", "operation", "ok", "output", "error")
                                                   if k in raw}, index)
        except vision_protocol.ProtocolError:
            continue  # this item has no usable result: it is requeued
        entry["duration_ms"] = raw.get("duration_ms") if isinstance(raw.get("duration_ms"), int) else 0
        out[entry["id"]] = entry
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    out["__usage__"] = {k: (str(usage.get(k))[:128] if usage.get(k) is not None else None)
                        for k in ("model", "revision", "compute_type", "gpu", "torch", "transformers")}
    return out


def adapter_module():
    from workers.engines.adapters import colab as module
    return module


def runner_module():
    from workers.engines import colab_runner
    return colab_runner


# --- what remote.run does with a colab row (the sweeper's messages) ------------------------------


def on_execute_message(usage: EngineUsage, engine: Engine, *, session_factory=None, celery=None,
                       redis_client=None, clock=datetime.utcnow) -> str:
    """
    execute_remote for a colab row: the manager claims reservations itself, so a reserved
    row is left to it (the sweeper releases one nobody claims). A spawning/running row
    whose holder stopped heartbeating lost its session (the manager died): it is taken
    over and requeued uncharged, not counted (CA10).
    """
    if usage.status == "reserved":
        return "queued:colab"
    now = clock()
    age = (now - usage.heartbeat_at).total_seconds() if usage.heartbeat_at else None
    if age is not None and age < remote.LIVE_HOLDER_SECONDS:
        return "busy"
    holder = f"{ledger.holder_id()}:{threading.get_ident()}"
    if not ledger.take_over(usage.id, holder, usage.heartbeat_at, session_factory=session_factory, now=now):
        return "busy"

    ended = settle_if_terminal(usage, holder, session_factory)
    if ended:
        return f"{ended}:colab"
    change = remote._fail(usage, engine, holder,
                          EngineError(ErrorCode.TRANSIENT, "the colab session holding this item was lost"),
                          None, Decimal("0"), time.monotonic(), session_factory, clock)
    ledger.apply_job_change(redis_client, change)
    if celery is not None:
        dispatch.kick(celery, redis_client)
    return "requeued:colab"


def settle_if_terminal(usage: EngineUsage, holder: str, session_factory=None) -> Optional[str]:
    """
    A row about to go back to the backlog whose subject already ended is closed instead: requeue
    would reset a cancelled or completed job to PENDING and run it again. "succeeded" (finish()
    persisted the result), "cancelled" (the job was cancelled or failed for good), or None.
    """
    def state_of(db):
        d = ledger.dispatch_of(db, usage)
        return ledger.subject_state(db, usage.subject_type, usage.subject_id, usage.job_id,
                                    ledger.page_number_of(d))[0]
    state = ledger.run_txn(session_factory, state_of)
    if state == "completed":
        ledger.settle_succeeded(usage.id, holder, measured_seconds=0, session_factory=session_factory,
                                actual_usd=Decimal("0"), cost_basis="shared")
    elif state == "closed":
        ledger.settle_closed(usage.id, holder, outcome="cancelled", counts=False, session_factory=session_factory,
                             actual_usd=Decimal("0"), cost_basis="shared", error_code="CANCELLED")
    else:
        return None
    remote_vision.release(usage.job_id)
    return "succeeded" if state == "completed" else "cancelled"


# --- the supervisor (one per worker-remote process) ---------------------------------------------

_stop = threading.Event()
_managers: Dict[str, threading.Thread] = {}


def colab_engine_ids(session_factory=None) -> List[str]:
    db = _session(session_factory)
    try:
        return [e for e, in db.query(Engine.id).filter(Engine.adapter_type == colab.ADAPTER)]
    finally:
        db.close()


def supervise(celery=None, session_factory=None) -> None:
    while not _stop.is_set():
        try:
            for engine_id in colab_engine_ids(session_factory):
                thread = _managers.get(engine_id)
                if thread is None or not thread.is_alive():
                    manager = Manager(engine_id, session_factory=session_factory, celery=celery)
                    thread = threading.Thread(target=manager.run, args=(_stop,), daemon=True,
                                              name=f"colab-{engine_id[:8]}")
                    _managers[engine_id] = thread
                    thread.start()
        except Exception as e:  # noqa: BLE001 - the supervisor never dies
            logger.warning(f"[ENGINES] colab supervisor: {type(e).__name__}: {redact(str(e))[:200]}")
        _stop.wait(SUPERVISOR_SECONDS)


def start_supervisor(celery=None) -> threading.Thread:
    thread = threading.Thread(target=supervise, args=(celery,), daemon=True, name="colab-supervisor")
    thread.start()
    return thread


SHUTDOWN_WAIT_SECONDS = 60


def stop_supervisor(wait_seconds: float = SHUTDOWN_WAIT_SECONDS) -> None:
    """Stop every manager and wait (bounded) for each to stop its session: no paid runtime is left behind"""
    _stop.set()
    deadline = time.monotonic() + wait_seconds
    for thread in list(_managers.values()):
        thread.join(max(deadline - time.monotonic(), 0))
