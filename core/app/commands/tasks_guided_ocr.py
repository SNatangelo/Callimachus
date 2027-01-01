# core/app/commands/tasks_guided_ocr.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided OCR artifact staging and guided full-text requests."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from types import SimpleNamespace
from typing import Any
import uuid

from core.app.commands.tasks_support import _file_sha256, tasks_module
from core.fetch.admission import provided_fulltext
from core.infra.db import RunRepository
from core.infra.db.connection import serialized_source_mutation
from core.shared.filesystem_paths import io_path, logical_path


@serialized_source_mutation
def store_guided_ocr_artifact(
    run_dir: str,
    *,
    scan_id: str,
    ref_id: str,
    ref_number: int | None,
    scan_path: str,
    scan_sha256: str,
    scan_token: str,
    source_ref: str,
    display_name: str,
    status: str,
    reason: str | None = None,
    text: str | None = None,
    method: str | None = None,
    discarded: bool = False,
    identity_attested: bool = False,
    debug_override_artifact_integrity: bool = False,
    debug_override_reason: str | None = None,
) -> dict[str, Any]:
    """Persist one selected scan/OCR result under an artifact checkpoint.

    Staging an OCR result does not answer its Fetch task. Protected runs record
    the scan, derived text, and metadata through a signed external-input
    transition so a closed Guided Fetch window can safely resume the operation.
    """
    if not isinstance(scan_id, str) or not re.fullmatch(r"[0-9a-f]{64}", scan_id):
        raise ValueError("guided OCR scan_id is invalid")
    if not isinstance(ref_id, str) or not ref_id.strip():
        raise ValueError("guided OCR ref_id is invalid")
    if not isinstance(scan_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", scan_sha256):
        raise ValueError("guided OCR scan hash is invalid")
    if status not in {"pending", "failed", "done"}:
        raise ValueError("guided OCR artifact status is invalid")
    if not isinstance(scan_token, str) or not scan_token:
        raise ValueError("guided OCR scan token is invalid")
    if status == "done" and (not isinstance(text, str) or not method):
        raise ValueError("completed guided OCR artifact requires text and method")
    if type(discarded) is not bool or (discarded and status != "done"):
        raise ValueError("only a completed guided OCR artifact can be discarded")
    if type(identity_attested) is not bool:
        raise ValueError("guided OCR identity attestation must be boolean")
    if text is not None and status != "done":
        raise ValueError("guided OCR text is only valid for a completed artifact")
    source = Path(scan_path)
    source_io = Path(io_path(source))
    if not source_io.is_file() or source.suffix.lower() != ".pdf":
        raise ValueError("guided OCR source must be an existing PDF")

    run_root = logical_path(run_dir)
    artifact_dir = run_root / "sources" / "guided_ocr"
    scan_target = artifact_dir / f"{scan_id}.pdf"
    metadata_target = artifact_dir / f"{scan_id}.json"
    artifact_dir_io = Path(io_path(artifact_dir))
    scan_target_io = Path(io_path(scan_target))
    metadata_target_io = Path(io_path(metadata_target))
    source_digest = _file_sha256(scan_path)
    if source_digest != scan_sha256:
        raise ValueError("guided OCR scan changed before it could be stored")
    if provided_fulltext.ocr_scan_id(ref_id, scan_token, scan_sha256) != scan_id:
        raise ValueError("guided OCR scan identity does not match its PDF")
    text_sha256 = (
        hashlib.sha256(text.encode("utf-8")).hexdigest()
        if text is not None else None
    )
    text_target = (
        artifact_dir / f"{scan_id}-{text_sha256}.txt"
        if text_sha256 is not None else None
    )
    text_target_io = None if text_target is None else Path(io_path(text_target))
    relative_text_path = (
        text_target.relative_to(run_root).as_posix()
        if text_target is not None else None
    )
    metadata = {
        "scan_id": scan_id,
        "ref_id": ref_id,
        "ref_number": ref_number,
        "display_name": Path(display_name).name or "scan.pdf",
        "scan_sha256": scan_sha256,
        "scan_token": scan_token,
        "source_ref": source_ref,
        "status": status,
        "reason": reason,
        "ocr_method": method,
        "discarded": discarded,
        "identity_attested": identity_attested,
        "text_path": relative_text_path,
        "text_sha256": text_sha256,
    }

    gate = None
    lease_id = None
    try:
        try:
            resolution = tasks_module()._answer_gate(SimpleNamespace(
                run=run_dir,
                agent_identity=None,
                debug_override_artifact_integrity=debug_override_artifact_integrity,
                debug_override_reason=debug_override_reason,
            ))
        except SystemExit as exc:
            raise ValueError(str(exc)) from exc
        gate = getattr(resolution, "gate", resolution)
        if gate is not None:
            lease_id = gate.begin_transition(
                run_dir, checkpoint_kind="external_input"
            )

        sources_dir = run_root / "sources"
        sources_dir_io = Path(io_path(sources_dir))
        if sources_dir_io.is_symlink():
            raise ValueError("guided OCR sources directory cannot be a symlink")
        if artifact_dir_io.is_symlink():
            raise ValueError("guided OCR artifact directory cannot be a symlink")
        sources_dir_io.mkdir(parents=True, exist_ok=True)
        artifact_dir_io.mkdir(parents=True, exist_ok=True)
        if artifact_dir_io.is_symlink():
            raise ValueError("guided OCR artifact directory cannot be a symlink")
        if scan_target_io.is_symlink() or metadata_target_io.is_symlink():
            raise ValueError("guided OCR artifact files cannot be symlinks")
        if scan_target_io.exists():
            if _file_sha256(scan_target) != scan_sha256:
                raise ValueError("guided OCR scan_id already names different PDF bytes")
        else:
            with source_io.open("rb") as reader, scan_target_io.open("xb") as writer:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)
                writer.flush()
                os.fsync(writer.fileno())
            if _file_sha256(scan_target) != scan_sha256:
                raise ValueError("guided OCR copied scan hash does not match source")

        if text_target is not None and text_target_io is not None:
            if text_target_io.is_symlink():
                raise ValueError("guided OCR text artifact cannot be a symlink")
            if text_target_io.exists():
                if _file_sha256(text_target) != text_sha256:
                    raise ValueError("guided OCR text artifact hash does not match")
            else:
                with text_target_io.open("xb") as handle:
                    handle.write(text.encode("utf-8"))
                    handle.flush()
                    os.fsync(handle.fileno())

        if metadata_target_io.exists():
            try:
                previous = json.loads(metadata_target_io.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError("guided OCR artifact metadata is unreadable") from exc
            if (
                previous.get("scan_id") != scan_id
                or previous.get("ref_id") != ref_id
                or previous.get("scan_sha256") != scan_sha256
                or previous.get("identity_attested") is not identity_attested
            ):
                raise ValueError("guided OCR artifact identity changed")
        temporary = artifact_dir / f".{scan_id}.{uuid.uuid4().hex}.tmp"
        temporary_io = Path(io_path(temporary))
        try:
            with temporary_io.open("x", encoding="utf-8", newline="\n") as handle:
                json.dump(metadata, handle, ensure_ascii=False, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_io, metadata_target_io)
        finally:
            try:
                temporary_io.unlink()
            except FileNotFoundError:
                pass
        _ensure_guided_ocr_fetch_task(run_dir, ref_id)
        if gate is not None and lease_id is not None:
            gate.commit_transition(run_dir, lease_id)
            lease_id = None
        return {
            **metadata,
            "scan_path": str(scan_target),
            "text_file_path": (
                None if text_target is None else str(text_target)
            ),
        }
    except Exception:
        if gate is not None and lease_id is not None:
            try:
                gate.abort_transition(
                    run_dir, lease_id, reason="guided OCR artifact staging failed"
                )
            except Exception:
                pass
        raise


def request_guided_fulltext(
    run_dir: str, ref_id: str, *, replace_existing: bool = False,
    allow_flagged_no_text: bool = False,
) -> str:
    """Open a retrieval task for an upgrade, replacement, or explicit flagged-source check."""
    if type(allow_flagged_no_text) is not bool:
        raise ValueError("flagged-source request opt-in must be boolean")
    from core.app.guided_fetch import build_source_inventory, can_request_guided_fulltext
    from core.infra.db.task_storage import (
        _FETCH_REFERENCE_FIELDS, _operational_reference, _source_identity,
    )

    try:
        resolution = tasks_module()._answer_gate(SimpleNamespace(
            run=run_dir, agent_identity=None, debug_override_artifact_integrity=False,
            debug_override_reason=None,
        ))
    except SystemExit as exc:
        raise ValueError(str(exc)) from exc
    gate = getattr(resolution, "gate", resolution)
    lease_id = gate.begin_transition(run_dir, checkpoint_kind="external_input") if gate else None
    try:
        repo = RunRepository.open(run_dir)
        try:
            with repo._write_transaction():
                # Keep the eligibility check and task creation serialized against a resume.
                repo._conn.execute("BEGIN IMMEDIATE")
                run = repo.get_run()
                if run.phase != "fetch" or run.status != "paused" or repo.get_active_session():
                    raise ValueError("The analysis must be paused in Guided Fetch.")
                inventory = build_source_inventory(
                    run_dir, focus_ref_id=ref_id, include_fetch_attempts=False,
                )
                entry = next(iter(inventory["references"]), {})
                fetch = entry.get("fetch") or {}
                pending = [
                    task for task in fetch.get("pending_tasks", ())
                    if task.get("task_kind") in {"fetch", "browser_challenge"}
                ]
                replacing_fulltext = replace_existing and fetch.get("tier") == "fulltext"
                flagged_no_text_request = (
                    allow_flagged_no_text and fetch.get("tier") in {None, "none"}
                )
                flagged_request_instructions = (
                    "For this manual check, supply the exact cited work. "
                    "The existing Resolve finding remains recorded."
                )
                repeated_flagged_request = (
                    len(pending) == 1
                    and flagged_no_text_request
                    and pending[0].get("task_kind") == "fetch"
                    and str(pending[0].get("task_id") or "").startswith(
                        "fetch:guided-fulltext:"
                    )
                )
                if len(pending) == 1 and (
                    fetch.get("tier") == "abstract"
                    or replacing_fulltext
                    or repeated_flagged_request
                ):
                    task_id = pending[0]["task_id"]
                else:
                    if not can_request_guided_fulltext(
                        inventory, entry, replace_existing=replace_existing,
                        allow_flagged_no_text=allow_flagged_no_text,
                    ):
                        if replace_existing:
                            raise ValueError("This source is not eligible for replacement during Guided Fetch.")
                        raise ValueError("This source does not have an abstract eligible for full-text retrieval.")
                    reference = _operational_reference(repo._conn, ref_id, _FETCH_REFERENCE_FIELDS)
                    task_id = "fetch:guided-fulltext:" + uuid.uuid4().hex
                    repo.create_task(
                        task_id=task_id, slot="fetch", ref_id=ref_id,
                        task_payload={
                            "kind": "fetch", "status": "pending", "ref_id": ref_id,
                            "ref_number": reference["ref_number"], "reference": reference,
                            "source_identity": _source_identity(repo._conn, ref_id),
                            "instructions": (
                                flagged_request_instructions
                                if flagged_no_text_request else
                                "Retrieve replacement full text for this citation. Keep the current source if unavailable."
                                if replacing_fulltext else
                                "Retrieve the full text for this citation. Keep the abstract if unavailable."
                            ),
                            "answer": None,
                        },
                    )
        finally:
            repo.close()
        if gate is not None and lease_id is not None:
            gate.commit_transition(run_dir, lease_id)
        return task_id
    except Exception:
        if gate is not None and lease_id is not None:
            try:
                gate.abort_transition(run_dir, lease_id, reason="guided full-text request failed")
            except Exception:
                pass
        raise


def _ensure_guided_ocr_fetch_task(run_dir: str, ref_id: str) -> None:
    """Give a parked scan an answerable Fetch task when retrieval already ended.

    Called inside the same integrity transition as the scan artifact. Existing
    retrieval tasks retain their original identity and answer boundary.
    """
    from core.infra.db.task_storage import (
        _FETCH_REFERENCE_FIELDS, _operational_reference, _source_identity,
    )

    repo = RunRepository.open(run_dir)
    try:
        matches = []
        for task in repo.list_pending_tasks(slot="fetch"):
            view = repo.task_view(task.task_id)
            if not isinstance(view, dict) or view.get("kind") not in {"fetch", "browser_challenge"}:
                continue
            covered = (
                [view.get("ref_id")] if view["kind"] == "fetch" else
                [item.get("ref_id") for item in view.get("references") or []]
            )
            if ref_id in covered:
                matches.append(task.task_id)
        if len(matches) > 1:
            raise ValueError("OCR scan matches multiple pending Fetch tasks")
        if matches:
            return
        task_id = "fetch:guided-ocr:" + hashlib.sha256(ref_id.encode("utf-8")).hexdigest()
        if repo.get_task(task_id) is not None:
            raise ValueError("guided OCR Fetch task has already been answered")
        reference = _operational_reference(repo._conn, ref_id, _FETCH_REFERENCE_FIELDS)
        identity = _source_identity(repo._conn, ref_id)
        repo.create_task(
            task_id=task_id, slot="fetch", ref_id=ref_id,
            task_payload={
                "kind": "fetch", "status": "pending", "ref_id": ref_id,
                "ref_number": reference["ref_number"], "reference": reference,
                "source_identity": identity,
                "instructions": "Review the parked PDF, run OCR, or explicitly waive this source.",
                "answer": None,
            },
        )
    finally:
        repo.close()
