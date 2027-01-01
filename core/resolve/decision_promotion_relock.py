#!/usr/bin/env python3
# core/resolve/decision_promotion_relock.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Relock gates for certified identifiers and the reserved publisher URI proof."""

from __future__ import annotations

try:
    from .evidence.publisher_uri import (
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
    )
    from .decision_identity_values import _normalize_identity_value
    from .decision_doi_relation import _withhold_metadata_candidate_identity
    from .decision_datacite_native import (
        _DATACITE_NATIVE_DOI_VALIDATED_VIA,
        _datacite_native_doi_admission_is_valid,
    )
    from .decision_doi_authority import _matching_doi_handle_attempt
except ImportError:  # direct execution fallback
    from resolve.evidence.publisher_uri import (
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
    )
    from resolve.decision_identity_values import _normalize_identity_value
    from resolve.decision_doi_relation import _withhold_metadata_candidate_identity
    from resolve.decision_datacite_native import (
        _DATACITE_NATIVE_DOI_VALIDATED_VIA,
        _datacite_native_doi_admission_is_valid,
    )
    from resolve.decision_doi_authority import _matching_doi_handle_attempt


_CONTINUE = object()  # a promotion phase reached no decision; evaluation continues


def _withhold_unconfirmed_marker_doi(
    ref: dict, result: dict, attempts: list[dict], resolve_mod, resolved_identifier,
) -> object:
    """Withhold a selected marker DOI that DOI.org registration does not confirm."""
    marker_doi = (
        str(resolved_identifier.get("value") or "").strip()
        if isinstance(resolved_identifier, dict)
        and str(resolved_identifier.get("type") or resolved_identifier.get("scheme") or "").casefold() == "doi"
        else ""
    )
    if marker_doi:
        handle_attempt = _matching_doi_handle_attempt(marker_doi, attempts)
        if handle_attempt is None:
            authority = resolve_mod._doi_authority(
                marker_doi, ref_id=ref.get("id"),
            )
            resolve_mod._append_doi_authority_attempts(
                attempts, authority, marker_doi,
                via="identifier_authority:doi.org", identifier_fallback=True,
            )
            handle_attempt = _matching_doi_handle_attempt(marker_doi, attempts)
            if handle_attempt is None:
                handle_attempt = authority
        handle_status = handle_attempt.get("status")
        if handle_status != "resolved":
            reason = (
                "DOI.org registration authority did not confirm the selected DOI; "
                "candidate identity withheld"
                if handle_status == "not_found"
                else "DOI.org registration authority is unresolved for the selected DOI; "
                "candidate identity withheld"
            )
            return _withhold_metadata_candidate_identity(
                result, doi=marker_doi, reason=reason,
            )
    return _CONTINUE


def _relock_publisher_pdf_relation(ref: dict, result: dict, attempts: list[dict], resolve_mod) -> dict:
    try:
        from .evidence.published_edition import (
            publisher_linked_pdf_relation_admission_is_valid,
        )
    except ImportError:  # pragma: no cover - direct execution fallback
        from evidence.published_edition import (
            publisher_linked_pdf_relation_admission_is_valid,
        )
    if publisher_linked_pdf_relation_admission_is_valid(ref, result, attempts):
        return result
    guarded = _withhold_metadata_candidate_identity(
        result,
        doi=resolve_mod._result_doi(result),
        reason=(
            "publisher-linked PDF relation failed native three-source revalidation; "
            "identity withheld"
        ),
    )
    return guarded


def _relock_datacite_native(ref: dict, result: dict, attempts: list[dict], resolve_mod) -> dict:
    if _datacite_native_doi_admission_is_valid(ref, result, attempts):
        return result
    return _withhold_metadata_candidate_identity(
        result,
        doi=resolve_mod._result_doi(result),
        reason=(
            "DataCite native DOI proof failed citation revalidation; "
            "identity withheld"
        ),
    )


def _relock_arxiv_relation(ref: dict, result: dict, attempts: list[dict], resolve_mod) -> dict:
    try:
        from .providers import arxiv as arxiv_provider
    except ImportError:  # pragma: no cover - direct execution fallback
        from providers import arxiv as arxiv_provider
    if arxiv_provider._published_relation_proof_is_valid(ref, result, attempts):
        return result
    return _withhold_metadata_candidate_identity(
        result,
        doi=resolve_mod._result_doi(result),
        reason="arXiv published relation certificate failed revalidation; identity withheld",
    )


def _relock_crossref_generic_locator(ref: dict, result: dict, attempts: list[dict], resolve_mod) -> dict:
    from .providers import crossref_metadata

    evidence = {
        "resolution_basis": result.get("resolution_basis"),
        "metadata_match": result.get("metadata_match"),
    }
    if crossref_metadata._crossref_generic_article_locator_relock(
        ref, evidence, result, attempts,
    ):
        return result
    return _withhold_metadata_candidate_identity(
        result,
        doi=resolve_mod._result_doi(result),
        reason=(
            "Crossref generic-locator certificate failed revalidation; "
            "candidate identity withheld"
        ),
    )


def _relock_crossref_ambiguous_boundary(ref: dict, result: dict, attempts: list[dict], resolve_mod) -> dict:
    from .providers import crossref_metadata

    if crossref_metadata._crossref_ambiguous_boundary_relock(
        ref, result, attempts,
    ):
        return result
    return _withhold_metadata_candidate_identity(
        result,
        doi=resolve_mod._result_doi(result),
        reason=(
            "Crossref ambiguous-title boundary proof failed citation revalidation; "
            "candidate identity withheld"
        ),
    )


def _relock_certified_identifier(
    ref: dict, result: dict, attempts: list[dict], resolve_mod, resolved_identifier,
) -> object:
    """Relock a certified resolved identifier, or withhold it when revalidation fails."""
    if not isinstance(resolved_identifier, dict):
        return _CONTINUE
    validated_via = resolved_identifier.get("validated_via")
    if validated_via == "datacite:publisher_linked_pdf_relation":
        return _relock_publisher_pdf_relation(ref, result, attempts, resolve_mod)
    if validated_via == _DATACITE_NATIVE_DOI_VALIDATED_VIA:
        return _relock_datacite_native(ref, result, attempts, resolve_mod)
    if validated_via == "crossref:arxiv_published_journal_unit_certificate":
        return _relock_arxiv_relation(ref, result, attempts, resolve_mod)
    if validated_via == "crossref:generic_article_locator_role_certificate":
        return _relock_crossref_generic_locator(ref, result, attempts, resolve_mod)
    if validated_via == "crossref:ambiguous_title_journal_boundary_certificate":
        return _relock_crossref_ambiguous_boundary(ref, result, attempts, resolve_mod)
    if validated_via == "crossref:year_only_difference":
        # Admitted by its own exact lookup: the year conflict is what it declares.
        return result
    return _CONTINUE


def _trusted_publisher_uri_attestation(
    ref: dict, result: dict, attempts: list[dict], resolve_mod, resolved_identifier,
    trusted_publisher_uri_attestation: bool,
) -> bool:
    uri_doi = (
        _normalize_identity_value("doi", resolved_identifier.get("value"))
        if isinstance(resolved_identifier, dict)
        and resolved_identifier.get("type") == "doi"
        else ""
    )
    uri_contract = (
        isinstance(result.get("identity_search"), dict)
        and result["identity_search"].get("query_contract")
        == _PUBLISHER_NATIVE_URI_QUERY_CONTRACT
    ) or any(
        isinstance(attempt, dict)
        and attempt.get("via") == "publisher_native_uri_metadata"
        and attempt.get("status") == "resolved"
        and _normalize_identity_value("doi", attempt.get("doi")) == uri_doi
        and isinstance(attempt.get("identity_search"), dict)
        and attempt["identity_search"].get("query_contract")
        == _PUBLISHER_NATIVE_URI_QUERY_CONTRACT
        and attempt["identity_search"].get("outcome") == "compatible_identity"
        for attempt in attempts or ()
    )
    persisted_attestation = (
        isinstance(result.get("resolved_identifier"), dict)
        and result["resolved_identifier"].get("validated_via")
        == _PUBLISHER_NATIVE_URI_VALIDATED_VIA
        and result.get("via") == "publisher_native_uri_metadata"
        and uri_contract
        and resolve_mod._resolved_identity_is_locked(ref, {}, result, attempts)
    )
    trusted_publisher_uri_attestation = bool(
        (trusted_publisher_uri_attestation or persisted_attestation)
        and result.get("via") == "publisher_native_uri_metadata"
        and uri_contract
        and result.get("status") == "resolved"
        and result.get("resolution_basis") == "metadata_search"
        and not ref.get("doi")
    )
    return trusted_publisher_uri_attestation


def _discard_reserved_publisher_proof(result: dict, trusted_publisher_uri_attestation: bool) -> None:
    resolved_identifier = result.get("resolved_identifier")
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == _PUBLISHER_NATIVE_URI_VALIDATED_VIA
        and not trusted_publisher_uri_attestation
    ):
        # This reserved proof can only be minted after the private publisher
        # attester and direct Crossref validation have both succeeded.
        result.pop("resolved_identifier", None)
