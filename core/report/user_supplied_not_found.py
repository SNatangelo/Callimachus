# core/report/user_supplied_not_found.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report-layer projection of Verify's "not found by the program, text supplied by the user".

The stored Resolve row is never rewritten. For a reference Verify admitted on
the user's acceptance that the program found no record of the work (see
:mod:`core.verify.user_supplied_not_found`), the report replaces the
suspected-fabrication tag, a ``not_found`` or ``suspected_fabricated``
status and a ``high`` fabrication risk with ``user_supplied_not_found_by_program``.
The original values are kept under the same key as provenance. Nothing else changes: an identifier
mismatch, a refutation recorded by the catalogues, a retraction or a claim
finding keeps its own severity.
"""
from __future__ import annotations

from typing import Any, Mapping

from core.report.library_reuse import mark_saved_answers
from core.report.user_source_confirmation import (
    apply_user_source_confirmation,
    kept_unverified_refs,
    task_answer_refs,
)
from core.verify.user_supplied_not_found import STATUS, admitted_refs

KEY = STATUS
_REPLACED_STATUSES = frozenset({"not_found", "suspected_fabricated"})
_REPLACED_TAG = "suspected_fabricated"
_REPLACED_RISK = "high"
_TAG_REASON = (
    "not found by the program, text supplied by the user: the program found no "
    "record of this work, and the user supplied its text and accepted that warning; "
    f"the original Resolve values are kept in {KEY}"
)


def verify_admitted_refs(
    repo, manifest_entries, resolve_map: Mapping[str, Any], kept_unverified,
) -> dict[str, Mapping[str, Any]]:
    """References whose user text Verify admitted although the program found no record."""
    current = {
        (row.get("claim_id"), row.get("ref_id"), row.get("scope"),
         row.get("input_generation") or "")
        for row in repo.current_verification_pair_states()
    }
    references = {
        ref.get("id"): ref
        for ref in repo.effective_parse_payload().get("references") or []
        if isinstance(ref, dict)
    }
    return admitted_refs(
        repo.list_tasks(), current, manifest_entries, resolve_map, kept_unverified,
        references,
    )


def derived_resolve_map(repo, manifest_entries) -> dict[str, Any]:
    """The Resolve map every surface shows, derived and never stored.

    A source the user supplied confirms its identity, and Verify's admission of
    a user text for a work the program did not find re-tags that finding. The
    report, the bibliography export, the gap list and Guided Fetch all read
    this map, so no surface contradicts the report.
    """
    kept_unverified = kept_unverified_refs(repo, manifest_entries)
    stored = repo.resolve_payload_map()
    confirmed = apply_user_source_confirmation(
        stored, manifest_entries, task_answer_refs(repo), kept_unverified,
    )
    return mark_saved_answers(apply_user_supplied_not_found(
        confirmed, verify_admitted_refs(repo, manifest_entries, stored, kept_unverified),
    ), repo.get_run().created_at, repo.reference_recorded_at())


def apply_user_supplied_not_found(
    resolve_map: Mapping[str, Mapping[str, Any]],
    admitted: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Return a copy of ``resolve_map`` with Verify's admitted references re-tagged."""
    derived: dict[str, Any] = dict(resolve_map)
    for ref_id, source in admitted.items():
        resolution = resolve_map.get(ref_id)
        if not isinstance(resolution, Mapping):
            continue
        projected = dict(resolution)
        if projected.get("status") in _REPLACED_STATUSES:
            projected["status"] = STATUS
        if projected.get("reference_status_tag") == _REPLACED_TAG:
            projected["reference_status_tag"] = STATUS
            projected["tag_reason"] = _TAG_REASON
        if projected.get("fabrication_risk") == _REPLACED_RISK:
            projected["fabrication_risk"] = STATUS
        projected[KEY] = {
            "source_text_id": source.get("source_text_id"),
            "sha256": source.get("sha256"),
            "supplied_via": source.get("supplied_via"),
            "accepted_identity_warnings": source.get("accepted_identity_warnings"),
            "original_status": resolution.get("status"),
            "original_reference_status_tag": resolution.get("reference_status_tag"),
            "original_tag_reason": resolution.get("tag_reason"),
            "original_fabrication_risk": resolution.get("fabrication_risk"),
        }
        derived[ref_id] = projected
    return derived
