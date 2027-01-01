# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Existence of an arXiv identifier through the exact ``id_list`` lookup."""

from __future__ import annotations

import http.client
import urllib.error
import urllib.parse
from xml.etree import ElementTree as ET

from core.shared.http_body_limits import HTTPBodyLimitError

from .identifiers import _arxiv_id_from_doi, _atom_id_matches

_ATOM = "{http://www.w3.org/2005/Atom}"
_OPENSEARCH_TOTAL = "{http://a9.com/-/spec/opensearch/1.1/}totalResults"


def _feed_state(arxiv_id: str, body: object) -> tuple[str, str]:
    """``(state, reason)`` of one id_list response body."""
    if not isinstance(body, (bytes, str)):
        return "unknown", "arXiv returned no readable body"
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return "unknown", "arXiv returned a body that is not an Atom feed"
    if root.tag != f"{_ATOM}feed":
        return "unknown", "arXiv returned a document that is not an Atom feed"
    entries = root.findall(f"{_ATOM}entry")
    if not entries:
        total = (root.findtext(_OPENSEARCH_TOTAL) or "").strip()
        if total.isdigit() and int(total) == 0:
            return "absent", "arXiv reports zero results for the exact id_list lookup"
        # An empty feed that does not state its own total may be a truncated or
        # degraded answer: absence is never inferred from a missing count.
        return "unknown", "arXiv returned an empty feed without opensearch:totalResults=0"
    if len(entries) != 1:
        return "unknown", "arXiv returned several records for one id"
    entry_id = (entries[0].findtext(f"{_ATOM}id") or "").strip()
    if _atom_id_matches(arxiv_id, entry_id):
        return "exists", "arXiv lists the requested id"
    return "unknown", "arXiv returned a record with another id"


def arxiv_id_existence_check(doi: object) -> dict | None:
    """Existence of a ``10.48550/arXiv.<id>`` DOI with its audit attempt, else None.

    DOI.org does not know an arXiv DOI until DataCite registers it, so arXiv is
    the existence authority for it. ``state`` is ``exists`` (an entry carrying
    the requested id), ``absent`` (a well-formed feed without entries that
    states ``opensearch:totalResults`` 0) or ``unknown`` (outage, 429, non-feed
    body, an error entry, another id, an empty feed without its total): never
    absence. ``attempt`` is the audit row of the one lookup made.
    """
    arxiv_id = _arxiv_id_from_doi(doi if isinstance(doi, str) else None)
    if not arxiv_id:
        return None
    from core.resolve import service as resolve_mod
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"id_list": arxiv_id})
    attempt: dict = {"via": "arxiv", "record_id": url, "identifiers": {"doi": str(doi)}}
    try:
        status, body = resolve_mod._get(url, accept="application/atom+xml")
    except (
        resolve_mod._http.ProviderCooldownDeferred,
        resolve_mod._http._host_limiter.HostCooldownExceeded,
    ):
        raise
    except (
        urllib.error.URLError, http.client.HTTPException, OSError, ValueError,
        HTTPBodyLimitError, resolve_mod._http._ProviderRecoveryProbeSpent,
    ) as exc:
        state, reason = "unknown", f"arXiv id lookup failed: {type(exc).__name__}"
        attempt["error_type"] = type(exc).__name__
        if isinstance(exc, urllib.error.HTTPError):
            attempt["http_status"] = int(exc.code)
    else:
        if type(status) is int:
            attempt["http_status"] = status
        if status != 200:
            state, reason = "unknown", f"arXiv id lookup answered HTTP {status}"
        else:
            state, reason = _feed_state(arxiv_id, body)
    attempt["status"] = {"exists": "resolved", "absent": "not_found"}.get(state, "unresolved")
    attempt["reason"] = f"arXiv id_list existence check: {state}; {reason}"
    if state == "exists":
        # An existence note, not a candidate record: it carries no metadata.
        attempt["enrichment_only"] = True
    return {"state": state, "attempt": attempt}


def arxiv_id_existence(doi: object) -> str | None:
    """``exists`` | ``absent`` | ``unknown`` for an arXiv DOI, else None."""
    check = arxiv_id_existence_check(doi)
    return None if check is None else check["state"]
