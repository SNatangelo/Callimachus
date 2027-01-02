# core/gui/guide/header.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Guide header: title or back/crumb/title, Privacy and AI links, and search."""
from __future__ import annotations

from dataclasses import dataclass

from .icons import mark_icon

MIN_TITLE_WIDTH = 120
MIN_NESTED_TITLE_WIDTH = 300
SEARCH_WIDTH = 210


@dataclass(frozen=True)
class GuideHeader:
    widget: object
    grid: object
    title_block: object
    back_button: object
    crumb: object
    title: object
    privacy_button: object
    report_button: object
    search: object
    search_action: object


def _link_button(QtCore, QtWidgets, parent, text, icon_key, tooltip=None):
    button = QtWidgets.QPushButton(text, parent)
    button.setObjectName("guideHeaderLink")
    button.setFlat(True)
    button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    mark_icon(button, icon_key, "accent", 16)
    if tooltip:
        button.setToolTip(tooltip)
    return button


def build_header(QtCore, QtGui, QtWidgets, host, *, labels, on_back, on_privacy, on_report):
    widget = QtWidgets.QWidget(host)
    widget.setObjectName("guideHeader")
    grid = QtWidgets.QGridLayout(widget)
    grid.setContentsMargins(30, 26, 30, 6)
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(10)

    title_block = QtWidgets.QWidget(widget)
    title_block.setObjectName("guideHeaderTitleBlock")
    title_column = QtWidgets.QVBoxLayout(title_block)
    title_column.setContentsMargins(0, 0, 0, 0)
    title_column.setSpacing(4)
    back = QtWidgets.QPushButton(labels["back"], title_block)
    back.setObjectName("guideBackButton")
    back.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    back.setToolTip(labels["back"])
    back.setAccessibleName(labels["back"])
    mark_icon(back, "arrow-left", "accent", 16)
    back.clicked.connect(on_back)
    back.hide()
    crumb = QtWidgets.QLabel(labels["guide"] + " ›", title_block)
    crumb.setObjectName("guideCrumb")
    crumb.hide()
    title = QtWidgets.QLabel(labels["guide"], title_block)
    title.setObjectName("guideHeaderTitle")
    title.setWordWrap(True)
    title.setMinimumWidth(0)
    title_column.addWidget(back, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
    title_column.addWidget(crumb)
    title_column.addWidget(title)

    privacy = _link_button(QtCore, QtWidgets, widget, labels["privacy_link"], "shield-lock")
    report = _link_button(QtCore, QtWidgets, widget, labels["report_link"], "flag",
                          labels["report_tip"])
    privacy.clicked.connect(on_privacy)
    report.clicked.connect(on_report)

    search = QtWidgets.QLineEdit(widget)
    search.setObjectName("guideSearch")
    search.setPlaceholderText(labels["search"])
    search.setClearButtonEnabled(True)
    search.setAccessibleName(labels["search"])
    search.setToolTip(labels["search_local"])
    search.setMinimumWidth(0)
    from ..presentation.icons import icon as atlas_icon
    search_action = search.addAction(
        atlas_icon(QtCore, QtGui, "search", color="#66769c", size=16),
        QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
    )
    header = GuideHeader(widget, grid, title_block, back, crumb, title, privacy, report, search,
                         search_action)
    grid.setColumnStretch(0, 1)
    place_header_controls(header, tier=2)
    return header


def header_tier(header, width):
    """2: one row; 1: search on its own row; 0: title, actions and search on three rows."""
    margins = header.grid.contentsMargins()
    available = width - margins.left() - margins.right()
    gap = header.grid.horizontalSpacing()
    actions = (header.privacy_button.sizeHint().width()
               + header.report_button.sizeHint().width() + gap)
    nested = not header.back_button.isHidden()
    title = MIN_NESTED_TITLE_WIDTH if nested else MIN_TITLE_WIDTH
    if title + gap + actions + gap + SEARCH_WIDTH <= available:
        return 2
    return 1 if title + gap + actions <= available else 0


def place_header_controls(header, *, tier):
    """Re-grid the header controls for ``tier`` (see ``header_tier``)."""
    grid = header.grid
    controls = (header.title_block, header.privacy_button, header.report_button,
                header.search)
    for control in controls:
        grid.removeWidget(control)
    title_block, privacy, report, search = controls
    if tier == 0:
        grid.addWidget(title_block, 0, 0, 1, 3)
        grid.addWidget(privacy, 1, 0)
        grid.addWidget(report, 1, 1)
        grid.addWidget(search, 2, 0, 1, 3)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(2, 1)
    else:
        grid.addWidget(title_block, 0, 0)
        grid.addWidget(privacy, 0, 1)
        grid.addWidget(report, 0, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(2, 0)
        if tier == 1:
            grid.addWidget(search, 1, 0, 1, 3)
        else:
            grid.addWidget(search, 0, 3)
    if tier == 2:
        search.setFixedWidth(SEARCH_WIDTH)
    else:
        search.setMinimumWidth(0)
        search.setMaximumWidth(16777215)


def set_header_title(header, title, *, nested):
    """Plain «Guida» title, or a back button, «Guida ›» crumb and the given title."""
    header.title.setText(title)
    header.back_button.setVisible(nested)
    header.crumb.setVisible(nested)
