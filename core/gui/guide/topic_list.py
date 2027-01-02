# core/gui/guide/topic_list.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""One clickable row per guide topic: icon and title."""
from __future__ import annotations

from .content import TOPIC_ICONS
from .icons import mark_icon
from .widgets import layout_button_class


def build_topic_row(QtCore, QtWidgets, parent, topic, *, title, open_page):
    row = layout_button_class(QtCore, QtWidgets)(parent)
    policy = row.sizePolicy()
    policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
    policy.setVerticalPolicy(QtWidgets.QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    row.setSizePolicy(policy)
    row.setObjectName("guideTopicRow")
    row.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    row.setToolTip(topic["title"])
    row.setAccessibleName(title)
    row.setProperty("guideTopicId", topic["id"])
    row.clicked.connect(lambda _checked=False, topic_id=topic["id"]: open_page(topic_id))

    layout = QtWidgets.QHBoxLayout(row)
    layout.setContentsMargins(2, 7, 2, 7)
    layout.setSpacing(8)
    icon = QtWidgets.QLabel(row)
    icon.setFixedSize(16, 16)
    icon.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    mark_icon(icon, TOPIC_ICONS.get(topic["id"], "file"), "muted", 16)
    layout.addWidget(icon, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
    title_label = QtWidgets.QLabel(title, row)
    title_label.setObjectName("guideTopicTitle")
    title_label.setWordWrap(True)
    title_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    layout.addWidget(title_label, 1, QtCore.Qt.AlignmentFlag.AlignVCenter)
    return row
