# core/gui/reviews/parse_embed.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Embed the citation review in the Analysis page: heading, file name, phase rail.

The heading is the responsive header shared with Guided fetch: the phase rail
sits beside the title when it fits and on its own full-width row otherwise.
"""
from __future__ import annotations

from core.gui.guided.header_layout import build_header_layout_controller


def embed_parse_review_frame(window, review, text, QtCore, QtWidgets, file_name):
    page = window.pages.widget(0)
    review.setParent(page)
    review.setWindowFlags(QtCore.Qt.WindowType.Widget)
    review._atlas_embedded = True
    review.setMinimumSize(0, 0)
    layout = review.layout()
    layout.setContentsMargins(30, 26, 30, 0)
    heading = QtWidgets.QWidget(review)
    row = QtWidgets.QHBoxLayout(heading)
    row.setContentsMargins(0, 0, 0, 0)
    title = QtWidgets.QLabel(text["atlas_parse_title"], heading)
    title.setObjectName("reviewPageTitle")
    row.addWidget(title, 1)
    review._atlas_heading_row = row
    layout.insertWidget(0, heading)
    manuscript = QtWidgets.QLabel(file_name, review)
    manuscript.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    manuscript.setObjectName("pageSubtitle")
    layout.insertWidget(1, manuscript)
    # Hidden while a task detail is open on the narrow page (see _update_view_chrome).
    review._atlas_subtitle = manuscript
    review._header_flow = build_header_layout_controller(QtCore, QtWidgets)(
        layout, heading, title, window._atlas_steps, None, manuscript,
    )
    page.layout().addWidget(review, 1)
