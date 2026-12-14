"""
Vision on a remote engine (vision-remote, F5), end to end with a fake `modal`: a
/images/describe or /images/ocr backlog item placed on a Modal account runs on the
ingestify-vision app through worker-remote's executor. The image goes in the call
as a batch; the deadline is the reservation (cold start included, as #144);
success ends like the local task; an image the container reports with a Florence
code fails the job with that same code, unwrapped; timeouts, rejected input,
budget and quota behave like transcription. The image is kept while the item can
still run again, and dropped once it is settled for good.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

import shared.minio_client
from api import image_routes
from shared.config import get_settings
from shared.engines import dispatch, ledger, pricing, sealing
from shared.engines.capacity import Binding
from shared.models import Engine, EngineFeatureState, EngineUsage, FeatureRoute, Job, JobDispatch, JobStatus
from tests._engines_world import ROOT, World
from tests._fake_modal import Clock, FakeModal, vision_response_for
from workers import vision_tasks
from workers.engines import remote, remote_vision
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.modal_apps import fingerprint, protocol, vision_protocol

TOKEN_ID = "ak-RemoteVisionToken01234"
TOKEN_SECRET = "as-RemoteVisionSecret0123456789x"
T4 = {"gpu_type": "T4", "workers": 1, "executions_per_worker": 1}
MODAL = "eng-modal_1"
LOCAL = "eng-local"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
DESCRIBE_TASK = dispatch.VISION_TASKS["describe"]


class Minio:
    bucket_results = "results"

    def __init__(self):
        self.uploads = []

    def upload_file(self, bucket_name, object_name, file_data, content_type):
        self.uploads.append((bucket_name, object_name))


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    public, private = sealing.generate_keypair()
    settings = get_settings()
    monkeypatch.setattr(settings, "engine_secrets_public_key", public)
    monkeypatch.setattr(settings, "engine_secrets_private_keys", private)
    monkeypatch.setattr(settings, "engine_secrets_private_keys_file", "")
    monkeypatch.setattr(settings, "temp_storage_path", str(tmp_path))
    monkeypatch.setattr(vision_tasks.settings, "temp_storage_path", str(tmp_path))
    monkeypatch.setattr(vision_tasks, "SessionLocal", w.Session)
    monkeypatch.setattr(vision_tasks, "celery_app", w.celery)
    w.minio = Minio()
    monkeypatch.setattr(shared.minio_client, "get_minio_client", lambda: w.minio)
    w.purged = []
    monkeypatch.setattr(vision_tasks, "_purge_source_if_requested", w.purged.append)
    w.public = public
    w.fake = FakeModal()
    w.clock = Clock(start=1_000_000.0)
    w.fake.account(TOKEN_ID).clock = w.clock
    w.fake.account(TOKEN_ID).behaviour = lambda request: (1, vision_response_for(request))
    monkeypatch.setattr(remote, "adapter_factory", lambda engine, creds: ModalAdapter(
        remote.snapshot(engine), creds, modal_module=w.fake, clock=w.clock))
    remote._fingerprint.cache_clear()
    with w.Session() as db:
        local = db.get(Engine, LOCAL)
        local.config = {**local.config, "features": {**local.config["features"],
                                                     "vision": {"gpu_ref": "gpu0", "workers": 1}}}
        db.commit()
    yield w
    w.close()


def add_modal(world, limit_usd="30"):
    config = {"features": {"vision": dict(T4)}}
    deployments = {"vision": {
        "binding": dict(T4), "protocol": vision_protocol.PROTOCOL_VERSION,
        "fingerprint": fingerprint.expected_fingerprint("vision", config, Binding(**T4)),
    }}
    blob, kid = sealing.seal({"token_id": TOKEN_ID, "token_secret": TOKEN_SECRET}, world.public, MODAL)
    with world.Session() as db:
        db.add(Engine(id=MODAL, slug="modal_1", display_name="Modal 1", adapter_type="modal", config=config,
                      deployments=deployments, status="active", health="healthy",
                      credentials_sealed=blob, credentials_key_id=kid,
                      credentials_masked={"token_id": {"is_set": True, "hint": TOKEN_ID[-4:]}},
                      credentials_updated_at=datetime.utcnow() - timedelta(hours=1),
                      limit_usd=Decimal(limit_usd), min_remaining_usd=Decimal("0.5")))
        db.commit()


def route(world, *steps):
    with world.Session() as db:
        row = db.get(FeatureRoute, "vision") or FeatureRoute(feature="vision", version=0)
        row.steps = [{"engine_ids": step, "group_strategy": "priority", "position": n}
                     for n, step in enumerate(steps, start=1)]
        row.state = "active"
        row.version = (row.version or 0) + 1
        db.merge(row)
        db.commit()
    world.dispatcher_alive()
    dispatch.reset_caches()


def add_vision_item(world, operation="describe", task=None, name="cat.png"):
    from uuid import uuid4

    job_id = str(uuid4())
    directory = world.tmp / "images" / job_id
    directory.mkdir(parents=True)
    (directory / name).write_bytes(PNG)
    with world.Session() as db:
        db.add(Job(id=job_id, user_id=ROOT, filename=name, name=name, job_type="MAIN", status=JobStatus.PENDING,
                   source_type="image"))
        payload = dispatch.vision_payload(job_id=job_id, operation=operation, image_path=str(directory / name),
                                          task=task, today_queue=get_settings().vision_queue)
        d = JobDispatch(feature="vision", subject_type="job", subject_id=job_id, job_id=job_id, user_id=ROOT,
                        remote_allowed=True, state="waiting", payload=payload, exclude_engines=[],
                        enqueued_at=world.now, updated_at=world.now)
        db.add(d)
        db.commit()
        return d.id, job_id


def place_remote(world, operation="describe", **kwargs):
    add_modal(world)
    route(world, [MODAL], [LOCAL])
    item, job_id = add_vision_item(world, operation, **kwargs)
    result = world.tick()
    assert result.placed == [(item, "modal_1", 1)]
    return item, job_id, world.item(item).usage_id


def run(world, usage_id):
    return remote.run(usage_id, session_factory=world.Session, celery=world.celery, redis_client=world.redis,
                      es_client=None)


def image_dir(world, job_id):
    return world.tmp / "images" / job_id


# --- success ---------------------------------------------------------------------------------


def test_a_describe_runs_on_the_vision_app_and_completes_the_job_like_the_local_worker(world):
    item, job_id, usage_id = place_remote(world)
    usage = world.usage(usage_id)
    rate = Decimal(str(usage.rate_usd_per_s))
    assert usage.reserved_usd == pricing.hold_usd({}, Binding(**T4), 1, feature="vision")
    assert world.celery.named(remote.EXECUTE_TASK)

    assert run(world, usage_id) == "succeeded"

    [request] = world.fake.account(TOKEN_ID).spawned
    assert request["live"] is False
    assert [(i["id"], i["operation"], i["suffix"], i["data"]) for i in request["images"]] == \
        [(job_id, "describe", ".png", PNG)]
    settings = get_settings()
    assert request["options"] == {"operation": "describe", "caption_task": settings.vision_caption_task,
                                  "max_new_tokens": settings.vision_max_new_tokens,
                                  "num_beams": settings.vision_num_beams,
                                  "max_image_pixels": settings.vision_max_image_pixels}

    usage = world.usage(usage_id)
    assert usage.status == "settled" and usage.outcome == "succeeded" and usage.output_persisted_at is not None
    assert usage.units["images"] == 1 and usage.units["gpu"] == "T4" and usage.container_id == "ta-vision-1"
    # The deadline is the reservation, which always leaves room for a container starting from zero (#144)
    deadline = (usage.deadline_at - usage.spawned_at).total_seconds()
    assert deadline == pytest.approx(pricing.deadline_seconds(usage.reserved_usd, rate), abs=1)
    assert deadline >= pricing.FIXED_OVERHEAD_SECONDS + pricing.DEFAULT_VISION_COLD_START_SECONDS
    assert world.item(item).state == "done"

    status = world.redis.get_job_status(job_id)
    result = world.redis.get_job_result(job_id)
    assert status["status"] == "completed" and world.job(job_id).status == JobStatus.COMPLETED
    assert result["ok"] is True and result["description"] == "a cat on a mat" and result["job_id"] == job_id
    assert result["model"] == {"model_id": vision_protocol.MODEL_REPO, "revision": vision_protocol.MODEL_REVISION,
                               "device": "modal:T4", "dtype": "float16"}
    assert world.minio.uploads == [("results", f"images/{job_id}/result.json")]
    assert not image_dir(world, job_id).exists() and world.purged == [job_id]
    with world.Session() as db:
        assert db.get(Engine, MODAL).health == "healthy"

    assert run(world, usage_id) == "skipped"  # a redelivered message never runs twice
    assert len(world.fake.account(TOKEN_ID).spawned) == 1


def test_an_ocr_sends_the_ocr_operation_without_a_caption_task(world):
    item, job_id, usage_id = place_remote(world, "ocr")
    assert run(world, usage_id) == "succeeded"
    [request] = world.fake.account(TOKEN_ID).spawned
    assert request["images"][0]["operation"] == "ocr" and "caption_task" not in request["options"]
    assert world.redis.get_job_result(job_id)["text"] == "HELLO"


def test_the_requested_caption_task_travels_with_the_request(world):
    item, job_id, usage_id = place_remote(world, task="<CAPTION>")
    assert run(world, usage_id) == "succeeded"
    assert world.fake.account(TOKEN_ID).spawned[0]["options"]["caption_task"] == "<CAPTION>"


# --- an image the container could not read -----------------------------------------------------


def test_a_florence_code_fails_the_job_with_that_code_unwrapped_and_does_not_blame_the_engine(world, monkeypatch):
    item, job_id, usage_id = place_remote(world)
    message = "Image is 60000000 pixels, above the 50000000 limit"
    world.fake.account(TOKEN_ID).behaviour = lambda request: (
        0, vision_response_for(request, error=("IMAGE_TOO_LARGE", message)))

    assert run(world, usage_id) == "failed:IMAGE_TOO_LARGE"

    usage = world.usage(usage_id)
    assert usage.outcome == "failed" and usage.error_code == "IMAGE_TOO_LARGE"
    assert not usage.counts_toward_attempts and usage.actual_usd > 0  # the call ran: it is paid for
    d = world.item(item)
    assert d.state == "failed" and d.error_code == "IMAGE_TOO_LARGE"
    status = world.redis.get_job_status(job_id)
    assert (status["status"], status["error_code"], status["http_status"], status["error"]) == \
        ("failed", "IMAGE_TOO_LARGE", 422, message)
    assert world.job(job_id).status == JobStatus.FAILED
    assert world.job(job_id).error_message.count("IMAGE_TOO_LARGE") == 1
    # What a request waiting on the backlog answers: the specific code and status
    monkeypatch.setattr(image_routes, "get_redis_client", lambda: world.redis)
    outcome = image_routes._job_outcome(job_id)
    assert outcome == {"ok": False, "error_code": "IMAGE_TOO_LARGE", "http_status": 422, "detail": message}
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        assert engine.health == "healthy" and not engine.consecutive_failures
    assert not image_dir(world, job_id).exists() and world.purged == [job_id]


def test_a_response_that_does_not_answer_the_image_is_an_internal_error(world):
    item, job_id, usage_id = place_remote(world)

    def other_image(request):
        response = vision_response_for(request)
        response["result"]["images"][0]["id"] = "someone-else"
        return 0, response
    world.fake.account(TOKEN_ID).behaviour = other_image
    assert run(world, usage_id) == "failed:INTERNAL"
    assert world.redis.get_job_result(job_id) is None
    assert world.item(item).state == "waiting" and image_dir(world, job_id).is_dir()


# --- deadline, rejected input, budget ----------------------------------------------------------


def test_a_call_that_never_returns_is_cancelled_at_its_deadline_and_the_image_kept(world):
    item, job_id, usage_id = place_remote(world)
    account = world.fake.account(TOKEN_ID)
    account.behaviour = lambda request: (None, None)

    assert run(world, usage_id) == "failed:TIMEOUT"

    usage = world.usage(usage_id)
    rate = Decimal(str(usage.rate_usd_per_s))
    assert account.calls["fc-1"].cancelled and account.state[vision_protocol.cancel_entry(usage.attempt_key)]
    assert usage.error_code == "TIMEOUT" and usage.counts_toward_attempts
    assert usage.actual_usd <= usage.reserved_usd + pricing.round_up(Decimal("15") * rate)
    d = world.item(item)
    assert d.state == "waiting" and d.job_failures == 1 and d.not_before is not None
    assert image_dir(world, job_id).is_dir() and world.purged == []  # the next attempt needs it
    # The timeout counts against vision on this account, never against the account's transcription
    with world.Session() as db:
        assert not db.get(Engine, MODAL).consecutive_failures
        assert db.get(EngineFeatureState, (MODAL, "vision")).consecutive_failures == 1


def test_a_request_the_wire_format_refuses_fails_the_job_at_once(world):
    item, job_id, usage_id = place_remote(world, task="<OD>")  # not a caption task
    assert run(world, usage_id) == "failed:INPUT_REJECTED"
    assert world.fake.account(TOKEN_ID).spawned == []
    assert world.item(item).state == "failed" and world.job(job_id).status == JobStatus.FAILED
    assert not image_dir(world, job_id).exists()  # settled for good


def test_input_rejected_by_the_container_carries_its_code_once(world):
    item, job_id, usage_id = place_remote(world)
    world.fake.account(TOKEN_ID).behaviour = lambda request: (0, protocol.InputRejected("bad image"))
    assert run(world, usage_id) == "failed:INPUT_REJECTED"
    assert world.job(job_id).error_message == "INPUT_REJECTED: bad image"
    assert world.redis.get_job_status(job_id)["error"] == "INPUT_REJECTED: bad image"
    assert world.usage(usage_id).error_detail == "bad image"


def test_an_image_gone_from_the_temp_volume_is_rejected_without_a_call(world):
    item, job_id, usage_id = place_remote(world)
    for path in image_dir(world, job_id).iterdir():
        path.unlink()
    assert run(world, usage_id) == "failed:INPUT_REJECTED"
    assert world.fake.account(TOKEN_ID).spawned == [] and world.item(item).state == "failed"


def test_an_exhausted_budget_hands_the_item_back_and_it_runs_locally(world):
    item, job_id, usage_id = place_remote(world)
    with world.Session() as db:
        from shared.engines.budget import period_start

        engine = db.get(Engine, MODAL)
        engine.provider_reported_period = period_start(engine, datetime.utcnow())
        engine.provider_reported_usd = Decimal("29.99")
        db.commit()

    assert run(world, usage_id) == "refused:BUDGET"
    assert world.usage(usage_id).status == "released" and world.fake.account(TOKEN_ID).spawned == []
    assert world.item(item).state == "waiting" and image_dir(world, job_id).is_dir()

    world.tick(at=world.now + timedelta(seconds=1))
    assert world.item(item).engine_id == LOCAL
    [local] = world.celery.named(DESCRIBE_TASK)
    assert local.kwargs["image_path"] == str(image_dir(world, job_id) / "cat.png")


def test_a_spent_provider_quota_marks_the_account_exhausted_without_counting(world):
    item, job_id, usage_id = place_remote(world)
    world.fake.account(TOKEN_ID).spawn_error = world.fake.exception.Error("workspace spending limit reached")
    assert run(world, usage_id) == "failed:QUOTA_EXHAUSTED"
    usage = world.usage(usage_id)
    assert usage.actual_usd == 0 and not usage.counts_toward_attempts
    d = world.item(item)
    assert d.state == "waiting" and d.job_failures == 0 and [e["engine_id"] for e in d.exclude_engines] == [MODAL]
    with world.Session() as db:
        assert db.get(Engine, MODAL).health == "exhausted"
    assert image_dir(world, job_id).is_dir()


def test_a_cancelled_job_discards_the_answer_and_drops_the_image(world):
    item, job_id, usage_id = place_remote(world)

    def cancel_meanwhile(request):
        with world.Session() as db:
            db.get(Job, job_id).status = JobStatus.CANCELLED
            db.commit()
        return 0, vision_response_for(request)
    world.fake.account(TOKEN_ID).behaviour = cancel_meanwhile
    assert run(world, usage_id) == "cancelled"
    assert world.usage(usage_id).outcome == "cancelled" and world.redis.get_job_result(job_id) is None
    assert not image_dir(world, job_id).exists()


# --- takeover -----------------------------------------------------------------------------------


def test_a_new_worker_resumes_a_recorded_vision_call_instead_of_spawning_again(world):
    item, job_id, usage_id = place_remote(world)
    account = world.fake.account(TOKEN_ID)
    ledger.claim_remote(usage_id, "dead:1", "attempt-v", lambda db, u, e: None, session_factory=world.Session)
    adapter = ModalAdapter({"slug": "modal_1"}, {"token_id": TOKEN_ID, "token_secret": TOKEN_SECRET},
                           modal_module=world.fake, clock=world.clock).for_feature("vision")
    call = adapter._runner().run.spawn(vision_protocol.build_request(
        attempt_key="attempt-v", media=[{"id": job_id, "operation": "describe", "suffix": ".png", "data": PNG}],
        options={"operation": "describe"}, deadline_unix=world.clock.now + 600))
    spawned = datetime.utcnow() - timedelta(minutes=5)
    ledger.record_call(usage_id, "dead:1", call.object_id, spawned, spawned + timedelta(minutes=30),
                       session_factory=world.Session)
    with world.Session() as db:
        db.get(EngineUsage, usage_id).heartbeat_at = datetime.utcnow() - timedelta(minutes=3)
        db.commit()

    assert run(world, usage_id) == "succeeded"
    assert len(account.spawned) == 1
    assert world.redis.get_job_status(job_id)["status"] == "completed"


# --- pieces ---------------------------------------------------------------------------------------


def test_the_bare_detail_drops_only_the_codes_own_prefix():
    assert remote.bare_detail("INPUT_REJECTED", "INPUT_REJECTED: INPUT_REJECTED: x") == "x"
    assert remote.bare_detail("TIMEOUT", "INPUT_REJECTED: x") == "INPUT_REJECTED: x"
    assert remote.bare_detail("AUTH", "") == ""


def test_an_odd_file_suffix_is_not_sent(tmp_path):
    path = tmp_path / "x.p-n-g"
    path.write_bytes(PNG)
    assert remote_vision.media("j", "ocr", path)()[0]["suffix"] == ""


def test_a_generation_failure_fails_the_job_but_never_clears_the_engines_failure_count(world):
    item, job_id, usage_id = place_remote(world)
    with world.Session() as db:
        db.get(Engine, MODAL).consecutive_failures = 2
        db.add(EngineFeatureState(engine_id=MODAL, feature="vision", consecutive_failures=2, updated_at=world.now))
        db.commit()
    world.fake.account(TOKEN_ID).behaviour = lambda request: (
        0, vision_response_for(request, error=("VISION_INFERENCE_FAILED", "CUDA out of memory")))
    assert run(world, usage_id) == "failed:VISION_INFERENCE_FAILED"
    status = world.redis.get_job_status(job_id)
    assert (status["error_code"], status["http_status"]) == ("VISION_INFERENCE_FAILED", 500)
    with world.Session() as db:
        assert db.get(Engine, MODAL).consecutive_failures == 2
        assert db.get(EngineFeatureState, (MODAL, "vision")).consecutive_failures == 2


# --- health is per feature: the account's transcription is not vision's (review P2) ----------


def feature_row(world, feature="vision"):
    with world.Session() as db:
        row = db.get(EngineFeatureState, (MODAL, feature))
        if row is not None:
            db.expunge(row)
        return row


def test_vision_timeouts_block_vision_on_the_account_but_never_the_accounts_transcription(world):
    add_modal(world)
    now = datetime.utcnow()
    for _ in range(remote.UNHEALTHY_AFTER_FAILURES):
        remote._mark_engine(world.Session, MODAL, "TIMEOUT", "deadline", now, feature="vision")
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        assert engine.health == "healthy" and not engine.consecutive_failures
    state = feature_row(world)
    assert state.consecutive_failures == remote.UNHEALTHY_AFTER_FAILURES
    assert state.unhealthy_until > now and state.unhealthy_reason.startswith("TIMEOUT")

    # CHECK 2 refuses vision on the account, never transcription
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        engine.limit_usd = None  # transcription's check then stops at the budget, past the health checks
        assert remote.claim_check("vision", now)(db, None, engine) == "ENGINE_UNHEALTHY"
        assert remote.claim_check("transcription", now)(db, None, engine) != "ENGINE_UNHEALTHY"
        db.rollback()

    # The dispatcher keeps vision items off it (they run locally) until the block ends
    route(world, [MODAL], [LOCAL])
    item, _ = add_vision_item(world)
    assert world.tick().placed == [(item, "local", 2)]


def test_a_missing_vision_app_blocks_only_vision_for_ten_minutes(world):
    add_modal(world)
    now = datetime.utcnow()
    remote._mark_engine(world.Session, MODAL, "NOT_DEPLOYED", "ingestify-vision not found", now, feature="vision")
    with world.Session() as db:
        assert db.get(Engine, MODAL).health == "healthy"
    state = feature_row(world)
    assert state.unhealthy_until == now + timedelta(minutes=remote.UNHEALTHY_MINUTES)


def test_vision_successes_never_reset_the_accounts_transcription_failure_count(world):
    add_modal(world)
    now = datetime.utcnow()
    remote._mark_engine(world.Session, MODAL, "INTERNAL", "whisper broke", now, feature="transcription")
    remote._mark_engine(world.Session, MODAL, None, "", now, feature="vision")
    remote._mark_engine(world.Session, MODAL, "INTERNAL", "whisper broke", now, feature="transcription")
    remote._mark_engine(world.Session, MODAL, None, "", now, feature="vision")
    remote._mark_engine(world.Session, MODAL, "INTERNAL", "whisper broke", now, feature="transcription")
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        # Three transcription failures in a row take the account out, as before the vision app existed
        assert engine.consecutive_failures == 3 and engine.health == "unhealthy"


def test_auth_and_quota_from_a_vision_call_still_mark_the_whole_account(world):
    add_modal(world)
    now = datetime.utcnow()
    remote._mark_engine(world.Session, MODAL, "AUTH", "bad token", now, feature="vision")
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        assert engine.health == "unhealthy" and engine.health_until is None


def test_a_vision_success_clears_only_the_vision_counter(world):
    add_modal(world)
    now = datetime.utcnow()
    with world.Session() as db:
        db.get(Engine, MODAL).consecutive_failures = 2
        db.commit()
    remote._mark_engine(world.Session, MODAL, "INTERNAL", "x", now, feature="vision")
    remote._mark_engine(world.Session, MODAL, None, "", now, feature="vision")
    assert feature_row(world).consecutive_failures == 0
    with world.Session() as db:
        assert db.get(Engine, MODAL).consecutive_failures == 2


def test_resetting_the_engines_health_clears_the_vision_block(world):
    from shared.engines import store

    add_modal(world)
    now = datetime.utcnow()
    remote._mark_engine(world.Session, MODAL, "COLD_START_FAILED", "boot", now, feature="vision")
    with world.Session() as db:
        store.reset_health(db, db.get(Engine, MODAL), actor_user_id=None, auth_method="cli")
    state = feature_row(world)
    assert state.unhealthy_until is None and state.consecutive_failures == 0


def test_a_remote_vision_success_raises_no_cost_divergence_alert(world, monkeypatch):
    from shared.engines import alerts
    from workers.engines.base import Usage

    sent = []
    monkeypatch.setattr(alerts, "alert", lambda *args, **kwargs: sent.append(args))
    item, job_id, usage_id = place_remote(world)
    with world.Session() as db:
        db.get(Engine, MODAL).consecutive_failures = 2  # transcription's
        db.commit()
    assert run(world, usage_id) == "succeeded"
    with world.Session() as db:
        assert db.get(Engine, MODAL).consecutive_failures == 2  # a vision success does not reset it
    usage = world.usage(usage_id)
    assert float(usage.measured_seconds) > 1.3 * float(usage.reported_seconds)  # it would have diverged
    assert sent == []
    # Transcription keeps its check
    remote._check_divergence(1, Usage(measured_seconds=11.0, reported_seconds=4.0))
    assert [args[0] for args in sent] == [alerts.COST_DIVERGENCE]


# --- completion webhook (spec 0027): the remote settle fires it like the local task ------------

HOOK_URL = "https://hooks.example.com/ingestify"


@pytest.fixture
def hooks(monkeypatch):
    """The webhook deliveries queued so far: [(job_id, delivery_id)]"""
    from workers import webhook_tasks

    calls = []
    monkeypatch.setattr(webhook_tasks.deliver_webhook, "apply_async", lambda args, **kw: calls.append(tuple(args)))
    return calls


def with_callback(world, job_id):
    with world.Session() as db:
        db.get(Job, job_id).callback_url = HOOK_URL
        db.commit()


def webhook_event(world, job_id):
    with world.Session() as db:
        return (db.get(Job, job_id).webhook_state or {}).get("event")


def test_a_remote_success_sends_job_completed_once(world, hooks):
    item, job_id, usage_id = place_remote(world)
    with_callback(world, job_id)

    assert run(world, usage_id) == "succeeded"

    assert [j for j, _ in hooks] == [job_id] and webhook_event(world, job_id) == "job.completed"
    assert run(world, usage_id) == "skipped"  # a redelivered message settles nothing again
    assert len(hooks) == 1


def test_a_florence_code_from_the_container_sends_job_failed(world, hooks):
    item, job_id, usage_id = place_remote(world)
    with_callback(world, job_id)
    world.fake.account(TOKEN_ID).behaviour = lambda request: (
        0, vision_response_for(request, error=("IMAGE_TOO_LARGE", "too big")))

    assert run(world, usage_id) == "failed:IMAGE_TOO_LARGE"

    assert [j for j, _ in hooks] == [job_id] and webhook_event(world, job_id) == "job.failed"


def test_a_request_the_ledger_fails_for_good_sends_job_failed(world, hooks):
    item, job_id, usage_id = place_remote(world, task="<OD>")  # refused by the wire format
    with_callback(world, job_id)

    assert run(world, usage_id) == "failed:INPUT_REJECTED"

    assert [j for j, _ in hooks] == [job_id] and webhook_event(world, job_id) == "job.failed"


def test_a_remote_timeout_with_an_attempt_ahead_sends_nothing(world, hooks):
    item, job_id, usage_id = place_remote(world)
    with_callback(world, job_id)
    world.fake.account(TOKEN_ID).behaviour = lambda request: (None, None)

    assert run(world, usage_id) == "failed:TIMEOUT"

    assert world.item(item).state == "waiting"  # back in the backlog: not the job's end
    assert hooks == [] and webhook_event(world, job_id) is None
