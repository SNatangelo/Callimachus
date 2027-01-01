#!/usr/bin/env python3
# core/resolve/identifier_trace.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolved-identifier summary and strong-trace projection helpers."""

def _resolved_identifier_summary(result: dict | None) -> dict | None:
    if not isinstance(result, dict):
        return None
    summary = result.get("resolved_identifier")
    return summary if isinstance(summary, dict) else None


def _resolved_identifier_from_strong_trace(
    decision: object,
    *,
    status: str,
    resolution_basis: str | None,
) -> dict | None:
    """Project a selected identifier from the resolver's typed strong trace."""
    if status != "resolved":
        return None
    identity_state = getattr(decision, "identity_state", None)
    if not isinstance(identity_state, str):
        return None
    trace_shape = {
        "resolved_strong_declared": (
            "declared_present", "present", "declared_validation",
        ),
        "resolved_strong_discovered": (
            "strong_discovery", "found", "discovered_validation",
        ),
    }.get(identity_state)
    identity = getattr(decision, "identity", None)
    if trace_shape is None or identity is None:
        return None
    scheme = getattr(identity, "scheme", None)
    value = getattr(identity, "value", None)
    if (
        not isinstance(scheme, str) or scheme not in {"doi", "pmid"}
        or getattr(identity, "is_strong", None) is not True
        or getattr(identity, "class_", None) != "global"
        or not isinstance(value, str) or not value or value.strip() != value
    ):
        return None

    trace = getattr(decision, "trace", None)
    if not isinstance(trace, list):
        return None

    def unique_stage(name: str) -> dict | None:
        rows = [
            row for row in trace
            if isinstance(row, dict) and row.get("stage") == name
        ]
        return rows[0] if len(rows) == 1 else None

    identity_stage_name, identity_outcome, validation_stage_name = trace_shape
    identity_stage = unique_stage(identity_stage_name)
    validation_stage = unique_stage(validation_stage_name)
    confirmation_stage = unique_stage("strong_confirmed")
    final_stage = unique_stage("final_resolution")
    identity_detail = identity_stage.get("detail") if identity_stage else None
    validation_detail = validation_stage.get("detail") if validation_stage else None
    confirmation_detail = confirmation_stage.get("detail") if confirmation_stage else None
    final_detail = final_stage.get("detail") if final_stage else None
    validated_via = (
        validation_detail.get("via") if isinstance(validation_detail, dict) else None
    )
    if (
        not isinstance(identity_detail, dict)
        or identity_stage.get("outcome") != identity_outcome
        or identity_detail.get("scheme") != scheme
        or identity_detail.get("value") != value
        or identity_detail.get("is_strong") is not True
        or identity_detail.get("class_") != "global"
        or not isinstance(validation_detail, dict)
        or validation_stage.get("outcome") != "matched"
        or validation_detail.get("status") != "resolved"
        or not isinstance(validated_via, str)
        or not validated_via.strip()
        or validated_via.strip() != validated_via
        or not isinstance(confirmation_detail, dict)
        or confirmation_stage.get("outcome") != "confirmed"
        or confirmation_detail.get("identity_state") != identity_state
        or confirmation_detail.get("resolution_basis") != resolution_basis
        or not isinstance(final_detail, dict)
        or final_stage.get("outcome") != identity_state
        or final_detail.get("status") != "resolved"
        or final_detail.get("via") != validated_via
    ):
        return None
    return {
        "type": scheme,
        "value": value,
        "validated_via": validated_via,
    }
