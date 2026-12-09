"""
Service tiers on a route (spec 0025, slice F2, §4.3): `RouteStep.tiers` and
`tier_rules`, `FeatureRoute.tiers`, `extra="forbid"` on steps and conditions, the
CLI text format, and the rollback guarantee (CA3b): a route saved with tier rules
and read by the dispatcher of an image from before service tiers behaves as today.

Validated end to end on a vision route (the real validation, deploy fingerprint
included), with the vision overflow world.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional

import asyncio

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api import routing_admin_routes
from shared.engines import routing
from shared.models import AdminAudit, FeatureRoute, User
from tests._engines_world import ROOT
from tests.test_remote_vision import world  # noqa: F401  (fixture)
from tests.test_vision_overflow import api, save_route  # noqa: F401  (fixture)
from workers.engines import dispatcher, remote

THRESHOLD = routing.VISION_OVERFLOW_MIN_BACKLOG


# --- extra="forbid" (§4.3) ------------------------------------------------------------


def test_steps_and_conditions_refuse_unknown_keys():
    with pytest.raises(ValidationError, match="Extra inputs"):
        routing.RouteStep(engine_ids=["modal_1"], priority_backlog=1)
    with pytest.raises(ValidationError, match="Extra inputs"):
        routing.When(min_backlog=15, priority={"min_backlog": 1})  # a tier rule inside `when`
    # What routes stored so far look like (model_dump of a RouteStep) still parses
    stored = {"position": 2, "engine_ids": ["eng-modal_1"], "group_strategy": "priority",
              "when": {"min_backlog": 15}, "spend_cap": {"usd": "1.5", "window": "day"},
              "scale_out_after_seconds": 300}
    assert routing.RouteStep(**stored).when.min_backlog == 15


# --- the shapes refused before any engine is read ---------------------------------------


@pytest.mark.parametrize("step,error", [
    ({"tiers": ["priority", "flex"]}, "must include standard"),
    ({"tiers": ["standard", "standard"]}, "more than once"),
    ({"tiers": ["standard", "auto"]}, "Input should be"),
    ({"tier_rules": {"standard": {"when": {"min_backlog": 1}}}}, "Input should be"),  # base when is standard's
    ({"tier_rules": {"flex": {"when": {}}}}, "min_wait_seconds and/or min_backlog"),
    ({"tier_rules": {"flex": {}}}, "when and/or remote_queue_ahead"),
    ({"tier_rules": {"flex": {"remote_queue_ahead": 5}}}, "less than or equal to 4"),
    ({"tier_rules": {"priority": {"remote_queue_ahead": 1}}}, "flex only"),
    ({"tier_rules": {"flex": {"min_backlog": 1}}}, "Extra inputs"),
    ({"tier_rules": {}}, "is empty"),
])
def test_step_tier_shapes_are_validated(step, error):
    with pytest.raises(ValidationError, match=error):
        routing.RouteStep(engine_ids=["modal_1"], **step)


@pytest.mark.parametrize("tiers,error", [
    ({"priority": {"cap_weight": "0.5"}}, "greater than or equal to 1"),
    ({"priority": {"cap_weight": 11}}, "less than or equal to 10"),
    ({"flex": {"max_wait_seconds": 60}}, "greater than or equal to 300"),
    ({"flex": {"max_wait_seconds": 31 * 86400}}, "less than or equal to"),
    # The queue priority of a tier is fixed (3/5/7, requeue -1): not a route setting
    ({"priority": {"priority": 1}}, "Extra inputs"),
    ({"auto": {"cap_weight": 1}}, "Input should be"),
])
def test_route_tier_values_are_validated(tiers, error):
    with pytest.raises(ValidationError, match=error):
        routing.RouteSpec(steps=[{"engine_ids": ["local"]}], tiers=tiers)


# --- the text format (CLI) ---------------------------------------------------------------


def test_the_text_format_carries_tiers_and_tier_rules():
    step = routing.parse_step("modal_1,modal_2 fill_first min_backlog=15 tiers=standard,priority,flex "
                              "rule.priority.min_backlog=1 rule.flex.min_wait=60 rule.flex.min_backlog=1 "
                              "rule.flex.remote_queue_ahead=2")
    assert step.engine_ids == ["modal_1", "modal_2"] and step.when.min_backlog == 15
    assert step.tiers == ["standard", "priority", "flex"]
    assert step.tier_rules["priority"].when.min_backlog == 1
    flex = step.tier_rules["flex"]
    assert (flex.when.min_wait_seconds, flex.when.min_backlog, flex.remote_queue_ahead) == (60, 1, 2)

    assert routing.parse_tier("priority cap_weight=2") == ("priority", {"cap_weight": "2"})
    assert routing.parse_tier("flex max_wait=43200") == ("flex", {"max_wait_seconds": 43200})
    for bad in ("modal_1 rule.flex=1", "modal_1 rule.flex.max=1", "modal_1 rule..min_backlog=1"):
        with pytest.raises(ValueError, match="rule.<tier>"):
            routing.parse_step(bad)
    with pytest.raises(ValueError, match="Unknown tier option"):
        routing.parse_tier("flex priority=1")


# --- saved through the real validation (vision) -----------------------------------------


def test_tiers_and_tier_rules_are_refused_on_a_local_step(world, api):  # noqa: F811
    with pytest.raises(routing.RouteError, match="remote steps only"):
        save_route(world, "local tiers=standard", "modal_1")
    with pytest.raises(routing.RouteError, match="remote steps only"):
        save_route(world, "local rule.flex.min_backlog=1", "modal_1")


def test_a_route_with_tiers_is_stored_and_keeps_the_overflow_threshold(world, api):  # noqa: F811
    """CA2 / §4.3: the base `when` is standard's and still gets OVERFLOW_MIN_BACKLOG when absent"""
    steps, _ = save_route(world, "local", "modal_1 tiers=standard,priority,flex rule.priority.min_backlog=1 "
                                          "rule.flex.min_backlog=1 rule.flex.remote_queue_ahead=2",
                          tiers={"priority": {"cap_weight": "2.5"}, "flex": {"max_wait_seconds": 3600},
                                 "standard": {}})
    assert steps[1]["when"] == {"min_backlog": THRESHOLD}
    assert steps[1]["tiers"] == ["standard", "priority", "flex"]
    assert steps[1]["tier_rules"] == {"priority": {"when": {"min_backlog": 1}},
                                      "flex": {"when": {"min_backlog": 1}, "remote_queue_ahead": 2}}
    assert "tiers" not in steps[0] and "tier_rules" not in steps[0]

    with world.Session() as db:
        stored = db.get(FeatureRoute, "vision")
        # Only the values set; a tier without any is left out
        assert stored.tiers == {"priority": {"cap_weight": "2.5"}, "flex": {"max_wait_seconds": 3600}}
        assert routing.describe(stored, {}, "vision")["tiers"] == stored.tiers
        audit = db.query(AdminAudit).filter(AdminAudit.action == "route.set").order_by(AdminAudit.id.desc()).first()
        assert audit.after["tiers"] == stored.tiers
        snap = routing.load_route(db, "vision")
    assert snap.cap_weight("priority") == Decimal("2.5")
    assert snap.cap_weight("standard") == Decimal("1") and snap.cap_weight("flex") == Decimal("1")
    assert snap.cap_weight(None) == Decimal("1")  # NULL reads as standard
    assert snap.tier_wait_limit_seconds("flex") == 3600
    assert snap.tier_wait_limit_seconds("priority") == routing.DEFAULT_MAX_WAIT_SECONDS


def test_a_route_without_tiers_reads_the_factory_values(world, api):  # noqa: F811
    steps, _ = save_route(world, "local", "modal_1", max_wait_seconds=7200)
    with world.Session() as db:
        assert db.get(FeatureRoute, "vision").tiers is None
        snap = routing.load_route(db, "vision")
    assert "tiers" not in steps[1] and "tier_rules" not in steps[1]
    assert [snap.cap_weight(t) for t in ("priority", "standard", "flex")] == [Decimal(2), Decimal(1), Decimal(1)]
    # flex: 12 h (below Redis' 24 h); the others: the route's own limit
    assert [snap.tier_wait_limit_seconds(t) for t in ("priority", "standard", "flex")] == [7200, 7200, 43200]


# --- CA3b: rollback to an image from before service tiers ---------------------------------


def _pre_spec_conditions_hold(step: dict, cand, backlog: int, now: datetime) -> Optional[str]:
    """workers/engines/dispatcher._conditions_hold as of 6d266c8 (before spec 0025), verbatim"""
    when = step.get("when") or {}
    if not when:
        return "order"
    if when.get("min_wait_seconds") is not None and (now - cand.enqueued_at).total_seconds() >= when["min_wait_seconds"]:
        return "min_wait"
    if when.get("min_backlog") is not None and backlog >= when["min_backlog"]:
        return "min_backlog"
    return None


@pytest.mark.parametrize("backlog", [0, 1, 2, THRESHOLD - 1, THRESHOLD, 500])
@pytest.mark.parametrize("waited", [0, 59, 60, 3600])
def test_a_route_with_tier_rules_read_by_the_pre_spec_dispatcher_behaves_as_today(world, api, backlog,  # noqa: F811
                                                                                   waited):
    """
    CA3b: the stored step with tier_rules, read by the old _conditions_hold (which
    knows nothing of tiers), gives every tier exactly what the base `when` alone
    gives - standard's, today's behaviour. The new code with the flag off agrees.
    """
    with_rules, _ = save_route(world, "local", "modal_1 rule.priority.min_backlog=1 rule.flex.min_wait=60 "
                                               "rule.flex.remote_queue_ahead=2 tiers=standard,priority,flex")
    without, _ = save_route(world, "local", "modal_1")
    now = datetime(2026, 12, 8, 12, 0, 0)
    for tier in ("priority", "standard", "flex"):
        cand = SimpleNamespace(enqueued_at=now - timedelta(seconds=waited), service_tier=tier)
        today = _pre_spec_conditions_hold(without[1], cand, backlog, now)
        assert _pre_spec_conditions_hold(with_rules[1], cand, backlog, now) == today
        assert dispatcher._conditions_hold(with_rules[1], cand, backlog, now) == today
        assert dispatcher._conditions_hold(with_rules[1], cand, backlog, now, tiers_on=False) == today
    # The old step model, too, reads the stored keys without failing (pydantic ignored extras then)
    assert {"tiers", "tier_rules"} <= set(with_rules[1])


def test_with_tiers_on_the_tier_rule_replaces_the_base_condition(world, api):  # noqa: F811
    steps, _ = save_route(world, "local", "modal_1 rule.priority.min_backlog=1 rule.flex.min_wait=60")
    now = datetime(2026, 12, 8, 12, 0, 0)

    def holds(tier, backlog, waited=0):
        cand = SimpleNamespace(enqueued_at=now - timedelta(seconds=waited), service_tier=tier)
        return dispatcher._conditions_hold(steps[1], cand, backlog, now, tiers_on=True)

    assert holds("priority", 1) == "min_backlog"
    assert holds("standard", 1) is None and holds("standard", THRESHOLD) == "min_backlog"  # the base when
    assert holds(None, THRESHOLD) == "min_backlog"  # NULL reads as standard
    assert holds("flex", 500) is None  # the flex rule has no min_backlog: the base one does not apply
    assert holds("flex", 0, waited=60) == "min_wait"


@pytest.mark.parametrize("backlog", [0, 1, THRESHOLD - 1, THRESHOLD, 500])
@pytest.mark.parametrize("waited", [0, 3600])
def test_a_route_without_tier_settings_is_todays_for_every_tier_with_the_flag_on(world, api, backlog,  # noqa: F811
                                                                                   waited):
    """CA2: no tiers / tier_rules -> every tier gets the base `when` (OVERFLOW_MIN_BACKLOG included)"""
    steps, _ = save_route(world, "local", "modal_1")
    now = datetime(2026, 12, 8, 12, 0, 0)
    for step in steps:
        for tier in ("priority", "standard", "flex", None):
            cand = SimpleNamespace(enqueued_at=now - timedelta(seconds=waited), service_tier=tier)
            assert (dispatcher._conditions_hold(step, cand, backlog, now, tiers_on=True)
                    == _pre_spec_conditions_hold(step, cand, backlog, now))
            assert dispatcher._tier_allowed(step, tier)


def test_the_admin_api_saves_tiers_and_tier_rules(world, api, monkeypatch):  # noqa: F811
    """PUT /admin/routing/{feature}: the JSON body round-trips through RouteUpdate -> RouteSpec"""
    monkeypatch.setattr(routing_admin_routes, "fingerprint_of", remote.expected_fingerprint)
    monkeypatch.setattr(routing_admin_routes, "_remote_worker_alive", lambda: True)
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))

    def put(body):
        with world.Session() as db:
            return asyncio.run(routing_admin_routes.put_route("vision", routing_admin_routes.RouteUpdate(**body),
                                                              request, db.get(User, ROOT), db))

    view = put({"steps": [{"engine_ids": ["local"]},
                          {"engine_ids": ["modal_1"], "tiers": ["standard", "flex"],
                           "tier_rules": {"flex": {"when": {"min_backlog": 1}, "remote_queue_ahead": 2}}}],
                "tiers": {"priority": {"cap_weight": 2}, "flex": {"max_wait_seconds": 43200}}})
    assert view["steps"][1]["tiers"] == ["standard", "flex"]
    assert view["steps"][1]["tier_rules"] == {"flex": {"when": {"min_backlog": 1}, "remote_queue_ahead": 2}}
    assert view["steps"][1]["when"] == {"min_backlog": THRESHOLD}
    assert view["tiers"] == {"priority": {"cap_weight": "2"}, "flex": {"max_wait_seconds": 43200}}

    with pytest.raises(HTTPException) as exc:
        put({"steps": [{"engine_ids": ["local"], "tiers": ["standard"]}, {"engine_ids": ["modal_1"]}]})
    assert exc.value.status_code == 422
