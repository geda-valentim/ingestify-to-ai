"""Paid warm overrides, their expiry by the watchdog and the reservations behind them.

Regression for the silent pause: every paid deploy recorded a maintenance with
warm_until=None, the watchdog "expired" it on its first pass, sent max_containers=0
to Modal and paused the engine without an audit row, and the US$ reservation was
never released.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from shared.config import get_settings
from shared.database import Base
from shared.engine_control import repair, service
from shared.engine_control.models import (
    ControlResource,
    EngineOperation,
    OperationOutbox,
    OperationPlan,
    RuntimeProfile,
)
from shared.engines import budget, store
from shared.models import AdminAudit, Engine
from workers.engine_control import runner, watchdog
from workers.engine_control.modal import ModalControlAdapter

KEY = "modal:ident:main:ingestify-whisper"
VISION_KEY = "modal:ident:main:ingestify-vision"


class FakeRunner:
    """The deployed WhisperRunner class as the control adapter sees it."""

    def __init__(self):
        self.autoscaler = []
        self.alive = 0
        self.spawned = 0
        outer = self
        self.transcribe = SimpleNamespace(
            get_current_stats=lambda: SimpleNamespace(num_total_runners=outer.alive)
        )

        def spawn():
            outer.spawned += 1
            n = outer.spawned
            return SimpleNamespace(
                get=lambda timeout=None: {
                    "ready": True,
                    "fingerprint": "fp",
                    "container_id": f"c{n}",
                }
            )

        self.control_probe = SimpleNamespace(spawn=spawn)

    def update_autoscaler(self, **kwargs):
        self.autoscaler.append(kwargs)
        if kwargs["max_containers"] == 0:
            self.alive = 0
        else:
            self.alive = max(self.alive, kwargs["min_containers"])


@pytest.fixture
def world(monkeypatch):
    db_engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(db_engine)
    Session = sessionmaker(bind=db_engine)
    monkeypatch.setattr(get_settings(), "engine_control_enabled", True)
    fake = FakeRunner()
    monkeypatch.setattr(
        ModalControlAdapter, "_adapter",
        lambda self, engine, feature="transcription": SimpleNamespace(_runner=lambda: fake)
    )
    from workers.engines import modal_deploy

    monkeypatch.setattr(
        modal_deploy,
        "deploy",
        lambda *a, **k: {"fingerprint": "fp", "control_protocol": 1},
    )
    import shared.redis_client as redis_client

    monkeypatch.setattr(
        redis_client,
        "get_redis_client",
        lambda: SimpleNamespace(client=SimpleNamespace(set=lambda *a, **k: None)),
    )
    with Session() as db:
        db.add(
            Engine(
                id="m1",
                slug="modal_1",
                display_name="Modal 1",
                adapter_type="modal",
                status="active",
                config={"control_identity": "ident", "features": {}},
                deployments={"transcription": {"fingerprint": "fp", "control_protocol": 1}},
                limit_usd=50,
                min_remaining_usd=0,
                credentials_sealed=b"sealed",
                version=5,
            )
        )
        db.add(ControlResource(key=KEY, owner_engine_id="m1"))
        db.add(ControlResource(key=VISION_KEY, owner_engine_id="m1"))
        db.commit()
    yield SimpleNamespace(Session=Session, fake=fake)
    db_engine.dispose()


def profile(**over):
    p = dict(
        adapter_version=1,
        schema_version=1,
        binding={"workers": 1, "executions_per_worker": 1, "gpu_type": "L4"},
        model_profile_id="whisper-turbo",
        desired_replicas=1,
        max_replicas=3,
        min_ready_replicas=0,
        idle_timeout_seconds=60,
        warmup_mode="manual",
        provider_settings={},
        warm_until=None,
    )
    p.update(over)
    return p


def deadline(delta):
    return (datetime.now(timezone.utc) + delta).isoformat()


def queue(world, kind, prof=None, reserved="0.50", feature="transcription"):
    """An accepted paid operation, as `service.enqueue` leaves it."""
    prof = prof or profile()
    with world.Session() as db:
        e = db.get(Engine, "m1")
        revision = db.query(RuntimeProfile).filter_by(engine_id="m1").count() + 1
        key = VISION_KEY if feature == "vision" else KEY
        rp = RuntimeProfile(engine_id="m1", feature=feature, revision=revision, profile=prof)
        db.add(rp)
        db.flush()
        body = dict(
            adapter_type="modal",
            adapter_version=1,
            engine_id="m1",
            feature=feature,
            type=kind,
            profile=prof,
            profile_revision=revision,
            drain=False,
            drain_timeout_seconds=60,
            resources=[key],
            max_usd=reserved,
            estimated_max_usd=reserved,
        )
        plan = OperationPlan(
            engine_id="m1",
            actor_id="admin",
            engine_version=e.version,
            profile_id=rp.id,
            body=body,
            hash="h",
            expires_at=datetime.utcnow() + timedelta(minutes=5),
        )
        db.add(plan)
        db.flush()
        op_id = str(uuid4())
        db.add(
            EngineOperation(
                id=op_id,
                engine_id="m1",
                actor_id="admin",
                plan_id=plan.id,
                idempotency_key=op_id,
                request_hash="r",
                deadline=datetime.utcnow() + timedelta(hours=1),
                reserved_usd=Decimal(reserved),
                period_start=budget.period_start(e, datetime.utcnow()),
            )
        )
        db.add(OperationOutbox(operation_id=op_id))
        db.get(ControlResource, key).operation_id = op_id
        db.commit()
    return op_id


def execute(world, kind, prof=None, reserved="0.50", feature="transcription"):
    op_id = queue(world, kind, prof, reserved, feature)
    runner.run(op_id, world.Session)
    return op_id


def reserved_now(db):
    e = db.get(Engine, "m1")
    return budget.reserved(db, "m1", budget.period_start(e, datetime.utcnow()))


def watchdog_audits(db):
    return [
        a
        for a in db.query(AdminAudit).filter_by(target_id="m1")
        if (a.after or {}).get("actor") == "watchdog"
    ]


def test_paid_deploy_without_warm_override_survives_the_watchdog(world):
    op_id = execute(world, "deploy")
    with world.Session() as db:
        op = db.get(EngineOperation, op_id)
        assert op.state == "succeeded", op.error
        version = db.get(Engine, "m1").version
    watchdog.round_(world.Session)
    watchdog.round_(world.Session)
    with world.Session() as db:
        e = db.get(Engine, "m1")
        op = db.get(EngineOperation, op_id)
        assert e.status == "active" and e.version == version
        assert all(c["max_containers"] == 3 for c in world.fake.autoscaler)
        assert not ((op.handles or {}).get("maintenance") or {}).get("cleanup_required")
        assert db.get(ControlResource, KEY).maintenance_operation_id is None
        assert watchdog_audits(db) == []
        # The credential guard does not block a rotation after a plain deploy.
        store.clear_credentials(db, e, version=e.version, actor_user_id=None, auth_method="cli")


def test_watchdog_between_execute_and_publish_causes_no_version_conflict(world, monkeypatch):
    publish = service.publish_applied

    def watchdog_first(db, op_id, generation, observed):
        watchdog.round_(world.Session)
        return publish(db, op_id, generation, observed)

    monkeypatch.setattr(service, "publish_applied", watchdog_first)
    op_id = execute(world, "deploy")
    with world.Session() as db:
        op = db.get(EngineOperation, op_id)
        assert op.state == "succeeded", op.error
        assert db.get(Engine, "m1").status == "active"


def test_watchdog_leaves_a_publishing_warm_owner_alone(world, monkeypatch):
    publish = service.publish_applied
    rounds = []

    def watchdog_first(db, op_id, generation, observed):
        # The warm deadline already passed while this operation still holds its lease.
        rounds.append(watchdog.round_(world.Session, now=datetime.utcnow() + timedelta(hours=2)))
        return publish(db, op_id, generation, observed)

    monkeypatch.setattr(service, "publish_applied", watchdog_first)
    op_id = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    with world.Session() as db:
        assert rounds and db.get(EngineOperation, op_id).state == "succeeded"
        assert len(world.fake.autoscaler) == 1


def test_expired_warmup_restores_the_profile_policy_with_an_audit_row(world):
    op_id = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    with world.Session() as db:
        op = db.get(EngineOperation, op_id)
        assert op.state == "succeeded", op.error
        assert op.handles["maintenance"]["cleanup_required"]
        assert db.get(ControlResource, KEY).maintenance_operation_id == op_id
        assert op.reserved_usd == Decimal("0.5"), "an open warm override keeps its reservation"
        version = db.get(Engine, "m1").version
    assert world.fake.autoscaler[-1]["min_containers"] == 1
    watchdog.round_(world.Session)  # not expired yet: nothing happens
    assert len(world.fake.autoscaler) == 1
    later = datetime.utcnow() + timedelta(hours=2)
    watchdog.round_(world.Session, now=later)
    watchdog.round_(world.Session, now=later)
    assert world.fake.autoscaler[1:] == [
        dict(min_containers=0, max_containers=3, buffer_containers=0, scaledown_window=60)
    ]
    with world.Session() as db:
        e = db.get(Engine, "m1")
        op = db.get(EngineOperation, op_id)
        assert e.status == "active" and e.version == version
        assert not op.handles["maintenance"]["cleanup_required"]
        assert op.handles["maintenance"]["ended_reason"] == "expired"
        assert db.get(ControlResource, KEY).maintenance_operation_id is None
        assert op.reserved_usd == 0 and not op.cost_confirmed
        [row] = watchdog_audits(db)
        assert row.action == "engine.autoscaler_restored" and row.auth_method == "cli"
        assert row.before["autoscaler"]["min"] == 1
        assert row.after["autoscaler"] == {"min": 0, "max": 3, "scaledown_window": 60}


def test_budget_exhaustion_still_stops_and_pauses_with_an_audit_row(world):
    op_id = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    with world.Session() as db:
        e = db.get(Engine, "m1")
        e.provider_reported_usd = 60
        e.provider_reported_period = budget.period_start(e, datetime.utcnow())
        db.commit()
        version = e.version
    watchdog.round_(world.Session)
    assert world.fake.autoscaler[-1] == dict(
        min_containers=0, max_containers=0, buffer_containers=0, scaledown_window=2
    )
    with world.Session() as db:
        e = db.get(Engine, "m1")
        assert e.status == "paused" and e.version == version + 1
        op = db.get(EngineOperation, op_id)
        assert op.handles["maintenance"]["ended_reason"] == "budget"
        [row] = watchdog_audits(db)
        assert row.action == "engine.pause" and row.auth_method == "cli"
        assert row.before["status"] == "active" and row.after["status"] == "paused"
        assert row.after["reason"] == "budget"


def test_a_budget_stop_raced_by_its_executor_is_resent_once_the_executor_exits(world):
    """The budget runs out after the warm record is committed but before the executor's
    own update_autoscaler: the executor re-applies the paid minimum after the stop and
    ends in needs_attention (VERSION_CONFLICT). The pool must be stopped again."""
    with world.Session() as db:
        e = db.get(Engine, "m1")
        e.provider_reported_usd = 60  # over the limit, set before the run starts
        e.provider_reported_period = budget.period_start(e, datetime.utcnow())
        db.commit()
    real = world.fake.update_autoscaler
    raced = []

    def executor_after_watchdog(**kwargs):
        if kwargs["min_containers"] and not raced:
            raced.append(True)
            watchdog.round_(world.Session)  # stops the pool and pauses the engine
        return real(**kwargs)

    world.fake.update_autoscaler = executor_after_watchdog
    op_id = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    assert world.fake.alive == 1, "the executor re-applied the paid minimum after the stop"
    with world.Session() as db:
        op = db.get(EngineOperation, op_id)
        assert op.state == "needs_attention" and op.handles["executor_exited"]
        assert op.error["code"] == "VERSION_CONFLICT"
        assert op.handles["maintenance"]["cleanup_required"], "the first stop was not final"
        assert len(watchdog_audits(db)) == 1
    watchdog.round_(world.Session)
    assert world.fake.autoscaler[-1] == dict(
        min_containers=0, max_containers=0, buffer_containers=0, scaledown_window=2
    )
    assert world.fake.alive == 0
    with world.Session() as db:
        op = db.get(EngineOperation, op_id)
        assert not op.handles["maintenance"]["cleanup_required"]
        assert db.get(ControlResource, KEY).maintenance_operation_id is None
        # Its own effect is still uncertain: needs_attention keeps the reservation.
        assert op.reserved_usd == Decimal("0.5")
        rows = watchdog_audits(db)
        assert len(rows) == 2 and rows[-1].action == "engine.autoscaler_stopped"
    calls = len(world.fake.autoscaler)
    watchdog.round_(world.Session)  # final now: nothing more to send
    assert len(world.fake.autoscaler) == calls


def test_a_budget_stop_is_not_final_while_a_lease_lost_executor_may_still_land(world):
    """The executor loses its lease while its paid update_autoscaler is delayed (lease
    expired long ago, swept to needs_attention, executor still alive). A lost lease does
    not cancel a request already sent: the watchdog's stop must stay open, and be re-sent
    once the executor really exits, even after the delayed request re-applies the minimum."""
    with world.Session() as db:
        e = db.get(Engine, "m1")
        e.provider_reported_usd = 60  # over the limit, set before the run starts
        e.provider_reported_period = budget.period_start(e, datetime.utcnow())
        db.commit()
    real = world.fake.update_autoscaler
    seen = {}

    def delayed_paid_request(**kwargs):
        if kwargs["min_containers"] and not seen:
            with world.Session() as db:
                op = db.query(EngineOperation).one()
                seen["op_id"] = op.id
                # The heartbeat stopped minutes ago; a sweep marks the executor lost.
                op.lease_until = datetime.utcnow() - timedelta(minutes=10)
                db.commit()
                assert service.claim(db, op.id, "other-worker") is None
            with world.Session() as db:
                op = db.get(EngineOperation, seen["op_id"])
                assert op.state == "needs_attention" and not op.handles["executor_exited"]
            watchdog.round_(world.Session)  # the budget stop, while the request is in flight
            assert world.fake.autoscaler[-1]["max_containers"] == 0
            with world.Session() as db:
                op = db.get(EngineOperation, seen["op_id"])
                m = op.handles["maintenance"]
                seen["after_stop"] = (
                    m["cleanup_required"],
                    db.get(ControlResource, KEY).maintenance_operation_id,
                )
            calls = len(world.fake.autoscaler)
            watchdog.round_(world.Session)  # still unsettled: nothing new to send yet
            seen["resent_early"] = len(world.fake.autoscaler) != calls
        return real(**kwargs)  # the delayed request lands after the stop

    world.fake.update_autoscaler = delayed_paid_request
    op_id = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    assert op_id == seen["op_id"]
    assert seen["after_stop"] == (True, op_id), "a lost lease made the first stop final"
    assert not seen["resent_early"]
    assert world.fake.alive == 1, "the delayed request re-applied the paid minimum"
    with world.Session() as db:
        op = db.get(EngineOperation, op_id)
        assert op.state == "needs_attention" and op.handles["executor_exited"]
        assert op.handles["maintenance"]["cleanup_required"]
        assert db.get(ControlResource, KEY).maintenance_operation_id == op_id
    watchdog.round_(world.Session)  # the executor exited: the stop is re-sent and final
    assert world.fake.autoscaler[-1] == dict(
        min_containers=0, max_containers=0, buffer_containers=0, scaledown_window=2
    )
    assert world.fake.alive == 0
    with world.Session() as db:
        op = db.get(EngineOperation, op_id)
        assert not op.handles["maintenance"]["cleanup_required"]
        assert db.get(ControlResource, KEY).maintenance_operation_id is None
        assert op.reserved_usd == Decimal("0.5")
    calls = len(world.fake.autoscaler)
    watchdog.round_(world.Session)
    assert len(world.fake.autoscaler) == calls


def test_an_executor_is_settled_only_when_it_can_no_longer_act():
    from shared.engine_control import maintenance

    now = datetime.utcnow()
    op = SimpleNamespace(state="needs_attention", handles={}, lease_until=now)
    assert not maintenance.executor_settled(op)
    op.handles = {"executor_exited": True}
    assert maintenance.executor_settled(op)
    # A lease that expired long ago is not neutralization: an SDK call may still land.
    for state in ("running", "reconciling", "needs_attention"):
        lost = SimpleNamespace(state=state, handles={}, lease_until=now - timedelta(hours=1))
        assert not maintenance.executor_settled(lost)
    assert not maintenance.executor_settled(SimpleNamespace(state="queued", handles={}, lease_until=None))
    assert maintenance.executor_settled(SimpleNamespace(state="succeeded", handles={}, lease_until=None))


def test_a_profile_minimum_without_deadline_is_not_expired_by_time(world):
    op_id = execute(world, "deploy", profile(min_ready_replicas=1))
    with world.Session() as db:
        assert db.get(EngineOperation, op_id).handles["maintenance"]["cleanup_required"]
    watchdog.round_(world.Session, now=datetime.utcnow() + timedelta(days=3))
    assert len(world.fake.autoscaler) == 1
    with world.Session() as db:
        assert db.get(Engine, "m1").status == "active"


def test_a_min_zero_policy_ends_an_older_warm_override(world):
    warm = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    deploy = execute(world, "apply_profile")
    with world.Session() as db:
        old = db.get(EngineOperation, warm)
        assert db.get(EngineOperation, deploy).state == "succeeded"
        assert not old.handles["maintenance"]["cleanup_required"]
        assert old.handles["maintenance"]["superseded_by"] == deploy
        assert old.reserved_usd == 0
        assert db.get(ControlResource, KEY).maintenance_operation_id is None
        assert reserved_now(db) == 0
        e = db.get(Engine, "m1")
        store.clear_credentials(db, e, version=e.version, actor_user_id=None, auth_method="cli")


def test_a_policy_on_one_app_leaves_the_other_apps_warm_override_open(world):
    """One engine, two Modal apps (Whisper and vision): each is its own pool. A vision
    apply_profile replaces only the vision pool's policy in the provider, so the Whisper
    warm override stays open, owned and reserved for the watchdog to expire."""
    world.fake.run = world.fake.transcribe  # the vision app's method: same fake pool stats
    warm = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    vision = execute(world, "apply_profile", feature="vision")
    with world.Session() as db:
        op = db.get(EngineOperation, vision)
        assert op.state == "succeeded", (op.error, op.stage)
        old = db.get(EngineOperation, warm)
        assert old.handles["maintenance"]["cleanup_required"]
        assert "superseded_by" not in old.handles["maintenance"]
        assert old.reserved_usd > 0
        assert db.get(ControlResource, KEY).maintenance_operation_id == warm
    # The same policy on the Whisper app ends it.
    whisper = execute(world, "apply_profile")
    with world.Session() as db:
        old = db.get(EngineOperation, warm)
        assert not old.handles["maintenance"]["cleanup_required"]
        assert old.handles["maintenance"]["superseded_by"] == whisper
        assert db.get(ControlResource, KEY).maintenance_operation_id is None


def test_budget_expiry_scales_down_the_app_the_operation_warmed(world, monkeypatch):
    """A vision warm override ends on the vision app (its own adapter and pool stats),
    never on Whisper's: a vision pool left at min > 0 bills a GPU."""
    views, stats = [], []
    fake = world.fake

    def pool(name):
        def get_current_stats():
            stats.append(name)
            return SimpleNamespace(num_total_runners=fake.alive)

        return SimpleNamespace(get_current_stats=get_current_stats)

    fake.run, fake.transcribe = pool("run"), pool("transcribe")
    monkeypatch.setattr(
        ModalControlAdapter, "_adapter",
        lambda self, engine, feature="transcription": views.append(feature)
        or SimpleNamespace(_runner=lambda: fake),
    )
    warm = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))), feature="vision")
    views.clear(), stats.clear()
    with world.Session() as db:
        engine = db.get(Engine, "m1")
        db.expunge(engine)
    ModalControlAdapter().expire_maintenance(engine, warm, world.Session, reason="budget")
    assert views == ["vision"] and stats == ["run"]
    assert fake.autoscaler[-1] == {
        "min_containers": 0, "max_containers": 0, "buffer_containers": 0, "scaledown_window": 2,
    }
    with world.Session() as db:
        assert not db.get(EngineOperation, warm).handles["maintenance"]["cleanup_required"]
        assert db.get(ControlResource, VISION_KEY).maintenance_operation_id is None


def _race_the_expiry(world, monkeypatch, newer):
    """Run `newer` after the watchdog decided to expire, before its provider request."""
    resolve = ModalControlAdapter._adapter
    raced = []

    def adapter(self, engine, feature="transcription"):
        if not raced and world.fake.autoscaler[-1]["min_containers"]:
            raced.append(None)  # once: `newer` resolves the adapter too
            raced[0] = newer()  # the warm minimum is still the provider's last word
        return resolve(self, engine, feature)

    monkeypatch.setattr(ModalControlAdapter, "_adapter", adapter)
    return raced


def test_a_stale_expiry_never_overwrites_a_newer_cooldown(world, monkeypatch):
    """Codex P2: a cooldown admitted after the watchdog's busy check verified max=0 and
    ended the override; the stale restore then raised max back to 3 and returned with
    no owner left for the watchdog to revisit."""
    warm = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    raced = _race_the_expiry(world, monkeypatch, lambda: execute(world, "cooldown", reserved="0"))
    later = datetime.utcnow() + timedelta(hours=2)
    watchdog.round_(world.Session, now=later)
    with world.Session() as db:
        [cooldown] = raced
        assert db.get(EngineOperation, cooldown).state == "succeeded"
        assert db.get(EngineOperation, warm).handles["maintenance"]["superseded_by"] == cooldown
    assert world.fake.autoscaler[-1]["max_containers"] == 0, "the stale restore won"
    assert len(world.fake.autoscaler) == 2  # warmup, cooldown: no restore after it
    watchdog.round_(world.Session, now=later)
    assert len(world.fake.autoscaler) == 2
    with world.Session() as db:
        assert db.get(ControlResource, KEY).maintenance_operation_id is None
        assert watchdog_audits(db) == []


def test_a_stale_expiry_yields_to_a_newer_operation_still_queued(world, monkeypatch):
    warm = execute(world, "warmup", profile(warm_until=deadline(timedelta(hours=1))))
    raced = _race_the_expiry(world, monkeypatch, lambda: queue(world, "cooldown", reserved="0"))
    later = datetime.utcnow() + timedelta(hours=2)
    watchdog.round_(world.Session, now=later)
    assert raced and len(world.fake.autoscaler) == 1, "restore sent under a newer operation"
    with world.Session() as db:
        assert db.get(EngineOperation, warm).handles["maintenance"]["cleanup_required"]
    runner.run(raced[0], world.Session)
    watchdog.round_(world.Session, now=later)
    assert [c["max_containers"] for c in world.fake.autoscaler] == [3, 0]
    with world.Session() as db:
        assert not db.get(EngineOperation, warm).handles["maintenance"]["cleanup_required"]
        assert watchdog_audits(db) == []


def test_finish_releases_the_reservation_without_confirming_cost(world):
    done = queue(world, "scale")
    with world.Session() as db:
        assert reserved_now(db) == Decimal("0.5")
        room = budget.headroom(db, db.get(Engine, "m1"), budget.period_start(db.get(Engine, "m1"), datetime.utcnow()))
        gen = service.claim(db, done, "one")
        service.event(db, done, gen, "scaling", effect=True)
        service.finish(db, done, gen, "succeeded", {"policy": {}}, safe=True)
        op = db.get(EngineOperation, done)
        assert op.reserved_usd == 0 and not op.cost_confirmed and op.actual_usd is None
        assert Decimal(op.handles["reservation_released"]["usd"]) == Decimal("0.5")
        assert reserved_now(db) == 0
        assert budget.headroom(db, db.get(Engine, "m1"), budget.period_start(db.get(Engine, "m1"), datetime.utcnow())) == room + Decimal("0.5")
        db.get(ControlResource, KEY).operation_id = None
        db.commit()
    uncertain = queue(world, "scale")
    with world.Session() as db:
        gen = service.claim(db, uncertain, "one")
        service.event(db, uncertain, gen, "scaling", effect=True)
        service.finish(db, uncertain, gen, "needs_attention", safe=False)
        assert db.get(EngineOperation, uncertain).reserved_usd == Decimal("0.5")
        assert reserved_now(db) == Decimal("0.5")


def _production_rows(world):
    """What 2026-12-06 left: a deploy whose min-0 'maintenance' the old watchdog stopped,
    one still open, and a live warm override that must survive the repair."""
    stopped = queue(world, "deploy")
    with world.Session() as db:
        op = db.get(EngineOperation, stopped)
        op.state, op.effect_started, op.finished_at = "succeeded", True, datetime.utcnow() - timedelta(hours=2)
        op.result = {"policy": {"min": 0, "max": 3}}
        op.handles = {"maintenance": {"warm_until": None, "min_replicas": 0, "max_replicas": 3,
                                      "cleanup_required": False, "stopped_at": "2026-12-06T18:29:10"}}
        db.get(ControlResource, KEY).operation_id = None
        db.get(ControlResource, KEY).maintenance_operation_id = stopped
        db.commit()
    still_open = queue(world, "restart")
    with world.Session() as db:
        op = db.get(EngineOperation, still_open)
        op.state, op.effect_started, op.finished_at = "succeeded", True, datetime.utcnow() - timedelta(hours=3)
        op.result = {"policy": {"min": 0, "max": 3}}
        op.handles = {"maintenance": {"warm_until": None, "min_replicas": 0, "max_replicas": 3,
                                      "cleanup_required": True}}
        db.get(ControlResource, KEY).operation_id = None
        db.commit()
    with world.Session() as db:
        db.add(Engine(id="m2", slug="modal_2", display_name="Modal 2", adapter_type="modal",
                      status="active", config={}, deployments={}, limit_usd=50, version=1))
        db.add(ControlResource(key="modal:other:main:ingestify-whisper", owner_engine_id="m2"))
        live = EngineOperation(
            id=str(uuid4()), engine_id="m2", actor_id="admin", plan_id="p", idempotency_key="k2",
            request_hash="r", deadline=datetime.utcnow(), reserved_usd=Decimal("0.7"),
            state="succeeded", effect_started=True, finished_at=datetime.utcnow(),
            handles={"maintenance": {"warm_until": deadline(timedelta(hours=1)), "min_replicas": 1,
                                     "max_replicas": 3, "cleanup_required": True}},
        )
        db.add(live)
        db.get(ControlResource, "modal:other:main:ingestify-whisper").maintenance_operation_id = live.id
        # A real warm expiry the old expire_maintenance also ended with max=0.
        db.add(Engine(id="m3", slug="modal_3", display_name="Modal 3", adapter_type="modal",
                      status="paused", config={}, deployments={}, limit_usd=50, version=1))
        db.add(EngineOperation(
            id=str(uuid4()), engine_id="m3", actor_id="admin", plan_id="p", idempotency_key="k3",
            request_hash="r", deadline=datetime.utcnow(), reserved_usd=0, state="succeeded",
            effect_started=True, finished_at=datetime.utcnow(), result={"policy": {"min": 1, "max": 3}},
            handles={"maintenance": {"warm_until": deadline(-timedelta(hours=1)), "min_replicas": 1,
                                     "max_replicas": 3, "cleanup_required": False,
                                     "stopped_at": "2026-12-05T10:00:00"}},
        ))
        db.commit()
        live_id = live.id
    return stopped, still_open, live_id


def _snapshot(db):
    return (
        sorted((o.id, str(o.reserved_usd), repr(o.handles)) for o in db.query(EngineOperation)),
        sorted((r.key, r.maintenance_operation_id) for r in db.query(ControlResource)),
    )


def test_repair_is_idempotent_and_its_dry_run_writes_nothing(world, capsys):
    stopped, still_open, live = _production_rows(world)
    with world.Session() as db:
        before = _snapshot(db)
    planned = repair.main(["--dry-run"], session_factory=world.Session)
    with world.Session() as db:
        assert _snapshot(db) == before
    assert planned["clear_cleanup_required"] == [still_open]
    assert planned["clear_maintenance_owner"] == [{"resource": KEY, "operation_id": stopped}]
    assert {r["operation_id"] for r in planned["release_reservation"]} == {stopped, still_open}
    assert planned["restore_autoscaler"] == ["m1", "m3"]
    assert '"dry_run": true' in capsys.readouterr().out

    applied = repair.main([], session_factory=world.Session)
    assert applied["clear_cleanup_required"] == planned["clear_cleanup_required"]
    with world.Session() as db:
        assert db.get(ControlResource, KEY).maintenance_operation_id is None
        assert not db.get(EngineOperation, still_open).handles["maintenance"]["cleanup_required"]
        assert db.get(EngineOperation, stopped).reserved_usd == 0
        assert not db.get(EngineOperation, stopped).cost_confirmed
        assert reserved_now(db) == 0
        kept = db.get(EngineOperation, live)
        assert kept.reserved_usd == Decimal("0.7") and kept.handles["maintenance"]["cleanup_required"]
        assert db.get(ControlResource, "modal:other:main:ingestify-whisper").maintenance_operation_id == live
        after = _snapshot(db)
        e = db.get(Engine, "m1")
        store.clear_credentials(db, e, version=e.version, actor_user_id=None, auth_method="cli")
    again = repair.main([], session_factory=world.Session)
    assert again["clear_cleanup_required"] == []
    assert again["clear_maintenance_owner"] == []
    assert again["release_reservation"] == []
    with world.Session() as db:
        assert _snapshot(db)[1] == after[1]
