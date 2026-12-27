"""Nothing a caller sent or read is in the logs, at DEBUG and over real sockets: CA19."""

import io
import logging
import socket
from contextlib import asynccontextmanager

import anyio
import httpx2
import pytest
import uvicorn
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

from mcp_service import tools
from mcp_service.__main__ import UVICORN
from mcp_service.api_client import IngestifyAPI
from mcp_service.app import create_app
from mcp_service.config import Settings
from mcp_service.logs import configure_logging
from mcp_service.tests.connection import ENDPOINT, FAST, HEADERS, TOOLS_LIST, call, http_to, serving, text_of
from mcp_service.tests.fake_api import JOB, KEY, MEDIA_URL, Answer, FakeAPI, coded, job

pytestmark = pytest.mark.asyncio

SPOKEN = "spoken-words-of-the-recording"
SECRETS = [KEY, KEY.removeprefix("doc2md_sk_"), "fake-signed-query", "media.example.com", SPOKEN]


@pytest.fixture
def log():
    root, service = logging.getLogger(), logging.getLogger("mcp_service")
    before = root.handlers[:], root.level, service.level
    stream = io.StringIO()
    configure_logging("DEBUG", stream)
    yield stream
    root.handlers[:], level, service_level = before
    root.setLevel(level)
    service.setLevel(service_level)


def assert_clean(log: io.StringIO) -> str:
    written = log.getvalue()
    assert [secret for secret in SECRETS if secret in written] == []
    return written


@asynccontextmanager
async def listening(app, **options):
    """`app` on a loopback port, under uvicorn."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        server = uvicorn.Server(uvicorn.Config(app, **{"log_config": None, **options}))
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(server.serve, [listener])
            while not server.started:
                await anyio.sleep(0.01)
            yield f"127.0.0.1:{listener.getsockname()[1]}"
            server.should_exit = True


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_a_whole_conversation_over_sockets_leaves_no_content(mode, log, capfd, monkeypatch):
    for name in ("HTTP_PROXY", "ALL_PROXY"):  # the service must not use the proxy of its environment
        monkeypatch.setenv(name, "http://127.0.0.1:9")
        monkeypatch.delenv("NO_PROXY", raising=False)
    api = FakeAPI()
    api.transcripts["txt"] = api.transcripts["markdown"] = SPOKEN * 3
    refused = Answer(422, {"code": "VALIDATION_ERROR", "detail": [
        {"loc": ["body", "url"], "msg": f"bad {MEDIA_URL}", "input": MEDIA_URL}]})
    async with listening(api, lifespan="off", access_log=False) as api_host:
        app = create_app(Settings(f"http://{api_host}", ["127.0.0.1:*"], limits=FAST))
        async with listening(app, **UVICORN) as host, httpx2.AsyncClient(
                headers={"X-API-Key": KEY}, trust_env=False) as http:
            async with Client(streamable_http_client(f"http://{host}/mcp", http_client=http), mode=mode) as client:
                assert not (await client.call_tool("transcribe_url", {"url": MEDIA_URL, "name": SPOKEN})).is_error
                api.answers["POST /transcribe/url"] = [refused]
                assert (await client.call_tool("transcribe_url", {"url": MEDIA_URL})).is_error
                assert (await client.call_tool("transcribe_url", {"url": [MEDIA_URL]})).is_error
                api.job = job("completed", 100)
                for fmt in ("txt", "markdown"):
                    read = await client.call_tool(
                        "get_transcription_result", {"job_id": JOB, "format": fmt, "max_chars": 40})
                    assert SPOKEN in read.structured_content["text"]
                api.answers[f"GET /jobs/{JOB}"] = [Answer(delay=2)]  # past the limit; uvicorn waits for it to stop
                assert (await client.call_tool("get_transcription_status", {"job_id": JOB})).is_error
            broken = await http.post(f"http://{host}/mcp", content=f'{{"url": "{MEDIA_URL}", {KEY}',
                                     headers=HEADERS | {"Content-Type": "application/json"})
            assert broken.status_code == 400
    written = assert_clean(log)
    printed = "".join(capfd.readouterr())
    assert [secret for secret in SECRETS if secret in printed] == []
    # The libraries did speak, and the service said what an operator needs
    for source in ("httpx2", "httpcore2.http11", "mcp.server", "uvicorn.error"):
        assert f"DEBUG {source}" in written or f"INFO {source}" in written, source
    assert "INFO mcp_service POST status=200" in written
    assert "INFO mcp_service tool error VALIDATION_ERROR" in written
    assert "INFO mcp_service tool error API_UNAVAILABLE" in written


@pytest.mark.parametrize("version", ["2025-06-18", "2026-07-28"])
async def test_a_crash_is_logged_by_type_and_place_only(version, log, monkeypatch):
    def crash(*_):
        raise RuntimeError(f"{MEDIA_URL} {SPOKEN}")

    api = FakeAPI()
    api.job = job("completed", 100)
    monkeypatch.setattr(tools, "_transcript", crash)
    async with serving(api) as app:
        result = await call(app, version, monkeypatch, "get_transcription_result", {"job_id": JOB, "format": "txt"})
    assert result.is_error and SPOKEN not in text_of(result)
    assert "RuntimeError at test_logs.py:" in assert_clean(log)


async def test_a_crash_of_the_gate_is_a_500_without_content(log, monkeypatch):
    async def crash(*_):
        raise RuntimeError(KEY)

    monkeypatch.setattr(IngestifyAPI, "read", crash)
    async with serving(FakeAPI()) as app, http_to(app) as http:
        answer = await http.post(ENDPOINT, json=TOOLS_LIST)
    assert answer.status_code == 500 and KEY not in answer.text
    assert "request failed: RuntimeError at test_logs.py:" in assert_clean(log)


async def test_a_code_from_the_api_cannot_carry_text_into_the_log(log, monkeypatch):
    api = FakeAPI()
    api.answers["POST /transcribe/url"] = [coded(422, f"BAD {MEDIA_URL}")]
    async with serving(api) as app:
        await call(app, "2025-06-18", monkeypatch, "transcribe_url", {"url": MEDIA_URL})
    assert "tool error HTTP_422" in assert_clean(log)


async def test_a_refused_host_or_key_is_not_repeated(log):
    async with serving(FakeAPI()) as app, http_to(app) as http:
        await http.post(ENDPOINT, json=TOOLS_LIST, headers={"Host": SPOKEN})
        await http.post(f"{ENDPOINT}?key={KEY}", json=TOOLS_LIST, headers={"X-API-Key": f"{KEY}-wrong"})
    written = assert_clean(log)
    assert "status=421" in written and "status=401" in written
