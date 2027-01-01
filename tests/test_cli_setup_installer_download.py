"""Installer download against a local TLS server (never a real vendor host)."""
from __future__ import annotations

import datetime
import socket
import ssl
import threading
import time
import urllib.request

import pytest

from core.app.providers.cli_setup import install

cryptography = pytest.importorskip("cryptography")
certifi = pytest.importorskip("certifi")

_HOSTS = ("claude.ai", "downloads.claude.ai", "chatgpt.com", "antigravity.google")
_SH = install.Installer("https://claude.ai/install.sh", ("claude.ai", "downloads.claude.ai"), "sh")
_PS1 = install.Installer("https://claude.ai/install.ps1", ("claude.ai", "downloads.claude.ai"), "ps1")
_SCRIPT = b"#!/bin/bash\necho installed\n"


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    root = tmp_path_factory.mktemp("pki")
    now = datetime.datetime.now(datetime.timezone.utc)

    def name(common):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_cert = (
        x509.CertificateBuilder().subject_name(name("Test CA")).issuer_name(name("Test CA"))
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                key_encipherment=False, data_encipherment=False, key_agreement=False,
                encipher_only=False, decipher_only=False,
            ), critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf = (
        x509.CertificateBuilder().subject_name(name(_HOSTS[0])).issuer_name(ca_cert.subject)
        .public_key(leaf_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False,
        )
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host) for host in _HOSTS]), critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    ca_file = root / "ca.pem"
    ca_file.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    chain_file = root / "leaf.pem"
    chain_file.write_bytes(
        leaf.public_bytes(serialization.Encoding.PEM)
        + leaf_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return ca_file, chain_file


class _Server:
    """One-connection-at-a-time TLS server; handlers write hand-made HTTP responses."""

    def __init__(self, chain_file, handler):
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(chain_file)
        self.handler = handler
        self.done = threading.Event()
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.listener.settimeout(0.1)
        self.port = self.listener.getsockname()[1]
        self.threads = [threading.Thread(target=self._accept, daemon=True)]
        self.threads[0].start()

    def _accept(self):
        while not self.done.is_set():
            try:
                raw, _addr = self.listener.accept()
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                return
            worker = threading.Thread(target=self._serve, args=(raw,), daemon=True)
            self.threads.append(worker)
            worker.start()

    def _serve(self, raw):
        raw.settimeout(None)
        try:
            with self.context.wrap_socket(raw, server_side=True) as conn:
                conn.settimeout(15)
                data = b""
                while b"\r\n\r\n" not in data:
                    part = conn.recv(4096)
                    if not part:
                        return
                    data += part
                self.handler(conn, self.done)
                try:
                    conn.unwrap()
                except (OSError, ValueError):
                    pass
        except (OSError, ssl.SSLError):
            pass
        finally:
            raw.close()

    def close(self):
        self.done.set()
        self.listener.close()
        for thread in self.threads:
            thread.join(timeout=5)


@pytest.fixture
def serve(monkeypatch, pki):
    ca_file, chain_file = pki
    servers = []
    monkeypatch.setattr(install.certifi, "where", lambda: str(ca_file))
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    real_connect = socket.create_connection
    ports = {}

    def connect(address, *args, **kwargs):
        host, port = address
        if host in _HOSTS and port == 443:
            return real_connect(("127.0.0.1", ports["port"]), *args, **kwargs)
        raise AssertionError(f"unexpected connection to {address}")

    monkeypatch.setattr(socket, "create_connection", connect)

    def start(handler):
        server = _Server(chain_file, handler)
        servers.append(server)
        ports["port"] = server.port
        return server

    yield start
    for server in servers:
        server.close()


def _reply(body: bytes, *, content_type="text/x-shellscript", length=True, extra=""):
    head = f"HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\nConnection: close\r\n{extra}"
    if length:
        head += f"Content-Length: {len(body)}\r\n"
    return head.encode("ascii") + b"\r\n" + body


def _static(body: bytes, **kwargs):
    def handler(conn, _done):
        conn.sendall(_reply(body, **kwargs))
    return handler


def _chunked(parts, *, finish=True):
    def handler(conn, _done):
        conn.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
            b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
        )
        for part in parts:
            conn.sendall(b"%x\r\n%s\r\n" % (len(part), part))
        if finish:
            conn.sendall(b"0\r\n\r\n")
    return handler


# --- liveness: quiet periods, deadline and cancellation ---------------------


def test_pause_longer_than_one_second_mid_body_is_tolerated(serve):
    def handler(conn, done):
        head = _reply(_SCRIPT)
        cut = len(head) - 8
        conn.sendall(head[:cut])
        done.wait(1.5)
        conn.sendall(head[cut:])

    serve(handler)
    started = time.monotonic()
    assert install.download_installer(_SH)[0] == _SCRIPT
    assert time.monotonic() - started >= 1.4


def test_pause_before_first_body_byte_is_tolerated(serve):
    def handler(conn, done):
        head = _reply(_SCRIPT)
        cut = len(head) - len(_SCRIPT)
        conn.sendall(head[:cut])
        done.wait(1.3)
        conn.sendall(head[cut:])

    serve(handler)
    assert install.download_installer(_SH)[0] == _SCRIPT


def test_cancel_during_a_long_pause_interrupts_promptly(serve):
    def handler(conn, done):
        head = _reply(_SCRIPT)
        conn.sendall(head[:-5])
        done.wait(20)

    serve(handler)
    cancelled = threading.Event()
    threading.Timer(0.6, cancelled.set).start()
    started = time.monotonic()
    with pytest.raises(InterruptedError):
        install.download_installer(_SH, cancelled=cancelled)
    assert time.monotonic() - started < 2.1


def test_global_deadline_is_enforced_on_a_silent_server(serve):
    def handler(conn, done):
        conn.sendall(_reply(_SCRIPT)[:-5])
        done.wait(20)

    serve(handler)
    started = time.monotonic()
    with pytest.raises(ConnectionError):
        install.download_installer(_SH, timeout=1.0)
    assert time.monotonic() - started < 3.0


# --- liveness before the first body byte: connect, TLS handshake, headers ---


def test_global_deadline_is_enforced_while_the_server_withholds_the_headers(serve):
    def handler(_conn, done):
        done.wait(20)

    serve(handler)
    started = time.monotonic()
    with pytest.raises(ConnectionError):
        install.download_installer(_SH, timeout=1.0)
    assert time.monotonic() - started < 1.8


def test_global_deadline_is_enforced_while_the_server_dribbles_the_headers(serve):
    def handler(conn, done):
        # One header byte every 0.3 s never trips a per-read timeout of 1 s.
        for index in range(0, 400):
            conn.sendall(_reply(_SCRIPT)[index:index + 1])
            if done.wait(0.3):
                return

    serve(handler)
    started = time.monotonic()
    with pytest.raises(ConnectionError):
        install.download_installer(_SH, timeout=1.0)
    assert time.monotonic() - started < 1.8


def test_cancel_during_a_header_stall_interrupts_promptly(serve):
    def handler(_conn, done):
        done.wait(20)

    serve(handler)
    cancelled = threading.Event()
    threading.Timer(0.5, cancelled.set).start()
    started = time.monotonic()
    with pytest.raises(InterruptedError):
        install.download_installer(_SH, cancelled=cancelled)
    assert time.monotonic() - started < 1.5


def test_cancel_during_a_stalled_tls_handshake_interrupts_promptly(serve, monkeypatch):
    serve(_static(_SCRIPT))  # installs the certificate and host patching only
    silent = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    silent.bind(("127.0.0.1", 0))
    silent.listen(1)  # the kernel accepts the TCP connection; nobody ever answers

    def connect(_address, timeout=None, *_args, **_kwargs):
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.settimeout(timeout)
        client.connect(silent.getsockname())
        return client

    monkeypatch.setattr(socket, "create_connection", connect)
    cancelled = threading.Event()
    threading.Timer(0.5, cancelled.set).start()
    started = time.monotonic()
    try:
        with pytest.raises(InterruptedError):
            install.download_installer(_SH, cancelled=cancelled)
        assert time.monotonic() - started < 1.5
    finally:
        silent.close()


def _cancel_a_header_stall_and_record(serve, monkeypatch):
    """Cancel a download whose server withholds the headers; record who closes sockets.

    Returns (calling thread, worker thread, registered sockets, events) where each
    event is (operation, thread, socket id) for close/detach/shutdown calls.
    """
    events, registered, workers = [], [], []

    def spy(owner, name):
        original = getattr(owner, name)

        def wrapper(self, *args, **kwargs):
            events.append((name, threading.current_thread(), id(self)))
            return original(self, *args, **kwargs)

        monkeypatch.setattr(owner, name, wrapper)

    for owner, name in (
        (socket.socket, "close"), (socket.socket, "_real_close"), (socket.socket, "detach"),
        (ssl.SSLSocket, "close"), (ssl.SSLSocket, "_real_close"), (ssl.SSLSocket, "detach"),
        (ssl.SSLSocket, "shutdown"),
    ):
        if name in vars(owner):
            spy(owner, name)
    attach = install._DownloadGuard.attach

    def recording_attach(guard, sock):
        registered.append(sock)
        workers.append(threading.current_thread())
        return attach(guard, sock)

    monkeypatch.setattr(install._DownloadGuard, "attach", recording_attach)
    serve(lambda _conn, done: done.wait(20))
    cancelled = threading.Event()
    threading.Timer(0.5, cancelled.set).start()
    started = time.monotonic()
    with pytest.raises(InterruptedError):
        install.download_installer(_SH, cancelled=cancelled, timeout=2.0)
    assert time.monotonic() - started < 1.5
    assert workers and workers[0] is not threading.current_thread()
    return threading.current_thread(), workers[0], registered, events


def test_cancel_never_closes_or_detaches_a_socket_from_the_calling_thread(serve, monkeypatch):
    caller, worker, registered, events = _cancel_a_header_stall_and_record(serve, monkeypatch)
    worker.join(6)
    mine = {id(sock) for sock in registered}
    assert mine
    assert [event for event in events if event[2] in mine and event[1] is caller] == []
    # The interrupt is the base-class shutdown, never SSLSocket.shutdown (which drops _sslobj).
    assert [event for event in events if event[2] in mine and event[0] == "shutdown"] == []


def test_worker_ends_after_cancel_and_closes_its_own_sockets(serve, monkeypatch):
    _caller, worker, registered, events = _cancel_a_header_stall_and_record(serve, monkeypatch)
    worker.join(6)
    assert not worker.is_alive()
    mine = {id(sock) for sock in registered}
    closers = {event[1] for event in events if event[2] in mine and event[0] == "_real_close"}
    assert closers == {worker}
    assert all(sock.fileno() == -1 for sock in registered)


# --- framing -----------------------------------------------------------------


def test_response_without_length_or_chunking_is_rejected(serve):
    serve(_static(_SCRIPT, length=False))
    with pytest.raises(ConnectionError):
        install.download_installer(_SH)


def test_truncated_declared_length_is_rejected(serve):
    def handler(conn, _done):
        conn.sendall(_reply(_SCRIPT)[:-6])

    serve(handler)
    with pytest.raises(ConnectionError):
        install.download_installer(_SH)


def test_truncated_chunked_response_is_a_connection_error(serve):
    serve(_chunked([_SCRIPT[:10], _SCRIPT[10:]], finish=False))
    with pytest.raises(ConnectionError):
        install.download_installer(_SH)


def test_complete_chunked_response_is_accepted(serve):
    serve(_chunked([_SCRIPT[:10], _SCRIPT[10:]]))
    assert install.download_installer(_SH)[0] == _SCRIPT


def test_json_content_type_is_rejected(serve):
    serve(_static(_SCRIPT, content_type="application/json"))
    with pytest.raises(ValueError):
        install.download_installer(_SH)


# --- content shape -----------------------------------------------------------


@pytest.mark.parametrize("body", [
    b"#!/bin/sh\necho hi\n",
    b"#!/bin/bash\nset -e\n",
    b"#!/usr/bin/env bash\necho hi\n",
    b"#!/usr/bin/env sh\necho hi\n",
    b"#!/bin/bash -e\necho hi\n",
    b"#!/bin/sh\r\necho hi\r\n",
])
def test_shell_installer_with_a_sh_or_bash_shebang_is_accepted(serve, body):
    serve(_static(body))
    assert install.download_installer(_SH)[0] == body


@pytest.mark.parametrize("body", [
    b"Service is down for maintenance.\nTry again later.\n",
    b"\xef\xbb\xbf#!/bin/sh\necho hi\n",
    b"# just a comment\necho hi\n",
    b"set -e\necho hi\n",
    b"\n#!/bin/sh\necho hi\n",
    b"#!/usr/bin/python3\nprint(1)\n",
    b"#!/usr/bin/env python\nprint(1)\n",
    b"#!bash\necho hi\n",
])
def test_shell_installer_without_a_shell_shebang_is_rejected(serve, body):
    serve(_static(body, content_type="text/plain"))
    with pytest.raises(ValueError):
        install.download_installer(_SH)


@pytest.mark.parametrize("body", [
    b'{"error": "denied"}',
    b'[{"error": "denied"}]',
    b"<Error>denied</Error>",
    b'\xef\xbb\xbf{"error": "denied"}',
    b'  \n{"error": "denied"}',
    b"[" * 100_000 + b"]" * 100_000,
])
def test_powershell_installer_that_looks_like_json_or_xml_is_rejected(serve, body):
    serve(_static(body, content_type="text/plain"))
    with pytest.raises(ValueError):
        install.download_installer(_PS1)


@pytest.mark.parametrize("body", [
    b"Write-Output 'install'\r\n",
    b"\xef\xbb\xbfWrite-Output 'install'\r\n",
    b"# Installer\r\n$ErrorActionPreference = 'Stop'\r\n",
    b"[CmdletBinding()]\r\nparam([string]$Target)\r\nWrite-Output $Target\r\n",
    b"<#\r\n.SYNOPSIS\r\nInstalls the CLI.\r\n#>\r\nWrite-Output 'install'\r\n",
])
def test_normal_powershell_installer_is_accepted(serve, body):
    serve(_static(body, content_type="text/plain"))
    assert install.download_installer(_PS1)[0] == body
