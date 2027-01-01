#!/usr/bin/env python3
# core/resolve/adjudication_coordinate_refutations.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identifier, coordinate, year and preprint-claim refutation rules for bibliographic adjudication."""

from __future__ import annotations

from .matching.authors import (_author_names_equivalent, _author_names_may_match, _fold_author)
from typing import (Any)
import re
from .adjudication_doi import _normalized_doi
from .matching.coordinates import _coordinate_value
from .matching.coordinate_occupant import cites_page_range

# Occupancy adapters that, for a citation without an issue, report an occupant
# only after their complete year inventory shows the volume paginated
# continuously across issues.
_PAGINATION_PROVING_OCCUPANCY_VIAS = frozenset({"crossref_coordinate_occupancy"})
_OCCUPANCY_LOCATOR_KINDS = ("article_page_range", "elocator", "article_number", "article_locator")


def occupancy_accusation_supported(ref: dict[str, Any], via: str) -> bool:
    """Whether a positive coordinate occupant may refute what the citation declares.

    A citation giving only a first page never does: several pieces (letters,
    abstracts, a correction) can start on one page and a database may index
    only one of them. A citation without an issue does only through an
    adapter that proved the volume paginated continuously (PubMed cannot):
    where each issue restarts its pages, the cited pages may lie in any issue.
    """
    kind = next((kind for kind in _OCCUPANCY_LOCATOR_KINDS if _coordinate_value(ref, kind)), None)
    if kind is None:
        return False
    if kind in {"article_page_range", "article_locator"} and not cites_page_range(
        _coordinate_value(ref, kind),
    ):
        return False
    if kind in {"elocator", "article_number"} and re.fullmatch(
        r"[a-df-z]\d+", str(_coordinate_value(ref, kind)).strip().casefold(),
    ):
        # A letter-prefixed single page ("S110", "A323") is a printed first
        # page in a supplement or lettered section, not a unique e-locator.
        return False
    return bool(_coordinate_value(ref, "issue")) or via in _PAGINATION_PROVING_OCCUPANCY_VIAS


def has_unresolved_identity_attempt(attempts: list[dict[str, Any]] | None) -> bool:
    """Return whether an identity check, rather than optional enrichment, failed."""
    return any(
        isinstance(attempt, dict)
        and attempt.get("status") == "unresolved"
        and attempt.get("enrichment_only") is not True
        for attempt in attempts or ()
    )


def _declared_identifier(ref: dict[str, Any]) -> tuple[str | None, str | None]:
    for field in ("doi", "pmid", "isbn"):
        value = ref.get(field)
        if value not in (None, ""):
            return field, str(value)
    return None, None


def _coordinate_refutations(
    metadata_match: dict[str, Any] | None,
    *,
    source: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for comparison in (metadata_match or {}).get("coordinate_comparisons") or ():
        if comparison.get("status") != "mismatch":
            continue
        out.append({
            "kind": "coordinate_mismatch",
            "field": comparison["kind"],
            "cited_value": comparison["cited_value"],
            "observed_value": comparison.get("matched_value"),
            "source": source,
            "basis": "locked candidate metadata contradicts the cited coordinate",
        })
    return out


def _is_repository_citation_label(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    label = re.sub(r"\s+", " ", value).strip().casefold()
    return re.fullmatch(
        r"(?:arxiv(?:\s+preprint)?(?:\.org)?|corr|computing research repository)"
        r"(?:\s*[,:(]\s*(?:abs(?:tract)?[/ :]*\s*)?.*)?",
        label,
    ) is not None


def _citation_claims_publication_unit(ref: dict[str, Any]) -> bool:
    """Recognize a cited publication unit without requiring closed coordinates."""
    for field in ("booktitle", "journal", "container_title", "container", "venue"):
        value = ref.get(field)
        if isinstance(value, str) and value.strip() and not _is_repository_citation_label(value):
            return True
        if isinstance(value, (list, tuple)) and any(
            isinstance(item, str) and item.strip()
            and not _is_repository_citation_label(item)
            for item in value
        ):
            return True

    publication_coordinates = {
        "container", "volume", "issue", "article_page_range", "article_locator",
        "article_number", "elocator", "chapter_page_range", "chapter_locator",
    }
    if any(
        isinstance(row, dict) and row.get("kind") in publication_coordinates
        for row in ref.get("cited_coordinates") or ()
    ):
        return True

    raw_entry = ref.get("raw_entry")
    if isinstance(raw_entry, str):
        try:
            from core.parse.bibtex_fields import _read_closed_bibtex_fields
        except ImportError:  # direct execution fallback
            from parse.bibtex_fields import _read_closed_bibtex_fields
        fields = _read_closed_bibtex_fields(raw_entry)
        for field in ("booktitle", "journal"):
            value = fields.get(field) if isinstance(fields, dict) else None
            parts = getattr(value, "parts", ())
            if any(
                isinstance(part, str) and part.strip()
                and not _is_repository_citation_label(part)
                for part in parts
            ):
                return True
    return False


def _source_bound_arxiv_v1_is_cited(
    ref: dict[str, Any],
    result: dict[str, Any],
    metadata_match: dict[str, Any],
    *,
    source: str,
) -> bool:
    if source != "arxiv_search" or _citation_claims_publication_unit(ref):
        return False
    try:
        from .providers import arxiv as arxiv_provider
    except ImportError:  # direct execution fallback
        from providers import arxiv as arxiv_provider
    cited_arxiv_id = arxiv_provider._arxiv_id_from_doi(
        _normalized_doi(ref.get("doi")),
    )
    if not cited_arxiv_id or re.search(r"v1$", cited_arxiv_id, re.IGNORECASE) is None:
        return False
    matched_year = metadata_match.get("matched_year")
    for link in result.get("fulltext_links") or ():
        if not isinstance(link, dict) or link.get("content_version") != "preprint":
            continue
        context = link.get("identity_context")
        identifiers = context.get("identifiers") if isinstance(context, dict) else None
        if (
            isinstance(context, dict)
            and context.get("provider") == source
            and context.get("canonical_host") is True
            and isinstance(identifiers, dict)
            and identifiers.get("arxiv_id") == cited_arxiv_id
            and context.get("year") == matched_year
        ):
            return True
    return False


def _selected_datacite_record_is_preprint(
    ref: dict[str, Any],
    result: dict[str, Any],
    attempts: list[dict[str, Any]] | None,
    *,
    source: str,
) -> bool:
    if source not in {"datacite_search", "datacite"} or result.get("via") != source:
        return False
    identifier = result.get("resolved_identifier")
    if not isinstance(identifier, dict) or identifier.get("type") != "doi":
        return False
    doi = _normalized_doi(identifier.get("value"))
    if not doi:
        return False
    try:
        from . import decision as decision_module
        from .providers import datacite as datacite_provider
        if not decision_module._datacite_native_doi_admission_is_valid(
            ref, result, attempts,
        ):
            return False
    except (ImportError, TypeError, ValueError):
        return False

    proof_field = datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD
    proof_attempts = [
        attempt for attempt in attempts or ()
        if isinstance(attempt, dict)
        and attempt.get("via") == "identifier_validation:datacite"
        and attempt.get("status") == "resolved"
        and attempt.get("identifier_type") == "doi"
        and _normalized_doi(attempt.get("identifier_value")) == doi
        and proof_field in attempt
    ]
    if len(proof_attempts) != 1:
        return False
    try:
        native_record = datacite_provider._native_doi_record_from_proof(
            proof_attempts[0][proof_field], expected_doi=doi,
        )
    except (TypeError, ValueError):
        return False
    attributes = native_record.get("attributes")
    types = attributes.get("types") if isinstance(attributes, dict) else None
    if not isinstance(types, dict):
        return False
    general_type = str(types.get("resourceTypeGeneral") or "").strip().casefold()
    subtype = str(types.get("resourceType") or "").strip().casefold()
    if general_type == "preprint" or (
        general_type == "text" and subtype == "preprint"
    ):
        return True
    return False


def _year_refutation(
    ref: dict[str, Any],
    metadata_match: dict[str, Any] | None,
    *,
    source: str,
    result: dict[str, Any],
    attempts: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    metadata_match = metadata_match or {}
    if (
        metadata_match.get("year_match") is not False
        or metadata_match.get("year_mismatch_plausible") is True
        or ref.get("year") is None
        or metadata_match.get("matched_year") is None
    ):
        return None
    basis = "locked candidate metadata contradicts the cited publication year"
    if source == "arxiv_search":
        if not _source_bound_arxiv_v1_is_cited(
            ref, result, metadata_match, source=source,
        ):
            return None
        basis = "source-bound arXiv v1 first-submission year contradicts the cited version year"
    elif source in {"datacite_search", "datacite"}:
        identifier = result.get("resolved_identifier")
        if (
            isinstance(identifier, dict)
            and identifier.get("validated_via")
            == "datacite:publisher_linked_pdf_relation"
        ):
            from .evidence.published_edition import (
                publisher_linked_pdf_relation_admission_is_valid,
            )

            if publisher_linked_pdf_relation_admission_is_valid(
                ref, result, attempts,
            ):
                # The cited proceedings year was independently confirmed by the
                # linked publisher page and PDF footer. The preprint registry's
                # earlier year remains in metadata_match but does not refute this
                # edition relation.
                return None
        if _selected_datacite_record_is_preprint(
            ref, result, attempts, source=source,
        ):
            # DataCite's native record proves that this DOI is a preprint, but
            # the citation carries no source-bound version/date-unit proof.
            return None
    return {
        "kind": "year_mismatch",
        "field": "year",
        "cited_value": str(ref["year"]),
        "observed_value": str(metadata_match["matched_year"]),
        "source": source,
        "basis": basis,
    }


def _anchored_issue_author_conflict(
    metadata_match: dict[str, Any] | None,
    ay_surname: str | None,
) -> bool:
    """Require the parsed and raw-entry author anchors to agree before refuting."""
    if not isinstance(metadata_match, dict) or metadata_match.get("author_match") is not False:
        return False
    cited = metadata_match.get("cited_first_author")
    matched = metadata_match.get("matched_first_author")
    if not ay_surname or not cited or not matched:
        return False
    anchor_key = _fold_author(str(ay_surname))
    cited_key = _fold_author(str(cited))
    matched_key = _fold_author(str(matched))
    return (
        _author_names_equivalent(anchor_key, cited_key)
        and not _author_names_may_match(anchor_key, matched_key)
        and not _author_names_may_match(cited_key, matched_key)
    )
