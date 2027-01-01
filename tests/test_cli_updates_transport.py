"""The bounded version GET against a local TLS server (never a vendor host)."""
from __future__ import annotations

import time
import urllib.request

import pytest

from core.app.providers.cli_setup import install, updates
from tests.test_cli_setup_installer_download import (  # noqa: F401  (fixtures)
    _chunked, _reply, _static, pki, serve,
)

pytestmark = pytest.mark.local_vendor_fetch

_HOST = "downloads.claude.ai"
_URL = f"https://{_HOST}/claude-code-releases/latest"
_UA = "Callimachus-Test/1"


def get(url=_URL, hosts=(_HOST,), *, max_bytes=1024, timeout=3.0, cancelled=None):
    return install.fetch_bounded(
        url, hosts, max_bytes=max_bytes, timeout=timeout, user_agent=_UA,
        cancelled=cancelled,
    )


def test_a_plain_200_returns_the_body(serve):
    serve(_static(b"2.5.0\n", content_type="text/plain"))
    assert get() == b"2.5.0\n"


def test_a_json_body_is_accepted_unlike_an_installer(serve):
    serve(_static(b'{"tag_name": "v1.0.0"}', content_type="application/json"))
    assert get() == b'{"tag_name": "v1.0.0"}'


def test_the_request_carries_only_a_user_agent(serve, monkeypatch):
    seen = []

    class Recording(urllib.request.Request):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            seen.append(self)

    monkeypatch.setattr(install, "Request", Recording)
    serve(_static(b"1.0.0", content_type="text/plain"))
    get()
    request = seen[0]
    assert request.get_method() == "GET" and request.data is None
    assert request.headers == {"User-agent": _UA}
    assert request.unredirected_hdrs == {"Host": _HOST}  # added by urllib; no cookie or auth


@pytest.mark.parametrize("location", [
    f"https://{_HOST}/elsewhere", "https://claude.ai/install.sh", "http://claude.ai/x",
])
def test_redirects_are_refused_even_within_the_host(serve, location):
    serve(lambda conn, _done: conn.sendall(
        f"HTTP/1.1 302 Found\r\nLocation: {location}\r\nContent-Length: 0\r\n"
        "Connection: close\r\n\r\n".encode("ascii")
    ))
    with pytest.raises(ConnectionError):
        get()


def test_a_url_on_another_host_is_refused_before_any_connection(serve):
    serve(_static(b"1.0.0"))  # any connection attempt would be served; none is made
    for url in (
        "https://claude.ai/latest", "http://downloads.claude.ai/latest",
        "https://downloads.claude.ai@claude.ai/latest", "https://downloads.claude.ai:8443/latest",
    ):
        with pytest.raises(ValueError):
            get(url)


@pytest.mark.parametrize("status", ["404 Not Found", "500 Internal Server Error", "304 Not Modified"])
def test_a_non_200_is_an_error(serve, status):
    serve(lambda conn, _done: conn.sendall(
        f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode("ascii")
    ))
    with pytest.raises(ConnectionError):
        get()


def test_a_2xx_that_is_not_200_is_refused(serve):
    serve(lambda conn, _done: conn.sendall(
        b"HTTP/1.1 203 Non-Authoritative Information\r\nContent-Length: 5\r\n"
        b"Content-Type: text/plain\r\nConnection: close\r\n\r\n1.0.0"
    ))
    with pytest.raises(ValueError):
        get()


def test_an_oversized_declared_length_is_refused(serve):
    serve(_static(b"1" * 2048, content_type="text/plain"))
    with pytest.raises(ValueError):
        get(max_bytes=1024)


def test_an_oversized_chunked_body_is_refused(serve):
    serve(_chunked([b"1" * 700, b"1" * 700]))
    with pytest.raises(ValueError):
        get(max_bytes=1024)


def test_a_body_without_a_verifiable_length_is_refused(serve):
    serve(_static(b"1.0.0", content_type="text/plain", length=False))
    with pytest.raises(ConnectionError):
        get()


def test_a_truncated_body_is_refused(serve):
    serve(lambda conn, _done: conn.sendall(
        b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\nContent-Type: text/plain\r\n"
        b"Connection: close\r\n\r\n1.0"
    ))
    with pytest.raises(ConnectionError):
        get()


def test_the_global_deadline_holds_on_a_silent_server(serve):
    serve(lambda _conn, done: done.wait(20))
    started = time.monotonic()
    with pytest.raises(ConnectionError):
        get(timeout=1.0)
    assert time.monotonic() - started < 4.0


def test_a_cancelled_fetch_stops(serve):
    import threading
    cancelled = threading.Event()
    cancelled.set()
    serve(lambda _conn, done: done.wait(20))
    with pytest.raises(InterruptedError):
        get(cancelled=cancelled, timeout=5.0)


@pytest.mark.parametrize("bad", [0, -1, True, "5"])
def test_an_invalid_cap_is_refused(bad):
    with pytest.raises(ValueError):
        get(max_bytes=bad)


# --- through the real fetch, end to end -------------------------------------------------


def test_latest_version_reads_a_valid_answer(serve, monkeypatch):
    serve(_static(b"2.5.0\n", content_type="text/plain"))
    monkeypatch.setitem(
        updates.SOURCES, "claude_cli",
        updates.VersionSource(_HOST, updates.SOURCES["claude_cli"].url_for, updates.parse_claude),
    )
    assert updates.latest_version("claude_cli") == (2, 5, 0)


@pytest.mark.parametrize("handler", [
    _static(b"<html>Service unavailable</html>", content_type="text/html"),
    _static(b"not a version", content_type="text/plain"),
    _static(b"9" * 70_000, content_type="text/plain"),
    lambda conn, _done: conn.sendall(
        b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    ),
])
def test_latest_version_is_unknown_for_a_bad_answer(serve, handler):
    serve(handler)
    assert updates.latest_version("claude_cli") is None
