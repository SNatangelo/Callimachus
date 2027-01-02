# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Wait for a Qt layout to finish instead of sleeping for a fixed time."""
from __future__ import annotations

import time

_POLL_MS = 50


def wait_for_layout(window, state, ready=lambda: True, *, quiet_polls=7, timeout=10.0):
    """Return once ``state`` stops changing, no animation runs and ``ready`` holds.

    On a busy computer a fixed wait can end in the middle of a sidebar animation
    or before a queued resize. After ``timeout`` the caller's assertions decide.
    """
    from PySide6.QtCore import QAbstractAnimation
    from PySide6.QtTest import QTest

    deadline = time.monotonic() + timeout
    previous, quiet = None, 0
    while time.monotonic() < deadline:
        QTest.qWait(_POLL_MS)
        current = state()
        moving = any(
            animation.state() == QAbstractAnimation.State.Running
            for animation in window.findChildren(QAbstractAnimation)
        )
        quiet = quiet + 1 if current == previous and not moving else 0
        previous = current
        if quiet >= quiet_polls and ready():
            return
