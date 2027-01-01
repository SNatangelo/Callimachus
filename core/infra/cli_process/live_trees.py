# core/infra/cli_process/live_trees.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The command-line tools this process has running, for an exit without cleanup.

`os._exit` runs no `finally` block, and these children outlive their parent: on
Linux and macOS they are started in a session of their own. A child in a
Windows job ends with its parent and is not listed here.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading


_LOCK = threading.Lock()
_LIVE: set[int] = set()


def add(pid: int) -> None:
    """Record the leader of a process group (Windows: the root of a tree)."""
    with _LOCK:
        _LIVE.add(pid)


def discard(pid: int) -> None:
    """Forget a tree, once it was stopped or released."""
    with _LOCK:
        _LIVE.discard(pid)


def kill_all() -> None:
    """Kill every tree still running. Only for a process that is about to exit."""
    with _LOCK:
        pids = sorted(_LIVE)
        _LIVE.clear()
    for pid in pids:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                os.killpg(pid, signal.SIGKILL)
        except (OSError, subprocess.SubprocessError):
            pass  # already gone, or not ours to kill: the exit must go on
