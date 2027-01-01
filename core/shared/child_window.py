# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Keep command-line programs we start from opening a window of their own."""
from __future__ import annotations

import subprocess
import sys


def child_window_flags() -> int:
    """``creationflags`` for a command-line program whose output we read.

    The packaged app has no console, so Windows opens a new one, on top of
    everything, for each such program it starts. Started from a terminal, the
    program shares that terminal as before and Ctrl+C still reaches it.
    """
    if sys.platform != "win32":
        return 0
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetConsoleWindow.restype = ctypes.c_void_p
    return 0 if kernel32.GetConsoleWindow() else subprocess.CREATE_NO_WINDOW
