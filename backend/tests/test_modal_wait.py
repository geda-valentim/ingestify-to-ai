"""
adapters.modal_wait (spec 0003, 4.11): once a call exists, a lost connection is waited
out on that same call, up to the attempt's deadline. Fake SDK, clock and sleep.
"""

import threading
from datetime import datetime, timedelta

import pytest

from tests._fake_modal import Clock, FakeCall, FakeModal, response_for, tripped
from tests.test_modal_adapter import TOKEN_ID, TOKEN_SECRET, context
from workers.engines import remote
from workers.engines.adapters import modal as modal_adapter
from workers.engines.adapters import modal_wait
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.base import EngineError, ErrorCode
from workers.engines.modal_apps import protocol

START = 1_000.0


def _lost(name="ServiceError", module="modal.exception", base=Exception):
    return type(name, (base,), {"__module__": module})("x")


DROPS = [
    _lost(), _lost("ConnectionError"), _lost("ServerDisconnectedError", "aiohttp.client_exceptions"),
    _lost("ClientPayloadError", "aiohttp.client_exceptions"), _lost("StreamTerminatedError", "grpclib.exceptions"),
    _lost("ClientConnectorError", "aiohttp.client_exceptions", OSError), ConnectionResetError("x"),
    _lost("ProtocolError", "h2.exceptions"), tripped(AttributeError("x")),
    tripped(AttributeError("x"), "grpclib.protocol", "asyncio.sslproto"),
]
ASKED_AGAIN = [*DROPS, _lost("ResourceExhaustedError"), _lost("InternalError")]


class Wait:
    """An adapter whose call answers, poll by poll, what `script` says: an error, or None (no output yet)"""

    def __init__(self, script, polls=None, drop_takes=0.0, **overrides):
        self.clock, self.fake, self.pauses, self.beats = Clock(start=START), FakeModal(), [], []
        self.account = self.fake.account(TOKEN_ID)
        self.account.behaviour = lambda request: (polls, response_for(request, started=START))
        self.script, self.drop_takes = iter(script), drop_takes  # seconds until a failed poll gives up
        self.account.on_poll = self._poll
        self.adapter = ModalAdapter({"id": "e", "slug": "m", "config": {}, "deployments": {}},
                                    {"token_id": TOKEN_ID, "token_secret": TOKEN_SECRET}, modal_module=self.fake,
                                    clock=self.clock, sleep=self._sleep)
        self.ctx, self.calls = context(heartbeat=self._beat, **overrides)

    def _poll(self, call):
        error = next(self.script)
        if error is not None:
            self.clock.now += self.drop_takes
            raise error
        self.clock.now += call.gets[-1]  # a poll without an output lasts its timeout

    def _sleep(self, seconds):
        self.pauses.append(seconds)
        self.clock.now += seconds

    def _beat(self):
        self.beats.append(self.clock.now)
        return True

    def execute(self, budget=600):
        return self.adapter.execute(media=b"a", suffix=".mp3", options={}, ctx=self.ctx, budget_seconds=budget)


def _stopped(wait, error):
    """Nothing is stopped by the wait itself; what the executor runs once the attempt is closed may do it"""
    assert not wait.account.calls["fc-1"].cancelled
    if error.on_settled:
        error.on_settled()
    return wait.account.calls["fc-1"].cancelled


@pytest.mark.parametrize("drop", ASKED_AGAIN, ids=lambda e: type(e).__name__)
def test_a_lost_connection_asks_the_same_call_again(drop):
    wait = Wait([drop, None, drop], polls=3)
    assert wait.execute().output["text"] == "olá mundo"
    assert len(wait.account.spawned) == 1 and len(wait.account.calls["fc-1"].gets) == 4
    assert wait.pauses == [1.0, 1.0]  # an answer in between starts the pauses over


def test_a_poll_that_fails_late_does_not_pause_past_the_deadline():
    wait = Wait(iter(_lost, None), drop_takes=45.0)
    with pytest.raises(EngineError) as raised:
        wait.execute(budget=60)
    assert raised.value.code == ErrorCode.TIMEOUT and wait.pauses == [1.0, 0.0]
    # Read when the deadline is noticed, before anything else is asked of the provider
    assert raised.value.usage.measured_seconds == 91


def test_the_pauses_grow_to_a_cap_and_the_heartbeat_goes_on():
    wait = Wait([_lost()] * 20, polls=20)
    wait.execute()
    assert wait.pauses[:6] == [1.0, 2.0, 4.0, 8.0, 10.0, 10.0] and max(wait.pauses) == modal_wait.MAX_PAUSE_SECONDS
    gaps = [b - a for a, b in zip([START, *wait.beats], wait.beats)]
    assert len(wait.beats) > 5 and max(gaps) < remote.LIVE_HOLDER_SECONDS / 2


@pytest.mark.parametrize("live", [False, True])
def test_a_connection_that_never_comes_back_ends_at_the_deadline(live):
    wait = Wait(iter(_lost, None), **({"on_segments": lambda segments: None} if live else {}))
    with pytest.raises(EngineError) as raised:
        wait.execute(budget=60)
    assert raised.value.code == ErrorCode.TIMEOUT and wait.clock.now == START + 60  # no pause goes past it
    assert len(wait.account.spawned) == 1 and _stopped(wait, raised.value)


@pytest.mark.parametrize("error, code, stopped", [
    (_lost("AuthError"), ErrorCode.AUTH, True), (_lost("InternalFailure"), ErrorCode.INTERNAL, False),
    (ValueError("x"), ErrorCode.INTERNAL, True), (_lost("OutputExpiredError"), ErrorCode.LOST, False),
    (_lost("FunctionTimeoutError"), ErrorCode.TIMEOUT, False), (_lost("RemoteError"), ErrorCode.INTERNAL, False),
], ids=lambda v: type(v).__name__)
def test_any_other_error_ends_the_wait_and_a_call_that_may_still_run(error, code, stopped):
    wait = Wait([_lost(), error], polls=2)
    with pytest.raises(EngineError) as raised:
        wait.execute()
    assert raised.value.code == code and wait.pauses == [1.0]
    assert _stopped(wait, raised.value) is stopped


def test_a_cancel_that_fails_is_logged_and_keeps_the_error(monkeypatch, caplog):
    wait = Wait([_lost("AuthError")], polls=1)

    def refuse(self, terminate_containers=False):
        raise _lost()

    monkeypatch.setattr(FakeCall, "cancel", refuse)
    with pytest.raises(EngineError) as raised:
        wait.execute()
    with caplog.at_level("WARNING"):
        raised.value.on_settled()
    assert raised.value.code == ErrorCode.AUTH and "Could not cancel call fc-1" in caplog.text


def test_a_provider_that_hangs_does_not_hold_the_executor(monkeypatch):
    wait, release, done = Wait([_lost("AuthError")], polls=1), threading.Event(), threading.Event()
    monkeypatch.setattr(modal_adapter, "STOP_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(wait.adapter, "cancel", lambda *_: (release.wait(10), done.set()))
    with pytest.raises(EngineError) as raised:
        wait.execute()
    raised.value.on_settled()
    assert not done.is_set()  # it came back with the request still under way, which goes on
    release.set()
    assert done.wait(10)


def test_an_answer_that_looks_like_a_lost_connection_ends_at_the_deadline():
    wait = Wait([], polls=0)  # the call is over: every poll answers at once
    wait.account.behaviour = lambda request: (0, ConnectionResetError("x"))
    with pytest.raises(EngineError) as raised:
        wait.execute(budget=60)
    assert raised.value.code == ErrorCode.TIMEOUT and len(wait.account.calls["fc-1"].gets) < 12


def test_a_closed_client_is_opened_again_for_the_same_call():
    wait = Wait([_lost("ClientClosed")], polls=1)
    assert wait.execute().output["text"] == "olá mundo"
    assert len(wait.fake.clients) == 2 and len(wait.account.spawned) == 1


def _resume(wait, monkeypatch, failures, deadline=600):
    """Resume a call an earlier worker left, whose first `failures` attachments lose the connection"""
    wait.adapter._runner().transcribe.spawn(wait_request())
    attach, failed = wait.adapter._call, []

    def call(call_id):
        if len(failed) < failures:
            failed.append(call_id)
            raise _lost()
        return attach(call_id)

    monkeypatch.setattr(wait.adapter, "_call", call)
    spawned_at = datetime.utcfromtimestamp(START)
    wait.ctx.deadline_at = spawned_at + timedelta(seconds=deadline) if deadline else None
    return wait.adapter.resume("fc-1", wait.ctx, spawned_at)


def wait_request():
    return protocol.build_request(attempt_key="attempt-1", media=b"a", suffix=".mp3", options={},
                                  deadline_unix=START + 600)


def test_a_resumed_attempt_waits_out_a_lost_connection_too(monkeypatch):
    wait = Wait([], polls=0)
    assert _resume(wait, monkeypatch, failures=3).output["text"] == "olá mundo"
    assert wait.pauses == [1.0, 2.0, 4.0] and len(wait.account.spawned) == 1


def test_without_a_deadline_a_lost_connection_is_not_waited_out(monkeypatch):
    wait = Wait([], polls=0)
    with pytest.raises(EngineError) as raised:
        _resume(wait, monkeypatch, failures=1, deadline=None)
    assert raised.value.code == ErrorCode.TRANSIENT and wait.pauses == []


@pytest.mark.parametrize("drop", DROPS, ids=lambda e: type(e).__name__)
def test_before_the_spawn_a_lost_connection_is_transient(drop):
    wait = Wait([])
    wait.account.spawn_error = drop
    with pytest.raises(EngineError) as raised:
        wait.execute()
    assert raised.value.code == ErrorCode.TRANSIENT and wait.pauses == [] and wait.calls["recorded"] == []


def test_a_client_closed_at_the_spawn_is_opened_again_to_stop_the_call():
    wait = Wait([])
    wait.account.spawn_lost = _lost("ClientClosed")
    with pytest.raises(EngineError) as raised:
        wait.execute()
    raised.value.on_settled()
    assert len(wait.fake.clients) == 2 and wait.account.state[protocol.cancel_entry("attempt-1")] is True


@pytest.mark.parametrize("drop", DROPS, ids=lambda e: type(e).__name__)
def test_every_lost_connection_at_the_spawn_stops_the_call_it_may_have_left(drop):
    wait = Wait([])
    wait.account.spawn_lost = drop
    with pytest.raises(EngineError) as raised:
        wait.execute()
    raised.value.on_settled()
    assert raised.value.code == ErrorCode.TRANSIENT
    assert wait.account.state[protocol.cancel_entry("attempt-1")] is True


def test_a_timeout_while_attaching_is_a_lost_connection(monkeypatch):
    wait = Wait([None])
    wait.account.behaviour = lambda request: (0, response_for(request))
    call = wait.adapter._runner().transcribe.spawn(protocol.build_request(
        attempt_key="attempt-1", media=b"a", suffix=".mp3", options={}, deadline_unix=START + 600))
    attach, failures = wait.adapter._call, [TimeoutError(), TimeoutError()]

    def flaky(call_id):
        if failures:
            raise failures.pop()
        return attach(call_id)

    monkeypatch.setattr(wait.adapter, "_call", flaky)
    wait.ctx.deadline_at = datetime.utcfromtimestamp(START + 600)
    assert wait.adapter.resume(call.object_id, wait.ctx, datetime.utcfromtimestamp(START)).output["text"]
    assert wait.pauses == [1.0, 2.0]


def test_a_stop_that_cannot_be_written_is_logged_and_keeps_the_error(monkeypatch, caplog):
    wait = Wait([])
    wait.account.spawn_error = _lost()

    def refuse():
        raise _lost("ConnectionError")

    monkeypatch.setattr(wait.adapter, "_state", refuse)
    with pytest.raises(EngineError) as raised:
        wait.execute()
    with caplog.at_level("WARNING"):
        raised.value.on_settled()
    assert raised.value.code == ErrorCode.TRANSIENT and "Could not flag attempt attempt-1" in caplog.text
