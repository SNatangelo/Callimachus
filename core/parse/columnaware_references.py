#!/usr/bin/env python3
# core/parse/columnaware_references.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Column-aware bibliography candidate comparison (moved verbatim from parse_manuscript)."""

import re
import unicodedata


def _columnaware_match_text(value: object) -> str:
    return unicodedata.normalize("NFC", " ".join(str(value or "").split())).casefold()


def _columnaware_raw_entry_key(reference: dict) -> str:
    raw = reference.get("raw_entry")
    return unicodedata.normalize("NFC", " ".join(str(raw or "").split()))


def _columnaware_identifier(reference: dict, field: str) -> str:
    value = str(reference.get(field) or "").strip()
    if not value:
        return ""
    if field == "doi":
        # _make_reference has already canonicalized DOI wrappers. Keep its
        # internal punctuation intact; parentheses can be part of the DOI.
        return value.casefold()
    return re.sub(r"[\s-]+", "", value).casefold()


def _columnaware_ay_anchor(reference: dict) -> tuple[str, str, str]:
    return (
        str(reference.get("ay_surname") or "").strip().casefold(),
        str(reference.get("ay_year") or "").strip(),
        str(reference.get("ay_suffix") or "").strip().casefold(),
    )


def _columnaware_references_conflict(left: dict, right: dict) -> bool:
    for field in ("doi", "pmid", "isbn"):
        left_id = _columnaware_identifier(left, field)
        right_id = _columnaware_identifier(right, field)
        if left_id and right_id and left_id != right_id:
            return True
    left_title = _columnaware_match_text(left.get("title"))
    right_title = _columnaware_match_text(right.get("title"))
    if left_title and right_title and left_title != right_title:
        return True
    left_year = str(left.get("year") or "").strip()
    right_year = str(right.get("year") or "").strip()
    if left_year and right_year and left_year != right_year:
        return True
    left_anchor = _columnaware_ay_anchor(left)
    right_anchor = _columnaware_ay_anchor(right)
    if (
        left_anchor[0] and left_anchor[1]
        and right_anchor[0] and right_anchor[1]
        and left_anchor != right_anchor
    ):
        return True
    return False


def _columnaware_reference_match(left: dict, right: dict) -> bool:
    if _columnaware_references_conflict(left, right):
        return False
    left_raw = _columnaware_raw_entry_key(left)
    right_raw = _columnaware_raw_entry_key(right)
    if left_raw and left_raw == right_raw:
        return True

    left_doi = _columnaware_identifier(left, "doi")
    right_doi = _columnaware_identifier(right, "doi")
    if left_doi and right_doi and left_doi == right_doi:
        return True

    left_title = _columnaware_match_text(left.get("title"))
    right_title = _columnaware_match_text(right.get("title"))
    left_year = str(left.get("year") or "").strip()
    right_year = str(right.get("year") or "").strip()
    left_anchor = _columnaware_ay_anchor(left)
    right_anchor = _columnaware_ay_anchor(right)
    return bool(
        left_title and left_title == right_title
        and left_year and left_year == right_year
        and left_anchor[0] and left_anchor[1]
        and left_anchor == right_anchor
    )


def _columnaware_strong_reference_key(reference: dict):
    doi = _columnaware_identifier(reference, "doi")
    if doi:
        return ("doi", doi)
    title = _columnaware_match_text(reference.get("title"))
    year = str(reference.get("year") or "").strip()
    anchor = _columnaware_ay_anchor(reference)
    if title and year and anchor[0] and anchor[1]:
        return ("title", title, year, anchor)
    return None


def _columnaware_source_conserving_candidate_wins(
    current_refs: list[dict], candidate_refs: list[dict],
) -> bool:
    """Adopt only when every current entry and a strong new source are unique."""
    if not current_refs or not candidate_refs:
        return False

    retained_candidate_indexes = set()
    for current in current_refs:
        matches = [
            index for index, candidate in enumerate(candidate_refs)
            if _columnaware_reference_match(current, candidate)
        ]
        if len(matches) != 1:
            return False
        index = matches[0]
        if index in retained_candidate_indexes:
            return False
        if _columnaware_ay_anchor(current) != _columnaware_ay_anchor(candidate_refs[index]):
            return False
        retained_candidate_indexes.add(index)

    additions = [
        reference for index, reference in enumerate(candidate_refs)
        if index not in retained_candidate_indexes
    ]
    if not additions:
        return False

    all_candidate_keys = [
        _columnaware_strong_reference_key(reference)
        for reference in candidate_refs
    ]
    current_keys = {
        key for reference in current_refs
        if (key := _columnaware_strong_reference_key(reference)) is not None
    }
    current_anchors = {
        anchor for reference in current_refs
        if (anchor := _columnaware_ay_anchor(reference))[0] and anchor[1]
    }
    addition_keys = []
    for index, reference in enumerate(candidate_refs):
        if index in retained_candidate_indexes:
            continue
        key = all_candidate_keys[index]
        anchor = _columnaware_ay_anchor(reference)
        if (
            key is None
            or all_candidate_keys.count(key) != 1
            or key in current_keys
            or not anchor[0]
            or not anchor[1]
            or anchor in current_anchors
        ):
            return False
        addition_keys.append(key)
    return bool(addition_keys)


def _columnaware_candidate_wins(
    candidate_count: int, current_count: int, three_column_geometry: bool,
    sustained_bibliography_spine: bool = False, *,
    current_refs: list[dict] | None = None,
    candidate_refs: list[dict] | None = None,
) -> bool:
    """Gate column candidates on reference spine, count gain, or source proof."""
    if candidate_count < 5:
        return False
    if (
        (three_column_geometry and sustained_bibliography_spine)
        or candidate_count > current_count * 1.5
    ):
        return True
    return bool(
        sustained_bibliography_spine
        and current_refs
        and candidate_refs
        and _columnaware_source_conserving_candidate_wins(
            current_refs, candidate_refs,
        )
    )
