# core/app/runtime/frozen_fetch/snapshots.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Parent-run snapshots and remediation seeds for frozen-fetch copies."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

from core.app.runtime.frozen_fetch.files import (
    _operator_source_answer_files, _regular_file_sha256, _run_relative_asset,
)
from core.app.runtime.frozen_fetch.tables import (
    _COMPLETED_PARSE_ADJUDICATION_COPY_TABLES,
    _COMPLETED_REMEDIATION_RUN_ORIGIN,
    _COMPLETED_SOURCE_IDENTITY_ATTESTATION_COPY_TABLES,
    _OPERATOR_SOURCE_ANSWER_COPY_TABLES,
    _completed_parse_adjudication_select_sql,
    _completed_source_identity_attestation_select_sql,
    _operator_source_answer_select_sql,
)
from core.app.runtime.repository import _sha256_file
from core.app.runtime.settings import (
    ACCURACY_CHOICES, DEFAULT_CHALLENGE_MODE, DEFAULT_OCR_LANG, unsupported_accuracy_message,
)
from core.fetch.transport.http_headers import DEFAULT_HTTP_PROFILE
from core.infra.db import RunRepository
from core.verify import verify_run


def _selected_subgraph_tables(source_db: str, tables, select_sql, label: str) -> dict[str, list]:
    """Read the rows ``select_sql`` selects per table, in canonical order."""
    conn = sqlite3.connect("file::memory:?cache=shared", uri=True)
    try:
        conn.execute("ATTACH DATABASE ? AS frozen", (Path(source_db).resolve().as_uri() + "?mode=ro",))
        selected: dict[str, list[dict[str, object]]] = {}
        for table in tables:
            columns = [row[1] for row in conn.execute(
                f'PRAGMA frozen.table_info("{table}")'
            )]
            if not columns:
                raise RuntimeError(f"{label} source missing table: {table}")
            rows = []
            for row in conn.execute(select_sql(table)):
                record = dict(zip(columns, row, strict=True))
                for key, value in record.items():
                    if isinstance(value, bytes):
                        record[key] = {"bytes_hex": value.hex()}
                rows.append(record)
            selected[table] = sorted(
                rows,
                key=lambda row: json.dumps(row, sort_keys=True, separators=(",", ":")),
            )
    finally:
        conn.close()
    return selected


def _digest_snapshot(snapshot: dict[str, object]) -> tuple[dict[str, object], str]:
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return snapshot, hashlib.sha256(encoded).hexdigest()


def _completed_parse_adjudication_snapshot(
    source_db: str, source_run_dir: str, files: list[dict[str, object]],
) -> tuple[dict[str, object], str]:
    """Return a canonical, authenticated snapshot of copied Parse adjudications."""
    del source_run_dir  # Files have already been authenticated by the caller.
    return _digest_snapshot({
        "tables": _selected_subgraph_tables(
            source_db, _COMPLETED_PARSE_ADJUDICATION_COPY_TABLES,
            _completed_parse_adjudication_select_sql, "completed Parse",
        ),
        "authenticated_files": files,
    })


def _completed_source_identity_attestation_snapshot(
    source_db: str, files: list[dict[str, object]],
) -> tuple[dict[str, object], str]:
    """Return a canonical snapshot of copied applied source attestations."""
    return _digest_snapshot({
        "tables": _selected_subgraph_tables(
            source_db, _COMPLETED_SOURCE_IDENTITY_ATTESTATION_COPY_TABLES,
            _completed_source_identity_attestation_select_sql, "completed source identity",
        ),
        "authenticated_files": files,
    })


def _operator_source_answer_snapshot(
    source_db: str, source_run_dir: str, carry_fetch_tasks: bool = False,
) -> tuple[dict[str, object], str]:
    """Snapshot the Fetch tasks and answers (and authenticated files) that cross a fork."""
    return _digest_snapshot({
        "tables": _selected_subgraph_tables(
            source_db, _OPERATOR_SOURCE_ANSWER_COPY_TABLES,
            lambda table: _operator_source_answer_select_sql(table, carry_fetch_tasks),
            "operator source answer",
        ),
        "authenticated_files": _operator_source_answer_files(
            source_db, source_run_dir, carry_fetch_tasks,
        ),
    })


def _completed_review_snapshot(
    source_db: str,
    parse_files: list[dict[str, object]],
    source_identity_files: list[dict[str, object]],
) -> tuple[dict[str, object], str]:
    """Digest every applied review subgraph that a completed Verify fork copies."""
    parse_snapshot, _parse_sha256 = _completed_parse_adjudication_snapshot(
        source_db, "", parse_files,
    )
    identity_snapshot, _identity_sha256 = _completed_source_identity_attestation_snapshot(
        source_db, source_identity_files,
    )
    return _digest_snapshot({
        "manual_parse": parse_snapshot,
        "source_identity_attestation": identity_snapshot,
    })


def _frozen_source_inventory(repo, run_dir: str) -> tuple[list[dict], str]:
    """Return a verified source inventory and its content-addressed digest."""
    inventory = []
    for row in repo.list_source_texts():
        resolved = _run_relative_asset(
            run_dir, row.stored_path, required=True)
        assert resolved is not None
        _relative, source_path = resolved
        actual_sha256 = _sha256_file(source_path)
        if row.sha256 and actual_sha256 != row.sha256:
            raise RuntimeError(
                f"frozen-fetch source asset hash mismatch: {row.stored_path}"
            )
        inventory.append({
            "ref_id": row.ref_id,
            "tier": row.tier,
            "origin": row.origin,
            "stored_path": row.stored_path,
            "source_ref": row.source_ref,
            "sha256": actual_sha256,
            "char_count": row.char_count,
        })
    inventory.sort(key=lambda row: (
        row["ref_id"], row["tier"], row["stored_path"], row["sha256"]
    ))
    encoded = json.dumps(inventory, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return inventory, hashlib.sha256(encoded).hexdigest()


def _source_correction_parse_sha256(parse: dict) -> str:
    """Compare manuscript facts independently of their new run identity."""
    from core.app.source_corrections.contracts import sha256_json

    manuscript = parse.get("manuscript")
    if not isinstance(manuscript, dict) or not isinstance(manuscript.get("id"), str):
        raise ValueError("source-correction Parse manuscript identity is unavailable")
    return sha256_json({**parse, "manuscript": {**manuscript, "id": None}})


def _source_correction_parent_snapshot(repo, run_dir: str) -> dict:
    """Validate and fingerprint the complete finished parent evidence graph."""
    from core.app.source_corrections.contracts import citation_groups, sha256_json

    run = repo.get_run()
    if run.status != "completed" or run.phase != "done":
        raise ValueError("source-correction parent must be completed")
    input_sha = _regular_file_sha256(run.input_path, "input")
    if input_sha != run.input_sha256:
        raise ValueError("source-correction parent input changed")
    from core.report.publication import current as current_publication
    publication = current_publication(run_dir)
    if publication["pending"]:
        raise ValueError("source-correction parent has a pending report publication")
    report_dir = publication["directory"]
    report_sha = _regular_file_sha256(os.path.join(report_dir, "report.md"), "report.md")
    journal_sha = _regular_file_sha256(os.path.join(report_dir, "report.journal.md"), "report.journal.md")
    if not verify_run.verify(run_dir).get("ok"):
        raise ValueError("source-correction parent failed verify_run gate")
    raw = repo.verification_raw_payloads()
    if any(row["status"] == "live" for row in raw["dispatch_leases"]):
        raise ValueError("source-correction parent has a live dispatch lease")
    terminal_attempts = {
        row["dispatch_attempt_id"] for row in raw["dispatch_events"]
        if row["event_type"] in {"completed", "failed", "abandoned"}
    }
    if any(row["dispatch_attempt_id"] not in terminal_attempts for row in raw["dispatch_attempts"]):
        raise ValueError("source-correction parent has an unterminated dispatch")
    if any(row["state"] != "published" for row in repo.source_correction_work()):
        raise ValueError("source-correction parent has unfinished correction work")
    settings = repo.list_run_settings()
    config = settings.get("verify_claim_evidence_config")
    if not isinstance(config, dict) or not isinstance(config.get("selection_seed"), str):
        raise ValueError("source-correction parent has no frozen verification policy")
    parse = repo.effective_parse_payload()
    groups = citation_groups(parse)
    tasks = repo.list_tasks(slot="verify")
    pair_receipts = []
    for state in repo.current_verification_pair_states():
        if state["status"] == "open":
            raise ValueError("source-correction parent has an open current verification pair")
        matching = [
            task for task in tasks
            if task.task_kind == "claim_evidence" and task.status == "applied"
            and (task.claim_id, task.ref_id, task.scope) == (state["claim_id"], state["ref_id"], state["scope"])
            and (task.task_payload or {}).get("input_generation", "") == state.get("input_generation", "")
        ]
        if len(matching) > 1 or (state.get("terminal_outcome") is not None and not matching):
            raise ValueError("source-correction parent pair has no unique applied input")
        task = dict(matching[0].task_payload) if matching else None
        if task is not None:
            task.pop("status", None)
            task.pop("answer", None)
        material = {
            "state": state, "task": task, "policy": config,
            "citation_group": groups.get(state["claim_id"], []),
        }
        pair_receipts.append({
            "claim_id": state["claim_id"], "ref_id": state["ref_id"],
            "scope": state["scope"], "input_generation": state.get("input_generation", ""),
            "input_sha256": sha256_json(material),
        })
    inventory, inventory_sha = _frozen_source_inventory(repo, run_dir)
    source_audit_sha = sha256_json(repo.source_correction_audit_payload())
    ledger_sha = sha256_json(raw)
    snapshot = {
        "parent_run_id": run.run_id, "parent_input_sha256": input_sha,
        "parent_report_sha256": report_sha, "parent_journal_sha256": journal_sha,
        "source_inventory_sha256": inventory_sha, "source_audit_sha256": source_audit_sha,
        "verification_ledger_sha256": ledger_sha,
        "parse_sha256": _source_correction_parse_sha256(parse), "policy_sha256": sha256_json(config),
        "pair_receipts": pair_receipts,
    }
    return {**snapshot, "parent_snapshot_sha256": sha256_json(snapshot),
            "inventory": inventory, "config": config, "raw": raw,
            "report_directory": report_dir}


def _completed_remediation_seed(parent_run_dir: str, target_run_dir: str) -> dict:
    """Validate a completed parent before its Parse-only child is created.

    Nothing operational crosses this boundary: the child obtains only immutable
    configuration plus typed hashes proving exactly which completed parent was
    revalidated immediately before its creation.
    """
    parent_run_dir = os.path.abspath(parent_run_dir)
    target_run_dir = os.path.abspath(target_run_dir)
    if parent_run_dir == target_run_dir:
        raise ValueError("completed remediation target must differ from the parent run")
    if os.path.exists(target_run_dir):
        raise ValueError(f"completed remediation target already exists: {target_run_dir}")
    if not os.path.isfile(os.path.join(parent_run_dir, "run.sqlite")):
        raise ValueError(f"completed remediation parent has no run.sqlite: {parent_run_dir}")

    parent_repo = RunRepository.open_readonly(parent_run_dir)
    try:
        parent = parent_repo.get_run()
        if parent.status != "completed" or parent.phase != "done":
            raise ValueError("completed remediation requires a parent run with status completed and phase done")
        input_path = parent.input_path
        input_sha256 = _regular_file_sha256(input_path, "input")
        if input_sha256 != parent.input_sha256:
            raise ValueError("completed remediation parent input SHA-256 does not match its run record")
        report_sha256 = _regular_file_sha256(
            os.path.join(parent_run_dir, "report.md"), "report.md")
        journal_sha256 = _regular_file_sha256(
            os.path.join(parent_run_dir, "report.journal.md"), "report.journal.md")
        for source in parent_repo.list_source_texts():
            if not re.fullmatch(r"[0-9a-f]{64}", str(source.sha256 or "")):
                raise ValueError("completed remediation parent source asset has no valid registered SHA-256")
        inventory, inventory_sha256 = _frozen_source_inventory(parent_repo, parent_run_dir)
        for entry in inventory:
            if not re.fullmatch(r"[0-9a-f]{64}", str(entry["sha256"])):
                raise ValueError("completed remediation parent source inventory has invalid SHA-256")
        gate = verify_run.verify(parent_run_dir)
        if not gate.get("ok"):
            raise ValueError("completed remediation parent failed verify_run gate")
        # A parent is never mutated by this path.  Detect a concurrent edit
        # between the completion gate and child construction instead of
        # attaching provenance to an indeterminate snapshot.
        current_inventory, current_inventory_sha256 = _frozen_source_inventory(
            parent_repo, parent_run_dir)
        if (
            _regular_file_sha256(input_path, "input") != input_sha256
            or _regular_file_sha256(os.path.join(parent_run_dir, "report.md"), "report.md") != report_sha256
            or _regular_file_sha256(os.path.join(parent_run_dir, "report.journal.md"), "report.journal.md") != journal_sha256
            or current_inventory != inventory
            or current_inventory_sha256 != inventory_sha256
        ):
            raise ValueError("completed remediation parent changed during validation")

        settings = parent_repo.list_run_settings()
        config_snapshot = settings.get("config_snapshot")
        if not isinstance(config_snapshot, dict):
            raise ValueError("completed remediation parent has no valid configuration snapshot")
        if parent.accuracy not in ACCURACY_CHOICES:
            raise ValueError(unsupported_accuracy_message(parent.accuracy))
        return {
            "input": input_path,
            "input_sha256": input_sha256,
            "accuracy": parent.accuracy,
            "style": parent.style,
            "mailto": settings.get("mailto"),
            "model": parent.model_id,
            "max_retries": settings.get("max_retries", 2),
            "fetch_workers": settings.get("fetch_workers"),
            "ocr_lang": settings.get("ocr_lang") or DEFAULT_OCR_LANG,
            "http_profile": parent.http_profile or DEFAULT_HTTP_PROFILE,
            "challenge_mode": parent.challenge_mode or DEFAULT_CHALLENGE_MODE,
            "no_fetch": bool(settings.get("no_fetch")),
            "autonomous": bool(settings.get("autonomous")),
            "verify_table_citations": bool(settings.get("verify_table_citations")),
            "config_snapshot": config_snapshot,
            "parent_run_id": parent.run_id,
            "parent_run_dir": parent_run_dir,
            "run_origin": _COMPLETED_REMEDIATION_RUN_ORIGIN,
            "source_inventory_sha256": inventory_sha256,
            "parent_report_sha256": report_sha256,
            "parent_journal_sha256": journal_sha256,
        }
    finally:
        parent_repo.close()
