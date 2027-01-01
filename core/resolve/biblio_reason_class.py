#!/usr/bin/env python3
# core/resolve/biblio_reason_class.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Classify a bibliographic field discrepancy as innocuous or substantive.

Pure, deterministic lookup over a closed ``(field, reason)`` table.  Only the
discrepancy statuses are classified; every other status, and every reason or
field absent from the table, yields ``None`` so that nothing is ever treated
as innocuous by default (fail closed).
"""

from __future__ import annotations

INNOCUOUS = "innocuous"
SUBSTANTIVE = "substantive"

CLASSIFIABLE_STATUSES = frozenset({"mismatch", "identity_conflict", "version_difference"})

_COORDINATE_FIELDS = ("volume", "issue", "pages", "article_number")
_COORDINATE_REASONS = ("coordinates_mismatch", "coordinate_mismatch")
_IDENTIFIER_FIELDS = ("doi", "pmid", "arxiv", "isbn")

_AUTHORS_SUBSTANTIVE = (
    "authors_mismatch",
    "authors_disjoint_on_declared_doi",
    "authors_internal_omission",
    "authors_internal_omission_pmlr_companion",
    # Value of core.resolve.biblio_values._CORROBORATED_AUTHOR_OMISSION.
    "authors_internal_omission_corroborated_edition",
)
_TITLE_SUBSTANTIVE = (
    "title_mismatch",
    "title_differs_in_confirmed_edition",
    "bound_doi_title_conflict",
)
_VENUE_SUBSTANTIVE = (
    *_COORDINATE_REASONS,
    "venue_dblp_other_edition",
    "venue_dblp_other_venue",
    "venue_dblp_corr_only",
)

_TABLE: dict[tuple[str, str], str] = {
    ("authors", "authors_order_mismatch"): INNOCUOUS,
    ("authors", "authors_terminal_omission_corroborated_edition"): INNOCUOUS,
    ("arxiv", "explicit_arxiv_version_difference"): INNOCUOUS,
    ("title", "title_registered_for_published_edition"): INNOCUOUS,
    ("venue", "venue_dblp_sibling_track"): INNOCUOUS,
    **{(field, reason): INNOCUOUS for field in _COORDINATE_FIELDS for reason in _COORDINATE_REASONS},
    **{("authors", reason): SUBSTANTIVE for reason in _AUTHORS_SUBSTANTIVE},
    **{("title", reason): SUBSTANTIVE for reason in _TITLE_SUBSTANTIVE},
    **{("venue", reason): SUBSTANTIVE for reason in _VENUE_SUBSTANTIVE},
    **{(field, "identifier_mismatch"): SUBSTANTIVE for field in _IDENTIFIER_FIELDS},
    ("year", "qualified_year_mismatch"): SUBSTANTIVE,
    ("year", "year_one_year_apart"): INNOCUOUS,
    ("year", "year_of_another_edition"): INNOCUOUS,
}

# Reasons deliberately left unclassified (always ``None``).
EXPLICITLY_UNCLASSIFIED = frozenset({
    "venue_dblp_confirmed",
    "authors_dblp_full_list_match",
    "year_dblp_edition_match",
    "venue_dblp_absent_from_complete_index",
})


def classified_reasons() -> frozenset[str]:
    """Return every reason that appears in the closed classification table."""
    return frozenset(reason for _field, reason in _TABLE)


def discrepancy_class(field: str, field_status: str, reason: str | None) -> str | None:
    """Return ``"innocuous"``, ``"substantive"`` or ``None`` for one field result."""
    if field_status not in CLASSIFIABLE_STATUSES or reason is None:
        return None
    return _TABLE.get((field, reason))
