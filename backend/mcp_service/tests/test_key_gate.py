"""Who gets in: CA12, CA13, CA18 and the endpoint's two spellings."""

import json
from dataclasses import replace
from uuid import uuid4

import anyio
import pytest

from mcp_service.key_gate import MAX_BODY_BYTES
from mcp_service.tests.connection import (
    ENDPOINT, HEADERS, HOST, TOOLS_LIST, VERSIONS, http_to, sdk_client, serving,
)
from mcp_service.tests.fake_api import KEY, Answer, FakeAPI, coded, job

pytestmark = pytest.mark.asyncio

CURRENT = "GET /api-keys/current"
MESSAGES = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    TOOLS_LIST,
    {"jsonrpc": "2.0", "id": 1, "method": "server/discover"},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
]


async def post(api, *, headers=None, url=ENDPOINT, body=TOOLS_LIST, **options):
    async with serving(api, **options) as app, http_to(app, {}) as http:
        return await http.post(url, json=body, headers={**HEADERS, **(headers or {})})


def without_key(**headers) -> dict[str, str]:
    return {**{name: value for name, value in HEADERS.items() if name != "X-API-Key"}, **headers}


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("message", MESSAGES, ids=lambda message: message["method"])
async def test_no_key_is_401_for_every_message_without_asking_the_api(message, version):
    api = FakeAPI()
    async with serving(api) as app, http_to(app, without_key(**{"MCP-Protocol-Version": version})) as http:
        answer = await http.post(ENDPOINT, json=message)
        by_bearer = await http.post(ENDPOINT, json=message, headers={"Authorization": f"Bearer {KEY}"})
    assert answer.status_code == by_bearer.status_code == 401
    assert "X-API-Key" in by_bearer.json()["error"]["message"]
    assert api.calls == []


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("message", MESSAGES, ids=lambda message: message["method"])
async def test_an_invalid_expired_or_revoked_key_is_401_for_every_message(message, version):
    answer = await post(FakeAPI(), body=message, headers={"X-API-Key": "doc2md_sk_unknown",
                                                          "MCP-Protocol-Version": version})
    assert answer.status_code == 401


async def test_a_revocation_holds_at_the_next_request():
    api = FakeAPI()
    async with serving(api) as app, http_to(app) as http:
        assert (await http.post(ENDPOINT, json=TOOLS_LIST)).status_code == 200
        del api.scopes[KEY]
        assert (await http.post(ENDPOINT, json=TOOLS_LIST)).status_code == 401
    assert api.called(CURRENT) == 2


@pytest.mark.parametrize("raw", [b"", b"with space", "chave-é".encode("latin-1"), b"x" * 513])
async def test_a_key_that_cannot_be_a_header_value_is_401(raw):
    api = FakeAPI()
    async with serving(api) as app, http_to(app, without_key()) as http:
        answer = await http.post(ENDPOINT, json=TOOLS_LIST, headers=[(b"x-api-key", raw)])
        two = await http.post(ENDPOINT, json=TOOLS_LIST, headers=[("x-api-key", KEY), ("x-api-key", KEY)])
    assert answer.status_code == two.status_code == 401
    assert api.calls == []


@pytest.mark.parametrize("scope", [None, "unknown", "documents", "Transcription", ["transcription"]])
async def test_a_key_without_the_transcription_scope_is_403_and_told_to_create_one(scope):
    api = FakeAPI()
    api.scopes[KEY] = scope
    answer = await post(api)
    assert answer.status_code == 403
    assert "limited to transcription" in answer.json()["error"]["message"]


@pytest.mark.parametrize("said, expected", [
    (coded(400, "API_KEY_REQUIRED"), 401),
    (coded(400, "USER_INACTIVE"), 401),
    (coded(403, "API_KEY_SCOPE_DENIED"), 403),
    (Answer(404, {"detail": "Not Found"}), 503),
    (Answer(307, "", {"location": "http://elsewhere.example.test/"}), 503),
    (Answer(500, {"error": {"code": "INTERNAL_ERROR", "message": "x"}}), 503),
    (Answer(200, "<html>not json</html>"), 503),
    (Answer(200, ["transcription"]), 503),
    (Answer(200, {"id": "k1"}), 503),
    (Answer(204, ""), 503),
])
async def test_only_a_200_that_names_the_scope_lets_a_key_in(said, expected):
    api = FakeAPI()
    api.answers[CURRENT] = [said]
    assert (await post(api)).status_code == expected
    assert {sent.path for sent in api.calls} == {"/api-keys/current"}  # no redirect was followed with the key


@pytest.mark.parametrize("sent, expected", [({"retry_after": "17"}, "17"), ({}, "60")])
async def test_a_rate_limited_validation_is_429_with_retry_after(sent, expected):
    api = FakeAPI()
    api.answers[CURRENT] = [coded(429, "REQUEST_RATE_LIMITED", **sent)]
    answer = await post(api)
    assert (answer.status_code, answer.headers["retry-after"]) == (429, expected)
    assert api.called(CURRENT) == 1


@pytest.mark.parametrize("version", VERSIONS)
async def test_the_api_gets_the_key_and_never_the_authorization_or_a_cookie(version, monkeypatch):
    api = FakeAPI()
    current = {"id": "k1", "scope": "transcription"}
    api.answers[CURRENT] = [Answer(body=current, headers={"set-cookie": "who=someone; Path=/"})]
    headers = {"X-API-Key": KEY, "Authorization": "Bearer fake.jwt", "Cookie": "a=b"}
    async with serving(api) as app, sdk_client(app, version, monkeypatch, headers) as client:
        result = await client.call_tool("transcribe_url", {"url": "https://media.example.com/a.mp3"})
    assert not result.is_error
    assert api.called("POST /transcribe/url") == 1
    for call in api.calls:
        assert call.headers["x-api-key"] == KEY
        assert not {"authorization", "cookie"} & call.headers.keys()


async def test_a_host_outside_the_list_is_421_and_a_foreign_origin_403():
    api = FakeAPI()
    allowed = "https://app.example.test"
    assert (await post(api, headers={"Host": "evil.example.test"})).status_code == 421
    assert (await post(api, headers={"Origin": "https://evil.example.test"}, origins=(allowed,))).status_code == 403
    assert (await post(api, headers={"Origin": allowed})).status_code == 403
    assert api.calls == []
    assert (await post(api, headers={"Origin": allowed}, origins=(allowed,))).status_code == 200


async def raw_post(app, chunks, content_length: bytes | None, *, path="/mcp", root_path="", headers=HEADERS) -> int:
    """A request with the Content-Length or the root_path it wants, which no HTTP client would send."""
    names = [(name.lower().encode(), value.encode()) for name, value in headers.items()]
    names += [(b"host", HOST.encode()), (b"content-type", b"application/json")]
    if content_length is not None:
        names.append((b"content-length", content_length))
    pending, sent = list(chunks), []

    async def receive():
        chunk = pending.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(pending)}

    async def send(message):
        sent.append(message)

    await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
               "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": root_path, "headers": names,
               "client": ("127.0.0.1", 1), "server": (HOST, 80)}, receive, send)
    return sent[0]["status"]


@pytest.mark.parametrize("content_length", [None, b"10", b"not-a-number", str(MAX_BODY_BYTES + 1).encode()])
async def test_a_body_above_64_kb_is_413_whatever_its_content_length_says(content_length):
    api = FakeAPI()
    chunk = b" " * 1024
    async with serving(api) as app:
        assert await raw_post(app, [chunk] * 65, content_length) == 413
    assert api.calls == []


async def test_a_body_of_exactly_64_kb_is_served():
    body = json.dumps(TOOLS_LIST).encode().ljust(MAX_BODY_BYTES)
    async with serving(FakeAPI()) as app:
        assert await raw_post(app, [body[:1000], body[1000:]], None) == 200


async def test_the_trailing_slash_is_served_without_a_redirect():
    for url in (ENDPOINT, f"{ENDPOINT}/"):
        answer = await post(FakeAPI(), url=url)
        assert answer.status_code == 200
        assert len(answer.json()["result"]["tools"]) == 3


@pytest.mark.parametrize("path", ["/api/mcp", "/api/mcp/", "/mcp", "/mcp/"])
async def test_the_gate_holds_behind_a_root_path(path):
    api, body = FakeAPI(), json.dumps(TOOLS_LIST).encode()
    async with serving(api) as app:
        assert await raw_post(app, [body], None, path=path, root_path="/api", headers=without_key()) == 401
        assert await raw_post(app, [b" " * 65_537], None, path=path, root_path="/api") == 413
        assert api.calls == []
        assert await raw_post(app, [body], None, path=path, root_path="/api") == 200
    assert api.called(CURRENT) == 1


class TwoOwners(FakeAPI):
    """Validates the first key slowly, and says in every status whose key asked."""

    keys = {"doc2md_sk_fake-slow": 0.4, "doc2md_sk_fake-quick": 0.1}

    def __init__(self):
        super().__init__()
        self.scopes = dict.fromkeys(self.keys, "transcription")

    def _answer(self, call):
        key = call.headers["x-api-key"]
        if call.path == "/api-keys/current":
            return replace(super()._answer(call), delay=self.keys[key])
        return Answer(body=job("processing", 1, error=f"asked with {key}"))


@pytest.mark.parametrize("version", VERSIONS)
async def test_simultaneous_requests_never_swap_keys(version, monkeypatch):
    api = TwoOwners()
    job_ids = {key: str(uuid4()) for key in api.keys}
    said = {}

    async def ask(client, key):
        result = await client.call_tool("get_transcription_status", {"job_id": job_ids[key]})
        said[key] = result.structured_content["error"]

    slow, quick = api.keys
    async with (serving(api) as app,
                sdk_client(app, version, monkeypatch, {"X-API-Key": slow}) as slow_client,
                sdk_client(app, version, monkeypatch, {"X-API-Key": quick}) as quick_client):
        for client in (slow_client, quick_client):
            await client.list_tools()
        api.calls.clear()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(ask, slow_client, slow)
            tasks.start_soon(ask, quick_client, quick)
    # Both were being validated at once, and the first to arrive was the last to go on
    assert [(sent.path.rpartition("/")[2], sent.headers["x-api-key"]) for sent in api.calls] == [
        ("current", slow), ("current", quick), (job_ids[quick], quick), (job_ids[slow], slow)]
    assert said == {key: f"asked with {key}" for key in api.keys}


@pytest.mark.parametrize("path", ["/", "/mcp//", "/mcp/x", "/healthz/", "//mcp"])
async def test_no_other_path_is_served_or_redirected(path):
    api = FakeAPI()
    async with serving(api) as app, http_to(app) as http:
        answer = await http.post(f"http://{HOST}{path}", json=TOOLS_LIST)
    assert answer.status_code == 404
    assert api.calls == []


@pytest.mark.parametrize("method", ["GET", "DELETE", "OPTIONS"])
async def test_only_post_is_served(method):
    api = FakeAPI()
    async with serving(api) as app, http_to(app) as http:
        answer = await http.request(method, ENDPOINT)
    assert (answer.status_code, answer.headers["allow"]) == (405, "POST")
    assert api.calls == []


async def test_the_health_route_needs_no_key_or_host_and_says_nothing():
    api = FakeAPI()
    async with serving(api) as app, http_to(app, {}) as http:
        answer = await http.get("http://127.0.0.1:8000/healthz")
        other = await http.get("http://127.0.0.1:8000/docs")
    assert (answer.status_code, answer.content, other.status_code) == (204, b"", 404)
    assert api.calls == []
