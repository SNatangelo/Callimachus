#!/usr/bin/env python3
# core/resolve/biblio_compare.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Coordinate, year and per-field comparison for bibliographic reconciliation."""

from __future__ import annotations

from .matching.coordinates import (
    _cited_coordinate_comparisons, _coordinate_comparison_value, _same_pure_article_number,
)
from .sources import (_arxiv_identifier)
from typing import (Any)
import re
from .biblio_authors_status import _authors_status
from .biblio_context import (_identity_admitted, _title_status)
from .biblio_values import (_display, _normalize_identifier, _selected_identity_value, _selected_value, _string_value)
from .venue_series import DIFFERENT, names_same_series, series_relation
from .year_only_candidate import YEAR_ONLY_VALIDATED_VIA


def _coordinate_rows(reference: dict[str, Any], resolution: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    venue, _venue_source = _selected_value("venue", reference, resolution)
    page = resolution.get("matched_page")
    message = {
        "container-title": venue,
        "volume": resolution.get("matched_volume"),
        "issue": resolution.get("matched_issue"),
        "page": page,
        "article-number": resolution.get("matched_article_number"),
    }
    kinds = {
        "container": "venue",
        "volume": "volume",
        "issue": "issue",
        "article_page_range": "pages",
        "chapter_page_range": "pages",
        "article_locator": "pages",
        "elocator": "article_number",
        "article_number": "article_number",
    }
    rows: dict[str, list[dict[str, Any]]] = {field: [] for field in kinds.values()}
    for row in _cited_coordinate_comparisons(reference, message):
        field = kinds.get(row.get("kind"))
        if field is None:
            continue
        if (
            row.get("status") == "mismatch"
            and row.get("kind") in {"article_number", "article_locator"}
            and isinstance(row.get("cited_value"), str) and isinstance(row.get("matched_value"), str)
            and _same_pure_article_number(row["cited_value"], row["matched_value"])
        ):
            # A pure article number is the same number without its leading zeros
            # (Phys. Rev. Lett. 116, 061102 cited as 61102). The reconciliation row
            # only: identity decisions keep the exact lexical comparison.
            row = {**row, "status": "match"}
        rows[field].append(row)
    return rows


def _coordinate_status(rows: list[dict[str, Any]]) -> tuple[str, str] | None:
    if not rows:
        return None
    statuses = [row.get("status") for row in rows]
    if all(status == "match" for status in statuses):
        return "match", "coordinates_match"
    if all(status == "mismatch" for status in statuses):
        return "mismatch", "coordinates_mismatch"
    return "unverified", "coordinate_comparison_inconclusive"


def _year_number(value: object) -> str | None:
    text = _string_value(value)
    if text is None:
        return None
    match = re.fullmatch(r"\s*((?:18|19|20|21)\d{2})(?:[-/]\d{1,2}(?:[-/]\d{1,2})?)?\s*", text)
    return match.group(1) if match else None


def _year_refutation_matches(
    resolution: dict[str, Any], cited_year: str, observed_year: str,
) -> bool:
    if not _identity_admitted(resolution):
        return False
    profile = resolution.get("evidence_profile")
    adjudication = profile.get("bibliographic_adjudication") if isinstance(profile, dict) else None
    if not isinstance(adjudication, dict):
        return False
    if adjudication.get("identity_status") not in {"identified", "identified_with_errors"}:
        return False
    metadata_match = profile.get("metadata_match")
    if isinstance(metadata_match, dict) and metadata_match.get("year_mismatch_plausible") is True:
        return False
    publication_date = _year_number(resolution.get("publication_date"))
    if publication_date is not None and publication_date != observed_year:
        return False
    source = _string_value(resolution.get("via"))
    for row in adjudication.get("refutations") or ():
        if not isinstance(row, dict):
            continue
        if (
            row.get("kind") == "year_mismatch"
            and row.get("field") == "year"
            and _year_number(row.get("cited_value")) == cited_year
            and _year_number(row.get("observed_value")) == observed_year
            and row.get("source") == source
            and row.get("basis") == "locked candidate metadata contradicts the cited publication year"
        ):
            return True
    return False


def _year_status(cited: object, observed: object, resolution: dict[str, Any]) -> tuple[str, str]:
    cited_text, observed_text = _string_value(cited), _string_value(observed)
    cited_year, observed_year = _year_number(cited_text), _year_number(observed_text)
    if not cited_year or not observed_year:
        return "unverified", "year_value_unavailable"
    provider = _string_value(resolution.get("via"))
    if provider and provider.casefold().startswith("openreview"):
        return "unverified", "year_not_independent"
    publication_year = _year_number(resolution.get("publication_date"))
    if resolution.get("publication_date") is not None and publication_year != observed_year:
        return "unverified", "publication_date_conflict"
    if cited_year == observed_year:
        return "match", "year_match"
    if _year_refutation_matches(resolution, cited_year, observed_year):
        return "mismatch", "qualified_year_mismatch"
    if _year_difference_explained(resolution):
        if abs(int(cited_year) - int(observed_year)) == 1:
            return "mismatch", "year_one_year_apart"
        return "version_difference", "year_of_another_edition"
    return "unverified", "year_relation_unverified"


def _year_difference_explained(resolution: dict[str, Any]) -> bool:
    """Whether Resolve admitted the work knowing that only its year differs."""
    identifier = resolution.get("resolved_identifier")
    profile = resolution.get("evidence_profile")
    metadata_match = profile.get("metadata_match") if isinstance(profile, dict) else None
    year_only = isinstance(identifier, dict) and identifier.get("validated_via") == YEAR_ONLY_VALIDATED_VIA
    return (
        _identity_admitted(resolution)
        and (year_only or resolution.get("via") in {"openlibrary", "googlebooks", "cited_page", "web_fallback_search"})
        and isinstance(metadata_match, dict)
        and metadata_match.get("year_mismatch_plausible") is True
    )


def _compare_field(
    field: str,
    cited: object,
    observed: object,
    resolution: dict[str, Any],
    *,
    coordinate_rows: dict[str, list[dict[str, Any]]],
    bound_doi: bool,
    identity_admitted: bool,
    title_discrepancy: dict[str, Any] | None,
    raw_entry: str | None,
    entry_venues: tuple[str, ...],
    first_author_only: bool,
    work_coherent: bool,
    allow_omitted_middle_initial: bool,
    venue_alias_attested: bool = False,
) -> tuple[str, str]:
    cited_text = _display(cited, field)
    observed_text = _display(observed, field)
    if observed_text is None:
        return "unverified", "selected_metadata_field_missing"
    if field == "year":
        status, reason = _year_status(cited, observed, resolution)
    elif field == "title":
        status, reason = _title_status(
            cited_text or "", observed_text, bound_doi=bound_doi,
            discrepancy=title_discrepancy, raw_entry=raw_entry,
            entry_venues=entry_venues,
        )
    elif field == "authors":
        status, reason = _authors_status(
            cited, observed, first_author_only=first_author_only,
            allow_omitted_middle_initial=allow_omitted_middle_initial,
        )
    elif field in {"venue", "volume", "issue", "pages", "article_number"}:
        if field == "venue" and venue_alias_attested:
            left = _coordinate_comparison_value("container", cited_text or "")
            right = _coordinate_comparison_value("container", observed_text)
            status, reason = (
                ("match", "venue_attested_alias_match")
                if left and left == right
                else ("unverified", "venue_alias_unverified")
            )
        else:
            coordinate = _coordinate_status(coordinate_rows.get(field, []))
            if coordinate is not None:
                status, reason = coordinate
            elif field == "venue":
                left = _coordinate_comparison_value("container", cited_text or "")
                right = _coordinate_comparison_value("container", observed_text)
                if left and left == right:
                    status, reason = "match", "venue_exact_normalized_match"
                elif identity_admitted and work_coherent and names_same_series(cited_text, observed_text):
                    # "CVPR" against the registered full proceedings name.
                    status, reason = "match", "venue_registered_series_match"
                elif (
                    identity_admitted and work_coherent
                    and series_relation(cited_text, observed_text) == DIFFERENT
                ):
                    # Both venues name registered, distinct conference series.
                    status, reason = "unverified", "venue_registered_series_differs"
                else:
                    status, reason = "unverified", "venue_alias_unverified"
            else:
                kinds = {"volume": "volume", "issue": "issue", "pages": "article_page_range", "article_number": "article_number"}
                left = _coordinate_comparison_value(kinds[field], cited_text or "")
                right = _coordinate_comparison_value(kinds[field], observed_text)
                same_number = field == "article_number" and _same_pure_article_number(
                    cited_text or "", observed_text,
                )
                status, reason = (
                    ("match", "coordinate_exact_normalized_match") if left and (left == right or same_number)
                    else ("mismatch", "coordinate_mismatch") if left and right
                    else ("unverified", "coordinate_comparison_unavailable")
                )
    elif field in {"doi", "pmid", "arxiv", "isbn"}:
        left = _normalize_identifier(field, cited)
        right = _normalize_identifier(field, observed)
        if left is None or right is None:
            status, reason = "unverified", "identifier_not_comparable"
        elif left == right:
            status, reason = "match", "identifier_match"
        elif field == "arxiv":
            selected_arxiv, _source = _selected_identity_value("arxiv", resolution)
            cited_id = _arxiv_identifier(_normalize_identifier("arxiv", cited_text))
            observed_id = _arxiv_identifier(_normalize_identifier("arxiv", observed_text))
            identity_id = _arxiv_identifier(_normalize_identifier("arxiv", selected_arxiv))
            if (
                cited_id is not None and observed_id is not None
                and identity_id == observed_id
                and cited_id[0] == observed_id[0]
                and cited_id[1] is not None and observed_id[1] is not None
                and cited_id[1] != observed_id[1]
            ):
                status, reason = "version_difference", "explicit_arxiv_version_difference"
            elif cited_id is not None and observed_id is not None and cited_id[0] == observed_id[0]:
                status, reason = "unverified", "arxiv_version_relation_unverified"
            else:
                status, reason = "mismatch", "identifier_mismatch"
        elif field == "isbn" and len(left) != len(right):
            status, reason = "unverified", "isbn_format_relation_unverified"
        else:
            status, reason = "mismatch", "identifier_mismatch"
    else:
        return "not_assessed", "field_not_supported"
    if status == "mismatch" and not work_coherent:
        return "unverified", "selected_work_not_independently_confirmed"
    if not identity_admitted and status not in {"identity_conflict"}:
        return "unverified", "source_identity_not_confirmed"
    return status, reason
