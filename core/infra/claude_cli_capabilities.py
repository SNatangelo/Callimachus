# core/infra/claude_cli_capabilities.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Capability probe for the Claude Code CLI.

Callimachus runs Claude non-interactively with ``--permission-prompts none``.
Older CLIs (for example some npm releases) reject that option, which would
otherwise surface as an opaque non-zero exit on every call. The flag is never
dropped: a CLI that does not advertise it in ``--help`` is refused up front.
"""
from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path

from core.infra._local_executables import cli_argv
from core.shared.child_window import child_window_flags

PERMISSION_PROMPTS_FLAG = "--permission-prompts"
_PROBE_TIMEOUT = 10.0
_MAX_OUTPUT_CHARS = 512 * 1024
_VERSION = re.compile(r"\d+(?:\.\d+){1,3}")

# (executable path, modification time ns) -> "supported" | "unsupported".
# Probe failures and timeouts are never cached.
_cache: dict[tuple[str, int], bool] = {}


class ClaudeCliCapabilityError(RuntimeError):
    """The installed Claude CLI cannot run Callimachus' non-interactive contract.

    ``update_required`` is True when the CLI answered but lacks the option, and
    False when the probe itself could not complete.
    """

    def __init__(self, message: str, *, update_required: bool):
        super().__init__(message)
        self.update_required = update_required


def _run(argv: list[str], env: Mapping[str, str], cwd: Path | None) -> str:
    completed = subprocess.run(
        argv, input="", capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=_PROBE_TIMEOUT, env=dict(env),
        cwd=str(cwd) if cwd is not None else None,
        creationflags=child_window_flags(),
    )
    if completed.returncode != 0:
        raise OSError("probe exited non-zero")
    return (completed.stdout or "")[:_MAX_OUTPUT_CHARS]


def _version(
    path: str, env: Mapping[str, str], cwd: Path | None, *, inherit: bool = True,
) -> str | None:
    try:
        match = _VERSION.search(
            _run(cli_argv([path, "--version"], dict(env), inherit=inherit), env, cwd)
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return match.group(0) if match else None


def require_permission_prompts_support(
    path: str, env: Mapping[str, str], cwd: Path | None = None, *, inherit: bool = True,
) -> None:
    """Raise ClaudeCliCapabilityError unless ``claude --help`` lists the flag.

    Runs only ``--help``/``--version``; no model is called. inherit=False: ``env``
    is the whole environment and os.environ is never read to locate Node.js.
    """
    try:
        key = (str(path), os.stat(path).st_mtime_ns)
    except OSError:
        key = None
    supported = _cache.get(key) if key is not None else None
    if supported is None:
        try:
            help_text = _run(
                cli_argv([path, "--help"], dict(env), inherit=inherit), env, cwd,
            )
        except (OSError, subprocess.SubprocessError, ValueError):
            raise ClaudeCliCapabilityError(
                f"The installed Claude CLI ({path}) could not be checked for "
                f"{PERMISSION_PROMPTS_FLAG} support (its --help did not complete); "
                "reinstall or update Claude Code.",
                update_required=False,
            ) from None
        supported = PERMISSION_PROMPTS_FLAG in help_text
        if key is not None:
            _cache[key] = supported
    if supported:
        return
    version = _version(path, env, cwd, inherit=inherit)
    detail = f"{path}, version {version}" if version else str(path)
    raise ClaudeCliCapabilityError(
        f"The installed Claude CLI ({detail}) does not support "
        f"{PERMISSION_PROMPTS_FLAG}; update Claude Code.",
        update_required=True,
    )
