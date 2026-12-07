"""
A routed local engine keeps its workers fed like the direct path (routed vision
latency, follow-up of #157):

- queue-ahead: the dispatcher may place `engines_local_queue_ahead_per_worker` x
  workers items on the local Celery queue beyond the running slots. Capacity (and
  the VRAM budget built on it) is unchanged; a remote step is tried only beyond
  running + queued. Transcription and document conversion keep 0.
- worker-dispatch ticks are serialized per container (run_serialized) and the
  lease holder is the container, so a tick on the non-leader prefork child is
  neither lost nor run concurrently.
- an item queued ahead that no worker claims (a dead worker) goes back to the
  backlog through the sweeper, and its stale message never runs.
"""

import heapq
from datetime import timedelta

import fakeredis
import pytest

from shared.config import get_settings
from shared.engines import capacity, dispatch, ledger
from shared.engines.capacity import Binding
from shared.models import DispatcherLease, Engine, EngineUsage, FeatureRoute, JobDispatch
from tests._engines_world import World
from tests.test_remote_vision import LOCAL, MODAL, add_modal, add_vision_item, route, world  # noqa: F401  (fixture)
from workers import vision_tasks
from workers.engines import dispatcher, lease, sweeper

DESCRIBE_TASK = dispatch.VISION_TASKS["describe"]


def vision_runs(world):  # noqa: F811
    return [s for s in world.celery.sent if s.name in dispatch.VISION_TASKS.values()]


def waiting(world, feature="vision"):  # noqa: F811
    return world.count(JobDispatch, feature=feature, state="waiting")


# --- the knob ------------------------------------------------------------------------------------


def test_queue_ahead_is_local_only_per_worker_and_outside_capacity(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "engines_local_queue_ahead_per_worker", {"vision": 1})
    two = Binding(gpu_ref="gpu0", workers=2)
    assert capacity.queue_ahead("local", "vision", two) == 2
    assert capacity.placement_limit("local", "vision", two) == 4 and two.capacity == 2  # VRAM still sees 2
    assert capacity.queue_ahead("local", "transcription", two) == 0
    assert capacity.queue_ahead("local", "document_conversion", two) == 0
    assert capacity.queue_ahead("modal", "vision", Binding(gpu_type="T4", workers=1)) == 0
    monkeypatch.setattr(settings, "engines_local_queue_ahead_per_worker", {})
    assert capacity.placement_limit("local", "vision", two) == 2


def test_the_vram_check_ignores_queue_ahead(monkeypatch):
    monkeypatch.setattr(get_settings(), "engines_local_queue_ahead_per_worker", {"vision": 8})
    gpu = {"ref": "gpu0", "vram_gb": 6, "vram_reserve_gb": 1.0}
    # 2 x 1.8 + 1 = 4.6 GB fits; queued items would not, and are not counted
    uses = capacity.validate_engine_config("local", {"gpus": [gpu], "features": {"vision": {"gpu_ref": "gpu0",
                                                                                           "workers": 2}}})
    assert uses[0].fits and uses[0].budgeted_gb == 4.6


# --- placement -----------------------------------------------------------------------------------


def test_transcription_placement_is_unchanged(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)  # local transcription binding: workers=2
    try:
        world.set_route(["eng-local"])
        items = [world.add_item(wait=10 - i) for i in range(4)]
        assert [p[0] for p in world.tick().placed] == items[:2]
        assert world.in_flight() == 2 and waiting(world, "transcription") == 2
    finally:
        world.close()


def test_document_conversion_placement_is_unchanged(world):  # noqa: F811
    with world.Session() as db:
        engine = db.get(Engine, LOCAL)
        engine.config = {**engine.config, "features": {**engine.config["features"],
                                                       "document_conversion": {"gpu_ref": "gpu0", "workers": 1}}}
        db.add(FeatureRoute(feature="document_conversion", version=1, state="active",
                            steps=[{"engine_ids": [LOCAL], "group_strategy": "priority", "position": 1}]))
        for n in range(3):
            payload = dispatch.page_payload(page_job_id=f"p{n}", parent_job_id="parent", page_number=n + 1,
                                            options={}, page_file_path=f"/tmp/p{n}.pdf", today_queue="ingestify")
            db.add(JobDispatch(feature="document_conversion", subject_type="page", subject_id=f"p{n}",
                               job_id="parent", user_id=None, remote_allowed=False, state="waiting",
                               payload=payload, exclude_engines=[], enqueued_at=world.now, updated_at=world.now))
        db.commit()
    dispatch.reset_caches()
    assert len(world.tick().placed) == 1
    assert waiting(world, "document_conversion") == 2


def overflow_route(world, min_backlog):  # noqa: F811
    add_modal(world)
    with world.Session() as db:
        db.merge(FeatureRoute(feature="vision", version=1, state="active", remote_allowed_for="all", steps=[
            {"engine_ids": [LOCAL], "group_strategy": "priority", "position": 1},
            {"engine_ids": [MODAL], "group_strategy": "priority", "position": 2,
             "when": {"min_backlog": min_backlog}}]))
        db.commit()
    world.dispatcher_alive()
    dispatch.reset_caches()


def test_overflow_waits_for_running_plus_queued_then_still_triggers(world):  # noqa: F811
    overflow_route(world, min_backlog=2)
    running, queued, third, fourth = (add_vision_item(world)[0] for _ in range(4))
    placed = world.tick().placed
    # local: one running slot + one queued ahead; then the backlog (2) reaches min_backlog
    assert placed[:2] == [(running, "local", 1), (queued, "local", 1)]
    assert placed[2:] == [(third, "modal_1", 2)]
    assert world.in_flight(LOCAL) == 2 and world.in_flight(MODAL) == 1
    assert world.item(fourth).state == "waiting"


def test_a_fast_stream_below_local_capacity_never_overflows(world):  # noqa: F811
    overflow_route(world, min_backlog=1)
    first, second = add_vision_item(world)[0], add_vision_item(world)[0]
    assert [p[1] for p in world.tick().placed] == ["local", "local"]  # before: the second went to Modal
    assert world.in_flight(MODAL) == 0


# --- a stream of fast items at 2/s ---------------------------------------------------------------


def simulate(world, *, bursts, size, every, service, refill):  # noqa: F811
    """
    The real dispatcher against a simulated clock: `size` items arrive together every
    `every` seconds (one client sending in parallel), the local vision worker
    (concurrency 1, FIFO queue, prefetch 1) runs each in `service` seconds, and every
    submit or settle is answered by a tick `refill` seconds later (kick window + tick).

    Returns (gaps, carried): `gaps` is the time the worker spent idle after finishing
    an item while the backlog held items a tick had already seen (the refill gap);
    `carried` the backlog still waiting when each burst arrives (flat = 0).
    """
    route(world, [LOCAL])
    base = world.now
    events, seq = [], 0

    def at(t, kind, value=None):
        nonlocal seq
        seq += 1
        heapq.heappush(events, (round(t, 6), seq, kind, value))

    for n in range(bursts):
        at(n * every, "burst")
    consumed, busy, gap_from, last_tick = 0, False, None, None
    gaps, carried = 0.0, []

    def seen_by_a_tick(tick_at):
        if tick_at is None:
            return False
        with world.Session() as db:
            return db.query(JobDispatch).filter(JobDispatch.feature == "vision", JobDispatch.state == "waiting",
                                                JobDispatch.enqueued_at <= tick_at).count() > 0

    while events:
        t, _, kind, value = heapq.heappop(events)
        now = base + timedelta(seconds=t)
        if kind == "burst":
            carried.append(waiting(world))
            for _ in range(size):
                item, _ = add_vision_item(world)
                with world.Session() as db:
                    db.get(JobDispatch, item).enqueued_at = now
                    db.commit()
            at(t + refill, "tick")
        elif kind == "finish":
            assert ledger.settle_succeeded(value, "vision-worker", session_factory=world.Session, now=now)
            busy = False
            at(t + refill, "tick")
        else:
            world.tick(at=now)
            last_tick = now
        runs = vision_runs(world)
        if not busy and consumed < len(runs):  # the worker takes the head of its queue at once
            usage_id = runs[consumed].kwargs["usage_id"]
            consumed += 1
            assert ledger.claim(usage_id, "vision-worker", session_factory=world.Session, now=now)[0] == ledger.CLAIMED
            busy = True
            at(t + service, "finish", usage_id)
            if gap_from is not None:
                gaps += t - gap_from
                gap_from = None
        if kind == "finish" and not busy and seen_by_a_tick(last_tick):
            # Finished, nothing on its queue, while the backlog held items a tick had
            # already seen and could not place (local full): it now waits a refill.
            # Items that arrived after the last tick wait for their own first tick, with
            # or without queue-ahead: not a refill gap.
            gap_from = t
    return round(gaps, 3), carried


@pytest.mark.parametrize("size", [2, 3])
def test_queue_ahead_keeps_the_local_worker_busy_and_the_backlog_flat(world, size):  # noqa: F811
    # Production shape: one client, ~2 req/s sent in parallel, ~0.3 s per image; a
    # refill takes ~0.25 s (kick window + tick). With queue-ahead 1 the next item is
    # already on the vision queue when the worker finishes, so it never waits a refill
    gaps, carried = simulate(world, bursts=30, size=size, every=1.0, service=0.3, refill=0.25)
    assert gaps == 0.0  # never idle while work waited
    assert max(carried) == 0  # the backlog stays flat
    assert world.count(EngineUsage, status="settled") == 30 * size


def test_without_queue_ahead_the_worker_idles_a_refill_per_item_and_falls_behind(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "engines_local_queue_ahead_per_worker", {})
    # 2/s: it still keeps up, but idles 0.25 s before the second item of every burst
    gaps, carried = simulate(world, bursts=30, size=2, every=1.0, service=0.3, refill=0.25)
    assert gaps == pytest.approx(0.25 * 30) and max(carried) == 0


def test_without_queue_ahead_three_per_second_falls_behind(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "engines_local_queue_ahead_per_worker", {})
    # 3 x (0.3 + 0.25) = 1.65 s of work per second: the backlog only grows
    gaps, carried = simulate(world, bursts=20, size=3, every=1.0, service=0.3, refill=0.25)
    assert carried == sorted(carried) and carried[-1] >= 10


# --- a dead worker with items queued ahead -------------------------------------------------------


def test_a_queued_item_no_worker_claims_goes_back_to_the_backlog_and_its_message_never_runs(world, monkeypatch):  # noqa: F811
    route(world, [LOCAL])
    (running, _), (queued, queued_job) = add_vision_item(world), add_vision_item(world)
    world.tick()
    first, second = vision_runs(world)
    assert ledger.claim(first.kwargs["usage_id"], "worker-1", session_factory=world.Session,
                        now=world.now)[0] == ledger.CLAIMED
    # The worker dies: its running row stops beating; the queued message is never taken
    counts = sweeper.sweep(celery=world.celery, session_factory=world.Session,
                           now=world.now + timedelta(seconds=sweeper.LOCAL_CLAIM_TIMEOUT_SECONDS + 1),
                           redis_client=world.redis)
    assert counts["released"] == 1
    usage = world.usage(second.kwargs["usage_id"])
    assert usage.status == "released"
    item = world.item(queued)
    assert item.state == "waiting" and item.usage_id is None
    assert world.count(EngineUsage, subject_id=queued_job, status="settled") == 0  # no attempt counted

    # A new worker later receives the stale message (Redis redelivery): acknowledged, not run
    ran = []
    monkeypatch.setattr(vision_tasks, "_run_inner", lambda *args: ran.append(args) or {"ok": True})
    result = vision_tasks._run("describe", second.kwargs["job_id"], second.kwargs["image_path"], None,
                               usage_id=second.kwargs["usage_id"])
    assert result == {"job_id": queued_job, "status": ledger.LOST} and ran == []
    assert (world.tmp / "images" / queued_job).is_dir()  # kept for the attempt that will run


# --- worker-dispatch: one tick at a time per container, none lost --------------------------------


class Rounds:
    def __init__(self, during=None):
        self.count = 0
        self.during = during

    def __call__(self):
        self.count += 1
        if self.during:
            self.during(self.count)
        return dispatcher.TickResult(led=True, epoch=7)


def test_a_tick_that_finds_another_running_is_coalesced_not_lost():
    r = fakeredis.FakeRedis()
    inner = Rounds()

    def during(n):
        if n == 1:  # a tick lands on the sibling child while this one runs
            nested = dispatcher.run_serialized(celery=None, redis=r, tick=inner)
            assert nested.deferred and nested.rounds == 0

    inner.during = during
    out = dispatcher.run_serialized(celery=None, redis=r, tick=inner)
    assert out.rounds == 2 and inner.count == 2  # one more round for the deferred tick
    assert not r.exists(dispatcher.TICK_LOCK_KEY) and not r.exists(dispatcher.TICK_AGAIN_KEY)


def test_a_tick_deferred_just_as_the_holder_releases_runs_itself():
    class Racy(fakeredis.FakeRedis):
        """The holder releases between the sibling's failed NX and its retry"""
        def set(self, name, value, *args, **kwargs):
            ok = super().set(name, value, *args, **kwargs)
            if name == dispatcher.TICK_AGAIN_KEY:
                self.delete(dispatcher.TICK_LOCK_KEY)
            return ok

    r = Racy()
    r.set(dispatcher.TICK_LOCK_KEY, "holder", px=dispatcher.TICK_LOCK_MS)
    ran = Rounds()
    out = dispatcher.run_serialized(celery=None, redis=r, tick=ran)
    assert not out.deferred and out.rounds == 1 and ran.count == 1


def test_the_tick_lock_fails_closed_and_is_released_on_errors():
    class Down:
        def set(self, *a, **k):
            raise ConnectionError("redis down")

    ran = Rounds()
    assert dispatcher.run_serialized(celery=None, redis=Down(), tick=ran).rounds == 0 and ran.count == 0

    r = fakeredis.FakeRedis()

    def boom():
        raise RuntimeError("tick failed")

    with pytest.raises(RuntimeError):
        dispatcher.run_serialized(celery=None, redis=r, tick=boom)
    assert not r.exists(dispatcher.TICK_LOCK_KEY)


def test_endless_requests_hand_over_to_a_fresh_task(monkeypatch):
    r = fakeredis.FakeRedis()
    kicked = []
    monkeypatch.setattr(dispatch, "kick", lambda celery, redis_client=None: kicked.append(celery) or True)
    inner = Rounds(during=lambda n: r.set(dispatcher.TICK_AGAIN_KEY, "1"))
    out = dispatcher.run_serialized(celery="celery", redis=r, tick=inner)
    assert out.rounds == dispatcher.TICK_MAX_ROUNDS and kicked == ["celery"]
    assert not r.exists(dispatcher.TICK_LOCK_KEY)


def test_both_prefork_children_of_worker_dispatch_lead(world, monkeypatch):  # noqa: F811
    route(world, [LOCAL])
    monkeypatch.setattr(dispatcher.socket, "gethostname", lambda: "dispatch-1")
    first = world.tick()
    assert first.led
    dispatcher._leadership.clear()  # the other child: same container, its own memory
    second = world.tick(at=world.now + timedelta(seconds=1))
    assert second.led and second.epoch == first.epoch  # adopted, not taken over
    with world.Session() as db:
        assert db.get(DispatcherLease, 1).holder == "dispatcher:dispatch-1"

    # Another container (or the watchdog) never adopts it while it is fresh
    with world.Session() as db:
        assert lease.adopt(db, "dispatcher:dispatch-2") is None
        assert lease.adopt(db, "watchdog:api-1") is None
    monkeypatch.setattr(dispatcher.socket, "gethostname", lambda: "dispatch-2")
    dispatcher._leadership.clear()
    assert not world.tick(at=world.now + timedelta(seconds=2)).led
