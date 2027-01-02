#!/usr/bin/env python3
# core/resolve/biblio_context.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Selected-record context, provenance and title status for bibliographic reconciliation."""

from __future__ import annotations

from .evidence.title_language import (title_discrepancy_matches)
from .matching.coordinates import (_coordinate_comparison_value)
from .matching.title_disagreement import titles_disagree
from .matching.titles import (_title_key, _title_match_score, _title_pair_tokens, _titles_exactly_match)
from typing import (Any)
from .biblio_values import (_author_values, _cited_values, _display, _identity_parts, _normalize_identifier, _string_value, _venue_variant_fields)


def _attested_container_values_match(
    reference: dict[str, Any], receipt: dict[str, Any] | None,
) -> bool:
    if receipt is None:
        return False
    allowed = _venue_variant_fields(reference)
    variant_keys = {
        key
        for item in receipt["venue_variants"]
        if item["metadata_field"] in allowed
        if (key := _coordinate_comparison_value("container", item["value"]))
    }
    if not variant_keys:
        return False
    values = []
    cited_venue = _display(_cited_values(reference).get("venue"), "venue")
    if cited_venue:
        values.append(cited_venue)
    for coordinate in reference.get("cited_coordinates") or ():
        if not isinstance(coordinate, dict) or coordinate.get("kind") != "container":
            continue
        value = _string_value(coordinate.get("normalized_value"))
        if value:
            values.append(value)
    if not values:
        return False
    return all(
        (key := _coordinate_comparison_value("container", value)) is not None
        and key in variant_keys
        for value in values
    )


def _provenance(
    resolution: dict[str, Any],
    metadata_field: str | None,
    receipt: dict[str, Any] | None = None,
) -> dict[str, str | None]:
    scheme, value = _identity_parts(resolution)
    provider = _string_value(resolution.get("via"))
    if receipt is not None and metadata_field in {
        "matched_author_records", "matched_authors", "matched_venue",
        "matched_journal_abbrev", "matched_booktitle",
    }:
        provider = receipt["provider"]
        scheme = receipt["record_identity"]["scheme"]
        value = receipt["record_identity"]["value"]
        projection = receipt["author_projection"]
        if metadata_field == "matched_author_records":
            metadata_field = projection["source_field"]
        else:
            variant = next(
                (item for item in receipt["venue_variants"]
                 if item["metadata_field"] == metadata_field),
                None,
            )
            if variant is not None:
                metadata_field = variant["source_field"]
    return {
        "provider": provider,
        "record_scheme": scheme,
        "record_value": value,
        "metadata_field": metadata_field,
    }


def _receipt_origin_via(resolution: dict[str, Any]) -> str | None:
    via = _string_value(resolution.get("via"))
    if via is None:
        return None
    if via.casefold().startswith("fetch_repair:"):
        profile = resolution.get("evidence_profile")
        repair = profile.get("fetch_repair") if isinstance(profile, dict) else None
        via = repair.get("original_via") if isinstance(repair, dict) else None
    return via.casefold() if isinstance(via, str) else None


def _author_scope_reason(
    resolution: dict[str, Any],
    metadata_field: str | None,
    receipt: dict[str, Any] | None,
) -> str | None:
    if receipt is None:
        return (
            "author_projection_receipt_stale"
            if resolution.get("selected_metadata_receipt") is not None
            else "author_list_scope_unqualified"
        )
    projection = receipt["author_projection"]
    if not projection["source_array_present"]:
        return "author_list_scope_unqualified"
    if not projection["projection_lossless"]:
        return "author_projection_lossy"
    if not projection["order_preserved"]:
        return "author_projection_order_unpreserved"
    if projection["records"] != (resolution.get("matched_author_records") or []):
        return "author_projection_receipt_stale"
    if metadata_field != "matched_author_records":
        return "author_list_scope_unqualified"
    return None


def _field(
    cited: str | None,
    observed: str | None,
    status: str,
    reason: str,
    resolution: dict[str, Any],
    metadata_field: str | None,
    receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "cited": cited,
        "observed": observed,
        "status": status,
        "reason": reason,
        "provenance": _provenance(resolution, metadata_field, receipt),
    }


def _metadata_context(resolution: dict[str, Any]) -> bool:
    return bool(_author_values(resolution.get("matched_author_records")) or _author_values(
        resolution.get("matched_authors")
    ) or any(_string_value(resolution.get(key)) for key in (
        "matched_title", "matched_year", "matched_venue",
        "matched_journal_abbrev", "matched_booktitle", "matched_volume",
        "matched_issue", "matched_page", "matched_page_start",
        "matched_page_end", "matched_article_number", "publication_date",
    )))


def _eligible_context(resolution: dict[str, Any]) -> bool:
    identity_status = _selected_identity_status(resolution)
    admitted = identity_status in {"identified", "identified_with_errors"}
    resolved = resolution.get("status") == "resolved" and admitted
    recovered = (
        resolution.get("reference_status_tag") == "verified_with_identifier_error"
        and identity_status == "identified_with_errors"
    )
    return (resolved or recovered) and _metadata_context(resolution)


def _selected_identity_status(resolution: dict[str, Any]) -> str | None:
    profile = resolution.get("evidence_profile")
    if not isinstance(profile, dict):
        return None
    adjudication = profile.get("bibliographic_adjudication")
    if not isinstance(adjudication, dict):
        return None
    return _string_value(adjudication.get("identity_status"))


def _identity_admitted(resolution: dict[str, Any]) -> bool:
    return _selected_identity_status(resolution) in {"identified", "identified_with_errors"}


def _validated_title_discrepancy(
    reference: dict[str, Any], resolution: dict[str, Any],
) -> dict[str, Any] | None:
    value = resolution.get("title_discrepancy")
    if isinstance(value, dict) and title_discrepancy_matches(value, reference, resolution):
        return value
    return None


def _cited_title_registered_for_same_work(
    reference: dict[str, Any], resolution: dict[str, Any], cited: str | None,
) -> bool:
    """Whether another archive registers the selected work under the very title cited.

    PubMed names a German article by its English title; the Crossref title alone would
    make the entry's own DOI look like another work.
    """
    from .evidence.title_records import selected_title_aliases

    try:
        aliases = selected_title_aliases(reference, resolution)
    except (TypeError, ValueError):
        return False
    return any(_titles_exactly_match(cited or "", alias["title"]) for alias in aliases)


def _record_title_in_entry(
    record_title: str, raw_entry: str | None, venues: tuple[str, ...] = (),
) -> bool:
    """Whether the record title's tokens run contiguously, word for word, in the raw entry.

    Titles with fewer than two significant tokens never qualify: a one-word title
    occurs in too many unrelated citations to show the entry names the record's work.
    An occurrence as the cited venue does not count: a book cited as a chapter's
    container, or a journal named like the record, is another work.
    """
    if not raw_entry:
        return False
    title_tokens, _entry_tokens = _title_pair_tokens(record_title, raw_entry)
    if len(title_tokens) < 2:
        return False
    title_key, entry_key = _title_key(record_title), f" {_title_key(raw_entry)} "
    if not title_key:
        return False
    for venue in venues:
        venue_key = _title_key(venue)
        if venue_key:
            entry_key = entry_key.replace(f" {venue_key} ", " | ")
    return f" {title_key} " in entry_key


def _cited_part_of_declared_book(
    reference: dict[str, Any], resolution: dict[str, Any],
    receipt: dict[str, Any] | None, selected_doi: str | None,
) -> str | None:
    """Whether the entry cites a part of the book registered under its declared DOI.

    The stored resolution no longer carries the private Crossref title context
    that ``_declared_book_doi_of_cited_part`` reads, so the same context is
    rebuilt from the receipt-validated record of that DOI. Returns that
    function's verdict (``"corroborated"``, ``"uncorroborated"`` or None);
    the title row only needs to know it is not None, because neither verdict
    lets the chapter's title be compared with the book's registered title.
    """
    if (
        receipt is None or selected_doi is None
        or receipt["provider"] != "crossref"
        or resolution.get("via") not in {"crossref", "crossref+doi.org"}
        or receipt["record_identity"]["scheme"] != "doi"
        or _normalize_identifier("doi", receipt["record_identity"]["value"]) != selected_doi
    ):
        return None
    from .adjudication_doi import _declared_book_doi_of_cited_part

    return _declared_book_doi_of_cited_part(reference, {
        "work_type": resolution.get("work_type"),
        "via": resolution.get("via"),
        "matched_title": resolution.get("matched_title"),
        "_selected_crossref_title_context": {
            "provider": "crossref", "record_id": selected_doi,
            "scoring_message": {"author": receipt["author_projection"]["records"]},
        },
    })


def _declared_doi_title_disagrees(
    reference: dict[str, Any], resolution: dict[str, Any], selected_doi: str | None,
    cited: str | None, observed: str | None,
) -> bool:
    """Whether the record of the entry's own DOI carries a title of something else.

    Only a declared DOI is judged: a searched record was chosen by its title. A
    probable translation, a language detector failure or an attested alternative
    title that agrees leaves the comparison undecided.
    """
    from .evidence.title_language import build_title_discrepancy
    from .evidence.title_records import selected_title_aliases

    if (
        selected_doi is None or resolution.get("resolution_basis") != "doi"
        or _normalize_identifier("doi", reference.get("doi")) != selected_doi
    ):
        return False
    authors = resolution.get("matched_authors")
    context = [
        value for key in (
            "matched_venue", "matched_booktitle", "matched_journal_abbrev", "matched_publisher",
        ) if (value := _string_value(resolution.get(key)))
    ] + [name for name in (authors if isinstance(authors, list) else ()) if isinstance(name, str)]
    raw_entry = _string_value(reference.get("raw_entry"))
    try:
        aliases = [item["title"] for item in selected_title_aliases(reference, resolution)]
        if not all(
            titles_disagree(cited, title, raw_entry=raw_entry, record_context=context)
            for title in (observed, *aliases)
        ):
            return False
        # The detector builds evidence only for a flagged title; this one is now in doubt.
        language = build_title_discrepancy(reference, {**resolution, "title_flag": "warn"})
    except (RuntimeError, TypeError, ValueError):
        return False
    return language is not None and language["kind"] != "probable_translation"


def _title_status(
    cited: str,
    observed: str,
    *,
    bound_doi: bool,
    discrepancy: dict[str, Any] | None,
    raw_entry: str | None = None,
    entry_venues: tuple[str, ...] = (),
) -> tuple[str, str]:
    if _titles_exactly_match(cited, observed):
        return "match", "title_match"
    if discrepancy is not None:
        kind = discrepancy.get("kind")
        if kind == "probable_translation":
            return "unverified", "title_translation_possible"
        if kind == "language_undetermined":
            return "unverified", "title_language_undetermined"
        if kind == "same_language_discrepancy":
            return (
                ("identity_conflict", "bound_doi_title_conflict")
                if bound_doi else ("mismatch", "title_mismatch")
            )
    score = _title_match_score(cited, observed)
    if score == 0.0:
        if _record_title_in_entry(observed, raw_entry, entry_venues):
            # The parsed title field is unreliable here, but the record's title is
            # literally in the entry: do not call the identifier's work a different one.
            return "unverified", "title_comparison_inconclusive"
        return (
            ("identity_conflict", "bound_doi_title_conflict")
            if bound_doi else ("mismatch", "title_mismatch")
        )
    return "unverified", "title_comparison_inconclusive"
