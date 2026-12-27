"""The service in memory, over HTTP semantics, in front of a FakeAPI."""

import socket
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx2
import uvicorn
from mcp.client import Client
from mcp.client import session as sdk_session
from mcp.client.streamable_http import streamable_http_client

from mcp_service.app import create_app
from mcp_service.config import Settings, TimeLimits
from mcp_service.tests.fake_api import KEY

HOST = "mcp.example.test"
ENDPOINT = f"http://{HOST}/mcp"
VERSIONS = ["2025-06-18", "2026-07-28"]
# The real limits divided by 20, with more room between `work` and `answer` for a busy test host
FAST = TimeLimits(answer=2.0, work=1.35, read=0.6, pause=0.05, submit=1.0, submit_needs=0.5)

TOOLS_LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
HEADERS = {"X-API-Key": KEY, "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}


@asynccontextmanager
async def serving(api, limits: TimeLimits = FAST, origins: tuple[str, ...] = ()):
    """The running application. `api` is an ASGI application, a transport or the address of a real socket."""
    address, transport = "http://api.example.test", api
    if isinstance(api, str):
        address, transport = api, None
    elif not isinstance(api, httpx2.AsyncBaseTransport):
        transport = httpx2.ASGITransport(api)
    app = create_app(Settings(address, [HOST], list(origins), limits=limits), transport)
    async with app.router.lifespan_context(app):
        yield app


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


@asynccontextmanager
async def http_to(app, headers: dict[str, str] | None = None):
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), timeout=None,
                                  headers=HEADERS if headers is None else headers) as http:
        yield http


@asynccontextmanager
async def sdk_client(app, version: str, monkeypatch, headers: dict[str, str] | None = None):
    """The official client, speaking exactly `version`."""
    legacy = version != "2026-07-28"
    if legacy:  # the client always offers its newest handshake version
        monkeypatch.setattr(sdk_session, "LATEST_HANDSHAKE_VERSION", version)
    async with http_to(app, headers or {"X-API-Key": KEY}) as http:
        async with Client(streamable_http_client(ENDPOINT, http_client=http),
                          mode="legacy" if legacy else "auto") as client:
            assert client.session.protocol_version == version
            yield client


async def call(app, version: str, monkeypatch, tool: str, arguments: dict[str, Any],
               key: str = KEY):
    async with sdk_client(app, version, monkeypatch, {"X-API-Key": key}) as client:
        return await client.call_tool(tool, arguments)


def text_of(result) -> str:
    return "".join(block.text for block in result.content)
