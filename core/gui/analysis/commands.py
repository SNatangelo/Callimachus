# core/gui/analysis/commands.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure command-projection helpers for the desktop shell."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def _command_spec(
    value: Sequence[str] | Mapping[str, Any],
) -> tuple[list[str], str | None, dict[str, str]]:
    """Accept an injected command or an explicit command/run projection.

    The mapping form lets the application reveal the new run directory before
    Parse persists its first snapshot, while preserving a compact list form for
    tests and callers that already know the run.
    """
    if isinstance(value, Mapping):
        raw_command = value.get("command") or ()
        run_dir = value.get("run_dir")
        raw_environment = value.get("environment") or {}
        environment = (
            {str(name): str(item) for name, item in raw_environment.items()}
            if isinstance(raw_environment, Mapping)
            else {}
        )
        return (
            list(raw_command)
            if isinstance(raw_command, Sequence) and not isinstance(raw_command, str)
            else [],
            run_dir if isinstance(run_dir, str) else None,
            environment,
        )
    return list(value) if not isinstance(value, str) else [], None, {}
