"""worker-media in the stack: its compose service and its place in the deploy (spec 0029)."""
from pathlib import Path

import pytest

from shared.config import get_settings
from tests.test_deploy_script import RUNNING, SERVICES, dep, mutating  # noqa: F401

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
SHARED = ("MEDIA_QUEUE", "MEDIA_DOWNLOAD_TIMEOUT_SECONDS")


def services(name="docker-compose.yml"):
    return yaml.safe_load((ROOT / name).read_text())["services"]


def environment(service):
    return dict(line.split("=", 1) for line in service["environment"])


def test_it_serves_its_queue_only_with_two_slots():
    command = services()["worker-media"]["command"]
    assert command.split("-Q ")[1].split()[0] == environment(services()["api"])["MEDIA_QUEUE"]
    assert "--concurrency=2" in command and "-n ingestify-media@%h" in command and " -B" not in command
    others = [s["command"] for name, s in services().items() if name != "worker-media" and "-Q" in str(s.get("command"))]
    assert others and not any("ingestify-media" in c for c in others)


def test_the_api_and_the_worker_read_the_same_values_and_the_code_the_same_defaults():
    api, worker = (environment(services()[name]) for name in ("api", "worker-media"))
    for name in SHARED:
        assert api[name] == worker[name]
        assert api[name] == f"${{{name}:-{get_settings().__class__.model_fields[name.lower()].default}}}"


def test_it_is_the_cpu_worker_with_the_same_files_and_identity():
    """`extends` brings the image, ./tmp, IAM_MODE and ADMIN_USER_IDS: nothing here replaces them"""
    media = services()["worker-media"]
    assert media["extends"] == services()["worker-audio"]["extends"] == {"service": "worker"}
    assert not {"build", "image", "volumes", "networks", "ports", "profiles"} & set(media)
    inherited = {"IAM_MODE", "ADMIN_USER_IDS", "TEMP_STORAGE_PATH"}
    assert not inherited & set(environment(media)) and inherited <= set(environment(services()["worker"]))
    assert "./tmp:/tmp/ingestify" in services()["worker"]["volumes"]
    assert environment(media)["DEVICE"] == "cpu"
    assert "worker-media" not in services("docker-compose.gpu.yml")


def test_it_is_one_capped_replica_that_does_not_swap():
    media = services()["worker-media"]
    assert media["cpus"] == "${MEDIA_WORKER_CPUS:-1.0}"
    assert media["mem_limit"] == media["memswap_limit"] == "${MEDIA_WORKER_MEM_LIMIT:-1g}"
    assert media["deploy"] == {"replicas": 1}  # `worker`, which it extends, has 5


def test_its_stop_never_holds_a_deploy_longer_than_the_other_workers_do():
    """One `up` recreates every service and starts none before all the old containers have stopped"""
    def grace(name):
        return int(services()[name]["stop_grace_period"].removesuffix("s"))
    assert 10 < grace("worker-media") <= grace("worker-remote")


def test_the_overlays_treat_it_as_the_other_workers():
    control, prod = services("docker-compose.engine-control.yml"), services("docker-compose.prod.yml")
    assert control["worker-media"] == control["worker-audio"]
    assert "ENVIRONMENT=production" in prod["worker-media"]["environment"]


@pytest.mark.parametrize("service", ["worker-media", "worker-faces"])
def test_a_code_change_restarts_it_and_a_new_image_recreates_it(dep, service):  # noqa: F811
    stack = {"STUB_SERVICES": f"{SERVICES} {service}"}
    running = {**RUNNING, service.replace("-", "_"): "m1\nm2"}
    dep.publish("backend/shared/x.py")
    p, calls = dep.run(running=running, **stack)
    assert p.returncode == 0, p.stderr
    [restart] = mutating(calls)
    assert restart.startswith("restart ") and {"m1", "m2"} <= set(restart.split())

    dep.publish("backend/requirements.txt")
    p, calls = dep.run(running=running, **stack)
    assert p.returncode == 0, p.stderr
    build, up = mutating(calls)
    assert build.startswith("compose build ") and service in build.split()
    assert "--force-recreate" in up and f"--scale {service}=2" in up


def test_a_stopped_one_is_built_and_not_started(dep):  # noqa: F811
    dep.publish("docker-compose.yml")
    p, calls = dep.run(STUB_SERVICES=f"{SERVICES} worker-media")
    assert p.returncode == 0, p.stderr
    assert any(c.startswith("compose build ") and "worker-media" in c.split() for c in calls)
    assert not any("up" in c.split() and "worker-media" in c.split() for c in calls)


def test_the_deploy_warns_about_the_running_tasks_of_each_worker(dep):  # noqa: F811
    stub = dep.tmp / "bin" / "docker"
    stub.write_text(stub.read_text().replace("#!/bin/bash\n", """#!/bin/bash\n[ "$1" != exec ] || echo "{'id': 't'}"\n""", 1))
    dep.publish("backend/shared/x.py")
    p, calls = dep.run(running={**RUNNING, "worker_media": "m1", "worker_faces": "c1"},
                       STUB_SERVICES=f"{SERVICES} worker-media worker-faces")
    for service, container, node in (("worker", "w1", "ingestify-worker@"), ("worker-audio", "u1", "ingestify-audio@"),
                                     ("worker-media", "m1", "ingestify-media@"), ("worker-faces", "c1", "ingestify-faces@")):
        assert any(c.startswith(f"exec {container} ") and node in c for c in calls), service
        assert f"{service} has ACTIVE tasks" in p.stderr


def test_the_engine_control_runbook_lists_every_celery_service():
    """Its check refuses to go on when a node that is not on the list answers"""
    runbook = (ROOT / "docs" / "runbooks" / "engine-control-bootstrap.md").read_text()
    listed = set(runbook.split("grep -E '^(", 1)[1].split(")", 1)[0].split("|"))
    celery = {name for name, s in services().items() if " worker " in str(s.get("command"))}
    assert celery | {"worker"} <= listed
