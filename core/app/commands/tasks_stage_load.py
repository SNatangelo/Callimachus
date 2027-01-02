# core/app/commands/tasks_stage_load.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch stage journal reader and identity-skip answer binding."""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import re
from typing import Any

from core.app.commands.tasks_stage_validation import (
    _GUIDED_FETCH_STAGE_FILENAME,
    _GUIDED_FETCH_STAGE_ROOT,
    _guided_fetch_stage_payload,
    _validate_committed_guided_fetch_stage_files,
    _validate_guided_fetch_stage_files,
    _validate_guided_fetch_stage_record,
)
from core.app.commands.tasks_support import _file_sha256, tasks_module
from core.infra.db import RunRepository
from core.shared.filesystem_paths import io_path, logical_path


def load_guided_fetch_stage_artifacts(run_dir: str) -> dict[str, Any]:
    """Load latest confirmed Guided Fetch events, distinguishing signed commits.

    Protected runs consult the latest signed checkpoint file inventory. Files
    left by an interrupted, uncommitted stage therefore cannot shadow the last
    committed event. A damaged latest committed event is returned as an issue,
    never replaced with an older stage.
    """
    root = logical_path(run_dir)
    stage_root = root / "sources" / "guided_fetch_stages"
    stage_root_io = Path(io_path(stage_root))
    sources_io = Path(io_path(root / "sources"))
    if sources_io.is_symlink() or stage_root_io.is_symlink():
        raise ValueError("guided Fetch stage directory cannot be a symlink")
    if not stage_root_io.exists():
        return {"latest": {}, "issues": {}, "identity_skip_intents": []}
    if not stage_root_io.is_dir():
        raise ValueError("guided Fetch stage directory is not a directory")

    repo = RunRepository.open_readonly(run_dir)
    try:
        assurance = repo.get_execution_assurance()
        protected = assurance.protection == "agent_attested"
        checkpoints = repo.list_artifact_checkpoints()
    finally:
        repo.close()
    checkpoint_files: dict[str, tuple[str, int]] | None = None
    if protected:
        if not checkpoints:
            raise ValueError("protected Guided Fetch run has no signed artifact checkpoint")
        latest_files = checkpoints[-1].get("files")
        if not isinstance(latest_files, list):
            raise ValueError("Guided Fetch signed checkpoint file inventory is unavailable")
        checkpoint_files = {}
        for entry in latest_files:
            if not isinstance(entry, dict):
                raise ValueError("Guided Fetch signed checkpoint entry is malformed")
            path = entry.get("logical_path")
            digest = entry.get("sha256")
            byte_count = entry.get("byte_count")
            if (
                isinstance(path, str) and isinstance(digest, str)
                and type(byte_count) is int
            ):
                checkpoint_files[path] = (digest, byte_count)

    event_paths: dict[str, list[tuple[int, Path, str]]] = {}
    if checkpoint_files is not None:
        prefix = f"{_GUIDED_FETCH_STAGE_ROOT}/"
        for relative, expected in checkpoint_files.items():
            if not relative.startswith(prefix) or not relative.endswith(".json"):
                continue
            parts = PurePosixPath(relative).parts
            if len(parts) != 4:
                continue
            ref_key, filename = parts[2], parts[3]
            match = _GUIDED_FETCH_STAGE_FILENAME.fullmatch(filename)
            if not re.fullmatch(r"[0-9a-f]{16}", ref_key) or match is None:
                continue
            event_paths.setdefault(ref_key, []).append(
                (int(match.group("sequence")), root.joinpath(*parts), relative)
            )
    else:
        for ref_dir in stage_root_io.iterdir():
            if ref_dir.is_symlink() or not ref_dir.is_dir():
                continue
            ref_key = ref_dir.name
            if not re.fullmatch(r"[0-9a-f]{16}", ref_key):
                continue
            for metadata_io in ref_dir.iterdir():
                if metadata_io.suffix.lower() != ".json":
                    continue
                match = _GUIDED_FETCH_STAGE_FILENAME.fullmatch(metadata_io.name)
                if match is None:
                    continue
                relative = (stage_root / ref_key / metadata_io.name).as_posix()
                event_paths.setdefault(ref_key, []).append(
                    (int(match.group("sequence")), stage_root / ref_key / metadata_io.name, relative)
                )

    latest: dict[str, dict[str, Any]] = {}
    issues: dict[str, str] = {}
    identity_skip_intents: list[dict[str, Any]] = []
    for ref_key, rows in event_paths.items():
        max_sequence = max(row[0] for row in rows)
        if len({row[0] for row in rows}) != len(rows):
            # Two events with one sequence number leave the latest ambiguous.
            issues[ref_key] = (
                "Guided Fetch drafts share one event number. "
                "Discard them and confirm the sources again."
            )
            continue
        events: list[tuple[int, dict[str, Any]]] = []
        invalid_events: list[tuple[int, str]] = []
        damaged_latest = False
        for sequence, metadata_path, relative in sorted(rows):
            try:
                metadata_io = Path(io_path(metadata_path))
                if metadata_io.is_symlink() or not metadata_io.is_file():
                    raise ValueError("committed stage event is missing")
                if checkpoint_files is not None:
                    expected = checkpoint_files.get(relative)
                    if (
                        expected is None
                        or _file_sha256(metadata_path) != expected[0]
                        or metadata_io.stat().st_size != expected[1]
                    ):
                        raise ValueError("stage event failed its signed checkpoint hash")
                record = json.loads(metadata_io.read_text(encoding="utf-8"))
                _validate_guided_fetch_stage_record(record, ref_key=ref_key)
                if record["sequence"] != sequence:
                    raise ValueError("stage event sequence does not match its immutable filename")
                events.append((sequence, record))
            except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
                invalid_events.append((sequence, type(exc).__name__))
                if sequence == max_sequence:
                    damaged_latest = True
                    issues[ref_key] = (
                        f"Confirmed Guided Fetch draft is damaged ({type(exc).__name__}). "
                        "Discard it or confirm the source again."
                    )
        if damaged_latest:
            continue
        if len({record["ref_id"] for _, record in events}) > 1:
            # Two references whose keys collide must never share a draft.
            issues[ref_key] = (
                "Guided Fetch drafts of different references share one folder. "
                "Discard them and confirm the sources again."
            )
            continue

        stage_events = [
            (sequence, record) for sequence, record in events
            if record["action"] in {"stage", "discard"}
        ]
        if not stage_events:
            if invalid_events:
                _, error_type = max(invalid_events, key=lambda row: row[0])
                issues[ref_key] = (
                    f"Confirmed Guided Fetch draft is damaged ({error_type}). "
                    "Discard it or confirm the source again."
                )
            continue
        stage_sequence, stage_record = max(stage_events, key=lambda row: row[0])
        invalid_after_stage = [
            (sequence, error_type)
            for sequence, error_type in invalid_events
            if sequence >= stage_sequence
        ]
        if invalid_after_stage:
            _, error_type = max(invalid_after_stage, key=lambda row: row[0])
            issues[ref_key] = (
                f"Confirmed Guided Fetch draft is damaged ({error_type}). "
                "Discard it or confirm the source again."
            )
            continue
        try:
            if stage_record["action"] == "stage":
                if checkpoint_files is not None:
                    _validate_committed_guided_fetch_stage_files(
                        root, stage_record, checkpoint_files,
                    )
                else:
                    _validate_guided_fetch_stage_files(root, stage_record)
            latest[ref_key] = {
                "record": stage_record,
                "payload": (
                    None if stage_record["action"] == "discard"
                    else _guided_fetch_stage_payload(root, stage_record)
                ),
            }
        except (OSError, ValueError, KeyError) as exc:
            issues[ref_key] = (
                f"Confirmed Guided Fetch draft is damaged ({type(exc).__name__}). "
                "Discard it or confirm the source again."
            )
            continue

        if stage_record["action"] != "stage":
            continue
        matching_decisions = [
            (sequence, record) for sequence, record in events
            if sequence > stage_sequence
            and record["action"] == "identity_skip"
            and record["source_stage_event_id"] == stage_record["event_id"]
            and record["task_id"] == stage_record["task_id"]
            and record["task_kind"] == stage_record["task_kind"]
            and record["task_generation"] == stage_record["task_generation"]
            and record["ref_id"] == stage_record["ref_id"]
            and record["source_tier"] == stage_record["source_tier"]
            and record["source_sha256"] == stage_record["sha256"]
        ]
        if matching_decisions:
            _, decision = max(matching_decisions, key=lambda row: row[0])
            identity_skip_intents.append({
                **decision,
                "source_controlled_path": stage_record["controlled_path"],
            })
    return {
        "latest": latest,
        "issues": issues,
        "identity_skip_intents": identity_skip_intents,
    }


def guided_fetch_identity_skip_intents(
    repository: RunRepository, run_dir: str,
) -> set[tuple[str, str, str, str]]:
    """Return exact staged-source choices backed by current operator Fetch answers."""
    state = tasks_module().load_guided_fetch_stage_artifacts(run_dir)
    tasks = {
        task.task_id: task for task in repository.list_tasks(slot="fetch")
        if task.task_kind in {"fetch", "browser_challenge"}
    }
    source_records_by_ref: dict[str, list[Any]] = {}
    intents: set[tuple[str, str, str, str]] = set()
    for decision in state.get("identity_skip_intents", []):
        task = tasks.get(decision.get("task_id")) if isinstance(decision, dict) else None
        if (
            task is None
            or task.status != "applied"
            or task.generation != decision.get("task_generation")
            or task.task_kind != decision.get("task_kind")
        ):
            continue
        answer = repository.get_latest_task_answer(task.task_id)
        if (
            answer is None
            or answer.accepted_for_processing is not True
            or answer.generation != task.generation
            or answer.actor_type != "user"
        ):
            continue
        provenance = repository.get_task_answer_provenance(answer.answer_id)
        if (
            not isinstance(provenance, dict)
            or provenance.get("producer_class") != "operator"
        ):
            continue
        ref_id = decision["ref_id"]
        answer_source = _guided_fetch_answer_source(
            answer.raw_payload,
            task_kind=task.task_kind,
            ref_id=ref_id,
        )
        if (
            answer_source is None
            or answer_source[0] != decision["source_tier"]
            or not _guided_fetch_answer_matches_stage_path(
                run_dir,
                answer_source[1],
                decision.get("source_controlled_path"),
                answer_id=answer.answer_id,
                expected_sha256=decision["source_sha256"],
            )
        ):
            continue
        if ref_id not in source_records_by_ref:
            source_records_by_ref[ref_id] = repository.list_source_texts(ref_id)
        answer_provenance = f"controlled_task_answer:{answer.answer_id}"
        matching_sources = [source for source in source_records_by_ref[ref_id] if (
            source.ref_id == ref_id
            and source.tier == decision["source_tier"]
            and source.mapping == "operator_attested"
            and source.supplied_by == "user"
            and source.supplied_via == answer_provenance
        )]
        if len(matching_sources) != 1:
            continue
        source_sha256 = matching_sources[0].sha256
        if not isinstance(source_sha256, str) or not re.fullmatch(
            r"[0-9a-f]{64}", source_sha256,
        ):
            continue
        intents.add((answer.answer_id, ref_id, decision["source_tier"], source_sha256))
    return intents


def _guided_fetch_answer_source(
    payload: Any, *, task_kind: str, ref_id: str,
) -> tuple[str, str] | None:
    if not isinstance(payload, dict):
        return None
    if task_kind == "fetch":
        item = payload
    elif task_kind == "browser_challenge":
        items = payload.get("items")
        if not isinstance(items, list):
            return None
        matching = [
            candidate for candidate in items
            if isinstance(candidate, dict) and candidate.get("ref_id") == ref_id
        ]
        if len(matching) != 1:
            return None
        item = matching[0]
    else:
        return None
    tier = item.get("source_tier", "fulltext")
    file_path = item.get("file_path")
    if (
        item.get("found") is not True
        or item.get("guided_fetch") is not True
        or item.get("identity_attested") is not True
        or tier not in {"fulltext", "abstract"}
        or not isinstance(file_path, str)
        or not file_path.strip()
    ):
        return None
    return tier, file_path


def _guided_fetch_answer_matches_stage_path(
    run_dir: str,
    answer_path: str,
    controlled_path: Any,
    *,
    answer_id: str,
    expected_sha256: str,
) -> bool:
    if (
        not isinstance(controlled_path, str) or not controlled_path
        or not isinstance(answer_id, str)
        or not re.fullmatch(r"answer-[0-9a-f]{20}", answer_id)
        or not isinstance(expected_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)
    ):
        return False
    parts = PurePosixPath(controlled_path).parts
    if (
        PurePosixPath(controlled_path).is_absolute()
        or not parts
        or any(part in {"", ".", ".."} for part in parts)
    ):
        return False
    root = logical_path(run_dir)
    expected = root.joinpath(*parts)
    answer = Path(answer_path)
    expected_io = Path(io_path(expected))
    answer_io = Path(io_path(answer))
    root_io = Path(io_path(root))
    root_abs = Path(os.path.abspath(root_io))
    answer_abs = Path(os.path.abspath(answer_io))
    try:
        relative_answer = answer_abs.relative_to(root_abs)
    except ValueError:
        return False
    inbox_parts = relative_answer.parts
    admitted_copy_path = (
        len(inbox_parts) == 4
        and inbox_parts[0] == ".integrity-inbox"
        and inbox_parts[1] == "task-answers"
        and inbox_parts[2] == answer_id
        and re.fullmatch(r"file-[0-9]{3}\.[a-z0-9]{1,16}", inbox_parts[3])
    )
    if not admitted_copy_path:
        return False
    if answer_io.is_symlink() or not answer_io.is_file():
        return False
    if _file_sha256(answer_io) != expected_sha256:
        return False
    return _file_sha256(expected_io) == expected_sha256


def guided_fetch_identity_skip_answer_id(
    source_record: Any,
    ref_id: str,
    tier: str,
    intents: set[tuple[str, str, str, str]],
) -> str | None:
    """Match a source ledger row to its exact human-admitted skip decision."""
    if (
        source_record is None
        or source_record.ref_id != ref_id
        or source_record.tier != tier
        or source_record.mapping != "operator_attested"
        or source_record.supplied_by != "user"
        or not isinstance(source_record.supplied_via, str)
        or not source_record.supplied_via.startswith("controlled_task_answer:")
    ):
        return None
    answer_id = source_record.supplied_via.removeprefix("controlled_task_answer:")
    return (
        answer_id
        if (answer_id, ref_id, tier, source_record.sha256) in intents
        else None
    )
