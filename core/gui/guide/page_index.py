# core/gui/guide/page_index.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The topic page index: a right-hand column that scrolls to each section."""
from __future__ import annotations

from dataclasses import dataclass

from .widgets import layout_button_class

INDEX_WIDTH = 190
HIDE_INDEX_AT_OR_BELOW = 640


@dataclass(frozen=True)
class IndexEntry:
    button: object
    label: object
    target: object  # section widget inside the scrolled page; None means the top


def build_page_index(QtCore, QtWidgets, parent, *, label):
    frame = QtWidgets.QFrame(parent)
    frame.setObjectName("guideIndex")
    frame.setFixedWidth(INDEX_WIDTH)
    frame.setAccessibleName(label)
    layout = QtWidgets.QVBoxLayout(frame)
    layout.setContentsMargins(12, 4, 0, 0)
    layout.setSpacing(2)
    layout.addStretch(1)
    return frame


def fill_page_index(QtCore, QtWidgets, frame, scroll, sections):
    """Rebuild the index buttons for ``sections``; return their entries."""
    layout = frame.layout()
    while layout.count() > 1:
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
    entries = []
    for label, target in sections:
        button = layout_button_class(QtCore, QtWidgets)(frame)
        button.setObjectName("guideIndexItem")
        button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(label)
        button.setCheckable(True)
        text = QtWidgets.QLabel(label, button)
        text.setObjectName("guideIndexText")
        text.setWordWrap(True)
        text.setProperty("guideCurrent", False)
        text.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row = QtWidgets.QHBoxLayout(button)
        row.setContentsMargins(0, 3, 0, 3)
        row.addWidget(text)
        entry = IndexEntry(button, text, target)
        button.clicked.connect(
            lambda _checked=False, item=entry: scroll_to_section(QtCore, scroll, item)
        )
        layout.insertWidget(layout.count() - 1, button)
        entries.append(entry)
    return entries


def scroll_to_section(QtCore, scroll, entry):
    content = scroll.widget()
    top = 0 if entry.target is None else max(
        0, entry.target.mapTo(content, QtCore.QPoint(0, 0)).y() - 8
    )
    scroll.verticalScrollBar().setValue(top)


def highlight_current_section(QtCore, scroll, entries):
    """Mark the last section whose top has scrolled to (or past) the viewport top."""
    if not entries:
        return
    content = scroll.widget()
    bar = scroll.verticalScrollBar()
    tops = [0 if entry.target is None
            else entry.target.mapTo(content, QtCore.QPoint(0, 0)).y()
            for entry in entries]
    current = entries[0]
    if len(entries) < 2 or tops[1] > 0:  # otherwise the page is not laid out yet
        position = bar.value() + 12
        for entry, top in zip(entries, tops):
            if top <= position:
                current = entry
        if bar.maximum() and bar.value() >= bar.maximum():
            current = entries[-1]
    for entry in entries:
        active = entry is current
        entry.button.setChecked(active)
        label = entry.label
        if label.property("guideCurrent") != active:
            label.setProperty("guideCurrent", active)
            label.style().unpolish(label)
            label.style().polish(label)
