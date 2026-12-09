"""
Faces overflow to Modal (faces-remote, FC6): a faces route accepts remote engines,
validated like a vision route (a local step is required, local and remote engines
never share a step, a remote step without conditions overflows at `min_backlog=20`),
plus the remote capacity every route checks. End to end with a fake `modal`:
POST /images/faces runs saturate worker-faces, only the run that finds the backlog at
the threshold goes to modal_1, its report is the run's own and a waiting caller reads
it. Only users allowed remote work (remote_allowed_for=admins: ROOT) ever overflow.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from shared.config import get_settings
from shared.engines import dispatch, routing, sealing
from shared.engines.capacity import Binding
from shared.models import Engine, EngineUsage, JobDispatch, JobStatus
from tests._engines_world import ALICE, ROOT
from tests.test_face_analysis import facial_seed
from tests.test_remote_faces import (CPU, LOCAL, MODAL, MODELS, TOKEN_ID, add_modal, report, run, run_of,  # noqa: F401
                                     world)
from workers.engines import remote
from workers.engines.modal_apps import faces_protocol, fingerprint

THRESHOLD = routing.FACES_OVERFLOW_MIN_BACKLOG


def save_route(world, *steps, **values):
    """The route as the admin API saves it: CLI-parsed steps, full validation (deploy fingerprint included)"""
    spec = routing.RouteSpec(steps=[routing.parse_step(text) for text in steps], **values)
    with world.Session() as db:
        route, warnings = routing.put_route(db, "faces", spec, version=None, actor_user_id=None, auth_method="cli",
                                            fingerprint_of=remote.expected_fingerprint,
                                            remote_worker_alive=lambda: True)
        saved = route.steps
    world.dispatcher_alive(datetime.utcnow())
    dispatch.reset_caches()
    return saved, warnings


def submit(world, user=ROOT):
    """A POST /images/faces run as the API leaves it, then the reconcile's dispatch() (the real submit)"""
    job_id = facial_seed((world.Session, world.storage, SimpleNamespace(id=user)))
    with world.Session() as db:
        from shared.models import ImageAnalysisRun
        r = db.get(ImageAnalysisRun, job_id)
        r.options = {**r.options, "face_models": MODELS}
        r.dispatch_after = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    world.tasks.dispatch(job_id)
    return job_id


def item_of(world, job_id):
    with world.Session() as db:
        d = db.query(JobDispatch).filter(JobDispatch.job_id == job_id).one()
        db.expunge(d)
        return d


def tick(world):
    return world.tick(at=datetime.utcnow() + timedelta(seconds=1))


def on_modal(world):
    return world.count(EngineUsage, engine_id=MODAL)


# --- validation ----------------------------------------------------------------------------------


def test_a_remote_faces_step_without_conditions_overflows_at_twenty(world):
    add_modal(world)
    steps, warnings = save_route(world, "local", "modal_1")
    assert THRESHOLD == 20 and "faces" in routing.REMOTE_ROUTABLE_FEATURES
    assert steps[0]["engine_ids"] == [LOCAL] and "when" not in steps[0]
    assert steps[1]["engine_ids"] == [MODAL] and steps[1]["when"] == {"min_backlog": 20}
    assert warnings == []
    steps, _ = save_route(world, "local", "modal_1 min_backlog=3")
    assert steps[1]["when"] == {"min_backlog": 3}


def test_a_faces_route_refuses_mixed_steps_and_a_remote_only_route(world):
    add_modal(world)
    with pytest.raises(routing.RouteError, match="cannot mix local and remote"):
        save_route(world, "local,modal_1")
    with pytest.raises(routing.RouteError, match="faces route with a remote step needs a local step"):
        save_route(world, "modal_1", remote_allowed_for="all", user_period_limit_usd=5,
                   remote_data_notice="face images go to Modal")
    with pytest.raises(routing.RouteError, match="needs a local step"):
        save_route(world, "modal_1")


def test_a_modal_account_without_the_faces_app_or_with_a_gpu_binding_is_refused(world):
    add_modal(world)
    with world.Session() as db:
        db.get(Engine, MODAL).deployments = {}
        db.commit()
    with pytest.raises(routing.RouteError, match="faces is not_deployed") as exc:
        save_route(world, "local", "modal_1")
    assert exc.value.status == 409
    with world.Session() as db:
        db.get(Engine, MODAL).config = {"features": {"transcription": {"gpu_type": "L4", "workers": 1}}}
        db.commit()
    with pytest.raises(routing.RouteError, match="has no capacity for faces"):
        save_route(world, "local", "modal_1")


def _account(world, n, features):
    """modal_n with every feature of production plus faces (only faces needs to be deployed)"""
    config = {"features": features}
    blob, kid = sealing.seal({"token_id": f"{TOKEN_ID}{n}", "token_secret": "s" * 32}, world.public, f"eng-modal_{n}")
    with world.Session() as db:
        db.add(Engine(id=f"eng-modal_{n}", slug=f"modal_{n}", display_name=f"Modal {n}", adapter_type="modal",
                      config=config, status="active", health="healthy", credentials_sealed=blob,
                      credentials_key_id=kid, credentials_masked={}, limit_usd=Decimal("30"),
                      min_remaining_usd=Decimal("0.5"),
                      deployments={"faces": {"binding": dict(CPU), "protocol": faces_protocol.PROTOCOL_VERSION,
                                             "fingerprint": fingerprint.expected_fingerprint(
                                                 "faces", config, Binding(**CPU)),
                                             "face_models": MODELS}}))
        db.commit()


def test_the_remote_capacity_counts_faces_with_every_other_feature_of_the_accounts(world, monkeypatch):
    t4 = {"gpu_type": "T4", "workers": 1}
    features = {"transcription": {"gpu_type": "L4", "workers": 1}, "vision": dict(t4),
                "document_conversion": dict(t4), "faces": dict(CPU)}
    for n in (1, 2, 3, 4):
        _account(world, n, features)
    accounts = "modal_1,modal_2,modal_3,modal_4"
    with world.Session() as db:
        steps, _ = routing.validate(db, "faces", routing.RouteSpec(steps=[routing.parse_step("local"),
                                                                          routing.parse_step(accounts)]),
                                    fingerprint_of=remote.expected_fingerprint, remote_worker_alive=lambda: True)
        assert routing.remote_capacity(db, steps) == 16  # 4 accounts x 4 features
    assert routing.remote_threads_available() == 30  # REMOTE_WORKER_CONCURRENCY=32 - 2 (spec 0025 F3)
    monkeypatch.setattr(get_settings(), "remote_worker_concurrency", 17)
    with world.Session() as db, pytest.raises(routing.RouteError, match=r"remote capacity \(16\)") as exc:
        routing.validate(db, "faces", routing.RouteSpec(steps=[routing.parse_step("local"),
                                                               routing.parse_step(accounts)]),
                         fingerprint_of=remote.expected_fingerprint, remote_worker_alive=lambda: True)
    assert exc.value.status == 409


# --- end to end: worker-faces saturated -> overflow to Modal -> the run's report ----------------------


def test_faces_overflow_to_modal_only_at_the_threshold_and_the_caller_reads_the_report(world):
    from api.image_full_routes import _terminal_job
    add_modal(world)
    save_route(world, "local", "modal_1")
    # worker-faces (capacity 1) is busy with one run
    first = submit(world)
    assert tick(world).placed == [(item_of(world, first).id, "local", 1)]

    queued = [submit(world) for _ in range(THRESHOLD - 1)]
    oldest = item_of(world, queued[0])
    assert oldest.remote_allowed is True and oldest.state == "waiting"
    assert tick(world).placed == [] and on_modal(world) == 0  # threshold - 1 waiting: worker-faces' turn

    queued.append(submit(world))  # the threshold: the oldest waiting run overflows
    assert tick(world).placed == [(oldest.id, "modal_1", 2)]
    assert on_modal(world) == 1 and world.count(JobDispatch, feature="faces", state="waiting") == THRESHOLD - 1

    assert run(world, item_of(world, queued[0]).usage_id) == "succeeded"
    [request] = world.fake.account(TOKEN_ID).spawned
    assert request["expected_models"] == MODELS
    r, job = run_of(world, queued[0])
    assert r.status == "completed" and job.status == JobStatus.COMPLETED
    assert report(world, queued[0])["image"]["faces"][0]["expression"]["status"] == "succeeded"
    assert item_of(world, queued[0]).state == "done"
    # wait=true and GET /jobs/{id}/result read the run's own report
    assert _terminal_job(world.engine, queued[0]) == ("completed", job.minio_result_path)


def test_a_users_runs_without_remote_access_never_overflow(world):
    add_modal(world)
    save_route(world, "local", "modal_1")
    submit(world, ALICE)
    tick(world)
    waiting = [submit(world, ALICE) for _ in range(THRESHOLD + 2)]
    assert all(item_of(world, job_id).remote_allowed is False for job_id in waiting)
    tick(world)
    assert on_modal(world) == 0


def test_the_runbooks_cpu_bindings_are_accepted_as_the_cli_writes_them(world):
    """set-capacity modal_N faces --workers 1 and set-capacity local faces --workers 1 (no GPU)"""
    from shared.engines.store import set_binding
    add_modal(world)
    with world.Session() as db:
        for engine_id in (MODAL, LOCAL):
            engine = db.get(Engine, engine_id)
            set_binding(db, engine, "faces", Binding(workers=1, executions_per_worker=1), version=None,
                        actor_user_id=None, auth_method="cli")
            assert engine.config["features"]["faces"] == {"workers": 1, "executions_per_worker": 1}
        with pytest.raises(Exception, match="CPU only"):
            set_binding(db, db.get(Engine, MODAL), "faces", Binding(workers=1, gpu_type="T4"), version=None,
                        actor_user_id=None, auth_method="cli")
