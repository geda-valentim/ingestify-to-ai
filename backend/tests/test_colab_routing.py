"""
Flex-only steps (spec 0026, PR1: CA1-CA3), in the world of tests/_engines_world.py.

    validation  `tiers` may leave standard out; an engine of a flex-only adapter
                (colab) is refused in a step whose `tiers` is not exactly ["flex"],
                before any readiness check
    dispatcher  with ENGINE_SERVICE_TIERS_ENABLED on, only flex items use a flex-only
                step; with it off the step is skipped for every item (never applied to
                all), and passing an item over it is not a skip
"""

import pytest

from shared import service_tiers
from shared.config import get_settings
from shared.engines import routing
from shared.models import Engine, EngineUsage, JobDispatch
from tests._engines_world import REMOTE_BINDING, ROOT, World
from workers.engines import dispatcher, executors

LOCAL = "eng-local"
CLOUD = "eng-cloud"


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    yield w
    w.close()


@pytest.fixture
def tiers_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", True)


@pytest.fixture
def tiers_off(monkeypatch):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", False)


def add(world, tier, **kwargs):
    return world.add_item(user=ROOT, service_tier=tier, priority=service_tiers.priority_of(tier),
                          remote_allowed=True, media=60, **kwargs)


def fill_local(world, n=2):
    with world.Session() as db:
        for i in range(n):
            db.add(EngineUsage(kind="job", engine_id=LOCAL, feature="transcription", subject_type="job",
                               subject_id=f"busy-{i}", attempt=1, period_start=world.now.date(), status="running",
                               heartbeat_at=world.now))
        db.commit()


def placed_on(world, dispatch_id):
    d = world.item(dispatch_id)
    return d.engine_id if d.state in ("assigned", "running") else None


# --- validation (CA1, CA3) ----------------------------------------------------------------


def test_tiers_without_standard_are_accepted_by_the_step_model():
    """§4.2: the 0025 rule "tiers must include standard" is gone"""
    assert routing.RouteStep(engine_ids=["x"], tiers=["flex"]).tiers == ["flex"]
    assert routing.RouteStep(engine_ids=["x"], tiers=["priority", "flex"]).tiers == ["priority", "flex"]
    assert routing.parse_step("colab_1 tiers=flex min_backlog=1").tiers == ["flex"]
    with pytest.raises(ValueError, match="more than once"):
        routing.RouteStep(engine_ids=["x"], tiers=["flex", "flex"])


def _colab_world(world, adapter="colab"):
    """An engine of the flex-only adapter, ready in every other respect (fake executor, deployed, budgeted)"""
    executors.register(adapter, world.remote)
    with world.Session() as db:
        db.add(Engine(id=CLOUD, slug="colab_1", display_name="colab", adapter_type=adapter,
                      config={"features": {"transcription": dict(REMOTE_BINDING)}},
                      deployments={"transcription": {"binding": dict(REMOTE_BINDING)}}, status="active",
                      health="healthy", credentials_masked={}, limit_usd=20, min_remaining_usd=0))
        db.commit()


def _validate(world, *steps):
    spec = routing.RouteSpec(steps=[routing.parse_step(text) for text in steps])
    with world.Session() as db:
        return routing.validate(db, "transcription", spec, remote_worker_alive=lambda: True)


@pytest.mark.parametrize("step", ["colab_1", "colab_1 tiers=standard,flex", "colab_1 tiers=priority,flex",
                                  "colab_1 tiers=standard", "colab_1 tiers=priority"])
def test_ca3_a_colab_engine_needs_a_flex_only_step(world, step):
    _colab_world(world)
    try:
        with pytest.raises(routing.RouteError, match="takes flex items only") as refused:
            _validate(world, "local", step)
        assert refused.value.status == 422  # the shape, not the readiness (409)
    finally:
        executors.register("colab", None)


def test_ca3_the_shape_is_refused_before_readiness(world):
    """A paused colab engine in an open step: the step's shape is the error, not the engine's state"""
    _colab_world(world)
    try:
        with world.Session() as db:
            db.get(Engine, CLOUD).status = "paused"
            db.commit()
        with pytest.raises(routing.RouteError, match="takes flex items only"):
            _validate(world, "local", "colab_1")
    finally:
        executors.register("colab", None)


def test_ca1_a_flex_only_colab_step_is_accepted(world):
    _colab_world(world)
    try:
        steps, _ = _validate(world, "local", "colab_1 tiers=flex min_backlog=1")
        assert steps[1]["tiers"] == ["flex"] and steps[1]["when"] == {"min_backlog": 1}
    finally:
        executors.register("colab", None)


def test_other_remote_adapters_keep_any_tiers(world):
    """Only the flex-only adapters are restricted: a Modal-like step may still take every tier"""
    world.add_remote("cloud")
    steps, _ = _validate(world, "local", "cloud")
    assert "tiers" not in steps[1]
    steps, _ = _validate(world, "local", "cloud tiers=flex")
    assert steps[1]["tiers"] == ["flex"]


# --- dispatcher (CA1, CA2) ----------------------------------------------------------------


def _flex_only_route(world):
    world.add_remote("cloud")
    world.set_route([LOCAL], {"engine_ids": [CLOUD], "tiers": ["flex"]})
    fill_local(world)


def test_ca1_only_flex_items_use_a_flex_only_step(world, tiers_on):
    _flex_only_route(world)
    standard, priority, flex = add(world, "standard"), add(world, "priority"), add(world, "flex")
    world.tick()
    assert placed_on(world, flex) == CLOUD
    assert placed_on(world, standard) is None and placed_on(world, priority) is None
    assert world.item(standard).skip_count == 0 and world.item(priority).skip_count == 0


def test_ca2_with_tiers_off_a_flex_only_step_is_skipped_for_every_item(world, tiers_off):
    _flex_only_route(world)
    # A row stored as flex while the flag was on, and a plain one: both run as standard now
    old_flex, plain = add(world, "flex", wait=60), add(world, "standard")
    result = world.tick()
    assert result.placed == []
    assert placed_on(world, old_flex) is None and placed_on(world, plain) is None
    assert world.in_flight(CLOUD) == 0
    assert world.remote.published == []


def test_ca2_the_skip_is_not_transient_and_never_earns_a_reservation(world, tiers_off):
    """Nothing else can take the item: it is unplaceable (on_no_engine decides), never a skip of the step"""
    world.add_remote("cloud")
    world.set_route({"engine_ids": [CLOUD], "tiers": ["flex"]})
    first = add(world, "standard", wait=120)
    for _ in range(dispatcher.SKIP_LIMIT + 2):
        world.tick()
    d = world.item(first)
    assert d.state == "waiting" and d.unplaceable_since is not None
    assert d.skip_count == 0 and d.blocked_engine_id is None


def test_ca2_a_step_that_keeps_standard_still_runs_with_tiers_off(world, tiers_off):
    """Today's behaviour: with the flag off a step's `tiers` are ignored when they hold standard"""
    world.add_remote("cloud")
    world.set_route([LOCAL], {"engine_ids": [CLOUD], "tiers": ["standard", "flex"]})
    fill_local(world)
    item = add(world, "standard")
    world.tick()
    assert placed_on(world, item) == CLOUD


def test_could_run_on_ignores_a_flex_only_step_with_tiers_off(world, tiers_off):
    _flex_only_route(world)
    item = add(world, "flex")
    with world.Session() as db:
        route = routing.load_route(db, "transcription")
        cand = db.get(JobDispatch, item)
        engine = db.get(Engine, CLOUD)
        tick = dispatcher._Tick(world.celery, world.Session, 1, "dispatcher", world.now, False, lambda f: 2,
                                dispatcher.TickResult(), tiers_on=False)
        assert dispatcher._could_run_on(tick, db, route, cand, engine) is False
        tick.tiers_on = True
        assert dispatcher._could_run_on(tick, db, route, cand, engine) is True
