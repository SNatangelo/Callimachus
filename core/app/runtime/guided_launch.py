# core/app/runtime/guided_launch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch offer and launch after a Fetch pause."""

from __future__ import annotations

import sys
import subprocess
from importlib import import_module

from core.app.runtime.operator_confirmation import (
    GUIDED_FETCH_SOURCES,
    confirm_operator_submission,
    run_launched_by_agent,
)


def _confirm_if_agent_run(st: dict, agent_identity: str | None, ask) -> None:
    """Without --agent-identity the window's sources are the operator's.

    In a run an agent launched, a human must say so on a TTY, as for the task
    answer commands. A run whose origin cannot be read is asked too.
    """
    if agent_identity is not None:
        return
    try:
        agent_run = run_launched_by_agent(st["run_dir"])
    except Exception:  # unreadable origin: ask rather than assume a human launch
        agent_run = True
    if agent_run:
        confirm_operator_submission(GUIDED_FETCH_SOURCES, ask=ask)


def _maybe_run_guided_fetch(
    st: dict,
    result_code: int,
    *,
    autonomous: bool,
    guided_fetch_requested: bool = False,
    agent_identity: str | None = None,
    ask=input,
    resume_runner=subprocess.run,
) -> int | None:
    """Ask, launch the opt-in GUI, then resume only after its explicit proceed."""
    _r = import_module("core.app.run")
    if not _r._guided_fetch_pause_eligible(st, result_code, autonomous=autonomous):
        if guided_fetch_requested:
            print(
                "Guided Fetch was not launched: this run is not paused in Fetch.",
                file=sys.stderr,
            )
        return None
    if guided_fetch_requested:
        _confirm_if_agent_run(st, agent_identity, ask)
        from core.gui.launcher import launch_guided_fetch, missing_guided_dependencies

        missing = missing_guided_dependencies()
        if missing:
            print(
                "Guided Fetch was not launched: optional components are missing "
                f"({', '.join(missing)}). Install requirements-gui.txt and retry.",
                file=sys.stderr,
            )
            return None
        from core.app.guided_fetch import GuidedFetchController

        # The agent may request this window. Its identity remains attached to
        # the controller so admission can reject a Guided Fetch answer rather
        # than treating the desktop callback as an operator identity.
        controller = GuidedFetchController(st["run_dir"], agent_identity=agent_identity)
        launched = launch_guided_fetch(
            st["run_dir"],
            submit_source=controller.stage_source,
            proceed=controller.proceed,
            prepare_proceed=controller.proceed,
            discard_source=controller.discard_source,
            withdraw_answer=controller.withdraw_answer,
            refresh_library_sources=controller.refresh_library_sources,
            submit_identity_review=controller.submit_identity_decision,
            identity_review_allowed=controller.identity_review_allowed,
        )
        if not launched.started:
            print(f"Guided Fetch was not launched: {launched.reason}", file=sys.stderr)
            return None
        if not controller.proceeded:
            return None
        return _r._resume_paused_run(
            st, agent_identity=agent_identity, resume_runner=resume_runner
        )
    if not _r._guided_fetch_offer_available(st, result_code, autonomous=autonomous):
        print(
            "Guided Fetch needs an interactive terminal. To launch it on explicit "
            "request, use the command below; on a run an agent launched, without "
            "--agent-identity, a human must run it from an interactive terminal:\n"
            f"  {_r._guided_fetch_command(st['run_dir'], agent_identity=agent_identity)}",
        )
        return None
    try:
        answer = ask(
            "Start Guided Fetch? [y/N/skip] "
            "(skip waives the remaining source retrievals): "
        ).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return None
    if answer == "skip" or answer in {"y", "yes", "s", "si", "sì"}:
        # "skip" waives the retrievals as the operator, too.
        _confirm_if_agent_run(st, agent_identity, ask)
    if answer == "skip":
        from core.app.guided_fetch import GuidedFetchController

        try:
            summary = GuidedFetchController(
                st["run_dir"], agent_identity=agent_identity
            ).proceed()
        except (OSError, ValueError) as exc:
            print(f"Could not waive pending Fetch tasks: {exc}", file=sys.stderr)
            return None
        waived = len(summary.get("waived_ref_ids") or ())
        print(f"Waived {waived} unresolved source retrieval(s); resuming at Verify.")
        return _r._resume_paused_run(
            st, agent_identity=agent_identity, resume_runner=resume_runner
        )
    if answer not in {"y", "yes", "s", "si", "sì"}:
        return None

    from core.gui.launcher import (
        install_guided_dependencies,
        launch_guided_fetch,
        missing_guided_dependencies,
    )

    missing = missing_guided_dependencies()
    if missing:
        try:
            install = ask(
                "Optional components are missing "
                f"({', '.join(missing)}). Install them now? [y/N]: "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return None
        if install not in {"y", "yes", "s", "si", "sì"}:
            print("Guided Fetch was not launched: optional components were not installed.")
            return None
        installed, reason = install_guided_dependencies()
        if not installed:
            print(f"Guided Fetch was not launched: {reason}", file=sys.stderr)
            return None

    from core.app.guided_fetch import GuidedFetchController

    controller = GuidedFetchController(st["run_dir"], agent_identity=agent_identity)
    launched = launch_guided_fetch(
        st["run_dir"],
        submit_source=controller.stage_source,
        proceed=controller.proceed,
        prepare_proceed=controller.proceed,
        discard_source=controller.discard_source,
        withdraw_answer=controller.withdraw_answer,
        refresh_library_sources=controller.refresh_library_sources,
        submit_identity_review=controller.submit_identity_decision,
        identity_review_allowed=controller.identity_review_allowed,
    )
    if not launched.started:
        print(f"Guided Fetch was not launched: {launched.reason}", file=sys.stderr)
        return None
    if not controller.proceeded:
        return None

    return _r._resume_paused_run(
        st, agent_identity=agent_identity, resume_runner=resume_runner
    )
