#!/usr/bin/env python3
# core/shared/http_body_limits.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bound HTTP response reads before a body reaches parsers or caches."""

from __future__ import annotations

import http.client
import time

HTTP_METADATA_BODY_LIMIT = 32 * 1024 * 1024
HTTP_DOCUMENT_BODY_LIMIT = 256 * 1024 * 1024
HTTP_READ_CHUNK_SIZE = 64 * 1024


class HTTPBodyLimitError(RuntimeError):
    """An HTTP response exceeded its allowed encoded or decoded body size."""

    reason_code = "http_body_limit_exceeded"

    def __init__(self, limit_bytes: int, *, observed_bytes: int | None = None,
                 declared_bytes: int | None = None) -> None:
        self.limit_bytes = int(limit_bytes)
        self.observed_bytes = observed_bytes
        self.declared_bytes = declared_bytes
        if declared_bytes is not None:
            detail = f"declared {declared_bytes} bytes"
        elif observed_bytes is not None:
            detail = f"at least {observed_bytes} bytes"
        else:
            detail = "response body"
        super().__init__(
            f"HTTP {detail} exceeds the {self.limit_bytes}-byte body limit"
        )


def _header(headers, name: str):
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    if callable(getter):
        value = getter(name)
        if value is None:
            value = getter(name.lower())
        if value is None:
            value = getter(name.title())
        return value
    try:
        for key, value in headers.items():
            if str(key).lower() == name.lower():
                return value
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def _mime_tokens(value: str | None) -> list[str]:
    return [
        item.split(";", 1)[0].strip().lower()
        for item in str(value or "").split(",")
        if item.strip()
    ]


def _document_mime(mime: str) -> bool:
    return (
        mime.startswith("text/")
        or mime in {
            "application/pdf",
            "application/xhtml+xml",
            "application/epub+zip",
            "application/rtf",
            "application/postscript",
            "application/msword",
        }
        or mime.startswith("application/vnd.openxmlformats-officedocument.")
    )


def _metadata_mime(mime: str) -> bool:
    return (
        mime in {
            "application/json",
            "application/ld+json",
            "application/xml",
            "text/xml",
            "text/csv",
            "application/csv",
            "application/x-ndjson",
        }
        or mime.endswith("+json")
        or mime.endswith("+xml")
    )


def response_body_limit(
    headers=None,
    *,
    profile: str | None = None,
    accept: str | None = None,
    force_document: bool = False,
) -> int:
    """Choose a metadata or full-document cap from request and response hints.

    API JSON/XML and other structured metadata use the smaller cap. PDF, HTML,
    plain text, and explicit full-document requests retain room for large files.
    """
    accept_mimes = _mime_tokens(accept)
    response_mime = _mime_tokens(_header(headers, "Content-Type"))

    if force_document or str(profile or "").strip().lower() == "pdf":
        return HTTP_DOCUMENT_BODY_LIMIT
    if any(_document_mime(mime) and not _metadata_mime(mime) for mime in accept_mimes):
        return HTTP_DOCUMENT_BODY_LIMIT
    if any(_metadata_mime(mime) for mime in accept_mimes):
        return HTTP_METADATA_BODY_LIMIT
    if any(_document_mime(mime) and not _metadata_mime(mime) for mime in response_mime):
        return HTTP_DOCUMENT_BODY_LIMIT
    if any(_metadata_mime(mime) for mime in response_mime):
        return HTTP_METADATA_BODY_LIMIT
    if str(profile or "").strip().lower() == "api":
        return HTTP_METADATA_BODY_LIMIT
    return HTTP_DOCUMENT_BODY_LIMIT


def total_read_deadline(
    started: float, timeout: float, limit_bytes: int, document_transfer_seconds: float
) -> float:
    """Total body-read deadline: documents get a longer budget than API bodies.

    The per-operation socket ``timeout`` bounds one connect or receive, not a
    whole transfer, so a large legitimate PDF/HTML download (full-document body
    limit) gets ``document_transfer_seconds`` while metadata bodies keep
    ``timeout``. Either way the deadline is hard (drip defence fails closed).
    """
    if limit_bytes >= HTTP_DOCUMENT_BODY_LIMIT:
        return started + max(float(timeout), float(document_transfer_seconds))
    return started + float(timeout)


def read_limited_body(
    response, *, limit_bytes: int, headers=None, deadline: float | None = None
) -> bytes:
    """Read at most ``limit_bytes + 1`` bytes, rejecting oversized responses.

    A trustworthy Content-Length is checked before reading. Streaming and
    chunked responses are consumed in bounded pieces and fail as soon as the
    first byte beyond the limit arrives. ``deadline`` is a ``time.monotonic()``
    instant bounding the whole read: socket timeouts only bound one operation,
    so a server that keeps trickling bytes would otherwise hold the worker.
    """
    limit_bytes = max(0, int(limit_bytes))
    if headers is None:
        headers = getattr(response, "headers", None)
    raw_length = _header(headers, "Content-Length")
    try:
        declared_bytes = int(str(raw_length).strip())
    except (TypeError, ValueError):
        declared_bytes = None
    if declared_bytes is not None and declared_bytes >= 0 and declared_bytes > limit_bytes:
        raise HTTPBodyLimitError(limit_bytes, declared_bytes=declared_bytes)

    read = getattr(response, "read", None)
    if not callable(read):
        raise TypeError("HTTP response has no readable body")

    if deadline is not None:
        # read1 returns after one socket receive, so the deadline is checked
        # between trickled packets instead of after a full chunk.
        # Resolved on the instance: urllib's HTTPError proxies the file API
        # per instance, so a class-level lookup would miss error bodies.
        read1 = getattr(response, "read1", None)
        if callable(read1):
            read = read1
    chunks: list[bytes] = []
    total = 0
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("HTTP response body exceeded the total read deadline")
        size = min(HTTP_READ_CHUNK_SIZE, limit_bytes - total + 1)
        chunk = read(size)
        if not chunk:
            break
        if not isinstance(chunk, bytes):
            chunk = bytes(chunk)
        total += len(chunk)
        if total > limit_bytes:
            raise HTTPBodyLimitError(limit_bytes, observed_bytes=total)
        chunks.append(chunk)
    # A connection closed before the declared length is a truncated transfer.
    # ``http.client`` raises IncompleteRead for a cut chunked body but returns
    # the short data for a cut Content-Length body, which would otherwise be
    # kept as the complete document.  Chunked framing overrides Content-Length.
    chunked = "chunked" in str(_header(headers, "Transfer-Encoding") or "").lower()
    if declared_bytes is not None and not chunked and total < declared_bytes:
        raise http.client.IncompleteRead(b"".join(chunks), declared_bytes - total)
    return b"".join(chunks)
