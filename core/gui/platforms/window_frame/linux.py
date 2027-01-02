# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Qt resize-edge calculation and window-system resize requests for Linux."""
from __future__ import annotations

import sys


def _qt_resize_edges(window, position, QtCore):
    """Return the resizable Qt window-system edges at a client position."""
    if window.isMaximized() or window.isFullScreen():
        return None
    bounds = window.rect()
    if not bounds.contains(position):
        return None

    minimum = window.minimumSize()
    maximum = window.maximumSize()
    horizontal = minimum.width() < maximum.width()
    vertical = minimum.height() < maximum.height()
    x, y = position.x(), position.y()
    border = 12 if sys.platform.startswith("linux") else 7
    horizontal_border = min(border, bounds.width() // 2)
    vertical_border = min(border, bounds.height() // 2)
    edges = None
    for active, edge in (
        (horizontal and x < horizontal_border, QtCore.Qt.Edge.LeftEdge),
        (
            horizontal and x >= bounds.width() - horizontal_border,
            QtCore.Qt.Edge.RightEdge,
        ),
        (vertical and y < vertical_border, QtCore.Qt.Edge.TopEdge),
        (
            vertical and y >= bounds.height() - vertical_border,
            QtCore.Qt.Edge.BottomEdge,
        ),
    ):
        if active:
            edges = edge if edges is None else edges | edge
    return edges


def start_system_resize(target, edges):
    handle = target.windowHandle()
    return handle is not None and handle.startSystemResize(edges)
