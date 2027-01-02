# core/gui/presentation/skeleton_outlines.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-page loading outlines: known text is real, only unknown values are shapes."""
from __future__ import annotations

from .skeleton_sheen import skeleton_classes

PILL = -1.0


class _Outline:
    """Small drawing vocabulary shared by every page outline."""

    def __init__(self, page, window, text, QtCore, QtGui, QtWidgets):
        self.page = page
        self.window = window
        self.text = text
        self.QtCore, self.QtGui, self.QtWidgets = QtCore, QtGui, QtWidgets

    def t(self, key, default):
        return self.text.get(key, default)

    def header(self, table_attr, column, key, default):
        """Prefer the live table header (it may be localised later) over the key."""
        table = getattr(self.window, table_attr, None)
        item = table.horizontalHeaderItem(column) if table is not None else None
        if item is not None and item.text():
            return item.text()
        return self.t(key, default)

    def row(self, layout, spacing=8):
        row = self.QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(spacing)
        layout.addLayout(row)
        return row

    def cell(self, row, stretch=1):
        cell = self.QtWidgets.QHBoxLayout()
        cell.setContentsMargins(0, 0, 0, 0)
        cell.setSpacing(6)
        row.addLayout(cell, stretch)
        return cell

    def fixed_cell(self, row, width):
        """A cell of constant width, so header labels and rows stay aligned."""
        wrapper = self.QtWidgets.QWidget(self.page._content)
        wrapper.setFixedWidth(width)
        cell = self.QtWidgets.QHBoxLayout(wrapper)
        cell.setContentsMargins(0, 0, 0, 0)
        cell.setSpacing(6)
        row.addWidget(wrapper)
        return cell

    def shape(self, layout, width=None, height=10, radius=4.0, stretch=0):
        shape = self.page.new_shape(self.page._content, radius)
        shape.setFixedHeight(height)
        if width is not None:
            shape.setFixedWidth(width)
        layout.addWidget(shape, stretch)
        return shape

    def bar(self, cell, fraction=1.0, height=10):
        """A bar filling ``fraction`` of the cell; the rest stays empty."""
        self.shape(cell, height=height, stretch=max(1, round(fraction * 100)))
        if fraction < 1.0:
            cell.addStretch(max(1, round((1.0 - fraction) * 100)))

    def chip(self, cell, width=70, height=16):
        self.shape(cell, width=width, height=height, radius=PILL)
        cell.addStretch(1)

    def label(self, layout, value, width=None, stretch=0):
        label = self.QtWidgets.QLabel(value, self.page._content)
        label.setObjectName("loadingSkeletonLabel")
        palette = label.palette()
        palette.setColor(
            self.QtGui.QPalette.ColorRole.WindowText,
            self.QtGui.QColor("#9faec4" if self.window._dark else "#61728b"),
        )
        label.setPalette(palette)
        label.setTextFormat(self.QtCore.Qt.TextFormat.PlainText)
        if width is not None:
            label.setFixedWidth(width)
        layout.addWidget(label, stretch)
        return label

    def hairline(self, layout):
        line = self.QtWidgets.QFrame(self.page._content)
        line.setObjectName("loadingSkeletonHairline")
        line.setFrameShape(self.QtWidgets.QFrame.Shape.HLine)
        line.setFrameShadow(self.QtWidgets.QFrame.Shadow.Plain)
        layout.addWidget(line)

    def box(self, layout):
        box = self.QtWidgets.QFrame(self.page._content)
        box.setObjectName("loadingSkeletonBox")
        box.setFrameShape(self.QtWidgets.QFrame.Shape.StyledPanel)
        inner = self.QtWidgets.QVBoxLayout(box)
        inner.setContentsMargins(9, 9, 9, 9)
        inner.setSpacing(7)
        layout.addWidget(box)
        return inner

    def pills(self, layout, count, width, height, gap=8):
        row = self.row(layout, gap)
        for _ in range(count):
            self.shape(row, width=width, height=height, radius=PILL if height < 20 else 6.0)
        row.addStretch(1)


_FRACTIONS = (1.0, 0.8, 0.9, 0.7, 0.85, 0.75)
_CHECK = 32


def _table_rows(o, layout, weights, header, shapes, rows=6):
    """Header labels, a hairline and ``rows`` placeholder rows over shared columns."""
    head = o.row(layout)
    o.fixed_cell(head, _CHECK)
    for (_name, weight), label in zip(weights, header):
        cell = o.cell(head, weight)
        o.label(cell, label)
        cell.addStretch(1)
    o.hairline(layout)
    for index in range(rows):
        row = o.row(layout)
        box_cell = o.fixed_cell(row, _CHECK)
        o.shape(box_cell, width=14, height=14, radius=3.0)
        box_cell.addStretch(1)
        for (_name, weight), kind in zip(weights, shapes):
            cell = o.cell(row, weight)
            if kind == "title":
                o.bar(cell, _FRACTIONS[index % len(_FRACTIONS)])
            elif kind == "chip":
                o.chip(cell)
            elif kind == "short":
                o.bar(cell, 0.5)
            else:
                o.bar(cell, 0.7)
        row.setContentsMargins(0, 4, 0, 4)


def history(o, layout):
    weights = (("paper", 4), ("verdict", 3), ("outcome", 2), ("coverage", 3), ("complete", 2))
    header = (
        o.header("history_table", 1, "history_paper", "Paper"),
        o.header("history_table", 2, "history_verdict", "Verdict"),
        o.header("history_table", 3, "history_outcome", "Outcome"),
        o.header("history_table", 4, "history_coverage", "Coverage"),
        o.header("history_table", 5, "history_complete", "Completed"),
    )
    _table_rows(o, layout, weights, header, ("title", "bar", "chip", "bar", "short"))


def library(o, layout):
    for index in range(4):
        inner = o.box(layout)
        top = o.row(inner)
        o.shape(top, width=16, height=16, radius=4.0)
        o.bar(o.cell(top, 1), _FRACTIONS[index % len(_FRACTIONS)], height=16)
        meta = o.row(inner)
        o.bar(o.cell(meta, 3), 0.6)
        o.shape(meta, width=60, height=16, radius=PILL)
        if index % 2 == 0:
            o.shape(meta, width=80, height=16, radius=PILL)
        meta.addStretch(2)


def sources(o, layout):
    o.pills(layout, 4, 60, 22)
    head = o.row(layout)
    o.label(o.fixed_cell(head, 52), o.header("source_table", 0, "source_number", "#"))
    o.label(head, o.header("source_table", 1, "source", "Source"), stretch=1)
    o.label(o.fixed_cell(head, 70), o.header("source_table", 4, "text_availability", "Text"))
    o.label(o.fixed_cell(head, 70), o.header("source_table", 7, "result", "Result"))
    o.hairline(layout)
    for index in range(6):
        row = o.row(layout)
        o.shape(o.fixed_cell(row, 52), width=14, height=10)
        o.bar(o.cell(row, 1), _FRACTIONS[index % len(_FRACTIONS)])
        o.chip(o.fixed_cell(row, 70))
        o.chip(o.fixed_cell(row, 70))


def source_detail(o, layout):
    o.shape(layout, height=16, stretch=0).setMaximumWidth(420)
    chip_row = o.row(layout)
    o.shape(chip_row, width=90, height=16, radius=PILL)
    chip_row.addStretch(1)
    o.hairline(layout)
    for key, default, fraction in (
        ("summary_authors", "Authors", 1.0),
        ("summary_publication", "Journal", 0.7),
        ("summary_year", "Year", 0.12),
        ("summary_identifier", "Identifier", 0.8),
        ("text_availability", "Text", 0.2),
    ):
        row = o.row(layout)
        o.label(row, o.t(key, default).rstrip(": "), width=110)
        cell = o.cell(row, 1)
        if key == "text_availability":
            o.chip(cell, 80)
        else:
            o.bar(cell, fraction)


def settings(o, layout):
    o.pills(layout, 4, 60, 14, gap=14)
    o.hairline(layout)
    for index, width in enumerate((110, 90, 130, 100)):
        row = o.row(layout)
        o.shape(row, width=16, height=16, radius=4.0)
        o.shape(row, width=width, height=10)
        row.addStretch(1)
        if index == 2:
            o.shape(row, width=28, height=16, radius=PILL)
        else:
            o.shape(row, width=120, height=22, radius=6.0)


def guide(o, layout):
    cards = o.row(layout)
    for _ in range(3):
        o.shape(cards, height=46, radius=8.0, stretch=1)
    for left, right in ((50, 40), (40, 45)):
        row = o.row(layout)
        o.shape(row, width=16, height=16, radius=4.0)
        o.shape(row, height=10, stretch=left)
        row.addStretch(100 - left)
        o.shape(row, width=16, height=16, radius=4.0)
        o.shape(row, height=10, stretch=right)
        row.addStretch(100 - right)


def console(o, layout):
    inner = o.box(layout)
    prefix = getattr(o.window, "_commands_displayed_prefix", "callimachus")
    o.label(inner, f"$ {prefix}")
    for percent in (80, 55, 70, 40):
        row = o.row(inner)
        o.shape(row, height=8, stretch=percent)
        row.addStretch(100 - percent)


def generic(o, layout):
    o.shape(layout, height=20).setMaximumWidth(360)
    for index in range(5):
        o.shape(layout, height=14).setMaximumWidth(350 + index * 36)


_OUTLINES = {
    "history": history,
    "library": library,
    "sources": sources,
    "source_detail": source_detail,
    "settings": settings,
    "guide": guide,
    "console": console,
}
KINDS = tuple(_OUTLINES)


def build_skeleton(window, QtCore, QtGui, QtWidgets, parent, kind="generic", *, text):
    """Return the loading placeholder for ``kind``; unknown kinds get a generic outline."""
    _sheen, page_class = skeleton_classes(QtCore, QtGui, QtWidgets)
    draw = _OUTLINES.get(kind, generic)

    def populate(page, content, layout):
        draw(_Outline(page, window, text, QtCore, QtGui, QtWidgets), layout)
        layout.addStretch(1)

    page = page_class(parent, dark_getter=lambda: window._dark, populate=populate, kind=kind)
    window._skeleton_animations.append(page.sheen.animation)
    return page
