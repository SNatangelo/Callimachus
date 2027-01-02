# core/app/phases/verify_identity_gate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Verify phase: source-identity gate for each claim/source pair.

Decides, before any claim-evidence task exists, whether the bibliographic
identity of a pair's source admits semantic verification.  A pair that is not
admitted is terminalized here as a nonsemantic ``uncertain`` outcome, or routed
to an automatic Guided Fetch ``keep_unverified`` review.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re

from core.app.runtime.fetch_audit import record_identity_anomaly
from core.app.runtime.sources import ABSTRACT_SCOPES
from core.verify.user_supplied_not_found import source_identity_evidence
from core.verify.identity_gate import (
    attestation_block_terminal_cause,
    bibliographic_abstract_identity_admitted,
    bibliographic_identity_admitted,
    source_identity_attestation_block_reason,
)


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class PairIdentityGate:
    """Outcome of the identity gate for one claim/source pair.

    ``admitted`` is True when the pair may receive a claim-evidence task.
    ``identity_task_created`` is True when the gate created one
    source-identity attestation task.  ``automatic_skip`` holds
    ``(identity_task_id, target_sha256, skip_answer_id)`` when an operator
    Guided Fetch skip must be admitted as ``keep_unverified``.
    """

    admitted: bool
    identity_task_created: bool = False
    automatic_skip: tuple[str, str, str] | None = None


_ADMITTED = PairIdentityGate(admitted=True)
_TERMINALIZED = PairIdentityGate(admitted=False)


def _verify_task_id(claim_id, reference_id, scope, input_generation=""):
    identity = f"verify:{claim_id}:{reference_id}:{scope}"
    return f"{identity}:{input_generation}" if input_generation else identity


def _current_input_generation(repository, claim, reference, scope):
    state = repository.get_verification_pair_state(
        claim_id=claim.get("id"), ref_id=reference.get("id"), scope=scope,
    )
    return state.get("input_generation", "") if state is not None else ""


def _source_identity_attestation_task_id(source_text_id: str) -> str:
    digest = hashlib.sha256(source_text_id.encode("utf-8")).hexdigest()
    return f"verify-identity:{digest[:24]}"


def _identity_gate_task(target: dict, source_entry: dict | None = None) -> dict:
    evidence = {
        **target["source_identity"],
        "resolve": target["resolve_identity"],
    }
    if isinstance(source_entry, dict):
        evidence["source_ref"] = source_entry.get("source_ref")
        evidence["arxiv_version"] = source_entry.get("arxiv_version")
    return {
        "source_tier": target["source_tier"],
        "reference": target["reference"],
        "source_identity_evidence": evidence,
    }


def _stored_abstract_identity_task(target: dict, entry: dict) -> dict | None:
    """The identity task of an abstract judged on the run's stored identity.

    Emission and execution judge the same record: a conflict that only the
    stored Resolve identity shows must close the pair before a task exists.
    ``None`` when the source row carries no Resolve record.
    """
    current_resolve = entry.get("_resolve_result")
    if not isinstance(current_resolve, dict):
        return None
    task = _identity_gate_task(target, entry)
    task["source_identity_evidence"]["resolve"] = {
        **current_resolve,
        **target["resolve_identity"],
    }
    return task


def _operator_kept_source_unverified(repository, entry: dict) -> bool:
    """Keep an applied negative identity decision binding across code updates."""
    source_text_id = entry.get("source_text_id")
    owner_ref_id = (entry.get("_identity_reference") or {}).get("id")
    if not isinstance(source_text_id, str) or not source_text_id:
        return False
    if not isinstance(owner_ref_id, str) or not owner_ref_id:
        return False
    record = repository.get_task(_source_identity_attestation_task_id(source_text_id))
    if record is None or record.status != "applied":
        return False
    decision = repository.source_identity_attestation_for(source_text_id)
    if decision is None or decision.get("action") != "keep_unverified":
        return False
    target = repository.source_identity_attestation_target(
        ref_id=owner_ref_id,
        source_text_id=source_text_id,
    )
    if (
        decision.get("ref_id") != owner_ref_id
        or decision.get("target_sha256") != target.get("target_sha256")
        or target.get("source_text_id") != source_text_id
        or target.get("source_text_sha256") != entry.get("sha256")
    ):
        raise SystemExit("applied source-identity skip is inconsistent")
    return True


def _require_identity_attestation_task(
    record, expected: dict | None = None,
) -> None:
    payload = record.task_payload or {}
    if (
        record.slot not in {"fetch", "verify"}
        or record.ref_id is None
        or record.claim_id is not None
        or record.scope is not None
        or payload.get("kind") != "source_identity_attestation"
        or payload.get("ref_id") != record.ref_id
        or not isinstance(payload.get("source_text_id"), str)
        or not _SHA256_RE.fullmatch(str(payload.get("source_text_sha256") or ""))
        or not _SHA256_RE.fullmatch(str(payload.get("target_sha256") or ""))
        or "stored_path" in payload
        or "source_text" in payload
    ):
        raise SystemExit(
            "persisted source-identity attestation uses an unsupported contract"
        )
    if expected is not None and any(
        payload.get(key) != expected.get(key)
        for key in (
            "ref_id",
            "source_text_id",
            "source_text_sha256",
            "target_sha256",
        )
    ):
        raise SystemExit(
            "persisted source-identity attestation differs from the frozen source"
        )


def _terminalize_identity_unverified(
    repository, claim, reference, scope, *,
    cause: str = "bibliographic_identity_not_corroborated",
) -> None:
    generation = _current_input_generation(repository, claim, reference, scope)
    task_id = _verify_task_id(claim.get("id"), reference.get("id"), scope, generation)
    existing = repository.get_task(task_id)
    if existing is not None and existing.status == "applied":
        pair = repository.get_verification_pair_state(
            claim_id=claim.get("id"),
            ref_id=reference.get("id"),
            scope=scope,
        )
        if (
            pair is not None
            and pair.get("status") == "uncertain"
            and pair.get("terminal_cause")
            == cause
        ):
            # This exact nonsemantic terminal is the durable record of a
            # keep_unverified decision.  A resumed Verify phase must preserve
            # it rather than treating its runner-owned task as semantic work.
            return
        raise SystemExit(
            "cannot keep source identity unverified after semantic verification"
        )
    repository.ensure_verification_pair(
        claim_id=claim.get("id"),
        ref_id=reference.get("id"),
        scope=scope,
        input_generation=generation,
    )
    repository.claim_verification_pair_terminal(
        claim_id=claim.get("id"),
        ref_id=reference.get("id"),
        scope=scope,
        status="uncertain",
        outcome=None,
        cause=cause,
        input_generation=generation,
    )
    if existing is not None:
        payload = dict(existing.task_payload or {})
        payload["status"] = "done"
        repository.apply_task(task_id, task_payload=payload)


def _close_unanswered_verify_identity_task(repository, record) -> None:
    """Close an old Verify review without treating it as an identity decision."""
    if record is None:
        return
    if record.slot != "verify":
        raise SystemExit(
            "unapplied Fetch source-identity attestation reached Verify"
        )
    if record.status == "pending":
        repository.cancel_task(record.task_id)
    elif record.status == "cancelled":
        return
    elif record.status == "answered":
        raise SystemExit("source-identity attestation answer was not applied")
    elif record.status == "applied":
        raise SystemExit("applied source-identity attestation has no decision")
    else:
        raise SystemExit("source-identity attestation has an unsupported status")


def gate_pair_identity(
    repository, claim, reference, scope, entry, *,
    source_record, source_text, skip_intents,
) -> PairIdentityGate:
    """Run the source-identity gate for one pair whose source text was read.

    Only full-text and abstract scopes are gated; any other scope is admitted.
    Every non-admitted outcome has already been persisted (terminal pair or
    attestation task) when this returns; fail-closed contract violations raise
    ``SystemExit`` exactly as before.
    """
    if not (scope.startswith("fulltext") or scope in ABSTRACT_SCOPES):
        return _ADMITTED
    identity_task = {
        "reference": entry.get("_identity_reference"),
        "source_identity_evidence": source_identity_evidence(
            entry, entry.get("_resolve_result") or {},
        ),
    }
    if _operator_kept_source_unverified(repository, entry):
        _terminalize_identity_unverified(
            repository, claim, reference, scope,
        )
        return _TERMINALIZED
    identity_gate_unavailable = False
    if scope.startswith("fulltext"):
        try:
            identity_admitted = bibliographic_identity_admitted(
                identity_task, source_text,
            )
        except Exception as exc:
            owner_ref_id = (entry.get("_identity_reference") or {}).get("id")
            record_identity_anomaly(
                repository,
                owner_ref_id or reference.get("id"),
                phase="verify",
                stage="identity_admission",
                error=exc,
            )
            identity_admitted = False
            identity_gate_unavailable = True
    else:
        identity_task["source_tier"] = entry.get("tier")
        try:
            identity_admitted = bibliographic_abstract_identity_admitted(
                identity_task, source_text,
            )
            if identity_admitted:
                stored_task = _stored_abstract_identity_task(
                    repository.source_identity_attestation_target(
                        ref_id=(entry.get("_identity_reference") or {}).get("id"),
                        source_text_id=entry.get("source_text_id"),
                    ),
                    entry,
                )
                identity_admitted = bibliographic_abstract_identity_admitted(
                    stored_task, source_text,
                )
        except Exception as exc:
            owner_ref_id = (entry.get("_identity_reference") or {}).get("id")
            record_identity_anomaly(
                repository,
                owner_ref_id or reference.get("id"),
                phase="verify",
                stage="identity_admission",
                error=exc,
            )
            identity_admitted = False
            identity_gate_unavailable = True
    source_text_id = entry.get("source_text_id")
    owner_ref_id = (entry.get("_identity_reference") or {}).get("id")
    if identity_admitted:
        if (
            isinstance(source_text_id, str)
            and source_text_id
            and isinstance(owner_ref_id, str)
            and owner_ref_id
        ):
            existing = repository.get_task(
                _source_identity_attestation_task_id(source_text_id)
            )
            if existing is not None and existing.status == "pending":
                _require_identity_attestation_task(existing)
                _close_unanswered_verify_identity_task(
                    repository, existing,
                )
        return _ADMITTED

    if (
        not isinstance(source_text_id, str)
        or not source_text_id
        or not isinstance(owner_ref_id, str)
        or not owner_ref_id
    ):
        exc = RuntimeError(
            "source-identity attestation target is unavailable"
        )
        record_identity_anomaly(
            repository,
            reference.get("id"),
            phase="verify",
            stage="identity_target",
            error=exc,
        )
        _terminalize_identity_unverified(
            repository,
            claim,
            reference,
            scope,
            cause="source_identity_target_unavailable",
        )
        return _TERMINALIZED
    try:
        target = repository.source_identity_attestation_target(
            ref_id=owner_ref_id,
            source_text_id=source_text_id,
        )
    except (RuntimeError, ValueError) as exc:
        record_identity_anomaly(
            repository,
            owner_ref_id,
            phase="verify",
            stage="identity_target",
            error=exc,
        )
        _terminalize_identity_unverified(
            repository,
            claim,
            reference,
            scope,
            cause="source_identity_target_unavailable",
        )
        return _TERMINALIZED
    if (
        target["source_text_sha256"] != entry.get("sha256")
        or target["source_text_id"] != source_text_id
    ):
        exc = RuntimeError(
            "source-identity attestation source binding changed"
        )
        record_identity_anomaly(
            repository,
            owner_ref_id,
            phase="verify",
            stage="identity_target_binding",
            error=exc,
        )
        _terminalize_identity_unverified(
            repository,
            claim,
            reference,
            scope,
            cause="source_identity_target_unavailable",
        )
        return _TERMINALIZED
    identity_task = _identity_gate_task(target, entry)
    decision = repository.source_identity_attestation_for(
        source_text_id,
    )
    if decision is not None:
        if (
            decision.get("ref_id") != owner_ref_id
            or decision.get("target_sha256")
            != target["target_sha256"]
        ):
            raise SystemExit(
                "applied source-identity attestation is inconsistent"
            )
        if decision.get("action") == "keep_unverified":
            _terminalize_identity_unverified(
                repository, claim, reference, scope,
            )
            return _TERMINALIZED
        admitted_after_attestation = (
            bibliographic_abstract_identity_admitted(
                identity_task,
                source_text,
                identity_attested=True,
            )
            if scope in ABSTRACT_SCOPES
            else bibliographic_identity_admitted(
                identity_task,
                source_text,
                identity_attested=True,
            )
        )
        if decision.get("action") != "attest_identity" or not admitted_after_attestation:
            raise SystemExit(
                "applied source-identity attestation is not admissible"
            )
        return _ADMITTED

    identity_task_id = _source_identity_attestation_task_id(
        source_text_id,
    )
    existing = repository.get_task(identity_task_id)
    if existing is not None:
        _require_identity_attestation_task(existing)
        existing_payload = existing.task_payload or {}
        if existing_payload.get("source_text_id") != source_text_id:
            raise SystemExit(
                "persisted source-identity task id collides with another source"
            )
        if existing.status == "applied":
            raise SystemExit(
                "applied source-identity attestation has no decision"
            )
        if existing.status == "answered":
            raise SystemExit(
                "source-identity attestation answer was not applied"
            )
    try:
        block_reason = source_identity_attestation_block_reason(
            identity_task, source_text,
        )
    except Exception as exc:
        record_identity_anomaly(
            repository,
            owner_ref_id,
            phase="verify",
            stage="identity_attestation_eligibility",
            error=exc,
        )
        if existing is not None:
            _close_unanswered_verify_identity_task(
                repository, existing,
            )
        _terminalize_identity_unverified(
            repository,
            claim,
            reference,
            scope,
            cause="source_identity_check_unavailable",
        )
        return _TERMINALIZED

    existing_matches_target = existing is None or all(
        (existing.task_payload or {}).get(key) == target.get(key)
        for key in (
            "ref_id",
            "source_text_id",
            "source_text_sha256",
            "target_sha256",
        )
    )
    if existing is not None and existing.status == "pending":
        if existing_matches_target:
            _require_identity_attestation_task(existing, target)
        else:
            record_identity_anomaly(
                repository,
                owner_ref_id,
                phase="verify",
                stage="identity_target_binding",
                error=RuntimeError(
                    "pending source-identity review has a stale target"
                ),
            )
            _close_unanswered_verify_identity_task(
                repository, existing,
            )
            _terminalize_identity_unverified(
                repository,
                claim,
                reference,
                scope,
                cause="source_identity_target_unavailable",
            )
            return _TERMINALIZED

    if block_reason is not None:
        if existing is not None:
            _close_unanswered_verify_identity_task(
                repository, existing,
            )
        _terminalize_identity_unverified(
            repository, claim, reference, scope,
            cause=attestation_block_terminal_cause(block_reason),
        )
        return _TERMINALIZED

    from core.app.commands.tasks import guided_fetch_identity_skip_answer_id

    skip_answer_id = guided_fetch_identity_skip_answer_id(
        source_record,
        owner_ref_id,
        entry.get("tier"),
        skip_intents,
    )
    if skip_answer_id is not None and (
        existing is None or existing.status == "pending"
    ):
        identity_task_created = False
        if existing is None:
            repository.create_source_identity_attestation(
                task_id=identity_task_id,
                ref_id=owner_ref_id,
                source_text_id=source_text_id,
                instructions=(
                    "Confirm whether this exact source text is the cited "
                    "work. Answer attest_identity or keep_unverified, "
                    "binding the answer to target_sha256 and giving a reason."
                ),
            )
            identity_task_created = True
        return PairIdentityGate(
            admitted=False,
            identity_task_created=identity_task_created,
            automatic_skip=(
                identity_task_id,
                target["target_sha256"],
                skip_answer_id,
            ),
        )

    if existing is not None:
        _close_unanswered_verify_identity_task(
            repository, existing,
        )
    _terminalize_identity_unverified(
        repository,
        claim,
        reference,
        scope,
        cause=(
            "source_identity_check_unavailable"
            if identity_gate_unavailable
            else "bibliographic_identity_not_corroborated"
        ),
    )
    return _TERMINALIZED
