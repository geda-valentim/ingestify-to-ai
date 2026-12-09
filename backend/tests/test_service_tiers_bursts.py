"""
Flex bursts on a remote account (spec 0025 §4.7, slice F3), without touching the Modal
apps:

- CA14 capacity by class: on a remote step with tier_rules.flex.remote_queue_ahead = Q,
  a flex item fits while in_flight(all) < capacity + Q and any other tier while
  in_flight(not flex) < capacity, so priority/standard never get "full" because of flex
  in flight; only the other tiers set or clear full_since;
- CA15b the flex hold adds Q x image_seconds, and the deadline (reserve / rate) with it;
- CA15 settle split by container: max(reported, exec_ended - max(spawned_at, previous
  exec_ended on the same container)), measured when there is no previous row,
  cost_basis "shared";
- REMOTE_WORKER_CONCURRENCY 32 and the route's remote capacity counting Q.

With ENGINE_SERVICE_TIERS_ENABLED off, or Q = 0, every count is today's.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from shared import service_tiers
from shared.config import Settings, get_settings
from shared.engines import ledger, pricing, routing, store
from shared.engines.capacity import Binding
from shared.models import Engine, EngineFeatureState, EngineUsage
from tests._engines_world import ROOT, FakeRemote, World
from workers.engines import dispatcher, executors, remote

LOCAL = "eng-local"
T4 = Binding(gpu_type="T4", workers=1)


class BurstRemote(FakeRemote):
    """The fake remote executor, taking flex bursts like the Modal one: Q adds US$ 0.01 per queued item"""
    queues_ahead = True
    PER_QUEUED = Decimal("0.01")

    def estimate(self, engine, binding, item, queue_ahead=0):
        return super().estimate(engine, binding, item) + self.PER_QUEUED * queue_ahead


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    w.remote = BurstRemote()
    executors.register("fake", w.remote)
    yield w
    w.close()


@pytest.fixture
def tiers_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", True)


@pytest.fixture
def tiers_off(monkeypatch):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", False)


def add(world, tier, wait=0, **kwargs):
    return world.add_item(user=ROOT, remote_allowed=True, media=10, wait=wait, service_tier=tier,
                          priority=service_tiers.priority_of(tier), **kwargs)


def burst_route(world, q=2):
    """One remote account (capacity 1) taking flex bursts of Q"""
    fake = world.add_remote("fake_1")
    world.set_route({"engine_ids": [fake], "tier_rules": {"flex": {"remote_queue_ahead": q}}} if q else [fake])
    return fake


def in_flight_rows(world, engine_id, tier, n):
    """`n` rows of `tier` already in flight on the engine (placed in an earlier tick)"""
    with world.Session() as db:
        for i in range(n):
            db.add(EngineUsage(kind="job", engine_id=engine_id, feature="transcription", subject_type="job",
                               subject_id=f"{tier}-busy-{i}", attempt=1, period_start=world.now.date(),
                               status="running", heartbeat_at=world.now, service_tier=tier))
        db.commit()


def placed(world, dispatch_id):
    return world.item(dispatch_id).state in ("assigned", "running")


def full_since(world, engine_id):
    with world.Session() as db:
        state = db.get(EngineFeatureState, (engine_id, "transcription"))
        return state.full_since if state is not None else None


# --- store.in_flight by class --------------------------------------------------------------------


def test_in_flight_counts_by_class_and_all_by_default(world):
    fake = world.add_remote("fake_1")
    in_flight_rows(world, fake, "flex", 2)
    in_flight_rows(world, fake, "standard", 1)
    in_flight_rows(world, fake, "priority", 1)
    with world.Session() as db:
        assert store.in_flight(db, fake, "transcription") == 4
        assert store.in_flight(db, fake, "transcription", flex=True) == 2
        assert store.in_flight(db, fake, "transcription", flex=False) == 2


# --- CA14: capacity by class -----------------------------------------------------------------------


def test_flex_fills_the_account_up_to_capacity_plus_q_and_never_marks_it_full(world, tiers_on):
    fake = burst_route(world, q=2)
    items = [add(world, "flex", wait=100 - i) for i in range(4)]
    world.tick()
    assert [placed(world, i) for i in items] == [True, True, True, False]  # capacity 1 + Q 2
    assert world.in_flight(fake) == 3
    d = world.item(items[3])
    assert d.state == "waiting" and d.unplaceable_since is None  # "full" is transient
    assert full_since(world, fake) is None  # only the faster tiers mark the account full


def test_standard_and_priority_are_never_full_because_of_flex_in_flight(world, tiers_on):
    fake = burst_route(world, q=2)
    in_flight_rows(world, fake, "flex", 3)  # capacity + Q, all flex
    standard = add(world, "standard", wait=50)
    world.tick()
    assert placed(world, standard)
    assert full_since(world, fake) is None

    # The next one is full on the non-flex count (1 = capacity), and that one marks it
    priority = add(world, "priority", wait=10)
    world.tick(world.now + timedelta(seconds=1))
    assert not placed(world, priority)
    assert full_since(world, fake) == world.now + timedelta(seconds=1)


def test_flex_counts_everything_in_flight_against_capacity_plus_q(world, tiers_on):
    fake = burst_route(world, q=2)
    in_flight_rows(world, fake, "standard", 1)
    flex = [add(world, "flex", wait=100 - i) for i in range(3)]
    world.tick()
    assert [placed(world, i) for i in flex] == [True, True, False]  # 1 standard + 2 flex = 1 + Q
    assert world.in_flight(fake) == 3


def test_a_flex_placement_keeps_the_full_since_a_faster_tier_set(world, tiers_on):
    """fill_first scale-out times on full_since: a flex placement must not erase it"""
    fake = burst_route(world, q=2)
    in_flight_rows(world, fake, "standard", 1)
    standard = add(world, "standard", wait=100)
    world.tick()
    assert not placed(world, standard) and full_since(world, fake) == world.now

    flex = add(world, "flex", wait=5)
    world.tick(world.now + timedelta(seconds=30))
    assert placed(world, flex)
    assert full_since(world, fake) == world.now  # unchanged by the flex item


def test_with_q_zero_every_tier_shares_one_count_as_before(world, tiers_on):
    fake = burst_route(world, q=0)
    in_flight_rows(world, fake, "flex", 1)
    standard = add(world, "standard", wait=50)
    flex = add(world, "flex", wait=40)
    world.tick()
    assert not placed(world, standard) and not placed(world, flex)
    assert full_since(world, fake) == world.now


def test_with_the_flag_off_a_burst_route_keeps_todays_capacity(world, tiers_off):
    fake = burst_route(world, q=2)
    in_flight_rows(world, fake, "flex", 1)  # left from a period with tiers on
    standard = add(world, "standard", wait=50)
    flex = add(world, "flex", wait=40)
    world.tick()
    assert not placed(world, standard) and not placed(world, flex)
    assert full_since(world, fake) == world.now


def test_an_executor_that_does_not_take_bursts_keeps_one_count(world, tiers_on):
    executors.register("fake", FakeRemote())  # no queues_ahead
    fake = burst_route(world, q=2)
    in_flight_rows(world, fake, "flex", 1)
    flex = add(world, "flex", wait=40)
    world.tick()
    assert not placed(world, flex)


def test_a_local_engine_never_bursts(world, tiers_on):
    """tier_rules are refused on local steps; even written by hand, local capacity is the hardware"""
    world.set_route({"engine_ids": [LOCAL], "tier_rules": {"flex": {"remote_queue_ahead": 2}}})
    items = [add(world, "flex", wait=100 - i) for i in range(3)]
    world.tick()
    assert [placed(world, i) for i in items] == [True, True, False]  # 2 local slots
    assert world.in_flight(LOCAL) == 2


def _fill_first_burst(world, scale_out_after):
    fake, spare = world.add_remote("fake_1"), world.add_remote("fake_2")
    world.set_route({"engine_ids": [fake, spare], "group_strategy": "fill_first",
                     "scale_out_after_seconds": scale_out_after,
                     "tier_rules": {"flex": {"remote_queue_ahead": 2}}})
    return fake, spare


def test_a_flex_burst_spreads_over_a_fill_first_group(world, tiers_on):
    """
    fill_first with scale_out_after_seconds=0: a flex burst that fills one account
    (capacity 1 + Q 2) goes on to the next. Flex never sets full_since, so reading it
    kept a flex-only load on the first account forever
    """
    fake, spare = _fill_first_burst(world, 0)
    items = [add(world, "flex", wait=100 - i) for i in range(8)]
    world.tick()
    assert (world.in_flight(fake), world.in_flight(spare)) == (3, 3)
    assert sum(placed(world, i) for i in items) == 6
    assert full_since(world, fake) is None and full_since(world, spare) is None


def test_a_flex_burst_scales_out_once_its_own_wait_reaches_the_groups_delay(world, tiers_on):
    fake, spare = _fill_first_burst(world, 300)
    items = [add(world, "flex", wait=10) for _ in range(5)]
    world.tick()
    assert (world.in_flight(fake), world.in_flight(spare)) == (3, 0)  # waited 10 s < 300 s: the group waits
    world.tick(world.now + timedelta(seconds=300))
    assert (world.in_flight(fake), world.in_flight(spare)) == (3, 2)
    assert all(placed(world, i) for i in items)


def test_a_full_since_left_by_standard_does_not_scale_flex_out(world, tiers_on):
    """A stale full_since set by a faster tier is not the flex item's signal to leave the account"""
    fake, spare = _fill_first_burst(world, 300)
    with world.Session() as db:
        db.add(EngineFeatureState(engine_id=fake, feature="transcription", updated_at=world.now,
                                  full_since=world.now - timedelta(hours=1)))
        db.commit()
    [add(world, "flex", wait=10) for _ in range(4)]
    world.tick()
    assert (world.in_flight(fake), world.in_flight(spare)) == (3, 0)


# --- CA15b: the hold of a flex item ----------------------------------------------------------------


def test_only_a_flex_item_of_a_bursting_step_reserves_the_wait_behind_q(world, tiers_on):
    fake = burst_route(world, q=2)
    flex = add(world, "flex", wait=100)
    world.tick()
    assert world.usage(world.item(flex).usage_id).reserved_usd == Decimal("0.010000") + 2 * BurstRemote.PER_QUEUED
    standard = add(world, "standard", wait=50)  # 1 flex in flight: the non-flex count is 0
    world.tick(world.now + timedelta(seconds=1))
    assert world.usage(world.item(standard).usage_id).reserved_usd == Decimal("0.010000")


def test_the_flex_hold_and_deadline_add_q_times_image_seconds():
    rate = pricing.rate_usd_per_s({}, T4, "vision")
    base = pricing.units_hold_usd({}, T4, 1, "vision")
    hold = pricing.units_hold_usd({}, T4, 1, "vision", queue_ahead=2)
    # image_seconds 4 by default: 2 queued images ahead add 8 s
    assert hold == pricing.round_up(Decimal(str(4 + 8 + 15 + 45)) * rate * Decimal("1.2"))
    assert pricing.hold_usd({}, T4, 1, feature="vision", queue_ahead=2) == hold
    assert pricing.units_hold_usd({}, T4, 1, "vision", queue_ahead=0) == base
    # The deadline is reserve / rate: a queued item is not cancelled for the planned wait
    assert pricing.deadline_seconds(hold, rate) >= pricing.deadline_seconds(base, rate) + 8 * 1.2 - 0.01

    config = {"feature_settings": {"vision": {"image_seconds": 0.7}}}
    assert pricing.units_hold_usd(config, T4, 1, "vision", queue_ahead=2) == pricing.round_up(
        Decimal(str(3 * 0.7 + 15 + 45)) * pricing.rate_usd_per_s(config, T4, "vision") * Decimal("1.2"))


@pytest.mark.parametrize("bad", [-1, 1.5, True])
def test_queue_ahead_must_be_a_whole_number(bad):
    with pytest.raises(ValueError):
        pricing.units_hold_usd({}, T4, 1, "vision", queue_ahead=bad)


def test_the_remote_executor_reserves_q_for_vision_and_refuses_it_where_there_is_no_unit_price():
    engine = SimpleNamespace(config={}, slug="modal_1", id="e1")
    image = SimpleNamespace(feature="vision", payload={"units": {"images": 1}}, media_seconds=None)
    assert remote.RemoteExecutor().estimate(engine, T4, image, queue_ahead=2) == pricing.units_hold_usd(
        {}, T4, 1, "vision", queue_ahead=2)
    assert remote.RemoteExecutor().estimate(engine, T4, image) == pricing.units_hold_usd({}, T4, 1, "vision")
    assert remote.RemoteExecutor.queues_ahead is True
    with pytest.raises(ValueError, match="no per-unit price"):
        pricing.hold_usd({}, Binding(gpu_type="L4", workers=1), 600.0, queue_ahead=2)


# --- CA15: settle split by container -----------------------------------------------------------------


T0 = datetime(2026, 12, 8, 12, 0, 0)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def test_shared_seconds_start_at_the_previous_items_end_on_the_container():
    # Spawned at 0 behind two queued items; the previous one ended at 2.0, this one at 2.7
    assert pricing.shared_seconds(0.66, 3.0, at(0), at(2.7), at(2.0)) == pytest.approx(0.7)


def test_shared_seconds_start_at_the_spawn_when_the_previous_item_ended_before_it():
    assert pricing.shared_seconds(0.66, 3.0, at(1.0), at(2.7), at(0.5)) == pytest.approx(1.7)


def test_shared_seconds_never_go_below_reported():
    """S7: the container cannot make itself cheaper than exec + cold"""
    assert pricing.shared_seconds(0.9, 3.0, at(0), at(2.7), at(2.0)) == pytest.approx(0.9)
    assert pricing.shared_seconds(0.9, 3.0, at(0), at(1.0), at(2.0)) == pytest.approx(0.9)  # clock skew


def test_shared_seconds_never_go_above_todays_charge():
    """spawned_at is the worker's clock: a skew never charges more than max(reported, measured)"""
    assert pricing.shared_seconds(0.66, 1.5, at(0), at(9.0), at(-5)) == pytest.approx(1.5)


def _usage(world, *, tier="flex", container="ta-1", started=None, ended=None, outcome="succeeded",
           status="settled", subject="s"):
    with world.Session() as db:
        u = EngineUsage(kind="job", engine_id="eng-local", feature="vision", subject_type="vision_request",
                        subject_id=subject, attempt=1, period_start=world.now.date(), status=status,
                        outcome=outcome if status == "settled" else None, container_id=container,
                        exec_started_at=started, exec_ended_at=ended, service_tier=tier, heartbeat_at=world.now)
        db.add(u)
        db.commit()
        db.refresh(u)
        db.expunge(u)
        return u


def _used(started, ended, reported=0.66, measured=3.0, container="ta-1"):
    return SimpleNamespace(reported_seconds=reported, measured_seconds=measured, container_id=container,
                           exec_started_at=started, exec_ended_at=ended)


RATE = Decimal("0.0002")


def test_a_flex_item_queued_behind_another_is_charged_its_share_of_the_container(world, tiers_on):
    _usage(world, started=at(1.3), ended=at(2.0), subject="previous")
    _usage(world, started=at(0.2), ended=at(1.3), subject="older")
    usage = _usage(world, status="running", started=None, subject="this")
    actual, shared = remote._charge(usage, _used(at(2.0), at(2.7)), at(0), RATE, world.Session)
    assert shared is True
    assert actual == pricing.seconds_usd(0.7, RATE)
    assert actual < pricing.settle_usd(0.66, 3.0, RATE)  # measured 3.0 s counted the items ahead


def test_without_a_previous_row_on_the_container_a_flex_item_is_charged_as_measured(world, tiers_on):
    _usage(world, container="ta-other", started=at(1.3), ended=at(2.0), subject="elsewhere")
    _usage(world, started=at(2.5), ended=at(3.0), subject="later")  # after this item started: not before it
    _usage(world, status="running", started=at(1.0), subject="running")  # not in the ledger yet
    usage = _usage(world, status="running", subject="this")
    actual, shared = remote._charge(usage, _used(at(2.0), at(2.7)), at(0), RATE, world.Session)
    assert (actual, shared) == (pricing.settle_usd(0.66, 3.0, RATE), False)


def test_a_failed_previous_row_is_not_used_its_end_may_be_the_workers_clock(world, tiers_on):
    _usage(world, started=at(1.3), ended=at(2.0), outcome="failed", subject="failed")
    usage = _usage(world, status="running", subject="this")
    assert remote._charge(usage, _used(at(2.0), at(2.7)), at(0), RATE, world.Session) == (
        pricing.settle_usd(0.66, 3.0, RATE), False)


@pytest.mark.parametrize("tier", ["standard", "priority"])
def test_other_tiers_are_charged_as_measured(world, tiers_on, tier):
    _usage(world, started=at(1.3), ended=at(2.0), subject="previous")
    usage = _usage(world, tier=tier, status="running", subject="this")
    assert remote._charge(usage, _used(at(2.0), at(2.7)), at(0), RATE, world.Session) == (
        pricing.settle_usd(0.66, 3.0, RATE), False)


def test_with_the_flag_off_a_flex_row_is_charged_as_measured(world, tiers_off):
    _usage(world, started=at(1.3), ended=at(2.0), subject="previous")
    usage = _usage(world, status="running", subject="this")
    assert remote._charge(usage, _used(at(2.0), at(2.7)), at(0), RATE, world.Session) == (
        pricing.settle_usd(0.66, 3.0, RATE), False)


def test_an_unreadable_ledger_charges_as_measured(world, tiers_on, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("db down")
    monkeypatch.setattr(ledger, "previous_exec_end", boom)
    usage = _usage(world, status="running", subject="this")
    assert remote._charge(usage, _used(at(2.0), at(2.7)), at(0), RATE, world.Session) == (
        pricing.settle_usd(0.66, 3.0, RATE), False)


def test_previous_exec_end_reads_the_latest_end_at_or_before_this_start(world):
    _usage(world, started=at(0.5), ended=at(1.0), subject="a")
    _usage(world, started=at(1.0), ended=at(2.0), subject="b")  # ends exactly when this one starts
    this = _usage(world, status="running", subject="this", started=at(2.0), ended=None)
    assert ledger.previous_exec_end(this.id, "ta-1", at(2.0), session_factory=world.Session) == at(2.0)
    assert ledger.previous_exec_end(this.id, None, at(2.0), session_factory=world.Session) is None
    assert ledger.previous_exec_end(this.id, "ta-1", None, session_factory=world.Session) is None


# --- worker-remote threads ----------------------------------------------------------------------------


def test_worker_remote_holds_32_threads_by_default():
    assert Settings.model_fields["remote_worker_concurrency"].default == 32


def test_flex_queue_ahead_of_a_step():
    assert routing.flex_queue_ahead({"engine_ids": ["m"]}) == 0
    assert routing.flex_queue_ahead({"tier_rules": {"flex": {"remote_queue_ahead": 2}}}) == 2
    assert routing.flex_queue_ahead({"tier_rules": {"priority": {"when": {"min_backlog": 1}}}}) == 0
    # A step whose tiers leave flex out never holds a flex item
    assert routing.flex_queue_ahead({"tiers": ["standard"], "tier_rules": {"flex": {"remote_queue_ahead": 2}}}) == 0


def _modal(world, n, features):
    with world.Session() as db:
        db.add(Engine(id=f"eng-modal_{n}", slug=f"modal_{n}", display_name=f"Modal {n}", adapter_type="modal",
                      config={"features": features}, deployments={}, status="active", health="healthy",
                      credentials_masked={}))
        db.commit()
    return f"eng-modal_{n}"


def test_the_routes_remote_capacity_counts_q_per_account(world):
    t4 = {"gpu_type": "T4", "workers": 1}
    accounts = [_modal(world, n, {"transcription": {"gpu_type": "L4", "workers": 1}, "vision": dict(t4),
                                  "document_conversion": dict(t4), "faces": {"workers": 1}}) for n in (1, 2, 3, 4)]
    plain = [{"engine_ids": [LOCAL]}, {"engine_ids": accounts}]
    burst = [{"engine_ids": [LOCAL]}, {"engine_ids": accounts, "tier_rules": {"flex": {"remote_queue_ahead": 2}}}]
    closed = [{"engine_ids": [LOCAL]}, {"engine_ids": accounts, "tiers": ["standard"],
                                        "tier_rules": {"flex": {"remote_queue_ahead": 2}}}]
    with world.Session() as db:
        assert routing.remote_capacity(db, plain) == 16  # 4 accounts x 4 features, as before
        # spec 0025 §4.7: + Q per account, and the vision capacity again: flex fills it to
        # capacity + Q, then the faster tiers still get their capacity (CA14)
        assert routing.remote_capacity(db, burst, feature="vision") == 16 + 4 * (2 + 1)
        assert routing.remote_capacity(db, closed, feature="vision") == 16  # no flex item ever reaches the step
    # REMOTE_WORKER_CONCURRENCY 32 - 2 control threads holds the four accounts bursting
    assert routing.remote_threads_available() >= 28


def test_the_remote_capacity_holds_what_the_burst_can_really_keep_in_flight(world, tiers_on):
    """capacity 1, Q 2: 3 flex in flight, then a standard item still fits (CA14) - 4 threads, all counted"""
    fake = burst_route(world, q=2)
    in_flight_rows(world, fake, "flex", 3)
    standard = add(world, "standard", wait=50)
    world.tick()
    assert placed(world, standard) and world.in_flight(fake) == 4
    with world.Session() as db:
        steps = [{"engine_ids": [fake], "tier_rules": {"flex": {"remote_queue_ahead": 2}}}]
        assert routing.remote_capacity(db, steps, feature="transcription") == 4


def test_the_capacity_check_refuses_a_burst_that_does_not_fit_worker_remote(world, monkeypatch):
    accounts = [_modal(world, n, {"vision": {"gpu_type": "T4", "workers": 1}}) for n in (1, 2)]
    monkeypatch.setattr(get_settings(), "remote_worker_concurrency", 8)  # 6 threads for items
    with world.Session() as db:
        steps = [{"engine_ids": accounts, "tier_rules": {"flex": {"remote_queue_ahead": 1}}}]
        assert routing.remote_capacity(db, steps, feature="vision") == 6 <= routing.remote_threads_available()
        steps = [{"engine_ids": accounts, "tier_rules": {"flex": {"remote_queue_ahead": 2}}}]
        assert routing.remote_capacity(db, steps, feature="vision") == 8 > routing.remote_threads_available()


def test_remote_queue_ahead_is_refused_outside_vision(world):
    modal = _modal(world, 1, {"transcription": {"gpu_type": "L4", "workers": 1}})
    spec = routing.RouteSpec(steps=[routing.RouteStep(engine_ids=[LOCAL]),
                                    routing.RouteStep(engine_ids=[modal],
                                                      tier_rules={"flex": {"remote_queue_ahead": 2}})])
    with world.Session() as db, pytest.raises(routing.RouteError, match="remote_queue_ahead applies to vision only"):
        routing.validate(db, "transcription", spec, remote_worker_alive=lambda: True)
