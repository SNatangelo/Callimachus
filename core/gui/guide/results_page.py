# core/gui/guide/results_page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Search results shown in the Guide content area."""
from __future__ import annotations

from .scroll import PAGE_MARGINS, set_scroll_content
from .topic_list import build_topic_row


def render_results(QtCore, QtWidgets, scroll, matches, *, labels, open_page):
    """Replace ``scroll``'s page with the matching topics; return their rows."""
    page = QtWidgets.QWidget(scroll)
    layout = set_scroll_content(QtWidgets, scroll, page, PAGE_MARGINS)
    status = QtWidgets.QLabel(labels["search_results"].format(count=len(matches)), page)
    status.setObjectName("guideSectionTitle")
    status.setWordWrap(True)
    layout.addWidget(status)
    rows = []
    if not matches:
        empty = QtWidgets.QLabel(labels["no_results"], page)
        empty.setObjectName("guideMuted")
        empty.setWordWrap(True)
        layout.addWidget(empty)
    for topic in matches:
        row = build_topic_row(QtCore, QtWidgets, page, topic, title=topic["title"],
                              open_page=open_page)
        layout.addWidget(row)
        rows.append(row)
    layout.addStretch(1)
    return rows
