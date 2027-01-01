#!/usr/bin/env python3
# core/fetch/orchestration/archive_circuit.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-Fetch-run Archive.org admission circuit for fallback I/O."""

from __future__ import annotations

import time
import urllib.parse

from core.fetch import hosts as _fetch_hosts
from core.fetch.transport.http import FetchAdmissionDeferred
from core.shared.url_text import split_url


def _archive_circuit_deferred(url: str) -> FetchAdmissionDeferred:
    exc = FetchAdmissionDeferred("archive.org", 0)
    exc.reason_code = "archive_circuit_open"
    exc.url = url
    return exc


def _archive_circuit_fetch_url(fetch_context, fetch_url):
    """Apply the per-Fetch-run Archive.org admission circuit to fallback I/O."""
    if fetch_context is None:
        return fetch_url

    def guarded_fetch_url(url, **kwargs):
        host = (split_url(url).hostname or "").casefold()
        # The shared limiter normalizes only ``www.`` aliases.  In particular,
        # web.archive.org is a distinct host with its own cooldown authority.
        if host == "archive.org" and fetch_context.archive_circuit_is_open():
            raise _archive_circuit_deferred(url)
        response = fetch_url(url, **kwargs)
        if host == "archive.org" and isinstance(response, dict) and response.get("status") == 429:
            fetch_context.record_archive_http_429(host)
            cooled_host, until = _fetch_hosts.answered_429_cooldown(url, response)
            exc = FetchAdmissionDeferred(cooled_host, max(0.0, until - time.monotonic()))
            exc.reason_code = "rate_limit_response"
            exc.http_status = 429
            exc.url = url
            raise exc
        return response

    return guarded_fetch_url
