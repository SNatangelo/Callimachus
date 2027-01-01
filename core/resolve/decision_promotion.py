#!/usr/bin/env python3
# core/resolve/decision_promotion.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Promotion of a metadata-only resolve to a terminal validated-identifier resolve."""

from __future__ import annotations

try:
    from .matching.authors import _anchored_metadata_author_conflict
    from .matching.profiles import (
        _metadata_candidate_has_volume_and_locator_conflict,
        _metadata_candidate_rejection_reason,
        _crossref_terminal_numeric_title_range_result_supported,
    )
    from .decision_lookup import _resolve_module
    from .decision_published_unit import _is_published_preprint_candidate
    from .decision_candidate_unit import candidate_unit_conflict_reason
    from .decision_doi_relation import (
        _actionable_doi_metadata_conflicts,
        _discovered_doi_relation,
        _withhold_metadata_candidate_identity,
    )
    from .decision_promotion_relock import (
        _CONTINUE,
        _discard_reserved_publisher_proof,
        _relock_certified_identifier,
        _trusted_publisher_uri_attestation,
        _withhold_unconfirmed_marker_doi,
    )
    from .decision_promotion_doi import _promote_by_doi_validation
except ImportError:  # direct execution fallback
    from resolve.matching.authors import _anchored_metadata_author_conflict
    from resolve.matching.profiles import (
        _metadata_candidate_has_volume_and_locator_conflict,
        _metadata_candidate_rejection_reason,
        _crossref_terminal_numeric_title_range_result_supported,
    )
    from resolve.decision_lookup import _resolve_module
    from resolve.decision_published_unit import _is_published_preprint_candidate
    from resolve.decision_candidate_unit import candidate_unit_conflict_reason
    from resolve.decision_doi_relation import (
        _actionable_doi_metadata_conflicts,
        _discovered_doi_relation,
        _withhold_metadata_candidate_identity,
    )
    from resolve.decision_promotion_relock import (
        _CONTINUE,
        _discard_reserved_publisher_proof,
        _relock_certified_identifier,
        _trusted_publisher_uri_attestation,
        _withhold_unconfirmed_marker_doi,
    )
    from resolve.decision_promotion_doi import _promote_by_doi_validation


def _is_unique_same_work_correction(result: dict) -> bool:
    resolved_identifier = result.get("resolved_identifier")
    return bool(
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("value")
        and resolved_identifier.get("validated_via")
        == "crossref:unique_same_work_correction"
    )


def _deferred_posted_content_unit_reason(ref: dict, result: dict, resolve_mod) -> str | None:
    """The published-unit reason held back for posted content the DOI relation names.

    Posted content incompatible with the cited journal unit has its own audit:
    DOI validation records that the DOI exists, then the discovered-DOI
    relation withholds it as posted content.  The published-unit rule (which reads
    the same search record) then runs only on an outcome that would resolve.
    """
    if (
        result.get("status") != "resolved"
        or result.get("resolution_basis") != "metadata_search"
        or ref.get("doi")
        or str(result.get("work_type") or "").strip().casefold() != "posted-content"
        or not resolve_mod._result_doi(result)
    ):
        return None
    relation = _discovered_doi_relation(
        ref, {"matched_title": result.get("matched_title")}, result,
    )
    if relation is None or relation[0] != "incompatible":
        return None
    return candidate_unit_conflict_reason(
        ref, result, resolve_mod._result_doi(result),
        same_work_correction=_is_unique_same_work_correction(result),
    )


def _withhold_before_conflict_checks(
    ref: dict, result: dict, attempts: list[dict], resolve_mod,
    *, unit_rule_deferred: bool = False,
) -> object:
    if result.get("status") != "resolved":
        return result
    if _is_published_preprint_candidate(ref, result, attempts):
        discovered_doi = resolve_mod._result_doi(result)
        return _withhold_metadata_candidate_identity(
            result,
            doi=discovered_doi or None,
            reason="preprint identity withheld for a citation with published journal coordinates",
        )
    if result.get("resolution_basis") != "metadata_search":
        return result
    if not ref.get("doi"):
        unit_reason = _metadata_candidate_rejection_reason(
            ref,
            result.get("matched_title"),
            result.get("metadata_match"),
            candidate_type=result.get("work_type"),
        ) or (None if unit_rule_deferred else candidate_unit_conflict_reason(
            ref, result, resolve_mod._result_doi(result),
            same_work_correction=_is_unique_same_work_correction(result),
        ))
        if unit_reason:
            return _withhold_metadata_candidate_identity(
                result,
                doi=resolve_mod._result_doi(result),
                reason=unit_reason,
            )
    if _metadata_candidate_has_volume_and_locator_conflict(
        result.get("metadata_match")
    ):
        return _withhold_metadata_candidate_identity(
            result,
            doi=resolve_mod._result_doi(result),
            reason=(
                "metadata candidate contradicts both cited volume and article locator; "
                "candidate identity withheld"
            ),
        )
    return _CONTINUE


def _withhold_multiple_conflicts(result: dict, hard_conflicts: tuple[str, ...], resolve_mod) -> dict:
    doi = resolve_mod._result_doi(result)
    guarded = _withhold_metadata_candidate_identity(
        result,
        doi=doi,
        reason=(
            "metadata candidate has multiple hard identity conflicts; "
            "identifier promotion withheld"
        ),
    )
    metadata_match = dict(result.get("metadata_match") or {})
    metadata_match.update({
        "author_conflict": "author" in hard_conflicts,
        "year_conflict": "year" in hard_conflicts,
        "venue_conflict": "venue" in hard_conflicts,
        "hard_conflicts": list(hard_conflicts),
        "metadata_conflict": True,
    })
    guarded["metadata_match"] = metadata_match
    guarded["metadata_conflict"] = True
    return guarded


def _withhold_year_conflict(result: dict, doi: str) -> dict:
    guarded = _withhold_metadata_candidate_identity(
        result, doi=doi,
        reason="metadata candidate publication year conflicts with citation; identifier promotion withheld",
    )
    guarded["metadata_match"] = {
        **(result.get("metadata_match") or {}),
        "author_conflict": False,
        "year_conflict": True,
        "venue_conflict": False,
        "hard_conflicts": ["year"],
        "metadata_conflict": True,
    }
    guarded["metadata_conflict"] = True
    return guarded


def _withhold_author_conflict(result: dict, doi: str) -> dict:
    guarded = dict(result)
    metadata_match = dict(result.get("metadata_match") or {})
    metadata_match.update({
        "author_conflict": True,
        "year_conflict": False,
        "venue_conflict": False,
        "hard_conflicts": ["author"],
        "metadata_conflict": True,
    })
    guarded["metadata_match"] = metadata_match
    for field in (
        "abstract",
        "fulltext_links",
        "auxiliary_fulltext_links",
        "doi",
        "identifiers",
        "resolved_identifier",
    ):
        guarded.pop(field, None)
    guarded["status"] = "unverified"
    guarded["existence_confidence"] = "low"
    guarded["metadata_conflict"] = True
    if doi:
        guarded["candidate_identifiers"] = {"doi": doi}
    guarded["reason"] = (
        "metadata candidate first author conflicts with parsed citation; "
        "identifier promotion withheld"
    )
    return guarded


def _withhold_on_metadata_conflicts(ref: dict, result: dict, resolve_mod) -> object:
    hard_conflicts = _actionable_doi_metadata_conflicts(ref, result)
    if len(hard_conflicts) >= 2:
        return _withhold_multiple_conflicts(result, hard_conflicts, resolve_mod)
    doi = resolve_mod._result_doi(result)
    is_unique_same_work_correction = _is_unique_same_work_correction(result)
    if doi and not ref.get("doi") and "year" in hard_conflicts and not is_unique_same_work_correction:
        return _withhold_year_conflict(result, doi)
    if (
        doi
        and not ref.get("doi")
        and _anchored_metadata_author_conflict(
            result.get("metadata_match"), ref.get("ay_surname")
        )
        and not is_unique_same_work_correction
    ):
        return _withhold_author_conflict(result, doi)
    return _CONTINUE


def _skip_promotion_below_threshold(
    ref: dict, result: dict, resolve_mod, trusted_publisher_uri_attestation: bool,
) -> object:
    if resolve_mod._resolved_identifier_summary(result):
        return result
    terminal_range_title_supported = (
        _crossref_terminal_numeric_title_range_result_supported(ref, result)
    )
    if (
        resolve_mod._result_title_overlap(result) < 0.85
        and not trusted_publisher_uri_attestation
        and not terminal_range_title_supported
    ):
        return result
    return _CONTINUE


def _promote_validated_identifier(
    ref: dict,
    result: dict | None,
    attempts: list[dict],
    *,
    trusted_publisher_uri_attestation: bool = False,
) -> dict | None:
    """Upgrade a metadata-only resolve to a terminal strong-identifier resolve.

    A DOI discovered during metadata search becomes terminal only after a direct,
    deterministic DOI lookup confirms it. This freezes the work identity while
    leaving fetch/copy selection to the fetch layer.
    """
    if not isinstance(result, dict):
        return result
    resolve_mod = _resolve_module()
    resolved_identifier = result.get("resolved_identifier")
    outcome = _withhold_unconfirmed_marker_doi(ref, result, attempts, resolve_mod, resolved_identifier)
    if outcome is not _CONTINUE:
        return outcome
    outcome = _relock_certified_identifier(ref, result, attempts, resolve_mod, resolved_identifier)
    if outcome is not _CONTINUE:
        return outcome
    trusted_publisher_uri_attestation = _trusted_publisher_uri_attestation(
        ref, result, attempts, resolve_mod, resolved_identifier,
        trusted_publisher_uri_attestation,
    )
    _discard_reserved_publisher_proof(result, trusted_publisher_uri_attestation)
    deferred_unit_reason = _deferred_posted_content_unit_reason(ref, result, resolve_mod)
    outcome = _promote_after_preflight(
        ref, result, attempts, resolve_mod, trusted_publisher_uri_attestation,
        unit_rule_deferred=deferred_unit_reason is not None,
    )
    if (
        deferred_unit_reason is not None
        and isinstance(outcome, dict)
        and outcome.get("status") == "resolved"
    ):
        return _withhold_metadata_candidate_identity(
            outcome,
            doi=resolve_mod._result_doi(result),
            reason=deferred_unit_reason,
        )
    return outcome


def _promote_after_preflight(
    ref: dict, result: dict, attempts: list[dict], resolve_mod,
    trusted_publisher_uri_attestation: bool, *, unit_rule_deferred: bool,
) -> object:
    outcome = _withhold_before_conflict_checks(
        ref, result, attempts, resolve_mod, unit_rule_deferred=unit_rule_deferred,
    )
    if outcome is not _CONTINUE:
        return outcome
    outcome = _withhold_on_metadata_conflicts(ref, result, resolve_mod)
    if outcome is not _CONTINUE:
        return outcome
    outcome = _skip_promotion_below_threshold(
        ref, result, resolve_mod, trusted_publisher_uri_attestation,
    )
    if outcome is not _CONTINUE:
        return outcome
    return _promote_by_doi_validation(
        ref, result, attempts, resolve_mod, trusted_publisher_uri_attestation,
    )
