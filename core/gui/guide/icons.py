# core/gui/guide/icons.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Theme-aware Atlante icons for Guide labels and buttons.

Widgets carry ``guideIconKey`` / ``guideIconRole`` / ``guideIconSize`` properties,
so a theme change recolours them in one pass without rebuilding any page.
"""
from __future__ import annotations

FAQ_CHEVRON = "faq-chevron"


def _icon(QtCore, QtGui, key, color, size):
    from ..presentation.icons import icon as atlas_icon

    if key != FAQ_CHEVRON:
        return atlas_icon(QtCore, QtGui, key, color=color, size=size)
    # A checkable FAQ question shows a right chevron closed and a down chevron open.
    result = QtGui.QIcon()
    for source, state in (("chevron-right", QtGui.QIcon.State.Off),
                          ("chevron", QtGui.QIcon.State.On)):
        pixmap = atlas_icon(QtCore, QtGui, source, color=color, size=size).pixmap(size, size)
        result.addPixmap(pixmap, QtGui.QIcon.Mode.Normal, state)
    return result


def mark_icon(widget, key, role="muted", size=16):
    widget.setProperty("guideIconKey", key)
    widget.setProperty("guideIconRole", role)
    widget.setProperty("guideIconSize", size)


def apply_icon_colors(QtCore, QtGui, QtWidgets, root, palette):
    """Paint every marked icon under ``root`` with its role colour."""
    colors = {"accent": palette.accent, "muted": palette.muted, "ink": palette.ink}
    for widget in root.findChildren(QtWidgets.QWidget):
        key = widget.property("guideIconKey")
        if not key:
            continue
        size = int(widget.property("guideIconSize") or 16)
        color = colors.get(widget.property("guideIconRole"), palette.muted)
        icon = _icon(QtCore, QtGui, str(key), color, size)
        if isinstance(widget, QtWidgets.QAbstractButton):
            widget.setIcon(icon)
            widget.setIconSize(QtCore.QSize(size, size))
        elif isinstance(widget, QtWidgets.QLabel):
            widget.setPixmap(icon.pixmap(size, size))
