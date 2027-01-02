# core/gui/guide/topic_tiles.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Start-page topic tiles, their groups and the secondary "Also:" link row."""
from __future__ import annotations

from dataclasses import dataclass

from .content import TOPIC_ICONS
from .icons import mark_icon
from .widgets import layout_button_class


@dataclass(frozen=True)
class TileGroup:
    grid: object
    tiles: list


def build_topic_tile(QtCore, QtWidgets, parent, topic, *, title, description, open_page):
    """A tile: muted icon, title and one-line description opening ``topic``."""
    tile = layout_button_class(QtCore, QtWidgets)(parent)
    policy = tile.sizePolicy()
    policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
    policy.setVerticalPolicy(QtWidgets.QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    tile.setSizePolicy(policy)
    tile.setObjectName("guideTopicTile")
    tile.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    tile.setToolTip(topic["title"])
    tile.setAccessibleName(title)
    tile.setAccessibleDescription(description)
    tile.setProperty("guideTopicId", topic["id"])
    tile.clicked.connect(lambda _checked=False, topic_id=topic["id"]: open_page(topic_id))

    layout = QtWidgets.QGridLayout(tile)
    layout.setContentsMargins(12, 9, 12, 9)
    layout.setHorizontalSpacing(9)
    layout.setVerticalSpacing(1)
    icon = QtWidgets.QLabel(tile)
    icon.setFixedSize(16, 16)
    icon.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    mark_icon(icon, TOPIC_ICONS.get(topic["id"], "file"), "muted", 16)
    title_label = QtWidgets.QLabel(title, tile)
    title_label.setObjectName("guideTileTitle")
    title_label.setWordWrap(True)
    title_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    body = QtWidgets.QLabel(description, tile)
    body.setObjectName("guideTileBody")
    body.setWordWrap(True)
    body.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    layout.addWidget(icon, 0, 0, QtCore.Qt.AlignmentFlag.AlignTop)
    layout.addWidget(title_label, 0, 1)
    layout.addWidget(body, 1, 1)
    layout.setColumnStretch(1, 1)
    return tile


def set_tile_inline(QtWidgets, tile, inline):
    """Narrow windows put the description beside the title instead of below it."""
    layout = tile.layout()
    title = tile.findChild(QtWidgets.QLabel, "guideTileTitle")
    body = tile.findChild(QtWidgets.QLabel, "guideTileBody")
    for widget in (title, body):
        layout.removeWidget(widget)
    if inline:
        layout.addWidget(title, 0, 1)
        layout.addWidget(body, 0, 2)
        layout.setColumnStretch(1, 0)
        layout.setColumnStretch(2, 1)
    else:
        layout.addWidget(title, 0, 1)
        layout.addWidget(body, 1, 1)
        layout.setColumnStretch(1, 1)
        layout.setColumnStretch(2, 0)
    layout.invalidate()


def build_also_row(QtCore, QtWidgets, parent, *, label, links, open_page):
    """"Also: A · B · C" - flat link buttons for the topics without a tile."""
    row = QtWidgets.QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    lead = QtWidgets.QLabel(label, parent)
    lead.setObjectName("guideInlineNote")
    row.addWidget(lead)
    buttons = []
    for index, (topic_id, title) in enumerate(links):
        if index:
            dot = QtWidgets.QLabel("·", parent)
            dot.setObjectName("guideInlineNote")
            row.addWidget(dot)
        button = QtWidgets.QPushButton(title, parent)
        button.setObjectName("guideAlsoLink")
        button.setFlat(True)
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(title)
        button.setProperty("guideTopicId", topic_id)
        button.clicked.connect(lambda _checked=False, target=topic_id: open_page(target))
        row.addWidget(button)
        buttons.append(button)
    row.addStretch(1)
    return row, buttons
