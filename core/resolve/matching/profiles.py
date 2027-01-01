# core/resolve/matching/profiles.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Composite identity profiles and candidate adjudication."""

import re
import urllib.parse

try:
    from .. import sources as _sources
except ImportError:  # direct execution
    from resolve import sources as _sources

from .year_tolerance import year_mismatch_is_plausible
from .titles import (
    TITLE_MIN_TOKENS,
    _LOCATOR_TITLE_RE,
    _abbreviated_title_tokens,
    _article_title_candidate,
    _comparison_needs_direct_score,
    _comparison_text_with_mathml,
    _formal_correction_cited_title,
    _article_like_resolution_candidate,
    cited_title_extends_record,
    _metadata_candidate_is_in_container,
    _parsed_title_span_from_raw_entry,
    _quoted_title_candidate_coverage,
    _raw_entry_names_correction_candidate,
    _raw_title_proof_pair_tokens,
    _same_work_title_match,
    _title_key,
    _title_match_score,
    _title_ordinals,
    _title_pair_tokens,
    _titles_exactly_match,
    title_overlap,
)

from .authors import (
    _author_names_equivalent,
    _explicit_preyear_surnames,
    _first_author_key,
    _fold_author,
)

from .coordinates import (
    _CITED_COORDINATE_FIELDS,
    _TITLELESS_DEFINITE_LOCATOR_KINDS,
    _TITLELESS_LOCATOR_KINDS,
    _cited_coordinate_comparisons,
    _coordinate_comparison_value,
    _definite_locator_values_are_comparable,
    _expand_abbreviated_page_range,
    _has_structurally_titled_article_coordinates,
    _has_structurally_titleless_article_coordinates,
    _metadata_candidate_has_complete_source_supported_article_coordinates,
    _coordinate_value,
    _punctuation_only_gap,
    _source_container_gap_has_nonconflicting_full_extent,
    _source_spanned_coordinate,
)
from ..word_lists import word_list

ABBREVIATED_TITLE_MAX_TOKENS = 4

def _article_coordinate_eligible(ref: dict) -> bool:
    """Whether the citation structurally supports an article-coordinate check."""
    if not isinstance(ref, dict):
        return False
    kind = ref.get("source_kind") or ref.get("source_type")
    if ref.get("isbn"):
        return False
    if (kind == "book_like" or ref.get("source_type") == "book") and not _article_like_resolution_candidate(ref):
        return False
    return bool(
        _coordinate_value(ref, "container")
        and str(ref.get("year") or "").strip()
        and _coordinate_value(ref, "volume")
        and any(_coordinate_value(ref, locator) for locator in (
            "article_page_range", "elocator", "article_number", "article_locator",
        ))
    )


def _journal_issue_eligible(ref: dict) -> bool:
    """Whether a citation structurally supports a journal issue check."""
    if not isinstance(ref, dict):
        return False
    kind = ref.get("source_kind") or ref.get("source_type")
    if ref.get("isbn"):
        return False
    if (kind == "book_like" or ref.get("source_type") == "book") and not _article_like_resolution_candidate(ref):
        return False
    return bool(_coordinate_value(ref, "container") and _coordinate_value(ref, "volume"))


def _exact_native_title_page_range_error_supported(
    ref: dict, profile: dict, *, work_type: object, matched_title: object,
) -> bool:
    """Allow a page-range error only when the complete literal title identifies the work."""
    native_type = re.sub(r"[\s_]+", "-", str(work_type or "").strip().casefold())
    if native_type != "journal-article":
        return False
    if profile.get("author_match") is not True or profile.get("year_match") is not True:
        return False
    cited_year = ref.get("year")
    matched_year = profile.get("matched_year")
    if (
        not isinstance(cited_year, int) or isinstance(cited_year, bool)
        or matched_year != cited_year
    ):
        return False
    raw = ref.get("raw_entry")
    if not isinstance(raw, str) or not raw or not isinstance(matched_title, str) or not matched_title:
        return False
    if raw.count(matched_title) != 1:
        return False
    title_start = raw.index(matched_title)
    title_end = title_start + len(matched_title)

    coordinates = ref.get("cited_coordinates")
    comparisons = profile.get("coordinate_comparisons")
    if not isinstance(coordinates, (list, tuple)) or not isinstance(comparisons, (list, tuple)):
        return False
    required_kinds = ("container", "volume", "article_page_range")
    spans = {
        kind: _source_spanned_coordinate(ref, kind, raw)
        for kind in required_kinds
    }
    if any(span is None for span in spans.values()):
        return False
    if any(
        isinstance(item, dict)
        and item.get("kind") in {
            "article_number", "elocator", "article_locator", "chapter_page_range",
            "chapter_locator",
        }
        for item in coordinates
    ):
        return False

    container_start, container_end = spans["container"]
    volume_start, volume_end = spans["volume"]
    locator_start, locator_end = spans["article_page_range"]
    if not (
        title_end <= container_start < container_end <= volume_start < volume_end
        <= locator_start < locator_end
        and _punctuation_only_gap(raw[title_end:container_start])
        and _punctuation_only_gap(raw[container_end:volume_start])
        and _punctuation_only_gap(raw[volume_end:locator_start])
    ):
        return False
    year_text = str(cited_year)
    if len(re.findall(rf"(?<![0-9]){re.escape(year_text)}(?![0-9])", raw)) != 1:
        return False

    rows_by_kind: dict[str, list[dict]] = {}
    for item in comparisons:
        if isinstance(item, dict) and isinstance(item.get("kind"), str):
            rows_by_kind.setdefault(item["kind"], []).append(item)
    if any(len(rows_by_kind.get(kind, ())) != 1 for kind in required_kinds):
        return False
    container_row = rows_by_kind["container"][0]
    volume_row = rows_by_kind["volume"][0]
    locator_row = rows_by_kind["article_page_range"][0]
    coordinate_by_kind = {
        item.get("kind"): item for item in coordinates
        if isinstance(item, dict) and item.get("kind") in required_kinds
    }
    if len(coordinate_by_kind) != len(required_kinds):
        return False
    for kind, comparison in (
        ("container", container_row), ("volume", volume_row),
    ):
        cited_value = coordinate_by_kind[kind].get("normalized_value")
        if (
            comparison.get("status") != "match"
            or not isinstance(cited_value, str)
            or comparison.get("cited_value") != cited_value
            or not isinstance(comparison.get("matched_value"), str)
            or _coordinate_comparison_value(kind, cited_value)
            != _coordinate_comparison_value(kind, comparison.get("matched_value"))
        ):
            return False
    locator_value = coordinate_by_kind["article_page_range"].get("normalized_value")
    native_locator = locator_row.get("matched_value")
    if (
        locator_row.get("status") != "mismatch"
        or locator_row.get("cited_value") != locator_value
        or not isinstance(locator_value, str)
        or not isinstance(native_locator, str)
        or not _definite_locator_values_are_comparable(
            "article_page_range", locator_value, native_locator,
        )
    ):
        return False
    cited_bounds = tuple(map(int, _expand_abbreviated_page_range(re.sub(
        r"\s+", "", _coordinate_comparison_value("article_page_range", locator_value),
    )).split("-")))
    native_bounds = tuple(map(int, _expand_abbreviated_page_range(re.sub(
        r"\s+", "", _coordinate_comparison_value("article_page_range", native_locator),
    )).split("-")))
    # A retained page boundary is independent location evidence. An identical
    # title cannot turn a wholly different native interval into a field typo.
    if not any(cited == native for cited, native in zip(cited_bounds, native_bounds)):
        return False
    if any(
        item.get("status") == "mismatch"
        and not (item.get("kind") == "article_page_range" and item is locator_row)
        for item in comparisons if isinstance(item, dict)
    ):
        return False
    anchor = _first_author_key(raw)
    matched_author = profile.get("matched_first_author")
    return bool(
        isinstance(anchor, str) and anchor.strip()
        and isinstance(matched_author, str) and matched_author.strip()
        and _author_names_equivalent(_fold_author(anchor), _fold_author(matched_author))
    )

def _metadata_candidate_has_source_spanned_definite_locator_conflict(
    ref: dict, profile: dict | None, *, work_type: object, matched_title: object = None,
) -> bool:
    """Whether direct journal-article metadata contradicts one cited locator.

    Only a unique, source-quoted page range, e-locator, or article number can
    veto a metadata-discovered DOI. Generic locators and incomplete or
    ambiguous comparisons do not establish that contradiction.
    """
    if not isinstance(ref, dict) or not isinstance(profile, dict):
        return False
    native_type = re.sub(r"[\s_]+", "-", str(work_type or "").strip().casefold())
    if native_type != "journal-article":
        return False
    source_type = str(ref.get("source_type") or "").strip().casefold()
    source_kind = str(ref.get("source_kind") or "").strip().casefold()
    if (
        source_type not in {"article", "unknown"}
        or source_kind in {"book_like", "chapter_like", "legal_instrument"}
    ):
        return False
    raw = ref.get("raw_entry")
    if not isinstance(raw, str) or not raw:
        return False

    locator_kinds = {"article_page_range", "elocator", "article_number"}
    coordinates = ref.get("cited_coordinates")
    comparisons = profile.get("coordinate_comparisons")
    if not isinstance(coordinates, (list, tuple)) or not isinstance(comparisons, (list, tuple)):
        return False
    for kind in locator_kinds:
        cited_rows = [
            item for item in coordinates
            if isinstance(item, dict) and item.get("kind") == kind
        ]
        if len(cited_rows) != 1 or _source_spanned_coordinate(ref, kind, raw) is None:
            continue
        comparison_rows = [
            item for item in comparisons
            if isinstance(item, dict) and item.get("kind") == kind
        ]
        if len(comparison_rows) != 1:
            continue
        coordinate = cited_rows[0]
        comparison = comparison_rows[0]
        cited_value = coordinate.get("normalized_value")
        matched_value = comparison.get("matched_value")
        if (
            comparison.get("status") != "mismatch"
            or not isinstance(cited_value, str)
            or not cited_value.strip()
            or comparison.get("cited_value") != cited_value
            or not isinstance(matched_value, str)
            or not matched_value.strip()
        ):
            continue
        if not _definite_locator_values_are_comparable(kind, cited_value, matched_value):
            continue
        if (
            _coordinate_comparison_value(kind, cited_value)
            != _coordinate_comparison_value(kind, matched_value)
        ):
            if _exact_native_title_page_range_error_supported(
                ref, profile, work_type=work_type, matched_title=matched_title,
            ):
                continue
            return True
    return False

def _pubmed_titleless_coordinate_profile_supported(
    ref: dict, profile: dict | None,
) -> bool:
    """Require strict typed author/year/journal/volume/locator support."""
    if (
        not _has_structurally_titleless_article_coordinates(ref)
        or not isinstance(profile, dict)
        or profile.get("author_match") is not True
        or profile.get("year_match") is not True
        or profile.get("ordinal_conflict") is True
        or profile.get("metadata_conflict") is True
    ):
        return False
    comparisons = {
        item.get("kind"): item
        for item in profile.get("coordinate_comparisons") or ()
        if isinstance(item, dict)
    }
    if any(item.get("status") == "mismatch" for item in comparisons.values()):
        return False
    if (
        comparisons.get("container", {}).get("status") not in {"match", "inconclusive"}
        or comparisons.get("volume", {}).get("status") != "match"
    ):
        return False
    cited_locators = [
        item for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict) and item.get("kind") in _TITLELESS_LOCATOR_KINDS
    ]
    if len(cited_locators) != 1:
        return False
    if cited_locators[0].get("kind") == "article_locator":
        generic_rows = [
            item for item in profile.get("coordinate_comparisons") or ()
            if isinstance(item, dict) and item.get("kind") == "article_locator"
        ]
        container_rows = [
            item for item in profile.get("coordinate_comparisons") or ()
            if isinstance(item, dict) and item.get("kind") == "container"
        ]
        volume_rows = [
            item for item in profile.get("coordinate_comparisons") or ()
            if isinstance(item, dict) and item.get("kind") == "volume"
        ]
        if (
            len(generic_rows) != 1
            or generic_rows[0].get("status") != "match"
            or len(container_rows) != 1
            or container_rows[0].get("status") != "match"
            or len(volume_rows) != 1
            or volume_rows[0].get("status") != "match"
        ):
            return False
        cited_value = cited_locators[0].get("normalized_value")
        profile_cited_value = generic_rows[0].get("cited_value")
        matched_value = generic_rows[0].get("matched_value")
        if not all(
            isinstance(value, str)
            for value in (cited_value, profile_cited_value, matched_value)
        ):
            return False
        normalized_values = [
            _coordinate_comparison_value("article_locator", value)
            for value in (cited_value, profile_cited_value, matched_value)
        ]
        if any(re.fullmatch(r"[0-9]+", value) is None for value in normalized_values):
            return False
        return len(set(normalized_values)) == 1

    locator_kinds = [
        item.get("kind") for item in cited_locators
        if item.get("kind") in _TITLELESS_DEFINITE_LOCATOR_KINDS
    ]
    return bool(
        len(locator_kinds) == 1
        and comparisons.get(locator_kinds[0], {}).get("status") == "match"
    )

def _pubmed_titled_coordinate_profile_supported(
    ref: dict, profile: dict | None,
) -> bool:
    """Require a closed literal title/author/article tuple and exact EFetch facts."""
    if (
        not _has_structurally_titled_article_coordinates(ref)
        or not isinstance(profile, dict)
        or profile.get("author_match") is not True
        or profile.get("year_match") is not True
        or profile.get("ordinal_conflict") is True
        or profile.get("metadata_conflict") is True
    ):
        return False
    comparisons: dict[str, list[dict]] = {}
    for item in profile.get("coordinate_comparisons") or ():
        if isinstance(item, dict) and isinstance(item.get("kind"), str):
            comparisons.setdefault(item["kind"], []).append(item)
    if any(
        item.get("status") == "mismatch"
        for rows in comparisons.values() for item in rows
    ):
        return False
    locators = [
        item.get("kind") for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict) and item.get("kind") in _TITLELESS_LOCATOR_KINDS
    ]
    if len(locators) != 1 or locators[0] not in _TITLELESS_DEFINITE_LOCATOR_KINDS:
        return False
    required = {
        "container": {"match", "inconclusive"},
        "volume": {"match"},
        locators[0]: {"match"},
    }
    for kind, statuses in required.items():
        rows = comparisons.get(kind, ())
        if len(rows) != 1 or rows[0].get("status") not in statuses:
            return False
        coordinate = next(
            (item for item in ref.get("cited_coordinates") or ()
             if isinstance(item, dict) and item.get("kind") == kind),
            None,
        )
        if (
            coordinate is None
            or rows[0].get("cited_value") != coordinate.get("normalized_value")
            or not isinstance(rows[0].get("matched_value"), str)
            or not rows[0]["matched_value"].strip()
        ):
            return False
    return True

def _metadata_candidate_has_volume_and_locator_conflict(profile: dict | None) -> bool:
    """Whether a metadata candidate contradicts both cited volume and locator.

    A venue abbreviation, issue, or chapter page alone is not a work-identity
    contradiction. Require the existing typed comparisons to show a mismatch
    for volume and for one unambiguous article locator; multiple locator fields
    still contribute only one independent dimension.
    """
    if not isinstance(profile, dict):
        return False
    comparisons = {
        item.get("kind"): item
        for item in profile.get("coordinate_comparisons") or ()
        if isinstance(item, dict)
    }
    volume_conflict = comparisons.get("volume", {}).get("status") == "mismatch"
    locator_kinds = {"article_page_range", "elocator", "article_number"}
    locator_conflict = any(
        comparisons.get(kind, {}).get("status") == "mismatch"
        for kind in locator_kinds
    )
    return volume_conflict and locator_conflict

def _metadata_candidate_has_container_and_locator_conflict(
    ref: dict, profile: dict | None,
) -> bool:
    """Whether source-spanned container and article locator both conflict.

    This is a second independent-coordinate pair for cases where volume is
    absent. Both cited coordinates must be uniquely source-spanned, and the
    existing typed comparisons must report populated, definite mismatches.
    """
    if not isinstance(ref, dict) or not isinstance(profile, dict):
        return False
    raw = ref.get("raw_entry")
    if not isinstance(raw, str) or not raw:
        return False

    coordinates = [
        item for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict)
    ]
    container_rows = [item for item in coordinates if item.get("kind") == "container"]
    definite_locator_rows = [
        item for item in coordinates
        if item.get("kind") in {"article_page_range", "elocator", "article_number"}
    ]
    if (
        len(container_rows) != 1
        or len(definite_locator_rows) != 1
        or any(item.get("kind") == "article_locator" for item in coordinates)
    ):
        return False

    container = container_rows[0]
    locator = definite_locator_rows[0]
    container_span = _source_spanned_coordinate(ref, "container", raw)
    if (
        container_span is None
        or _source_spanned_coordinate(ref, locator.get("kind"), raw) is None
        or _source_container_gap_has_nonconflicting_full_extent(
            ref, raw, container_span, profile,
        )
    ):
        return False

    comparisons_by_kind: dict[str, list[dict]] = {}
    for item in profile.get("coordinate_comparisons") or ():
        if isinstance(item, dict) and isinstance(item.get("kind"), str):
            comparisons_by_kind.setdefault(item["kind"], []).append(item)

    def is_explicit_mismatch(kind: str, coordinate: dict) -> bool:
        rows = comparisons_by_kind.get(kind, ())
        if len(rows) != 1:
            return False
        comparison = rows[0]
        matched_value = comparison.get("matched_value")
        return bool(
            comparison.get("status") == "mismatch"
            and comparison.get("cited_value") == coordinate.get("normalized_value")
            and isinstance(matched_value, str)
            and matched_value.strip()
        )

    return (
        is_explicit_mismatch("container", container)
        and is_explicit_mismatch(locator["kind"], locator)
    )

def _metadata_candidate_has_container_and_volume_conflict(
    ref: dict, profile: dict | None,
) -> bool:
    """Whether source-spanned container and volume both explicitly conflict."""
    if not isinstance(ref, dict) or not isinstance(profile, dict):
        return False
    raw = ref.get("raw_entry")
    if not isinstance(raw, str) or not raw:
        return False

    coordinates = [
        item for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict)
    ]
    containers = [item for item in coordinates if item.get("kind") == "container"]
    volumes = [item for item in coordinates if item.get("kind") == "volume"]
    if len(containers) != 1 or len(volumes) != 1:
        return False
    container, volume = containers[0], volumes[0]
    container_span = _source_spanned_coordinate(ref, "container", raw)
    if (
        container_span is None
        or _source_spanned_coordinate(ref, "volume", raw) is None
        or _source_container_gap_has_nonconflicting_full_extent(
            ref, raw, container_span, profile,
        )
    ):
        return False

    comparisons_by_kind: dict[str, list[dict]] = {}
    for item in profile.get("coordinate_comparisons") or ():
        if isinstance(item, dict) and isinstance(item.get("kind"), str):
            comparisons_by_kind.setdefault(item["kind"], []).append(item)

    def is_explicit_mismatch(kind: str, coordinate: dict) -> bool:
        rows = comparisons_by_kind.get(kind, ())
        if len(rows) != 1:
            return False
        comparison = rows[0]
        matched_value = comparison.get("matched_value")
        return bool(
            comparison.get("status") == "mismatch"
            and comparison.get("cited_value") == coordinate.get("normalized_value")
            and isinstance(matched_value, str)
            and matched_value.strip()
        )

    return (
        is_explicit_mismatch("container", container)
        and is_explicit_mismatch("volume", volume)
    )

def _metadata_candidate_has_unsupported_short_title(
    ref: dict, matched_title: str | None, profile: dict | None,
) -> bool:
    """Detect exact short-title collisions without independent identity support.

    A record that registers no year gives no support either, unless it names
    the container the citation prints.
    """
    if ref.get("doi") or not isinstance(profile, dict):
        return False
    cited_year = str(ref.get("year") or "").strip()
    matched_year = str(profile.get("matched_year") or "").strip()
    if (
        re.fullmatch(r"\d{4}", cited_year) is None
        or cited_year == matched_year
        or profile.get("author_match") is True
    ):
        return False
    if re.fullmatch(r"\d{4}", matched_year) is None and (
        (profile.get("venue_overlap") or 0.0) >= 0.50
        or any(
            row.get("kind") == "container" and row.get("status") == "match"
            for row in profile.get("coordinate_comparisons") or ()
            if isinstance(row, dict)
        )
    ):
        return False
    cited_title = ref.get("title") or _article_title_candidate(ref)
    if not cited_title or not matched_title:
        return False
    cited_tokens, candidate_tokens = _title_pair_tokens(cited_title, matched_title)
    if (
        not cited_tokens
        or not candidate_tokens
        or len(cited_tokens) >= TITLE_MIN_TOKENS
        or len(candidate_tokens) >= TITLE_MIN_TOKENS
        or not _titles_exactly_match(cited_title, matched_title)
        or _metadata_candidate_has_complete_source_supported_article_coordinates(
            ref, profile,
        )
    ):
        return False
    return True

_RESPONSE_TO_ARTICLE_LEAD_IN = "response to letter regarding article"

# Title lead-ins of items that are about the cited work (responses,
# corrections, notices, editorials, reviews, supplements) rather than the work.
_RESPONSE_TO_CITED_WORK_LEAD_INS = tuple(
    tuple(lead.split()) for lead in (
        _RESPONSE_TO_ARTICLE_LEAD_IN, *word_list("title_words", "response_lead_ins"),
    )
)
# A conference abstract number ("Abstract P-123:") before the cited title.
_NUMBERED_ABSTRACT_LEAD_IN_RE = re.compile(r"abstract (?:[a-z]{0,3} )?\d+(?: \d+)? ")
# Title suffixes of a summary or a preprint posting of the cited work.
_RELATED_ITEM_SUFFIXES = tuple(
    tuple(ending.split()) for ending in word_list("title_words", "related_item_endings"))


def _related_item_lead_length(candidate_tokens: list[str]) -> int | None:
    lead = next(
        (lead for lead in _RESPONSE_TO_CITED_WORK_LEAD_INS if candidate_tokens[:len(lead)] == list(lead)),
        None,
    )
    if lead is not None:
        return len(lead)
    numbered = _NUMBERED_ABSTRACT_LEAD_IN_RE.match(" ".join(candidate_tokens) + " ")
    return len(numbered.group(0).split()) if numbered else None


def _metadata_candidate_is_suffixed_related_item(ref: dict, matched_title: str | None) -> bool:
    """A summary or preprint posting titled as the cited work plus a closing label."""
    candidate_tokens = _title_key(matched_title).split()
    cited_tokens = _title_key(ref.get("title")).split()
    if not cited_tokens or candidate_tokens[:len(cited_tokens)] != cited_tokens:
        return False
    suffix = tuple(candidate_tokens[len(cited_tokens):])
    raw_tail = _title_key(ref.get("raw_entry")).split()
    return suffix in _RELATED_ITEM_SUFFIXES and not any(
        raw_tail[index:index + len(suffix)] == list(suffix)
        for index in range(len(raw_tail) - len(suffix) + 1)
    )

def _metadata_candidate_is_formal_correction_of_cited_article(
    ref: dict, matched_title: str | None,
) -> bool:
    """Match only a closed formal correction title of the complete cited work."""
    if ref.get("doi"):
        return False
    cited_title = ref.get("title")
    correction_title = _formal_correction_cited_title(matched_title)
    if (
        not cited_title
        or not correction_title
        or not _titles_exactly_match(correction_title, str(cited_title))
    ):
        return False
    return not _raw_entry_names_correction_candidate(ref, str(matched_title))

def _metadata_candidate_is_response_to_cited_article(
    ref: dict, matched_title: str | None,
) -> bool:
    """Detect a titled Reply/Commentary that embeds the cited work's title.

    The candidate must start with one of the captured relation lead-ins and
    then embed the complete parsed citation title. A citation that itself
    names that relation in its title or raw entry remains eligible.
    """
    candidate_tokens = _title_key(matched_title).split()
    cited_tokens = _title_key(ref.get("title")).split()
    lead_length = _related_item_lead_length(candidate_tokens)
    if lead_length is None or not cited_tokens:
        return _metadata_candidate_is_suffixed_related_item(
            ref, matched_title,
        ) or _metadata_candidate_is_formal_correction_of_cited_article(
            ref, matched_title,
        )

    def contains_sequence(tokens: list[str], sequence: tuple[str, ...]) -> bool:
        return any(
            tokens[index:index + len(sequence)] == list(sequence)
            for index in range(len(tokens) - len(sequence) + 1)
        )

    raw_tokens = _title_key(ref.get("raw_entry")).split()
    lead_tokens = tuple(candidate_tokens[:lead_length])
    cited_names_relation = (
        _related_item_lead_length(cited_tokens) is not None
        or any(
            contains_sequence(raw_tokens, (*lead, *cited_tokens))
            for lead in (*_RESPONSE_TO_CITED_WORK_LEAD_INS, lead_tokens)
        )
    )
    if cited_names_relation:
        return _metadata_candidate_is_formal_correction_of_cited_article(
            ref, matched_title,
        )

    embedded_tokens = candidate_tokens[lead_length:]
    if embedded_tokens[:len(cited_tokens)] == cited_tokens:
        return True
    return _metadata_candidate_is_formal_correction_of_cited_article(
        ref, matched_title,
    )

def _metadata_candidate_is_dataset_for_journal_article(
    ref: dict, matched_title: str | None, candidate_type: str | None,
) -> bool:
    if str(candidate_type or "").strip().casefold() != "dataset":
        return False
    if not (
        ref.get("source_type") == "article"
        and ref.get("source_kind") == "article_like"
        and ref.get("source_type_confidence") == "high"
        and "journal_volume_issue_pages" in (ref.get("source_type_evidence") or [])
    ):
        return False
    cited_title = _title_key(ref.get("title"))
    return bool(cited_title and cited_title == _title_key(matched_title))

def _metadata_candidate_rejection_reason(
    ref: dict,
    matched_title: str | None,
    profile: dict | None,
    *,
    candidate_type: str | None = None,
) -> str | None:
    """Explain deterministic metadata-candidate identity exclusions."""
    if _metadata_candidate_is_response_to_cited_article(ref, matched_title):
        return (
            "metadata candidate is a response or correction related to the cited article, "
            "not the cited work; "
            "candidate identity withheld"
        )
    if _metadata_candidate_is_in_container(ref, matched_title, candidate_type):
        return (
            "metadata candidate is the In: book/proceedings container, not the "
            "citation-owned work; candidate identity withheld"
        )
    if _metadata_candidate_is_dataset_for_journal_article(
        ref, matched_title, candidate_type,
    ):
        return (
            "metadata candidate is a dataset record, not the cited journal article; "
            "candidate identity withheld"
        )
    if _metadata_candidate_has_volume_and_locator_conflict(profile):
        return (
            "metadata candidate contradicts both cited volume and article locator; "
            "candidate identity withheld"
        )
    if _metadata_candidate_has_container_and_locator_conflict(ref, profile):
        return (
            "metadata candidate contradicts both cited container and article locator; "
            "candidate identity withheld"
        )
    if _metadata_candidate_has_container_and_volume_conflict(ref, profile):
        return (
            "metadata candidate contradicts both cited container and volume; "
            "candidate identity withheld"
        )
    if _metadata_candidate_has_unsupported_short_title(
        ref, matched_title, profile,
    ):
        return (
            "metadata candidate exactly matches a short cited title but neither its year, its "
            "author nor complete article coordinates support it; candidate identity withheld"
        )
    if not ref.get("doi"):
        quote_coverage = _quoted_title_candidate_coverage(ref, matched_title)
        comparisons = {
            item.get("kind"): item
            for item in (profile or {}).get("coordinate_comparisons") or ()
            if isinstance(item, dict)
        }
        matching_article_coordinates = (
            comparisons.get("volume", {}).get("status") == "match"
            and any(
                comparisons.get(kind, {}).get("status") == "match"
                for kind in ("article_page_range", "article_number")
            )
        )
        if (
            quote_coverage is not None
            and quote_coverage[0] >= 0.95
            and quote_coverage[1] < 0.85
            and (not isinstance(profile, dict) or profile.get("author_match") is not True)
            and not matching_article_coordinates
        ):
            return (
                "metadata candidate title is only a fragment of the quoted citation title; "
                "candidate identity withheld"
            )
    return None

def _crossref_first_author(msg: dict) -> str | None:
    # An ill-typed author field names no author: it can only withhold a match.
    authors = msg.get("author")
    if not isinstance(authors, list) or not authors or not isinstance(authors[0], dict):
        return None
    fam = authors[0].get("family") or authors[0].get("name")
    return fam.lower() if isinstance(fam, str) and fam else None

def _crossref_year(msg: dict) -> int | None:
    for key in ("published-print", "published-online", "published", "issued", "created"):
        date = msg.get(key)
        if date is not None and not isinstance(date, dict):
            return None
        parts = ((date or {}).get("date-parts")) or []
        if parts and parts[0]:
            try:
                return int(parts[0][0])
            except Exception:
                return None
    return None

def _crossref_container(msg: dict) -> str | None:
    vals = msg.get("container-title") or []
    return vals[0] if vals else None

def _metadata_match_profile(ref: dict, msg: dict, matched_title: str | None) -> dict:
    raw = ref.get("raw_entry")
    parsed_title_span = _parsed_title_span_from_raw_entry(ref)
    raw_title_fallback = parsed_title_span if parsed_title_span is not None else raw
    cited_title = ref.get("title") or _article_title_candidate(ref) or raw
    if _has_structurally_titleless_article_coordinates(ref):
        cited_title = None
    cited_tokens, _matched_tokens = _title_pair_tokens(cited_title, matched_title)
    if len(cited_tokens) < TITLE_MIN_TOKENS:
        title_score = _title_match_score(cited_title, matched_title)
    elif (
        _comparison_needs_direct_score(
            cited_title, matched_title,
            _comparison_text_with_mathml(cited_title)[0],
            _comparison_text_with_mathml(matched_title)[0],
        )
    ):
        # When visible symbols are part of either title, score the two title
        # values directly; token overlap against the whole citation can otherwise
        # borrow an unrelated author/operator token and erase a scientific change.
        title_score = _title_match_score(cited_title, matched_title)
    elif _titles_exactly_match(cited_title, matched_title):
        # The parsed title is the strongest title boundary available here.  Treat
        # punctuation-only and OCR-joined word-boundary differences as exact
        # before consulting the complete raw entry.  This covers both line-wrap
        # compounds (``post- traumatic``) and lost separators
        # (``Secondharmonic``).  The long-title gate above plus independent
        # author, year, venue and ordinal guards keep short/generic fragments
        # outside this equivalence.
        title_score = 1.0
    else:
        # Keep the legacy recovery for interleaved titles when no precise title
        # span exists.  A grounded span bounds the comparison to the title field
        # so the corporate author or venue cannot masquerade as the work title.
        title_score = title_overlap(matched_title, raw_title_fallback)
        if title_score is None:
            title_score = _title_match_score(cited_title, matched_title)
    if title_score == 0.0 and len(cited_tokens) < TITLE_MIN_TOKENS:
        # A short parsed title can be a parser truncation while its grounded
        # title span still contains the complete work title. Without that span,
        # retain the existing raw-entry recovery for OCR/interleaved layouts.
        raw_score = title_overlap(matched_title, raw_title_fallback)
        if raw_score is not None and raw_score >= 0.95:
            title_score = raw_score
    if cited_tokens and ref.get("title") and cited_title_extends_record(cited_title, matched_title):
        # The record is only part of the parsed cited main title: score the cited
        # side, so "Long short-term memory networks for ..." is not the record
        # "Long Short-Term Memory".  A raw-entry fallback is no title.
        title_score = round(len(cited_tokens & _matched_tokens) / len(cited_tokens), 3)
    quote_coverage = _quoted_title_candidate_coverage(ref, matched_title)
    if quote_coverage is not None:
        title_score = round(min(quote_coverage), 3)
    cited_author = (ref.get("first_author") or "").casefold() or _first_author_key(raw)
    matched_author = _crossref_first_author(msg)
    # Compare the names diacritic-folded.  A manuscript routinely prints "Zarate"
    # for an index's "Zárate", and raw containment then reads that as a different
    # author: one such reference was reported as a suspected fabrication on a
    # title it matched exactly.  _genuine_author_conflict already folds before it
    # will call two names a conflict; this is the same question asked earlier, so
    # it gets the same treatment.  The unfolded values stay in the profile below,
    # because the record of what each side actually said is what makes a wrong
    # attribution auditable afterwards.
    author_match = bool(
        cited_author
        and matched_author
        and _fold_author(cited_author) in _fold_author(matched_author)
    )
    matched_year = _crossref_year(msg)
    year_match = bool(ref.get("year") and matched_year and int(ref["year"]) == int(matched_year))
    container = _crossref_container(msg)
    venue_score = title_overlap(container, raw)
    ordinal_title = _comparison_text_with_mathml(cited_title)[0]
    if not ref.get("title") and cited_title == raw:
        # Raw-title fallback can contain citation-owned identifiers. Their
        # digits are not title versions; literal title ordinals remain intact.
        ordinal_title = " ".join(
            token for token in ordinal_title.split()
            if not _LOCATOR_TITLE_RE.match(token.lstrip("([{<'\""))
        )
    cited_ordinals = _title_ordinals(ordinal_title)
    matched_ordinals = _title_ordinals(_comparison_text_with_mathml(matched_title)[0])
    ordinal_conflict = bool(cited_ordinals and matched_ordinals and cited_ordinals != matched_ordinals)
    year_conflict = bool(
        ref.get("year") is not None
        and matched_year is not None
        and not year_match
    )
    year_mismatch_plausible = bool(year_conflict and year_mismatch_is_plausible(
        int(ref["year"]), int(matched_year), msg, author_match=author_match, title_score=title_score,
    ))
    score = 0.0
    if title_score is not None:
        score += 0.45 * title_score
    if author_match:
        score += 0.25
    if year_match:
        score += 0.15
    if venue_score is not None and venue_score >= 0.50:
        score += 0.15
    profile = {
        "score": 0.0 if ordinal_conflict else round(score, 4),
        "title_overlap": title_score,
        "author_match": author_match,
        "cited_first_author": cited_author,
        "matched_first_author": matched_author,
        "year_match": year_match,
        "matched_year": matched_year,
        "venue_overlap": venue_score,
        "matched_venue": container,
    }
    # Keep the serialized metadata profile stable for ordinary matches; emit
    # edition details only when the hard guard actually fires.
    if ordinal_conflict:
        profile.update({
            "ordinal_conflict": True,
            "cited_ordinals": sorted(cited_ordinals),
            "matched_ordinals": sorted(matched_ordinals),
        })
    if year_mismatch_plausible:
        profile["year_mismatch_plausible"] = True
    coordinate_comparisons = _cited_coordinate_comparisons(ref, msg)
    if coordinate_comparisons:
        profile["coordinate_comparisons"] = coordinate_comparisons
    return profile

def _crossref_terminal_numeric_title_range_identity_supported(
    ref: dict, msg: dict,
) -> bool:
    """Support one narrow Crossref title suffix using a source-closed article tuple.

    The suffix is treated only as a possible omitted numeric range.  The cited
    title must still occur literally and uniquely in the raw entry before the
    unique source-spanned container; all available article coordinates,
    author, year, and native work type must independently agree.
    """
    if not isinstance(ref, dict) or not isinstance(msg, dict):
        return False
    if (
        ref.get("source_type") != "article"
        or ref.get("source_kind") != "article_like"
        or ref.get("source_type_confidence") != "high"
        or msg.get("type") != "journal-article"
    ):
        return False

    raw = ref.get("raw_entry")
    cited_title = ref.get("title")
    native_titles = msg.get("title")
    subtitles = msg.get("subtitle")
    if (
        not isinstance(raw, str) or not raw
        or not isinstance(cited_title, str) or not cited_title
        or not isinstance(native_titles, list) or len(native_titles) != 1
        or not isinstance(native_titles[0], str)
        or not native_titles[0]
        or subtitles not in (None, []) and (
            not isinstance(subtitles, list)
            or any(not isinstance(value, str) or value.strip() for value in subtitles)
        )
        or len(_sources._tokens(cited_title)) < TITLE_MIN_TOKENS
    ):
        return False

    # Keep the citation's full title byte-for-byte in the metadata prefix.
    # Case folding permits ordinary title casing, while exact slicing keeps
    # scientific symbols, internal numbers, and punctuation intact.
    native_title = native_titles[0].strip()
    cited_title = cited_title.strip()
    if (
        not cited_title
        or native_title[:len(cited_title)].casefold() != cited_title.casefold()
    ):
        return False
    suffix = native_title[len(cited_title):]
    suffix_match = re.fullmatch(
        r",\s+([0-9]{4})\s*[-–—]\s*([0-9]{4})", suffix,
    )
    if suffix_match is None or int(suffix_match.group(1)) >= int(suffix_match.group(2)):
        return False

    coordinates = ref.get("cited_coordinates")
    if not isinstance(coordinates, (list, tuple)):
        return False
    if any(
        not isinstance(row, dict) or row.get("kind") not in _CITED_COORDINATE_FIELDS
        for row in coordinates
    ):
        return False
    rows_by_kind: dict[str, list[dict]] = {}
    for row in coordinates:
        rows_by_kind.setdefault(row["kind"], []).append(row)
    locator_kinds = {
        kind for kind in (
            "article_page_range", "article_number", "chapter_page_range",
            "elocator", "article_locator",
        ) if rows_by_kind.get(kind)
    }
    if (
        len(rows_by_kind.get("container", ())) != 1
        or len(rows_by_kind.get("volume", ())) != 1
        or len(locator_kinds) != 1
        or not locator_kinds <= {"article_page_range", "article_number"}
        or len(rows_by_kind.get(next(iter(locator_kinds)), ())) != 1
    ):
        return False
    locator_kind = next(iter(locator_kinds))
    container_span = _source_spanned_coordinate(ref, "container", raw)
    volume_span = _source_spanned_coordinate(ref, "volume", raw)
    locator_span = _source_spanned_coordinate(ref, locator_kind, raw)
    if container_span is None or volume_span is None or locator_span is None:
        return False
    container_start, container_end = container_span
    volume_start, volume_end = volume_span
    locator_start, locator_end = locator_span
    if not (
        0 < container_start < container_end <= volume_start < volume_end
        <= locator_start < locator_end
    ):
        return False

    title_occurrences = list(re.finditer(re.escape(cited_title), raw, re.IGNORECASE))
    if len(title_occurrences) != 1:
        return False
    title_start, title_end = title_occurrences[0].span()
    if not (
        title_start < title_end <= container_start
        and re.fullmatch(r"[\s.\)\]\}\"'’”»]*", raw[title_end:container_start])
    ):
        return False
    if not _has_structurally_titled_article_coordinates(ref) and not (
        _crossref_year_before_volume_tuple_is_closed(
            ref, raw, title_start, container_span, volume_span, locator_span,
            locator_kind,
        )
    ):
        return False

    matched_author = _crossref_first_author(msg)
    cited_author = (ref.get("first_author") or "").casefold() or _first_author_key(raw)
    matched_year = _crossref_year(msg)
    try:
        cited_year = int(ref.get("year"))
    except (TypeError, ValueError):
        return False
    if (
        not cited_author or not matched_author
        or _fold_author(cited_author) != _fold_author(matched_author)
        or matched_year != cited_year
        or not isinstance(msg.get("volume"), str) or not msg["volume"].strip()
    ):
        return False

    profile = _metadata_match_profile(ref, msg, native_title)
    if (
        profile.get("author_match") is not True
        or profile.get("year_match") is not True
        or profile.get("ordinal_conflict") is True
        or profile.get("metadata_conflict") is True
    ):
        return False
    comparisons = profile.get("coordinate_comparisons") or ()
    if len(comparisons) != len(coordinates):
        return False
    by_kind: dict[str, list[dict]] = {}
    for comparison in comparisons:
        if not isinstance(comparison, dict):
            return False
        kind = comparison.get("kind")
        if (
            comparison.get("status") != "match"
            or not isinstance(kind, str)
            or _coordinate_comparison_value(kind, comparison.get("cited_value"))
            != _coordinate_comparison_value(kind, comparison.get("matched_value"))
        ):
            return False
        by_kind.setdefault(kind, []).append(comparison)
    required_kinds = {"container", "volume", locator_kind}
    return (
        required_kinds <= by_kind.keys()
        and all(len(by_kind.get(kind, ())) == 1 for kind in required_kinds)
        and all(len(by_kind.get(kind, ())) == len(rows)
                for kind, rows in rows_by_kind.items())
    )

def _crossref_year_before_volume_tuple_is_closed(
    ref: dict,
    raw: str,
    title_start: int,
    container_span: tuple[int, int],
    volume_span: tuple[int, int],
    locator_span: tuple[int, int],
    locator_kind: str,
) -> bool:
    """Close the cited title and one year-before-volume page-range tuple.

    This supports the source form ``Journal 1978;57:70-87 (URL)`` that the
    shared structural-title helper's terminal-year grammar does not cover.
    All boundary text remains literal and closed; it is not a general citation
    parser.
    """
    year = ref.get("year")
    if type(year) is not int or locator_kind != "article_page_range":
        return False

    # The raw form has one surname followed by undotted initials (``Trauner
    # JB.``). Keep this fallback narrow and source-closed; the normal tuple
    # path above continues to reuse the shared initialized-author recognizer.
    author_head = re.fullmatch(
        r"\s*(?P<family>[A-Z][^\W\d_][\w'’.-]*)\s+"
        r"(?:[A-Z](?:-[A-Z])?|[A-Z]{2,4})\.?\s*",
        raw[:title_start],
    )
    if author_head is None:
        return False

    container_end = container_span[1]
    volume_start, volume_end = volume_span
    locator_start, locator_end = locator_span
    source_year = re.fullmatch(
        r"\s+(?P<year>(?:18|19|20)\d{2})\s*;\s*",
        raw[container_end:volume_start],
    )
    if (
        source_year is None
        or int(source_year.group("year")) != year
        or not re.fullmatch(r"\s*:\s*", raw[volume_end:locator_start])
    ):
        return False

    # A single terminal URL is retained for the JSTOR form; other trailing
    # prose or a second citation unit cannot be mistaken for part of this tuple.
    return re.fullmatch(
        r"\s*(?:\(\s*https?://[^()\s]+\s*\))?\.?\s*",
        raw[locator_end:],
        re.IGNORECASE,
    ) is not None

def _crossref_terminal_numeric_title_range_result_supported(
    ref: dict, result: dict,
) -> bool:
    """Rebuild strict Crossref native evidence carried by a resolved result."""
    if (
        not isinstance(ref, dict) or not isinstance(result, dict)
        or result.get("status") != "resolved"
        or result.get("via") != "crossref_metadata"
        or result.get("resolution_basis") != "metadata_search"
        or ref.get("doi")
        or not isinstance(result.get("matched_title"), str)
    ):
        return False
    profile = result.get("metadata_match")
    if not isinstance(profile, dict) or not isinstance(
        profile.get("coordinate_comparisons"), list,
    ):
        return False
    matched_author = profile.get("matched_first_author")
    matched_year = profile.get("matched_year")
    matched_venue = profile.get("matched_venue")
    candidate_msg = {
        "type": result.get("work_type"),
        "title": [result["matched_title"]],
        "author": [{"family": matched_author}] if isinstance(matched_author, str) else [],
        "published": {"date-parts": [[matched_year]]},
        "container-title": [matched_venue] if isinstance(matched_venue, str) else [],
    }
    fields = {
        "container": "container-title", "volume": "volume", "issue": "issue",
        "article_page_range": "page", "article_number": "article-number",
        "article_locator": "page", "elocator": "article-number",
    }
    for comparison in profile.get("coordinate_comparisons") or ():
        if not isinstance(comparison, dict):
            continue
        field = fields.get(comparison.get("kind"))
        if field:
            value = comparison.get("matched_value")
            candidate_msg[field] = [value] if field == "container-title" else value

    recomputed_profile = _metadata_match_profile(
        ref, candidate_msg, result["matched_title"],
    )
    profile_fields = (
        "title_overlap", "score", "author_match", "matched_first_author",
        "cited_first_author", "year_match", "matched_year", "matched_venue",
        "venue_overlap", "coordinate_comparisons", "ordinal_conflict",
        "metadata_conflict",
    )
    return (
        all(
            recomputed_profile.get(field) == profile.get(field)
            for field in profile_fields
        )
        and _crossref_terminal_numeric_title_range_identity_supported(
            ref, candidate_msg,
        )
    )

def is_same_work_correction_shape(
    ref: dict, msg: dict, matched_title: str | None, profile: dict | None = None,
) -> bool:
    """Whether a candidate has the non-author dimensions of the narrow recovery."""
    cited_title = ref.get("title")
    cited_tokens = _sources._tokens(cited_title) if isinstance(cited_title, str) else set()
    matched_tokens = _sources._tokens(matched_title)
    if len(cited_tokens) < 8 or not matched_tokens:
        return False
    cited_coverage = len(cited_tokens & matched_tokens) / len(cited_tokens)
    matched_coverage = len(cited_tokens & matched_tokens) / len(matched_tokens)
    profile = profile or _metadata_match_profile(ref, msg, matched_title)
    comparisons = {item["kind"]: item for item in profile.get("coordinate_comparisons") or ()}
    return bool(
        cited_coverage >= 0.85 and matched_coverage >= 0.60
        and profile.get("year_match") is True
        and comparisons.get("volume", {}).get("status") == "match"
        and comparisons.get("container", {}).get("status") != "mismatch"
        and profile.get("ordinal_conflict") is not True
    )

def is_unique_same_work_correction_candidate(
    ref: dict, msg: dict, matched_title: str | None, profile: dict | None = None,
) -> bool:
    """Narrow recovery rule for a unique, Crossref-backed corrupted citation."""
    profile = profile or _metadata_match_profile(ref, msg, matched_title)
    if not is_same_work_correction_shape(ref, msg, matched_title, profile):
        return False
    surnames = _explicit_preyear_surnames(ref)
    families = [
        _fold_author(str(author.get("family") or ""))
        for author in msg.get("author") or () if isinstance(author, dict)
    ]
    return bool(
        len(surnames) >= 2
        and all(any(_author_names_equivalent(surname, family) for family in families) for surname in surnames)
    )

def _canonical_link_host(url: str | None) -> str:
    host = (urllib.parse.urlparse(str(url or "")).netloc or "").strip().lower()
    if host.startswith("www."):
        host = host[4:]
    return host.split(":", 1)[0]

_METADATA_CANONICAL_HOSTS = (
    "arxiv.org",
    "aclanthology.org",
    "aclweb.org",
    "papers.nips.cc",
    "proceedings.neurips.cc",
    "openaccess.thecvf.com",
    "jmlr.org",
    "jmlr.csail.mit.edu",
    "cdn.aaai.org",
    "ronan.collobert.com",
    "sferics.idsia.ch",
    "pmc.ncbi.nlm.nih.gov",
    "europepmc.org",
)

def _metadata_has_canonical_host(result: dict) -> bool:
    canonical_hosts = set(_METADATA_CANONICAL_HOSTS)
    try:
        from .. import provider_config
        canonical_hosts.update(provider_config.provider_canonical_hosts())
    except (ImportError, AttributeError):
        pass
    for link in result.get("fulltext_links") or []:
        host = _canonical_link_host(link.get("url"))
        if any(host == item or host.endswith(f".{item}") for item in canonical_hosts):
            return True
    return False

def _aggregate_metadata_identity_signals(
    result: dict,
    attempts: list[dict] | None = None,
) -> dict[str, bool]:
    """Aggregate corroborating metadata signals across attempts for the same work.

    Some providers expose venue corroboration while others expose canonical full-text
    hosts. When multiple providers independently converge on the same matched title,
    the abbreviated-title guard should be allowed to combine those independent signals
    instead of judging only the final winner in isolation.
    """
    matched_title = result.get("matched_title")
    candidates = [result]
    for attempt in attempts or []:
        if attempt is result or attempt.get("status") != "resolved":
            continue
        if not _same_work_title_match(matched_title, attempt.get("matched_title")):
            continue
        candidates.append(attempt)

    author_match = False
    venue_match = False
    canonical_host = False
    for candidate in candidates:
        mm = candidate.get("metadata_match") or {}
        author_match = author_match or mm.get("author_match") is True
        venue_match = venue_match or (mm.get("venue_overlap") or 0.0) >= 0.50
        canonical_host = canonical_host or _metadata_has_canonical_host(candidate)
    return {
        "author_match": author_match,
        "venue_match": venue_match,
        "canonical_host": canonical_host,
    }

def _raw_full_title_has_independent_coordinate_support(
    ref: dict, matched_title: str | None, metadata_match: dict | None,
) -> bool:
    """Whether a longer matched title is printed in raw text and independently verified.

    This only repairs a title field that ends at a printed prefix: the complete
    candidate must continue that prefix in order and appear before the cited
    container span. Exact author/year, volume, and article-locator agreement are
    required, and any coordinate conflict keeps the ordinary guard in force.
    """
    if not isinstance(metadata_match, dict):
        return False
    if metadata_match.get("author_match") is not True or metadata_match.get("year_match") is not True:
        return False

    raw = ref.get("raw_entry")
    cited_title = _article_title_candidate(ref)
    candidate_tokens_for_citation, cited_tokens = _raw_title_proof_pair_tokens(
        matched_title, cited_title,
    )
    if (
        not isinstance(raw, str)
        or not raw
        or not cited_tokens
        or len(candidate_tokens_for_citation) <= len(cited_tokens)
        or candidate_tokens_for_citation[:len(cited_tokens)] != cited_tokens
    ):
        return False

    container_span = _source_spanned_coordinate(ref, "container", raw)
    if container_span is None:
        return False
    container_start, _container_end = container_span
    candidate_tokens, raw_tokens = _raw_title_proof_pair_tokens(
        matched_title, raw[:container_start],
    )
    cited_tokens_in_raw, _raw_prefix_tokens = _raw_title_proof_pair_tokens(
        cited_title, raw[:container_start],
    )
    prefix_starts = [
        start
        for start in range(len(raw_tokens) - len(cited_tokens_in_raw) + 1)
        if raw_tokens[start:start + len(cited_tokens_in_raw)] == cited_tokens_in_raw
    ]
    if len(prefix_starts) != 1:
        return False
    title_start = prefix_starts[0]
    if raw_tokens[title_start:title_start + len(candidate_tokens)] != candidate_tokens:
        return False

    comparisons = metadata_match.get("coordinate_comparisons")
    if not isinstance(comparisons, list) or any(
        not isinstance(item, dict) or item.get("status") == "mismatch"
        for item in comparisons
    ):
        return False
    if not any(
        item.get("kind") == "volume" and item.get("status") == "match"
        for item in comparisons
    ):
        return False
    locator_kinds = {"article_page_range", "article_number", "article_locator", "elocator"}
    return any(
        item.get("kind") in locator_kinds and item.get("status") == "match"
        for item in comparisons
    )

def _abbreviated_title_guard(
    ref: dict,
    result: dict | None,
    attempts: list[dict] | None = None,
) -> dict | None:
    if not result or result.get("status") != "resolved":
        return result
    if result.get("resolution_basis") != "metadata_search":
        return result
    cited_title = _article_title_candidate(ref)
    matched_title = result.get("matched_title")
    if not cited_title or not matched_title:
        return result
    cited_tokens = _abbreviated_title_tokens(cited_title)
    matched_tokens = _abbreviated_title_tokens(matched_title)
    if not cited_tokens or not matched_tokens:
        return result
    abbreviated = (
        len(cited_tokens) <= ABBREVIATED_TITLE_MAX_TOKENS
        and cited_tokens < matched_tokens
    )
    if not abbreviated:
        return result
    if _raw_full_title_has_independent_coordinate_support(
        ref, matched_title, result.get("metadata_match"),
    ):
        return result
    signals = _aggregate_metadata_identity_signals(result, attempts)
    exact_title = _titles_exactly_match(cited_title, matched_title)
    venue_match = signals["venue_match"]
    canonical_host = signals["canonical_host"]
    author_match = signals["author_match"]
    if author_match and (exact_title or venue_match or canonical_host):
        return result
    guarded = dict(result)
    guarded["status"] = "unverified"
    guarded["reason"] = (
        "abbreviated cited title matched a longer work without enough independent "
        "identity signal; title-only related-work match downgraded to unverified"
    )
    guarded["existence_confidence"] = "low"
    guarded["title_guard"] = "abbreviated_title"
    return guarded
