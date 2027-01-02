# core/app/answer_withdrawal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which recorded task answers can be taken back, and the trace a withdrawal leaves.

An answer Resume has not used yet only reopens its task. An applied Fetch
answer can go while the run is still paused in Fetch, because nothing has read
its text yet. Every other applied answer has results built on it that the run
cannot undo in place, so it is refused with the way out.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.infra.db.tasks.answer_withdrawal_store import (
    answer_source_rows,
    replaced_an_earlier_text,
    source_text_in_use,
    withdrawal_records,
)

RETRIEVAL_KINDS = frozenset({"fetch", "browser_challenge"})
_FRESH_START = (
    "To leave it out, start again from the same document with --fresh-start."
)
# A new run takes a supplied text from the Library again.
_FRESH_START_WITHOUT_TEXT = (
    "To leave it out, delete its text from the Library, then start again from the "
    "same document with --fresh-start."
)
_REPLACE_OR_RESTART = (
    "Supply the right source in Guided Fetch, which replaces it. " + _FRESH_START_WITHOUT_TEXT
)


class WithdrawalRefused(ValueError):
    """The answer stands; the message says why and what to do instead."""


class WithdrawalUnconfirmed(RuntimeError):
    """The answer is withdrawn, but the run's integrity record of it is not complete."""


@dataclass(frozen=True)
class WithdrawableAnswer:
    task_id: str
    task_kind: str
    generation: int
    status: str
    answer_id: str
    ref_ids: tuple[str, ...]
    source_rows: tuple[dict[str, Any], ...]
    # Supplied files by reference: (ref_id, tier, name in the answer inbox).
    supplied_files: tuple[tuple[str, str, str], ...]
    # Why the Guided Fetch draft behind a withdrawn answer is still open.
    draft_error: str | None = None
    # References for which the answer supplied a full text.
    fulltext_ref_ids: tuple[str, ...] = ()
    # References for which the answer supplied an abstract.
    abstract_ref_ids: tuple[str, ...] = ()
    # (folder of the run, files there that Resume would take again, not read to the end).
    resume_checks: tuple[tuple[str, tuple[str, ...], bool], ...] = ()


def check_withdrawable(repo, task_id: str) -> WithdrawableAnswer:
    """Describe the standing answer of a task, or refuse to withdraw it."""
    run = repo.get_run()
    if run.phase == "done" or run.status == "completed":
        raise WithdrawalRefused(
            "completed run is immutable: its answers cannot be withdrawn. "
            "Create a correction child with --remediate-completed."
        )
    if repo.get_active_session():
        raise WithdrawalRefused(
            "this run is in use, or its last session was interrupted: wait until it "
            "pauses, or resume it, then withdraw the answer"
        )
    task = repo.get_task(task_id)
    if task is None:
        raise WithdrawalRefused(f"task not found: {task_id}")
    if task.status == "pending":
        raise WithdrawalRefused(f"task has no answer to withdraw: {task_id} is still waiting for one")
    if task.status == "cancelled":
        raise WithdrawalRefused(f"task cancelled: {task_id}; it has no answer to withdraw")
    answer = repo.get_latest_task_answer(task_id)
    if answer is None or task.task_kind == "claim_evidence":
        raise WithdrawalRefused(
            f"task closed by the program: {task_id}; nobody answered it, so there is "
            "nothing to withdraw"
        )
    items = _retrieval_items(task, answer.raw_payload)
    rows: list[dict[str, Any]] = []
    if task.status == "applied":
        if task.task_kind not in RETRIEVAL_KINDS:
            raise WithdrawalRefused(
                f"answer already applied: {task_id}; later results are built on it and it "
                f"cannot be withdrawn in this run. {_FRESH_START}"
            )
        if run.phase != "fetch" or run.status != "paused":
            supplied = any(item.get("found") is not False for _ref_id, item in items)
            raise WithdrawalRefused(
                f"answer already applied: {task_id}; the run is no longer paused in Fetch "
                "and it cannot be withdrawn in this run. "
                + (_FRESH_START_WITHOUT_TEXT if supplied else _FRESH_START)
            )
        rows = _applied_source_rows(repo, task_id, answer.answer_id, items)
    elif answer_source_rows(repo, answer.answer_id):
        raise WithdrawalRefused(
            f"answer partly applied: {task_id}; the last resume stopped while using it. "
            "Resume the run, then withdraw the answer"
        )
    return WithdrawableAnswer(
        task_id=task_id, task_kind=task.task_kind, generation=task.generation,
        status=task.status, answer_id=answer.answer_id,
        ref_ids=tuple(ref_id for ref_id, _item in items) or (
            (task.ref_id,) if task.ref_id else ()
        ),
        source_rows=tuple(rows),
        fulltext_ref_ids=tuple(
            ref_id for ref_id, item in items
            if item.get("found") is not False
            and item.get("source_tier", "fulltext") == "fulltext"
        ),
        abstract_ref_ids=tuple(
            ref_id for ref_id, item in items
            if item.get("found") is not False and item.get("source_tier") == "abstract"
        ),
        supplied_files=tuple(
            (ref_id, item.get("source_tier", "fulltext"), Path(item["file_path"]).name)
            for ref_id, item in items
            if item.get("found") is not False and isinstance(item.get("file_path"), str)
        ),
    )


def _retrieval_items(task, payload: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    if task.task_kind == "fetch":
        return [(task.ref_id, payload)]
    if task.task_kind == "browser_challenge":
        return [(item["ref_id"], item) for item in payload.get("items") or []]
    return []


def _applied_source_rows(
    repo, task_id: str, answer_id: str, items: list[tuple[str, dict[str, Any]]],
) -> list[dict[str, Any]]:
    """The rows to drop; refuses when dropping them would not undo the answer."""
    ref_ids = [ref_id for ref_id, _item in items]
    open_tasks = [
        other.task_id for status in ("pending", "answered")
        for other in repo.list_tasks(slot="fetch", status=status, ref_ids=ref_ids)
        if other.task_id != task_id
    ]
    if open_tasks:
        raise WithdrawalRefused(
            f"answer already applied: {task_id}; another request for the same reference "
            f"is open ({open_tasks[0]}): answer or withdraw that one"
        )
    rows = answer_source_rows(repo, answer_id)
    stored = {row["ref_id"] for row in rows}
    for ref_id, item in items:
        if item.get("found") is not False and ref_id not in stored:
            raise WithdrawalRefused(
                f"answer already applied: {task_id}; its file was read by OCR, replaced "
                "later, or was a copy of a text the run already had, so it cannot be "
                f"withdrawn. {_REPLACE_OR_RESTART}"
            )
    for row in rows:
        if source_text_in_use(repo, row["source_text_id"]):
            raise WithdrawalRefused(
                f"answer already applied: {task_id}; its source has an identity review. "
                "Answer that review with keep-unverified to leave the source out."
            )
        if row["origin"] == "ocr" or replaced_an_earlier_text(repo, row):
            raise WithdrawalRefused(
                f"answer already applied: {task_id}; its text took the place of a scan or of "
                "an earlier text that cannot be put back, so it cannot be withdrawn. "
                f"{_REPLACE_OR_RESTART}"
            )
    return rows


def withdrawn_answers(repo, task_id: str) -> list[dict[str, Any]]:
    """The withdrawal records of a task, oldest first."""
    return [item for item in withdrawal_records(repo) if item["task_id"] == task_id]
