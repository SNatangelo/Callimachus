#!/usr/bin/env python3
# core/resolve/decision_doi_relation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Discovered-DOI citation-unit relation gates and identity withholding."""

from __future__ import annotations

import re

try:
    from .decision_lookup import _resolve_module
    from .decision_published_unit import (
        _has_published_journal_unit,
        _has_source_spanned_titled_journal_unit,
    )
except ImportError:  # direct execution fallback
    from resolve.decision_lookup import _resolve_module
    from resolve.decision_published_unit import (
        _has_published_journal_unit,
        _has_source_spanned_titled_journal_unit,
    )


def _actionable_doi_metadata_conflicts(ref: dict, result: dict) -> tuple[str, ...]:
    """Hard conflicts only when title search actually discovered a DOI."""
    resolve_mod = _resolve_module()
    if not resolve_mod._result_doi(result):
        return ()
    profile = result.get("metadata_match") or {}
    conflicts = []
    if (
        profile.get("cited_first_author")
        and profile.get("matched_first_author")
        and profile.get("author_match") is False
    ):
        conflicts.append("author")
    if (
        ref.get("year") is not None
        and profile.get("matched_year") is not None
        and profile.get("year_match") is False
        and profile.get("year_mismatch_plausible") is not True
    ):
        conflicts.append("year")
    venue_overlap = profile.get("venue_overlap")
    if isinstance(venue_overlap, (int, float)):
        if venue_overlap < 0.50:
            conflicts.append("venue")
    elif _explicit_container_mismatch(profile):
        # A short journal name has no computable venue overlap; the typed
        # container comparison still states a definite contradiction.
        conflicts.append("venue")
    return tuple(conflicts)


def _explicit_container_mismatch(profile: dict) -> bool:
    rows = [
        row for row in profile.get("coordinate_comparisons") or ()
        if isinstance(row, dict) and row.get("kind") == "container"
    ]
    matched = rows[0].get("matched_value") if len(rows) == 1 else None
    return bool(
        len(rows) == 1 and rows[0].get("status") == "mismatch"
        and isinstance(matched, str) and matched.strip()
    )


_LEGAL_ANCHOR_PATTERNS = (
    # Case dockets have a closed issuer plus a structural case number.  A bare
    # number is deliberately not an anchor: it occurs in ordinary prose and
    # cannot establish that a metadata record is the cited legal instrument.
    re.compile(
        r"\b(?:ICSID|UNCITRAL)\s+(?:Case\s+)?No\.?\s*"
        r"[A-Z]{2,8}\s*/\s*\d{1,4}\s*/\s*\d{1,4}\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bCase\s+No\.?\s*[A-Z0-9][A-Z0-9./-]{2,}\b", re.IGNORECASE),
    # Reporters and treaty series are positional identifiers, not title words.
    re.compile(
        r"\b\d{1,4}\s+(?:U\.?\s*S\.?|S\.?\s*Ct\.?|"
        r"F\.?\s*(?:Supp\.?\s*)?(?:\d+d|App'?x)|"
        r"L\.?\s*Ed\.?\s*(?:2d|3d)|I\.?\s*C\.?\s*J\.?|E\.?\s*C\.?\s*R\.?)\s+\d{1,5}\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b\d{1,4}\s+(?:U\.?\s*N\.?\s*T\.?\s*S\.?|"
        r"T\.?\s*S\.?|Consol\.?\s*T\.?\s*S\.?)\s+\d{1,5}\b",
        re.IGNORECASE,
    ),
)
_MONOGRAPH_WORK_TYPES = {"book", "edited-book", "monograph"}
_STRICT_IN_CONTAINER_RE = re.compile(
    r"\bIn:\s*([^.;]{3,200})\.\s*"
    r"(?:(?:[A-Z][^.:;]{1,80}:\s*[^.;]{1,120}\.)|(?:\(?\d{4}\)?\.))?\s*$",
    re.IGNORECASE,
)
_TERMINAL_VOLUME_SUFFIX_RE = re.compile(
    r"(?:\s*(?:[-‐‑‒–—]\s*|\b(?:vol(?:ume)?|tome|band|part)\.?\s+))"
    r"(?P<number>[A-Za-z0-9]+)\s*$",
    re.IGNORECASE,
)
_ROMAN_NUMERAL_RE = re.compile(
    r"(?=.+$)M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$",
    re.IGNORECASE,
)


def _relation_key(value: object) -> str:
    """Closed comparison key for structural anchors and titles."""
    return " ".join(re.findall(r"[\w]+", str(value or "").casefold()))


def _citation_legal_anchor(raw_entry: object) -> str | None:
    raw = str(raw_entry or "")
    for pattern in _LEGAL_ANCHOR_PATTERNS:
        match = pattern.search(raw)
        if match:
            return match.group(0)
    return None


def _candidate_metadata_text(result: dict, validation: dict) -> str:
    """Only textual metadata returned by the candidate or DOI authority."""
    values = (
        result.get("matched_title"),
        result.get("abstract"),
        validation.get("matched_title"),
        validation.get("abstract"),
    )
    return " ".join(str(value) for value in values if isinstance(value, str))


def _strict_in_container(raw_entry: object) -> str | None:
    match = _STRICT_IN_CONTAINER_RE.search(str(raw_entry or ""))
    return match.group(1).strip() if match else None


def _is_structural_volume_number(value: str) -> bool:
    return value.isdecimal() or bool(_ROMAN_NUMERAL_RE.fullmatch(value))


def _container_title_compatible(candidate_title: object, container: object) -> bool:
    """Compare a container exactly, allowing only a terminal volume suffix."""
    container_key = _relation_key(container)
    candidate_key = _relation_key(candidate_title)
    if not container_key or not candidate_key:
        return False
    if candidate_key == container_key:
        return True
    candidate = str(candidate_title or "")
    suffix = _TERMINAL_VOLUME_SUFFIX_RE.search(candidate)
    if not suffix or not _is_structural_volume_number(suffix.group("number")):
        return False
    return _relation_key(candidate[:suffix.start()]) == container_key


def _discovered_doi_relation(
    ref: dict,
    result: dict,
    validation: dict,
) -> tuple[str, str] | None:
    """Return a proven DOI/citation-unit incompatibility or inconclusiveness.

    This runs only after Crossref has established that a DOI exists.  It does
    not reinterpret work types globally: legal instruments require their own
    citation-derived anchor, while a chapter-shaped citation is withheld only
    for the closed ``In:`` container substitution shape.
    """
    if ref.get("source_kind") == "legal_instrument":
        anchor = _citation_legal_anchor(ref.get("raw_entry"))
        if not anchor:
            return (
                "inconclusive",
                "legal citation has no structural anchor for discovered DOI admission",
            )
        anchor_key = _relation_key(anchor)
        candidate_key = _relation_key(_candidate_metadata_text(result, validation))
        if f" {anchor_key} " not in f" {candidate_key} ":
            return (
                "inconclusive",
                "candidate metadata does not contain the citation legal anchor",
            )

    container = _strict_in_container(ref.get("raw_entry"))
    cited_title = ref.get("title")
    candidate_title = validation.get("matched_title") or result.get("matched_title")
    candidate_type = str(
        validation.get("work_type") or result.get("work_type") or ""
    ).casefold()
    if (
        container
        and isinstance(cited_title, str)
        and cited_title.strip()
        and candidate_type in _MONOGRAPH_WORK_TYPES
        and _container_title_compatible(candidate_title, container)
        and _relation_key(candidate_title) != _relation_key(cited_title)
    ):
        return (
            "incompatible",
            "candidate is the strict In: container, not the citation-owned chapter",
        )

    direct_work_type = re.sub(
        r"[\s_]+", "-", str(validation.get("work_type") or "").strip().casefold(),
    )
    source_type = str(ref.get("source_type") or "").strip().casefold()
    source_kind = str(ref.get("source_kind") or "").strip().casefold()
    journal_unit = (
        direct_work_type in {"book-chapter", "posted-content"}
        and source_type in {"article", "unknown"}
        and source_kind in {"article_like", "unknown"}
        and _has_source_spanned_titled_journal_unit(ref)
    )
    # Posted content never carries the cited journal coordinates: any
    # source-spanned published journal unit (Vancouver, APA, IEEE, ... as well
    # as the titled layouts) withholds it.
    if direct_work_type == "posted-content" and (
        journal_unit
        or (
            source_type in {"article", "unknown"}
            and source_kind in {"article_like", "unknown"}
            and _has_published_journal_unit(ref)
        )
    ):
        return (
            "incompatible",
            "candidate is posted content rather than the source-spanned journal article",
        )
    if (
        direct_work_type == "book-chapter"
        and journal_unit
    ):
        coordinates = [
            item for item in ref.get("cited_coordinates") or ()
            if isinstance(item, dict) and item.get("kind") == "container"
        ]
        profile = validation.get("metadata_match")
        comparisons = [
            item for item in (profile or {}).get("coordinate_comparisons") or ()
            if isinstance(item, dict) and item.get("kind") == "container"
        ] if isinstance(profile, dict) else []
        if len(coordinates) == 1 and len(comparisons) == 1:
            cited_container = coordinates[0].get("normalized_value")
            comparison = comparisons[0]
            matched_container = comparison.get("matched_value")
            if (
                isinstance(cited_container, str)
                and cited_container.strip()
                and comparison.get("status") == "mismatch"
                and comparison.get("cited_value") == cited_container
                and isinstance(matched_container, str)
                and matched_container.strip()
            ):
                cited_key = _relation_key(cited_container)
                matched_key = _relation_key(matched_container)
                if cited_key and matched_key and matched_key != cited_key:
                    return (
                        "incompatible",
                        "candidate is a book chapter in a different container than the "
                        "source-spanned journal article",
                    )
    return None


def _withhold_discovered_doi_promotion(
    result: dict,
    doi: str,
    *,
    relation: str,
    reason: str,
) -> dict:
    """Keep a validated DOI auditable without admitting it as the citation."""
    return _withhold_metadata_candidate_identity(
        result,
        doi=doi,
        reason=(
            f"DOI exists but citation-unit relation is {relation}; "
            f"identifier promotion withheld: {reason}"
        ),
    )


def _withhold_metadata_candidate_identity(
    result: dict,
    *,
    doi: str | None = None,
    reason: str,
) -> dict:
    """Keep a metadata candidate auditable while clearing operative identity."""
    guarded = dict(result)
    identifier = guarded.get("resolved_identifier")
    observation = guarded.get("published_edition_observation")
    alternate_pdf_admission = (
        isinstance(identifier, dict)
        and identifier.get("validated_via")
        == "datacite:publisher_linked_pdf_relation"
    ) or (
        isinstance(observation, dict)
        and observation.get("binding_basis")
        == "publisher_linked_pdf_alternate_title"
    )
    for field in (
        "abstract",
        "fulltext_links",
        "auxiliary_fulltext_links",
        "doi",
        "identifiers",
        "resolved_identifier",
    ):
        guarded.pop(field, None)
    if alternate_pdf_admission:
        guarded.pop("published_edition_observation", None)
        guarded.pop("published_edition_payloads", None)
    guarded["status"] = "unverified"
    guarded["existence_confidence"] = "low"
    candidate_identifiers = dict(guarded.pop("candidate_identifiers", {}) or {})
    if doi:
        candidate_identifiers["doi"] = doi
    if candidate_identifiers:
        guarded["candidate_identifiers"] = candidate_identifiers
    guarded["reason"] = reason
    return guarded
