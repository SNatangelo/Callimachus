#!/usr/bin/env python3
# core/report/integrity_projection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report integrity projection: fail-closed validation of authority and run-local integrity state."""

from __future__ import annotations

from importlib import import_module

from core.infra.integrity import IntegrityGateError, RunIntegrityGate
from core.report.io import _repo_open


_REPORT_INTEGRITY_STATES = {"clean", "debug_overridden", "unverifiable"}
_OVERRIDE_REPORT_FIELDS = (
    "override_id",
    "violation_id",
    "reason",
    "authenticated_caller",
    "created_at",
    "authority_id",
)
_RECOVERY_REPORT_FIELDS = (
    "recovery_id",
    "subject_scope",
    "transition_id",
    "expected_checkpoint_id",
    "last_heartbeat_at",
    "observed_manifest_sha256",
    "restored_manifest_sha256",
    "database_changed",
    "difference_count",
    "action_count",
    "created_at",
    "authority_id",
)


def _report_override_rows(audit_records) -> list[dict]:
    if audit_records is None:
        return []
    if not isinstance(audit_records, dict):
        raise IntegrityGateError("integrity authority audit records are malformed")
    rows = audit_records.get("overrides", [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise IntegrityGateError("integrity authority overrides are malformed")
    return [
        {field: row.get(field) for field in _OVERRIDE_REPORT_FIELDS}
        for row in rows
    ]


def _report_recovery_rows(audit_records) -> list[dict]:
    if audit_records is None:
        return []
    if not isinstance(audit_records, dict):
        raise IntegrityGateError("integrity authority audit records are malformed")
    rows = audit_records.get("recoveries", [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise IntegrityGateError("integrity authority crash recoveries are malformed")
    return [
        {field: row.get(field) for field in _RECOVERY_REPORT_FIELDS}
        for row in rows
    ]


def _validate_debug_settings(debug_mode, debug_labels) -> tuple[bool, list[str]]:
    if type(debug_mode) is not bool:
        raise IntegrityGateError("report debug mode is malformed")
    if (
        not isinstance(debug_labels, list)
        or any(not isinstance(label, str) or not label for label in debug_labels)
    ):
        raise IntegrityGateError("report debug labels are malformed")
    return debug_mode, list(debug_labels)


def _authority_subject_projection(label: str, checked: dict) -> dict:
    if not isinstance(checked, dict):
        raise IntegrityGateError(f"{label} integrity result is malformed")
    status = checked.get("status")
    if status not in {"clean", "debug_overridden"}:
        raise IntegrityGateError(f"{label} integrity state is not reportable")
    if type(checked.get("audit_ready")) is not bool:
        raise IntegrityGateError(f"{label} audit readiness is malformed")
    trust_domain_isolated = checked.get("trust_domain_isolated") is True
    return {
        "state": status if trust_domain_isolated else "unverifiable",
        "audit_ready": checked["audit_ready"] if trust_domain_isolated else False,
        "trust_domain_isolated": trust_domain_isolated,
        "overrides": _report_override_rows(checked.get("audit_records")),
        "crash_recoveries": _report_recovery_rows(
            checked.get("audit_records")
        ),
    }


def _run_debug_settings(run_dir: str) -> tuple[bool, list[str]]:
    repository = _repo_open(run_dir)
    if repository is None:
        raise IntegrityGateError("report integrity repository is unavailable")
    try:
        debug_mode = repository.get_run_setting("debug_mode", False)
        debug_labels = repository.get_run_setting("debug_labels", [])
    finally:
        repository.close()
    return _validate_debug_settings(debug_mode, debug_labels)


def _validate_report_integrity(integrity) -> dict:
    if not isinstance(integrity, dict):
        raise IntegrityGateError("report integrity projection is malformed")
    debug_mode, debug_labels = _validate_debug_settings(
        integrity.get("debug_mode"), integrity.get("debug_labels")
    )
    subjects = {}
    for key, label in (("run", "run"), ("content_store", "content store")):
        subject = integrity.get(key)
        if not isinstance(subject, dict):
            raise IntegrityGateError(f"{label} integrity projection is malformed")
        state = subject.get("state")
        if state not in _REPORT_INTEGRITY_STATES:
            raise IntegrityGateError(f"{label} integrity state is malformed")
        audit_ready = subject.get("audit_ready")
        if type(audit_ready) is not bool:
            raise IntegrityGateError(f"{label} audit readiness is malformed")
        if state != "clean" and audit_ready:
            raise IntegrityGateError(f"{label} audit readiness contradicts its state")
        overrides = subject.get("overrides")
        if not isinstance(overrides, list) or any(
            not isinstance(row, dict) for row in overrides
        ):
            raise IntegrityGateError(f"{label} integrity overrides are malformed")
        recoveries = subject.get("crash_recoveries", [])
        if not isinstance(recoveries, list) or any(
            not isinstance(row, dict) for row in recoveries
        ):
            raise IntegrityGateError(
                f"{label} integrity crash recoveries are malformed"
            )
        subjects[key] = {
            "state": state,
            "audit_ready": audit_ready,
            "overrides": [
                {field: row.get(field) for field in _OVERRIDE_REPORT_FIELDS}
                for row in overrides
            ],
            "crash_recoveries": [
                {field: row.get(field) for field in _RECOVERY_REPORT_FIELDS}
                for row in recoveries
            ],
        }
    audit_ready = integrity.get("audit_ready")
    expected_audit_ready = (
        subjects["run"]["audit_ready"]
        and subjects["content_store"]["audit_ready"]
        and not debug_mode
    )
    if type(audit_ready) is not bool or audit_ready != expected_audit_ready:
        raise IntegrityGateError("report audit readiness is malformed")
    return {
        **subjects,
        "debug_mode": debug_mode,
        "debug_labels": debug_labels,
        "audit_ready": audit_ready,
    }


def trusted_report_integrity(
    gate: RunIntegrityGate,
    run_dir: str,
    *,
    debug_override: bool = False,
    override_reason: str | None = None,
) -> dict:
    """Project current authority state before report bytes are rendered."""
    run_checked = gate.preflight(
        run_dir,
        debug_override=debug_override,
        override_reason=override_reason,
    )
    content_checked = gate.preflight_content_store(
        run_dir,
        debug_override=debug_override,
        override_reason=override_reason,
    )
    run_projection = _authority_subject_projection("run", run_checked)
    content_projection = _authority_subject_projection(
        "content store", content_checked
    )
    run_authority_debug = run_checked.get("debug_mode", False)
    content_authority_debug = content_checked.get("debug_mode", False)
    if (
        type(run_authority_debug) is not bool
        or type(content_authority_debug) is not bool
    ):
        raise IntegrityGateError("integrity authority debug state is malformed")
    # patched on core.report.render in tests: resolve at call time
    debug_mode, debug_labels = import_module("core.report.render")._run_debug_settings(run_dir)
    debug_mode = (
        debug_mode
        or run_authority_debug
        or content_authority_debug
        or run_checked.get("status") == "debug_overridden"
        or content_checked.get("status") == "debug_overridden"
        or run_projection["state"] == "debug_overridden"
        or content_projection["state"] == "debug_overridden"
    )
    return _validate_report_integrity({
        "run": run_projection,
        "content_store": content_projection,
        "debug_mode": debug_mode,
        "debug_labels": debug_labels,
        "audit_ready": (
            run_projection["audit_ready"]
            and content_projection["audit_ready"]
            and not debug_mode
        ),
    })


def _state_without_authority(repository, summary: dict) -> str | None:
    """The mirror's state, without calling a finished step a violation.

    Only the authority knows whether a step was open when a change was seen, and
    the mirror has no copy of its answer.  A signed checkpoint that continues
    from the one the change was compared with may have settled it: that is
    neither a violation nor a proof of the opposite.
    """
    state = summary.get("state")
    if state != "violated":
        return state
    continued = {
        row["previous_checkpoint_id"] for row in repository.list_artifact_checkpoints()
    }
    unresolved = set(summary["unresolved_violation_ids"])
    if any(
        row["expected_checkpoint_id"] not in continued
        for row in summary["violations"] if row["violation_id"] in unresolved
    ):
        return state
    latest = summary["latest_checkpoint"]["integrity_state"]
    return latest if latest == "debug_overridden" else "unverifiable"


def _local_report_integrity(run_dir: str) -> dict:
    """Fail-closed projection for pure rendering without a live authority."""
    repository = _repo_open(run_dir)
    if repository is None:
        raise IntegrityGateError("report integrity repository is unavailable")
    try:
        run_summary = repository.artifact_integrity_summary()
        state = (
            _state_without_authority(repository, run_summary)
            if isinstance(run_summary, dict) else None
        )
        assurance = repository.get_execution_assurance()
        debug_mode = repository.get_run_setting("debug_mode", False)
        debug_labels = repository.get_run_setting("debug_labels", [])
    finally:
        repository.close()
    if not isinstance(run_summary, dict):
        raise IntegrityGateError("run-local integrity summary is malformed")
    if state == "violated":
        raise IntegrityGateError(
            "files of this run differ from their signed record; the report cannot be written"
        )
    if state not in _REPORT_INTEGRITY_STATES:
        raise IntegrityGateError("run-local integrity state is malformed")
    debug_mode, debug_labels = _validate_debug_settings(debug_mode, debug_labels)
    audit_ready = run_summary.get("audit_ready")
    if type(audit_ready) is not bool or (state != "clean" and audit_ready):
        raise IntegrityGateError("run-local audit readiness is malformed")
    overrides = run_summary.get("overrides", [])
    if not isinstance(overrides, list) or any(
        not isinstance(row, dict) for row in overrides
    ):
        raise IntegrityGateError("run-local integrity overrides are malformed")
    recoveries = run_summary.get("crash_recoveries", [])
    if not isinstance(recoveries, list) or any(
        not isinstance(row, dict) for row in recoveries
    ):
        raise IntegrityGateError(
            "run-local integrity crash recoveries are malformed"
        )
    debug_mode = debug_mode or state == "debug_overridden"
    if assurance.protection != "agent_attested":
        if state == "clean":
            state = "unverifiable"
        audit_ready = False
    return _validate_report_integrity({
        "run": {
            "state": state,
            "audit_ready": audit_ready,
            "overrides": [
                {field: row.get(field) for field in _OVERRIDE_REPORT_FIELDS}
                for row in overrides
            ],
            "crash_recoveries": [
                {field: row.get(field) for field in _RECOVERY_REPORT_FIELDS}
                for row in recoveries
            ],
        },
        "content_store": {
            "state": "unverifiable",
            "audit_ready": False,
            "overrides": [],
            "crash_recoveries": [],
        },
        "debug_mode": debug_mode,
        "debug_labels": list(debug_labels),
        "audit_ready": False,
    })


def _execution_assurance_projection(run_dir: str) -> dict:
    repository = _repo_open(run_dir)
    if repository is None:
        raise IntegrityGateError("execution assurance repository is unavailable")
    try:
        assurance = repository.get_execution_assurance()
    finally:
        repository.close()
    return {
        "initial_origin": assurance.initial_origin,
        "protection": assurance.protection,
        "agent_identity": assurance.agent_identity,
        "failure_reason": assurance.failure_reason,
        "acknowledged_at": assurance.acknowledged_at,
    }
