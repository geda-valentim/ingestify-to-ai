"""The Ingestify API as the MCP server sees it: the routes, bodies and refusals that the API's code answers with."""

import json
from dataclasses import dataclass, field
from typing import Any

import anyio

KEY = "doc2md_sk_fake-key-for-tests"
JOB = "0b7c1c52-6f0e-4f0e-9a53-6b1f0f3f7a10"
MEDIA_URL = "https://media.example.com/lesson.mp3?signature=fake-signed-query"
TRANSCRIPT = "Olá, turma! 👩🏽‍🏫 Hoje: injeção, coração e ação.\r\nSegunda linha.\n"


@dataclass
class Answer:
    status: int = 200
    body: Any = None                      # str or bytes: sent as it is; anything else: JSON
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0
    drip: float = 0.0                     # pause between two pieces of the body, which start at once


@dataclass
class Call:
    method: str
    path: str
    query: str
    headers: dict[str, str]
    body: bytes


def coded(status: int, code: str, message: str = "Some text.", **headers: str) -> Answer:
    return Answer(status, {"detail": {"code": code, "message": message}},
                  {name.replace("_", "-"): value for name, value in headers.items()})


def created() -> dict[str, Any]:
    return {
        "job_id": JOB, "status": "queued", "created_at": "2026-12-27T12:00:00", "message": "Queued",
        "project": {"id": "p1", "name": "Aulas", "created": False, "source": "api_key"}, "folder": None,
        "duplicate": False, "source_available": None, "service_tier_requested": "auto", "service_tier": "standard",
    }


def job(status: str, progress: int, **fields: Any) -> dict[str, Any]:
    return {"job_id": JOB, "type": "main", "status": status, "progress": progress,
            "created_at": "2026-12-27T12:00:00", "error": None, "name": "lesson.mp3", "tags": [], **fields}


def markdown_result(text: str) -> dict[str, Any]:
    return {"job_id": JOB, "type": "main", "status": "completed", "completed_at": "2026-12-27T12:05:00",
            "result": {"markdown": text, "metadata": {"format": "audio"}, "assets": None}}


class FakeAPI:
    """An ASGI application. `answers` replaces, in order and per route, what it would say; the last one stays."""

    def __init__(self) -> None:
        self.scopes: dict[str, str | None] = {KEY: "transcription"}
        self.job = job("processing", 40, transcribed_seconds=30.5, media_duration=61.0)
        self.transcripts = {fmt: TRANSCRIPT for fmt in ("txt", "srt", "vtt", "markdown")}
        self.answers: dict[str, list[Answer]] = {}
        self.calls: list[Call] = []

    def called(self, route: str) -> int:
        return sum(f"{call.method} {call.path}" == route for call in self.calls)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            raise RuntimeError("no lifespan here")
        body, more = b"", True
        while more:
            message = await receive()
            body, more = body + message.get("body", b""), message.get("more_body", False)
        call = Call(scope["method"], scope["path"], scope["query_string"].decode(),
                    {name.decode(): value.decode("latin-1") for name, value in scope["headers"]}, body)
        self.calls.append(call)
        planned = self.answers.get(f"{call.method} {call.path}")
        if planned:
            answer = planned.pop(0) if len(planned) > 1 else planned[0]
        else:
            answer = self._answer(call)
        await anyio.sleep(answer.delay)
        raw = answer.body if isinstance(answer.body, (str, bytes)) else json.dumps(answer.body)
        raw = raw.encode() if isinstance(raw, str) else raw
        headers = {"content-type": "application/json", **answer.headers}
        await send({"type": "http.response.start", "status": answer.status,
                    "headers": [(name.encode(), value.encode()) for name, value in headers.items()]})
        for start in range(0, len(raw) if answer.drip else 0, 4):
            await send({"type": "http.response.body", "body": raw[start:start + 4], "more_body": True})
            await anyio.sleep(answer.drip)
        await send({"type": "http.response.body", "body": b"" if answer.drip else raw})

    def _answer(self, call: Call) -> Answer:
        by_jwt = "authorization" in call.headers  # in the API a JWT wins over the key
        key = call.headers.get("x-api-key")
        if not by_jwt and key not in self.scopes:
            return coded(401, "NOT_AUTHENTICATED", www_authenticate="Bearer")
        match call.method, call.path:
            case "GET", "/api-keys/current":
                if by_jwt:
                    return coded(400, "API_KEY_REQUIRED")
                return Answer(body={"id": "k1", "name": "MCP", "scope": self.scopes[key], "project": None,
                                    "expires_at": None})
            case "POST", "/transcribe/url":
                return Answer(body=created())
            case "GET", path if path == f"/jobs/{JOB}":
                return Answer(body=self.job)
            case "GET", path if path == f"/jobs/{JOB}/result":
                return self._result(call.query.removeprefix("format="))
            case "GET", path if path.startswith("/jobs/"):
                return Answer(404, {"detail": "Job not found"})
        return Answer(404, {"detail": "Not Found"})

    def _result(self, fmt: str) -> Answer:
        if self.job["status"] != "completed":
            return coded(400, "TRANSCRIPT_NOT_PUBLISHED")
        text = self.transcripts[fmt]
        if fmt == "markdown":
            return Answer(body=markdown_result(text))
        return Answer(body=text, headers={"content-type": "text/plain; charset=utf-8"})
