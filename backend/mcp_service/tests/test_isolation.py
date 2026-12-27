"""The service stands alone (CA14), and the fake API of these tests answers like the real one."""

import ast
import json
from pathlib import Path

import pytest

from mcp_service.config import settings_from
from mcp_service.tests.fake_api import created, job, markdown_result

PACKAGE = Path(__file__).resolve().parents[1]
REPOSITORY = PACKAGE.parents[1]
ADDRESSES = {"INGESTIFY_API_URL": "http://api:8000/", "MCP_ALLOWED_HOSTS": "dev.example.test, mcp:*"}


def modules():
    return [(path, ast.parse(path.read_text())) for path in PACKAGE.glob("*.py")]


def test_it_imports_nothing_of_the_api_nor_a_client_of_its_stores():
    imported = set()
    for _, tree in modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {name.name.split(".")[0] for name in node.names}
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0
                imported.add(node.module.split(".")[0])
    third_party = {"anyio", "httpx2", "mcp", "mcp_types", "pydantic", "starlette", "uvicorn"}
    assert third_party <= imported
    standard = {"ast", "collections", "contextlib", "dataclasses", "http", "logging", "math", "os", "re", "sys",
                "typing", "urllib", "uuid"}
    assert imported <= third_party | standard | {"mcp_service"}


def test_its_environment_is_four_variables_and_none_is_a_secret():
    read = set()

    class Recorder(dict):
        def get(self, name, default=None):
            read.add(name)
            return super().get(name, default)

    settings_from(Recorder(ADDRESSES))
    assert read == {"INGESTIFY_API_URL", "MCP_ALLOWED_HOSTS", "MCP_ALLOWED_ORIGINS", "MCP_LOG_LEVEL"}
    using = [path.name for path, tree in modules()
             if any(isinstance(node, ast.Attribute) and node.attr in ("environ", "getenv") for node in ast.walk(tree))]
    assert using == ["config.py"]


def test_the_settings():
    settings = settings_from(ADDRESSES)
    assert settings.api_url == "http://api:8000"
    assert settings.allowed_hosts == ["dev.example.test", "mcp:*"]
    assert (settings.allowed_origins, settings.log_level) == ([], "INFO")


@pytest.mark.parametrize("name, value", [
    ("INGESTIFY_API_URL", ""), ("INGESTIFY_API_URL", "api:8000"), ("INGESTIFY_API_URL", "http://user:pw@api:8000"),
    ("INGESTIFY_API_URL", "http://:pw@api:8000"), ("INGESTIFY_API_URL", "http://@api:8000"),
    ("MCP_ALLOWED_HOSTS", " , "), ("MCP_LOG_LEVEL", "LOUD")])
def test_it_does_not_start_with_a_bad_setting_and_does_not_print_it(name, value):
    with pytest.raises(ValueError, match=name) as refused:
        settings_from({**ADDRESSES, name: value})
    assert "pw" not in str(refused.value)


@pytest.fixture(scope="module")
def openapi():
    return json.loads((REPOSITORY / "frontend/docs/doc2md_openapi.json").read_text())


@pytest.mark.parametrize("schema, body", [
    ("JobCreatedResponse", created()), ("JobStatusResponse", job("processing", 1, transcribed_seconds=1.0,
                                                                 media_duration=2.0)),
    ("JobResultResponse", markdown_result("text"))])
def test_the_fake_answers_have_the_fields_of_the_real_ones(schema, body, openapi):
    declared = openapi["components"]["schemas"][schema]
    assert set(declared["required"]) <= body.keys() <= declared["properties"].keys()


@pytest.mark.parametrize("method, path, uses", [
    ("get", "/api-keys/current", {"scope"}),
    ("post", "/transcribe/url", {"url", "language", "name", "project", "diarize"}),
    ("get", "/jobs/{job_id}", {"job_id"}),
    ("get", "/jobs/{job_id}/result", {"job_id", "format"}),
])
def test_the_routes_it_calls_exist_in_the_api(method, path, uses, openapi):
    route = openapi["paths"].get(path, {}).get(method)
    if route is None and path in ("/api-keys/current", "/transcribe/url"):
        pytest.skip(f"{path} is not in the API yet: specs 0028 P3 and 0029 M2")
    names = {parameter["name"] for parameter in route.get("parameters", [])}
    body = route.get("requestBody") or route["responses"]["200"]
    reference = body["content"]["application/json"]["schema"].get("$ref", "").rpartition("/")[2]
    names |= openapi["components"]["schemas"].get(reference, {}).get("properties", {}).keys()
    assert uses <= names
