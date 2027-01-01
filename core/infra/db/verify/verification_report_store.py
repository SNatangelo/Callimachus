#!/usr/bin/env python3
# core/infra/db/verify/verification_report_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository verification terminals, gate readiness and report inputs (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

from typing import Any
from core.infra.db.row_projection import _citation_dict, _claim_dict, _reference_dict
from core.infra.db.projections import _run_dict, _source_text_dict, _task_answer_dict, _task_dict
from core.infra.db.resolve.result_records import _resolve_result_export_dict
from core.infra.db.value_contracts import _clean_text, _validate_identifier
from core.infra.db.repository_helpers import _now
from core.infra.db.verify.secondhand_storage import NOT_PERFORMED_SQL

JsonDict = dict[str, Any]


def add_verification_pair_active_elapsed(
    repo, *, claim_id: str, ref_id: str, scope: str, elapsed_ms: float,
    input_generation: str = "",
) -> None:
    """Charge active LLM work to a pair, never queue/backoff time."""
    if elapsed_ms <= 0:
        return
    claim_id = _validate_identifier("claim_id", claim_id)
    ref_id = _validate_identifier("ref_id", ref_id)
    with repo._conn:
        repo._conn.execute(
            """
                UPDATE verification_pair_state
                SET active_elapsed_ms = active_elapsed_ms + ?
                WHERE claim_id = ? AND ref_id = ? AND scope = ? AND input_generation = ? AND status = 'open'
                """,
            (float(elapsed_ms), claim_id, ref_id, _clean_text(scope) or "", input_generation),
        )


def claim_verification_pair_terminal(
    repo,
    *,
    claim_id: str,
    ref_id: str,
    scope: str,
    status: str,
    outcome: str | None,
    cause: str | None,
    call_id: str | None = None,
    input_generation: str = "",
    applied_task_id: str | None = None,
) -> bool:
    """Atomically move one OPEN pair to a single terminal state.

    The append-only transition is written in the same transaction as the
    compare-and-set update.  A false return means another worker won.
    ``applied_task_id`` names the pending claim-evidence task that produced
    the terminal: it is applied in the same transaction, so no interruption
    can leave a terminal pair beside its unapplied task.
    """
    if status not in {
        "accepted", "uncertain", "exhausted", "deadline_exceeded",
        "cancelled", "infrastructure_error",
    }:
        raise ValueError(f"invalid verification terminal status: {status}")
    claim_id = _validate_identifier("claim_id", claim_id)
    ref_id = _validate_identifier("ref_id", ref_id)
    scope = _clean_text(scope) or ""
    now = _now()
    with repo._conn:
        cursor = repo._conn.execute(
            """
                UPDATE verification_pair_state
                SET status = ?, terminal_outcome = ?, terminal_cause = ?,
                    winner_call_id = ?, terminal_at = ?
                WHERE claim_id = ? AND ref_id = ? AND scope = ? AND input_generation = ? AND status = 'open'
                """,
            (status, _clean_text(outcome), _clean_text(cause),
             _clean_text(call_id), now, claim_id, ref_id, scope, input_generation),
        )
        if cursor.rowcount != 1:
            state = repo._conn.execute(
                """
                    SELECT status,input_generation FROM verification_pair_state
                    WHERE claim_id = ? AND ref_id = ? AND scope = ?
                    """,
                (claim_id, ref_id, scope),
            ).fetchone()
            if state is None:
                raise RuntimeError(
                    "verification pair state missing before terminal persistence")
            if state["input_generation"] != input_generation:
                return False
            if state["status"] == "open":
                raise RuntimeError(
                    "verification pair CAS failed while pair remained open")
            return False
        repo._conn.execute(
            """
                INSERT INTO verification_pair_transitions(
                  claim_id, ref_id, scope, input_generation, from_status, to_status, call_id, cause, created_at
                ) VALUES(?, ?, ?, ?, 'open', ?, ?, ?, ?)
                """,
            (claim_id, ref_id, scope, input_generation, status, _clean_text(call_id),
             _clean_text(cause), now),
        )
        if applied_task_id is not None:
            applied = repo._conn.execute(
                """
                    UPDATE tasks
                    SET status = 'applied', applied_at = ?,
                        last_error_stage=NULL,last_error_type=NULL,
                        last_error_message=NULL,last_error_traceback=NULL
                    WHERE task_id = ? AND slot = 'verify' AND task_kind = 'claim_evidence'
                      AND claim_id = ? AND ref_id = ? AND COALESCE(scope, '') = ?
                      AND status IN ('pending', 'answered')
                      AND EXISTS (
                        SELECT 1 FROM task_claim_evidence_details AS detail
                        WHERE detail.task_id = tasks.task_id
                          AND detail.input_generation = ?
                      )
                    """,
                (now, applied_task_id, claim_id, ref_id, scope, input_generation),
            )
            if applied.rowcount != 1:
                raise RuntimeError(
                    "claim-evidence terminal names a task that is not this pair's pending task")
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))
    return True


def list_verification_lifecycle_violations(repo) -> list[JsonDict]:
    """Return deterministic diagnostics from authoritative typed facts."""
    rows = repo._conn.execute(
        """
            SELECT
              'terminal_pair_verify_task_not_applied' AS code,
              state.claim_id AS claim_id,
              state.ref_id AS ref_id,
              state.scope AS scope,
              task.task_id AS task_id,
              task.status AS task_status
            FROM verification_pair_state AS state
            JOIN tasks AS task
             ON task.slot = 'verify'
             AND task.claim_id = state.claim_id
             AND task.ref_id = state.ref_id
             AND COALESCE(task.scope, '') = state.scope
             AND (task.task_kind <> 'claim_evidence' OR EXISTS (
               SELECT 1 FROM task_claim_evidence_details AS detail
               WHERE detail.task_id=task.task_id AND detail.input_generation=state.input_generation
             ))
            WHERE state.status != 'open'
              AND COALESCE(task.scope, '') != 'composition'
              AND task.status != 'applied'
            ORDER BY claim_id, ref_id, scope, code, task_id
            """
    ).fetchall()
    return [dict(row) for row in rows]


def verify_run_gate_readiness(repo) -> JsonDict:
    parse = repo.effective_parse_payload()
    corrected = bool(parse.get("source_corrections"))
    if corrected:
        expected_pairs = {(row["claim_id"], row["ref_id"]) for row in parse.get("citations", ())
                          if row.get("claim_id") and row.get("ref_id")}
    else:
        expected_pairs = {(row.claim_id, row.ref_id) for row in repo.list_citations()}
    refs_with_text = {
        row.ref_id for row in repo.list_source_texts()
        if row.tier in {"fulltext", "abstract"}
        or (row.tier == "web" and row.origin == "googlebooks")
    }
    unreadable_refs = {
        row["ref_id"]
        for row in repo._conn.execute(
            "SELECT DISTINCT ref_id FROM unreadable_sources "
            "WHERE ref_id IS NOT NULL AND ocr_status != 'done'"
        ).fetchall()
    }
    verification_facts = repo.current_verification_payloads() if corrected else repo.verification_raw_payloads()
    terminals = {
        (row["claim_id"], row["ref_id"])
        for row in verification_facts["pair_states"]
        if row["status"] != "open"
    }
    accepted_pairs = {
        (row["claim_id"], row["ref_id"])
        for row in verification_facts["pair_states"]
        if row["status"] == "accepted"
    }
    skipped = sorted(
        pair for pair in expected_pairs
        if pair[1] in refs_with_text and pair[1] not in unreadable_refs
        and pair not in terminals
    )
    no_text = sorted(
        pair for pair in expected_pairs
        if pair[1] not in refs_with_text and pair[1] not in unreadable_refs
    )
    pending_ocr = sorted(pair for pair in expected_pairs if pair[1] in unreadable_refs)
    ref_numbers = ({row["id"]: row.get("ref_number") for row in parse.get("references", ())}
                   if corrected else {row.ref_id: row.ref_number for row in repo.list_references()})

    def _label(pair: tuple[str, str]) -> str:
        return f"{pair[0]}.[{ref_numbers.get(pair[1]) or '?'}]"

    failures = []
    warnings = []
    if skipped:
        failures.append(
            f"{len(skipped)} (claim,source) pair(s) have source text but no terminal verification fact"
        )
    if no_text:
        warnings.append(f"{len(no_text)} pair(s) have no retrievable text")
    if pending_ocr:
        warnings.append(f"{len(pending_ocr)} pair(s) are pending OCR")
    return {
        "ok": not failures,
        "failures": failures,
        "warnings": warnings,
        "info": {
            "expected_pairs": len(expected_pairs),
            "pairs_with_text_verified": len(
                {pair for pair in expected_pairs if pair[1] in refs_with_text}
                & terminals
            ),
            "pairs_skipped": len(skipped),
            "pairs_skipped_labels": [_label(pair) for pair in skipped],
            "pairs_no_text": len(no_text),
            "pairs_no_text_labels": [_label(pair) for pair in no_text],
            "pairs_pending_ocr": len(pending_ocr),
            "pairs_pending_ocr_labels": [_label(pair) for pair in pending_ocr],
            "terminal_pairs": len(terminals),
            "accepted_pairs": len(accepted_pairs),
        },
    }


def export_report_inputs(repo) -> JsonDict:
    return {
        "run": _run_dict(repo.get_run()),
        "parse": {
            "claims": [
                _claim_dict(row, repo._claim_marker_numbers(row.claim_id))
                for row in repo.list_claims()
            ],
            "references": [_reference_dict(row) for row in repo.list_references()],
            "citations": [_citation_dict(row) for row in repo.list_citations()],
        },
        "resolve": {
            row.ref_id: _resolve_result_export_dict(row)
            for row in repo.list_resolve_results()
        },
        "source_texts": [_source_text_dict(row) for row in repo.list_source_texts()],
        "unreadable_sources": [
            dict(row)
            for row in repo._conn.execute(
                "SELECT * FROM unreadable_sources ORDER BY unreadable_source_id"
            ).fetchall()
        ],
        "tasks": [_task_dict(row) for row in repo.list_tasks()],
        "task_answers": [
            _task_answer_dict(row)
            for row in repo._conn.execute(
                "SELECT * FROM task_answers ORDER BY submitted_at, answer_id"
            ).fetchall()
        ],
        "verification_raw": repo.verification_raw_payloads(),
        "gate": repo.verify_run_gate_readiness(),
    }


def _count_tasks(repo, *, status: str) -> int:
    row = repo._conn.execute(
        f"SELECT COUNT(*) AS n FROM tasks WHERE status = ? AND NOT {NOT_PERFORMED_SQL}",
        (status,),
    ).fetchone()
    return int(row["n"] if row is not None else 0)


def _count_tasks_by_slot(repo, *, status: str) -> JsonDict:
    rows = repo._conn.execute(
        f"""
            SELECT slot, COUNT(*) AS n
            FROM tasks
            WHERE status = ? AND NOT {NOT_PERFORMED_SQL}
            GROUP BY slot
            ORDER BY slot
            """,
        (status,),
    ).fetchall()
    return {row["slot"]: int(row["n"]) for row in rows}


def _next_action(repo, phase: str) -> str:
    pending = repo._count_tasks(status="pending")
    answered = repo._count_tasks(status="answered")
    if phase == "done":
        return "none"
    if pending:
        if phase == "verify":
            kinds = {row[0] for row in repo._conn.execute(
                "SELECT DISTINCT task_kind FROM tasks "
                f"WHERE status='pending' AND NOT {NOT_PERFORMED_SQL}"
            )}
            if kinds == {"claim_evidence"}:
                return "resume automatic claim-evidence verification; no manual verdict answers"
            if "source_identity_attestation" in kinds:
                return "review source identity: tasks show, then tasks answer-review"
        return "fill pending task answers"
    if answered:
        return "resume to ingest completed task answers"
    return "resume"
