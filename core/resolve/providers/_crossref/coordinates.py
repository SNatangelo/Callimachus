# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref registered and titleless coordinate details and native venue composition."""
from __future__ import annotations

import hashlib
import re
import unicodedata

from ... import matching as _matching
from .._issue_common import coordinate as _coordinate


_TITLELESS_NATIVE_VENUE_COMPOSITION_RULE = "ordered_native_primary_short_tokens_v1"


def _titleless_coordinate_details(ref: dict) -> tuple[str, int, str, str, str] | None:
    """Return the source-proved author/year/volume/full-locator tuple."""
    if (
        not isinstance(ref, dict)
        or ref.get("doi")
        or (isinstance(ref.get("title"), str) and ref["title"].strip())
        or ref.get("source_type") not in {"article", "unknown"}
        or ref.get("source_kind") not in {"article_like", "unknown"}
        or not _matching.coordinates._has_structurally_titleless_article_coordinates(ref)
    ):
        return None
    raw = ref.get("raw_entry")
    year = ref.get("year")
    if not isinstance(raw, str) or type(year) is not int:
        return None
    coordinates = [
        row for row in ref.get("cited_coordinates") or ()
        if isinstance(row, dict)
    ]
    containers = [row for row in coordinates if row.get("kind") == "container"]
    volumes = [row for row in coordinates if row.get("kind") == "volume"]
    locators = [
        row for row in coordinates
        if row.get("kind") in {
            "article_page_range", "elocator", "article_number", "article_locator",
        }
    ]
    if (
        len(containers) != 1 or len(volumes) != 1 or len(locators) != 1
        or locators[0].get("kind") not in {
            "article_page_range", "elocator", "article_number",
        }
    ):
        return None
    for row in (containers[0], volumes[0], locators[0]):
        if _matching.coordinates._source_spanned_coordinate(ref, row["kind"], raw) is None:
            return None
        if not isinstance(row.get("normalized_value"), str) or not row["normalized_value"].strip():
            return None
    author = _matching.authors._first_author_key(raw)
    if not author:
        return None
    return (
        author,
        year,
        volumes[0]["normalized_value"],
        locators[0]["normalized_value"],
        locators[0]["kind"],
    )


def _registered_titled_coordinate_details(
    ref: dict,
) -> tuple[str, int, str, str, str] | None:
    """Return a source-proved titled article tuple for the opt-in NLM route."""
    if (
        not isinstance(ref, dict)
        or ref.get("doi")
        or not isinstance(ref.get("title"), str)
        or not ref["title"].strip()
        or ref.get("source_type") not in {"article", "unknown"}
        or ref.get("source_kind") not in {"article_like", "unknown"}
        or not _matching.coordinates._has_structurally_titled_article_coordinates(ref)
    ):
        return None
    raw = ref.get("raw_entry")
    year = ref.get("year")
    if not isinstance(raw, str) or type(year) is not int:
        return None
    coordinates = [
        row for row in ref.get("cited_coordinates") or ()
        if isinstance(row, dict)
    ]
    containers = [row for row in coordinates if row.get("kind") == "container"]
    volumes = [row for row in coordinates if row.get("kind") == "volume"]
    locators = [
        row for row in coordinates
        if row.get("kind") in {
            "article_page_range", "elocator", "article_number", "article_locator",
        }
    ]
    if (
        len(containers) != 1 or len(volumes) != 1 or len(locators) != 1
        or locators[0].get("kind") not in {
            "article_page_range", "elocator", "article_number",
        }
    ):
        return None
    for row in (containers[0], volumes[0], locators[0]):
        if _matching.coordinates._source_spanned_coordinate(ref, row["kind"], raw) is None:
            return None
        if not isinstance(row.get("normalized_value"), str) or not row["normalized_value"].strip():
            return None
    author = _matching.authors._first_author_key(raw)
    if not author:
        return None
    return (
        author,
        year,
        volumes[0]["normalized_value"],
        locators[0]["normalized_value"],
        locators[0]["kind"],
    )


def _normalized_crossref_issns(value: object) -> tuple[str, ...]:
    from core.resolve.journal_authority import normalize_issn

    if not isinstance(value, list):
        return ()
    return tuple(sorted({
        normalized for item in value
        if (normalized := normalize_issn(item)) is not None
    }))


_DOTTED_UPPER_INITIALISM = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Z]\s*\.\s*){2,}(?![A-Za-z0-9])"
)


def _coordinate_venue_key(value: object) -> str:
    """Normalize native container keys, preserving closed dotted initialisms."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = _DOTTED_UPPER_INITIALISM.sub(
        lambda match: "".join(re.findall(r"[A-Z]", match.group(0))), text,
    )
    text = unicodedata.normalize("NFKD", text).casefold()
    specialized_key = " ".join(
        "".join(char if char.isalnum() else " " for char in text).split()
    )
    return _matching.coordinates._coordinate_comparison_value("container", specialized_key)


def _titleless_coordinate_venue_alias(ref: dict, msg: dict) -> str | None:
    """Return a literal primary/short-container venue match, or None."""
    cited = _coordinate(ref, "container")
    venues = msg.get("container-title")
    candidate = venues[0] if isinstance(venues, list) and venues else None
    if not isinstance(cited, str) or not cited.strip() or not isinstance(candidate, str) or not candidate.strip():
        return None
    if _coordinate_venue_key(cited) == _coordinate_venue_key(candidate):
        return ""
    short_titles = msg.get("short-container-title")
    if not isinstance(short_titles, list):
        return None
    for alias in short_titles:
        if isinstance(alias, str) and alias.strip() and (
            _coordinate_venue_key(cited) == _coordinate_venue_key(alias)
        ):
            return alias.strip()
    return None


def _titleless_coordinate_venue_matches(ref: dict, msg: dict) -> bool:
    return _titleless_coordinate_venue_alias(ref, msg) is not None


def _ordered_native_venue_composition_witness(
    ref: dict, msg: dict, source_span: tuple[int, int],
) -> dict | None:
    """Prove an ordered source venue from one native primary/short title pair."""
    if not isinstance(msg, dict):
        return None
    raw = ref.get("raw_entry")
    venues = msg.get("container-title")
    short_titles = msg.get("short-container-title")
    if (
        not isinstance(raw, str)
        or not isinstance(venues, list) or len(venues) != 1
        or not isinstance(short_titles, list) or len(short_titles) != 1
    ):
        return None
    primary, short = venues[0], short_titles[0]
    if (
        not isinstance(primary, str) or not primary.strip()
        or not isinstance(short, str) or not short.strip()
    ):
        return None
    source_start, source_end = source_span
    source_value = raw[source_start:source_end]
    cited_tokens = _coordinate_venue_key(source_value).split()
    primary_tokens = _coordinate_venue_key(primary).split()
    short_tokens = _coordinate_venue_key(short).split()
    if (
        len(cited_tokens) < 2
        or len(cited_tokens) != len(primary_tokens)
        or len(cited_tokens) != len(short_tokens)
    ):
        return None
    primary_contribution = False
    short_contribution = False
    for cited, native_primary, native_short in zip(
        cited_tokens, primary_tokens, short_tokens,
    ):
        if cited != native_primary and cited != native_short:
            return None
        if cited == native_primary and native_primary != native_short:
            primary_contribution = True
        if cited == native_short and native_short != native_primary:
            short_contribution = True
    if not primary_contribution or not short_contribution:
        return None
    cited_coordinate = _coordinate(ref, "container")
    if (
        not isinstance(cited_coordinate, str)
        or _coordinate_venue_key(cited_coordinate) != " ".join(cited_tokens)
    ):
        return None
    return {
        "rule": _TITLELESS_NATIVE_VENUE_COMPOSITION_RULE,
        "raw_entry_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "native_primary": primary.strip(),
        "native_short": short.strip(),
    }


def _titleless_native_venue_composition_witness(
    ref: dict, msg: dict,
) -> dict | None:
    """Prove a source venue for the existing typed titleless-coordinate route."""
    if (
        not isinstance(msg, dict)
        or _titleless_coordinate_details(ref) is None
        or _titleless_coordinate_venue_alias(ref, msg) is not None
    ):
        return None
    raw = ref.get("raw_entry")
    source_span = (
        _matching.coordinates._source_spanned_coordinate(ref, "container", raw)
        if isinstance(raw, str) else None
    )
    if source_span is None:
        return None
    return _ordered_native_venue_composition_witness(ref, msg, source_span)
