"""
The settle split of a flex burst (spec 0025 CA15) end to end: worker-remote runs a
placed item through the fake `modal` of tests/test_remote_engine.py and settles it.
A flex item whose container already ran a previous item in the ledger is charged
from the later of its spawn and that item's end, with cost_basis "shared"; without
one, as measured, as before. The protocol and the Modal apps are unchanged.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from shared.config import get_settings
from shared.engines import pricing
from shared.models import EngineUsage
from tests._fake_modal import response_for
from tests.test_remote_engine import TOKEN_ID, place_remote, run, world  # noqa: F401 (world is a fixture)


@pytest.fixture
def tiers_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", True)


def _flex(world, usage_id):
    with world.Session() as db:
        db.get(EngineUsage, usage_id).service_tier = "flex"
        db.commit()


def _previous(world, ended_at):
    """The item the same container ran before, already settled"""
    with world.Session() as db:
        db.add(EngineUsage(kind="job", engine_id="eng-modal_1", feature="transcription", subject_type="job",
                           subject_id="previous", attempt=1, period_start=world.now.date(), status="settled",
                           outcome="succeeded", container_id="ta-container-1", exec_started_at=ended_at - timedelta(
                               seconds=50), exec_ended_at=ended_at, service_tier="flex", heartbeat_at=world.now))
        db.commit()


def _answer(world, spawn_unix):
    # Warm, queued: no cold start; it starts 5 s after the spawn and runs 100 s
    world.fake.account(TOKEN_ID).behaviour = lambda request: (2, response_for(
        request, started=spawn_unix + 5, cold=0.0, exec_seconds=100.0))


def test_a_flex_item_with_a_previous_item_on_its_container_settles_shared(world, tiers_on):  # noqa: F811
    item, usage_id = place_remote(world)
    _flex(world, usage_id)
    spawn_unix = world.clock.now
    _previous(world, datetime.utcfromtimestamp(spawn_unix + 3))
    _answer(world, spawn_unix)
    assert run(world, usage_id) == "succeeded"

    usage = world.usage(usage_id)
    rate = Decimal(str(usage.rate_usd_per_s))
    assert usage.cost_basis == "shared"
    expected = pricing.shared_seconds(float(usage.reported_seconds), float(usage.measured_seconds),
                                      usage.spawned_at, usage.exec_ended_at,
                                      datetime.utcfromtimestamp(spawn_unix + 3))
    assert usage.actual_usd == pricing.seconds_usd(expected, rate)
    assert usage.actual_usd >= pricing.seconds_usd(float(usage.reported_seconds), rate)  # S7


def test_a_flex_item_first_on_its_container_settles_as_measured(world, tiers_on):  # noqa: F811
    item, usage_id = place_remote(world)
    _flex(world, usage_id)
    _answer(world, world.clock.now)
    assert run(world, usage_id) == "succeeded"

    usage = world.usage(usage_id)
    rate = Decimal(str(usage.rate_usd_per_s))
    assert usage.cost_basis in ("measured", "reported")
    assert usage.actual_usd == pricing.settle_usd(float(usage.reported_seconds), float(usage.measured_seconds), rate)


def test_a_standard_item_with_a_previous_item_settles_as_before(world, tiers_on):  # noqa: F811
    item, usage_id = place_remote(world)
    spawn_unix = world.clock.now
    _previous(world, datetime.utcfromtimestamp(spawn_unix + 3))
    _answer(world, spawn_unix)
    assert run(world, usage_id) == "succeeded"

    usage = world.usage(usage_id)
    assert usage.cost_basis in ("measured", "reported")
    assert usage.actual_usd == pricing.settle_usd(float(usage.reported_seconds), float(usage.measured_seconds),
                                                  Decimal(str(usage.rate_usd_per_s)))
