# core/app/runtime/guided_offer.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resume and Guided Fetch command formatting, offer eligibility and the resume-time table-verification guard."""

from __future__ import annotations

from core.app.runtime.settings import ACTION_REQUIRED
from core.app.runtime.startup import _stdin_is_interactive
from core.invocation import run_command


def _resume_command(run_dir: str, platform_name: str | None = None) -> str:
    """Format a shell-safe resume command for the operator's platform."""
    return run_command("--run", run_dir, "--resume", platform_name=platform_name)


def _guided_fetch_command(
    run_dir: str,
    platform_name: str | None = None,
    *,
    agent_identity: str | None = None,
) -> str:
    """Format the explicit human-operated Guided Fetch launch command."""
    args = ["--run", run_dir, "--resume", "--guided-fetch"]
    if agent_identity is not None:
        args.extend(("--agent-identity", agent_identity))
    return run_command(*args, platform_name=platform_name)


def _guided_fetch_pause_eligible(st: dict, result_code: int, *, autonomous: bool) -> bool:
    """Identify a paused Fetch run eligible for the guided workflow."""
    return bool(
        result_code == ACTION_REQUIRED
        and st.get("phase") == "fetch"
        and st.get("fetch_paused")
        and not autonomous
    )


def _guided_fetch_offer_available(st: dict, result_code: int, *, autonomous: bool) -> bool:
    """Offer the desktop workflow when the eligible pause can read a reply."""
    return bool(
        _guided_fetch_pause_eligible(st, result_code, autonomous=autonomous)
        and _stdin_is_interactive()
    )


def _apply_resume_table_verification(st: dict, requested: bool) -> None:
    """Apply the opt-in only while a resumed run can still parse its input."""
    if not requested or st.get("verify_table_citations"):
        return
    if st.get("phase") != "parse" or st.get("parse_review_paused"):
        raise RuntimeError(
            "--verify-table-citations cannot change a run after parsing; "
            "start a fresh run (or resume a frozen pre-parse run)"
        )
    st["verify_table_citations"] = True
