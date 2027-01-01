# core/app/commands/tasks_withdraw.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Take back an answer already given to a task."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

from core.app.answer_withdrawal import (
    WithdrawableAnswer,
    WithdrawalRefused,
    WithdrawalUnconfirmed,
    check_withdrawable,
)
from core.app.commands.tasks_admission import _answer_refused
from core.app.commands.tasks_stage_journal import _write_guided_fetch_stage_event
from core.app.commands.tasks_stage_validation import guided_fetch_stage_key
from core.app.commands.tasks_support import _file_sha256, tasks_module
from core.app.runtime.operator_confirmation import (
    ANSWER_WITHDRAWAL,
    confirm_operator_submission,
)
from core.infra.db import RunRepository
from core.infra.db.connection import run_source_mutation_lock
from core.infra.db.tasks.answer_withdrawal_store import (
    RECORD_SCHEMA,
    reopen_for_withdrawal,
    withdrawal_root,
)
from core.fetch.admission import provided_assignment
from core.infra.integrity import AuthorityError, IntegrityGateError, IntegrityInUse
from core.shared.filesystem_paths import io_path, logical_path


def withdraw_answer(
    run_dir: str,
    task_id: str,
    *,
    expected_generation: int | None = None,
    reason: str | None = None,
    agent_identity: str | None = None,
    debug_override_artifact_integrity: bool = False,
    debug_override_reason: str | None = None,
) -> WithdrawableAnswer:
    """Reopen a task as if its answer had not been given, keeping the trace of it."""
    gate = lease_id = None
    with run_source_mutation_lock(run_dir):
        repo = RunRepository.open(run_dir)
        try:
            answer = check_withdrawable(repo, task_id)
            if expected_generation is not None and answer.generation != expected_generation:
                raise WithdrawalRefused(
                    "this answer was replaced or withdrawn meanwhile: reload and check it again"
                )
            files = _require_owner(repo, answer, agent_identity)
            try:
                resolution = tasks_module()._answer_gate(SimpleNamespace(
                    run=run_dir, agent_identity=agent_identity,
                    debug_override_artifact_integrity=debug_override_artifact_integrity,
                    debug_override_reason=debug_override_reason,
                ))
            except SystemExit as exc:
                raise ValueError(str(exc)) from exc
            gate = getattr(resolution, "gate", resolution)
            if gate is not None:
                lease_id = gate.begin_transition(run_dir, checkpoint_kind="external_input")
            moved: list[tuple[Path, Path]] = []
            record_path = withdrawal_root(run_dir) / answer.answer_id / "record.json"
            try:
                _set_archived_originals_aside(run_dir, repo, answer, files, moved)
                _write_record(record_path, {
                    "schema": RECORD_SCHEMA,
                    "answer_id": answer.answer_id,
                    "task_id": answer.task_id,
                    "task_kind": answer.task_kind,
                    "task_generation": answer.generation,
                    "answer_state": answer.status,
                    "ref_ids": list(answer.ref_ids),
                    "withdrawn_at": datetime.now(timezone.utc).isoformat(),
                    "withdrawn_by": agent_identity or "user",
                    "reason": reason,
                    "source_rows": list(answer.source_rows),
                    "files": [
                        {
                            "from": source.relative_to(logical_path(run_dir)).as_posix(),
                            "to": target.relative_to(logical_path(run_dir)).as_posix(),
                        }
                        for source, target in moved
                    ],
                })
                reopen_for_withdrawal(
                    repo, task_id=answer.task_id, answer_id=answer.answer_id,
                    expected_status=answer.status, expected_generation=answer.generation,
                    source_text_ids=tuple(
                        row["source_text_id"] for row in answer.source_rows
                    ),
                )
            except Exception:
                _undo_files(record_path, moved)
                if gate is not None:
                    try:
                        gate.abort_transition(
                            run_dir, lease_id, reason="task answer withdrawal failed",
                        )
                    except Exception:
                        pass  # the first error is the one to report
                raise
        finally:
            repo.close()
        if gate is not None:
            try:
                gate.commit_transition(run_dir, lease_id)
            except Exception as exc:
                raise WithdrawalUnconfirmed(str(exc).strip() or type(exc).__name__) from exc
        try:
            _discard_consumed_drafts(
                run_dir, answer, agent_identity=agent_identity,
                debug_override_artifact_integrity=debug_override_artifact_integrity,
                debug_override_reason=debug_override_reason,
            )
        except (Exception, SystemExit) as exc:
            # The answer is already withdrawn: saying otherwise would be false.
            answer = replace(answer, draft_error=str(exc).strip() or type(exc).__name__)
    # The person knows the file by the name it had when supplied, not the inbox one.
    names = tuple(str(item.get("original_name") or "") for item in files)
    return replace(answer, resume_checks=_files_resume_takes_again(run_dir, answer, names))


def _files_resume_takes_again(
    run_dir: str, answer: WithdrawableAnswer, supplied_names: tuple[str, ...],
) -> tuple[tuple[str, tuple[str, ...], bool], ...]:
    """What, left in a folder, would undo the withdrawal. Only looked at, never touched.

    A folder is listed when it holds such a file or was not read to the end, also
    when reading it failed.
    """
    folders = (
        ("user_sources/fulltexts", answer.fulltext_ref_ids,
         provided_assignment.files_assigned_to),
        ("user_sources/abstracts", answer.abstract_ref_ids,
         provided_assignment.abstracts_assigned_to),
    )
    checks = []
    for folder, ref_ids, assigned_to in folders:
        if not ref_ids:
            continue
        try:
            repo = RunRepository.open(run_dir)
            try:
                references = {
                    item["id"]: item
                    for item in repo.effective_parse_payload().get("references", [])
                }
                resolve_map = repo.resolve_payload_map()
            finally:
                repo.close()
            files, complete = assigned_to(
                str(Path(run_dir) / folder), references, resolve_map, ref_ids, supplied_names,
            )
        except Exception:
            files, complete = [], False  # withdrawn anyway; only the check did not finish
        if files or not complete:
            checks.append((folder, tuple(files), not complete))
    return tuple(checks)


def _require_owner(
    repo, answer: WithdrawableAnswer, agent_identity: str | None,
) -> list[dict[str, Any]]:
    """An agent takes back only what an agent answered. Returns the admitted files."""
    provenance = repo.get_task_answer_provenance(answer.answer_id) or {}
    if agent_identity is not None:
        if agent_identity != repo.get_execution_assurance().agent_identity:
            raise WithdrawalRefused("--agent-identity does not match the one recorded for this run")
        if provenance.get("producer_class") != "agent":
            raise WithdrawalRefused(
                f"answer given by the user: {answer.task_id}; only the user can withdraw it, "
                "without --agent-identity"
            )
    return list(provenance.get("files") or [])


def _set_archived_originals_aside(
    run_dir: str, repo, answer: WithdrawableAnswer, files: list[dict[str, Any]],
    moved: list[tuple[Path, Path]],
) -> None:
    """Move the originals Fetch archived in ``sources/provided``.

    The archive never replaces a file of the same name: left there, the
    withdrawn original would stand for the right one supplied under that name.
    ``moved`` is filled as files move, for the undo.
    """
    if not answer.source_rows:
        return
    sha256_by_name = {Path(item["stored_path"]).name: item["sha256"] for item in files}
    root = logical_path(run_dir)
    for ref_id, tier, name in answer.supplied_files:
        reference = repo.get_effective_reference(ref_id)
        folder = "fulltexts" if tier == "fulltext" else "abstracts"
        source = root / "sources" / "provided" / folder / f"{reference.ref_number}_{name}"
        target = withdrawal_root(run_dir) / answer.answer_id / source.name
        expected = sha256_by_name.get(name)
        if expected is None:
            continue
        if _file_sha256(source) == expected:
            os.makedirs(io_path(target.parent), exist_ok=True)
            os.replace(io_path(source), io_path(target))
        elif _file_sha256(target) != expected:
            continue
        # Otherwise a withdrawal that was cut short had already moved it.
        moved.append((source, target))


def _write_record(path: Path, record: dict[str, Any]) -> None:
    os.makedirs(io_path(path.parent), exist_ok=True)
    temporary = path.with_name(".record.json.tmp")
    with open(io_path(temporary), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(io_path(temporary), io_path(path))


def _undo_files(record_path: Path, moved: list[tuple[Path, Path]]) -> None:
    for source, target in reversed(moved):
        os.replace(io_path(target), io_path(source))
    for path in (record_path, record_path.with_name(".record.json.tmp")):
        try:
            os.unlink(io_path(path))
        except FileNotFoundError:
            pass
    try:
        os.rmdir(io_path(record_path.parent))
    except OSError:
        pass


def _discard_consumed_drafts(run_dir: str, answer: WithdrawableAnswer, **gate_options) -> None:
    """Close the Guided Fetch drafts this answer came from.

    They name the generation that was answered, and Guided Fetch refuses to
    proceed while a draft belongs to an earlier one.
    """
    latest = tasks_module().load_guided_fetch_stage_artifacts(run_dir).get("latest", {})
    for ref_id in answer.ref_ids:
        record = (latest.get(guided_fetch_stage_key(ref_id)) or {}).get("record") or {}
        if (
            record.get("action") != "stage" or record.get("task_id") != answer.task_id
            or record.get("task_generation") != answer.generation
        ):
            continue
        _write_guided_fetch_stage_event(
            run_dir, action="discard", task_id=answer.task_id, task_kind=answer.task_kind,
            task_generation=answer.generation + 1, ref_id=ref_id, payload=None,
            original_path=None, original_filename=None,
            supersedes_ocr_scan_ids=record.get("supersedes_ocr_scan_ids"),
            **gate_options,
        )


def _print_note(line: str) -> None:
    # A file name the console cannot encode must not turn a done withdrawal into a failure.
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(line.encode(encoding, errors="replace").decode(encoding, errors="replace"))


def cmd_withdraw_answer(args) -> int:
    repo = tasks_module()._repo(args.run)
    try:
        # Refuse before asking the human to confirm something impossible.
        answer = check_withdrawable(repo, args.task)
        launched_by_agent = repo.get_execution_assurance().initial_origin == "agent"
    except WithdrawalRefused as exc:
        raise SystemExit(str(exc)) from None
    finally:
        repo.close()
    if launched_by_agent and args.agent_identity is None:
        confirm_operator_submission(ANSWER_WITHDRAWAL)
    try:
        answer = withdraw_answer(
            args.run, args.task, expected_generation=answer.generation, reason=args.reason,
            agent_identity=args.agent_identity,
            debug_override_artifact_integrity=args.debug_override_artifact_integrity,
            debug_override_reason=args.debug_override_reason,
        )
    except ValueError as exc:
        raise SystemExit(f"answer not withdrawn: {exc}") from exc
    except WithdrawalUnconfirmed as exc:
        # The next resume restores the last signed state unless the record was signed.
        raise SystemExit(
            f"answer withdrawn, but the integrity record of the run was not completed: {exc}. "
            "The next resume can bring the answer back: resume the run, then check "
            f"{args.task} before you answer it again."
        ) from exc
    except (AuthorityError, IntegrityGateError, IntegrityInUse) as exc:
        raise _answer_refused(exc, "the withdrawal") from exc
    print(f"answer withdrawn: {args.task} is waiting for an answer again")
    if len(answer.ref_ids) > 1:
        print(f"the request covers {len(answer.ref_ids)} references: {', '.join(answer.ref_ids)}")
    if answer.draft_error:
        _print_note(
            f"note: the Guided Fetch draft of this answer could not be closed ({answer.draft_error}). "
            "Before Continue / skip remaining in Guided Fetch, discard that draft or confirm the "
            "right source."
        )
    for folder, names, unchecked in answer.resume_checks:
        if names:
            _print_note(
                f"note: resume would take again what is still in {folder} of the run "
                f"folder: {', '.join(names)}. Remove it from that folder before you "
                "resume, or this withdrawal is undone."
            )
        if unchecked:
            _print_note(
                f"note: {folder} of the run folder was not checked to the end. If it "
                "still holds the file you withdrew, remove it before you resume, or this "
                "withdrawal is undone."
            )
    return 0
