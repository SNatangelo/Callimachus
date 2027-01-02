#!/usr/bin/env python3
# core/resolve/decision_identity_state.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolution identity selection and identity-state classification."""

from __future__ import annotations

try:
    from .resolve_types import (
        Identity,
        IdentityState,
    )
    from .decision_identity_values import (
        _arxiv_identity_from_result,
        _declared_identity,
        _identity_from_parts,
        _normalize_identity_value,
    )
    from .decision_lookup import _resolve_module
    from .decision_published_unit import _is_published_preprint_candidate
except ImportError:  # direct execution fallback
    from resolve.resolve_types import (
        Identity,
        IdentityState,
    )
    from resolve.decision_identity_values import (
        _arxiv_identity_from_result,
        _declared_identity,
        _identity_from_parts,
        _normalize_identity_value,
    )
    from resolve.decision_lookup import _resolve_module
    from resolve.decision_published_unit import _is_published_preprint_candidate


def _resolution_identity(ref: dict, result: dict | None, status: str) -> Identity:
    resolve_mod = _resolve_module()
    resolved_identifier = resolve_mod._resolved_identifier_summary(result)
    if resolved_identifier:
        return _identity_from_parts(
            resolved_identifier.get("type"),
            resolved_identifier.get("value"),
        )
    discovered_doi = resolve_mod._result_doi(result)
    if discovered_doi and status == "resolved":
        return _identity_from_parts("doi", discovered_doi)
    if status == "resolved" and str((result or {}).get("via") or "") == "arxiv_search":
        arxiv_identity = _arxiv_identity_from_result(result)
        if arxiv_identity.scheme != "none":
            return arxiv_identity
    if _is_published_preprint_candidate(ref, {"doi": ref.get("doi")}):
        # A DOI inferred from a repository annotation is not a DOI declared
        # for the independently source-supported published journal unit.
        # Keep it in the rejected candidate evidence, not as a fetch/cache key.
        return _identity_from_parts("none", None)
    declared = _declared_identity(ref)
    if status in ("resolved", "not_found", "identifier_mismatch") and declared.scheme != "none":
        return declared
    return declared


def _discovered_identity_has_title_support(ref: dict, result: dict | None) -> bool:
    """Require a real citation-title signal before discovered IDs become strong."""
    if not isinstance(ref, dict) or not isinstance(result, dict):
        return False
    resolve_mod = _resolve_module()
    expected_title = ref.get("title") or resolve_mod._article_title_candidate(ref)
    matched_title = result.get("matched_title")
    if not isinstance(expected_title, str) or not expected_title.strip():
        return False
    if not isinstance(matched_title, str) or not matched_title.strip():
        return False
    # Recompute from the citation title itself.  The serialized profile can be
    # based on a raw-entry fallback when no parser span exists, which can borrow
    # a corporate author name.  The title comparator also preserves meaningful
    # symbol distinctions that a punctuation-stripped key would erase.
    title_score = resolve_mod._title_match_score(expected_title, matched_title)
    if not isinstance(title_score, (int, float)) or isinstance(title_score, bool):
        return False
    return float(title_score) >= 0.50


def _discovered_identity_has_titleless_coordinate_support(
    ref: dict,
    result: dict | None,
    identity: Identity,
    *,
    resolution_basis: str | None,
    attempts: list[dict] | None,
) -> bool:
    """Accept a titleless DOI only after its complete coordinate proof is relocked."""
    if (
        not isinstance(result, dict)
        or resolution_basis != "metadata_search"
        or result.get("status") != "resolved"
        or result.get("via") != "crossref_metadata"
        or result.get("resolution_basis") != "metadata_search"
    ):
        return False
    resolve_mod = _resolve_module()
    resolved_identifier = resolve_mod._resolved_identifier_summary(result)
    if (
        not isinstance(resolved_identifier, dict)
        or resolved_identifier.get("type") != "doi"
        or resolved_identifier.get("validated_via")
        != "crossref:complete_coordinate_certificate"
        or not isinstance(resolved_identifier.get("value"), str)
        or not isinstance(result.get("doi"), str)
    ):
        return False
    resolved_doi = _normalize_identity_value(
        "doi", resolved_identifier.get("value"),
    )
    if (
        identity.scheme != "doi"
        or not resolved_doi
        or identity.value != resolved_doi
        or _normalize_identity_value("doi", result.get("doi")) != resolved_doi
    ):
        return False
    return resolve_mod._resolved_identity_is_locked(ref, {}, result, attempts)


def _resolution_identity_state(
    ref: dict,
    *,
    status: str,
    reference_status_tag: str | None,
    identity: Identity,
    discovered_identity_validated: bool = False,
    result: dict | None = None,
    resolution_basis: str | None = None,
    attempts: list[dict] | None = None,
    bibliographic_identity_status: str | None = None,
) -> str:
    declared = _declared_identity(ref)
    if status == "resolved":
        if bibliographic_identity_status not in {None, "identified", "identified_with_errors"}:
            return IdentityState.WEAKLY_CORROBORATED.value
        if identity.is_strong:
            if (
                declared.is_strong
                and declared.scheme == identity.scheme
                and declared.value == identity.value
            ):
                return IdentityState.RESOLVED_STRONG_DECLARED.value
            if discovered_identity_validated and (
                _discovered_identity_has_title_support(ref, result)
                or _discovered_identity_has_titleless_coordinate_support(
                    ref,
                    result,
                    identity,
                    resolution_basis=resolution_basis,
                    attempts=attempts,
                )
            ):
                return IdentityState.RESOLVED_STRONG_DISCOVERED.value
        return IdentityState.WEAKLY_CORROBORATED.value
    if status in ("not_found", "identifier_mismatch"):
        if reference_status_tag == "suspected_fabricated":
            return IdentityState.FABRICATED.value
        return IdentityState.DECLARED_IDENTIFIER_FAILED.value
    if status == "unverified":
        return IdentityState.UNVERIFIED.value
    return IdentityState.UNVERIFIED.value


def _metadata_identity_not_admitted(
    resolution_basis: str | None,
    bibliographic_identity_status: str | None,
) -> bool:
    """Metadata-search candidates that fail identity admission are not fetch keys."""
    return (
        resolution_basis == "metadata_search"
        and bibliographic_identity_status == "not_identified"
    )
