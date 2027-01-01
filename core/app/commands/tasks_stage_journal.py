# core/app/commands/tasks_stage_journal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch stage event journal: stage, discard and identity-skip writers."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any
import uuid

from core.app.commands.tasks_stage_validation import (
    guided_fetch_stage_key,
    _GUIDED_FETCH_STAGE_FILENAME,
    _GUIDED_FETCH_STAGE_LOCK,
    _GUIDED_FETCH_STAGE_SCHEMA,
    _copy_guided_fetch_stage_file,
    _guided_fetch_stage_payload,
    _validate_guided_fetch_stage_record,
)
from core.app.commands.tasks_support import _file_sha256, tasks_module
from core.infra.db import RunRepository
from core.infra.db.connection import run_source_mutation_lock
from core.shared.filesystem_paths import io_path, logical_path


def store_guided_fetch_stage_artifact(
    run_dir: str,
    *,
    task_id: str,
    task_kind: str,
    task_generation: int,
    ref_id: str,
    payload: dict[str, Any],
    original_path: str,
    original_filename: str,
    supersedes_ocr_scan_ids: list[str] | None = None,
    debug_override_artifact_integrity: bool = False,
    debug_override_reason: str | None = None,
) -> dict[str, Any]:
    """Durably stage one confirmed Guided Fetch source without answering its task.

    Each event and its controlled copies are immutable. On protected runs the
    files become resumable only after the external-input checkpoint commits.
    """
    return _write_guided_fetch_stage_event(
        run_dir,
        action="stage",
        task_id=task_id,
        task_kind=task_kind,
        task_generation=task_generation,
        ref_id=ref_id,
        payload=payload,
        original_path=original_path,
        original_filename=original_filename,
        supersedes_ocr_scan_ids=supersedes_ocr_scan_ids,
        debug_override_artifact_integrity=debug_override_artifact_integrity,
        debug_override_reason=debug_override_reason,
    )


def discard_guided_fetch_stage_artifact(
    run_dir: str,
    *,
    task_id: str,
    task_kind: str,
    task_generation: int,
    ref_id: str,
    supersedes_ocr_scan_ids: list[str] | None = None,
    debug_override_artifact_integrity: bool = False,
    debug_override_reason: str | None = None,
) -> dict[str, Any]:
    """Append a durable tombstone for a confirmed or damaged staged source."""
    return _write_guided_fetch_stage_event(
        run_dir,
        action="discard",
        task_id=task_id,
        task_kind=task_kind,
        task_generation=task_generation,
        ref_id=ref_id,
        payload=None,
        original_path=None,
        original_filename=None,
        supersedes_ocr_scan_ids=supersedes_ocr_scan_ids,
        debug_override_artifact_integrity=debug_override_artifact_integrity,
        debug_override_reason=debug_override_reason,
    )


def record_guided_fetch_identity_skip_intent(
    run_dir: str,
    *,
    task_id: str,
    task_kind: str,
    task_generation: int,
    ref_id: str,
    source_tier: str,
    source_sha256: str,
    source_stage_event_id: str,
    agent_identity: str | None,
    debug_override_artifact_integrity: bool = False,
    debug_override_reason: str | None = None,
) -> dict[str, Any]:
    """Journal an operator's explicit choice to leave this staged source unverified."""
    if agent_identity is not None:
        raise ValueError("guided identity review skip requires the human operator")
    if (
        source_tier not in {"fulltext", "abstract"}
        or not isinstance(source_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", source_sha256)
        or not isinstance(source_stage_event_id, str)
        or not re.fullmatch(r"[0-9a-f]{12}", source_stage_event_id)
    ):
        raise ValueError("guided identity review skip source binding is invalid")

    with run_source_mutation_lock(run_dir), _GUIDED_FETCH_STAGE_LOCK:
        if not _guided_fetch_skip_matches_current_stage(
            run_dir,
            task_id=task_id,
            task_kind=task_kind,
            task_generation=task_generation,
            ref_id=ref_id,
            source_tier=source_tier,
            source_sha256=source_sha256,
            source_stage_event_id=source_stage_event_id,
        ):
            raise ValueError(
                "guided identity review skip no longer matches the current staged source"
            )
        state = tasks_module().load_guided_fetch_stage_artifacts(run_dir)
        if any(
            isinstance(record, dict)
            and record.get("source_stage_event_id") == source_stage_event_id
            and record.get("task_id") == task_id
            and record.get("task_generation") == task_generation
            for record in state.get("identity_skip_intents", [])
        ):
            return {
                "record": next(
                    record for record in state["identity_skip_intents"]
                    if record.get("source_stage_event_id") == source_stage_event_id
                    and record.get("task_id") == task_id
                    and record.get("task_generation") == task_generation
                ),
                "payload": None,
            }
        return _write_guided_fetch_stage_event(
            run_dir,
            action="identity_skip",
            task_id=task_id,
            task_kind=task_kind,
            task_generation=task_generation,
            ref_id=ref_id,
            payload=None,
            original_path=None,
            original_filename=None,
            supersedes_ocr_scan_ids=None,
            debug_override_artifact_integrity=debug_override_artifact_integrity,
            debug_override_reason=debug_override_reason,
            identity_skip_source_tier=source_tier,
            identity_skip_source_sha256=source_sha256,
            identity_skip_source_stage_event_id=source_stage_event_id,
            agent_identity=agent_identity,
        )


def _guided_fetch_skip_matches_current_stage(
    run_dir: str,
    *,
    task_id: str,
    task_kind: str,
    task_generation: int,
    ref_id: str,
    source_tier: str,
    source_sha256: str,
    source_stage_event_id: str,
) -> bool:
    ref_key = guided_fetch_stage_key(ref_id)
    state = tasks_module().load_guided_fetch_stage_artifacts(run_dir)
    staged = state.get("latest", {}).get(ref_key)
    record = staged.get("record") if isinstance(staged, dict) else None
    if not isinstance(record, dict) or not (
        record.get("action") == "stage"
        and record.get("event_id") == source_stage_event_id
        and record.get("task_id") == task_id
        and record.get("task_kind") == task_kind
        and record.get("task_generation") == task_generation
        and record.get("ref_id") == ref_id
        and record.get("source_tier") == source_tier
        and record.get("sha256") == source_sha256
        and record.get("identity_attested") is True
    ):
        return False

    repo = RunRepository.open_readonly(run_dir)
    try:
        task = repo.get_task(task_id)
        if (
            task is None
            or task.slot != "fetch"
            or task.task_kind != task_kind
            or task.status != "pending"
            or task.generation != task_generation
        ):
            return False
        if task_kind == "fetch":
            return task.ref_id == ref_id
        view = repo.task_view(task_id)
        references = view.get("references") if isinstance(view, dict) else None
        return isinstance(references, list) and any(
            isinstance(item, dict) and item.get("ref_id") == ref_id
            for item in references
        )
    finally:
        repo.close()


def _write_guided_fetch_stage_event(
    run_dir: str,
    *,
    action: str,
    task_id: str,
    task_kind: str,
    task_generation: int,
    ref_id: str,
    payload: dict[str, Any] | None,
    original_path: str | None,
    original_filename: str | None,
    supersedes_ocr_scan_ids: list[str] | None,
    debug_override_artifact_integrity: bool,
    debug_override_reason: str | None,
    identity_skip_source_tier: str | None = None,
    identity_skip_source_sha256: str | None = None,
    identity_skip_source_stage_event_id: str | None = None,
    agent_identity: str | None = None,
) -> dict[str, Any]:
    if action not in {"stage", "discard", "identity_skip"}:
        raise ValueError("guided Fetch stage action is invalid")
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("guided Fetch stage task_id is invalid")
    if task_kind not in {"fetch", "browser_challenge"}:
        raise ValueError("guided Fetch stage task kind is invalid")
    if type(task_generation) is not int or task_generation < 0:
        raise ValueError("guided Fetch stage task generation is invalid")
    if not isinstance(ref_id, str) or not ref_id.strip():
        raise ValueError("guided Fetch stage ref_id is invalid")
    ocr_ids = sorted(set(supersedes_ocr_scan_ids or []))
    if any(not isinstance(item, str) or not re.fullmatch(r"[0-9a-f]{64}", item) for item in ocr_ids):
        raise ValueError("guided Fetch stage OCR supersession identities are invalid")

    source: Path | None = None
    source_io: Path | None = None
    source_sha256: str | None = None
    source_byte_count: int | None = None
    source_tier: str | None = None
    identity_attested: bool | None = None
    source_ref: str | None = None
    if action == "identity_skip":
        if (
            agent_identity is not None
            or payload is not None
            or original_path is not None
            or original_filename is not None
            or identity_skip_source_tier not in {"fulltext", "abstract"}
            or not isinstance(identity_skip_source_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", identity_skip_source_sha256)
            or not isinstance(identity_skip_source_stage_event_id, str)
            or not re.fullmatch(r"[0-9a-f]{12}", identity_skip_source_stage_event_id)
        ):
            raise ValueError("guided Fetch identity skip event has an invalid source binding")
    if action == "stage":
        if not isinstance(payload, dict) or set(payload) - {
            "found", "guided_fetch", "identity_attested", "source_tier",
            "file_path", "url", "source_metadata", "accepted_identity_warnings",
        } or payload.get("found") is not True or payload.get("guided_fetch") is not True:
            raise ValueError("guided Fetch staged payload has an invalid shape")
        source_path = payload.get("file_path")
        if not isinstance(source_path, str) or not source_path.strip():
            raise ValueError("guided Fetch stage requires a controlled source file")
        source = Path(source_path)
        source_io = Path(io_path(source))
        if source_io.is_symlink() or not source_io.is_file():
            raise ValueError("guided Fetch source must be an existing regular file")
        source_tier = payload.get("source_tier", "fulltext")
        identity_attested = payload.get("identity_attested")
        source_ref = payload.get("url")
        if source_tier not in {"fulltext", "abstract"} or type(identity_attested) is not bool:
            raise ValueError("guided Fetch staged source provenance is invalid")
        if identity_attested is not True:
            raise ValueError("guided Fetch source must carry its explicit identity attestation")
        if source_ref is not None and (
            not isinstance(source_ref, str) or not source_ref.strip()
        ):
            raise ValueError("guided Fetch staged source_ref is invalid")
        if not isinstance(original_path, str) or not original_path.strip():
            raise ValueError("guided Fetch original path provenance is missing")
        if (
            not isinstance(original_filename, str)
            or not original_filename.strip()
            or Path(original_filename).name != original_filename
        ):
            raise ValueError("guided Fetch original filename provenance is invalid")
        if not isinstance(source_ref, (str, type(None))):
            raise ValueError("guided Fetch source_ref is invalid")
        source_sha256 = _file_sha256(source)
        if source_sha256 is None:
            raise ValueError("guided Fetch source file could not be read")
        source_byte_count = source_io.stat().st_size
        if source == Path(original_path):
            original_path = str(logical_path(source, strict=True))
        else:
            original_path = str(original_path)

    with run_source_mutation_lock(run_dir), _GUIDED_FETCH_STAGE_LOCK:
        if action == "stage":
            repo = RunRepository.open_readonly(run_dir)
            try:
                current = repo.get_task(task_id)
                if (
                    current is None or current.status != "pending"
                    or current.generation != task_generation or current.task_kind != task_kind
                ):
                    raise ValueError("the Fetch task changed before its source could be staged")
            finally:
                repo.close()
        run_root = logical_path(run_dir)
        ref_key = guided_fetch_stage_key(ref_id)
        artifact_dir = run_root / "sources" / "guided_fetch_stages" / ref_key
        artifact_dir_io = Path(io_path(artifact_dir))
        stage_root_io = Path(io_path(run_root / "sources" / "guided_fetch_stages"))
        sources_io = Path(io_path(run_root / "sources"))
        if sources_io.is_symlink() or stage_root_io.is_symlink() or artifact_dir_io.is_symlink():
            raise ValueError("guided Fetch stage directory cannot be a symlink")
        if artifact_dir_io.exists() and not artifact_dir_io.is_dir():
            raise ValueError("guided Fetch stage directory is not a directory")
        max_sequence = 0
        if artifact_dir_io.exists():
            for item in artifact_dir_io.iterdir():
                match = _GUIDED_FETCH_STAGE_FILENAME.fullmatch(item.name)
                if match is not None:
                    max_sequence = max(max_sequence, int(match.group("sequence")))
        sequence = max_sequence + 1
        if sequence > 99_999_999:
            raise ValueError("guided Fetch stage event limit was reached")
        event_id = uuid.uuid4().hex[:12]
        stem = f"{sequence:08d}-{event_id}"
        extension = source.suffix.lower() if source is not None else ""
        if extension and not re.fullmatch(r"\.[a-z0-9]{1,16}", extension):
            extension = ""
        controlled_path = (
            artifact_dir / f"{stem}-source{extension}"
            if action == "stage" else None
        )
        metadata_path = artifact_dir / f"{stem}.json"
        temporary_source = artifact_dir / f".{stem}-source.tmp"
        temporary_metadata = artifact_dir / f".{stem}.json.tmp"
        created_paths: list[Path] = []
        gate = None
        lease_id = None
        commit_attempted = False
        try:
            try:
                resolution = tasks_module()._answer_gate(SimpleNamespace(
                    run=run_dir,
                    agent_identity=agent_identity,
                    debug_override_artifact_integrity=debug_override_artifact_integrity,
                    debug_override_reason=debug_override_reason,
                ))
            except SystemExit as exc:
                raise ValueError(str(exc)) from exc
            gate = getattr(resolution, "gate", resolution)
            if gate is not None:
                lease_id = gate.begin_transition(run_dir, checkpoint_kind="external_input")

            sources_io.mkdir(parents=True, exist_ok=True)
            stage_root_io.mkdir(parents=True, exist_ok=True)
            artifact_dir_io.mkdir(parents=True, exist_ok=True)
            if sources_io.is_symlink() or stage_root_io.is_symlink() or artifact_dir_io.is_symlink():
                raise ValueError("guided Fetch stage directory cannot be a symlink")

            if action == "stage":
                assert source is not None and source_io is not None
                assert controlled_path is not None and source_sha256 is not None
                _copy_guided_fetch_stage_file(
                    source_io, temporary_source, controlled_path,
                    expected_sha256=source_sha256,
                    expected_byte_count=source_byte_count,
                )
                created_paths.append(controlled_path)

            common_record = {
                "schema": _GUIDED_FETCH_STAGE_SCHEMA,
                "action": action,
                "sequence": sequence,
                "event_id": event_id,
                "task_id": task_id,
                "task_kind": task_kind,
                "task_generation": task_generation,
                "ref_id": ref_id,
            }
            if action == "identity_skip":
                record = {
                    **common_record,
                    "source_tier": identity_skip_source_tier,
                    "source_sha256": identity_skip_source_sha256,
                    "source_stage_event_id": identity_skip_source_stage_event_id,
                    "actor_type": "user",
                }
            else:
                record = {
                    **common_record,
                    "source_tier": source_tier,
                    "identity_attested": identity_attested,
                    "source_ref": source_ref,
                    "original_filename": original_filename,
                    "original_path": original_path,
                    "controlled_path": (
                        None if controlled_path is None
                        else controlled_path.relative_to(run_root).as_posix()
                    ),
                    "sha256": source_sha256,
                    "byte_count": source_byte_count,
                    "supersedes_ocr_scan_ids": ocr_ids,
                    "source_metadata": (
                        payload.get("source_metadata")
                        if isinstance(payload, dict) else None
                    ),
                }
                accepted_warnings = (
                    payload.get("accepted_identity_warnings")
                    if isinstance(payload, dict) else None
                )
                if accepted_warnings:
                    record["accepted_identity_warnings"] = list(accepted_warnings)
            _validate_guided_fetch_stage_record(record, ref_key=ref_key)
            with Path(io_path(temporary_metadata)).open(
                "x", encoding="utf-8", newline="\n"
            ) as handle:
                json.dump(record, handle, ensure_ascii=False, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if os.path.lexists(io_path(metadata_path)):
                raise ValueError("guided Fetch stage event already exists")
            os.replace(Path(io_path(temporary_metadata)), Path(io_path(metadata_path)))
            created_paths.append(metadata_path)
            if gate is not None and lease_id is not None:
                commit_attempted = True
                gate.commit_transition(run_dir, lease_id)
                lease_id = None
            restored_payload = None
            if action == "stage":
                restored_payload = _guided_fetch_stage_payload(run_root, record)
            return {"record": record, "payload": restored_payload}
        except Exception:
            if not commit_attempted:
                for path in [
                    *created_paths,
                    temporary_source,
                    temporary_metadata,
                ]:
                    try:
                        Path(io_path(path)).unlink()
                    except FileNotFoundError:
                        pass
                    except OSError:
                        pass
                if gate is not None and lease_id is not None:
                    try:
                        gate.abort_transition(
                            run_dir, lease_id,
                            reason="guided Fetch stage artifact write failed",
                        )
                    except Exception:
                        pass
            raise
