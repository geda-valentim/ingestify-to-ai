"""Downloads from addresses a client chose (spec 0029, 4.5): limits, total time and what each failure says"""

import asyncio
import gzip
import logging
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from workers import public_http
from workers.public_http import (
    FetchDeadline,
    FetchError,
    FetchFailed,
    FetchRefused,
    FetchTooLarge,
    HostUnresolved,
    fetch_to_file,
)

BODY = b"0123456789" * 100


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get("Accept-Encoding")))
        getattr(self, self.path.partition("?")[0].strip("/").partition("/")[0])()

    def _answer(self, status=200, body=BODY, **headers):
        self.send_response(status)
        for name, value in {"Content_Length": str(len(body)), **headers}.items():
            if value is not None:
                self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def ok(self):
        self._answer()

    def status(self):
        self._answer(int(self.path.partition("?")[0].rpartition("/")[2]), b"")

    def moved(self):
        self._answer(302, b"", Location="/ok")

    def moved_badly(self):
        self._answer(302, b"", Location="http://b.example:abc/?sig=SECRET")

    def moved_to_missing(self):
        self._answer(302, b"", Location="/status/404?sig=SECRET")

    def moved_inside(self):
        self._answer(302, b"", Location="http://10.0.0.1/?sig=SECRET")

    def unsized(self):
        self._answer(Content_Length=None)

    def oversized(self):
        self._answer(body=b"", Content_Length="999999999999")

    def cut(self):
        self._answer(Content_Length=str(len(BODY) * 2))

    def packed(self):
        self._answer(body=gzip.compress(b"0" * 1_000_000), Content_Encoding="gzip")

    def packed_tiny(self):  # longer as sent than expanded
        self._answer(body=gzip.compress(b"0"), Content_Encoding="gzip")

    def drip(self):
        self.send_response(200)
        self.end_headers()
        self._slowly(b"0" * 600)

    def drip_headers(self):
        self._slowly(b"HTTP/1.0 200 OK\r\nX-Slow: " + b"0" * 600)

    def _slowly(self, data):
        for byte in data:
            self.wfile.write(bytes([byte]))
            time.sleep(0.02)

    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except OSError:  # the client gave up
            pass


@pytest.fixture
def server(monkeypatch):
    original = public_http.is_public_ip
    monkeypatch.setattr(public_http, "is_public_ip", lambda ip: ip.is_loopback or original(ip))
    http = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    http.daemon_threads = True
    http.seen = []
    http.base = f"http://127.0.0.1:{http.server_port}"
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield http
    http.shutdown()
    http.server_close()


@pytest.fixture
def fetch(server, tmp_path):
    def run(path, limit=len(BODY), **options):
        limit_for = limit if callable(limit) else lambda response: limit
        return asyncio.run(fetch_to_file(server.base + path, tmp_path / "file", limit_for, **options))

    return run


@pytest.mark.parametrize("path", ["/ok", "/moved", "/unsized"])
def test_a_body_up_to_the_limit_is_written(fetch, tmp_path, path):
    assert fetch(path) == len(BODY) and (tmp_path / "file").read_bytes() == BODY


@pytest.mark.parametrize("path, limit", [
    ("/ok", len(BODY) - 1), ("/unsized", len(BODY) - 1), ("/oversized", len(BODY)), ("/packed", 999_999),
])
def test_a_body_over_the_limit_is_refused_for_good(fetch, tmp_path, path, limit):
    with pytest.raises(FetchTooLarge) as raised:
        fetch(path, limit)
    assert not raised.value.retryable and list(tmp_path.iterdir()) == []


def test_the_limit_is_decided_from_the_final_answer(fetch, tmp_path):
    seen = []
    assert fetch("/moved", lambda response: seen.append(response.status_code) or len(BODY)) == len(BODY)
    assert seen == [200]

    class Refused(ValueError):
        pass

    def refuse(response):
        raise Refused()

    with pytest.raises(Refused):
        fetch("/ok", refuse)
    assert list(tmp_path.iterdir()) == []


def test_the_limit_of_a_compressed_body_is_on_what_it_expands_to(fetch):
    assert fetch("/packed_tiny", 1) == 1


def test_as_sent_never_expands_a_body(fetch, server, tmp_path):
    assert fetch("/packed", 1_000_000) == 1_000_000
    assert fetch("/packed", 1_000_000, as_sent=True) < 10_000
    assert gzip.decompress((tmp_path / "file").read_bytes()) == b"0" * 1_000_000
    assert server.seen[0][1] != "identity" and server.seen[1][1] == "identity"


@pytest.mark.parametrize("path", ["/drip", "/drip_headers"])
def test_a_server_that_never_stops_sending_does_not_outlast_the_total_time(fetch, tmp_path, path):
    started = time.monotonic()
    with pytest.raises(FetchDeadline) as raised:
        fetch(path, 10_000, total_seconds=0.5)
    assert time.monotonic() - started < 5
    assert not raised.value.retryable and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("status, retryable", [
    (400, False), (403, False), (404, False), (410, False), (429, True), (500, True), (502, True), (503, True),
])
def test_what_the_server_answers_says_whether_to_try_again(fetch, tmp_path, status, retryable):
    with pytest.raises(FetchFailed) as raised:
        fetch(f"/status/{status}")
    assert (raised.value.status, raised.value.retryable) == (status, retryable)
    assert list(tmp_path.iterdir()) == []


def test_a_connection_that_fails_may_be_tried_again(fetch, server, tmp_path):
    with pytest.raises(FetchFailed) as raised:
        fetch("/cut", 10_000)
    assert raised.value.status is None and raised.value.retryable
    server.shutdown()
    server.server_close()
    with pytest.raises(FetchFailed) as raised:
        fetch("/ok")
    assert raised.value.status is None and raised.value.retryable
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("url", [
    "http://10.0.0.1/x", "ftp://b.example/x", "http://user:x@b.example/x", "http:///x", "http://b.example:abc/",
    "http://[::1/x", "http://93.184.216.34:99999/x",
])
def test_a_url_that_is_not_allowed_is_refused_for_good(tmp_path, url):
    with pytest.raises(FetchRefused) as raised:
        asyncio.run(fetch_to_file(url, tmp_path / "file", lambda response: 1))
    assert not raised.value.retryable


def _tls_error(error, *wrapped_in):
    for wrapper in wrapped_in:
        outer = wrapper("x")
        outer.__cause__ = error
        error = outer
    return error


@pytest.mark.parametrize("error, retryable", [
    (_tls_error(ssl.SSLCertVerificationError("x"), OSError, httpx.ConnectError), False),
    (_tls_error(ssl.SSLError("x"), OSError, httpx.ConnectError), True),
    (ssl.SSLError("x"), True),
])
def test_a_tls_error_is_a_failure_and_a_bad_certificate_is_not_tried_again(monkeypatch, tmp_path, error, retryable):
    async def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(public_http, "send_pinned", fail)
    with pytest.raises(FetchFailed) as raised:
        asyncio.run(fetch_to_file("https://b.example/x", tmp_path / "file", lambda response: 1))
    assert raised.value.status is None and raised.value.retryable is retryable


def test_a_file_name_that_is_too_long_does_not_hide_the_failure(server, tmp_path):
    with pytest.raises(FetchFailed) as raised:
        asyncio.run(fetch_to_file(server.base + "/status/404", tmp_path / ("x" * 300), lambda response: 1))
    assert raised.value.status == 404


def test_a_cancelled_download_leaves_no_file(server, tmp_path):
    async def run():
        task = asyncio.create_task(fetch_to_file(server.base + "/drip", tmp_path / "file", lambda response: 10_000))
        while not (tmp_path / "file").exists():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(run(), 10))
    assert list(tmp_path.iterdir()) == []


def test_a_slow_name_lookup_does_not_outlast_the_total_time(monkeypatch, tmp_path):
    async def slow(self, host, port, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", slow)
    with pytest.raises(FetchDeadline):
        asyncio.run(fetch_to_file("http://b.example/x", tmp_path / "file", lambda response: 1, total_seconds=0.2))


def test_a_redirect_to_a_url_that_is_not_valid_is_not_tried_again(fetch):
    with pytest.raises(FetchFailed) as raised:
        fetch("/moved_badly")
    assert raised.value.status is None and not raised.value.retryable


@pytest.mark.parametrize("path", [
    "/status/404?sig=SECRET", "/status/503?sig=SECRET", "/moved_to_missing", "/moved_inside", "/moved_badly",
    "/cut?sig=SECRET", "/oversized?sig=SECRET", "/drip?sig=SECRET",
])
def test_neither_the_error_nor_the_log_holds_the_query(fetch, server, caplog, path):
    with caplog.at_level(logging.DEBUG, logger="workers.public_http"), pytest.raises(FetchError) as raised:
        fetch(path, 10_000, total_seconds=1)
    said = str(raised.value) + repr(raised.value) + "".join(
        r.getMessage() for r in caplog.records if r.name == "workers.public_http")
    assert "SECRET" not in said and server.base not in said
    assert isinstance(raised.value, FetchRefused) == (path == "/moved_inside")


def test_a_failed_connection_is_logged_without_the_query(fetch, server, caplog):
    server.shutdown()
    server.server_close()
    with pytest.raises(FetchFailed) as raised:
        fetch("/ok?sig=SECRET")
    assert "Could not connect to 127.0.0.1" in caplog.text
    assert "SECRET" not in str(raised.value) + "".join(
        r.getMessage() for r in caplog.records if r.name == "workers.public_http")


@pytest.mark.parametrize("code, retryable", [
    (socket.EAI_NONAME, False), (socket.EAI_NODATA, False), (socket.EAI_AGAIN, True), (socket.EAI_SYSTEM, True),
])
def test_a_name_without_an_address_is_told_from_a_resolver_that_failed(monkeypatch, tmp_path, code, retryable):
    async def fail(self, host, port, **kwargs):
        raise socket.gaierror(code, "x")

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", fail)
    with pytest.raises(HostUnresolved) as raised:
        asyncio.run(fetch_to_file("http://b.example/x", tmp_path / "file", lambda response: 1))
    assert isinstance(raised.value, FetchError) and raised.value.retryable is retryable
