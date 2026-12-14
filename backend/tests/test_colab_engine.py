"""
The colab engine end to end (spec 0026, PR2: CA4-CA14, CA16), with a fake Colab transport
whose kernel runs the real colab_runner over fake Florence passes. The world of
tests/test_remote_vision.py: vision items through the real dispatcher, the real
ledger, remote_vision.finish and the sweeper; a fake clock drives the session's rules.
"""

import re
import time
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from shared import service_tiers
from shared.config import get_settings
from shared.engines import colab, dispatch, routing, sealing
from shared.models import Engine, EngineUsage, FeatureRoute, Job, JobDispatch, JobStatus
from tests._engines_world import ROOT
from tests.test_remote_vision import LOCAL, PNG, world  # noqa: F401  (fixture)
from workers.engines import colab_runner, colab_session, executors, florence_core, remote, sweeper
from workers.engines.adapters import colab as colab_adapter
from workers.engines.adapters.colab import ColabAdapter, Handle, SessionLost

COLAB = "eng-colab_1"
CREDS = {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "GOCSPX-secretvalue01",
         "refresh_token": "1//0refresh-token-value-0123456789"}
T4 = {"gpu_type": "T4", "workers": 1, "executions_per_worker": 1}
NOT_LOCAL = [{"engine_id": LOCAL, "until": None}]


# --- fakes ----------------------------------------------------------------------------------------


def fake_describe(backend, processor, model, path, task, **common):
    return {"description": "a cat on a mat", "task": task, "width": 4, "height": 3, "duration_ms": 400}


def fake_ocr(backend, processor, model, path, **common):
    if Path(path).read_bytes().startswith(b"BIG"):
        raise florence_core.ImageTooLarge("Image exceeds maximum pixels")
    return {"text": "HELLO", "lines": [{"text": "HELLO", "quad_box": [0, 0, 4, 0, 4, 1, 0, 1], "bbox": [0, 0, 4, 1]}],
            "width": 4, "height": 3, "duration_ms": 400}


class Clock:
    def __init__(self, base: datetime):
        self.base, self.t = base, 0.0

    def time(self):
        return 1_000_000.0 + self.t

    def utcnow(self):
        return self.base + timedelta(seconds=self.t)

    def mono(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class FakeTransport:
    """The Colab account: assignments, a kernel that runs colab_runner, and `colab usage`"""
    cli = False

    def __init__(self, clock):
        self.clock = clock
        self.assigned_set = set()
        self.calls = []
        self.fail_next = None
        self.block_seconds = 4.0  # how long a block takes on the fake clock
        self.balance, self.rate, self.count = 500.0, 1.32, 1
        self.model = {"backend": None, "processor": None, "model": None, "torch_dtype": "fp16", "device": "cuda",
                      "info": {"gpu": "Tesla T4", "torch": "2.9.0", "compute_type": "float16"}}

    def assign(self, name, nbh, gpu):
        self.calls.append(("assign", name, gpu))
        endpoint = f"ep-{name}"
        self.assigned_set.add(endpoint)
        return Handle(name=name, nbh=nbh, endpoint=endpoint, url="https://x", token="tok",
                      token_expires_unix=time.time() + 3600)

    def find(self, nbh, gpu):
        return None

    def assigned(self):
        return set(self.assigned_set)

    def refresh(self, handle):
        return handle.endpoint in self.assigned_set

    def connect(self, handle):
        self.calls.append(("connect", handle.name))
        handle.runtime, handle.kernel_id = object(), handle.kernel_id or "kernel-1"

    def execute(self, handle, code, timeout):
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            self.calls.append(("execute-failed", handle.name))
            raise error
        if "_icr.load()" in code:
            self.calls.append(("bootstrap", handle.name))
            assert all(pin in code for pin in colab_adapter.PINS)
            return {"bootstrap": {"loaded": True, "fingerprint": colab_adapter.fingerprint(), "gpu": "Tesla T4",
                                  "torch": "2.9.0", "load_seconds": 20}}
        if "run_encoded(" in code:
            block = colab_runner.decode(re.search(r"run_encoded\('([^']+)'\)", code).group(1))
            self.calls.append(("block", handle.name, len(block["items"])))
            ticks = iter(range(10_000))
            result = colab_runner.process_block(block, model=self.model, core=florence_core,
                                                describe=fake_describe, ocr=fake_ocr,
                                                clock=lambda: float(next(ticks)))
            self.clock.advance(self.block_seconds)
            return result
        self.calls.append(("ping", handle.name))
        return {"loaded": True, "fingerprint": colab_adapter.fingerprint()}

    def disconnect(self, handle):
        handle.runtime = None

    def unassign(self, handle):
        endpoint = handle.endpoint if isinstance(handle, Handle) else handle
        self.calls.append(("unassign", endpoint))
        self.assigned_set.discard(endpoint)

    def usage(self):
        self.calls.append(("usage",))
        return self.balance, self.rate, self.count

    def named(self, kind):
        return [c for c in self.calls if c[0] == kind]


# --- the world ------------------------------------------------------------------------------------


@pytest.fixture
def cw(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", True)
    clock = Clock(world.now)
    transport = FakeTransport(clock)

    def factory(engine, creds):
        adapter = ColabAdapter(remote.snapshot(engine), creds)
        adapter.transport = transport
        return adapter

    world.clock2, world.transport = clock, transport
    world.manager = colab_session.Manager(COLAB, session_factory=world.Session, redis_client=world.redis,
                                          celery=world.celery, adapter_factory=factory, clock=clock.time,
                                          utcnow=clock.utcnow, monotonic=clock.mono, holder="test-holder")
    add_colab(world)
    set_route(world)
    return world


def add_colab(world, limit_usd="20", **colab_config):
    config = {"features": {"vision": dict(T4)},
              "colab": {"start_min_items": 3, "block_max_items": 4, "start_max_wait_seconds": 900,
                        "idle_stop_seconds": 120, **colab_config}}
    blob, kid = sealing.seal(CREDS, world.public, COLAB)
    with world.Session() as db:
        db.add(Engine(id=COLAB, slug="colab_1", display_name="Colab 1", adapter_type="colab", config=config,
                      deployments={}, status="active", health="healthy", credentials_sealed=blob,
                      credentials_key_id=kid, credentials_masked={},
                      credentials_updated_at=datetime.utcnow() - timedelta(hours=1),
                      limit_usd=Decimal(limit_usd), min_remaining_usd=Decimal("0")))
        db.commit()


def set_route(world, tiers=("flex",)):
    with world.Session() as db:
        row = db.get(FeatureRoute, "vision") or FeatureRoute(feature="vision", version=0)
        row.steps = [{"engine_ids": [LOCAL], "group_strategy": "priority", "position": 1},
                     {"engine_ids": [COLAB], "group_strategy": "priority", "position": 2, "tiers": list(tiers),
                      "when": {"min_backlog": 1}}]
        row.state, row.remote_allowed_for = "active", "admins"
        row.version = (row.version or 0) + 1
        db.merge(row)
        db.commit()
    world.dispatcher_alive()
    dispatch.reset_caches()


def add_item(world, operation="ocr", tier="flex", data=PNG, wait=0):
    job_id = str(uuid4())
    directory = world.tmp / "images" / job_id
    directory.mkdir(parents=True)
    (directory / "img.png").write_bytes(data)
    with world.Session() as db:
        db.add(Job(id=job_id, user_id=ROOT, filename="img.png", name="img.png", job_type="MAIN",
                   status=JobStatus.PENDING, source_type="image"))
        payload = dispatch.vision_payload(job_id=job_id, operation=operation, image_path=str(directory / "img.png"),
                                          task=None, today_queue=get_settings().vision_queue)
        d = JobDispatch(feature="vision", subject_type="job", subject_id=job_id, job_id=job_id, user_id=ROOT,
                        remote_allowed=True, state="waiting", payload=payload, exclude_engines=list(NOT_LOCAL),
                        service_tier=tier, priority=service_tiers.priority_of(tier),
                        enqueued_at=world.clock2.utcnow() - timedelta(seconds=wait), updated_at=world.now)
        db.add(d)
        db.commit()
        return d.id, job_id


def tick(world):
    return world.tick(at=world.clock2.utcnow())


def usages(world, kind="job"):
    with world.Session() as db:
        rows = db.query(EngineUsage).filter(EngineUsage.engine_id == COLAB, EngineUsage.kind == kind).all()
        for r in rows:
            db.expunge(r)
        return rows


def record(world):
    return colab.read_session(world.redis.client, COLAB)


# --- placement limit and validation ---------------------------------------------------------------


def test_capacity_is_the_block_only_while_a_session_is_warm(cw):
    redis = cw.redis.client
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        assert colab.placement_limit(engine.id, engine.config, redis) == 0  # CA4: no session, nothing reserved
        colab.write_session(redis, COLAB, {"name": "ingestify-colab_1-x", "state": "starting"})
        assert colab.placement_limit(engine.id, engine.config, redis) == 0
        colab.write_session(redis, COLAB, {"name": "ingestify-colab_1-x", "state": "ready"})
        assert colab.placement_limit(engine.id, engine.config, redis) == 4
        stale = colab.read_session(redis, COLAB)
        stale["heartbeat"] = time.time() - colab.HEARTBEAT_FRESH_SECONDS - 1
        redis.set(colab.SESSION_KEY.format(engine_id=COLAB), __import__("json").dumps(stale))
        assert colab.placement_limit(engine.id, engine.config, redis) == 0  # a dead manager's "ready"


def test_items_wait_in_the_backlog_while_no_session_is_warm(cw):
    item, _ = add_item(cw)
    assert tick(cw).placed == []
    d = cw.item(item)
    assert d.state == "waiting" and d.unplaceable_since is None  # "full": transient, it waits
    assert cw.transport.calls == []


def test_the_colab_config_is_validated():
    from shared.engines.capacity import CapacityError, validate_engine_config
    assert validate_engine_config("colab", {"features": {"vision": dict(T4)}}) == []
    for config, error in [({"features": {"transcription": dict(T4)}}, "cannot run transcription"),
                          ({"features": {"vision": {**T4, "gpu_type": "A100"}}}, "gpu_type"),
                          ({"features": {"vision": {**T4, "workers": 2}}}, "one session"),
                          ({"features": {"vision": dict(T4)}, "colab": {"block_max_items": 0}}, "block_max_items"),
                          ({"features": {"vision": dict(T4)}, "colab": {"bogus": 1}}, "bogus"),
                          ({"features": {"vision": dict(T4)}, "colab": {"max_session_seconds": 600}},
                           "opening plus one full block")]:
        with pytest.raises(CapacityError, match=error):
            validate_engine_config("colab", config)


def test_a_colab_engine_holds_one_worker_remote_thread_and_needs_no_deploy(cw):
    with cw.Session() as db:
        steps = db.get(FeatureRoute, "vision").steps
        assert routing.remote_capacity(db, steps, feature="vision") == 1
        engine = db.get(Engine, COLAB)
        assert routing.remote_problems(engine, "vision", remote.expected_fingerprint) == []
    assert executors.get("colab").deploy_state(None, "vision", None) == "deployed"


def test_the_reservation_is_a_share_of_the_session_rate(cw):
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        rate = colab.rate_usd_per_s(engine.config)
        assert rate == (Decimal("1.32") * Decimal("0.10") / 3600).quantize(Decimal("0.0000000001"), "ROUND_UP")
        estimate = executors.get("colab").estimate(engine, None, SimpleNamespace(payload={"units": {"images": 1}}))
        assert Decimal("0") < estimate < Decimal("0.001")
        assert colab.limit_usd({"colab": {"monthly_cu": 200}}) == Decimal("20.000000")


# --- opening (CA4, CA5, CA12) ----------------------------------------------------------------------


def test_ca4_ca5_no_session_below_start_min_items_and_young_items(cw):
    add_item(cw), add_item(cw)  # 2 < start_min_items=3
    cw.manager.cycle()
    assert cw.transport.named("assign") == [] and record(cw) is None


def test_ca5_the_session_opens_at_start_min_items(cw):
    for _ in range(3):
        add_item(cw)
    cw.manager.cycle()
    [(_, name, gpu)] = cw.transport.named("assign")
    assert name.startswith("ingestify-colab_1-") and gpu == "T4"
    assert cw.transport.named("bootstrap") and record(cw)["state"] == "ready"
    owned = colab.read_owned(cw.redis.client, COLAB)
    assert list(owned) == [name] and owned[name]["endpoint"] == f"ep-{name}"


def test_ca5_the_session_opens_when_the_oldest_item_waited_start_max_wait(cw):
    add_item(cw, wait=899)
    cw.manager.cycle()
    assert cw.transport.named("assign") == []
    cw.clock2.advance(2)
    cw.manager.cycle()
    assert len(cw.transport.named("assign")) == 1


def test_standard_items_never_open_a_session(cw):
    for _ in range(5):
        add_item(cw, tier="standard", wait=3600)
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_ca12_no_session_once_the_budget_is_used(cw):
    for _ in range(3):
        add_item(cw)
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        engine.provider_reported_usd = Decimal("20")
        from shared.engines import budget
        engine.provider_reported_period = budget.period_start(engine, cw.clock2.utcnow())
        db.commit()
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_no_session_with_service_tiers_off(cw, monkeypatch):
    for _ in range(3):
        add_item(cw)
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", False)
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_a_failed_opening_backs_off_and_marks_the_engine_unavailable(cw):
    class Busy(Exception):
        pass
    Busy.__name__ = "TooManyAssignmentsError"
    for _ in range(3):
        add_item(cw)
    original = cw.transport.assign
    cw.transport.assign = lambda *a: (_ for _ in ()).throw(Busy("412"))
    cw.manager.cycle()
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        assert engine.health == "unhealthy" and engine.health_reason.startswith("COLAB_UNAVAILABLE CAPACITY")
        assert (engine.health_until - cw.clock2.utcnow()).total_seconds() == pytest.approx(900, abs=2)
    assert record(cw) is None and colab.read_owned(cw.redis.client, COLAB) == {}
    cw.transport.assign = original
    cw.manager.cycle()
    assert cw.transport.named("assign") == []  # still backing off


# --- blocks (CA6, CA9, CA11, CA14) -----------------------------------------------------------------


def open_session(world, n=3, **kwargs):
    items = [add_item(world, **kwargs) for _ in range(n)]
    world.manager.cycle()
    assert record(world)["state"] == "ready"
    return items


def test_ca6_items_run_in_blocks_with_one_remote_execution_each(cw):
    items = open_session(cw, n=6)
    tick(cw)
    assert cw.in_flight(COLAB) == 4  # the block capacity
    cw.manager.cycle()
    assert cw.transport.named("block") == [("block", cw.transport.named("assign")[0][1], 4)]
    tick(cw)
    cw.manager.cycle()
    assert [c[2] for c in cw.transport.named("block")] == [4, 2]
    for item, job_id in items:
        assert cw.item(item).state == "done" and cw.job(job_id).status == JobStatus.COMPLETED
        result = cw.redis.get_job_result(job_id)
        assert result["ok"] is True and result["text"] == "HELLO"
        # CA14: the same model and revision as the local worker and Modal
        assert result["model"]["model_id"] == florence_core.MODEL_ID
        assert result["model"]["revision"] == florence_core.MODEL_REVISION
        assert result["model"]["device"] == "colab:T4"
    for u in usages(cw):
        assert u.status == "settled" and u.outcome == "succeeded" and u.cost_basis == "shared"
        assert u.container_id.startswith("ingestify-colab_1-") and u.provider_call_id.endswith(("#1", "#2"))


def test_ca9_an_item_that_fails_in_the_block_fails_alone(cw):
    good = [add_item(cw) for _ in range(2)]
    bad = add_item(cw, data=b"BIG" + PNG)
    cw.manager.cycle()
    tick(cw)
    cw.manager.cycle()
    for item, job_id in good:
        assert cw.job(job_id).status == JobStatus.COMPLETED
    item, job_id = bad
    assert cw.job(job_id).status == JobStatus.FAILED and cw.item(item).state == "failed"
    status = cw.redis.get_job_status(job_id)
    assert status["status"] == "failed"
    failed = [u for u in usages(cw) if u.outcome == "failed"]
    assert len(failed) == 1 and failed[0].error_code == "IMAGE_TOO_LARGE" and failed[0].cost_basis == "shared"
    with cw.Session() as db:
        assert db.get(Engine, COLAB).health == "healthy"  # the image's fault, not the engine's


def test_ca11_items_and_idle_tail_add_up_to_the_session_time(cw):
    open_session(cw, n=4)
    cw.clock2.advance(30)  # the opening and a gap: idle
    tick(cw)
    cw.manager.cycle()  # one block of 4 (4 s on the fake clock)
    rows = usages(cw)
    total_items = sum(Decimal(str(u.actual_usd)) for u in rows)
    shares = [Decimal(str(u.measured_seconds)) for u in rows]
    assert sum(shares) == pytest.approx(Decimal("4"), abs=Decimal("0.01"))  # the block's time, shared
    cw.clock2.advance(121)
    cw.manager.cycle()  # idle_stop_seconds: stopped
    [tail] = usages(cw, kind="idle_tail")
    rate = Decimal(str(tail.rate_usd_per_s))
    billed = Decimal(str(tail.units["session_seconds"]))
    assert billed == pytest.approx(Decimal("155"), abs=Decimal("1"))
    assert total_items + Decimal(str(tail.actual_usd)) == colab.round_up(billed * rate)
    assert tail.cost_basis == "shared" and tail.container_id.startswith("ingestify-colab_1-")
    assert tail.status == "settled" and tail.subject_id is None


# --- stopping (CA7, CA8) ---------------------------------------------------------------------------


def test_ca7_the_session_stops_after_idle_stop_seconds(cw):
    open_session(cw)
    tick(cw)
    cw.manager.cycle()
    cw.clock2.advance(119)
    cw.manager.cycle()
    assert cw.transport.named("unassign") == []
    cw.clock2.advance(2)
    cw.manager.cycle()
    [(_, endpoint)] = cw.transport.named("unassign")
    assert endpoint.startswith("ep-ingestify-colab_1-")
    assert record(cw) is None and colab.read_owned(cw.redis.client, COLAB) == {}
    assert cw.manager.handle is None


def test_ca7_the_session_stops_before_max_session_and_a_new_one_opens(cw):
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        engine.config = {**engine.config, "colab": {**engine.config["colab"], "max_session_seconds": 3600}}
        db.commit()
    open_session(cw)
    tick(cw)
    cw.manager.cycle()
    for _ in range(3):
        add_item(cw)
    cw.clock2.advance(3600 - colab.block_deadline_seconds({"colab": {"block_max_items": 4}}, 4))
    cw.manager.cycle()  # stops: not enough room left for a whole block
    assert len(cw.transport.named("unassign")) == 1
    cw.manager.cycle()  # the queue is still there: a new session
    assert len(cw.transport.named("assign")) == 2


def test_ca8_only_sessions_with_this_engines_prefix_are_ever_stopped(cw):
    adapter = ColabAdapter({"id": COLAB, "slug": "colab_1", "config": {}}, CREDS)
    assert adapter.owns("ingestify-colab_1-202612141200")
    assert not adapter.owns("radar-experiment") and not adapter.owns("ingestify-colab_10-202612141200")
    assert not adapter.owns("ingestify-other-202612141200")
    cw.manager.adapter = adapter
    adapter.transport = cw.transport
    assert cw.manager._unassign(Handle(name="radar-experiment", nbh="", endpoint="ep-radar")) is False
    assert cw.transport.named("unassign") == []


def test_ca8_recovery_stops_only_owned_sessions_and_never_others(cw):
    redis = cw.redis.client
    cw.transport.assigned_set |= {"ep-radar", "ep-orphan"}
    colab.write_owned(redis, COLAB, "ingestify-colab_1-202612140900",
                      {"nbh": str(uuid4()), "endpoint": "ep-orphan", "started_at": cw.clock2.utcnow().isoformat(),
                       "rate": "0.0000366667"})
    colab.write_owned(redis, COLAB, "radar-session", {"nbh": "", "endpoint": "ep-radar"})
    cw.clock2.advance(60)
    cw.manager.cycle()
    assert cw.transport.named("unassign") == [("unassign", "ep-orphan")]
    assert "ep-radar" in cw.transport.assigned_set
    [tail] = usages(cw, kind="idle_tail")
    assert tail.container_id == "ingestify-colab_1-202612140900"
    assert tail.measured_seconds == pytest.approx(60, abs=1)


def test_ca8_the_cli_transport_stops_one_session_by_name_never_all(tmp_path):
    seen = []

    def runner(args, env, **kwargs):
        seen.append((args, env))
        adc = Path(env["GOOGLE_APPLICATION_CREDENTIALS"])
        assert adc.stat().st_mode & 0o777 == 0o600  # CA16: owner-only, for the call only
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    transport = colab_adapter.CliTransport(CREDS, str(tmp_path / "state"), runner=runner)
    transport.unassign(Handle(name="ingestify-colab_1-x", nbh="", endpoint="ep"))
    [(args, env)] = seen
    assert args[-3:] == ["stop", "-s", "ingestify-colab_1-x"] and "--all" not in args
    assert "--auth" in args and args[args.index("--auth") + 1] == "adc"
    assert not Path(env["GOOGLE_APPLICATION_CREDENTIALS"]).exists()  # deleted after the call


# --- losing the session (CA10) ---------------------------------------------------------------------


def test_ca10_items_without_a_result_go_back_to_the_backlog(cw):
    items = open_session(cw)
    tick(cw)
    cw.transport.fail_next = SessionLost("Connection was lost.")
    cw.manager.cycle()
    for item, job_id in items:
        d = cw.item(item)
        assert d.state == "waiting" and d.job_failures == 0  # not counted
        assert cw.job(job_id).status == JobStatus.PENDING
    for u in usages(cw):
        assert u.status == "settled" and u.outcome == "failed" and u.error_code == "TRANSIENT"
        assert Decimal(str(u.actual_usd)) == 0  # uncharged: the time is the session's (idle_tail)
    # one reconnect (ping) succeeded: the session goes on and runs them again
    assert cw.transport.named("ping") and cw.manager.handle is not None
    cw.clock2.advance(61)  # the 1-minute exclusion of a transient engine error
    tick(cw)
    cw.manager.cycle()
    assert all(cw.item(item).state == "done" for item, _ in items)


def test_ca10_a_lost_session_that_cannot_reconnect_is_stopped(cw):
    items = open_session(cw)
    tick(cw)
    cw.transport.fail_next = SessionLost("Kernel dead before the code finished.")
    cw.transport.connect = lambda handle: (_ for _ in ()).throw(SessionLost("gone"))
    cw.manager.cycle()
    assert len(cw.transport.named("unassign")) == 1 and cw.manager.handle is None
    assert all(cw.item(item).state == "waiting" for item, _ in items)


def test_ca10_rows_of_a_dead_manager_are_requeued_by_the_sweeper(cw):
    items = open_session(cw)
    tick(cw)
    # The manager claimed the block and died: rows running, heartbeats stopped
    ids = cw.manager.reserved_ids(10)
    claimed = cw.manager._claim(ids)
    for usage_id in claimed:
        from shared.engines import ledger
        ledger.record_call(usage_id, "test-holder", "ingestify-colab_1-x#1", cw.clock2.utcnow(),
                           cw.clock2.utcnow() + timedelta(seconds=300), session_factory=cw.Session)
    later = cw.clock2.utcnow() + timedelta(seconds=sweeper.REMOTE_SILENT_SECONDS + 5)
    with cw.Session() as db:
        db.query(EngineUsage).filter(EngineUsage.id.in_(claimed)).update(
            {"heartbeat_at": cw.clock2.utcnow()}, synchronize_session=False)
        db.commit()
    sweeper.sweep(celery=cw.celery, session_factory=cw.Session, now=later, redis_client=cw.redis)
    sent = [s.args[0] for s in cw.celery.named(remote.EXECUTE_TASK)]
    assert set(sent) == set(claimed)
    for usage_id in claimed:
        assert remote.run(usage_id, session_factory=cw.Session, celery=cw.celery, redis_client=cw.redis,
                          now=lambda: later) == "requeued:colab"
    for item, _ in items:
        assert cw.item(item).state == "waiting"


def test_an_unclaimed_reservation_is_left_to_the_manager(cw):
    open_session(cw)
    tick(cw)
    [usage_id, *_] = cw.manager.reserved_ids(10)
    assert remote.run(usage_id, session_factory=cw.Session, celery=cw.celery,
                      redis_client=cw.redis) == "queued:colab"
    assert cw.usage(usage_id).status == "reserved"


def test_stopping_gives_back_the_reservations_nobody_claimed(cw):
    items = open_session(cw)
    tick(cw)
    with cw.Session() as db:
        db.get(Engine, COLAB).status = "paused"
        db.commit()
    cw.manager.cycle()  # the engine is paused: stopped
    assert cw.manager.handle is None
    for item, _ in items:
        assert cw.item(item).state == "waiting"
    assert {u.status for u in usages(cw)} == {"released"}


# --- usage (CA13) ------------------------------------------------------------------------------------


def test_ca13_balance_drops_count_only_while_our_session_ran(cw):
    record_usage = colab_session.record_usage
    now = cw.clock2.utcnow()
    record_usage(COLAB, 500.0, 0.0, 0, ours=False, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now)
    record_usage(COLAB, 499.0, 1.32, 1, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now,
                 live=True)
    record_usage(COLAB, 497.0, 2.64, 2, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now)
    record_usage(COLAB, 496.0, 1.0, 1, ours=False, our_rate=Decimal("1.32"), session_factory=cw.Session, now=now)
    tracked = record_usage(COLAB, 696.0, 0.0, 0, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session,
                           now=now)  # the monthly renewal: never a negative spend
    assert Decimal(tracked["consumed_cu"]) == Decimal("2.0")  # 1 alone + 2 x half (shared by rate)
    assert tracked["cu_per_hour"] == "1.32"
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        assert engine.provider_reported_usd == Decimal("0.200000")
        assert colab.cu_per_hour(engine.config) == Decimal("1.32")
    adapter = ColabAdapter(remote.snapshot(engine), CREDS)
    assert adapter.provider_spend(engine.provider_reported_period, None) == Decimal("0.200000")


def test_ca13_usage_is_read_every_10_minutes_with_a_session_and_hourly_without(cw):
    cw.manager.cycle()
    assert len(cw.transport.named("usage")) == 1
    cw.clock2.advance(601)
    cw.manager.cycle()
    assert len(cw.transport.named("usage")) == 1  # no session: hourly
    open_session(cw)
    assert len(cw.transport.named("usage")) == 2  # a fresh baseline at the opening
    with cw.Session() as db:
        db.get(Engine, COLAB).config = {**db.get(Engine, COLAB).config,
                                        "colab": {**db.get(Engine, COLAB).config["colab"], "idle_stop_seconds": 3600}}
        db.commit()
    cw.clock2.advance(601)
    cw.manager.cycle()
    assert len(cw.transport.named("usage")) == 3  # with a session: every 10 minutes
    assert cw.manager.handle is not None


def test_an_empty_balance_exhausts_the_engine_until_the_period_ends(cw):
    colab_session.record_usage(COLAB, 0.0, 0.0, 0, ours=False, our_rate=Decimal("1.32"), session_factory=cw.Session,
                               now=cw.clock2.utcnow())
    with cw.Session() as db:
        assert db.get(Engine, COLAB).health == "exhausted"


# --- credentials (CA16) ------------------------------------------------------------------------------


def test_ca16_the_credentials_are_sealed_and_never_shown(cw):
    from shared.engines import store
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        assert CREDS["refresh_token"].encode() not in engine.credentials_sealed
        engine = store.set_credentials(db, engine, dict(CREDS), public_key=cw.public, version=None,
                                       actor_user_id=None, auth_method="cli")
        assert set(engine.credentials_masked) == {"client_id", "client_secret", "refresh_token", "fingerprint"}
        assert CREDS["refresh_token"] not in str(engine.credentials_masked)
        assert CREDS["client_secret"] not in str(engine.credentials_masked)
    with pytest.raises(Exception, match="credentials need"):
        with cw.Session() as db:
            store.set_credentials(db, db.get(Engine, COLAB), {"token_id": "x"}, public_key=cw.public, version=None,
                                  actor_user_id=None, auth_method="cli")


def test_ca16_an_adapter_without_every_credential_field_is_refused():
    from workers.engines.base import EngineError
    with pytest.raises(EngineError, match="refresh_token"):
        ColabAdapter({"id": COLAB, "slug": "colab_1", "config": {}}, {"client_id": "a", "client_secret": "b"})


def test_test_connection_reads_the_account_without_opening_a_session(cw):
    adapter = ColabAdapter({"id": COLAB, "slug": "colab_1", "config": {}}, CREDS)
    adapter.transport = cw.transport
    report = adapter.test_connection()
    assert report.ok and "500.0 CU" in report.detail and cw.transport.named("assign") == []
    cw.transport.balance = 0
    assert adapter.test_connection().code == "QUOTA_EXHAUSTED"


# --- review follow-ups ---------------------------------------------------------------------------


def test_the_lease_is_renewed_while_a_session_opens_and_a_lost_lease_leaves_it(cw, monkeypatch):
    for _ in range(3):
        add_item(cw)
    renewals = []
    original_lease = cw.manager.lease
    monkeypatch.setattr(colab_session, "HEARTBEAT_SECONDS", 0.01)
    real_execute = cw.transport.execute

    def slow_bootstrap(handle, code, timeout):
        if "_icr.load()" in code:
            time.sleep(0.1)  # the beat renews the lease meanwhile
        return real_execute(handle, code, timeout)
    cw.transport.execute = slow_bootstrap
    cw.manager.lease = lambda: renewals.append(1) or original_lease()
    engine = cw.manager._engine()
    cw.manager._build_adapter(engine)
    assert cw.manager.open(engine) is True
    assert len(renewals) >= 2 and record(cw)["state"] == "ready"


def test_an_opening_whose_lease_went_elsewhere_is_left_to_the_new_holder(cw):
    for _ in range(3):
        add_item(cw)
    cw.manager.cycle()  # builds the adapter, opens
    cw.manager._stop_session(cw.manager._engine(), "reset", backoff=False)
    cw.manager.lease = lambda: False
    assert cw.manager.open(cw.manager._engine()) is False
    assert cw.manager.handle is None
    first, second = [c[1] for c in cw.transport.named("assign")]
    assert cw.transport.named("unassign") == [("unassign", f"ep-{first}")]  # the second is never stopped here
    assert list(colab.read_owned(cw.redis.client, COLAB)) == [second]  # owned: its new holder decides


def test_the_idle_tail_never_charges_items_again_when_the_snapshot_is_stale(cw):
    open_session(cw, n=4)
    tick(cw)
    cw.manager.cycle()
    paid = sum(Decimal(str(u.actual_usd)) for u in usages(cw))
    assert paid > 0
    cw.manager.attributed_usd = Decimal("0")  # as if the manager died before writing its snapshot
    cw.clock2.advance(121)
    cw.manager.cycle()
    [tail] = usages(cw, kind="idle_tail")
    assert paid + Decimal(str(tail.actual_usd)) == Decimal(tail.units["billed_usd"])


def test_images_too_large_for_a_block_never_open_a_session(cw):
    for _ in range(3):
        item, _ = add_item(cw)
        with cw.Session() as db:
            db.get(JobDispatch, item).media_bytes = 20 * 1024 * 1024
            db.commit()
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_a_takeover_never_requeues_a_cancelled_or_completed_job(cw):
    (item1, job1), (item2, job2), (item3, job3) = open_session(cw)
    tick(cw)
    from shared.engines import ledger
    for usage_id in cw.manager._claim(cw.manager.reserved_ids(10)):
        ledger.record_call(usage_id, "test-holder", "ingestify-colab_1-x#1", cw.clock2.utcnow(),
                           cw.clock2.utcnow() + timedelta(seconds=300), session_factory=cw.Session)
    with cw.Session() as db:
        rows = {u.job_id: u.id for u in db.query(EngineUsage).filter(EngineUsage.engine_id == COLAB,
                                                                      EngineUsage.status == "running")}
        db.get(Job, job1).status = JobStatus.CANCELLED
        db.get(Job, job2).status = JobStatus.COMPLETED
        db.commit()
    when = cw.clock2.utcnow() + timedelta(seconds=200)

    def run(job):
        return remote.run(rows[job], session_factory=cw.Session, celery=cw.celery, redis_client=cw.redis,
                          now=lambda: when)
    assert run(job1) == "cancelled:colab" and cw.job(job1).status == JobStatus.CANCELLED
    assert run(job2) == "succeeded:colab" and cw.job(job2).status == JobStatus.COMPLETED
    assert run(job3) == "requeued:colab" and cw.item(item3).state == "waiting"
    assert cw.item(item1).state == "done" and cw.item(item2).state == "done"


def test_a_live_session_stops_before_its_unbooked_time_overruns_the_budget(cw):
    open_session(cw)
    with cw.Session() as db:
        db.get(Engine, COLAB).limit_usd = Decimal("0.01")
        db.commit()
    cw.clock2.advance(300)  # about US$ 0.011 accrued at the session rate, not booked yet
    cw.manager.cycle()
    assert cw.manager.handle is None and len(cw.transport.named("unassign")) == 1


def test_no_new_session_while_an_owned_one_is_unresolved(cw):
    for _ in range(3):
        add_item(cw)
    colab.write_owned(cw.redis.client, COLAB, "ingestify-colab_1-20261214090000-abcd",
                      {"nbh": str(uuid4()), "endpoint": "ep-old", "started_at": cw.clock2.utcnow().isoformat()})
    cw.transport.assigned = lambda: (_ for _ in ()).throw(RuntimeError("list failed"))
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_the_block_heartbeat_stops_even_when_settling_raises(cw, monkeypatch):
    open_session(cw)
    tick(cw)
    beats = []
    real = colab_session._Beat

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            beats.append(self)
    monkeypatch.setattr(colab_session, "_Beat", Spy)
    monkeypatch.setattr(cw.manager, "_settle_block", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    with pytest.raises(RuntimeError):
        cw.manager.cycle()
    assert beats and all(b._stop.is_set() for b in beats)


def test_two_sessions_opened_in_the_same_minute_get_different_names():
    adapter = ColabAdapter({"id": COLAB, "slug": "colab_1", "config": {}}, CREDS)
    now = datetime(2026, 12, 14, 9, 0, 0)
    first, second = adapter.new_name(now), adapter.new_name(now)
    assert first != second and adapter.owns(first) and adapter.owns(second)


def test_idle_time_spending_by_others_is_never_attributed_to_the_next_session(cw):
    cw.manager.cycle()  # first reading: 500 CU
    cw.transport.balance = 480.0  # another project spends 20 CU while this engine is idle
    for _ in range(3):
        add_item(cw)
    cw.manager.cycle()  # opens: a fresh baseline at 480, not attributed
    tick(cw)
    cw.manager.cycle()
    cw.transport.balance = 479.9  # the session's own 0.1 CU
    cw.clock2.advance(121)
    cw.manager.cycle()  # stops: read at the boundary
    with cw.Session() as db:
        tracked = db.get(Engine, COLAB).config["colab_usage"]
    assert Decimal(tracked["consumed_cu"]) == pytest.approx(Decimal("0.1"), abs=Decimal("0.0001"))


def test_an_assignment_whose_outcome_is_unknown_stays_owned(cw):
    for _ in range(3):
        add_item(cw)
    cw.transport.assign = lambda *a: (_ for _ in ()).throw(TimeoutError("read timeout"))
    cw.transport.find = lambda nbh, gpu: (_ for _ in ()).throw(RuntimeError("still down"))
    cw.manager.cycle()
    owned = colab.read_owned(cw.redis.client, COLAB)
    assert len(owned) == 1 and list(owned.values())[0]["nbh"]


def test_claimed_rows_are_heartbeated_while_the_block_is_prepared(cw, monkeypatch):
    open_session(cw)
    tick(cw)
    seen = []
    real = colab_session._Beat

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            seen.append(self)
    monkeypatch.setattr(colab_session, "_Beat", Spy)
    cw.manager.cycle()
    [beat] = seen
    assert len(beat.usage_ids) == 3  # the claims went into the beat's list as they happened


def test_a_session_is_stopped_when_worker_remote_shuts_down(cw):
    open_session(cw)
    stop = __import__("threading").Event()
    stop.set()
    cw.manager.run(stop)  # the loop is over at once: shutdown stops the session
    assert cw.manager.handle is None and len(cw.transport.named("unassign")) == 1
    assert usages(cw, kind="idle_tail")
    assert cw.redis.client.get(colab.LEASE_KEY.format(engine_id=COLAB)) is None


def test_the_idle_tail_counts_only_committed_item_charges(cw):
    open_session(cw, n=4)
    tick(cw)
    cw.manager.cycle()
    paid = sum(Decimal(str(u.actual_usd)) for u in usages(cw))
    cw.manager.attributed_usd += Decimal("1")  # an increment whose settle never committed
    cw.clock2.advance(121)
    cw.manager.cycle()
    [tail] = usages(cw, kind="idle_tail")
    assert paid + Decimal(str(tail.actual_usd)) == Decimal(tail.units["billed_usd"])


def test_the_rate_is_never_learned_from_another_projects_session(cw):
    now = cw.clock2.utcnow()
    colab_session.record_usage(COLAB, 500.0, 0.0, 0, ours=False, our_rate=Decimal("1.32"), session_factory=cw.Session,
                               now=now)
    # Our session just stopped; the one assignment left is another project's (rate 4.0)
    colab_session.record_usage(COLAB, 499.0, 4.0, 1, ours=True, our_rate=Decimal("1.32"), session_factory=cw.Session,
                               now=now, live=False)
    with cw.Session() as db:
        assert colab.cu_per_hour(db.get(Engine, COLAB).config) == Decimal("1.32")


def test_the_lease_is_renewed_and_released_only_by_its_holder(cw):
    redis = cw.redis.client
    key = colab.LEASE_KEY.format(engine_id=COLAB)
    assert cw.manager.lease() is True
    redis.set(key, "another-process", px=60_000)  # expired and taken over meanwhile
    assert cw.manager.lease() is False
    cw.manager.release_lease()
    assert redis.get(key) == "another-process"


def test_no_session_while_the_steps_condition_does_not_hold(cw):
    with cw.Session() as db:
        route = db.get(FeatureRoute, "vision")
        steps = [dict(st) for st in route.steps]
        steps[1]["when"] = {"min_backlog": 15}
        route.steps = steps
        db.commit()
    add_item(cw, wait=1000)  # old enough for start_max_wait_seconds, but the step needs 15 waiting
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_a_session_stops_when_the_budget_period_changes(cw):
    open_session(cw)
    with cw.Session() as db:
        from shared.engines import budget
        engine = db.get(Engine, COLAB)
        end = budget.period_end(engine, cw.clock2.utcnow())
    cw.clock2.advance((end - cw.clock2.utcnow()).total_seconds() + 1)
    for _ in range(3):
        add_item(cw)
    cw.manager.cycle()
    assert len(cw.transport.named("unassign")) == 1


def test_a_failed_block_never_requeues_a_job_cancelled_meanwhile(cw):
    (item1, job1), (item2, job2), (item3, job3) = open_session(cw)
    tick(cw)

    def lose(handle, code, timeout):
        with cw.Session() as db:  # the user cancels while the block runs
            db.get(Job, job1).status = JobStatus.CANCELLED
            db.commit()
        raise SessionLost("Connection was lost.")
    real = cw.transport.execute
    cw.transport.execute = lambda h, c, timeout: lose(h, c, timeout) if "run_encoded(" in c else real(h, c, timeout)
    cw.manager.cycle()
    assert cw.job(job1).status == JobStatus.CANCELLED and cw.item(item1).state == "done"
    assert cw.item(item2).state == "waiting" and cw.item(item3).state == "waiting"


def test_items_excluded_from_this_engine_never_open_a_session(cw):
    until = (cw.clock2.utcnow() + timedelta(minutes=10)).isoformat()
    for _ in range(3):
        item, _ = add_item(cw)
        with cw.Session() as db:
            d = db.get(JobDispatch, item)
            d.exclude_engines = list(d.exclude_engines) + [{"engine_id": COLAB, "until": until}]
            db.commit()
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_recovery_never_stops_a_session_once_the_lease_is_lost(cw):
    colab.write_owned(cw.redis.client, COLAB, "ingestify-colab_1-20261214090000-abcd",
                      {"nbh": str(uuid4()), "endpoint": "ep-old", "started_at": cw.clock2.utcnow().isoformat()})
    cw.transport.assigned_set.add("ep-old")
    cw.manager._build_adapter(cw.manager._engine())
    cw.manager.lease = lambda: False
    cw.manager.recover(cw.manager._engine())
    assert cw.transport.named("unassign") == []


def test_an_idle_tail_written_twice_for_a_session_charges_once(cw):
    engine = cw.manager._engine()
    started = cw.clock2.utcnow().replace(microsecond=123456)
    ended = started + timedelta(seconds=100)
    first = cw.manager.write_idle_tail(engine, "ingestify-colab_1-x", started, ended, Decimal("0"), 0.0,
                                       Decimal("0.0000366667"), 0)
    # A recovery from the owned entry, whose start was stored without microseconds
    again = cw.manager.write_idle_tail(engine, "ingestify-colab_1-x", datetime.fromisoformat(
        started.replace(microsecond=0).isoformat()), ended, Decimal("0"), 0.0, Decimal("0.0000366667"), 0)
    assert first is not None and again is None and len(usages(cw, kind="idle_tail")) == 1


def test_no_session_while_the_steps_spend_cap_is_used(cw):
    with cw.Session() as db:
        route = db.get(FeatureRoute, "vision")
        steps = [dict(st) for st in route.steps]
        steps[1]["spend_cap"] = {"usd": "0.000001", "window": "day"}
        route.steps = steps
        db.commit()
    for _ in range(3):
        add_item(cw)
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_a_stop_never_tears_down_a_session_after_the_lease_is_lost(cw):
    open_session(cw)
    name = cw.manager.handle.name
    cw.manager.lease = lambda: False
    cw.manager.stop(cw.manager._engine(), "test")
    assert cw.transport.named("unassign") == [] and cw.manager.handle is None
    assert name in colab.read_owned(cw.redis.client, COLAB)  # the new holder still owns it


def test_a_stored_result_whose_settle_raises_is_never_run_again(cw, monkeypatch):
    items = open_session(cw)
    tick(cw)
    from shared.engines import ledger
    real = ledger.settle_succeeded
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("db hiccup")
        return real(*a, **k)
    monkeypatch.setattr(ledger, "settle_succeeded", flaky)
    cw.manager.cycle()
    for item, job_id in items:
        assert cw.job(job_id).status == JobStatus.COMPLETED and cw.item(item).state == "done"


def test_items_of_users_who_may_not_go_remote_never_open_a_session(cw):
    from shared.models import User
    with cw.Session() as db:
        db.get(User, ROOT).remote_spend_limit_usd = Decimal("0")
        db.commit()
    for _ in range(3):
        add_item(cw)
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_items_of_users_over_their_remote_limit_never_open_a_session(cw):
    from shared.engines import budget
    from shared.models import User
    with cw.Session() as db:
        db.get(User, ROOT).remote_spend_limit_usd = Decimal("0.01")
        engine = db.get(Engine, COLAB)
        db.add(EngineUsage(kind="job", engine_id=COLAB, feature="vision", subject_type="job", subject_id="old",
                           attempt=1, user_id=ROOT, status="settled", outcome="succeeded",
                           period_start=budget.period_start(engine, cw.clock2.utcnow()), actual_usd=Decimal("0.02")))
        db.commit()
    for _ in range(3):
        add_item(cw)
    cw.manager.cycle()
    assert cw.transport.named("assign") == []


def test_removing_the_credentials_stops_a_live_session(cw):
    open_session(cw)
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        engine.credentials_sealed, engine.status = None, "paused"
        db.commit()
    cw.manager.cycle()
    assert cw.manager.handle is None and len(cw.transport.named("unassign")) == 1


def test_spending_after_a_stop_is_not_attributed_to_the_engine(cw):
    open_session(cw)
    tick(cw)
    cw.manager.cycle()
    cw.clock2.advance(121)
    cw.manager.cycle()  # stopped, boundary sample taken
    with cw.Session() as db:
        before = Decimal(db.get(Engine, COLAB).config["colab_usage"]["consumed_cu"])
    cw.transport.balance -= 10  # another project, an hour later
    cw.clock2.advance(3601)
    cw.manager.cycle()
    with cw.Session() as db:
        assert Decimal(db.get(Engine, COLAB).config["colab_usage"]["consumed_cu"]) == before


def test_new_credentials_stop_the_live_session_with_the_old_adapter(cw):
    open_session(cw)
    old = cw.manager.adapter
    with cw.Session() as db:
        db.get(Engine, COLAB).credentials_updated_at = datetime.utcnow()
        db.commit()
    cw.manager.cycle()
    assert len(cw.transport.named("unassign")) == 1 and cw.manager.handle is None
    assert cw.manager.adapter is not old


def test_funded_reservations_run_even_when_the_idle_window_no_longer_fits(cw):
    items = open_session(cw)
    tick(cw)  # 3 reservations
    with cw.Session() as db:
        from shared.engines import budget
        engine = db.get(Engine, COLAB)
        period = budget.period_start(engine, cw.clock2.utcnow())
        reserved = budget.reserved(db, COLAB, period)
        # Just enough for what is reserved and a little time, not for a further idle window
        engine.limit_usd = reserved + Decimal("0.001")
        db.commit()
    cw.manager.cycle()
    assert all(cw.item(item).state == "done" for item, _ in items)


def test_a_transport_change_applies_from_the_next_session(cw):
    open_session(cw)
    first = cw.manager.adapter
    with cw.Session() as db:
        engine = db.get(Engine, COLAB)
        engine.config = {**engine.config, "colab": {**engine.config["colab"], "transport": "cli"}}
        db.commit()
    cw.manager._build_adapter(cw.manager._engine())
    assert cw.manager.adapter is first  # the live session keeps its transport
    cw.manager.stop(cw.manager._engine(), "test")
    cw.manager._build_adapter(cw.manager._engine())
    assert cw.manager.adapter is not first and cw.manager.adapter.settings.transport == "cli"
