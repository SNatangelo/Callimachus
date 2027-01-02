# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure Crossref candidate rejection-reason and rejection-record logic."""
from __future__ import annotations

import re
from collections.abc import Callable


def posted_content_incompatibility(
    ref: dict,
    msg: dict,
    profile: dict,
    *,
    decision_mod,
    complete_title: Callable[[dict], object],
) -> str | None:
    """Return the withholding reason for a proven incompatible posted-content unit."""
    if not ref.get("doi") and msg.get("type") == "posted-content":
        # Reject a proven incompatible publication unit before ranking,
        # using the same withholding certificate as discovered admission.
        relation = decision_mod._discovered_doi_relation(
            ref, {"matched_title": complete_title(msg)},
            {"work_type": msg.get("type"),
             "matched_title": complete_title(msg),
             "metadata_match": profile},
        )
        if relation is not None and relation[0] == "incompatible":
            return relation[1] + "; candidate identity withheld"
    return None


def candidate_rejection_reason(
    ref: dict,
    msg: dict,
    profile: dict,
    *,
    decision_mod,
    matching_profiles,
    complete_title: Callable[[dict], object],
    primary_title: Callable[[dict], object],
    book_edition_rejection_reason: Callable[[dict, dict, dict], str | None],
) -> str | None:
    """Return why a candidate is ineligible, or None, in the fixed check order."""
    posted_reason = posted_content_incompatibility(
        ref, msg, profile, decision_mod=decision_mod, complete_title=complete_title,
    )
    if posted_reason is not None:
        return posted_reason
    book_edition_reason = book_edition_rejection_reason(ref, msg, profile)
    if book_edition_reason:
        return book_edition_reason
    full_title_reason = matching_profiles._metadata_candidate_rejection_reason(
        ref,
        complete_title(msg),
        profile,
        candidate_type=msg.get("type"),
    )
    if full_title_reason:
        return full_title_reason
    if not ref.get("doi"):
        from ...decision_candidate_unit import candidate_unit_conflict_reason

        # A correction-shaped candidate keeps its corrupted issue and locator
        # here; pool evaluation withholds it unless it is the unique one.
        unit_reason = candidate_unit_conflict_reason(
            ref, {"work_type": msg.get("type"), "metadata_match": profile}, msg.get("DOI"),
            same_work_correction=bool(
                msg.get("DOI")
                and matching_profiles.is_unique_same_work_correction_candidate(
                    ref, msg, complete_title(msg), profile,
                )
            ),
        )
        if unit_reason:
            return unit_reason
    if matching_profiles._metadata_candidate_is_dataset_for_journal_article(
        ref,
        primary_title(msg),
        candidate_type=msg.get("type"),
    ):
        return (
            "metadata candidate is a dataset record, not the cited journal article; "
            "candidate identity withheld"
        )
    return None


def build_candidate_rejection(
    msg: dict,
    profile: dict,
    *,
    title_value: object,
    reason: str | None,
    via: str,
    identity_search: dict,
) -> dict:
    """Build the withheld-identity record for a rejected Crossref candidate."""
    doi_value = msg.get("DOI")
    rejected = {
        "status": "unverified",
        "via": via,
        "matched_title": title_value,
        "work_type": msg.get("type"),
        "reason": reason
        or "metadata candidate is incompatible with the cited work; candidate identity withheld",
        "resolution_basis": "metadata_search",
        "existence_confidence": "low",
        "metadata_match": profile,
        "identity_search": identity_search,
    }
    if isinstance(doi_value, str) and doi_value.strip():
        # This DOI names the rejected candidate in the attempt ledger only.
        rejected["doi"] = doi_value
    return rejected


_CROSSREF_WHOLE_BOOK_TYPES = frozenset({"book", "monograph", "edited-book"})


def _standard_isbn_key(value: object) -> str | None:
    """Canonicalize a valid ISBN after removing only standard spacing/hyphens."""
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not re.fullmatch(r"[0-9Xx]+(?:[ -][0-9Xx]+)*", raw):
        return None
    compact = raw.replace(" ", "").replace("-", "").upper()
    if len(compact) == 10:
        if "X" in compact[:-1]:
            return None
        digits = [10 if char == "X" else int(char) for char in compact]
        if sum((10 - index) * digit for index, digit in enumerate(digits)) % 11:
            return None
        prefix = "978" + compact[:9]
        check = sum(
            (1 if index % 2 == 0 else 3) * int(char)
            for index, char in enumerate(prefix)
        )
        return prefix + str((10 - check % 10) % 10)
    if (
        len(compact) == 13
        and compact.isdigit()
        and compact[:3] in {"978", "979"}
    ):
        check = sum(
            (1 if index % 2 == 0 else 3) * int(char)
            for index, char in enumerate(compact[:12])
        )
        return compact if str((10 - check % 10) % 10) == compact[-1] else None
    return None


def _has_matching_cited_crossref_isbn(ref: dict, msg: dict) -> bool:
    cited_values = ref.get("isbn")
    native_values = msg.get("ISBN")
    if isinstance(cited_values, str):
        cited_values = (cited_values,)
    if isinstance(native_values, str):
        native_values = (native_values,)
    if (
        not isinstance(cited_values, (list, tuple))
        or not isinstance(native_values, (list, tuple))
    ):
        return False
    cited = {key for value in cited_values if (key := _standard_isbn_key(value))}
    native = {key for value in native_values if (key := _standard_isbn_key(value))}
    return bool(cited & native)


def _crossref_candidate_matches_cited_book_edition_isbn(
    ref: dict, msg: dict,
) -> bool:
    """Require an exact cited ISBN on a title-discovered whole-book candidate."""
    work_type = msg.get("type")
    return (
        ref.get("source_type") == "book"
        and ref.get("source_kind") == "book_like"
        and not str(ref.get("doi") or "").strip()
        and isinstance(work_type, str)
        and work_type.strip().casefold() in _CROSSREF_WHOLE_BOOK_TYPES
        and _has_matching_cited_crossref_isbn(ref, msg)
    )


def _crossref_discovered_book_edition_rejection_reason(
    ref: dict, msg: dict, profile: dict,
) -> str | None:
    """Withhold title-only discovery of a different, unsupported book edition."""
    work_type = msg.get("type")
    if (
        ref.get("source_type") != "book"
        or ref.get("source_kind") != "book_like"
        or str(ref.get("doi") or "").strip()
        or not isinstance(work_type, str)
        or work_type.strip().casefold() not in _CROSSREF_WHOLE_BOOK_TYPES
        or profile.get("year_match") is not False
        or profile.get("year_mismatch_plausible") is True
    ):
        return None
    cited_year = ref.get("year")
    matched_year = profile.get("matched_year")
    if (
        type(cited_year) is not int
        or type(matched_year) is not int
        or cited_year == matched_year
    ):
        return None
    if _crossref_candidate_matches_cited_book_edition_isbn(ref, msg):
        return None
    return (
        "Crossref whole-book candidate has an implausible publication-year conflict and no "
        "matching cited ISBN; candidate identity withheld because the cited edition is unsupported"
    )
