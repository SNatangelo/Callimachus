#!/usr/bin/env python3
# core/fetch/storage/fetch_official_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Official-document identity probes for fetch storage."""

from __future__ import annotations

import re
import urllib.parse

try:
    from core.resolve import sources as _sources
except ImportError:
    import sources as _sources

from core.fetch.storage.fetch_cited_route import _canonical_cited_route
from core.fetch.storage.fetch_ids import _resolve_has_hard_identity_conflict


def _cited_first_author(ref: dict) -> str | None:
    """Extract a normalized first-author/institution token from the citation."""
    surname = _sources._first_author_surname(ref)
    if surname:
        tokens = re.findall(r"[a-z0-9]+", str(surname).casefold())
        return tokens[-1] if tokens else None
    raw = str(ref.get("raw_entry") or "")
    title = str(ref.get("title") or "")
    if title:
        match = re.search(re.escape(title), raw, flags=re.IGNORECASE)
        if match:
            raw = raw[:match.start()]
    first = re.split(r",|\s+(?:and|&)\s+", raw, maxsplit=1)[0]
    tokens = re.findall(r"[a-z0-9]+", first.casefold())
    return tokens[-1] if tokens else None


def _exact_official_curated_document_identity(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    source_ref: str,
    text: str,
) -> bool:
    """Confirm the one explicitly opted-in official curated document route.

    This is intentionally not a general official-host exception.  A catalogue
    entry must opt in and its exact route, bibliographic metadata, official host,
    and front matter must all agree before a layout-split identity result can be
    repaired.
    """
    context = candidate_context or {}
    if (
        context.get("provider") != "curated_copies"
        or context.get("official") is not True
        or context.get("canonical_host") is not True
        or context.get("official_document_relation")
        != "official_curated_exact_layout_split_document"
        or context.get("context_conflict")
        or context.get("identity_conflict")
        or resolve_result.get("context_conflict")
        or _resolve_has_hard_identity_conflict(resolve_result)
    ):
        return False

    canonical_url = str(context.get("canonical_url") or "")
    canonical_route = _canonical_cited_route(canonical_url)
    source_route = _canonical_cited_route(source_ref)
    if not canonical_route or canonical_route != source_route:
        return False
    try:
        from core.resolve.providers import curated_copies
        catalogue_record = curated_copies.official_layout_split_catalogue_record(
            canonical_url
        )
    except ImportError:
        return False
    if catalogue_record is None:
        return False

    cited_title = curated_copies._norm(ref.get("title"))
    catalogue_title = curated_copies._norm(catalogue_record["title"])
    if (
        not cited_title
        or cited_title != catalogue_title
        or curated_copies._norm(context.get("title")) != catalogue_title
    ):
        return False
    try:
        cited_year = int(ref.get("year"))
        catalogue_year = int(context.get("year"))
    except (TypeError, ValueError):
        return False
    if cited_year != catalogue_record["year"] or catalogue_year != catalogue_record["year"]:
        return False
    catalogue_author_tokens = re.findall(
        r"[a-z0-9]+", str(context.get("first_author") or "").casefold()
    )
    catalogue_author = catalogue_record["first_author"]
    context_author = catalogue_author_tokens[-1] if catalogue_author_tokens else None
    if _cited_first_author(ref) != catalogue_author or context_author != catalogue_author:
        return False

    # Short edition labels (for example ``v3``) are often present in the
    # citation and versioned filename but omitted from the cover title.  Verify
    # them against the exact canonical route, then corroborate the substantive
    # title words in the document front matter.
    edition_tokens = set(re.findall(r"\bv\d+\b", catalogue_title))
    route_tokens = set(re.findall(
        r"[a-z0-9]+",
        urllib.parse.unquote(canonical_route[2]).casefold(),
    ))
    if edition_tokens and not edition_tokens.issubset(route_tokens):
        return False
    expected_tokens = _sources._tokens(catalogue_title)
    if len(expected_tokens) < 3:
        return False
    head = (text or "")[:_sources.DOCUMENT_IDENTITY_HEAD_CHARS]
    front_matter = re.split(r"\babstract\b", head, maxsplit=1, flags=re.IGNORECASE)[0]
    front_tokens = set(re.findall(r"[a-z0-9]+", _sources._norm(front_matter)))
    if len(expected_tokens & front_tokens) / len(expected_tokens) < 0.9:
        return False
    front = _sources._norm(front_matter)
    signals = list(catalogue_record.get("institutional_signals") or ()) + [
        catalogue_record["first_author"]
    ]
    return any(
        (signal_text := _sources._norm(signal)) and signal_text in front
        for signal in signals
    )


def _official_proceedings_document_identity(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    source_ref: str,
    text: str,
) -> bool:
    """Confirm a catalogued TAC or NeurIPS landing-page-to-PDF relation."""
    context = candidate_context or {}
    provider = context.get("provider")
    official_hosts = {
        "tac_search": "tac.nist.gov",
        "neurips_search": "proceedings.neurips.cc",
    }
    if (
        provider not in official_hosts
        or context.get("official") is not True
        or context.get("official_document_relation")
        != "official_landing_page_links_exact_document"
        or context.get("canonical_host") is not True
        or context.get("context_conflict")
        or context.get("identity_conflict")
        or _resolve_has_hard_identity_conflict(resolve_result)
    ):
        return False
    landing_route = _canonical_cited_route(context.get("landing_page_url"))
    document_route = _canonical_cited_route(context.get("canonical_url"))
    source_route = _canonical_cited_route(source_ref)
    if (
        not landing_route
        or not document_route
        or document_route != source_route
        or landing_route == document_route
        or document_route[1].split(":", 1)[0] != official_hosts[provider]
        or landing_route[1].split(":", 1)[0] != official_hosts[provider]
    ):
        return False
    citation_title = _sources._norm(ref.get("title"))
    catalogue_title = _sources._norm(context.get("title"))
    if not citation_title or not catalogue_title:
        return False
    if citation_title != catalogue_title:
        if not (
            provider == "neurips_search"
            and _neurips_exact_title_prefix_with_proceedings_tail(
                citation_title, catalogue_title,
            )
        ):
            return False
    try:
        if int(ref.get("year")) != int(context.get("year")):
            return False
    except (TypeError, ValueError):
        return False
    if not _official_route_first_author_matches(ref, context.get("first_author")):
        return False
    expected_tokens = _sources._tokens(
        _sources._norm(context.get("expected_document_title"))
    )
    if len(expected_tokens) < 3:
        return False
    # Multi-column proceedings PDFs can be extracted with the abstract before
    # the title/author block even though all three belong to the first page.
    # The route, catalogue record, year, and author checks above remain
    # mandatory, so inspect the bounded document head instead of truncating at
    # the first extracted ``Abstract`` token.
    document_head = _sources._norm(
        (text or "")[:_sources.DOCUMENT_IDENTITY_HEAD_CHARS]
    )
    if (
        len(expected_tokens & _sources._tokens(document_head))
        / len(expected_tokens)
        < 0.9
    ):
        return False
    author = _sources._norm(context.get("first_author"))
    return bool(author and author in document_head)


def _neurips_exact_title_prefix_with_proceedings_tail(
    citation_title: str, catalogue_title: str,
) -> bool:
    """Allow only an exact title followed by the known proceedings tail."""
    official = re.findall(r"[a-z0-9]+", catalogue_title)
    cited = re.findall(r"[a-z0-9]+", citation_title)
    if cited[:len(official)] != official:
        return False
    tail = cited[len(official):]
    proceedings = ["in", "advances", "in", "neural", "information", "processing", "systems"]
    if tail[:len(proceedings)] != proceedings:
        return False
    return all(token == "pages" or token.isdigit() for token in tail[len(proceedings):])


def _official_route_first_author_matches(ref: dict, expected_author: object) -> bool:
    """Match a catalogue surname without mistaking a citation initial for it."""
    expected = _sources._norm(expected_author)
    if not expected:
        return False
    if _cited_first_author(ref) == expected:
        return True
    raw = str(ref.get("raw_entry") or "")
    title = str(ref.get("title") or "")
    if title:
        match = re.search(re.escape(title), raw, flags=re.IGNORECASE)
        if match:
            raw = raw[:match.start()]
    return expected in _sources._norm(raw)


def _exact_openai_report_document_identity(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    source_ref: str,
    text: str,
) -> bool:
    """Confirm an explicitly catalogued OpenAI landing-page-to-PDF relation.

    This is intentionally scoped to catalogue entries that carry relation
    proof. An OpenAI hostname or provider label alone is never sufficient.
    """
    context = candidate_context or {}
    if (
        context.get("provider") != "openai_reports"
        or context.get("official") is not True
        or context.get("official_document_relation")
        != "official_landing_page_links_exact_document"
        or context.get("canonical_host") is not True
        or context.get("context_conflict")
        or context.get("identity_conflict")
        or _resolve_has_hard_identity_conflict(resolve_result)
    ):
        return False

    landing_route = _canonical_cited_route(context.get("landing_page_url"))
    document_route = _canonical_cited_route(context.get("canonical_url"))
    source_route = _canonical_cited_route(source_ref)
    if (
        not landing_route
        or not document_route
        or document_route != source_route
        or landing_route == document_route
    ):
        return False
    try:
        from core.resolve.providers import openai_reports
        official_hosts = openai_reports._OFFICIAL_HOSTS
    except ImportError:
        return False
    for route in (landing_route, document_route):
        host = route[1].split(":", 1)[0]
        if not any(host == item or host.endswith(f".{item}") for item in official_hosts):
            return False

    # The provider has already required this content-title key to identify one
    # and only one catalogue record. Recheck it here so persisted or supplied
    # context cannot weaken the authoritative relation.
    report = openai_reports._known_report(ref)
    citation_title_key = openai_reports.ordered_content_title_key(ref.get("title"))
    catalogue_title_key = openai_reports.ordered_content_title_key(context.get("title"))
    if (
        not report
        or not citation_title_key
        or citation_title_key != catalogue_title_key
        or not openai_reports.is_function_word_elision(ref.get("title"), report["title"])
        or _sources._norm(context.get("title")) != _sources._norm(report["title"])
        or context.get("year") != report["year"]
        or _sources._norm(context.get("first_author")) != report["first_author"]
        or context.get("canonical_url") != report["url"]
        or context.get("landing_page_url") != report.get("landing_page_url")
        or context.get("expected_document_title") != report.get("expected_document_title")
        or context.get("official_document_relation")
        != report.get("official_document_relation")
    ):
        return False
    try:
        if int(ref.get("year")) != int(context.get("year")):
            return False
    except (TypeError, ValueError):
        return False
    if (
        openai_reports._first_author(ref, report["title"])
        != _sources._norm(context.get("first_author"))
    ):
        return False

    expected_document_title = _sources._norm(context.get("expected_document_title"))
    expected_tokens = _sources._tokens(expected_document_title)
    if len(expected_tokens) < 3:
        return False
    head = (text or "")[:_sources.DOCUMENT_IDENTITY_HEAD_CHARS]
    front_matter = re.split(r"\babstract\b", head, maxsplit=1, flags=re.IGNORECASE)[0]
    front = _sources._norm(front_matter)
    front_tokens = _sources._tokens(front)
    if len(expected_tokens & front_tokens) / len(expected_tokens) < 0.9:
        return False
    author = _sources._norm(context.get("first_author"))
    return bool(author and author in front)
