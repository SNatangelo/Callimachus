# core/infra/integrity/liveness.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether the process that opened an artifact transition still exists.

The answer decides if somebody else may undo that process's unfinished writes,
so only a proof counts: whatever cannot be proven is ``UNKNOWN``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path


ALIVE = "alive"
DEAD = "dead"
UNKNOWN = "unknown"

_STABLE_IDENTITY = re.compile(
    r"uid:\d+:boot:(?P<boot>[^:]+):pid:(?P<pid>\d+):start:(?P<start>\d+)"
    r"(?::capability:[0-9a-f]+)?"
)
_PID_IDENTITY = re.compile(r"uid:\d+:pid:(?P<pid>\d+)")
_PROC = Path("/proc")


def _boot_id(proc: Path) -> str:
    return (proc / "sys/kernel/random/boot_id").read_text(encoding="ascii").strip()


def _stat_fields(proc: Path, pid: int) -> list[str]:
    """Fields of ``/proc/<pid>/stat`` from the state on; the name may hold spaces."""
    line = (proc / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    return line[line.rfind(")") + 2 :].split()


def process_instance(pid: int | None, uid: int) -> str:
    """Name one process so that a later process with the same pid differs."""
    if pid is None or pid <= 0:
        return f"uid:{uid}:process-unavailable"
    try:
        boot_id = _boot_id(_PROC)
        start_ticks = _stat_fields(_PROC, pid)[19]
    except (OSError, IndexError, ValueError):
        return f"uid:{uid}:pid:{pid}"
    return f"uid:{uid}:boot:{boot_id}:pid:{pid}:start:{start_ticks}"


def owner_pid(identity: str) -> int | None:
    match = _STABLE_IDENTITY.fullmatch(identity) or _PID_IDENTITY.fullmatch(identity)
    return int(match["pid"]) if match else None


def _pid_is_free(pid: int) -> bool:
    if os.name != "posix":
        return False  # os.kill would signal the process instead of probing it
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def process_liveness(identity: str, *, proc: Path = _PROC, pid_is_free=_pid_is_free) -> str:
    """Compare a recorded owner with the process that has its pid now."""
    if identity.startswith("caller:"):
        # Opened and closed inside one request of the single-threaded service:
        # one that is still open was left by a service that died.
        return DEAD
    pid = owner_pid(identity)
    if pid is None:
        return UNKNOWN
    stable = _STABLE_IDENTITY.fullmatch(identity)
    if stable is None:
        return DEAD if pid_is_free(pid) else UNKNOWN
    try:
        if _boot_id(proc) != stable["boot"]:
            return DEAD
        fields = _stat_fields(proc, pid)
        state, threads, start_ticks = fields[0], int(fields[17]), fields[19]
    except (FileNotFoundError, ProcessLookupError):
        # hidepid=2 hides the processes of other users in the same way.
        return DEAD if pid_is_free(pid) else UNKNOWN
    except (OSError, IndexError, ValueError):
        return UNKNOWN
    if start_ticks != stable["start"]:
        return DEAD
    if state in {"Z", "X", "x"} and threads <= 1:
        return DEAD
    return ALIVE
