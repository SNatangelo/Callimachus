#!/usr/bin/env python3
# core/resolve/biblio_author_count_rules.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-count rules for bibliographic reconciliation.

Both rules read only evidence already bound to the selected record: the
refutation the adjudication recorded, or a closed cited byline compared name by
name with the complete Crossref byline of the declared DOI.
"""

from __future__ import annotations

from typing import Any

from .biblio_author_names import _author_name_equivalent
from .biblio_authors_status import _has_explicit_et_al_marker
from .biblio_bylines import _closed_bibtex_byline, _closed_text_byline
from .biblio_values import _normalize_identifier, _string_value


def _refuted_first_author(adjudication: object) -> tuple[str, str | None] | None:
    """The cited first author the adjudication refuted, when Parse yielded no authors.

    Returns ``(cited, observed)`` from the first ``author_mismatch`` refutation
    that carries a non-empty cited value, else None.
    """
    refutations = adjudication.get("refutations") if isinstance(adjudication, dict) else None
    for item in refutations if isinstance(refutations, list) else ():
        if not isinstance(item, dict) or item.get("kind") != "author_mismatch":
            continue
        cited = _string_value(item.get("cited_value"))
        if cited:
            return cited, _string_value(item.get("observed_value"))
    return None


def _ordered_unique_embedding(shorter: list, longer: list) -> bool:
    """Whether ``shorter`` is an ordered subsequence of ``longer`` and every extra name is foreign.

    Each name of ``shorter`` must be equivalent to exactly one name of
    ``longer``, in increasing position, and every other name of ``longer`` must
    be non-equivalent to every name of ``shorter``. A single undetermined
    comparison ends the proof. An empty ``shorter`` proves nothing.
    """
    if not shorter:
        return False
    matrix = [
        [_author_name_equivalent(left, right, allow_omitted_middle_initial=False) for right in longer]
        for left in shorter
    ]
    if any(value is None for row in matrix for value in row):
        return False
    positions = []
    for row in matrix:
        hits = [index for index, value in enumerate(row) if value is True]
        if len(hits) != 1:
            return False
        positions.append(hits[0])
    return positions == sorted(set(positions)) and len(positions) < len(longer)


def _closed_byline_author_count_mismatch(
    reference: dict[str, Any], resolution: dict[str, Any], receipt: dict[str, Any],
    selected_doi: str,
) -> bool:
    """Whether a closed cited byline adds or drops authors against the DOI's complete record."""
    from .bibliographic_adjudication import _anonymous_source_author, _source_doi_consistent
    from .providers.pmlr import AUTHOR_PLACEHOLDER

    source = _closed_bibtex_byline(reference) or _closed_text_byline(reference)
    projection = receipt["author_projection"]
    records = projection["records"]
    if (
        source is None
        or receipt["provider"] != "crossref" or resolution.get("via") != "crossref"
        or projection["source_field"] != "author"
        or receipt["record_identity"] != {"scheme": "doi", "value": selected_doi}
        or source[1] != selected_doi
        or _normalize_identifier("doi", reference.get("doi")) != selected_doi
        or _source_doi_consistent(reference) is not True
        or projection["source_item_count"] != len(records)
        or not projection["projection_lossless"] or not projection["order_preserved"]
        or _has_explicit_et_al_marker(source[0]) or _has_explicit_et_al_marker(records)
        or any(_anonymous_source_author(name) for name in source[0])
        or not all(
            isinstance(record, dict) and record.get("given") and record.get("family")
            and not record.get("literal")
            and not AUTHOR_PLACEHOLDER.search(record.get("name") or "")
            and not _anonymous_source_author(record.get("name") or "")
            for record in records
        )
        or len(records) < 2
        or len(source[0]) >= len(records)
    ):
        return False
    # Only the cited byline that omits authors is accused. A cited byline that
    # lists authors the record lacks may be read against a partial Crossref
    # deposit (or a misread trailing token), and carries no corroboration here,
    # so it stays an unverified count difference.
    return _ordered_unique_embedding(source[0], records)
