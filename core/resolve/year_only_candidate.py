# core/resolve/year_only_candidate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Admission of a found work whose only definite difference is the publication year.

Discovery withholds every candidate of another year. With the complete title
and the first author identical, the registered record decides what the year
means: one year apart, another edition of a book, or a wrong year for the
article of the cited journal. Anything else stays unresolved.
"""

import re

try:
    from .book_catalog_confirmation import cited_book_imprint
    from .decision_promotion_doi import (
        _confirm_doi_registration,
        _crossref_doi_validation,
        _promoted_by_crossref,
        _record_crossref_validation,
        _withhold_crossref_relation,
    )
    from .decision_promotion_relock import _CONTINUE
    from .evidence.fulltext_links import _result_doi
    from .matching.titles import _titles_exactly_match
    from .providers._crossref.eligibility import _CROSSREF_WHOLE_BOOK_TYPES
except ImportError:  # direct execution
    from resolve.book_catalog_confirmation import cited_book_imprint
    from resolve.decision_promotion_doi import (
        _confirm_doi_registration,
        _crossref_doi_validation,
        _promoted_by_crossref,
        _record_crossref_validation,
        _withhold_crossref_relation,
    )
    from resolve.decision_promotion_relock import _CONTINUE
    from resolve.evidence.fulltext_links import _result_doi
    from resolve.matching.titles import _titles_exactly_match
    from resolve.providers._crossref.eligibility import _CROSSREF_WHOLE_BOOK_TYPES

YEAR_ONLY_VALIDATED_VIA = "crossref:year_only_difference"
_SEARCHES = {"crossref_metadata", "openalex_search", "semantic_scholar", "semantic_scholar_search", "europepmc"}
_DISTINCTIVE_TITLE_WORDS = 4
_LOCATORS = ("article_page_range", "article_locator", "article_number", "elocator")


def _coordinate_statuses(profile: dict) -> dict[str, str]:
    return {
        row["kind"]: row.get("status") for row in profile.get("coordinate_comparisons") or ()
        if isinstance(row, dict) and row.get("kind")
    }


def _same_title_and_author(ref: dict, record: dict) -> bool:
    title = ref.get("title")
    return (
        len(re.findall(r"\w+", str(title or ""))) >= _DISTINCTIVE_TITLE_WORDS
        and _titles_exactly_match(title, record.get("matched_title"))
        and (record.get("metadata_match") or {}).get("author_match") is True
    )


def _year_only_doi(ref: dict, attempts: list[dict]) -> str | None:
    """The DOI found under the cited title and author, in the closest other year."""
    distances: dict[str, int] = {}
    for attempt in attempts:
        profile = attempt.get("metadata_match")
        if (
            attempt.get("via") not in _SEARCHES or not isinstance(profile, dict)
            or not _same_title_and_author(ref, attempt)
        ):
            continue
        if profile.get("year_match") is True:
            return None
        doi, matched_year = _result_doi(attempt).casefold(), profile.get("matched_year")
        if doi and profile.get("year_match") is False and isinstance(matched_year, int):
            distances[doi] = abs(ref["year"] - matched_year)
    closest = [doi for doi, distance in distances.items() if distance == min(distances.values())]
    return closest[0] if len(closest) == 1 else None


def _year_reading(ref: dict, record: dict) -> str | None:
    """What the other year means under the registered record, or None."""
    profile = record.get("metadata_match") or {}
    matched_year = profile.get("matched_year")
    if (
        not _same_title_and_author(ref, record)
        or profile.get("year_match") is not False or not isinstance(matched_year, int)
    ):
        return None
    coordinates = _coordinate_statuses(profile)
    if coordinates.get("container") == "mismatch":
        return None
    one_year = abs(ref["year"] - matched_year) == 1
    if record.get("work_type") in _CROSSREF_WHOLE_BOOK_TYPES:
        if ref.get("source_kind") != "book_like" and not cited_book_imprint(ref):
            return None
        return "one_year_apart" if one_year else "other_edition"
    if record.get("work_type") != "journal-article" or ref.get("source_kind") != "article_like":
        return None
    if coordinates.get("volume") == "mismatch" and not any(
        coordinates.get(kind) == "match" for kind in _LOCATORS
    ):
        # A recurring title of the same author: possibly another instalment.
        return None
    if one_year:
        return "one_year_apart"
    return "wrong_year" if coordinates.get("container") == "match" else None


def admit_year_only_candidate(ref: dict, attempts: list[dict], resolve_mod) -> dict | None:
    """The found work with its year difference declared, or None to change nothing."""
    if (
        not isinstance(ref.get("year"), int)
        or any(str(ref.get(key) or "").strip() for key in ("doi", "pmid", "isbn", "arxiv_id"))
    ):
        return None
    doi = _year_only_doi(ref, attempts)
    if doi is None:
        return None
    found = {"status": "unverified", "via": "crossref_metadata"}
    outcome, _agency = _confirm_doi_registration(ref, found, attempts, resolve_mod, doi)
    if outcome is not _CONTINUE:
        return None
    record = _crossref_doi_validation(ref, found, resolve_mod, doi, False)
    if not isinstance(record, dict) or record.get("status") != "resolved":
        return None
    relation = _record_crossref_validation(ref, found, attempts, resolve_mod, doi, record)
    if _withhold_crossref_relation(ref, record, attempts, doi, relation) is not _CONTINUE:
        return None
    reading = _year_reading(ref, record)
    if reading is None:
        return None
    admitted = _promoted_by_crossref(ref, {
        **record, "via": "crossref_metadata", "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "reason": f"cited title and first author under another year: {reading.replace('_', ' ')}",
    }, doi, record, False)
    admitted["resolved_identifier"]["validated_via"] = YEAR_ONLY_VALIDATED_VIA
    if reading != "wrong_year":
        # An explained year is a note; a wrong year stays a refuted field.
        admitted["metadata_match"] = {**record["metadata_match"], "year_mismatch_plausible": True}
    return admitted
