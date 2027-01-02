#!/usr/bin/env python3
# core/fetch/orchestration/evidence_binding.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail-closed merge of a Resolve result with its EvidencePayload for Fetch."""

from __future__ import annotations


def _resolve_with_evidence_payload(
    resolve_result: dict | None,
    evidence_payload: dict | None,
    *,
    reference: dict | None = None,
) -> dict:
    merged = dict(resolve_result or {})
    payload = evidence_payload or {}
    _merge_payload_keys(merged, payload)
    _bind_title_aliases(
        merged, resolve_result, evidence_payload, payload, reference,
    )
    _bind_coordinate_proof(merged, resolve_result, evidence_payload, reference)
    return merged


def _merge_payload_keys(merged: dict, payload: dict) -> None:
    for key in (
        "fulltext_links",
        "auxiliary_fulltext_links",
        "oa_status",
        "fulltext_exists",
        "abstract",
        "matched_title",
        "work_type",
        "via",
        "fulltext_availability",
    ):
        if key in payload:
            value = payload.get(key)
            if isinstance(value, list):
                merged[key] = list(value)
            elif isinstance(value, dict):
                merged[key] = dict(value)
            else:
                merged[key] = value


def _bind_title_aliases(
    merged: dict,
    resolve_result: dict | None,
    evidence_payload: dict | None,
    payload: dict,
    reference: dict | None,
) -> None:
    source_has_aliases = (
        isinstance(resolve_result, dict)
        and "matched_title_aliases" in resolve_result
    )
    payload_has_aliases = (
        isinstance(evidence_payload, dict)
        and "matched_title_aliases" in evidence_payload
    )
    if source_has_aliases or payload_has_aliases:
        selected_aliases = _select_bound_title_aliases(
            resolve_result, evidence_payload, payload, reference,
            source_has_aliases, payload_has_aliases,
        )
        if selected_aliases:
            merged["matched_title_aliases"] = selected_aliases
        else:
            merged.pop("matched_title_aliases", None)
    else:
        merged.pop("matched_title_aliases", None)


def _select_bound_title_aliases(
    resolve_result: dict | None,
    evidence_payload: dict | None,
    payload: dict,
    reference: dict | None,
    source_has_aliases: bool,
    payload_has_aliases: bool,
):
    source_aliases = (
        resolve_result.get("matched_title_aliases")
        if source_has_aliases else None
    )
    payload_aliases = (
        payload.get("matched_title_aliases") if payload_has_aliases else None
    )
    from core.resolve.evidence.title_records import selected_title_aliases

    if not isinstance(reference, dict):
        raise ValueError("Fetch title aliases have no citation binding context")
    try:
        source_bound_aliases = None
        if source_has_aliases:
            source_bound_aliases = selected_title_aliases(
                reference, resolve_result or {},
            )
            if source_bound_aliases != source_aliases:
                raise ValueError("Fetch Resolve title aliases are not canonical")
        payload_bound_aliases = None
        if payload_has_aliases:
            payload_result = dict(resolve_result or {})
            payload_result["matched_title_aliases"] = payload_aliases
            payload_bound_aliases = selected_title_aliases(
                reference, payload_result,
            )
            if payload_bound_aliases != payload_aliases:
                raise ValueError(
                    "Fetch EvidencePayload title aliases are not canonical"
                )
        if source_has_aliases and payload_has_aliases:
            if source_bound_aliases != payload_bound_aliases:
                raise ValueError(
                    "Fetch Resolve and EvidencePayload title aliases differ"
                )
        selected_aliases = (
            source_bound_aliases
            if source_bound_aliases is not None else payload_bound_aliases
        )
        if evidence_payload is not None and "matched_title" in payload and (
            payload.get("matched_title")
            != (resolve_result or {}).get("matched_title")
        ):
            raise ValueError(
                "Fetch Resolve and EvidencePayload canonical titles are inconsistent"
            )
    except (TypeError, ValueError) as exc:
        raise ValueError("Fetch Resolve title alias binding is invalid") from exc
    return selected_aliases


def _coordinate_proof_carriers(
    resolve_result: dict | None, evidence_payload: dict | None,
) -> list:
    proof_carriers = []
    for role, carrier in (
        ("top", resolve_result),
        ("evidence_payload", (
            resolve_result.get("evidence_payload")
            if isinstance(resolve_result, dict) else None
        )),
        ("evidence_profile", (
            resolve_result.get("evidence_profile")
            if isinstance(resolve_result, dict) else None
        )),
        ("evidence_payload", evidence_payload),
    ):
        if (
            isinstance(carrier, dict)
            and carrier.get("coordinate_identity_proof") is not None
        ):
            proof_carriers.append((role, carrier["coordinate_identity_proof"]))
    return proof_carriers


def _bind_coordinate_proof(
    merged: dict,
    resolve_result: dict | None,
    evidence_payload: dict | None,
    reference: dict | None,
) -> None:
    proof_carriers = _coordinate_proof_carriers(resolve_result, evidence_payload)
    if proof_carriers:
        merged["coordinate_identity_proof"] = _validated_coordinate_proof(
            proof_carriers, merged, reference,
        )
    else:
        merged.pop("coordinate_identity_proof", None)


def _validated_coordinate_proof(
    proof_carriers: list, merged: dict, reference: dict | None,
):
    from core.resolve.evidence.coordinate_identity import (
        coordinate_native_record_title_matches,
        normalize_coordinate_identity_proof,
        validate_declared_doi_coordinate_proof,
    )

    selected_identifier = merged.get("resolved_identifier")
    if not isinstance(reference, dict) or not isinstance(selected_identifier, dict):
        raise ValueError("Fetch coordinate proof has no selected source binding")
    try:
        normalized_proofs = [
            (
                role,
                normalize_coordinate_identity_proof(proof),
            )
            for role, proof in proof_carriers
        ]
        selected_proof = normalized_proofs[0][1]
        if any(
            proof != selected_proof
            for _role, proof in normalized_proofs[1:]
        ):
            raise ValueError("Fetch coordinate proof projections disagree")
        if not validate_declared_doi_coordinate_proof(
            selected_proof, reference,
            selected_identifier=selected_identifier,
        ):
            raise ValueError("Fetch coordinate proof is not source-valid")
        if not coordinate_native_record_title_matches(
            selected_proof, merged.get("matched_title"),
        ):
            raise ValueError(
                "Fetch canonical title does not match the native coordinate record"
            )
    except (TypeError, ValueError) as exc:
        raise ValueError("Fetch coordinate proof binding is invalid") from exc
    return selected_proof
