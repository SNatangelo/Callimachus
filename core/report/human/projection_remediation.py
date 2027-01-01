# core/report/human/projection_remediation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Remediation and manual-parse diagnostics projection."""

from __future__ import annotations

import re
from typing import Any, Mapping

from core.report.next_steps_run import run_next_steps
from core.report.remediation import (
    completed_report_command,
    remediation_for_assessment_reason,
    remediation_for_manual_parse_signal,
    remediation_for_terminal_cause,
    remediation_for_terminal_resolution,
    technical_task_route,
)
from core.report.verification_projection import accepted_despite_refusal
from .projection_records import JsonValue, _json_value, _records


def _remediation_projection(
    assessment: Mapping[str, Any], pairs: list[Mapping[str, Any]], state: Mapping[str, Any],
) -> dict[str, JsonValue]:
    """Project only catalog-backed guidance and privacy-safe applied facts."""
    guidance = []
    for code in assessment.get("reason_codes", []):
        policy = remediation_for_assessment_reason(code)
        if policy.mechanism == "none":
            continue
        guidance.append({
            "finding_kind": "assessment_reason", "code": code,
            "claim_id": None, "ref_id": None, "scope": None,
            "action": policy.action_id, "mechanism": policy.mechanism,
            "user_override_allowed": policy.user_override_allowed,
            "preserve_automatic_finding": policy.preserve_automatic_finding,
            "child_run_command": (
                completed_report_command(policy) if not policy.child_run_task_routes else None
            ),
            "child_run_routes": [
                {
                    "route_id": route_id, "task_kind": route.task_kind,
                    "child_start_command": route.child_start_command,
                    "answer_modes": list(route.answer_modes),
                    "commands": list(route.commands),
                }
                for route_id in policy.child_run_task_routes
                if (route := technical_task_route(route_id)) is not None
            ],
        })
    for pair in pairs:
        verification = pair.get("verification") or {}
        pair_state = pair.get("pair_state") or {}
        cause = pair_state.get("terminal_cause")
        outcome = verification.get("semantic_outcome")
        if outcome == "supports" and accepted_despite_refusal(outcome, verification.get("assurance")):
            continue
        if cause is not None:
            policy = remediation_for_terminal_cause(cause)
            finding_kind, code = "terminal_cause", cause
        else:
            resolution = verification.get("resolution")
            policy = remediation_for_terminal_resolution(
                resolution, verification.get("semantic_outcome")
            )
            finding_kind, code = "terminal_resolution", resolution
        if policy.mechanism == "none":
            continue
        guidance.append({
            "finding_kind": finding_kind, "code": code,
            "claim_id": pair.get("claim_id"), "ref_id": pair.get("ref_id"),
            "scope": (pair.get("pair_state") or {}).get("scope"),
            "action": policy.action_id, "mechanism": policy.mechanism,
            "user_override_allowed": policy.user_override_allowed,
            "preserve_automatic_finding": policy.preserve_automatic_finding,
            "child_run_command": (
                completed_report_command(policy) if not policy.child_run_task_routes else None
            ),
            "child_run_routes": [
                {
                    "route_id": route_id, "task_kind": route.task_kind,
                    "child_start_command": route.child_start_command,
                    "answer_modes": list(route.answer_modes),
                    "commands": list(route.commands),
                }
                for route_id in policy.child_run_task_routes
                if (route := technical_task_route(route_id)) is not None
            ],
        })
    raw = state.get("remediation", {})
    if not isinstance(raw, Mapping):
        raise ValueError("human report remediation state is invalid")
    interventions = raw.get("interventions", [])
    if not isinstance(interventions, list) or any(not isinstance(item, Mapping) for item in interventions):
        raise ValueError("human report remediation interventions are invalid")
    child_run = raw.get("child_run")
    if child_run is not None and not isinstance(child_run, Mapping):
        raise ValueError("human report remediation child lineage is invalid")
    footnotes = raw.get("footnote_split_required", [])
    if not isinstance(footnotes, list) or any(
        not isinstance(item, Mapping)
        or set(item) != {"note_number"}
        or not isinstance(item.get("note_number"), int)
        or isinstance(item.get("note_number"), bool)
        or item["note_number"] <= 0
        for item in footnotes
    ):
        raise ValueError("human report remediation footnote signals are invalid")
    policy = remediation_for_manual_parse_signal("footnote_source_review")
    route = technical_task_route("footnote_source_split")
    for item in footnotes:
        guidance.append({
            "finding_kind": "manual_parse_signal", "code": "footnote_source_review",
            "claim_id": None, "ref_id": None, "scope": item.get("note_number"),
            "action": policy.action_id, "mechanism": policy.mechanism,
            "user_override_allowed": policy.user_override_allowed,
            "preserve_automatic_finding": policy.preserve_automatic_finding,
            "child_run_command": None,
            "child_run_routes": [] if route is None else [{
                "route_id": route.route_id, "task_kind": route.task_kind,
                "child_start_command": route.child_start_command,
                "answer_modes": list(route.answer_modes), "commands": list(route.commands),
            }],
        })
    intervention_fields = {
        "kind", "effect", "task_id", "answer_id", "claim_id", "ref_id",
        "source_id", "action", "applied_at", "admission_classification",
    }
    safe_interventions = []
    actions_by_kind = {
        "manual_parse_override": {
            "correct_identity", "keep_ambiguous", "keep_unresolved",
            "no_sources", "select_claim", "select_reference", "split_sources",
        },
        "source_identity_attestation": {"attest_identity", "keep_unverified"},
        "operator_fetch": {"submitted"},
        "operator_ocr": {"submitted"},
        "operator_browser": {"submitted"},
        "operator_research": {"submitted"},
    }
    effects_by_kind = {
        "manual_parse_override": {"override", "retained_uncertainty"},
        "source_identity_attestation": {
            "operator_identity_attestation", "retained_uncertainty",
        },
        "operator_fetch": {"operator_supplied_evidence"},
        "operator_ocr": {"operator_supplied_evidence"},
        "operator_browser": {"operator_supplied_evidence"},
        "operator_research": {"operator_submitted_research"},
    }
    for item in interventions:
        if set(item) != intervention_fields:
            raise ValueError("human report remediation intervention has unsupported fields")
        kind = item.get("kind")
        if (
            kind not in actions_by_kind
            or item.get("action") not in actions_by_kind[kind]
            or item.get("effect") not in effects_by_kind[kind]
        ):
            raise ValueError("human report remediation intervention is invalid")
        if kind in {"manual_parse_override", "source_identity_attestation"}:
            if item["action"] in {"keep_ambiguous", "keep_unresolved", "keep_unverified"}:
                expected_effect = "retained_uncertainty"
            elif kind == "source_identity_attestation":
                expected_effect = "operator_identity_attestation"
            else:
                expected_effect = "override"
            if item["effect"] != expected_effect:
                raise ValueError("human report remediation intervention is invalid")
        for field in ("task_id", "answer_id", "action", "applied_at"):
            if not isinstance(item.get(field), str) or not item[field]:
                raise ValueError("human report remediation intervention is invalid")
        for field in ("claim_id", "ref_id", "source_id"):
            if item.get(field) is not None and not isinstance(item[field], str):
                raise ValueError("human report remediation intervention is invalid")
        if item.get("admission_classification") not in {
            "local_operator_unattested", "authority_authenticated_operator",
        }:
            raise ValueError("human report remediation intervention is invalid")
        safe_interventions.append(dict(item))
    safe_child = None
    if child_run is not None:
        if set(child_run) != {"run_origin", "parent_run_id", "provenance"}:
            raise ValueError("human report remediation child lineage has unsupported fields")
        provenance = child_run.get("provenance")
        if not isinstance(provenance, Mapping) or set(provenance) != {
            "parent_run_id", "parent_input_sha256", "parent_report_sha256",
            "parent_journal_sha256", "source_inventory_sha256", "created_at",
        }:
            raise ValueError("human report remediation child provenance has unsupported fields")
        if (
            child_run.get("run_origin") != "remediated_from_completed"
            or not isinstance(child_run.get("parent_run_id"), str)
            or not child_run["parent_run_id"]
            or provenance.get("parent_run_id") != child_run["parent_run_id"]
            or not isinstance(provenance.get("created_at"), str)
            or not provenance["created_at"]
            or any(
                not isinstance(provenance.get(field), str)
                or re.fullmatch(r"[0-9a-f]{64}", provenance[field]) is None
                for field in (
                    "parent_input_sha256", "parent_report_sha256",
                    "parent_journal_sha256", "source_inventory_sha256",
                )
            )
        ):
            raise ValueError("human report remediation child lineage is invalid")
        safe_child = dict(child_run)
    deduped = []
    seen = set()
    for entry in guidance:
        key = tuple(entry.get(field) for field in (
            "finding_kind", "code", "claim_id", "ref_id", "scope", "action"
        ))
        if key not in seen:
            seen.add(key)
            deduped.append(entry)
    return {
        "guidance": sorted(deduped, key=lambda row: tuple(str(row.get(key) or "") for key in ("finding_kind", "code", "claim_id", "ref_id", "action"))),
        "interventions": safe_interventions,
        "child_run": safe_child,
        "next_steps": _json_value(run_next_steps(state)),
    }


def _manual_parse_diagnostics(value: Any) -> list[dict[str, JsonValue]]:
    """Expose adjudication outcomes without answer reasons or operator identity."""
    public_fields = (
        "subject_type", "subject_id", "note_number", "ref_number",
        "claim_id", "ref_id", "status", "action", "source_count",
        "manual_review_required", "task_id", "answer_id", "submitted_at",
        "applied_at", "direction", "candidate_origin", "candidate_score",
        "original_title", "original_doi", "effective_title", "effective_doi",
    )
    return [
        {
            field: _json_value(row[field])
            for field in public_fields
            if field in row
        }
        for row in _records(value, "manual Parse adjudication")
    ]
