# tests/test_network_guard.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The suite's network guard: refuses, remembers, and fails the test that asked."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from tests import _network_guard

ROOT = Path(__file__).resolve().parents[1]


def _ask(address):
    connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        connection.connect(address)
    finally:
        connection.close()


@pytest.mark.parametrize(("ask", "refused"), [
    (lambda: socket.getaddrinfo("journal.example", 443), ["journal.example:443"]),
    (lambda: socket.getaddrinfo(b"journal.example", 80), ["journal.example:80"]),
    (lambda: socket.create_connection(("journal.example", 443), timeout=1), ["journal.example:443"]),
    (lambda: _ask(("192.0.2.1", 443)), ["192.0.2.1:443"]),
    (lambda: socket.socket().connect_ex(("192.0.2.1", 443)), ["192.0.2.1:443"]),
    (lambda: socket.socket(type=socket.SOCK_DGRAM).sendto(b"?", ("192.0.2.1", 53)), ["192.0.2.1:53"]),
    (lambda: socket.gethostbyname("journal.example"), ["journal.example"]),
    (lambda: socket.gethostbyname_ex("journal.example"), ["journal.example"]),
    (lambda: socket.gethostbyaddr("192.0.2.1"), ["192.0.2.1"]),
])
def test_an_outside_host_is_refused_and_remembered(ask, refused):
    with pytest.raises(ConnectionRefusedError, match="may not reach the network"):
        ask()
    assert _network_guard.take_refused() == refused
    assert _network_guard.take_refused() == []


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_a_local_server_stays_reachable(host):
    with socket.create_server(("127.0.0.1", 0)) as server:
        with socket.create_connection((host, server.getsockname()[1]), timeout=5):
            pass
    # Its other names, and "any address of this machine" (a connection where the system allows it).
    assert all(map(_network_guard._is_local, ("LOCALHOST.", "localhost.localdomain", "0.0.0.0", "::", "::1")))
    assert socket.getaddrinfo("192.0.2.1", 443)  # a numeric address asks no name server
    assert _network_guard.take_refused() == []


def test_this_computers_own_name_is_local():
    # What a server bound to every address of the machine looks up on starting.
    with HTTPServer(("", 0), BaseHTTPRequestHandler, bind_and_activate=False) as server:
        server.server_bind()
        assert server.server_name
    assert socket.getfqdn()
    assert _network_guard.take_refused() == []


def test_sendto_without_an_address_fails_as_the_socket_itself_does():
    with socket.socket(type=socket.SOCK_DGRAM) as sender, pytest.raises(TypeError, match="sendto"):
        sender.sendto(b"?")


def _run(tmp_path, source):
    (tmp_path / "test_inner.py").write_text(source, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "tests.conftest",
         "--rootdir", str(tmp_path), str(tmp_path / "test_inner.py")],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=120)


def test_a_test_that_swallows_the_refusal_fails_and_names_the_host(tmp_path):
    done = _run(tmp_path, """
import socket, threading, unittest

def ask(host):
    try:
        socket.create_connection((host, 443), timeout=1)
    except OSError:
        pass

def test_asks():
    ask("first.example")
    worker = threading.Thread(target=ask, args=("second.example",))
    worker.start()
    worker.join()

class Case(unittest.TestCase):
    def test_asks(self):
        ask("third.example")

def test_asks_nothing():
    pass
""")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "tried to reach the network: first.example:443, second.example:443" in done.stdout
    assert "tried to reach the network: third.example:443" in done.stdout
    assert "3 passed, 2 errors" in done.stdout


def test_what_is_asked_outside_a_test_fails_the_session_and_blames_no_test(tmp_path):
    done = _run(tmp_path, """
import socket, threading
import pytest

def ask(host):
    try:
        socket.create_connection((host, 443), timeout=1)
    except OSError:
        pass

ask("import.example")
go = threading.Event()

def late():
    go.wait(30)
    ask("thread.example")

worker = threading.Thread(target=late)

@pytest.fixture(scope="module")
def wide():
    ask("setup.example")
    yield
    go.set()
    worker.join()
    ask("teardown.example")

def test_first(wide):
    worker.start()

def test_second():
    pass
""")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "2 passed" in done.stdout and "error" not in done.stdout.lower()
    for host, when in (("import", "before test_inner.py::test_first"), ("setup", "before test_inner.py::test_first"),
                       ("thread", "after the last test"), ("teardown", "after the last test")):
        assert f"tried to reach the network: {host}.example:443 ({when})" in done.stdout
