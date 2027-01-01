# core/resolve/providers/issue_dblp.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DBLP per-edition table-of-contents attestation for catalogued CS conferences.

An edition TOC is closed (``complete``) only when the freshly fetched record set
hashes to the pin held in the contract together with a pinned publisher index.
Anything else is an ``enumerated`` view that can confirm presence, never absence.
"""

from __future__ import annotations

from core.resolve import dblp_sparql
from core.resolve.dblp_edition import (
    classify, cited_surnames, cited_venue_scope, cited_venue_text, cited_year,
    edition_is_closed, search_words, surname_text, title_matches, title_read_reliably,
)
from core.shared.dblp_venue_contract import DBLP_VENUES


ISSUE_ATTESTATION = {
    "provider": "dblp_venue_edition",
    "rule_version": "dblp-edition-attestation/v1",
}
_ROLE_PREFIX = "dblp_sparql_"


def _scope(ref: dict):
    venue, year, title = cited_venue_text(ref), cited_year(ref), ref.get("title")
    if not venue or year is None or not isinstance(title, str) or not title.strip():
        return None
    return cited_venue_scope(venue, year)


def supports_issue_attestation(ref: dict) -> bool:
    return _scope(ref) is not None


def _member(work, venue_name: str, year: int) -> dict:
    return {
        "record_id": work.record_id,
        "title": work.title[:-1] if work.title.endswith(".") else work.title,
        "first_author": surname_text(work.authors[0]) or None if work.authors else None,
        "year": year, "journal": venue_name, "volume": None, "issue": None,
        "locator": None, "pmid": None, "pmcid": None, "doi": None,
        "url": work.doc_url or work.record_id,
    }


def attest_issue(ref: dict) -> dict:
    found = _scope(ref)
    if found is None:
        raise ValueError("citation does not designate a catalogued DBLP edition")
    edition, venue_scope = found
    venue, year = DBLP_VENUES[edition.venue], edition.year
    sources: list[dict] = []

    def fetch(role: str, result: dblp_sparql.SparqlResult) -> tuple:
        sources.append({"role": _ROLE_PREFIX + role, "url": result.url, "response_sha256": result.body_sha256})
        return dblp_sparql.group_works(result.rows)

    result, edition_rows, ordered = dblp_sparql.edition_works(venue.stream, year, edition.toc_pages)
    sources.append({"role": _ROLE_PREFIX + "edition", "url": result.url,
                    "response_sha256": result.body_sha256})
    if not ordered:
        raise ValueError("DBLP edition table of contents is empty")
    closed = edition_is_closed(edition, ordered)
    title = ref["title"]
    union, stream, hits, truncated = [], [], [], False
    if closed and not title_matches(title, ordered):
        union = edition_rows
        stream = fetch("stream_titles", dblp_sparql.stream_titles(venue.stream))
        words = search_words(title)
        if words:
            search = dblp_sparql.title_text_search(words)
            hits = fetch("title_search", search)
            truncated = len(search.rows) >= dblp_sparql.TEXT_SEARCH_LIMIT
        else:
            truncated = True
    target, order, observations = classify(
        title, year, cited_surnames(ref), ordered, union, stream, hits,
        closed=closed and not truncated and title_read_reliably(ref),
        variant_titles=edition.publisher_variant_titles,
    )
    observations.append({"key": "venue_scope", "value_type": "text",
                         "text_value": venue_scope, "integer_value": None})
    if target == "present":
        observations.append({"key": "target_authors", "value_type": "text",
                             "text_value": "; ".join(ordered[order].authors), "integer_value": None})
    if closed:
        sources.append({"role": "publisher_index_pinned", "url": edition.publisher_index_url,
                        "response_sha256": edition.publisher_index_sha256})
    return {
        "provider": ISSUE_ATTESTATION["provider"],
        "rule_version": ISSUE_ATTESTATION["rule_version"],
        "status": "complete" if closed else "enumerated",
        "reason": (
            f"DBLP {venue.name} {year} table of contents matches its pinned set "
            f"and is closed with {len(edition.publisher_variant_titles)} publisher variant titles"
            if closed else f"DBLP {venue.name} {year} table of contents enumerated without a pin"
        ),
        "scope": "issue",
        "target_status": target,
        "target_member_order": order,
        "cited_container": cited_venue_text(ref),
        "cited_volume": None,
        "cited_issue": None,
        "journal_title": venue.name,
        "completeness_basis": (
            f"dblp_toc_with_publisher_variants:{edition.member_count}+{len(edition.publisher_variant_titles)}"
            if closed else "dblp_toc_enumeration"
        ),
        "members": [_member(w, venue.name, year) for w in ordered],
        "sources": sources,
        "observations": observations,
    }
