# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""arXiv fetch candidate construction."""

from __future__ import annotations

import copy
import re
import urllib.error
import urllib.parse

from xml.etree import ElementTree as ET

from .atom_entries import _entry_authors, _first_author, _identity_title
from .constants import NAME, RESOLVE_NAME
from .identifiers import _arxiv_id_from_doi
from ...sources_arxiv import _explicit_arxiv_citation_revisions


class _CandidateItems(list):
    """Private carrier for one issued title-lookup observation.

    ``candidate_items`` remains a list API.  The registry consumes these
    attributes only while it builds the per-provider trace row.
    """

    def __init__(self, items=(), *, attempt: dict | None = None, error: dict | None = None):
        super().__init__(items)
        self._fetch_execution_attempts = [attempt] if attempt else []
        self._provider_error = error


def _cited_revision(ref: dict, arxiv_id: str) -> str:
    """"v2" when the citation names that one revision of the work, else nothing.

    The unversioned address serves the latest revision, which storage refuses for a
    citation of an earlier one.
    """
    versions = {
        version for cited_id, version in _explicit_arxiv_citation_revisions(ref)
        if cited_id == arxiv_id.lower()
    }
    return f"v{versions.pop()}" if len(versions) == 1 else ""


def _candidate_pair(
    arxiv_id: str, *, identity_context: dict | None = None, revision: str = "",
) -> list[dict]:
    context = identity_context or {
        "provider": RESOLVE_NAME,
        "identifiers": {"arxiv_id": arxiv_id},
        "canonical_host": True,
    }
    return [
        {
            "method": NAME,
            "url": f"https://arxiv.org/pdf/{arxiv_id}{revision}.pdf",
            "kind": "pdf",
            "content_version": "preprint",
            "identity_context": copy.deepcopy(context),
        },
        {
            "method": NAME,
            "url": f"https://arxiv.org/html/{arxiv_id}{revision}",
            "kind": "html",
            "content_version": "preprint",
            "official_arxiv_html": True,
            "identity_context": copy.deepcopy(context),
        },
    ]


def candidate_items(ref: dict, **kwargs) -> list[dict]:
    normalize_doi = kwargs.get("normalize_doi") or (lambda x: x)
    arxiv_id = _arxiv_id_from_doi(normalize_doi(ref.get("doi")))
    if arxiv_id:
        return _candidate_pair(arxiv_id, revision=_cited_revision(ref, arxiv_id))

    # Stage 2 is reached only after the version-of-record candidates failed.
    # Search once and accept only an exact identity-title match, corroborated by
    # author/year whenever arXiv and the citation both expose those fields.
    get_fn = kwargs.get("get_fn")
    title = str(ref.get("title") or "").strip()
    if not callable(get_fn) or len(_identity_title(title).split()) < 4:
        return []
    # Strip characters that would break the arXiv ``ti:"..."`` query. Kept out of
    # the f-string expression for readability; a backslash there was a
    # SyntaxError before Python 3.12.
    # arXiv's title index does not reliably retrieve the concatenated spelling
    # ``selfattention`` used by some bibliographies.  Query the indexed spelling;
    # the separate exact identity normalizer below still admits only that one
    # documented typography variant.
    query_title = re.sub(
        r"\bself[\s-]*attention\b", "self-attention", title[:300],
        flags=re.IGNORECASE,
    )
    cleaned_title = re.sub(r'[{}"\']', "", query_title)
    query_url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({
        "search_query": f'ti:"{cleaned_title}"',
        "max_results": "5",
        "sortBy": "relevance",
    })
    def _result(
        items=(),
        *,
        outcome: str,
        status: int | None = None,
        reason: str | None = None,
        error_type: str | None = None,
        retryable: bool | None = None,
    ) -> _CandidateItems:
        attempt = {
            "method": NAME,
            "url": query_url,
            "kind": "api",
            "stage": "candidate_generation",
            "outcome": outcome,
            "status": status,
            # The provider transport exposes only ``(status, body)``.  Preserve
            # the required response-state keys without inventing redirect or
            # response-header observations.
            "final_url": None,
            "content_type": None,
        }
        if reason:
            attempt["reason"] = reason
        error = None
        if error_type:
            error = {
                "status": "error",
                "error_type": error_type,
                "error_reason": reason,
                "retryable": retryable,
                "http_status": status,
            }
        return _CandidateItems(items, attempt=attempt, error=error)

    try:
        status, body = get_fn(query_url, profile="api", timeout=30)
    except urllib.error.HTTPError as exc:
        return _result(
            outcome="unavailable", status=exc.code, reason=f"HTTP {exc.code}",
            error_type="rate_limit" if exc.code == 429 else "http_error",
            retryable=exc.code == 429 or 500 <= exc.code <= 599,
        )
    except Exception as exc:
        return _result(
            outcome="unavailable", reason=f"network: {type(exc).__name__}",
            error_type="network", retryable=True,
        )
    if not isinstance(status, int) or status < 200 or status >= 300:
        rate_limited = status == 429
        return _result(
            outcome="unavailable", status=status if isinstance(status, int) else None,
            reason=f"HTTP {status}" if isinstance(status, int) else "invalid HTTP status",
            error_type="rate_limit" if rate_limited else "http_error",
            retryable=rate_limited or (isinstance(status, int) and 500 <= status <= 599),
        )
    try:
        root = ET.fromstring(body)
    except (ET.ParseError, TypeError) as exc:
        return _result(
            outcome="error", status=status, reason=f"malformed Atom: {type(exc).__name__}",
            error_type="provider_error", retryable=False,
        )
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    cited_author = _first_author(ref)
    try:
        cited_year = int(ref.get("year")) if ref.get("year") is not None else None
    except (TypeError, ValueError):
        cited_year = None
    for entry in root.findall("atom:entry", ns):
        matched_title = re.sub(
            r"\s+", " ",
            (entry.findtext("atom:title", default="", namespaces=ns) or "").strip(),
        )
        if _identity_title(title) != _identity_title(matched_title):
            continue
        authors = _entry_authors(entry, ns)
        surnames = {
            re.sub(r"[^a-z]", "", name.casefold().split()[-1])
            for name in authors if name.split()
        }
        if cited_author and surnames and cited_author not in surnames:
            continue
        published = entry.findtext("atom:published", default="", namespaces=ns) or ""
        try:
            matched_year = int(published[:4])
        except ValueError:
            matched_year = None
        if cited_year is not None and matched_year is not None and abs(cited_year - matched_year) > 2:
            continue
        entry_id = entry.findtext("atom:id", default="", namespaces=ns) or ""
        match = re.search(r"arxiv\.org/abs/([^v/?#]+)(?:v\d+)?", entry_id, re.IGNORECASE)
        if not match:
            continue
        arxiv_id = match.group(1)
        context = {
                "provider": RESOLVE_NAME,
                "title": matched_title,
                "authors": authors,
                "year": matched_year,
                "identifiers": {"arxiv_id": arxiv_id},
                "canonical_host": True,
                "source_confidence": 0.95,
        }
        items = _candidate_pair(
            arxiv_id, identity_context=context, revision=_cited_revision(ref, arxiv_id))
        for item in items:
            item["discovery_reason"] = "lazy exact arXiv title/author/year fallback"
        return _result(items, outcome="success", status=status)
    return _result(outcome="no_match", status=status)
