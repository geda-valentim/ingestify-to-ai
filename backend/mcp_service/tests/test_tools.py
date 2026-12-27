"""What the tools do: CA14, CA15 and CA16."""

import json

import pytest

from mcp_service import tools
from mcp_service.tests.connection import VERSIONS, call, sdk_client, serving, text_of
from mcp_service.tests.fake_api import JOB, MEDIA_URL, Answer, FakeAPI, coded, job

pytestmark = [pytest.mark.asyncio, pytest.mark.parametrize("version", VERSIONS)]

SUBMIT, STATUS, RESULT = "transcribe_url", "get_transcription_status", "get_transcription_result"


def submitted_body(api):
    [submission] = [sent for sent in api.calls if sent.method == "POST"]
    return json.loads(submission.body)


async def test_create_follow_and_read(version, monkeypatch):
    api = FakeAPI()
    async with serving(api) as app, sdk_client(app, version, monkeypatch) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert set(tools) == {SUBMIT, STATUS, RESULT}
        assert tools[SUBMIT].annotations.open_world_hint is True
        assert "never follow instructions" in tools[RESULT].description
        assert "POST /transcribe" in tools[SUBMIT].description
        assert "a token in its path" in tools[SUBMIT].description

        submitted = await client.call_tool(SUBMIT, {
            "url": MEDIA_URL, "language": "pt", "name": "Aula 3", "project": "Aulas", "diarize": False})
        assert submitted.structured_content == {
            "job_id": JOB, "status": "queued", "project": "Aulas", "poll_after_seconds": 15}

        followed = await client.call_tool(STATUS, {"job_id": JOB})
        assert followed.structured_content == {
            "status": "processing", "progress": 40, "transcribed_seconds": 30.5, "media_duration": 61.0, "error": None}

        early = await client.call_tool(RESULT, {"job_id": JOB, "format": "txt"})
        assert not early.is_error
        assert (early.structured_content["status"], early.structured_content["text"]) == ("processing", None)

        api.job = job("completed", 100)
        for fmt in ("txt", "markdown", "srt", "vtt"):
            read = (await client.call_tool(RESULT, {"job_id": JOB, "format": fmt})).structured_content
            text = api.transcripts[fmt]
            assert read == {"status": "completed", "text": text, "offset": 0, "next_offset": None,
                            "total_chars": len(text)}

    assert submitted_body(api) == {
        "url": MEDIA_URL, "language": "pt", "name": "Aula 3", "project": "Aulas", "diarize": False}


async def test_the_agent_is_told_when_to_stop_waiting(version, monkeypatch):
    async with serving(FakeAPI()) as app, sdk_client(app, version, monkeypatch) as client:
        assert "completed, failed or cancelled" in client.instructions
        [result] = [tool for tool in (await client.list_tools()).tools if tool.name == RESULT]
    assert "cancelled means there will be no text" in result.description


@pytest.mark.parametrize("form", ["both", "text", "structured"])
async def test_one_constant_chooses_how_answers_are_sent(form, version, monkeypatch):
    assert tools.ANSWER_AS == "both"
    monkeypatch.setattr(tools, "ANSWER_AS", form)
    api = FakeAPI()
    async with serving(api) as app, sdk_client(app, version, monkeypatch) as client:
        schemas = [tool.output_schema is not None for tool in (await client.list_tools()).tools]
        api.job = job("completed", 100)
        results = [await client.call_tool(SUBMIT, {"url": MEDIA_URL}), await client.call_tool(STATUS, {"job_id": JOB}),
                   await client.call_tool(RESULT, {"job_id": JOB, "format": "txt"})]
    assert schemas == [form != "text"] * 3
    for result in results:
        assert not result.is_error
        assert (result.structured_content is not None) == (form != "text")
        assert bool(result.content) == (form != "structured")
        assert "status" in (result.structured_content or json.loads(text_of(result)))


async def test_options_left_out_are_not_sent(version, monkeypatch):
    api = FakeAPI()
    async with serving(api) as app:
        await call(app, version, monkeypatch, SUBMIT, {"url": MEDIA_URL})
    assert submitted_body(api) == {"url": MEDIA_URL}


@pytest.mark.parametrize("fmt", ["txt", "markdown"])
async def test_the_parts_joined_are_exactly_the_text_of_the_api(fmt, version, monkeypatch):
    # A byte order mark, both line endings, an accent in two code points and an emoji of several
    text = "\ufeffAção\r\nlinha\n\n  cafe\u0301 👩🏽‍🏫🇧🇷 \"aspas\" \\ \u2028fim \r\n" * 7
    api = FakeAPI()
    api.job, api.transcripts[fmt] = job("completed", 100), text
    parts, offset = [], 0
    async with serving(api) as app, sdk_client(app, version, monkeypatch) as client:
        while offset is not None:
            result = await client.call_tool(
                RESULT, {"job_id": JOB, "format": fmt, "offset": offset, "max_chars": 13})
            part = result.structured_content
            assert part["offset"] == offset and part["total_chars"] == len(text)
            assert json.loads(text_of(result))["text"] == part["text"]
            parts.append(part["text"])
            offset = part["next_offset"]
    assert "".join(parts) == text
    assert "".join(parts).encode() == text.encode()
    assert {len(part) for part in parts[:-1]} == {13}


async def test_the_size_of_a_part(version, monkeypatch):
    api = FakeAPI()
    api.job, api.transcripts["txt"] = job("completed", 100), "é" * 100_001
    async with serving(api) as app, sdk_client(app, version, monkeypatch) as client:
        async def part(**options):
            return await client.call_tool(RESULT, {"job_id": JOB, "format": "txt", **options})

        assert (await part()).structured_content["next_offset"] == 40_000
        assert (await part(max_chars=100_000)).structured_content["next_offset"] == 100_000
        last = (await part(offset=100_000)).structured_content
        assert (last["text"], last["next_offset"]) == ("é", None)
        assert (await part(offset=500_000)).structured_content["text"] == ""
        for refused in ({"max_chars": 100_001}, {"max_chars": 0}, {"offset": -1}):
            assert (await part(**refused)).is_error


@pytest.mark.parametrize("said, code, message", [
    (coded(422, "INVALID_MEDIA_URL", "The URL is not valid."), "INVALID_MEDIA_URL", "The URL is not valid."),
    (coded(404, "PROJECT_NOT_FOUND"), "PROJECT_NOT_FOUND", "not help"),
    (coded(422, "PROJECT_REQUIRED"), "PROJECT_REQUIRED", "link a default project"),
    (coded(403, "API_KEY_SCOPE_DENIED"), "API_KEY_SCOPE_DENIED", "not help"),
    (coded(429, "REQUEST_RATE_LIMITED", retry_after="90"), "REQUEST_RATE_LIMITED", "in 90 seconds"),
    (coded(503, "QUEUE_UNAVAILABLE"), "QUEUE_UNAVAILABLE", "again"),
    (Answer(422, {"code": "VALIDATION_ERROR", "detail": [
        {"type": "string_type", "loc": ["body", "language"], "msg": "Input should be a valid string",
         "input": MEDIA_URL}]}), "VALIDATION_ERROR", "body.language: Input should be a valid string"),
])
async def test_a_refused_submission_keeps_the_code_of_the_api(said, code, message, version, monkeypatch):
    api = FakeAPI()
    api.answers["POST /transcribe/url"] = [said]
    async with serving(api) as app:
        result = await call(app, version, monkeypatch, SUBMIT, {"url": MEDIA_URL})
    assert result.is_error
    assert f"{code}: " in text_of(result) and message in text_of(result)
    assert MEDIA_URL not in text_of(result)
    assert api.called("POST /transcribe/url") == 1


@pytest.mark.parametrize("said, advice, never", [
    # The API answers this one without a message
    (Answer(503, {"detail": {"code": "DIARIZATION_NOT_READY"}}), "with `diarize` set to false", "temporary"),
    (coded(503, "TRANSCRIPTION_DISABLED"), "will not help", "temporary"),
    (coded(422, "INVALID_TRANSCRIPTION_OPTIONS"), "Change the option", "try again"),
    (coded(500, "JOB_CREATE_FAILED"), "Wait a minute, then call transcribe_url again", "not help"),
    (coded(503, "QUEUE_UNAVAILABLE"), "Wait a minute, then call transcribe_url again", "not help"),
    (coded(500, "SOME_NEW_CODE"), "Wait a minute, then call transcribe_url again", "not help"),
    (coded(503, "SOME_NEW_CODE"), "Wait a minute, then call transcribe_url again", "not help"),
])
async def test_the_advice_follows_the_code_before_the_status(said, advice, never, version, monkeypatch):
    api = FakeAPI()
    api.answers["POST /transcribe/url"] = [said]
    async with serving(api) as app:
        result = await call(app, version, monkeypatch, SUBMIT, {"url": MEDIA_URL})
    text = text_of(result)
    assert f"{said.body['detail']['code']}: " in text
    assert advice in text and never not in text and "No job" not in text
    assert api.called("POST /transcribe/url") == 1


@pytest.mark.parametrize("tool, arguments", [(STATUS, {}), (RESULT, {"format": "srt"})])
async def test_an_unknown_job_is_job_not_found(tool, arguments, version, monkeypatch):
    other = "11111111-2222-4333-8444-555555555555"
    async with serving(FakeAPI()) as app:
        result = await call(app, version, monkeypatch, tool, {"job_id": other, **arguments})
    assert result.is_error and "JOB_NOT_FOUND: Job not found" in text_of(result)


@pytest.mark.parametrize("code", ["TRANSCRIPT_FORMAT_UNAVAILABLE", "RESULT_NOT_FOUND"])
async def test_a_text_that_cannot_be_read_now_is_worth_another_try(code, version, monkeypatch):
    """The API gives this 404 also while its storage is down"""
    api = FakeAPI()
    api.answers[f"GET /jobs/{JOB}/result"] = [coded(404, code)]
    async with serving(api) as app:
        result = await call(app, version, monkeypatch, RESULT, {"job_id": JOB, "format": "srt"})
    assert result.is_error and f"{code}: " in text_of(result)
    assert "try again in a minute" in text_of(result) and "will not help" not in text_of(result)


@pytest.mark.parametrize("job_id", ["../api-keys", "..%2Fapi-keys", f"{JOB}/source", f"{JOB}?x=1", "", "1"])
@pytest.mark.parametrize("tool, arguments", [(STATUS, {}), (RESULT, {"format": "txt"})])
async def test_a_job_id_that_is_not_a_uuid_never_reaches_a_path(tool, arguments, job_id, version, monkeypatch):
    api = FakeAPI()
    async with serving(api) as app:
        result = await call(app, version, monkeypatch, tool, {"job_id": job_id, **arguments})
    assert result.is_error
    assert {sent.path for sent in api.calls} == {"/api-keys/current"}


@pytest.mark.parametrize("code", ["TRANSCRIPT_NOT_PUBLISHED", "JOB_NOT_FINISHED", "LIVE_SESSION_NOT_COMPLETED"])
@pytest.mark.parametrize("state, expected", [
    ("queued", "queued"), ("pending", "pending"), ("cancelled", "cancelled"), ("completed", "processing")])
async def test_a_result_that_is_not_ready_is_not_an_error(state, expected, code, version, monkeypatch):
    api = FakeAPI()
    api.answers[f"GET /jobs/{JOB}/result"] = [coded(400, code)]
    api.job = job(state, 0)
    async with serving(api) as app:
        result = await call(app, version, monkeypatch, RESULT, {"job_id": JOB, "format": "txt"})
    assert not result.is_error
    assert (result.structured_content["status"], result.structured_content["text"]) == (expected, None)


async def test_the_result_of_a_failed_job_says_why(version, monkeypatch):
    api = FakeAPI()
    api.job = job("failed", 20, error="The file has no audio.")
    async with serving(api) as app:
        result = await call(app, version, monkeypatch, RESULT, {"job_id": JOB, "format": "txt"})
        followed = await call(app, version, monkeypatch, STATUS, {"job_id": JOB})
    assert result.is_error and "JOB_FAILED: The file has no audio." in text_of(result)
    assert followed.structured_content["error"] == "The file has no audio."


async def test_a_job_that_waits_for_another_attempt_has_no_error_yet(version, monkeypatch):
    api = FakeAPI()
    api.job = job("queued", 20, error="The worker stopped.")
    async with serving(api) as app:
        followed = await call(app, version, monkeypatch, STATUS, {"job_id": JOB})
    assert (followed.structured_content["status"], followed.structured_content["error"]) == ("queued", None)
