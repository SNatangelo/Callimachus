# core/gui/guide/scroll.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Scrollable, margin-aware page containers and grid helpers shared by the Guide pages."""
from __future__ import annotations

PAGE_MARGINS = (30, 14, 30, 30)


def new_scroll_area(QtCore, QtWidgets, parent):
    scroll = QtWidgets.QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                         QtWidgets.QSizePolicy.Policy.Expanding)
    scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setMinimumWidth(0)
    return scroll


def set_scroll_content(QtWidgets, scroll, content, margins=PAGE_MARGINS):
    content.setObjectName("guidePageContent")
    content.setMinimumWidth(0)
    content.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                          QtWidgets.QSizePolicy.Policy.Preferred)
    layout = QtWidgets.QVBoxLayout(content)
    layout.setContentsMargins(*margins)
    layout.setSpacing(14)
    layout._guide_wide_margins = tuple(margins)
    scroll.setWidget(content)
    return layout


def reposition_grid(grid, widgets, columns):
    """Re-flow ``widgets`` into ``columns`` equal-stretch columns."""
    previous_columns = grid.columnCount()
    while grid.count():
        grid.takeAt(0)
    for index, widget in enumerate(widgets):
        grid.addWidget(widget, index // columns, index % columns)
    for column in range(max(previous_columns, columns)):
        grid.setColumnStretch(column, 1 if column < columns else 0)
