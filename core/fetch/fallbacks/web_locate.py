# core/fetch/fallbacks/web_locate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Locate a copy of the cited document through a keyed web search.

This fallback belongs to the ``standard_web`` regime only: the Fetch phase
attaches a ``WebLocator`` to its run context for that regime, and nothing else
does. It asks the user's SearXNG server, if any, then Tavily or Mojeek, and
proposes a few URLs.
It proves nothing about them: the store admits or caps a located document from
the document's own text (``core.fetch.storage.fetch_web_locate_identity``).
"""

from __future__ import annotations

import re
import threading
import urllib.parse
from dataclasses import dataclass, field

from core.resolve import sources as _sources
from core.search.keyed import KeyedSearch

METHOD = "websearch_locate"
STAGE = "web_locate"
# Attempt rows need a URL; a search that was not sent, or found nothing, has none.
SEARCH_URN = "urn:callimachus:web-search"
MAX_CANDIDATES = 3
_MAX_RESULTS = 6
_MAX_TITLE_CHARS = 300


@dataclass(frozen=True)
class Located:
    """One search outcome: ``answered`` or ``not_performed``, and why."""

    outcome: str
    reason: str
    reason_code: str
    urls: tuple[str, ...] = ()
    # Keys this search found refused, as (backend, HTTP status).
    rejected_keys: tuple[tuple[str, int], ...] = field(default=())


def query_for(ref: dict) -> str | None:
    """Title, first author and year of the citation; None without a title."""
    title = re.sub(r"\s+", " ", str(ref.get("title") or "")).strip()
    if not title:
        return None
    if len(title) > _MAX_TITLE_CHARS:
        title = title[:_MAX_TITLE_CHARS].rsplit(" ", 1)[0]
    author = str(ref.get("ay_surname") or ref.get("first_author") or "").strip()
    return " ".join(part for part in (title, author, str(ref.get("year") or "").strip()) if part)


class WebLocator:
    """The web search of one Fetch phase, shared by its reference workers."""

    def __init__(self, run_dir: str | None):
        self._keyed = KeyedSearch(run_dir)
        self._lock = threading.Lock()
        self._decided: dict[str, Located] = {}

    def locate(self, ref: dict) -> Located:
        """Search once per reference; a retry in this phase reuses the answer."""
        ref_id = str(ref.get("id") or "")
        with self._lock:
            decided = self._decided.get(ref_id)
        if decided is not None:
            return Located(decided.outcome, decided.reason, decided.reason_code, decided.urls)
        located = self._search(ref)
        with self._lock:
            self._decided[ref_id] = located
        return located

    def _search(self, ref: dict) -> Located:
        query = query_for(ref)
        if query is None:
            return Located("not_performed", "web search not performed: the reference has no title",
                           "web_search_no_title")
        backends = self._keyed.backends()
        if not backends:
            return self._no_usable_key()
        results, fresh = self._keyed.search(query, max_results=_MAX_RESULTS, backends=backends)
        if results is None:
            if not self._keyed.backends():
                missing = self._no_usable_key()
                return Located(missing.outcome, missing.reason, missing.reason_code,
                               rejected_keys=fresh)
            return Located("not_performed", "web search not performed: the search service did not answer",
                           "web_search_unavailable", rejected_keys=fresh)
        urls = tuple(dict.fromkeys(
            str(row["url"]) for row in results if _is_web_url(row.get("url"))
        ))
        if not urls:
            return Located("answered", "the web search returned no page for this reference",
                           "web_search_no_result", rejected_keys=fresh)
        return Located("answered", "the web search returned pages", "web_search_answered",
                       urls, fresh)

    def _no_usable_key(self) -> Located:
        refused = self._keyed.refused_keys()
        reason = (
            f"web search not performed: key refused by {refused}" if refused
            else "web search not performed: no Tavily or Mojeek key is configured"
        )
        return Located("not_performed", reason, "web_search_key_unavailable")


def _is_web_url(url: object) -> bool:
    try:
        parsed = urllib.parse.urlsplit(str(url or ""))
        return parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


def candidate_specs(urls, *, kind_from_url) -> list[dict]:
    """One Fetch candidate per located URL."""
    specs = []
    for url in urls:
        version = _sources.content_version_for(url)
        specs.append({
            "method": METHOD,
            "fallback_stage": STAGE,
            "url": url,
            "kind": kind_from_url(url),
            "discovery_reason": "found by web search for the cited title, author and year",
            # A search result does not say which version it is; only a preprint
            # host is recognised.
            "content_version": (
                version if version in _sources.NON_RECORD_VERSIONS else _sources.UNKNOWN_VERSION
            ),
        })
    return specs
