#!/usr/bin/env python3
# core/resolve/decision.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolution decision helpers extracted from core.resolve."""

from __future__ import annotations

from dataclasses import dataclass
import importlib
import re

try:
    from ..parse.citation_coordinates import (
        _has_closed_parenthesized_journal_tuple,
        _normal as _normal_cited_coordinate,
    )
    from .resolve_types import EvidencePayload, Identity, IdentityState, Retraction, StageRecord
    from .matching.authors import _anchored_metadata_author_conflict
    from .matching.coordinates import _has_structurally_titled_article_coordinates
    from .evidence.publisher_uri import (
        _PUBLISHER_NATIVE_HTML_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
    )
    from .matching.profiles import (
        _metadata_candidate_has_container_and_locator_conflict,
        _metadata_candidate_has_container_and_volume_conflict,
        _metadata_candidate_has_source_spanned_definite_locator_conflict,
        _metadata_candidate_has_volume_and_locator_conflict,
        _metadata_candidate_rejection_reason,
        _crossref_terminal_numeric_title_range_result_supported,
    )
    from .matching.titles import _titles_exactly_match
    from .decision_identity_values import (  # noqa: F401
        _AUTHORITY_LOCAL_IDENTITY_SCHEMES,
        _DOI_ASCII_CASE_TABLE,
        _GLOBAL_IDENTITY_SCHEMES,
        _STRONG_IDENTITY_SCHEMES,
        _arxiv_identity_from_result,
        _declared_identity,
        _identity_class_for_scheme,
        _identity_from_parts,
        _normalize_identity_value,
    )
    from .decision_published_unit import (  # noqa: F401
        _has_published_journal_unit,
        _has_source_spanned_titled_journal_unit,
        _is_published_preprint_candidate,
    )
    from .decision_doi_relation import (  # noqa: F401
        _LEGAL_ANCHOR_PATTERNS,
        _MONOGRAPH_WORK_TYPES,
        _ROMAN_NUMERAL_RE,
        _STRICT_IN_CONTAINER_RE,
        _TERMINAL_VOLUME_SUFFIX_RE,
        _actionable_doi_metadata_conflicts,
        _candidate_metadata_text,
        _citation_legal_anchor,
        _container_title_compatible,
        _discovered_doi_relation,
        _is_structural_volume_number,
        _relation_key,
        _strict_in_container,
        _withhold_discovered_doi_promotion,
        _withhold_metadata_candidate_identity,
    )
    from .decision_datacite_native import (  # noqa: F401
        _DATACITE_NATIVE_DOI_VALIDATED_VIA,
        _datacite_native_doi_admission_is_valid,
        _datacite_native_doi_decision_issue,
        _datacite_native_doi_evidence,
    )
    from .decision_doi_authority import (  # noqa: F401
        _doi_authority_agency,
        _doi_authority_from_attempt,
        _matching_doi_handle_attempt,
    )
    from .decision_promotion import (  # noqa: F401
        _promote_validated_identifier,
    )
    from .decision_identity_state import (  # noqa: F401
        _discovered_identity_has_title_support,
        _discovered_identity_has_titleless_coordinate_support,
        _metadata_identity_not_admitted,
        _resolution_identity,
        _resolution_identity_state,
    )
    from .decision_trace import (  # noqa: F401
        _append_stage,
        _evidence_payload_from_resolution,
        _resolution_trace,
        _retraction_payload,
    )
    from .decision_candidate_scoring import (  # noqa: F401
        _PDF_CONTENT_TYPES,
        _is_authoritative_acl_short_title_candidate,
        _is_exact_official_openai_report_candidate,
        _prefer_metadata_candidate,
        _result_fulltext_is_non_record_only,
        _result_has_pdf,
        _result_metadata_score,
    )
except ImportError:  # direct execution fallback
    from parse.citation_coordinates import (
        _has_closed_parenthesized_journal_tuple,
        _normal as _normal_cited_coordinate,
    )
    from resolve.resolve_types import EvidencePayload, Identity, IdentityState, Retraction, StageRecord
    from resolve.matching.authors import _anchored_metadata_author_conflict
    from resolve.matching.coordinates import _has_structurally_titled_article_coordinates
    from resolve.evidence.publisher_uri import (
        _PUBLISHER_NATIVE_HTML_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
    )
    from resolve.matching.profiles import (
        _metadata_candidate_has_container_and_locator_conflict,
        _metadata_candidate_has_container_and_volume_conflict,
        _metadata_candidate_has_source_spanned_definite_locator_conflict,
        _metadata_candidate_has_volume_and_locator_conflict,
        _metadata_candidate_rejection_reason,
        _crossref_terminal_numeric_title_range_result_supported,
    )
    from resolve.matching.titles import _titles_exactly_match
    from resolve.decision_identity_values import (  # noqa: F401
        _AUTHORITY_LOCAL_IDENTITY_SCHEMES,
        _DOI_ASCII_CASE_TABLE,
        _GLOBAL_IDENTITY_SCHEMES,
        _STRONG_IDENTITY_SCHEMES,
        _arxiv_identity_from_result,
        _declared_identity,
        _identity_class_for_scheme,
        _identity_from_parts,
        _normalize_identity_value,
    )
    from resolve.decision_published_unit import (  # noqa: F401
        _has_published_journal_unit,
        _has_source_spanned_titled_journal_unit,
        _is_published_preprint_candidate,
    )
    from resolve.decision_doi_relation import (  # noqa: F401
        _LEGAL_ANCHOR_PATTERNS,
        _MONOGRAPH_WORK_TYPES,
        _ROMAN_NUMERAL_RE,
        _STRICT_IN_CONTAINER_RE,
        _TERMINAL_VOLUME_SUFFIX_RE,
        _actionable_doi_metadata_conflicts,
        _candidate_metadata_text,
        _citation_legal_anchor,
        _container_title_compatible,
        _discovered_doi_relation,
        _is_structural_volume_number,
        _relation_key,
        _strict_in_container,
        _withhold_discovered_doi_promotion,
        _withhold_metadata_candidate_identity,
    )
    from resolve.decision_datacite_native import (  # noqa: F401
        _DATACITE_NATIVE_DOI_VALIDATED_VIA,
        _datacite_native_doi_admission_is_valid,
        _datacite_native_doi_decision_issue,
        _datacite_native_doi_evidence,
    )
    from resolve.decision_doi_authority import (  # noqa: F401
        _doi_authority_agency,
        _doi_authority_from_attempt,
        _matching_doi_handle_attempt,
    )
    from resolve.decision_promotion import (  # noqa: F401
        _promote_validated_identifier,
    )
    from resolve.decision_identity_state import (  # noqa: F401
        _discovered_identity_has_title_support,
        _discovered_identity_has_titleless_coordinate_support,
        _metadata_identity_not_admitted,
        _resolution_identity,
        _resolution_identity_state,
    )
    from resolve.decision_trace import (  # noqa: F401
        _append_stage,
        _evidence_payload_from_resolution,
        _resolution_trace,
        _retraction_payload,
    )
    from resolve.decision_candidate_scoring import (  # noqa: F401
        _PDF_CONTENT_TYPES,
        _is_authoritative_acl_short_title_candidate,
        _is_exact_official_openai_report_candidate,
        _prefer_metadata_candidate,
        _result_fulltext_is_non_record_only,
        _result_has_pdf,
        _result_metadata_score,
    )


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


@dataclass(frozen=True)
class _ResolutionDecision:
    identity: Identity
    identity_state: str
    evidence_payload: dict
    retraction: dict
    trace: list[dict]


def _build_resolution_decision(
    ref: dict,
    result: dict | None,
    attempts: list[dict],
    *,
    status: str,
    via: str | None,
    reference_status_tag: str | None,
    fabrication_risk: str | None,
    resolution_basis: str | None,
    meta: dict,
    bibliographic_identity_status: str | None = None,
    evidence_via: str | None = None,
    withhold_identity: bool = False,
    withhold_retraction: bool = False,
) -> _ResolutionDecision:
    identity = _resolution_identity(ref, result, status)
    metadata_identity_not_admitted = _metadata_identity_not_admitted(
        resolution_basis, bibliographic_identity_status,
    )
    if metadata_identity_not_admitted or withhold_identity:
        identity = _identity_from_parts("none", None)
    resolved_identifier = _resolve_module()._resolved_identifier_summary(result)
    discovered_identity_validated = (
        isinstance(resolved_identifier, dict)
        and all(
            isinstance(resolved_identifier.get(field), str)
            and bool(resolved_identifier[field].strip())
            for field in ("type", "value", "validated_via")
        )
    ) or (
        status == "resolved"
        and str((result or {}).get("via") or "") == "arxiv_search"
        and identity.scheme == "arxiv_id"
    )
    identity_state = (
        IdentityState.UNVERIFIED.value
        if metadata_identity_not_admitted
        else _resolution_identity_state(
            ref,
            status=status,
            reference_status_tag=reference_status_tag,
            identity=identity,
            discovered_identity_validated=discovered_identity_validated,
            result=result,
            resolution_basis=resolution_basis,
            attempts=attempts,
            bibliographic_identity_status=bibliographic_identity_status,
        )
    )
    retraction = _retraction_payload(
        result, attempts, ref=ref, withhold_retraction=withhold_retraction,
    )
    return _ResolutionDecision(
        identity=identity,
        identity_state=identity_state,
        evidence_payload=_evidence_payload_from_resolution(
            meta, via=evidence_via or via,
        ),
        retraction=retraction,
        trace=_resolution_trace(
            ref,
            result,
            attempts,
            status=status,
            via=via,
            reference_status_tag=reference_status_tag,
            fabrication_risk=fabrication_risk,
            resolution_basis=resolution_basis,
            identity=identity,
            identity_state=identity_state,
            retraction=retraction,
        ),
    )
