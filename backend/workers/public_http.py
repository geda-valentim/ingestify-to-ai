"""
HTTP to addresses a client chose (spec 0029, 4.5): only public ones, checked on every hop.

`send_pinned` sends one request to an address it has just validated; the job webhook
POSTs through it. `fetch_to_file` downloads with GET: redirects, a size limit, an
optional total time, and errors that say whether trying again may help.

A URL may hold a credential in its query. No log line nor FetchError here holds a URL or
httpx's text, which quotes it: only the type, the status and the host. The original
error is the `__cause__`, so do not log a FetchError with its traceback.
"""

import asyncio
import contextlib
import ipaddress
import logging
import socket
import ssl
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urljoin

import httpx

logger = logging.getLogger(__name__)

MAX_REDIRECTS = 5
INACTIVITY_SECONDS = 30.0  # to connect, and between two reads

# NAT64 well-known prefix: the last 32 bits are an IPv4 address (RFC 6052)
_NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")


_NO_SUCH_NAME = (socket.EAI_NONAME, socket.EAI_NODATA)


class FetchError(Exception):
    """A download that did not finish. `retryable`: the same request may work later"""

    def __init__(self, message: str, *, retryable: bool = False):
        self.retryable = retryable
        super().__init__(message)


class FetchRefused(FetchError):
    """The URL, a redirect or an address it leads to is not allowed: nothing was sent there"""


class HostUnresolved(FetchError):
    """The name has no address, or (retryable) the resolver could not tell"""


class FetchFailed(FetchError):
    """The server answered with an error (`status`), or the connection failed (`status` None)"""

    def __init__(self, message: str, *, status: Optional[int] = None, retryable: bool = False):
        self.status = status
        super().__init__(message, retryable=retryable)


class FetchTooLarge(FetchError):
    """The body is above the limit"""


class FetchDeadline(FetchError):
    """The total time ran out. Not retryable: a slow server would only be as slow again"""


def is_public_ip(ip: "ipaddress.IPv4Address | ipaddress.IPv6Address") -> bool:
    """True only for globally routable unicast addresses"""
    if isinstance(ip, ipaddress.IPv6Address):
        # IPv6 forms that embed an IPv4 address are judged by that address
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip in _NAT64_PREFIX:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


async def resolve_public_ips(host: str, port: int) -> list:
    """
    Resolve host and ensure every address is public.

    Blocks SSRF to loopback, private networks, link-local (cloud metadata at
    169.254.169.254), CGNAT and other reserved ranges, including internal
    Docker services such as redis, elasticsearch and minio.

    Returns:
        The validated addresses, in resolver order
    """
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise HostUnresolved(f"Could not resolve host {host}: {e}", retryable=e.errno not in _NO_SUCH_NAME)

    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses:
        raise HostUnresolved(f"Could not resolve host {host}")

    for address in addresses:
        if not is_public_ip(ipaddress.ip_address(address.split('%')[0])):
            raise FetchRefused(f"URL host {host} resolves to a non-public address, refusing to download")

    return addresses


async def send_pinned(client: httpx.AsyncClient, url: str, *, method: str = 'GET',
                      content: "bytes | None" = None,
                      headers: "dict | None" = None) -> httpx.Response:
    """
    Validate a URL and send a streamed request (GET by default) to one of its
    already-validated IPs. The job webhook (workers/webhook_tasks.py) POSTs through it.

    Connecting to the resolved IP (instead of letting the HTTP client resolve the
    name again) prevents DNS rebinding between the check and the connection.
    The original host is kept in the Host header and TLS SNI/certificate check.
    Addresses are tried in resolver order until one connects.
    """
    parsed = httpx.URL(url)
    if parsed.scheme not in ('http', 'https'):
        raise FetchRefused(f"Unsupported URL scheme: {parsed.scheme or '(none)'}")
    if not parsed.host:
        raise FetchRefused("URL has no host")
    if parsed.userinfo:
        raise FetchRefused("URLs with credentials are not allowed")

    # ASCII form of the host (IDNA "xn--" for internationalized names)
    host = parsed.raw_host.decode('ascii')
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    if port > 65535:
        raise FetchRefused("URL port is out of range")
    addresses = await resolve_public_ips(host, port)

    host_header = f"[{host}]" if ':' in host else host
    if parsed.port is not None:
        host_header = f"{host_header}:{parsed.port}"

    last_error = None
    for ip in addresses:
        request = client.build_request(
            method,
            parsed.copy_with(host=ip),
            content=content,
            headers={**(headers or {}), 'Host': host_header},
            extensions={'sni_hostname': host},
        )
        try:
            return await client.send(request, stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            logger.warning(f"Could not connect to {host} at {ip}: {type(e).__name__}")
            last_error = e

    raise last_error


async def _final_response(client: httpx.AsyncClient, url: str, headers: Optional[dict]) -> httpx.Response:
    """The answer after the redirects, which are followed here so that every hop is validated"""
    for _ in range(MAX_REDIRECTS + 1):
        try:
            response = await send_pinned(client, url, headers=headers)
            if not response.is_redirect:
                return response
            await response.aclose()
            location = response.headers.get('location')
            if not location:
                raise FetchRefused("Redirect without Location header")
            url = urljoin(url, location)
        except (httpx.InvalidURL, ValueError) as e:
            raise FetchRefused("Invalid URL") from e
    raise FetchRefused(f"Too many redirects (max {MAX_REDIRECTS})")


def _may_work_later(error: Exception) -> bool:
    """Whether a request that got no answer failed for a reason that may pass"""
    if isinstance(error.__context__, httpx.InvalidURL):
        return False  # httpx reads the Location itself, and reports one that is not a URL as a protocol error
    cause = error
    while cause is not None:
        if isinstance(cause, ssl.SSLCertVerificationError):
            return False
        cause = cause.__cause__
    return isinstance(error, (httpx.TransportError, ssl.SSLError))


async def fetch_to_file(url: str, file_path: Path, limit_for: Callable[[httpx.Response], int], *,
                        total_seconds: Optional[float] = None, as_sent: bool = False) -> int:
    """
    Download `url` to `file_path` and return its size; on any failure no file is left.

    `limit_for` reads the final response, before its body, and returns the most bytes
    accepted; what it raises reaches the caller. `as_sent` asks for an uncompressed body
    and never expands one, so what is held in memory is only what the network delivered.

    Raises FetchError, or OSError when the file cannot be written. The total time does not
    interrupt a name lookup that has started: asyncio.run() returns after the resolver does.
    """
    headers = {'Accept-Encoding': 'identity'} if as_sent else None
    try:
        # trust_env=False: no HTTP(S)_PROXY from the environment may reroute the pinned connection
        async with asyncio.timeout(total_seconds) as total, httpx.AsyncClient(
                follow_redirects=False, timeout=INACTIVITY_SECONDS, trust_env=False) as client:
            response = await _final_response(client, url, headers)
            try:
                response.raise_for_status()
                return await _write_body(response, file_path, limit_for(response), as_sent)
            finally:
                await response.aclose()
    except BaseException as e:
        with contextlib.suppress(OSError):  # a name that cannot be written cannot be removed either
            file_path.unlink(missing_ok=True)
        if isinstance(e, TimeoutError) and total.expired():
            raise FetchDeadline(f"Download took longer than {total_seconds:g}s")
        if isinstance(e, httpx.HTTPStatusError):
            status = e.response.status_code
            raise FetchFailed(f"HTTP {status}", status=status, retryable=status == 429 or status >= 500) from e
        if isinstance(e, (httpx.HTTPError, ssl.SSLError)):  # httpx passes on a TLS error after the handshake
            raise FetchFailed(type(e).__name__, retryable=_may_work_later(e)) from e
        raise


async def _write_body(response: httpx.Response, file_path: Path, max_bytes: int, as_sent: bool) -> int:
    # The declared length is that of the body as sent, before any expansion
    compressed = not as_sent and 'content-encoding' in response.headers
    declared = '' if compressed else response.headers.get('content-length', '')
    if declared.isdecimal() and int(declared) > max_bytes:
        raise FetchTooLarge(f"Body of {declared} bytes, over the limit of {max_bytes}")
    written = 0
    with open(file_path, 'wb') as f:
        async for chunk in (response.aiter_raw() if as_sent else response.aiter_bytes()):
            written += len(chunk)
            if written > max_bytes:
                raise FetchTooLarge(f"Body over the limit of {max_bytes} bytes")
            f.write(chunk)
    return written
