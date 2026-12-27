"""An API that is down, slow or restarting: CA17. The limits are those of connection.FAST."""

import anyio
import httpx2
import pytest

from mcp_service.__main__ import UVICORN
from mcp_service.config import TimeLimits
from mcp_service.tests.connection import (
    ENDPOINT, FAST, HEADERS, HOST, TOOLS_LIST, VERSIONS, call, http_to, listening, sdk_client, serving, text_of,
)
from mcp_service.tests.fake_api import JOB, MEDIA_URL, Answer, FakeAPI, coded, created

pytestmark = pytest.mark.asyncio

CURRENT, SUBMIT, STATUS = "GET /api-keys/current", "POST /transcribe/url", f"GET /jobs/{JOB}"
HANGS = Answer(delay=60)
SLACK = 0.5  # a busy test host, not a tolerance of the service


class Unreachable(httpx2.AsyncBaseTransport):
    """Refuses connections: always, or only the first `times` to `route`."""

    def __init__(self, api: FakeAPI, route: str = "", times: int = 10**6):
        self.api, self.route, self.times, self.refused = httpx2.ASGITransport(api), route, times, 0

    async def handle_async_request(self, request):
        if self.route in ("", f"{request.method} {request.url.path}") and self.refused < self.times:
            self.refused += 1
            raise httpx2.ConnectError("connection refused", request=request)
        return await self.api.handle_async_request(request)


async def test_the_limits_in_production():
    limits = TimeLimits()
    assert (limits.answer, limits.read, limits.submit, limits.submit_needs) == (28, 12, 20, 10)
    assert limits.work < limits.answer < 30


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_key_that_cannot_be_validated_is_503_in_time(version):
    api = FakeAPI()
    api.answers[CURRENT] = [HANGS]
    for upstream, attempts in ((api, 2), (Unreachable(api), 2)):
        started = anyio.current_time()
        async with serving(upstream) as app, http_to(app) as http:
            answer = await http.post(ENDPOINT, json=TOOLS_LIST, headers={"MCP-Protocol-Version": version})
        assert answer.status_code == 503
        assert anyio.current_time() - started < FAST.answer + SLACK
    assert api.called(CURRENT) == attempts


@pytest.mark.parametrize("status", [502, 503, 504])
async def test_a_short_pause_is_absorbed_by_the_second_attempt(status, monkeypatch):
    api = FakeAPI()
    api.answers[CURRENT] = [Answer(status, "<html>"), Answer(body={"scope": "transcription"})]
    api.answers[STATUS] = [Answer(status, "<html>"), Answer(body=api.job)]
    async with serving(api) as app:
        result = await call(app, "2025-06-18", monkeypatch, "get_transcription_status", {"job_id": JOB})
    assert result.structured_content["status"] == "processing"
    assert api.called(STATUS) == 2


@pytest.mark.parametrize("route", [CURRENT, STATUS])
async def test_a_refused_connection_and_a_timeout_are_tried_once_more(route, monkeypatch):
    api = FakeAPI()
    upstream = Unreachable(api, route, times=1)
    async with serving(upstream) as app:
        result = await call(app, "2026-07-28", monkeypatch, "get_transcription_status", {"job_id": JOB})
    assert not result.is_error and upstream.refused == 1

    api = FakeAPI()
    real = {"scope": "transcription"} if route == CURRENT else api.job
    api.answers[route] = [HANGS, Answer(body=real)]
    async with serving(api) as app:
        result = await call(app, "2026-07-28", monkeypatch, "get_transcription_status", {"job_id": JOB})
    assert not result.is_error


@pytest.mark.parametrize("said, attempts", [
    (coded(503, "DATABASE_UNAVAILABLE"), 2), (coded(429, "REQUEST_RATE_LIMITED"), 1),
    (Answer(500, {"error": {"code": "INTERNAL_ERROR", "message": "internal text"}}), 1),
    (Answer(307, "", {"location": "http://elsewhere.example.test/"}), 1),
])
async def test_a_read_has_two_attempts_and_only_when_the_failure_is_temporary(said, attempts, monkeypatch):
    api = FakeAPI()
    api.answers[STATUS] = [said]
    async with serving(api) as app:
        result = await call(app, "2025-06-18", monkeypatch, "get_transcription_status", {"job_id": JOB})
    assert result.is_error and "internal text" not in text_of(result)
    assert api.called(STATUS) == attempts
    assert {sent.path for sent in api.calls} == {"/api-keys/current", f"/jobs/{JOB}"}  # no redirect was followed


@pytest.mark.parametrize("version", VERSIONS)
async def test_a_failure_after_the_validation_is_a_tool_error_in_time(version, monkeypatch):
    api = FakeAPI()
    async with serving(api) as app, sdk_client(app, version, monkeypatch) as client:
        await client.list_tools()
        # Both attempts at the key are used, and the operation gets only what is left
        api.answers[CURRENT] = [HANGS, Answer(body={"scope": "transcription"}, delay=0.4)]
        api.answers[STATUS] = [HANGS]
        started = anyio.current_time()
        result = await client.call_tool("get_transcription_status", {"job_id": JOB})
        took = anyio.current_time() - started
    assert result.is_error
    assert "API_UNAVAILABLE: " in text_of(result) and "try again" in text_of(result)
    assert took < FAST.answer + SLACK


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("said", [
    HANGS, Answer(502, "<html>"), Answer(500, {"error": {"code": "INTERNAL_ERROR", "message": "x"}}),
    Answer(200, "<html>"), Answer(200, {**created(), "job_id": None})])
async def test_an_unconfirmed_submission_is_sent_once_and_says_that_repeating_is_safe(said, version, monkeypatch):
    api = FakeAPI()
    api.answers[SUBMIT] = [said]
    async with serving(api) as app:
        result = await call(app, version, monkeypatch, "transcribe_url", {"url": MEDIA_URL})
    assert result.is_error
    assert "SUBMISSION_UNCONFIRMED: " in text_of(result)
    assert "same URL" in text_of(result) and "that same job" in text_of(result)
    assert api.called(SUBMIT) == 1


async def test_a_refused_connection_does_not_repeat_the_submission(monkeypatch):
    upstream = Unreachable(FakeAPI(), SUBMIT)
    async with serving(upstream) as app:
        result = await call(app, "2025-06-18", monkeypatch, "transcribe_url", {"url": MEDIA_URL})
    assert result.is_error and upstream.refused == 1


async def test_a_submission_is_not_sent_with_too_little_time_left(monkeypatch):
    api = FakeAPI()
    async with serving(api) as app, sdk_client(app, "2025-06-18", monkeypatch) as client:
        await client.list_tools()
        api.answers[CURRENT] = [HANGS, Answer(body={"scope": "transcription"}, delay=0.4)]
        result = await client.call_tool("transcribe_url", {"url": MEDIA_URL})
    assert result.is_error and "No job was created" in text_of(result)
    assert api.called(SUBMIT) == 0


async def test_an_answer_that_arrives_in_drips_does_not_outlive_the_limits(monkeypatch):
    # Over a socket: each piece comes well inside any limit between two reads, the whole body far outside
    api = FakeAPI()
    async with listening(api, lifespan="off", access_log=False) as host, serving(f"http://{host}") as app:
        api.answers[STATUS] = [Answer(body=api.job, drip=0.1)]
        started = anyio.current_time()
        result = await call(app, "2025-06-18", monkeypatch, "get_transcription_status", {"job_id": JOB})
        assert result.is_error and "API_UNAVAILABLE: " in text_of(result)
        assert api.called(STATUS) == 2
        assert anyio.current_time() - started < FAST.answer + SLACK

        api.answers[CURRENT] = [Answer(body={"scope": "transcription", "name": "x" * 100}, drip=0.1)]
        started = anyio.current_time()
        async with http_to(app) as http:
            assert (await http.post(ENDPOINT, json=TOOLS_LIST)).status_code == 503
        assert anyio.current_time() - started < FAST.answer + SLACK


async def test_a_request_body_that_never_ends_is_answered_in_time():
    sent = []

    async def receive():
        await anyio.sleep_forever()

    async def send(message):
        sent.append(message)

    headers = [(name.lower().encode(), value.encode()) for name, value in {**HEADERS, "Host": HOST}.items()]
    async with serving(FakeAPI()) as app:
        with anyio.fail_after(FAST.answer + SLACK):
            await app({"type": "http", "method": "POST", "path": "/mcp", "raw_path": b"/mcp", "query_string": b"",
                       "root_path": "", "scheme": "http", "headers": headers}, receive, send)
    assert sent[0]["status"] == 503


async def test_a_request_in_progress_ends_before_the_server_does():
    assert UVICORN["timeout_graceful_shutdown"] > TimeLimits().answer
