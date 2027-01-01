# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Linux display-environment availability check."""
from __future__ import annotations

import os


def _linux_gui_environment_available() -> bool:
    """Return whether Linux has a display or an explicitly selected Qt platform."""
    return any(
        os.environ.get(name)
        for name in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")
    )
