# core/app/commands/tasks_support.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared helpers for the task command modules."""

from __future__ import annotations

import hashlib
from importlib import import_module
import os

from core.app.runtime.operator_confirmation import TASK_ANSWER, confirm_operator_submission
from core.infra.db import RunRepository
from core.shared.filesystem_paths import io_path


def tasks_module():
    """The public task module; patched names are looked up on it at call time."""
    return import_module("core.app.commands.tasks")


def _read_text_maybe(path_or_text: str) -> str:
    if os.path.exists(path_or_text):
        with open(path_or_text, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    return path_or_text


def _read_text_file(path: str, flag: str) -> str:
    """Read a text answer file; a path that names no file is refused, not stored as text."""
    if not os.path.isfile(path):
        raise SystemExit(f"{flag} must name an existing text file: {path}")
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _require_task(repo: RunRepository, task_id: str):
    task = repo.get_task(task_id)
    if task is None:
        raise SystemExit(f"task not found: {task_id}")
    if task.status == "applied":
        raise SystemExit(
            f"task already applied: {task_id}; `tasks withdraw-answer` can take back an "
            "applied Fetch answer while the run is still paused in Fetch"
        )
    if task.status == "answered":
        # The repository accepts one answer per pending task; say so here
        # instead of failing later in admission with a traceback.
        raise SystemExit(
            f"task already answered: {task_id}; the recorded answer is applied on the "
            "next --resume. To change it, first withdraw it with `tasks withdraw-answer`"
        )
    if task.status == "cancelled":
        raise SystemExit(f"task cancelled: {task_id}")
    return task


# Subcommands that store an answer or a skip. The guided Fetch and Parse
# review windows admit through the same functions but never pass here.
ANSWER_COMMANDS = frozenset({
    "skip-fetch", "answer-fetch", "guided-proceed", "skip-identity",
    "answer-research", "answer-review",
})


def _guard_answer_command(args) -> None:
    """Refuse answers no run will read, and unconfirmed operator answers in agent runs."""
    repo = tasks_module()._repo(args.run)
    try:
        run = repo.get_run()
        assurance = repo.get_execution_assurance()
    finally:
        repo.close()
    if run.phase == "done" or run.status == "completed":
        raise SystemExit(
            f"completed run is immutable: {args.run}; a task answer would never be "
            "applied. Create a correction child with --remediate-completed."
        )
    if assurance.initial_origin == "agent" and getattr(args, "agent_identity", None) is None:
        confirm_operator_submission(TASK_ANSWER)


def _file_sha256(path: str | os.PathLike[str]) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(io_path(path), "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None
