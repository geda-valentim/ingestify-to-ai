"""
A remote attempt that ends while its call may still run: the provider is told to stop
it, once the executor has closed the attempt itself and as its last step. Whoever takes
over an attempt that is still open goes on with its key and its call.
"""

from datetime import datetime, timedelta

import pytest

from shared.engines import ledger
from shared.models import EngineUsage
from tests.test_remote_engine import TOKEN_ID, TOKEN_SECRET, place_remote, run, world  # noqa: F401
from workers.engines import remote
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.modal_apps import protocol


def _lost_connection():
    return type("ServiceError", (Exception,), {"__module__": "modal.exception"})("x")


def test_a_spawn_that_lost_its_answer_is_told_to_stop_and_the_next_one_has_another_key(world):
    item, usage_id = place_remote(world)
    account = world.fake.account(TOKEN_ID)
    account.spawn_lost = _lost_connection()
    assert run(world, usage_id) == "failed:TRANSIENT"
    first = account.spawned[0]["attempt_key"]
    assert account.state[protocol.cancel_entry(first)] is True
    assert world.usage(usage_id).status == "settled" and world.item(item).job_failures == 0

    world.tick(at=world.now + timedelta(minutes=2))
    again = world.item(item).usage_id
    assert again != usage_id and run(world, again) == "succeeded"
    second = account.spawned[1]["attempt_key"]
    assert second != first and protocol.cancel_entry(second) not in account.state


def _claimed_by_a_dead_worker(world, usage_id, key):
    ledger.claim_remote(usage_id, "dead:1", key, lambda db, u, e: None, session_factory=world.Session)
    with world.Session() as db:
        db.get(EngineUsage, usage_id).heartbeat_at = datetime.utcnow() - timedelta(minutes=3)
        db.commit()


def test_a_taken_over_attempt_without_a_call_spawns_under_its_key_and_is_not_told_to_stop(world):
    item, usage_id = place_remote(world)
    _claimed_by_a_dead_worker(world, usage_id, "attempt-r")
    account = world.fake.account(TOKEN_ID)
    assert run(world, usage_id) == "succeeded"
    assert [r["attempt_key"] for r in account.spawned] == ["attempt-r"]
    assert protocol.cancel_entry("attempt-r") not in account.state


def test_a_worker_that_lost_the_row_does_not_stop_the_attempt_of_the_new_holder(world, monkeypatch):
    item, usage_id = place_remote(world)
    account = world.fake.account(TOKEN_ID)
    account.spawn_lost = _lost_connection()
    build = protocol.build_request

    def taken_over(**kwargs):  # another worker took the row while this one was sending the media
        with world.Session() as db:
            db.get(EngineUsage, usage_id).holder = "other:1"
            db.commit()
        return build(**kwargs)

    monkeypatch.setattr(protocol, "build_request", taken_over)
    assert run(world, usage_id) == "failed:TRANSIENT"
    key = account.spawned[0]["attempt_key"]
    assert world.usage(usage_id).status == "spawning" and protocol.cancel_entry(key) not in account.state


def _stop_with(monkeypatch, stop):
    monkeypatch.setattr(ModalAdapter, "stopper", lambda self, key, call_id=None: stop)


def test_the_provider_is_told_to_stop_after_everything_else_the_attempt_leaves_behind(world, monkeypatch):
    item, usage_id = place_remote(world)
    job_id = world.item(item).job_id
    world.fake.account(TOKEN_ID).spawn_lost = _lost_connection()
    kicks, seen = [], []
    monkeypatch.setattr(remote.dispatch, "kick", lambda *_: kicks.append(1))

    def stop():
        seen.append((world.usage(usage_id).status, world.item(item).state,
                     world.redis.get_job_status(job_id)["status"], len(kicks)))
        # The item is free: whoever took it may finish while the provider is still being asked
        world.redis.set_job_status(job_id=job_id, job_type="main", status="completed", progress=100)
        raise RuntimeError("x")

    _stop_with(monkeypatch, stop)
    assert run(world, usage_id) == "failed:TRANSIENT"
    assert seen == [("settled", "waiting", "queued", 1)]
    assert world.redis.get_job_status(job_id)["status"] == "completed"


@pytest.mark.parametrize("module, step", [
    (remote, "_mark_engine"), (remote.ledger, "apply_job_change"), (remote.budget_watch, "check"),
    (remote.dispatch, "kick"),
], ids=lambda v: v if isinstance(v, str) else "")
def test_a_step_that_fails_after_the_close_does_not_leave_the_call_running(world, monkeypatch, module, step):
    item, usage_id = place_remote(world)
    world.fake.account(TOKEN_ID).spawn_lost = _lost_connection()
    stops = []
    _stop_with(monkeypatch, lambda: stops.append(world.usage(usage_id).status))

    def broken(*args, **kwargs):
        raise RuntimeError("this step failed")

    monkeypatch.setattr(module, step, broken)
    with pytest.raises(RuntimeError, match="this step failed"):
        run(world, usage_id)
    assert stops == ["settled"]


def test_an_attempt_that_could_not_be_closed_is_not_stopped(world, monkeypatch):
    item, usage_id = place_remote(world)
    world.fake.account(TOKEN_ID).spawn_lost = _lost_connection()
    stops = []
    _stop_with(monkeypatch, lambda: stops.append(1))

    def no_database(*args, **kwargs):
        raise RuntimeError("no database")

    monkeypatch.setattr(remote.ledger, "settle_failed", no_database)
    with pytest.raises(RuntimeError, match="no database"):
        run(world, usage_id)
    assert stops == [] and world.usage(usage_id).status == "spawning"  # the next holder goes on with it


def test_a_call_taken_over_past_its_deadline_is_stopped_and_not_sent_again(world):
    item, usage_id = place_remote(world)
    account = world.fake.account(TOKEN_ID)
    world.clock.now = (datetime.utcnow() - datetime(1970, 1, 1)).total_seconds()  # as the recorded deadline
    adapter = ModalAdapter({"slug": "modal_1"}, {"token_id": TOKEN_ID, "token_secret": TOKEN_SECRET},
                           modal_module=world.fake, clock=world.clock)
    call = adapter._runner().transcribe.spawn(protocol.build_request(
        attempt_key="attempt-o", media=b"ID3", suffix=".mp3", options={}, deadline_unix=world.clock.now + 600))
    _claimed_by_a_dead_worker(world, usage_id, "attempt-o")
    spawned = datetime.utcnow() - timedelta(minutes=9)
    ledger.record_call(usage_id, "dead:1", call.object_id, spawned, spawned + timedelta(minutes=5),
                       session_factory=world.Session)
    with world.Session() as db:
        db.get(EngineUsage, usage_id).heartbeat_at = datetime.utcnow() - timedelta(minutes=3)
        db.commit()

    assert run(world, usage_id) == "failed:TIMEOUT"
    assert len(account.spawned) == 1 and account.calls[call.object_id].cancelled


def _fails_once(monkeypatch, name):
    real, calls = getattr(remote.ledger, name), []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("no database")
        return real(*args, **kwargs)

    monkeypatch.setattr(remote.ledger, name, flaky)


def test_a_call_whose_id_could_not_be_recorded_is_stopped(world, monkeypatch, caplog):
    item, usage_id = place_remote(world)
    account = world.fake.account(TOKEN_ID)
    world.clock.now = (datetime.utcnow() - datetime(1970, 1, 1)).total_seconds()  # as the executor's
    _fails_once(monkeypatch, "record_call")
    with caplog.at_level("ERROR"):
        assert run(world, usage_id) == "failed:INTERNAL"
    assert "call fc-1 could not be recorded: no database" in caplog.text
    usage = world.usage(usage_id)
    assert usage.status == "settled" and world.item(item).state == "waiting"
    assert 0 <= usage.measured_seconds < 60 and 0 < usage.actual_usd < usage.reserved_usd
    assert account.calls["fc-1"].cancelled
    assert account.state[protocol.cancel_entry(account.spawned[0]["attempt_key"])] is True


def test_a_call_whose_attempt_could_not_be_closed_either_is_left_to_the_next_holder(world, monkeypatch):
    item, usage_id = place_remote(world)
    account = world.fake.account(TOKEN_ID)
    world.clock.now = 1_000.0  # when the fake container says it started
    _fails_once(monkeypatch, "record_call")
    _fails_once(monkeypatch, "settle_failed")
    with pytest.raises(RuntimeError, match="no database"):
        run(world, usage_id)
    key = account.spawned[0]["attempt_key"]
    assert not account.calls["fc-1"].cancelled and protocol.cancel_entry(key) not in account.state

    with world.Session() as db:
        db.get(EngineUsage, usage_id).heartbeat_at = datetime.utcnow() - timedelta(minutes=3)
        db.commit()
    assert run(world, usage_id) == "succeeded"
    assert len(account.spawned) == 1 and world.usage(usage_id).provider_call_id == "fc-1"
