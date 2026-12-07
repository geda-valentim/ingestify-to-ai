"""
Vision overflow to Modal (vision-remote, F6): a vision route accepts remote
engines, validated like a transcription route plus the vision rules (a local step
is required, local and remote engines never share a step, a remote step without
conditions overflows at `min_backlog=15`). End to end with a fake `modal`:
/images/describe requests saturate the local worker, only the item that finds the
backlog at the threshold goes to modal_1, and its result reaches the caller with
wait=true (the request's own poll) and with wait=false (GET /jobs/{id}/result).
Only users allowed remote work (remote_allowed_for=admins: ROOT) ever overflow.
"""

import asyncio
import base64
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import image_routes, routes, routing_admin_routes
from shared.engines import dispatch, routing
from shared.models import Engine, EngineUsage, Job, JobDispatch, JobStatus, User
from tests._engines_world import ALICE, ROOT
from tests.test_remote_vision import LOCAL, MODAL, TOKEN_ID, add_modal, add_vision_item, world  # noqa: F401  (fixture)
from workers.engines import remote

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
THRESHOLD = routing.VISION_OVERFLOW_MIN_BACKLOG


@pytest.fixture
def api(world, monkeypatch):  # noqa: F811
    """The real /images/describe entry (_run_vision) against the world's database, Redis and Celery"""
    # test_vision_import_safety re-imports workers.vision_tasks and leaves the copy on the
    # `workers` package, where remote_vision's `from workers import vision_tasks` finds it:
    # point it back at the module the world fixture patched
    import workers
    from tests import test_remote_vision
    monkeypatch.setattr(workers, "vision_tasks", test_remote_vision.vision_tasks)
    monkeypatch.setattr(image_routes, "SessionLocal", world.Session)
    monkeypatch.setattr(image_routes, "get_redis_client", lambda: world.redis)
    monkeypatch.setattr(image_routes, "_engine_celery", lambda: world.celery)
    monkeypatch.setattr(image_routes, "POLL_INTERVAL_SECONDS", 0)
    direct = []
    # Without a route the request would go to the vision queue directly; with one it never does
    monkeypatch.setattr(image_routes, "_dispatch_vision_task", lambda kind, **kwargs: direct.append(kwargs))
    add_modal(world)
    return direct


def save_route(world, *steps, **values):  # noqa: F811
    """The route as the admin API saves it: CLI-parsed steps, full validation (deploy fingerprint included), audited"""
    spec = routing.RouteSpec(steps=[routing.parse_step(text) for text in steps], **values)
    with world.Session() as db:
        route, warnings = routing.put_route(db, "vision", spec, version=None, actor_user_id=None, auth_method="cli",
                                            fingerprint_of=remote.expected_fingerprint,
                                            remote_worker_alive=lambda: True)
        saved = route.steps
    world.dispatcher_alive()
    dispatch.reset_caches()
    return saved, warnings


def describe(world, user=ROOT, wait=False, kind="describe"):  # noqa: F811
    db = world.Session()
    try:
        return asyncio.run(image_routes._run_vision(kind, PNG, "cat.png", None, db.get(User, user), db,
                                                    wait=wait))
    finally:
        db.close()


def item_of(world, job_id):  # noqa: F811
    with world.Session() as db:
        d = db.query(JobDispatch).filter(JobDispatch.job_id == job_id).one()
        db.expunge(d)
        return d


def tick(world):  # noqa: F811
    # Items are enqueued at the wall clock by the API; place them a moment later
    return world.tick(at=datetime.utcnow() + timedelta(seconds=1))


def on_modal(world):  # noqa: F811
    return world.count(EngineUsage, engine_id=MODAL)


def saturate_local(world):  # noqa: F811
    """
    The local vision worker (capacity 1) busy with one request and one more waiting
    on its queue (queue-ahead 1 per worker): local is full only past running + queued
    """
    first, second = describe(world), describe(world)
    assert tick(world).placed == [(item_of(world, first["job_id"]).id, "local", 1),
                                  (item_of(world, second["job_id"]).id, "local", 1)]
    assert world.in_flight(LOCAL) == 2
    return first["job_id"]


def run_remote(world, usage_id):  # noqa: F811
    return remote.run(usage_id, session_factory=world.Session, celery=world.celery, redis_client=world.redis,
                      es_client=None)


# --- validation ----------------------------------------------------------------------------------


def test_a_remote_vision_step_without_conditions_overflows_at_the_default_threshold(world, api):  # noqa: F811
    steps, warnings = save_route(world, "local", "modal_1")
    assert steps[0]["engine_ids"] == [LOCAL] and "when" not in steps[0]
    assert THRESHOLD == 15  # decision 5's default
    assert steps[1]["engine_ids"] == [MODAL] and steps[1]["when"] == {"min_backlog": 15}
    assert warnings == []

    steps, _ = save_route(world, "local", "modal_1 min_backlog=3")  # the operator's own threshold
    assert steps[1]["when"] == {"min_backlog": 3}
    steps, _ = save_route(world, "local", "modal_1 min_wait=30")  # any explicit condition is kept as given
    assert steps[1]["when"] == {"min_wait_seconds": 30}


def test_a_vision_route_refuses_mixed_steps_and_a_remote_only_route(world, api):  # noqa: F811
    with pytest.raises(routing.RouteError, match="cannot mix local and remote"):
        save_route(world, "local,modal_1")
    with pytest.raises(routing.RouteError, match="needs a local step"):
        save_route(world, "modal_1", remote_allowed_for="all", user_period_limit_usd=1,
                   remote_data_notice="images go to Modal")
    with pytest.raises(routing.RouteError, match="needs a local step"):
        save_route(world, "modal_1")


def test_a_modal_account_without_a_deployed_vision_app_is_refused(world, api):  # noqa: F811
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        engine.deployments = {}
        db.commit()
    with pytest.raises(routing.RouteError, match="vision is not_deployed") as exc:
        save_route(world, "local", "modal_1")
    assert exc.value.status == 409


def test_a_modal_account_with_only_a_transcription_binding_is_refused(world, api):  # noqa: F811
    # Production today: modal_1..4 run transcription only
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        engine.config = {"features": {"transcription": {"gpu_type": "L4", "workers": 1}}}
        db.commit()
    with pytest.raises(routing.RouteError, match="has no capacity for vision"):
        save_route(world, "local", "modal_1")


def test_a_document_conversion_route_follows_the_same_overflow_rules(world, api):  # noqa: F811
    # docling-remote D5 opened remote steps for pages, with vision's rules (tests/test_docling_overflow.py)
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        engine.config = {"features": {**engine.config["features"],
                                      "document_conversion": {"gpu_type": "T4", "workers": 1}}}
        db.commit()
    spec = routing.RouteSpec(steps=[{"engine_ids": ["modal_1"]}])
    with world.Session() as db, pytest.raises(routing.RouteError, match="needs a local step"):
        routing.validate(db, "document_conversion", spec, remote_worker_alive=lambda: True)


def test_the_admin_api_applies_the_same_rules(world, api, monkeypatch):  # noqa: F811
    monkeypatch.setattr(routing_admin_routes, "fingerprint_of", remote.expected_fingerprint)
    monkeypatch.setattr(routing_admin_routes, "_remote_worker_alive", lambda: True)
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))

    def put(*steps):
        body = routing_admin_routes.RouteUpdate(steps=[{"engine_ids": list(s)} for s in steps])
        with world.Session() as db:
            return asyncio.run(routing_admin_routes.put_route("vision", body, request, db.get(User, ROOT), db))

    with pytest.raises(HTTPException) as exc:
        put(["local", "modal_1"])
    assert exc.value.status_code == 422
    view = put(["local"], ["modal_1"])
    assert view["steps"][1]["when"] == {"min_backlog": THRESHOLD}
    assert [e["slug"] for e in view["steps"][1]["engines"]] == ["modal_1"]


# --- end to end: local saturated -> overflow to Modal -> the result reaches the caller ------------


@pytest.mark.parametrize("kind, answer", [("describe", "a cat on a mat"), ("ocr", "HELLO")])
def test_describe_overflows_to_modal_only_at_the_threshold_and_wait_false_polls_the_result(world, api,  # noqa: F811
                                                                                            monkeypatch, kind, answer):
    save_route(world, "local", "modal_1")
    saturate_local(world)

    queued = [describe(world, kind=kind) for _ in range(THRESHOLD - 1)]
    assert all(r["status"] == "queued" for r in queued) and api == []
    first = item_of(world, queued[0]["job_id"])
    assert first.remote_allowed is True and first.state == "waiting"
    assert tick(world).placed == [] and on_modal(world) == 0  # threshold - 1 waiting: the local worker's turn

    queued.append(describe(world, kind=kind))  # the threshold: the oldest waiting item overflows
    assert tick(world).placed == [(first.id, "modal_1", 2)]
    assert on_modal(world) == 1 and world.count(JobDispatch, feature="vision", state="waiting") == THRESHOLD - 1
    usage_id = item_of(world, first.job_id).usage_id

    assert run_remote(world, usage_id) == "succeeded"
    [request] = world.fake.account(TOKEN_ID).spawned
    assert [(i["id"], i["operation"], i["data"]) for i in request["images"]] == [(first.job_id, kind, PNG)]
    assert item_of(world, first.job_id).state == "done" and world.job(first.job_id).status == JobStatus.COMPLETED

    # wait=false: the 202 gave the job; its result is read like any other job's (Redis, no Elasticsearch copy)
    monkeypatch.setattr(routes, "get_redis_client", lambda: world.redis)
    monkeypatch.setattr(routes, "get_es_client", lambda: SimpleNamespace(get_job_result=lambda job_id: None))
    with world.Session() as db:
        response = asyncio.run(routes.get_job_result(
            first.job_id, format_="json", current_user=db.get(User, ROOT), owned_job=db.get(Job, first.job_id), db=db))
    result = response.model_dump()["result"]
    assert response.status.value == "completed" and answer in result["markdown"]
    assert result["image"]["operation"] == kind and result["image"]["model"]["device"] == "modal:T4"


def test_a_waiting_describe_gets_its_result_from_modal(world, api, monkeypatch):  # noqa: F811
    save_route(world, "local", "modal_1")
    saturate_local(world)
    read_outcome = image_routes._job_outcome
    seen = {}

    def burst(count):
        """Requests that arrive after the waiting one (backlog rows, enqueued later)"""
        later = datetime.utcnow() + timedelta(milliseconds=500)
        ids = [add_vision_item(world)[0] for _ in range(count)]
        with world.Session() as db:
            for d in db.query(JobDispatch).filter(JobDispatch.id.in_(ids)):
                d.enqueued_at = later
            db.commit()

    def outcome(job_id):
        if not seen:
            # While this request waits: the burst lands, the dispatcher ticks, worker-remote runs
            seen["job_id"] = job_id
            burst(THRESHOLD - 1)
            placed = world.tick(at=datetime.utcnow() + timedelta(seconds=1)).placed
            assert placed == [(item_of(world, job_id).id, "modal_1", 2)]
            assert run_remote(world, item_of(world, job_id).usage_id) == "succeeded"
        return read_outcome(job_id)

    monkeypatch.setattr(image_routes, "_job_outcome", outcome)
    common = describe(world, wait=True)

    assert common["status"] == "completed" and common["job_id"] == seen["job_id"]
    assert common["_payload"]["description"] == "a cat on a mat"
    assert common["_payload"]["model"]["device"] == "modal:T4"
    assert api == [] and on_modal(world) == 1


def test_a_user_without_remote_use_never_overflows(world, api):  # noqa: F811
    save_route(world, "local", "modal_1")
    first = describe(world, user=ALICE)
    describe(world, user=ALICE)
    tick(world)
    assert world.in_flight(LOCAL) == 2  # running + queue-ahead

    queued = [describe(world, user=ALICE) for _ in range(THRESHOLD + 2)]
    assert item_of(world, queued[0]["job_id"]).remote_allowed is False
    assert tick(world).placed == [] and on_modal(world) == 0
    assert item_of(world, first["job_id"]).engine_id == LOCAL
    assert world.fake.account(TOKEN_ID).spawned == []


def test_adding_a_vision_binding_keeps_the_accounts_whisper_deploy_current():
    """Runbook step `set-capacity modal_N vision`: transcription must not turn needs_redeploy"""
    from shared.engines.capacity import Binding
    from workers.engines.modal_apps import fingerprint

    whisper = {"gpu_type": "L4", "workers": 1, "executions_per_worker": 1, "vram_override_gb": 3.0}  # production
    before = {"features": {"transcription": dict(whisper)}}
    after = {"features": {"transcription": dict(whisper), "vision": {"gpu_type": "T4", "workers": 1}}}
    assert fingerprint.expected_fingerprint("transcription", after, Binding(**whisper)) == \
        fingerprint.expected_fingerprint("transcription", before, Binding(**whisper))
