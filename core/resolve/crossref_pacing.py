# core/resolve/crossref_pacing.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""One Crossref request at a time, and at most one search per second.

Crossref answers searches (lists of works or journals) at one per second and
one at a time, single records faster.  Sending searches at the pace of single
records earns HTTP 429, and the cooldown that follows leaves every later
citation of the document without its Crossref check.

Within one Resolve phase a search Crossref has answered is not sent again: the
fallback archives, and the recheck of an unfinished citation, put the same
questions to Crossref a second time and read the reply it already gave.
"""
from __future__ import annotations

import contextlib
import re
import sys
import threading
import time
import urllib.parse

_SEARCH_INTERVAL_SECONDS = 1.05
_request_lock = threading.Lock()
_next_search_at = 0.0

# Past this size answers are no longer kept, and their searches are sent again.
_MAX_KEPT_BYTES = 128 * 1024 * 1024
_kept_lock = threading.Lock()
_kept_answers: dict[str, str] | None = None
_kept_bytes = 0
_open_phases = 0


@contextlib.contextmanager
def answered_searches_kept():
    """Keep the answers for one Resolve phase; a later run asks Crossref afresh."""
    global _kept_answers, _kept_bytes, _open_phases
    with _kept_lock:
        _open_phases += 1
        if _kept_answers is None:
            _kept_answers, _kept_bytes = {}, 0
    try:
        yield
    finally:
        with _kept_lock:
            _open_phases -= 1
            if not _open_phases:  # Overlapping phases share the answers.
                _kept_answers = None


def kept_answer(url: str) -> str | None:
    with _kept_lock:
        return (_kept_answers or {}).get(url)


def keep_answer(url: str, body: str) -> None:
    """Keep a reply the caller has read in full: a damaged one must be asked again."""
    global _kept_bytes
    size = sys.getsizeof(body)
    with _kept_lock:
        if _kept_answers is None or url in _kept_answers or _kept_bytes + size > _MAX_KEPT_BYTES:
            return
        _kept_answers[url] = body
        _kept_bytes += size


def is_crossref_search(url: str) -> bool:
    parts = urllib.parse.urlsplit(str(url))
    return parts.hostname == "api.crossref.org" and re.fullmatch(
        r"(?:/v1)?/(?:works|journals|journals/[^/]+/works)/?", parts.path) is not None


@contextlib.contextmanager
def crossref_turn(url: str):
    """Hold the only Crossref slot; a search also waits for its second to pass."""
    global _next_search_at
    if urllib.parse.urlsplit(str(url)).hostname != "api.crossref.org":
        yield
        return
    with _request_lock:
        search = is_crossref_search(url)
        if search:
            wait = _next_search_at - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _next_search_at = time.monotonic() + _SEARCH_INTERVAL_SECONDS
        yield
