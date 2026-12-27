"""
What every request to the MCP endpoint passes before the SDK sees it: Host and Origin, an
API key, the size of the body, and the API's word that the key is a transcription key.

The answer about a key is never kept: a revoked key is refused at its next request.
"""

import math
import re

import anyio
from mcp.server.transport_security import (
    RequestBodyLimitMiddleware,
    TransportSecurityMiddleware,
    TransportSecuritySettings,
)
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mcp_service.api_client import Caller, IngestifyAPI, NoAnswer
from mcp_service.api_errors import json_object, retry_after
from mcp_service.config import TimeLimits
from mcp_service.logs import describe, logger

MCP_PATH = "/mcp"
MAX_BODY_BYTES = 64 * 1024
REQUIRED_SCOPE = "transcription"
CALLER = "mcp_service.caller"  # where the scope of the ASGI request keeps its Caller

_KEY = re.compile(r"[\x21-\x7e]{1,512}")  # what can be sent on as a header value

USE_THE_HEADER = "Send an Ingestify transcription API key in the X-API-Key header. Authorization is not accepted."
CREATE_A_KEY = ("This server only accepts an API key limited to transcription. Create one on the API keys page of "
                "Ingestify and use it here.")


def _refuse(status: int, message: str, headers: dict[str, str] | None = None) -> Response:
    """The JSON-RPC shape the SDK's own refusals have, so clients show the message."""
    body = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": message}}
    return JSONResponse(body, status, headers)


def _unavailable() -> Response:
    return _refuse(503, "Ingestify did not answer in time. Try again in a few seconds.", {"Retry-After": "5"})


def _key_of(request: Request) -> str | None:
    keys = request.headers.getlist("x-api-key")
    return keys[0] if len(keys) == 1 and _KEY.fullmatch(keys[0]) else None


class KeyGate:
    def __init__(self, app: ASGIApp, api: IngestifyAPI, security: TransportSecuritySettings, limits: TimeLimits):
        self._app = app
        self._api = api
        self._security = TransportSecurityMiddleware(security)
        self._limits = limits
        self._with_body = RequestBodyLimitMiddleware(self._authorize, MAX_BODY_BYTES)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] not in (MCP_PATH, f"{MCP_PATH}/"):
            await self._app(scope, receive, send)
            return
        # One spelling for the router, which would redirect the other, and without the proxy's prefix
        scope = {**scope, "path": MCP_PATH, "raw_path": MCP_PATH.encode()}
        started = anyio.current_time()
        status = 0

        async def send_and_note(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                deadline.deadline = math.inf  # answered in time; the client may read it slowly
            await send(message)

        with anyio.move_on_after(self._limits.answer) as deadline:
            try:
                await self._screen(scope, receive, send_and_note, started)
            except Exception as error:
                logger.error("request failed: %s", describe(error))
                if not status:
                    await _refuse(500, "Internal error.")(scope, receive, send_and_note)
        if not status:
            await _unavailable()(scope, receive, send_and_note)
        logger.info("%s status=%d ms=%d", scope["method"], status, (anyio.current_time() - started) * 1000)

    async def _screen(self, scope: Scope, receive: Receive, send: Send, started: float) -> None:
        """Everything that can be refused without asking the API."""
        request = Request(scope)
        refused = await self._security.validate_request(request)
        key = _key_of(request)
        if refused is None and key is None:
            refused = _refuse(401, USE_THE_HEADER)
        if refused is None and request.method != "POST":
            refused = _refuse(405, "Only POST is served.", {"Allow": "POST"})
        if refused is not None:
            await refused(scope, receive, send)
            return
        scope[CALLER] = Caller(key, started + self._limits.work)
        await self._with_body(scope, receive, send)

    async def _authorize(self, scope: Scope, receive: Receive, send: Send) -> None:
        refused = await self._refusal_of_key(scope[CALLER])
        await (refused or self._app)(scope, receive, send)

    async def _refusal_of_key(self, caller: Caller) -> Response | None:
        """None only for a 200 that names the transcription scope."""
        try:
            answer = await self._api.read(caller, "/api-keys/current")
        except NoAnswer:
            return _unavailable()
        match answer.status_code:
            case 200:
                key = json_object(answer)
                if "scope" not in key:
                    return _unavailable()
                return None if key["scope"] == REQUIRED_SCOPE else _refuse(403, CREATE_A_KEY)
            case 400 | 401:  # 400: an inactive account, or a request the API did not read as made with a key
                return _refuse(401, f"The API key is invalid, expired or revoked. {USE_THE_HEADER}")
            case 403:
                return _refuse(403, CREATE_A_KEY)
            case 429:
                seconds = retry_after(answer)
                return _refuse(429, f"Too many requests with this API key. Try again in {seconds} seconds.",
                               {"Retry-After": str(seconds)})
            case _:
                return _unavailable()
