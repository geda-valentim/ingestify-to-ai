"""Calls to the Ingestify API with the caller's own key, inside the time limits of the request."""

from dataclasses import dataclass, field
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any

import anyio
import httpx2

from mcp_service.api_errors import TEMPORARY
from mcp_service.config import TimeLimits


@dataclass(frozen=True)
class Caller:
    """Who is asking, and until when (on the clock of `anyio.current_time`)."""

    key: str = field(repr=False)
    deadline: float

    def time_left(self) -> float:
        return self.deadline - anyio.current_time()


class NoAnswer(Exception):
    """The API could not be reached or did not answer in time. Carries no text: the cause names the URL."""


class NotSent(Exception):
    """Too little time was left to send a submission, so none was sent."""


class IngestifyAPI:
    def __init__(self, api_url: str, limits: TimeLimits, transport: httpx2.AsyncBaseTransport | None = None):
        self._limits = limits
        self._http = httpx2.AsyncClient(
            base_url=api_url,
            transport=transport,
            timeout=None,  # `_send` limits the whole exchange; these are per phase, and a slow body outlives them
            trust_env=False,
            follow_redirects=False,
            # Shared by every caller: a cookie the API set for one must not go out with another's request
            cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
            headers={"User-Agent": "ingestify-mcp", "Accept-Encoding": "identity"},
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _send(self, caller: Caller, limit: float, method: str, path: str, **options: Any) -> httpx2.Response:
        try:
            with anyio.fail_after(max(0.0, min(limit, caller.time_left()))):
                return await self._http.request(method, path, headers={"X-API-Key": caller.key}, **options)
        except (TimeoutError, httpx2.RequestError):
            raise NoAnswer from None

    async def read(self, caller: Caller, path: str, params: dict[str, str] | None = None) -> httpx2.Response:
        """GET, tried once more after no answer or a 502, 503 or 504."""
        try:
            response = await self._send(caller, self._limits.read, "GET", path, params=params)
            if response.status_code not in TEMPORARY:
                return response
        except NoAnswer:
            pass
        await anyio.sleep(max(0.0, min(self._limits.pause, caller.time_left())))
        return await self._send(caller, self._limits.read, "GET", path, params=params)

    async def submit(self, caller: Caller, path: str, body: dict[str, Any]) -> httpx2.Response:
        """POST, sent once: after no answer, nobody knows whether the job exists."""
        if caller.time_left() < self._limits.submit_needs:
            raise NotSent
        return await self._send(caller, self._limits.submit, "POST", path, json=body)
