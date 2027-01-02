# tests/test_biblio_glutton_configured_address.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The biblio-glutton address the user configured may be local; nothing else may."""

from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import socket
import threading
import urllib.error
import urllib.request

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.fetch.transport import public_http
from core.fetch.transport.http_headers import open_request
from core.resolve import service as resolve
from core.resolve.providers import biblio_glutton
from tests.test_providers_biblio_glutton import _record, _ref

Refused = public_http.PublicFetchPolicyError


@contextmanager
def _server(redirect_to=None):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - name fixed by http.server
            seen.append(self.path)
            target = redirect_to(self) if redirect_to and len(seen) == 1 else None
            body = b"" if target else json.dumps(_record()).encode()
            self.send_response(302 if target else 200)
            if target:
                self.send_header("Location", target)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture(autouse=True)
def _direct_and_unattended(monkeypatch):
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(
        public_http.network_consent, "request_permission",
        lambda scope: pytest.fail(f"the user was asked about {scope}"))


@pytest.fixture
def connected(monkeypatch):
    """Names answer from a table; a connection is recorded and goes nowhere."""
    table, attempts = {}, []

    def resolve_name(host, port, **_kwargs):
        return [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ip, port, 0, 7 if ip.startswith("fe80") else 0))
            if ":" in ip else (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
            for ip in table.get(host, [host])]

    def connect(answers, **_kwargs):
        attempts.extend(sockaddr[0] for *_rest, sockaddr in answers)
        raise ConnectionRefusedError("recorded")

    monkeypatch.setattr(public_http.socket, "getaddrinfo", resolve_name)
    monkeypatch.setattr(public_http, "_connect_numeric", connect)
    return table, attempts


def _open(url, opener=open_request):
    try:
        return opener(urllib.request.Request(url), timeout=5)
    except urllib.error.URLError as error:
        # urllib wraps what is raised while connecting.
        raise error.reason if isinstance(error.reason, OSError) else error


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_a_local_service_the_user_configured_is_asked(monkeypatch, host):
    with _server() as (port, seen):
        monkeypatch.setenv("BIBLIO_GLUTTON_URL", f"http://{host}:{port}")
        result = biblio_glutton.discover(_ref())
    assert result["status"] == "resolved", result
    assert len(seen) == 1


@pytest.mark.parametrize("url, answers, reached", [
    ("http://192.168.1.20:8080", ["192.168.1.20"], ["192.168.1.20"]),
    ("http://[fd12::5]:8080", ["fd12::5"], ["fd12::5"]),
    # A machine on the network also answers with its link-local address: that one is skipped.
    ("http://glutton.lan:8080", ["fe80::1", "10.0.0.7"], ["10.0.0.7"]),
])
def test_an_address_on_the_local_network_needs_no_question(monkeypatch, connected, url, answers, reached):
    table, attempts = connected
    table.update({"glutton.lan": answers, "fd12::5": answers})
    with public_http.configured_service_origin(url), pytest.raises(ConnectionRefusedError):
        _open(url + "/service/lookup")
    assert attempts == reached


@pytest.mark.parametrize("answers", [
    ["169.254.169.254"], ["10.0.0.7", "169.254.169.254"], ["0.0.0.0"], ["fe80::1"], ["224.0.0.1"],
])
def test_metadata_and_unroutable_addresses_stay_refused(connected, answers):
    table, attempts = connected
    table["glutton.lan"] = answers
    with public_http.configured_service_origin("http://glutton.lan:8080"), pytest.raises(Refused):
        _open("http://glutton.lan:8080/service/lookup")
    assert attempts == []


def test_a_configured_metadata_host_stays_refused(connected):
    with public_http.configured_service_origin("http://metadata.google.internal"), pytest.raises(Refused):
        _open("http://metadata.google.internal/service/lookup")


@pytest.mark.parametrize("host", [
    "glutton", "glutton.local", "glutton.lan", "Glutton.Home.Arpa.", "glutton.internal", "sub.localhost",
])
def test_a_name_that_is_local_by_form_is_accepted(connected, host):
    table, attempts = connected
    table[host] = ["127.0.0.1"]
    with public_http.configured_service_origin(f"http://{host}:8080"), pytest.raises(ConnectionRefusedError):
        _open(f"http://{host}:8080/service/lookup")
    assert attempts == ["127.0.0.1"]


# The last name holds no ASCII dot: its ideographic full stop is one for DNS.
@pytest.mark.parametrize("host", [
    "glutton.example.org", "lan.example.org", "glutton.notlocal", "glutton\u3002org"])
@pytest.mark.parametrize("answers", [["127.0.0.1"], ["93.184.216.34", "::1"], ["::ffff:127.0.0.1"]])
def test_a_public_name_never_leads_to_this_computer(connected, host, answers):
    table, attempts = connected
    table[host] = answers
    with public_http.configured_service_origin(f"http://{host}:8080"), pytest.raises(Refused):
        public_http._connect_route(host, 8080, origin_url=f"http://{host}:8080/x", via_proxy=False)
    assert attempts == []


@pytest.mark.parametrize("approved", [False, True])
def test_a_public_name_that_leads_to_the_local_network_asks(monkeypatch, connected, approved):
    table, attempts = connected
    table["glutton.example.org"] = ["10.0.0.5"]
    asked = []
    monkeypatch.setattr(public_http.network_consent, "request_permission",
                        lambda scope: asked.append(scope["addresses"]) or approved)
    with public_http.configured_service_origin("http://glutton.example.org:8080"), pytest.raises(
            ConnectionRefusedError if approved else Refused):
        _open("http://glutton.example.org:8080/service/lookup")
    assert asked == [["10.0.0.5"]]
    assert attempts == (["10.0.0.5"] if approved else [])


def test_only_that_exact_origin_is_accepted(connected):
    _table, attempts = connected
    with public_http.configured_service_origin("http://127.0.0.1:8080/glutton"):
        for url in ("http://127.0.0.1:8081/", "https://127.0.0.1:8080/", "http://127.0.0.2:8080/",
                    "http://localhost:8080/", "http://192.168.1.20:8080/", "http://10.0.0.7/"):
            with pytest.raises(Refused):
                _open(url)
    assert attempts == []


def test_the_acceptance_ends_with_the_lookup(monkeypatch):
    with _server() as (port, seen):
        monkeypatch.setenv("BIBLIO_GLUTTON_URL", f"http://127.0.0.1:{port}")
        assert biblio_glutton.discover(_ref())["status"] == "resolved"
        # Any other caller, even for the same address, keeps the rule.
        with pytest.raises(Refused):
            resolve._get(f"http://127.0.0.1:{port}/service/lookup")
    assert len(seen) == 1


def test_a_redirect_to_another_local_address_is_refused(monkeypatch):
    with _server() as (other_port, other_seen):
        with _server(lambda _request: f"http://127.0.0.1:{other_port}/admin") as (port, seen):
            monkeypatch.setenv("BIBLIO_GLUTTON_URL", f"http://127.0.0.1:{port}")
            result = biblio_glutton.discover(_ref())
    assert result["status"] == "unresolved" and "PublicFetchPolicyError" in result["reason"]
    assert (len(seen), other_seen) == (1, [])


def test_a_redirect_inside_the_configured_service_is_followed(monkeypatch):
    with _server(lambda request: "/moved" + request.path) as (port, seen):
        monkeypatch.setenv("BIBLIO_GLUTTON_URL", f"http://127.0.0.1:{port}")
        assert biblio_glutton.discover(_ref())["status"] == "resolved"
    assert len(seen) == 2


def test_an_address_with_credentials_is_refused(monkeypatch):
    with _server() as (port, seen):
        address = f"http://user:secret@127.0.0.1:{port}"
        monkeypatch.setenv("BIBLIO_GLUTTON_URL", address)
        assert biblio_glutton.discover(_ref()) is None
        with pytest.raises(Refused), public_http.configured_service_origin(address):
            pass
    assert seen == []


def test_a_proxy_changes_nothing(monkeypatch, connected):
    _table, attempts = connected
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": "http://proxy.example:3128"})
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda _host: False)
    from core.fetch.transport.http_headers import _build_consent_opener

    with public_http.configured_service_origin("http://127.0.0.1:8080"), pytest.raises(Refused):
        _open("http://127.0.0.1:8080/service/lookup", _build_consent_opener().open)
    assert attempts == []
