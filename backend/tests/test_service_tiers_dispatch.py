"""
Service tiers in the dispatcher, the requeue, the sweeper and the user's cap (spec
0025, slice F2): CA8 order, CA8b requeue, CA9 steps per tier, CA10 backlog per tier,
CA10b reservations, CA11 weighted cap, CA12 wait limit per tier, and the extra flex
candidates. With ENGINE_SERVICE_TIERS_ENABLED off the dispatcher ignores the tiers
(each behaviour is shown next to its flag-off counterpart); place_now never looks
at them (§4.4).

The world of tests/_engines_world.py: transcription, the local engine with 2 slots
and a fake remote executor charging US$ 0.001 per second of media.
"""

from datetime import timedelta
from decimal import Decimal

import pytest

from shared import service_tiers
from shared.config import get_settings
from shared.engines import budget, dispatch, ledger, user_limits
from shared.models import EngineUsage, JobDispatch, User
from tests._engines_world import ALICE, ROOT, World
from workers.engines import dispatcher, sweeper

LOCAL = "eng-local"
NOT_LOCAL = [{"engine_id": LOCAL, "until": None}]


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
    """A backlog item as submit records it: the tier and its priority (3/5/7)"""
    return world.add_item(service_tier=tier, priority=service_tiers.priority_of(tier), **kwargs)


def placed_on(world, dispatch_id):
    d = world.item(dispatch_id)
    return d.engine_id if d.state in ("assigned", "running") else None


def fill_local(world, n=2):
    """Both local slots busy, so only the remote step can take anything"""
    with world.Session() as db:
        for i in range(n):
            db.add(EngineUsage(kind="job", engine_id=LOCAL, feature="transcription", subject_type="job",
                               subject_id=f"busy-{i}", attempt=1, period_start=world.now.date(), status="running",
                               heartbeat_at=world.now))
        db.commit()


# --- CA8: order ---------------------------------------------------------------------------


def test_priority_goes_first_then_standard_then_flex(world, tiers_on):
    world.set_route([LOCAL])
    flex = add(world, "flex", wait=300)
    standard = add(world, "standard", wait=200)
    priority = add(world, "priority", wait=100)
    world.tick()
    assert placed_on(world, priority) == LOCAL and placed_on(world, standard) == LOCAL
    assert placed_on(world, flex) is None


# --- CA8b: back to the backlog ---------------------------------------------------------------


@pytest.mark.parametrize("flag", [True, False])
@pytest.mark.parametrize("tier,expected", [("priority", 2), ("standard", 4), ("flex", 6)])
def test_a_requeued_item_comes_back_one_ahead_of_its_tier_whatever_the_flag(world, monkeypatch, flag, tier,
                                                                             expected):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", flag)
    item = add(world, tier, state="assigned")
    with world.Session() as db:
        d = db.get(JobDispatch, item)
        assert ledger.requeue(db, d, ("assigned",), world.now, job_failures=0) is not None
        db.commit()
    assert (world.item(item).state, world.item(item).priority) == ("waiting", expected)


def test_rows_an_older_image_requeued_at_priority_0_get_their_tiers_requeue_priority(world, tiers_on):
    """
    The image before spec 0025 requeued with priority 0: such a flex row would sort
    ahead of every priority item. The sweeper moves them to 2/4/6 (rolling deploy, CA3b rollback)
    """
    world.set_route([LOCAL])
    flex = world.add_item(wait=500, service_tier="flex", priority=0)
    standard = world.add_item(wait=400, service_tier="standard", priority=0)
    priority = world.add_item(wait=300, service_tier="priority", priority=0)
    placed_row = world.add_item(wait=200, service_tier="flex", priority=0, state="assigned")
    plain = add(world, "standard", wait=100)
    with world.Session() as db:
        assert sweeper._normalize_requeued(db) == 3
    assert [world.item(i).priority for i in (flex, standard, priority, placed_row, plain)] == [6, 4, 2, 0, 5]
    world.tick()
    assert placed_on(world, priority) == LOCAL and placed_on(world, standard) == LOCAL
    assert placed_on(world, flex) is None


def test_a_requeued_item_never_passes_a_faster_tier(world, tiers_on):
    """4 (standard, requeued) runs before the other standard items (5), never before priority (3)"""
    world.set_route([LOCAL])
    requeued = add(world, "standard", state="assigned", wait=10)
    with world.Session() as db:
        ledger.requeue(db, db.get(JobDispatch, requeued), ("assigned",), world.now, job_failures=0)
        db.commit()
    older = add(world, "standard", wait=500)
    priority = add(world, "priority", wait=5)
    world.tick()
    assert placed_on(world, priority) == LOCAL and placed_on(world, requeued) == LOCAL
    assert placed_on(world, older) is None


# --- CA9: steps per tier ---------------------------------------------------------------------


def test_a_remote_step_never_takes_a_tier_it_does_not_list(world, tiers_on):
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], {"engine_ids": [fake], "tiers": ["standard", "priority"]})
    flex = add(world, "flex", user=ROOT, remote_allowed=True, media=10, wait=20, exclude_engines=NOT_LOCAL)
    world.tick()
    d = world.item(flex)
    assert d.state == "waiting" and world.remote.published == []
    # No engine of the route takes it (not a wait for capacity): on_no_engine decides
    assert d.unplaceable_since == world.now

    standard = add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=10, exclude_engines=NOT_LOCAL)
    world.tick(world.now + timedelta(seconds=5))
    assert placed_on(world, standard) == fake and placed_on(world, flex) is None


def test_with_the_flag_off_a_step_takes_every_tier(world, tiers_off):
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], {"engine_ids": [fake], "tiers": ["standard", "priority"]})
    flex = add(world, "flex", user=ROOT, remote_allowed=True, media=10, exclude_engines=NOT_LOCAL)
    world.tick()
    assert placed_on(world, flex) == fake


# --- CA10: min_backlog per tier, frozen at tick start ------------------------------------------


def _overflow_route(world, **rules):
    fake = world.add_remote("fake_1")
    step = {"engine_ids": [fake], "when": {"min_backlog": 15}}
    if rules:
        step["tier_rules"] = rules
    world.set_route([LOCAL], step)
    fill_local(world)
    return fake


def test_slower_items_never_push_a_faster_tier_over_its_threshold(world, tiers_on):
    """CA10's example (scaled): 20 flex and 3 standard waiting, min_backlog=15 for standard"""
    fake = _overflow_route(world)
    for i in range(20):
        add(world, "flex", user=ROOT, remote_allowed=False, wait=100 + i)
    standard = [add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=50) for _ in range(3)]
    world.tick()
    assert [placed_on(world, s) for s in standard] == [None, None, None]
    assert world.remote.published == []


def test_with_the_flag_off_every_waiting_item_counts(world, tiers_off):
    fake = _overflow_route(world)
    for i in range(20):
        add(world, "flex", user=ROOT, remote_allowed=False, wait=100 + i)
    standard = [add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=50 - i) for i in range(3)]
    world.tick()
    assert placed_on(world, standard[0]) == fake  # 23 waiting >= 15, as before service tiers


def test_a_tier_rule_lets_priority_overflow_while_standard_waits(world, tiers_on):
    fake = _overflow_route(world, priority={"when": {"min_backlog": 1}})
    standard = [add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=50) for _ in range(3)]
    priority = add(world, "priority", user=ROOT, remote_allowed=True, media=10, wait=5)
    world.tick()
    assert placed_on(world, priority) == fake
    assert [placed_on(world, s) for s in standard] == [None, None, None]


def test_the_backlog_counts_the_same_or_faster_tiers_and_placing_lowers_them():
    backlog = dispatcher._Backlog(504, {"priority": 1, "standard": 3, "flex": 500}, True)
    item = lambda tier: JobDispatch(service_tier=tier)  # noqa: E731
    assert [backlog.for_item(item(t)) for t in ("priority", "standard", "flex")] == [1, 4, 504]
    backlog.placed(item("standard"))
    assert [backlog.for_item(item(t)) for t in ("priority", "standard", "flex")] == [1, 3, 503]
    backlog.placed(item("priority"))
    assert [backlog.for_item(item(t)) for t in ("priority", "standard", "flex")] == [0, 2, 502]
    # Without tiers: the plain total, as before
    plain = dispatcher._Backlog(504, {}, False)
    plain.placed(item("flex"))
    assert plain.for_item(item("priority")) == 503


def test_the_backlog_is_counted_once_at_tick_start(world, tiers_on):
    """Items the tick places lower the count; nothing is re-read mid-tick (CA10)"""
    fake = world.add_remote("fake_1")
    spare = world.add_remote("fake_2")
    world.set_route([LOCAL], {"engine_ids": [fake, spare], "tier_rules": {"priority": {"when": {"min_backlog": 2}}}})
    fill_local(world)
    first, second = (add(world, "priority", user=ROOT, remote_allowed=True, media=10, wait=10 - i)
                     for i in range(2))
    world.tick()
    # 2 waiting: the first goes (2 >= 2); then 1 is left, below the threshold, with fake_2 free
    assert placed_on(world, first) == fake and placed_on(world, second) is None


# --- CA2: a route from before service tiers, with the flag on ----------------------------------


@pytest.mark.parametrize("tier", ["priority", "standard", "flex"])
def test_a_route_without_tier_settings_applies_the_base_condition_to_every_tier(world, tiers_on, tier):
    """No tiers / tier_rules: every tier uses the step's base `when`, as today (here min_backlog=2)"""
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], {"engine_ids": [fake], "when": {"min_backlog": 2}})
    fill_local(world)
    alone = add(world, tier, user=ROOT, remote_allowed=True, media=10)
    world.tick()
    assert placed_on(world, alone) is None  # 1 waiting < 2
    other = add(world, tier, user=ROOT, remote_allowed=True, media=10)
    world.tick(world.now + timedelta(seconds=5))
    assert placed_on(world, alone) == fake and placed_on(world, other) is None


def test_on_a_route_without_tier_settings_priority_is_never_passed_by_standard(world, tiers_on):
    """
    CA2: base min_backlog=3, 1 priority and 4 standard waiting. The base `when` is
    standard's and is judged with the standard count for priority too (5 >= 3): the
    priority item overflows first, as before service tiers, instead of waiting (1 < 3)
    while the standard items behind it take the remote engines.
    """
    fake = world.add_remote("fake_1")
    spare = world.add_remote("fake_2")
    world.set_route([LOCAL], {"engine_ids": [fake, spare], "when": {"min_backlog": 3}})
    fill_local(world)
    priority = add(world, "priority", user=ROOT, remote_allowed=True, media=10, wait=5)
    standard = [add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=100 + i) for i in range(4)]
    world.tick()
    assert placed_on(world, priority) == fake
    assert placed_on(world, standard[-1]) == spare  # the oldest standard: 4 left, still >= 3
    assert [placed_on(world, s) for s in standard[:-1]] == [None, None, None]
    assert world.item(priority).blocked_engine_id is None


# --- CA10b: reservations ------------------------------------------------------------------------


def _reserved_by_flex(world):
    fake = world.add_remote("fake_1")
    world.set_route([fake], [LOCAL])
    holder = add(world, "flex", user=ROOT, remote_allowed=True, media=10, wait=500, skip_count=10,
                 blocked_engine_id=fake, blocked_at=world.now, exclude_engines=NOT_LOCAL)
    priority = add(world, "priority", user=ROOT, remote_allowed=True, media=10, wait=5, exclude_engines=NOT_LOCAL)
    return fake, holder, priority


def test_a_reservation_never_holds_an_engine_against_a_faster_tier(world, tiers_on):
    fake, holder, priority = _reserved_by_flex(world)
    world.tick()
    assert placed_on(world, priority) == fake
    assert world.item(holder).blocked_engine_id == fake  # the flex item keeps its reservation


def test_with_the_flag_off_a_reservation_holds_the_engine_against_everyone(world, tiers_off):
    fake, holder, priority = _reserved_by_flex(world)
    world.tick()
    assert placed_on(world, priority) is None
    assert placed_on(world, holder) == fake


def test_a_reservation_still_holds_against_the_same_tier(world, tiers_on):
    fake = world.add_remote("fake_1")
    world.set_route([fake], [LOCAL])
    holder = add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=500, skip_count=10,
                 blocked_engine_id=fake, blocked_at=world.now, exclude_engines=NOT_LOCAL)
    requeued = world.add_item(user=ROOT, remote_allowed=True, media=10, wait=5, exclude_engines=NOT_LOCAL,
                              service_tier="standard", priority=4)
    world.tick()
    assert placed_on(world, requeued) is None and placed_on(world, holder) == fake


def test_a_step_closed_to_the_tier_is_no_skip(world, tiers_on):
    """R7 judges the earlier item by its own tier's steps: passed over on a step it may not use is not a skip"""
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], {"engine_ids": [fake], "tiers": ["standard"]})
    patient = add(world, "priority", user=ROOT, remote_allowed=True, media=10, wait=100, skip_count=9,
                  exclude_engines=NOT_LOCAL)
    later = add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=5, exclude_engines=NOT_LOCAL)
    world.tick()
    assert placed_on(world, later) == fake
    assert (world.item(patient).skip_count, world.item(patient).blocked_engine_id) == (9, None)


def test_a_tier_rule_that_does_not_hold_is_no_skip(world, tiers_on):
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], {"engine_ids": [fake], "tier_rules": {"priority": {"when": {"min_wait_seconds": 3600}}}})
    patient = add(world, "priority", user=ROOT, remote_allowed=True, media=10, wait=100, skip_count=9,
                  exclude_engines=NOT_LOCAL)
    later = add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=5, exclude_engines=NOT_LOCAL)
    world.tick()
    assert placed_on(world, later) == fake
    assert (world.item(patient).skip_count, world.item(patient).blocked_engine_id) == (9, None)


def test_without_tier_settings_a_skip_counts_as_before(world, tiers_on):
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], {"engine_ids": [fake], "when": {"min_wait_seconds": 3600}})
    # Requeued (4): tried before the older item, while its own wait is still below the base `when`
    patient = world.add_item(user=ROOT, remote_allowed=True, media=10, wait=100, skip_count=9,
                             exclude_engines=NOT_LOCAL, service_tier="standard", priority=4)
    later = add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=4000, exclude_engines=NOT_LOCAL)
    world.tick()
    assert placed_on(world, later) == fake
    # The base `when` is not judged by the skip rule (as before service tiers): a skip, and the reservation
    assert (world.item(patient).skip_count, world.item(patient).blocked_engine_id) == (10, fake)


def test_a_base_min_backlog_the_item_cannot_meet_is_no_skip(world, tiers_on):
    """
    R7 (CA10b): the standard item's base min_backlog=15 is not met by its own count (1),
    while the flex rule (min_backlog=1) places flex items on the remote engines. Passed
    over there is not a skip: before the fix its 10th skip reserved fake_1, an engine it
    can never use, against every later flex item.
    """
    fake = world.add_remote("fake_1")
    spare = world.add_remote("fake_2")
    world.set_route([LOCAL], {"engine_ids": [fake, spare], "when": {"min_backlog": 15},
                              "tier_rules": {"flex": {"when": {"min_backlog": 1}}}})
    fill_local(world)
    standard = add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=500, skip_count=9)
    flex = [add(world, "flex", user=ROOT, remote_allowed=True, media=10, wait=100 - i) for i in range(2)]
    world.tick()
    assert [placed_on(world, f) for f in flex] == [fake, spare]
    assert placed_on(world, standard) is None
    assert (world.item(standard).skip_count, world.item(standard).blocked_engine_id) == (9, None)


def test_a_base_min_backlog_the_item_meets_still_counts_a_skip(world, tiers_on):
    """
    Base min_backlog=2 met by the standard count (2): the standard item, kept off fake_1
    for now (an exclusion the skip rule never judges), is passed over by a flex item and
    that counts as a skip, as before service tiers
    """
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], {"engine_ids": [fake], "when": {"min_backlog": 2},
                              "tier_rules": {"flex": {"when": {"min_backlog": 1}}}})
    fill_local(world)
    patient = add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=100, skip_count=9,
                  exclude_engines=[{"engine_id": fake, "until": None}])
    add(world, "standard", user=ROOT, remote_allowed=False, wait=90)
    flex = add(world, "flex", user=ROOT, remote_allowed=True, media=10, wait=5)
    world.tick()
    assert placed_on(world, flex) == fake
    assert (world.item(patient).skip_count, world.item(patient).blocked_engine_id) == (10, fake)


# --- extra flex candidates ------------------------------------------------------------------


def _head_full_of_priority(world):
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], {"engine_ids": [fake], "tiers": ["standard", "flex"]})
    fill_local(world)
    for i in range(dispatcher.HEAD):
        add(world, "priority", user=ROOT, remote_allowed=True, media=10, wait=100 + i)
    flex = add(world, "flex", user=ROOT, remote_allowed=True, media=10, wait=10)
    return fake, flex


def test_flex_items_are_read_on_their_own_when_faster_tiers_fill_the_head(world, tiers_on):
    fake, flex = _head_full_of_priority(world)
    world.tick()
    assert placed_on(world, flex) == fake


def test_the_flex_query_is_bounded_by_the_remote_capacity_open_to_flex(world, tiers_on):
    fake = world.add_remote("fake_1")
    route_steps = ([LOCAL], {"engine_ids": [fake], "tiers": ["standard", "flex"],
                             "tier_rules": {"flex": {"remote_queue_ahead": 2}}})
    world.set_route(*route_steps)
    with world.Session() as db:
        route = dispatcher.routing.load_route(db, "transcription")
        engines = {e.id: e for e in db.query(dispatcher.Engine)}
    tick = dispatcher._Tick(None, world.Session, 1, "dispatcher", world.now, False, lambda f: 2,
                            dispatcher.TickResult(), tiers_on=True)
    assert dispatcher._flex_limit(tick, route, engines) == 4 * (1 + 2)
    world.set_route([LOCAL], {"engine_ids": [fake], "tiers": ["standard", "priority"]})
    with world.Session() as db:
        closed = dispatcher.routing.load_route(db, "transcription")
    assert dispatcher._flex_limit(tick, closed, engines) == 0  # no remote step takes flex
    tick.tiers_on = False
    assert dispatcher._flex_limit(tick, route, engines) == 0


def test_the_flex_query_runs_while_fewer_flex_rows_than_its_bound_were_read(world, tiers_on):
    """One flex item in the head must not cap the burst at that item: the others are read too"""
    fake = world.add_remote("fake_1")
    spare = world.add_remote("fake_2")
    world.set_route([LOCAL], {"engine_ids": [fake, spare], "tiers": ["standard", "flex"]})
    fill_local(world)
    for i in range(dispatcher.HEAD - 1):
        add(world, "priority", user=ROOT, remote_allowed=True, media=10, wait=100 + i)
    flex = [add(world, "flex", user=ROOT, remote_allowed=True, media=10, wait=50 - i) for i in range(3)]
    world.tick()
    assert [placed_on(world, f) for f in flex] == [fake, spare, None]


def test_with_the_flag_off_there_is_no_flex_query(world, tiers_off):
    fake, flex = _head_full_of_priority(world)
    world.tick()
    assert placed_on(world, flex) is None


# --- CA11: weighted cap -------------------------------------------------------------------------


def _settled(world, user, usd, tier, weight):
    with world.Session() as db:
        db.add(EngineUsage(kind="job", engine_id="eng-fake_1", feature="transcription", subject_type="job",
                           subject_id=f"done-{tier}-{usd}", attempt=1, user_id=user,
                           period_start=world.now.date().replace(day=1), status="settled", outcome="succeeded",
                           actual_usd=Decimal(usd), reserved_usd=Decimal(usd), service_tier=tier,
                           cap_weight=Decimal(weight)))
        db.commit()


def _capped_route(world, limit="0.15"):
    fake = world.add_remote("fake_1")
    world.set_route([fake], [LOCAL], user_period_limit_usd=Decimal(limit))
    return fake


def test_a_priority_estimate_weighs_twice_on_the_users_cap(world, tiers_on):
    fake = _capped_route(world)
    priority = add(world, "priority", user=ROOT, remote_allowed=True, media=100, wait=10)  # 0.10 x 2 > 0.15
    standard = add(world, "standard", user=ROOT, remote_allowed=True, media=100, wait=5)  # 0.10 x 1
    world.tick()
    assert placed_on(world, priority) == LOCAL and placed_on(world, standard) == fake
    usage = world.usage(world.item(standard).usage_id)
    assert (usage.service_tier, usage.cap_weight, usage.reserved_usd) == ("standard", Decimal(1), Decimal("0.1"))


def test_the_reservation_records_the_tier_and_its_weight(world, tiers_on):
    fake = _capped_route(world, limit="1")
    priority = add(world, "priority", user=ROOT, remote_allowed=True, media=100)
    world.tick()
    usage = world.usage(world.item(priority).usage_id)
    assert (usage.engine_id, usage.service_tier, usage.cap_weight) == (fake, "priority", Decimal(2))
    # Money stays in dollars: the reservation itself is not weighted
    assert usage.reserved_usd == Decimal("0.1")


def test_committed_spend_is_weighted_too(world, tiers_on):
    fake = _capped_route(world)
    _settled(world, ROOT, "0.05", "priority", 2)  # 0.10 weighted
    standard = add(world, "standard", user=ROOT, remote_allowed=True, media=60)  # 0.06: 0.16 > 0.15
    world.tick()
    assert placed_on(world, standard) == LOCAL


def test_with_the_flag_off_nothing_is_weighted(world, tiers_off):
    fake = _capped_route(world)
    _settled(world, ROOT, "0.05", "priority", 2)
    priority = add(world, "priority", user=ROOT, remote_allowed=True, media=100)  # 0.05 + 0.10 <= 0.15
    world.tick()
    assert placed_on(world, priority) == fake
    usage = world.usage(world.item(priority).usage_id)
    assert usage.cap_weight == Decimal(1)


def test_a_route_cap_weight_replaces_the_factory_one(world, tiers_on):
    fake = world.add_remote("fake_1")
    world.set_route([fake], [LOCAL], user_period_limit_usd=Decimal("0.15"), tiers={"priority": {"cap_weight": "1"}})
    priority = add(world, "priority", user=ROOT, remote_allowed=True, media=100)
    world.tick()
    assert placed_on(world, priority) == fake


def test_the_skip_rule_weighs_the_settled_spend_and_the_estimate(world, tiers_on):
    """_could_run_on: settled 0.05 x 2 + 0.10 x 2 > 0.25, so a later item taking fake_1 is no skip"""
    fake = _capped_route(world, limit="0.25")
    _settled(world, ROOT, "0.05", "priority", 2)
    patient = add(world, "priority", user=ROOT, remote_allowed=True, media=100, wait=100, skip_count=9,
                  exclude_engines=NOT_LOCAL)
    later = add(world, "standard", user=ROOT, remote_allowed=True, media=10, wait=5)
    world.tick()
    assert placed_on(world, later) == fake
    assert (world.item(patient).skip_count, world.item(patient).blocked_engine_id) == (9, None)


def test_user_committed_weighted_keeps_the_dollar_figures_apart(world):
    _settled(world, ALICE, "0.05", "priority", 2)
    _settled(world, ALICE, "0.20", "standard", 1)
    period = world.now.date().replace(day=1)
    with world.Session() as db:
        db.add(EngineUsage(kind="job", engine_id="eng-fake_1", feature="transcription", subject_type="job",
                           subject_id="running-1", attempt=1, user_id=ALICE, period_start=period, status="running",
                           reserved_usd=Decimal("0.03"), service_tier="priority", cap_weight=Decimal("2.5")))
        db.commit()
        assert budget.user_committed_weighted(db, ALICE, period) == Decimal("0.375")  # 0.10 + 0.20 + 0.075
        assert budget.user_committed_weighted(db, ALICE, period, include_reserved=False) == Decimal("0.30")
        assert budget.user_committed(db, ALICE, period) == Decimal("0.28")  # unchanged: dollars
        view = user_limits.view(db, db.get(User, ALICE), world.now)
    assert (view["settled_usd"], view["reserved_usd"], view["committed_usd"]) == (0.25, 0.03, 0.28)
    assert view["committed_weighted_usd"] == 0.375


@pytest.mark.parametrize("flag,remaining", [(True, 0.0), (False, 2.0)])
def test_remaining_usd_subtracts_what_the_dispatcher_compares(world, monkeypatch, flag, remaining):
    """
    US$ 3 at priority (weight 2: 6 weighted) under a US$ 5 limit. With service tiers on
    the dispatcher already refuses every remote placement, so nothing remains; off, the
    dollars, as before
    """
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", flag)
    world.add_remote("fake_1")
    world.set_route([LOCAL], ["eng-fake_1"], user_period_limit_usd=Decimal("5"))
    _settled(world, ROOT, "3", "priority", 2)
    with world.Session() as db:
        view = user_limits.view(db, db.get(User, ROOT), world.now)
    assert (view["committed_usd"], view["committed_weighted_usd"]) == (3.0, 6.0)
    [feature] = view["features"]
    assert (feature["limit_usd"], feature["remaining_usd"]) == (5.0, remaining)


# --- CA12: wait limit per tier -------------------------------------------------------------------


@pytest.fixture
def no_alerts(monkeypatch):
    from shared.engines import alerts
    monkeypatch.setattr(alerts, "sent", [])
    return alerts.sent


def _sweep(world, at=None):
    return sweeper.sweep(celery=world.celery, session_factory=world.Session, now=at or world.now,
                         redis_client=world.redis)


def test_each_tier_fails_at_its_own_limit(world, tiers_on, no_alerts):
    world.set_route([LOCAL], tiers={"priority": {"max_wait_seconds": 3600}})
    priority = add(world, "priority", wait=2 * 3600)
    standard = add(world, "standard", wait=7 * 3600)
    young_flex = add(world, "flex", wait=7 * 3600)  # within 12 h
    old_flex = add(world, "flex", wait=13 * 3600)
    assert _sweep(world)["wait_exceeded"] == 3
    states = {i: (world.item(i).state, world.item(i).error_code) for i in (priority, standard, young_flex, old_flex)}
    assert states == {priority: ("failed", sweeper.QUEUE_WAIT_EXCEEDED), standard: ("failed", sweeper.QUEUE_WAIT_EXCEEDED),
                      young_flex: ("waiting", None), old_flex: ("failed", sweeper.QUEUE_WAIT_EXCEEDED)}


def test_old_flex_items_never_hide_an_expired_standard_one(world, tiers_on, no_alerts, monkeypatch):
    monkeypatch.setattr(sweeper, "WAIT_BATCH", 2)
    world.set_route([LOCAL])
    for i in range(3):
        add(world, "flex", wait=11 * 3600 + i)  # older, still within their 12 h
    standard = add(world, "standard", wait=6 * 3600 + 60)
    _sweep(world)
    assert world.item(standard).state == "failed"


def test_with_the_flag_off_every_item_has_the_routes_limit(world, tiers_off, no_alerts):
    world.set_route([LOCAL])
    flex = add(world, "flex", wait=7 * 3600)
    assert _sweep(world)["wait_exceeded"] == 1
    assert world.item(flex).state == "failed"


def test_the_backlog_alert_names_the_tier_and_its_limit(world, tiers_on, no_alerts):
    """Flex may wait 12 h of the route's 6 h: its alert horizon doubles too (30 -> 60 min)"""
    world.set_route([LOCAL])
    add(world, "flex", wait=50 * 60)
    assert _sweep(world)["backlog_alerts"] == 0  # a normal flex wait is no stall
    add(world, "flex", wait=70 * 60)
    assert _sweep(world)["backlog_alerts"] == 1
    [alert] = no_alerts
    assert alert["details"] == {"feature": "transcription", "oldest_wait_seconds": 70 * 60, "waiting": 2,
                                "alert_after_seconds": 3600, "max_wait_seconds": 43200, "service_tier": "flex"}


def test_older_flex_items_never_hide_a_stalled_faster_tier_from_the_alert(world, tiers_on, no_alerts):
    """Each stalled tier is alerted, the standard one with the payload of every alert before"""
    world.set_route([LOCAL])
    add(world, "standard", wait=40 * 60)
    add(world, "flex", wait=5 * 3600)
    assert _sweep(world)["backlog_alerts"] == 2
    assert [a["details"] for a in no_alerts] == [
        {"feature": "transcription", "oldest_wait_seconds": 40 * 60, "waiting": 2,
         "alert_after_seconds": 1800, "max_wait_seconds": 21600},
        {"feature": "transcription", "oldest_wait_seconds": 5 * 3600, "waiting": 2,
         "alert_after_seconds": 3600, "max_wait_seconds": 43200, "service_tier": "flex"}]


def test_a_flex_alert_never_takes_the_hour_of_a_later_standard_stall(world, tiers_on, no_alerts):
    """The dedup is per tier: a standard stall 10 min after a flex alert is still alerted"""
    world.set_route([LOCAL])
    add(world, "flex", wait=5 * 3600)
    assert _sweep(world)["backlog_alerts"] == 1
    add(world, "standard", wait=40 * 60)
    assert _sweep(world, world.now + timedelta(minutes=10))["backlog_alerts"] == 1  # the standard one
    assert [a["details"].get("service_tier") for a in no_alerts] == ["flex", None]
    # and each one stays deduplicated within its hour
    assert _sweep(world, world.now + timedelta(minutes=20))["backlog_alerts"] == 0


def test_the_standard_alert_keeps_its_payload(world, tiers_on, no_alerts):
    world.set_route([LOCAL])
    add(world, "standard", wait=31 * 60)
    _sweep(world)
    [alert] = no_alerts
    assert alert["details"] == {"feature": "transcription", "oldest_wait_seconds": 31 * 60, "waiting": 1,
                                "alert_after_seconds": 1800, "max_wait_seconds": 21600}


def test_a_tier_limit_below_the_alert_horizon_only_fails(world, tiers_on, no_alerts):
    world.set_route([LOCAL], tiers={"priority": {"max_wait_seconds": 600}})
    add(world, "priority", wait=40 * 60)
    counts = _sweep(world)
    assert (counts["wait_exceeded"], counts["backlog_alerts"]) == (1, 0)


# --- §4.4: place_now ignores tiers ------------------------------------------------------------


def test_place_now_never_reads_the_tiers(world, tiers_on):
    """A local step takes every tier (validation keeps `tiers` off it), and place_now reads no `when`"""
    import inspect
    source = inspect.getsource(dispatch.place_now)
    assert "tier" not in source and "_conditions_hold" not in source
