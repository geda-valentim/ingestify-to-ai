"""The local faces execution profile (faces-local): catalog, seed, host service and the
profile path plan -> bind -> apply -> readiness on the managed local engine.

The capacity of worker-faces can only be declared through a profile: set_binding is
refused on a managed engine (RUNTIME_OPERATION_REQUIRED). These tests run that path end
to end on SQLite, with the real seed, control service, runner and host agent `apply`;
only Docker is faked (the agent's `run`), and the readiness probe runs in this process.
"""

import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from shared.config import get_settings
from shared.engine_control import catalog, local_services
from shared.engine_control import service as control
from shared.engine_control.contracts import PlanRequest
from shared.engine_control.models import ControlHost, EngineOperation, RuntimeProfile
from shared.engines import store
from shared.engines.capacity import Binding
from shared.models import Engine
from tests.test_execution_profile_seed import INVENTORY, latest, profiles, run
from tests.test_execution_profile_seed import Session as seed_world  # noqa: F401  (fixture)

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
FACES_INVENTORY = dict(INVENTORY, services=INVENTORY["services"] + ["worker-faces"])
IMAGE = "sha256:" + "0" * 64
FACES_COMMAND = ["celery", "-A", "workers.celery_app", "worker", "--loglevel=info", "--concurrency=1",
                 "-Q", "ingestify-faces", "-n", "ingestify-faces@%h"]


def _faces_capabilities(ready=True):
    stage = {"ready": ready, "reason": None if ready else "weights_missing"}
    return {"enabled": True, "ready": ready, "models": [],
            "stages": {"face_detection": dict(stage), "face_expression_classification": dict(stage)}}


@pytest.fixture
def faces_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", True)


@pytest.fixture
def Session(seed_world, faces_on, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "engine_control_enabled", True)
    with seed_world() as db:
        db.get(ControlHost, "host-1").inventory = FACES_INVENTORY
        db.commit()
    return seed_world


@pytest.fixture
def agent_module():
    if not (SCRIPTS / "engine_host_agent.py").exists():
        pytest.skip("scripts not mounted")
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import engine_host_agent

    return engine_host_agent


# --- catalog -------------------------------------------------------------------------------------


def _entry(profile_id):
    return next(p for p in catalog.profiles() if p["id"] == profile_id)


def test_faces_local_is_a_cpu_profile_approved_with_face_analysis(monkeypatch):
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", False)
    assert not _entry("faces-local")["approved"]
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("faces-local", "local", "faces")
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", True)
    local = catalog.get("faces-local", "local", "faces")
    modal = _entry("faces-modal")
    assert (local["device"], local["footprint_gb"], local["adapters"]) == ("cpu", 0.0, ["local"])
    # The same pinned models as the Modal app, approved under the same rule
    assert (local["model"], local["revision"], local["backend"]) == (modal["model"], modal["revision"], modal["backend"])
    assert local["approved"] == modal["approved"]
    assert local["title"] != modal["title"]  # seeded profile names derive from it
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("faces-local", "modal", "faces")


# --- host services -------------------------------------------------------------------------------


def test_every_local_feature_service_can_be_registered_on_the_host(agent_module):
    import engine_host_services

    assert set(local_services.SERVICES.values()) <= engine_host_services.SERVICES
    assert "worker-faces" not in engine_host_services.SERVICE_PROFILES  # no compose profile


# --- readiness -----------------------------------------------------------------------------------


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    from workers.engine_control import readiness

    monkeypatch.setattr(readiness, "ROOT", tmp_path / "runtime")
    monkeypatch.setattr(readiness, "_ready", None)
    return readiness


def _runtime_env(monkeypatch, env):
    for key in ("INGESTIFY_RUNTIME_REVISION", "INGESTIFY_MODEL_PROFILE", "INGESTIFY_RUNTIME_FEATURE",
                "INGESTIFY_EXPECTED_DEVICE"):
        monkeypatch.setenv(key, env[key])


def test_faces_readiness_reports_the_faces_capabilities(runtime, monkeypatch):
    import workers.vision.faces as faces

    _runtime_env(monkeypatch, {"INGESTIFY_RUNTIME_REVISION": "3", "INGESTIFY_MODEL_PROFILE": "faces-local",
                               "INGESTIFY_RUNTIME_FEATURE": "faces", "INGESTIFY_EXPECTED_DEVICE": "cpu"})
    monkeypatch.setattr(faces, "capabilities", lambda: _faces_capabilities(False))
    with pytest.raises(RuntimeError, match="face_detection:weights_missing"):
        runtime.ensure()
    assert [r["ready"] for r in runtime.snapshot()] == [False]
    monkeypatch.setattr(faces, "capabilities", lambda: _faces_capabilities(True))
    ready = runtime.ensure()
    assert (ready["ready"], ready["device"], ready["feature"], ready["profile"]) == (True, "cpu", "faces", "faces-local")
    assert [(r["ready"], r["revision"]) for r in runtime.snapshot()] == [(True, "3")]


# --- seed ----------------------------------------------------------------------------------------


def test_the_seed_publishes_and_binds_the_local_faces_profile(Session):
    report = run(Session)
    with Session() as db:
        by_name = profiles(db)
        p = by_name["local — faces"]
        assert (p.status, p.adapter_type, p.feature) == ("published", "local", "faces")
        s = latest(db, p).settings
        assert s["model_profile_id"] == "faces-local"
        assert {k: v for k, v in s["binding"].items() if v is not None} == {"workers": 1, "executions_per_worker": 1}
        assert (s["desired_replicas"], s["max_replicas"], s["min_ready_replicas"]) == (1, 1, 0)
        assert s["memory_mb"] is None and s["provider_settings"] == {"host_id": "host-1"}
        assert "Padrão — Faces (MediaPipe + EmotiEffLib)" in by_name
        rp = control.latest_profile(db, "local", "faces")
        assert rp.source_profile_revision_id == p.latest_published_revision_id and rp.applied_at is None
        assert "faces" not in db.get(Engine, "local").config["features"]  # desired only
    assert ("local", "faces") in {(r["engine_id"], r["feature"]) for r in report.bound}
    assert not [r for r in report.skipped if "faces-local" in r["key"] or r["key"] == "engine:local:faces"]


def test_without_face_analysis_nothing_is_planned_for_local_faces(Session, monkeypatch):
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", False)
    report = run(Session)
    assert not [r for r in report.skipped if r["key"] == "engine:local:faces"]
    with Session() as db:
        assert "local — faces" not in profiles(db)
        assert control.latest_profile(db, "local", "faces") is None


def test_a_host_without_worker_faces_says_so(Session):
    with Session() as db:
        db.get(ControlHost, "host-1").inventory = INVENTORY
        db.commit()
    report = run(Session)
    assert ("engine:local:faces", "create", "SERVICE_NOT_REGISTERED") in {
        (r["key"], r["stage"], r["reason"]) for r in report.skipped}


def test_a_local_faces_binding_with_a_gpu_is_refused(Session):
    from workers.engine_control.local import LocalControlAdapter

    run(Session)
    with Session() as db:
        p = dict(latest(db, profiles(db)["local — faces"]).settings)
        p["binding"] = dict(p["binding"], gpu_ref="gpu0")
        with pytest.raises(Exception, match="CPU only"):
            LocalControlAdapter().validate(db.get(Engine, "local"), "faces", p, db)


# --- plan -> bind -> apply -> readiness ----------------------------------------------------------


class _Docker:
    """The agent's `run`: compose/inspect answer one running worker-faces container, and
    `docker exec ... readiness` runs the real probe here with the overlay's environment."""

    def __init__(self, agent, runtime, monkeypatch):
        self.agent, self.runtime, self.monkeypatch = agent, runtime, monkeypatch
        self.calls = []

    def overlay(self):
        return json.loads((self.agent.done_path.parent / "worker-faces.json").read_text())

    def __call__(self, argv, timeout=180):
        self.calls.append(argv)
        if argv[:2] == ["docker", "compose"] and "ps" in argv:
            return "cid-1\n"
        if argv[:2] == ["docker", "inspect"]:
            return json.dumps([{"Id": "cid-1", "State": {"Status": "running"}, "Image": IMAGE}])
        if argv[:2] == ["docker", "exec"]:
            _runtime_env(self.monkeypatch, self.overlay()["services"]["worker-faces"]["environment"])
            try:
                self.runtime.ensure()
            except RuntimeError:
                pass  # a probe that fails leaves its child not ready, as in the container
            return json.dumps(self.runtime.snapshot())
        return ""


def _apply(Session, agent_module, runtime, monkeypatch, tmp_path):
    from workers.engine_control import runner

    agent = agent_module.HostAgent.__new__(agent_module.HostAgent)
    agent.config = {"project": "ingestify-to-ai", "manifests": {"docker-compose.yml": "x"}, "cwd": str(tmp_path),
                    "services": {"worker-faces": {"image": IMAGE, "command": list(FACES_COMMAND)}},
                    "gpu_uuids": ["GPU-1"]}
    agent.done_path = tmp_path / "agent" / "state.json"
    agent.done_path.parent.mkdir()
    agent.active = None
    docker = _Docker(agent, runtime, monkeypatch)
    monkeypatch.setattr(agent, "run", docker)
    monkeypatch.setattr(agent, "check", lambda: None)
    monkeypatch.setattr(agent, "event", lambda *a, **k: None)
    monkeypatch.setattr(agent, "inventory", lambda: {"manifest_hash": FACES_INVENTORY["manifest_hash"]})
    clock = SimpleNamespace(t=0.0)
    monkeypatch.setattr(agent_module, "time", SimpleNamespace(
        monotonic=lambda: clock.__setattr__("t", clock.t + 30) or clock.t, sleep=lambda s: None))

    def assign_host(ctx, host_id):
        # What /next hands the agent and /result writes back, without HTTP
        ctx.handles({"host_id": host_id, "assigned": True})
        with Session() as db:
            op = db.get(EngineOperation, ctx.op_id)
            from shared.engine_control.models import OperationPlan

            item = {"operation_id": op.id, "generation": op.generation,
                    "plan": db.get(OperationPlan, op.plan_id).body}
        return agent.apply(item)

    monkeypatch.setattr(runner.Context, "assign_host", assign_host)
    run(Session)  # seed: create, publish and bind "local — faces"
    with Session() as db:
        engine = db.get(Engine, "local")
        plan = control.create_plan(db, engine, PlanRequest(
            type="apply_profile", feature="faces", engine_version=engine.version, drain_timeout_seconds=5), "root")
        assert plan["service"] == "worker-faces" and plan["host_id"] == "host-1"
        op = control.enqueue(db, plan["plan_id"], plan["plan_hash"], "faces-apply", "root", False)
    runner.run(op["operation_id"], Session)
    return op["operation_id"], docker


def test_the_local_faces_profile_applies_through_the_host_agent(
        Session, agent_module, runtime, monkeypatch, tmp_path):
    import workers.vision.faces as faces

    monkeypatch.setattr(faces, "capabilities", lambda: _faces_capabilities(True))
    op_id, docker = _apply(Session, agent_module, runtime, monkeypatch, tmp_path)

    with Session() as db:
        op = db.get(EngineOperation, op_id)
        assert op.state == "succeeded", (op.state, op.error)
        observed = op.result
        assert (observed["replicas_alive"], observed["ready_replicas"]) == (1, 1)
        assert observed["model_profile_id"] == "faces-local"
        engine = db.get(Engine, "local")
        assert engine.config["features"]["faces"] == {"workers": 1, "executions_per_worker": 1}
        assert db.query(RuntimeProfile).filter_by(engine_id="local", feature="faces").one().applied_at
        # The capacity stays profile-only: the legacy writer is still refused
        with pytest.raises(store.VersionConflict) as refused:
            store.set_binding(db, engine, "faces", Binding(workers=2), version=engine.version,
                              actor_user_id="root", auth_method="jwt")
        assert refused.value.code == "RUNTIME_OPERATION_REQUIRED"

    service = docker.overlay()["services"]["worker-faces"]
    assert "cpus" not in service and "mem_limit" not in service  # the compose caps (1 cpu / 2g) stay
    assert service["deploy"] == {"replicas": 1}  # no GPU device reservation
    assert service["environment"]["DEVICE"] == service["environment"]["INGESTIFY_EXPECTED_DEVICE"] == "cpu"
    assert service["environment"]["INGESTIFY_RUNTIME_FEATURE"] == "faces"
    assert service["command"][-1] == "--concurrency=1"
    assert [a for a in service["command"] if a.startswith("--concurrency")] == ["--concurrency=1"]
    up = next(argv for argv in docker.calls if "up" in argv)
    assert "--profile" not in up and up[-1] == "worker-faces" and "worker-faces=1" in up


def test_a_faces_worker_that_is_not_ready_never_publishes_the_capacity(
        Session, agent_module, runtime, monkeypatch, tmp_path):
    import workers.vision.faces as faces

    monkeypatch.setattr(faces, "capabilities", lambda: _faces_capabilities(False))
    op_id, _ = _apply(Session, agent_module, runtime, monkeypatch, tmp_path)

    with Session() as db:
        op = db.get(EngineOperation, op_id)
        assert op.state in ("failed", "needs_attention")
        assert "MODEL_READINESS_TIMEOUT" in json.dumps(op.error)
        assert "faces" not in db.get(Engine, "local").config["features"]
        assert db.query(RuntimeProfile).filter_by(engine_id="local", feature="faces").one().applied_at is None
