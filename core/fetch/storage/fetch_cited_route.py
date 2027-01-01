#!/usr/bin/env python3
# core/fetch/storage/fetch_cited_route.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Cited-route and corroboration checks for fetch storage."""

from __future__ import annotations

import urllib.parse

try:
    from core.resolve import sources as _sources
except ImportError:
    import sources as _sources

from core.fetch.extraction.fetch_html import wayback_original_url
from core.fetch.storage.fetch_ids import _resolve_has_hard_identity_conflict
from core.resolve.providers import cited_page
from core.shared.url_text import is_readable_url, parse_url, split_url


def corroborated(sig: str | None, score: float) -> bool:
    return sig in ("doi", "pmid") or score >= _sources.CORROBORATE_THRESHOLD


def is_doi_url(url: str | None) -> bool:
    if not url:
        return False
    host = (parse_url(url).netloc or "").lower()
    return host in {"doi.org", "dx.doi.org"}


def is_explicit_cited_url(ref: dict, method: str) -> bool:
    url = ref.get("url")
    return method == "reference_url" and bool(url) and not is_doi_url(url)


def _canonical_cited_route(url: str | None) -> tuple[str, str, str, str] | None:
    """Normalize a URL route without turning a redirect into a host match."""
    if not is_readable_url(url):
        return None
    parsed = urllib.parse.urlsplit(str(url or ""))
    if not parsed.scheme or not parsed.hostname:
        return None
    host = parsed.hostname.lower().rstrip(".")
    port = parsed.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = urllib.parse.unquote(parsed.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query = urllib.parse.urlencode(
        sorted(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)), doseq=True
    )
    return parsed.scheme.lower(), netloc, path, query


def _explicit_cited_route_matches(ref: dict, source_ref: str) -> bool:
    """The web-citation exception is route-scoped, never merely host-scoped."""
    cited = _canonical_cited_route(ref.get("url"))
    final = _canonical_cited_route(source_ref)
    if not cited or not final or cited[1:] != final[1:]:
        return False
    return cited[0] == final[0] or (cited[0] == "http" and final[0] == "https")


def _same_origin(left_url: str, right_url: str) -> bool:
    try:
        left = urllib.parse.urlsplit(left_url)
        right = urllib.parse.urlsplit(right_url)
        left_port = left.port or (443 if left.scheme.lower() == "https" else 80)
        right_port = right.port or (443 if right.scheme.lower() == "https" else 80)
    except (TypeError, ValueError):
        return False
    return bool(
        left.scheme
        and left.hostname
        and right.scheme
        and right.hostname
        and left.scheme.lower() in {"http", "https"}
        and left.scheme.lower() == right.scheme.lower()
        and left.hostname.lower().rstrip(".") == right.hostname.lower().rstrip(".")
        and left_port == right_port
    )


def _cited_landing_pdf_identity(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    source_ref: str,
    method: str,
    citation_probe: dict,
) -> bool:
    """Bounded proof for a PDF anchor from the exact cited landing route."""
    context = candidate_context or {}
    citation_probe = citation_probe or {}
    parent = context.get("cited_landing_url")
    title_source = citation_probe.get("expected_title_source")
    return bool(
        method == "landing_link"
        and context.get("cited_landing_pdf") is True
        and isinstance(parent, str)
        and _explicit_cited_route_matches(ref, parent)
        and _same_origin(parent, source_ref)
        and not context.get("context_conflict")
        and not context.get("identity_conflict")
        and not resolve_result.get("context_conflict")
        and not resolve_result.get("identity_conflict")
        and not _resolve_has_hard_identity_conflict(resolve_result)
        and citation_probe.get("ok")
        and citation_probe.get("decision") == "confirmed"
        # A named cited author that is absent from the document is contrary
        # evidence, even when the cited landing page names the PDF directly.
        # ``None`` remains acceptable for institutional citations with no
        # author signal to check.
        and citation_probe.get("author_ok") is not False
        and title_source in {"citation", "citation_quoted", "citation_raw_entry"}
    )


def _last_path_segment(url: str | None) -> str:
    if not is_readable_url(url):
        return ""
    path = urllib.parse.unquote(urllib.parse.urlsplit(str(url or "")).path or "")
    return path.rstrip("/").rsplit("/", 1)[-1]


def _identity_preserving_redirect(
    ref: dict, source_ref: str, redirect_chain: list | None
) -> bool:
    """A literal route mismatch can still be trusted when the redirect chain proves
    a permanent move of the same resource, not merely a host match.

    All three must hold: every hop in the chain is a permanent redirect (301/308,
    never 302/303/307); the final URL does not land on the site root (a root landing
    is "we no longer have this", not a move); and the cited URL's last path segment
    survives unchanged onto the final URL. That last condition is what distinguishes
    a repository transfer (.../a/proj -> .../b/proj) from an unrelated redirect to a
    different resource on the same host (.../paper-x -> .../paper-y).

    The host is deliberately NOT required to match, so a domain migration is covered
    too. This is a wider trust surface than ``_explicit_cited_route_matches`` above,
    and the difference is intentional rather than an oversight: that function judges
    a URL on its own, where a host match proves nothing, while here the permanent
    redirect was issued BY the cited host, which is the only party entitled to say
    where its own resource moved. Abusing it already requires control of the cited
    host, and thus of what the manuscript pointed at in the first place.
    """
    if not redirect_chain:
        return False
    for hop in redirect_chain:
        status = hop[0] if isinstance(hop, (tuple, list)) else (
            hop.get("status") if isinstance(hop, dict) else None
        )
        if status not in (301, 308):
            return False
    final_path = urllib.parse.unquote(split_url(source_ref).path or "")
    if final_path in ("", "/"):
        return False
    cited_last = _last_path_segment(ref.get("url"))
    final_last = _last_path_segment(source_ref)
    if not cited_last or not final_last:
        return False
    return cited_last == final_last


def _page_read_by_resolve(resolve_result: dict | None) -> dict:
    """The attempt that confirmed the citation by opening its web address, or {}."""
    result = resolve_result or {}
    if result.get("via") != cited_page.NAME or result.get("status") != "resolved":
        return {}
    return next((
        attempt for attempt in reversed(result.get("attempts") or [])
        if isinstance(attempt, dict) and attempt.get("via") == cited_page.NAME
    ), {})


def _is_page_read_by_resolve(source_ref: str, resolve_result: dict | None) -> bool:
    """Resolve followed the same redirect and recognised the cited work on that page."""
    read = _page_read_by_resolve(resolve_result)
    if read.get("identity_basis") not in cited_page.IS_THE_WORK:
        return False
    opened = _canonical_cited_route(read.get("record_id"))
    return opened is not None and opened == _canonical_cited_route(source_ref)


def only_names_the_work(ref: dict, method: str, source_ref: str, resolve_result: dict | None) -> bool:
    """Whether this is the cited page, live or archived, that names the work without being it.

    Whatever the cited address opens is that page, wherever it redirects.
    """
    read = _page_read_by_resolve(resolve_result)
    if read.get("identity_basis") not in cited_page.ONLY_NAMES_THE_WORK:
        return False
    if is_explicit_cited_url(ref, method):
        return True
    route = _untracked_route(wayback_original_url(source_ref) or source_ref)
    return route is not None and any(
        naming is not None and naming[1:] == route[1:]
        for naming in map(_untracked_route, (ref.get("url"), read.get("record_id")))
    )


def _untracked_route(url: str | None) -> tuple[str, str, str, str] | None:
    """The route of an address without the parameters that only say where a visit came from."""
    route = _canonical_cited_route(url)
    if route is None:
        return None
    query = [(key, value) for key, value in urllib.parse.parse_qsl(route[3], keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"}]
    return *route[:3], urllib.parse.urlencode(query, doseq=True)


def _explicit_cited_route_ok(
    ref: dict, source_ref: str, redirect_chain: list | None = None, resolve_result: dict | None = None,
) -> bool:
    """Share the exact cited-route predicate with bounded Fetch recoveries."""
    return bool(
        _explicit_cited_route_matches(ref, source_ref)
        or _identity_preserving_redirect(ref, source_ref, redirect_chain)
        or _is_page_read_by_resolve(source_ref, resolve_result)
    )


_WEB_LIKE_SOURCE_TYPES = {
    "webpage",
    "website",
    "web",
    "blog",
    "news",
    "documentation",
}


def _source_type(ref: dict) -> str:
    return str(ref.get("source_type") or ref.get("source_kind") or "").strip().lower()


def explicit_cited_url_requires_identity(ref: dict, resolve_result: dict) -> bool:
    """Keep direct URL trust for true web citations, but not for scholarly works.

    Article-like references can cite a repository or landing URL that resolves to a
    different paper. In those cases the fetched text still needs the same identity
    corroboration and front-matter probe as provider-discovered candidates.
    When Resolve opened the page, what it read there settles the question.
    """
    basis = _page_read_by_resolve(resolve_result).get("identity_basis")
    if basis in cited_page.ONLY_NAMES_THE_WORK:
        return True
    if basis in cited_page.IS_THE_WORK:
        return False
    source_type = _source_type(ref)
    if source_type in _WEB_LIKE_SOURCE_TYPES:
        return False
    if ref.get("title") or resolve_result.get("matched_title"):
        return True
    return source_type in {
        "article",
        "conference",
        "paper",
        "preprint",
        "thesis",
        "chapter",
        "book",
    }
