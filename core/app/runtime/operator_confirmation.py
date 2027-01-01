# core/app/runtime/operator_confirmation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Human confirmation before an agent-launched run records the operator's word.

In a run an agent launched, anything submitted without ``--agent-identity`` is
recorded as the human operator's own. The task answer commands and the Guided
Fetch window both ask the same question, on an interactive terminal only.
"""

from __future__ import annotations

from dataclasses import dataclass
import sys


@dataclass(frozen=True)
class OperatorSubmission:
    """What is recorded as the operator's, in the words the human is asked about."""

    statement: str
    refusal: str
    question: str


TASK_ANSWER = OperatorSubmission(
    statement="An answer without --agent-identity is recorded as the human operator's own.",
    refusal="an agent-launched run records an answer without --agent-identity as the operator's",
    question="Human user: record this answer as yours? [yes/no] ",
)

ANSWER_WITHDRAWAL = OperatorSubmission(
    statement="A withdrawal without --agent-identity is recorded as the human operator's own.",
    refusal="an agent-launched run records a withdrawal without --agent-identity as the operator's",
    question="Human user: withdraw this answer? [yes/no] ",
)

GUIDED_FETCH_SOURCES = OperatorSubmission(
    statement=(
        "Sources submitted in the Guided Fetch window without --agent-identity are "
        "recorded as the human operator's own."
    ),
    refusal=(
        "an agent-launched run records Guided Fetch sources submitted without "
        "--agent-identity as the operator's"
    ),
    question=(
        "Human user: record the sources submitted in this window as yours? [yes/no] "
    ),
)


def run_launched_by_agent(run_dir: str) -> bool:
    """Whether the run's recorded initial origin is an agent."""
    from core.infra.db import RunRepository

    repo = RunRepository.open_readonly(run_dir)
    try:
        return repo.get_execution_assurance().initial_origin == "agent"
    finally:
        repo.close()


def confirm_operator_submission(submission: OperatorSubmission, *, ask=None) -> None:
    """Ask the human on a TTY; anything but an explicit yes refuses."""
    confirm_on_tty(
        "This run was launched by an agent. " + submission.statement
        + " An agent must pass --agent-identity.",
        refusal=submission.refusal, question=submission.question,
        declined="human user declined to record this as the operator's", ask=ask,
    )


def confirm_on_tty(
    explanation: str, *, refusal: str, question: str, declined: str, ask=None,
) -> None:
    """Explain, then require the human's explicit yes on an interactive TTY."""
    print(explanation, file=sys.stderr)
    if not sys.stdin.isatty():
        raise SystemExit("human confirmation required on an interactive TTY: " + refusal)
    try:
        answer = (ask or input)(question).strip().lower()
    except (EOFError, KeyboardInterrupt) as exc:
        raise SystemExit("human confirmation was not provided") from exc
    if answer not in {"yes", "y"}:
        raise SystemExit(declined)
