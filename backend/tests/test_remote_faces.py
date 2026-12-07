"""
A standalone faces run on a remote engine (faces-remote, FC5), end to end with a fake
`modal`: a POST /images/faces backlog item placed on a Modal account runs on the
ingestify-faces app through worker-remote's executor, and the image run stays the
authority of its job, exactly as with the local worker-faces:

- the executor takes the run's lease (its own holder, no usage_id on the run) and keeps
  it with the guard thread, which beats the remote attempt's accounting claim too;
- the source is the run's durable object (checksum, decode, pixel limit, preview), and
  the call carries the normalized PNG, the run's face options and recorded models;
- the call's answers are replayed through the local step loop: each step's output or
  local reason code, with the container's duration; the run writes its own report;
- completed -> settled succeeded; partial/failed/cancelled -> settled closed, the row
  done, never requeued; an image the run can never analyse ends it before any spawn;
- an engine error requeues the item and gives the run's lease back at once;
- a run whose recorded models the account does not serve is refused at the claim and
  waits for the local step; an account serving other models than the local manifest
  is never placed.
"""

import json
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from shared import image_analysis as lifecycle
from shared.config import get_settings
from shared.engines import dispatch, pricing, routing, sealing
from shared.engines.capacity import Binding
from shared.models import (Engine, EngineFeatureState, EngineUsage, FeatureRoute, ImageAnalysisRun as Run,
                           ImageAnalysisStep as Step, Job, JobDispatch, JobStatus)
from tests._engines_world import ROOT, World
from tests._fake_modal import Clock, FakeModal, faces_response_for
from tests.test_face_analysis import Pipeline, facial_seed
from tests.test_image_full_analysis import Storage
from workers.engines import faces_core, remote, remote_faces
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.modal_apps import faces_protocol, fingerprint

TOKEN_ID = "ak-RemoteFacesToken012345"
TOKEN_SECRET = "as-RemoteFacesSecret01234567890"
CPU = {"workers": 1, "executions_per_worker": 1}
MODAL = "eng-modal_1"
LOCAL = "eng-local"
MODELS = faces_core.models_info(faces_protocol.manifest())
TASK = dispatch.FULL_IMAGE_TASK


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    from shared.datalake import service
    from workers import image_full_tasks
    from workers.vision import faces
    public, private = sealing.generate_keypair()
    settings = get_settings()
    monkeypatch.setattr(settings, "engine_secrets_public_key", public)
    monkeypatch.setattr(settings, "engine_secrets_private_keys", private)
    monkeypatch.setattr(settings, "engine_secrets_private_keys_file", "")
    monkeypatch.setattr(settings, "temp_storage_path", str(tmp_path))
    storage = Storage()
    for module in (image_full_tasks, lifecycle):
        monkeypatch.setattr(module, "SessionLocal", w.Session)
        monkeypatch.setattr(module, "get_minio_client", lambda: storage)
    monkeypatch.setattr(remote_faces, "_storage", lambda: storage)
    monkeypatch.setattr(image_full_tasks, "celery_app", w.celery)
    monkeypatch.setattr(service, "enqueue_export", lambda *args, **kwargs: None)
    monkeypatch.setattr(faces, "FacePipeline", Pipeline)  # the local worker-faces, when the item runs there
    w.direct = []
    monkeypatch.setattr(image_full_tasks.run_full_image_task, "apply_async", lambda **kw: w.direct.append(kw))
    w.public, w.storage, w.tasks = public, storage, image_full_tasks
    w.fake = FakeModal()
    w.clock = Clock(start=1_000_000.0)
    w.fake.account(TOKEN_ID).clock = w.clock
    w.fake.account(TOKEN_ID).behaviour = lambda request: (1, faces_response_for(request))
    monkeypatch.setattr(remote, "adapter_factory", lambda engine, creds: ModalAdapter(
        remote.snapshot(engine), creds, modal_module=w.fake, clock=w.clock))
    remote._fingerprint.cache_clear()
    monkeypatch.setattr(remote_faces, "_prepared", None)  # the prepare slots, per test
    with w.Session() as db:
        local = db.get(Engine, LOCAL)
        local.config = {**local.config, "features": {**local.config["features"], "faces": {"workers": 1}}}
        db.commit()
    yield w
    w.close()


def add_modal(world, models=None, limit_usd="30"):
    config = {"features": {"faces": dict(CPU)}}
    deployments = {"faces": {
        "binding": dict(CPU), "protocol": faces_protocol.PROTOCOL_VERSION,
        "fingerprint": fingerprint.expected_fingerprint("faces", config, Binding(**CPU)),
        "face_models": MODELS if models is None else models,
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
        row = db.get(FeatureRoute, "faces") or FeatureRoute(feature="faces", version=0)
        row.steps = [{"engine_ids": step, "group_strategy": "priority", "position": n}
                     for n, step in enumerate(steps, start=1)]
        row.state = "active"
        row.version = (row.version or 0) + 1
        db.merge(row)
        db.commit()
    world.dispatcher_alive(datetime.utcnow())
    dispatch.reset_caches()


def new_run(world, mode="expressions", models=None, **changes):
    job_id = facial_seed((world.Session, world.storage, SimpleNamespace(id=ROOT)), mode=mode)
    with world.Session() as db:
        run = db.get(Run, job_id)
        run.options = {**run.options, "face_models": MODELS if models is None else models}
        for key, value in changes.items():
            setattr(run, key, value)
        db.commit()
    return job_id


def add_item(world, job_id):
    """The run's backlog row, remote allowed (an admin's item under remote_allowed_for=admins)"""
    with world.Session() as db:
        d = JobDispatch(feature="faces", subject_type="job", subject_id=job_id, job_id=job_id, user_id=ROOT,
                        remote_allowed=True, state="waiting",
                        payload=dispatch.faces_payload(job_id=job_id, today_queue=get_settings().faces_queue),
                        exclude_engines=[], enqueued_at=datetime.utcnow(), updated_at=datetime.utcnow())
        db.add(d)
        db.commit()
        return d.id


def tick(world):
    return world.tick(at=datetime.utcnow() + timedelta(seconds=1))


def place_remote(world, **run_changes):
    add_modal(world)
    route(world, [MODAL], [LOCAL])
    job_id = new_run(world, **run_changes)
    item = add_item(world, job_id)
    assert tick(world).placed == [(item, "modal_1", 1)]
    return item, job_id, world.item(item).usage_id


def run(world, usage_id):
    return remote.run(usage_id, session_factory=world.Session, celery=world.celery, redis_client=world.redis,
                      es_client=None)


def run_of(world, job_id):
    with world.Session() as db:
        r, j = db.get(Run, job_id), db.get(Job, job_id)
        db.expunge(r), db.expunge(j)
        return r, j


def report(world, job_id):
    return json.loads(world.storage.objects[world.job(job_id).minio_result_path])


def steps_of(world, job_id):
    with world.Session() as db:
        return {s.step_id: (s.status, s.reason_code, s.duration_ms)
                for s in db.query(Step).filter(Step.job_id == job_id)}


def faces_health(world):
    with world.Session() as db:
        state = db.get(EngineFeatureState, (MODAL, "faces"))
        return (state.consecutive_failures, state.unhealthy_until) if state else (0, None)


# --- success -------------------------------------------------------------------------------------


def test_a_faces_run_completes_on_the_faces_app_like_the_local_worker(world):
    item, job_id, usage_id = place_remote(world)
    usage = world.usage(usage_id)
    assert usage.reserved_usd == pricing.hold_usd({}, Binding(**CPU), 1, feature="faces")

    assert run(world, usage_id) == "succeeded"

    [request] = world.fake.account(TOKEN_ID).spawned
    r, job = run_of(world, job_id)
    # The call carries the run's normalized bitmap (its preview), its face options and recorded models
    assert request["image"] == world.storage.objects[r.preview_path]
    assert request["face_options"] == r.options["face_options"]
    assert request["expected_models"] == MODELS and request["live"] is False
    assert request["max_image_pixels"] == get_settings().vision_max_image_pixels

    assert r.status == "completed" and job.status == JobStatus.COMPLETED and job.minio_result_path
    assert r.holder is None and r.usage_id is None  # the run never carries the remote reservation
    # Each step is the container's answer, with the container's own duration
    assert steps_of(world, job_id) == {
        "face_detection": ("succeeded", None, 10),
        "face_movements-face-001": ("succeeded", None, 24),
        "face_expression_classification-face-001": ("succeeded", None, 77)}
    image = report(world, job_id)["image"]
    assert image["analysis_status"] == "completed" and image["profile"] == "image-faces-v1"
    assert image["detection"]["selected_count"] == 1 and len(image["faces"]) == 1
    assert world.redis.get_job_status(job_id)["status"] == "completed"

    usage = world.usage(usage_id)
    assert (usage.status, usage.outcome) == ("settled", "succeeded") and usage.output_persisted_at
    assert usage.units["images"] == 1 and usage.units["gpu"] is None and usage.units["cpu"] == 2.0
    assert usage.container_id == "ta-faces-1"
    assert world.item(item).state == "done"
    assert not (world.tmp / "images" / job_id).exists()  # nothing of the image is written to disk
    assert faces_health(world)[0] == 0
    assert run(world, usage_id) == "skipped"  # a redelivered message never runs twice
    assert len(world.fake.account(TOKEN_ID).spawned) == 1


def test_detection_mode_sends_one_call_and_runs_detection_only(world):
    item, job_id, usage_id = place_remote(world, mode="detection")
    assert run(world, usage_id) == "succeeded"
    [request] = world.fake.account(TOKEN_ID).spawned
    assert request["face_options"]["mode"] == "detection"
    assert set(steps_of(world, job_id)) == {"face_detection"}
    assert run_of(world, job_id)[0].status == "completed"


def test_the_call_deadline_never_passes_the_runs_own(world):
    # Above the room a cold start needs (else refused at the claim), below the reservation
    seconds = remote_faces.room_needed({}) + remote_faces.DEADLINE_MARGIN_SECONDS + 3
    item, job_id, usage_id = place_remote(world, deadline_at=datetime.utcnow() + timedelta(seconds=seconds))
    assert run(world, usage_id) == "succeeded"
    usage = world.usage(usage_id)
    budget = pricing.deadline_seconds(usage.reserved_usd, Decimal(str(usage.rate_usd_per_s)))
    window = (usage.deadline_at - usage.spawned_at).total_seconds()
    assert budget > seconds and window <= seconds - remote_faces.DEADLINE_MARGIN_SECONDS + 1


# --- a run whose deadline leaves no room for a cold start is never spawned -----------------------


def test_a_run_without_room_for_a_cold_start_is_refused_for_the_local_step(world):
    # POST /images/faces with deadline_seconds=5, or a run that waited most of its deadline
    item, job_id, usage_id = place_remote(world, deadline_at=datetime.utcnow() + timedelta(seconds=5))
    assert run(world, usage_id) == f"refused:{remote_faces.REFUSED_DEADLINE}"
    assert world.fake.account(TOKEN_ID).spawned == []  # no call, no cold start paid
    usage = world.usage(usage_id)
    assert (usage.status, usage.error_code, usage.actual_usd) == ("released", remote_faces.REFUSED_DEADLINE, 0)
    d = world.item(item)
    assert d.state == "waiting" and d.remote_allowed is False and d.job_failures == 0
    assert faces_health(world) == (0, None)  # the run's deadline, never the account's fault
    r, _ = run_of(world, job_id)
    assert r.holder is None and r.status not in ("completed", "failed")  # the local step may still finish it
    tick(world)
    tick(world)
    assert world.count(EngineUsage, engine_id=MODAL) == 1
    assert world.item(item).state == "assigned" and world.item(item).engine_id == LOCAL


def test_twelve_short_deadline_runs_never_block_the_faces_app(world):
    add_modal(world)
    route(world, [MODAL], [LOCAL])
    for _ in range(12):
        job_id = new_run(world, deadline_at=datetime.utcnow() + timedelta(seconds=5))
        item = add_item(world, job_id)
        assert (item, "modal_1", 1) in tick(world).placed  # the earlier ones go to the local step
        assert run(world, world.item(item).usage_id) == f"refused:{remote_faces.REFUSED_DEADLINE}"
    assert world.fake.account(TOKEN_ID).spawned == []
    assert faces_health(world) == (0, None)
    # A run with time to spare still goes to the account
    job_id = new_run(world)
    item = add_item(world, job_id)
    placed = tick(world).placed
    assert (item, "modal_1", 1) in placed
    assert run(world, world.item(item).usage_id) == "succeeded"


def test_room_used_up_while_waiting_requeues_uncounted_without_a_spawn(world, monkeypatch):
    item, job_id, usage_id = place_remote(world)
    prepare = remote_faces.prepare

    def slow_prepare(run_):  # the slot wait and the decode took the run's room
        prepare(run_)
        run_.deadline_at = datetime.utcnow() + timedelta(seconds=10)

    monkeypatch.setattr(remote_faces, "prepare", slow_prepare)
    assert run(world, usage_id) == "failed:TRANSIENT"
    assert world.fake.account(TOKEN_ID).spawned == []
    usage = world.usage(usage_id)
    assert usage.actual_usd == 0 and usage.counts_toward_attempts is False
    assert faces_health(world) == (0, None)
    assert world.item(item).state == "waiting"
    assert run_of(world, job_id)[0].holder is None  # the lease went back at once
    assert remote_faces._prepare_slots()._value == get_settings().remote_faces_max_prepared


# --- the upload slot wait: the run is checked again inside the slot, right before the spawn -----------


def saturated_upload_slot(monkeypatch, during_wait):
    """The shared upload slots are all taken: `during_wait` is what happens before this attempt gets one"""
    real = remote._upload_slot
    free = real()._value

    class Slot:
        def __enter__(self):
            during_wait()
            return real().__enter__()

        def __exit__(self, *exc):
            return real().__exit__(*exc)

    monkeypatch.setattr(remote, "_upload_slot", Slot)
    return lambda: real()._value == free


def waited(monkeypatch, world, seconds):
    """The slot wait took `seconds`: the wall clock (the run's deadline) and the adapter's clock moved on"""
    def wait():
        later = datetime.utcnow() + timedelta(seconds=seconds)

        class Later(datetime):
            @classmethod
            def utcnow(cls):
                return later

        monkeypatch.setattr(remote_faces, "datetime", Later)
        world.clock.now += seconds
    return wait


def test_a_run_cancelled_while_waiting_for_the_upload_slot_is_never_spawned(world, monkeypatch):
    item, job_id, usage_id = place_remote(world)

    def cancel():
        with world.Session() as db:
            db.get(Run, job_id).cancel_requested = True
            db.commit()

    slot_free = saturated_upload_slot(monkeypatch, cancel)
    assert run(world, usage_id) == "closed:CANCELLED"
    assert world.fake.account(TOKEN_ID).spawned == []  # the image never left, no remote charge
    usage = world.usage(usage_id)
    assert (usage.outcome, usage.actual_usd, usage.counts_toward_attempts) == ("cancelled", 0, False)
    assert usage.provider_call_id is None and usage.spawned_at is None
    assert world.item(item).state == "done"
    assert run_of(world, job_id)[0].status == "cancelled"
    assert slot_free() and remote_faces._prepare_slots()._value == get_settings().remote_faces_max_prepared


def test_a_run_lost_while_waiting_for_the_upload_slot_is_never_spawned(world, monkeypatch):
    item, job_id, usage_id = place_remote(world)

    def taken():
        with world.Session() as db:  # the run's reconcile fenced this holder out
            r = db.get(Run, job_id)
            r.holder, r.fence = "someone-else", r.fence + 1
            db.commit()

    slot_free = saturated_upload_slot(monkeypatch, taken)
    assert run(world, usage_id) == "superseded"
    assert world.fake.account(TOKEN_ID).spawned == []
    usage = world.usage(usage_id)
    assert (usage.actual_usd, usage.counts_toward_attempts, usage.provider_call_id) == (0, False, None)
    assert slot_free()


def test_the_upload_slot_wait_never_extends_the_call_past_the_runs_deadline(world, monkeypatch):
    room = remote_faces.room_needed({}) + remote_faces.DEADLINE_MARGIN_SECONDS
    seconds = room + 40
    item, job_id, usage_id = place_remote(world, deadline_at=datetime.utcnow() + timedelta(seconds=seconds))
    slot_free = saturated_upload_slot(monkeypatch, waited(monkeypatch, world, 30))
    assert run(world, usage_id) == "succeeded"
    usage = world.usage(usage_id)
    window = (usage.deadline_at - usage.spawned_at).total_seconds()
    # What was left of the run's deadline after the 30 s wait, not what was left before it
    assert window <= seconds - 30 - remote_faces.DEADLINE_MARGIN_SECONDS + 1
    request = world.fake.account(TOKEN_ID).spawned[0]
    assert (datetime.utcfromtimestamp(request["deadline_unix"]) - usage.spawned_at).total_seconds() <= window
    assert slot_free()


def test_room_used_up_while_waiting_for_the_upload_slot_requeues_without_a_spawn(world, monkeypatch):
    room = remote_faces.room_needed({}) + remote_faces.DEADLINE_MARGIN_SECONDS
    item, job_id, usage_id = place_remote(world, deadline_at=datetime.utcnow() + timedelta(seconds=room + 20))
    slot_free = saturated_upload_slot(monkeypatch, waited(monkeypatch, world, 30))
    assert run(world, usage_id) == "failed:TRANSIENT"
    assert world.fake.account(TOKEN_ID).spawned == []
    usage = world.usage(usage_id)
    assert usage.actual_usd == 0 and usage.counts_toward_attempts is False
    assert faces_health(world) == (0, None)
    assert world.item(item).state == "waiting"
    assert run_of(world, job_id)[0].holder is None
    assert slot_free()


# --- the run ends with another report: the item is done, never requeued ------------------------------


def test_a_step_the_container_failed_ends_the_run_partial_and_closes_the_item(world):
    world.fake.account(TOKEN_ID).behaviour = lambda request: (1, faces_response_for(
        request, failed={"face_expression_classification": "face_association_ambiguous"}))
    item, job_id, usage_id = place_remote(world)
    assert run(world, usage_id) == "closed:PARTIAL"
    r, job = run_of(world, job_id)
    assert r.status == "partial" and job.status == JobStatus.PARTIAL
    assert steps_of(world, job_id)["face_expression_classification-face-001"] == \
        ("failed", "face_association_ambiguous", 1)
    usage = world.usage(usage_id)
    assert (usage.status, usage.outcome, usage.counts_toward_attempts) == ("settled", "failed", True)
    assert usage.actual_usd > 0 and usage.container_id == "ta-faces-1" and usage.output_persisted_at
    assert world.item(item).state == "done" and world.item(item).job_failures == 0
    assert faces_health(world)[0] == 0  # the call worked: never the engine's fault
    tick(world)
    assert world.count(EngineUsage) == 1 and run_of(world, job_id)[1].status == JobStatus.PARTIAL


def test_a_failed_detection_skips_the_dependent_steps(world):
    world.fake.account(TOKEN_ID).behaviour = lambda request: (1, faces_response_for(
        request, failed={"face_detection": "inference_failed"}))
    item, job_id, usage_id = place_remote(world)
    assert run(world, usage_id) == "closed:FAILED"
    assert run_of(world, job_id)[0].status == "failed"
    # As the local worker: the dependent families are reported skipped, never run
    assert steps_of(world, job_id) == {"face_detection": ("failed", "inference_failed", 1),
                                       "face_movements": ("skipped", "dependency_failed", 0),
                                       "face_expression_classification": ("skipped", "dependency_failed", 0)}
    assert world.item(item).state == "done"


def test_a_cancel_while_the_call_runs_writes_the_cancelled_report(world):
    item, job_id, usage_id = place_remote(world)

    def cancel(call):
        with world.Session() as db:
            db.get(Run, job_id).cancel_requested = True
            db.commit()
    world.fake.account(TOKEN_ID).on_poll = cancel
    assert run(world, usage_id) == "closed:CANCELLED"
    assert run_of(world, job_id)[0].status == "cancelled"
    usage = world.usage(usage_id)
    assert (usage.outcome, usage.counts_toward_attempts) == ("cancelled", False) and usage.actual_usd > 0
    assert world.item(item).state == "done"


def test_an_image_the_run_can_never_analyse_ends_it_before_any_spawn(world):
    item, job_id, usage_id = place_remote(world)
    with world.Session() as db:
        db.get(Job, job_id).file_checksum = "0" * 64
        db.commit()
    assert run(world, usage_id) == "closed:SOURCE_CHECKSUM_MISMATCH"
    assert world.fake.account(TOKEN_ID).spawned == []
    assert run_of(world, job_id)[0].status == "failed"
    assert report(world, job_id)["image"]["reason_code"] == "source_checksum_mismatch"
    usage = world.usage(usage_id)
    assert (usage.status, usage.outcome, usage.actual_usd) == ("settled", "failed", 0)
    assert world.item(item).state == "done"


def test_an_undecodable_image_ends_the_run_before_any_spawn(world):
    item, job_id, usage_id = place_remote(world)
    import hashlib
    with world.Session() as db:
        r, job = db.get(Run, job_id), db.get(Job, job_id)
        world.storage.objects[r.source_path] = b"not an image at all"
        job.file_checksum = hashlib.sha256(b"not an image at all").hexdigest()
        db.commit()
    assert run(world, usage_id) == "closed:EXECUTION_INTERRUPTED"
    assert world.fake.account(TOKEN_ID).spawned == []
    assert report(world, job_id)["image"]["reason_code"] == "execution_interrupted"
    assert world.item(item).state == "done" and faces_health(world) == (0, None)


def test_production_sessions_run_the_same_attempt(world):
    """worker-remote passes no session factory: every module opens shared.database's"""
    item, job_id, usage_id = place_remote(world)
    assert remote.run(usage_id, celery=world.celery, redis_client=world.redis, es_client=None) == "succeeded"
    assert run_of(world, job_id)[0].status == "completed" and world.item(item).state == "done"


def test_the_models_a_run_records_are_the_ones_a_deploy_records():
    """
    The claim check compares them as values: the API records the worker-faces heartbeat's
    models (workers.vision.faces.capabilities, through Redis JSON) and a deploy the
    container's verified list, which must equal apps.FACES.meta_expect
    """
    from shared.face_analysis import FaceModelInfo, manifest
    from workers.engines.modal_apps import apps
    heartbeat = json.loads(json.dumps([FaceModelInfo.model_validate(e).model_dump() for e in manifest()["models"]]))
    assert heartbeat == apps.FACES.meta_expect["face_models"] == json.loads(json.dumps(MODELS))


def test_a_pixel_limit_ends_the_run_with_the_local_code(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "vision_max_image_pixels", 10)
    item, job_id, usage_id = place_remote(world)
    assert run(world, usage_id) == "closed:IMAGE_PIXEL_LIMIT"
    assert world.fake.account(TOKEN_ID).spawned == []
    assert report(world, job_id)["image"]["reason_code"] == "image_pixel_limit"


# --- the run is not this attempt's ------------------------------------------------------------------


def test_a_run_leased_elsewhere_gives_way_without_spawning(world):
    item, job_id, usage_id = place_remote(world)
    assert lifecycle.claim(job_id, "someone-else")  # a live holder (30 s lease)
    assert run(world, usage_id) == "superseded"
    assert world.fake.account(TOKEN_ID).spawned == []
    usage = world.usage(usage_id)
    assert (usage.outcome, usage.actual_usd, usage.counts_toward_attempts) == ("cancelled", 0, False)
    assert world.item(item).state == "done"
    assert run_of(world, job_id)[0].holder == "someone-else"  # untouched


def test_an_engine_error_requeues_the_item_and_gives_the_run_back_at_once(world):
    item, job_id, usage_id = place_remote(world)
    world.fake.account(TOKEN_ID).deployed = False
    assert run(world, usage_id) == "failed:NOT_DEPLOYED"
    r, job = run_of(world, job_id)
    assert r.holder is None and r.lease_until is None and r.status == "processing"
    assert job.status == JobStatus.PROCESSING  # the backlog never writes the run's job
    d = world.item(item)
    assert d.state == "waiting" and MODAL in [e["engine_id"] for e in d.exclude_engines]
    assert faces_health(world)[1] is not None  # faces' own health, never the account's
    with world.Session() as db:
        assert db.get(Engine, MODAL).health == "healthy"
    # The next tick places it on the local worker, which completes the run
    tick(world)
    sent = [s for s in world.celery.named(TASK) if s.kwargs.get("job_id") == job_id]
    assert sent and sent[-1].queue == get_settings().faces_queue
    world.tasks.run_full_image_task.run(**sent[-1].kwargs)
    assert run_of(world, job_id)[0].status == "completed"


# --- the face models ----------------------------------------------------------------------------------


def test_a_run_recorded_with_other_models_waits_for_the_local_step(world):
    item, job_id, usage_id = place_remote(world, models=[{"operation": "face_detection", "model_id": "old"}])
    assert run(world, usage_id) == f"refused:{remote_faces.REFUSED_MODELS}"
    assert world.fake.account(TOKEN_ID).spawned == []
    usage = world.usage(usage_id)
    assert (usage.status, usage.error_code, usage.actual_usd) == ("released", remote_faces.REFUSED_MODELS, 0)
    d = world.item(item)
    assert d.state == "waiting" and d.remote_allowed is False
    assert faces_health(world) == (0, None)  # no engine blame
    # Two ticks later it has never gone back to the account: the local step has it
    tick(world)
    tick(world)
    assert world.count(EngineUsage, engine_id=MODAL) == 1
    assert world.item(item).state == "assigned" and world.item(item).engine_id == LOCAL


def test_an_account_serving_other_models_than_the_local_manifest_is_never_placed(world):
    add_modal(world, models=[{"operation": "face_detection", "model_id": "other"}])
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        assert remote.engine_deploy_state(engine, "faces", Binding(**CPU)) == "needs_redeploy"
        assert any("face models" in p for p in routing.remote_problems(engine, "faces"))
    route(world, [MODAL], [LOCAL])
    item = add_item(world, new_run(world))
    assert tick(world).placed == [(item, "local", 2)]


def test_the_faces_strategy_is_registered_and_holds_nothing_on_the_run(world):
    assert isinstance(remote.REMOTE_FEATURES["faces"], remote.FacesRemote)
    assert remote.REMOTE_FEATURES["faces"].releases_input is False
    assert remote.LOCAL_ONLY_REFUSALS == {remote_faces.REFUSED_MODELS, remote_faces.REFUSED_DEADLINE}
    assert len(remote_faces.REFUSED_MODELS) <= 32 and len(remote_faces.REFUSED_DEADLINE) <= 32


# --- worker-remote memory: bounded decodes, the PNG dropped at the spawn ----------------------------


def test_the_png_and_the_slot_go_as_soon_as_the_call_is_spawned(world, monkeypatch):
    item, job_id, usage_id = place_remote(world)
    seen = []
    finish = remote_faces.finish

    def watching(run_, output):
        seen.append((run_.png, run_.slot, remote_faces._prepare_slots()._value))
        return finish(run_, output)

    monkeypatch.setattr(remote_faces, "finish", watching)
    assert run(world, usage_id) == "succeeded"
    # While the call ran and its answer was replayed, nothing of the image was held
    assert seen == [(None, False, get_settings().remote_faces_max_prepared)]


@pytest.mark.parametrize("failure", ["transient", "closed"])
def test_a_prepare_that_fails_gives_its_slot_back(world, monkeypatch, failure):
    from workers import image_full_tasks
    from shared.image_analysis import LostLease
    item, job_id, usage_id = place_remote(world)

    def broken(*args, **kwargs):
        if failure == "transient":
            raise image_full_tasks.SourceUnavailable("storage down")
        raise LostLease("image_pixel_limit")

    monkeypatch.setattr(image_full_tasks, "prepare_source", broken)
    outcome = run(world, usage_id)
    assert outcome == ("failed:TRANSIENT" if failure == "transient" else "closed:IMAGE_PIXEL_LIMIT")
    assert world.fake.account(TOKEN_ID).spawned == []
    assert remote_faces._prepare_slots()._value == get_settings().remote_faces_max_prepared


def test_concurrent_attempts_never_decode_more_images_than_the_slots(monkeypatch):
    """Many worker-remote threads on faces at once: at most remote_faces_max_prepared PNGs exist"""
    import threading
    import time as _time
    from workers import image_full_tasks

    monkeypatch.setattr(get_settings(), "remote_faces_max_prepared", 2)
    monkeypatch.setattr(remote_faces, "_prepared", None)
    lock, live, peak = threading.Lock(), [0], [0]

    def prepare_source(*args, **kwargs):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        _time.sleep(0.05)
        return SimpleNamespace(bitmap=SimpleNamespace(close=lambda: None), preview_path="p", preview_png=b"png",
                               width=1, height=1)

    monkeypatch.setattr(image_full_tasks, "prepare_source", prepare_source)

    def attempt():
        control = SimpleNamespace(check=lambda force=False: True, reason=None)
        run_ = remote_faces.FaceRun("job", "holder", 1, {}, "src", datetime.utcnow() + timedelta(minutes=5),
                                    control, None, None)
        remote_faces.hold(run_)
        remote_faces.prepare(run_)
        assert run_.png == b"png"
        _time.sleep(0.05)  # the upload slot and the spawn: the PNG is still held
        with lock:
            live[0] -= 1  # the spawn took the bytes
        remote_faces.release(run_)
        remote_faces.release(run_)  # idempotent (end() releases again)

    threads = [threading.Thread(target=attempt) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert peak[0] == 2
    assert remote_faces._prepare_slots()._value == 2
