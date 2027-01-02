# tests/_network_guard.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Refuse every real connection of the test process, and remember who asked.

Production code turns a failed connection into an ordinary "no answer", so a
refusal alone would let a test pass while it depends on the network.  The guard
therefore also notes each refused host; ``tests/conftest.py`` fails the test
that asked for it.

Loopback connections stay open for tests that run their own local server, and
so does the reading of a numeric address, which asks no name server.  The guard
sees Python sockets of this process only: not a child process, not Qt's own
network stack, not a numeric address opened by asyncio on Windows.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import threading

_real_getaddrinfo = socket.getaddrinfo
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_sendto = socket.socket.sendto

# This computer's own name is what a server bound to all its addresses looks up.
_LOCAL_NAMES = {"", "localhost", "localhost.localdomain", "ip6-localhost", socket.gethostname().lower()}
_PROXY_NAMES = {"http_proxy", "https_proxy", "all_proxy"}

_lock = threading.Lock()
_refused: list[str] = []


def _text(host) -> str:
    return host.decode("ascii", "replace") if isinstance(host, (bytes, bytearray)) else str(host or "")


def _address(host):
    try:
        return ipaddress.ip_address(_text(host).partition("%")[0])
    except ValueError:
        return None


def _is_local(host) -> bool:
    address = _address(host)
    if address is None:
        return _text(host).lower().rstrip(".") in _LOCAL_NAMES
    return address.is_loopback or address.is_unspecified


def _refuse(host, port=None):
    where = _text(host) if port is None else f"{_text(host)}:{port}"
    with _lock:
        _refused.append(where)
    raise ConnectionRefusedError(f"tests may not reach the network: {where}")


def _getaddrinfo(host, port, *args, **kwargs):
    if not _is_local(host) and _address(host) is None:
        _refuse(host, port)
    return _real_getaddrinfo(host, port, *args, **kwargs)


def _check(address):
    # A Unix socket path is not a tuple and never leaves the machine.
    if isinstance(address, tuple) and not _is_local(address[0]):
        _refuse(address[0], address[1])


def _connect(sock, address):
    _check(address)
    return _real_connect(sock, address)


def _connect_ex(sock, address):
    _check(address)
    return _real_connect_ex(sock, address)


def _sendto(sock, data, *flags_and_address):
    if flags_and_address:
        _check(flags_and_address[-1])
    return _real_sendto(sock, data, *flags_and_address)


def _local_only(lookup):
    def guarded(host):
        if not _is_local(host):
            _refuse(host)
        return lookup(host)
    return guarded


def install() -> None:
    socket.getaddrinfo = _getaddrinfo
    for name in ("gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
        setattr(socket, name, _local_only(getattr(socket, name)))
    socket.socket.connect = _connect
    socket.socket.connect_ex = _connect_ex
    socket.socket.sendto = _sendto
    # A proxy on this machine would be a local connection that leaves it.
    for name in [name for name in os.environ if name.lower() in _PROXY_NAMES]:
        del os.environ[name]


def take_refused() -> list[str]:
    """The hosts refused since the last call, each once, in order."""
    with _lock:
        hosts = list(dict.fromkeys(_refused))
        _refused.clear()
    return hosts
