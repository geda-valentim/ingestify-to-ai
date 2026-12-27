"""The ASGI application: the SDK's stateless server behind the key gate, and a health route."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from mcp_service.api_client import IngestifyAPI
from mcp_service.config import Settings
from mcp_service.key_gate import KeyGate
from mcp_service.tools import INSTRUCTIONS, add_tools

MCP_PATH = "/mcp"
HEALTH_PATH = "/healthz"


async def health(_: Request) -> Response:
    """This process answers. It says nothing about the API, which may pause without this service being at fault."""
    return Response(status_code=204)


def create_app(settings: Settings, api_transport: httpx2.AsyncBaseTransport | None = None) -> Starlette:
    """`api_transport` replaces the network, for the tests."""
    api = IngestifyAPI(settings.api_url, settings.limits, api_transport)

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await api.aclose()

    server = MCPServer(
        "ingestify-transcription",
        title="Ingestify transcription",
        instructions=INSTRUCTIONS,
        lifespan=lifespan,
        log_level=None,       # logs.py configures logging; the SDK's own setup prints every message
        subscriptions=False,  # a listen stream would outlive the time limit of a request
    )
    add_tools(server, api)

    security = TransportSecuritySettings(
        allowed_hosts=settings.allowed_hosts, allowed_origins=settings.allowed_origins)
    # Only for the session manager it creates. Its application would serve the endpoint without the gate, and a
    # gate in front of its router would have to guess which paths the router takes to the endpoint.
    server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security)
    endpoint = KeyGate(server.session_manager.handle_request, api, security, settings.limits)
    app = Starlette(
        routes=[Route(MCP_PATH, endpoint), Route(f"{MCP_PATH}/", endpoint),
                Route(HEALTH_PATH, health, methods=["GET"])],
        lifespan=lambda _: server.session_manager.run())
    app.router.redirect_slashes = False  # a redirect would lose the prefix that the proxy takes out of the path
    return app
