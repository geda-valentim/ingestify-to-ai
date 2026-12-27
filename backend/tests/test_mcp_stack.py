"""The MCP server in the stack: its compose overlay, the proxy route and its deploy (spec 0029)."""
import re
from pathlib import Path

import pytest

from tests.test_deploy_script import RUNNING, SERVICES, dep, mutating  # noqa: F401

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[2]
MCP = yaml.safe_load((ROOT / "docker-compose.mcp.yml").read_text())["services"]["mcp"]
CADDY = (ROOT / "deploy" / "cloudflare" / "Caddyfile").read_text()
WITH_MCP = {"STUB_SERVICES": f"{SERVICES} mcp"}


def test_the_service_has_a_cap_and_no_way_in_but_the_proxy():
    assert MCP["cpus"] == 0.5 and MCP["mem_limit"] == MCP["memswap_limit"] == "256m"
    assert not {"ports", "volumes", "env_file", "network_mode", "privileged"} & set(MCP)
    assert MCP["cap_drop"] == ["ALL"] and MCP["read_only"] is True


def test_the_service_gets_addresses_and_no_credential():
    assert set(MCP["environment"]) == {"INGESTIFY_API_URL", "MCP_ALLOWED_HOSTS", "MCP_ALLOWED_ORIGINS", "MCP_LOG_LEVEL"}
    assert ":?" in MCP["environment"]["MCP_ALLOWED_HOSTS"]  # compose refuses to start it without the public host


def test_the_container_waits_longer_than_the_server_does():
    main = (ROOT / "backend" / "mcp_service" / "__main__.py").read_text()
    server = int(re.search(r'"timeout_graceful_shutdown": (\d+)', main).group(1))
    assert int(MCP["stop_grace_period"].removesuffix("s")) > server


def test_the_proxy_sends_both_forms_of_the_address_to_the_server_before_the_api():
    assert CADDY.index("handle @mcp {") < CADDY.index("handle @api {")
    assert re.search(r"@mcp path /api/mcp /api/mcp/\*\n", CADDY)
    block = CADDY.split("handle @mcp {", 1)[1].split("handle @api {", 1)[0]
    assert "uri strip_prefix /api" in block and "reverse_proxy mcp:8000" in block
    assert "redir" not in block and "Host" not in block  # Caddy passes the public Host as it came


@pytest.mark.parametrize("changed", ["backend/mcp_service/app.py", "backend/requirements-mcp.txt", "docker/Dockerfile.mcp"])
def test_a_change_of_the_server_rebuilds_it_and_nothing_else(dep, changed):  # noqa: F811
    dep.publish(changed)
    p, calls = dep.run(running={**RUNNING, "mcp": "m1"}, **WITH_MCP)
    assert p.returncode == 0, p.stderr
    assert mutating(calls) == ["compose build mcp", "compose up -d --no-build --no-deps mcp"]


def test_a_stopped_server_is_built_and_not_started(dep):  # noqa: F811
    dep.publish("backend/mcp_service/app.py")
    p, calls = dep.run(**WITH_MCP)
    assert p.returncode == 0 and mutating(calls) == ["compose build mcp"], p.stderr


def test_a_stack_without_the_server_ignores_its_files(dep):  # noqa: F811
    dep.publish("backend/mcp_service/app.py")
    p, calls = dep.run()
    assert p.returncode == 0 and mutating(calls) == [], p.stderr


def test_the_deploy_that_brings_the_overlay_works_with_it_already_listed(dep):  # noqa: F811
    """No compose command runs before the pull: each would fail without the file"""
    stub = dep.tmp / "bin" / "docker"
    stub.write_text(stub.read_text().replace(
        "#!/bin/bash\n", '#!/bin/bash\n[ "$1" != compose ] || [ -f docker-compose.mcp.yml ] || exit 14\n', 1))
    dep.publish("docker-compose.mcp.yml")
    (dep.work / ".git" / "info" / "exclude").write_text(".env\n")
    dep.write(".env", "COMPOSE_FILE=docker-compose.yml:docker-compose.mcp.yml\n")
    assert not (dep.work / "docker-compose.mcp.yml").exists()

    p, calls = dep.run(**WITH_MCP)

    assert p.returncode == 0, p.stderr
    assert not any("up" in c.split() and "mcp" in c.split() for c in calls)  # a stopped service is not started


def test_a_forced_rebuild_includes_the_server(dep):  # noqa: F811
    p, calls = dep.run(running={**RUNNING, "mcp": "m1"}, FORCE_REBUILD="1", **WITH_MCP)
    assert p.returncode == 0 and "compose up -d --no-build --no-deps mcp" in calls, p.stderr


def test_a_server_without_build_is_named_out_loud(dep):  # noqa: F811
    dep.publish("backend/mcp_service/app.py")
    p, _ = dep.run(STUB_NO_BUILD="mcp", **WITH_MCP)
    assert "the mcp change is NOT deployed" in p.stderr


@pytest.mark.parametrize("listed", ["docker-compose.yml:docker-compose.mcp.yml", '"docker-compose.mcp.yml"'])
def test_a_rollback_to_before_the_overlay_stops_before_any_change(dep, listed):  # noqa: F811
    before = dep.base
    dep.write("docker-compose.mcp.yml", "0\n")
    dep.write(".gitignore", ".env\n")
    head = dep.commit("overlay")
    dep.vcs(dep.work, "push", "-q", "origin", "main")
    dep.write(".env", f"COMPOSE_FILE={listed}\n")
    p, calls = dep.run(DEPLOY_REF=before, **WITH_MCP)
    assert p.returncode != 0 and "docker-compose.mcp.yml" in p.stderr and "nothing was changed" in p.stderr
    assert dep.head() == head and mutating(calls) == []

    dep.write(".env", "COMPOSE_FILE=docker-compose.yml\n")
    p, _ = dep.run(DEPLOY_REF=before)
    assert p.returncode == 0 and dep.head() == before, p.stderr


@pytest.mark.parametrize("changed, rebuilt", [("docker-compose.yml", True), ("backend/api/x.py", False)])
def test_the_running_server_follows_the_compose_and_not_the_code_of_the_others(dep, changed, rebuilt):  # noqa: F811
    dep.publish(changed)
    p, calls = dep.run(running={**RUNNING, "mcp": "m1"}, **WITH_MCP)
    assert p.returncode == 0, p.stderr
    assert ("compose up -d --no-build --no-deps mcp" in calls) is rebuilt
    assert not any(c.startswith("restart") and "m1" in c.split() for c in calls)
