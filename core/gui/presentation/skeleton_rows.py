# core/gui/presentation/skeleton_rows.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Outline rows appended at the bottom of a list while its next batch loads.

Three blank rows extend the table below the existing ones, so nothing above
them moves and the scroll position is untouched; a transparent overlay paints
the row-shaped outline over those rows under one synchronised sheen.  The rows
are removed again when the batch arrives (the page render normally replaces
them) or the load is cancelled.  Nothing is cached: the overlay lives only for
the duration of one load.
"""
from __future__ import annotations

from functools import lru_cache

from .skeleton_sheen import skeleton_classes

ROW_COUNT = 3
_FRACTIONS = (0.85, 0.7, 0.78)

# row kind -> (table attribute, stack attribute, {column: shape})
_LISTS = {
    "history": ("history_table", "history_stack",
                {0: "box", 1: "title", 2: "bar", 3: "chip", 4: "bar", 5: "short"}),
    "cache": ("cache_table", "cache_stack",
              {0: "box", 1: "title2", 2: "chip", 3: "short"}),
    "source": ("source_table", "source_stack",
               {0: "short", 1: "title", 2: "chip", 3: "chip", 4: "chip", 5: "bar", 7: "chip"}),
}
LOAD_KIND_ROWS = {
    "history_page": "history",
    "cache_page": "cache",
    "source_page": "source",
    "source_query": "source",
}


@lru_cache(maxsize=None)
def _overlay_class(QtCore, QtGui, QtWidgets):
    Sheen, _page = skeleton_classes(QtCore, QtGui, QtWidgets)

    class LoadMoreRows(QtWidgets.QWidget):
        def __init__(self, table, dark_getter, columns, base):
            super().__init__(table)
            self.setObjectName("loadMoreSkeletonRows")
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self._table = table
            self._columns = columns
            self.base = base
            self.sheen = Sheen(self, dark_getter, self.update)
            table.installEventFilter(self)
            table.verticalScrollBar().valueChanged.connect(self.update)
            table.horizontalScrollBar().valueChanged.connect(self.update)
            table.horizontalHeader().sectionResized.connect(self._section_resized)
            self.place()
            self.show()
            self.raise_()
            self.sheen.start()

        def _section_resized(self, *_sizes):
            # Connected as a method: a lambda would keep each finished outline.
            self.update()

        def place(self):
            self.setGeometry(self._table.viewport().geometry())
            self.update()

        def eventFilter(self, watched, event):
            if watched is self._table and event.type() == QtCore.QEvent.Type.Resize:
                QtCore.QTimer.singleShot(0, self._place_if_alive)
            return False

        def _place_if_alive(self):
            try:
                self.place()
            except RuntimeError:
                pass

        def hideEvent(self, event):
            self.sheen.stop()
            super().hideEvent(event)

        def paintEvent(self, _event):
            table, painter = self._table, QtGui.QPainter(self)
            span = self.width()
            for index in range(ROW_COUNT):
                row = self.base + index
                if row >= table.rowCount():
                    break
                top, height = table.rowViewportPosition(row), table.rowHeight(row)
                if top + height < 0 or top > self.height():
                    continue
                fraction = _FRACTIONS[index % len(_FRACTIONS)]
                for column, kind in self._columns.items():
                    if column >= table.columnCount() or table.isColumnHidden(column):
                        continue
                    left, width = table.columnViewportPosition(column), table.columnWidth(column)
                    for rect, radius in _shapes(kind, left, top, width, height, fraction):
                        self.sheen.paint(painter, rect, 0.0, span, radius)

    def _shapes(kind, left, top, width, height, fraction):
        rect = QtCore.QRectF
        pad, mid = 10.0, top + height / 2.0
        inner = max(8.0, width - 2 * pad)
        if kind == "box":
            return [(rect(left + (width - 14) / 2.0, mid - 7, 14, 14), 3.0)]
        if kind == "chip":
            return [(rect(left + pad, mid - 8, min(70.0, inner), 16), -1.0)]
        if kind == "title2":
            return [(rect(left + pad, mid - 13, inner * fraction, 11), 4.0),
                    (rect(left + pad, mid + 4, inner * fraction * 0.5, 8), 4.0)]
        fractions = {"title": fraction, "bar": 0.6, "short": 0.4}
        return [(rect(left + pad, mid - 5, inner * fractions[kind], 10), 4.0)]

    return LoadMoreRows


def show_load_more_rows(window, row_kind: str) -> None:
    """Append the outline rows below a list that already shows rows."""
    table_attr, stack_attr, columns = _LISTS[row_kind]
    table, stack = getattr(window, table_attr, None), getattr(window, stack_attr, None)
    if (
        table is None or stack is None or stack.currentIndex() != 0
        or table.rowCount() == 0 or getattr(table, "_atlas_load_more_rows", None) is not None
    ):
        return
    from PySide6 import QtCore, QtGui, QtWidgets

    base = table.rowCount()
    table.blockSignals(True)
    try:
        table.setRowCount(base + ROW_COUNT)
        for row in range(base, base + ROW_COUNT):
            for column in range(table.columnCount()):
                item = QtWidgets.QTableWidgetItem("")
                item.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
                table.setItem(row, column, item)
    finally:
        table.blockSignals(False)
    overlay_class = _overlay_class(QtCore, QtGui, QtWidgets)
    table._atlas_load_more_rows = overlay_class(table, lambda: window._dark, columns, base)


def release_load_more_rows(window, load_kind: str) -> None:
    """Drop the outline for a finished or cancelled batch (no-op when none is shown)."""
    row_kind = LOAD_KIND_ROWS.get(load_kind)
    table = getattr(window, _LISTS[row_kind][0], None) if row_kind else None
    overlay = getattr(table, "_atlas_load_more_rows", None)
    if overlay is None:
        return
    table._atlas_load_more_rows = None
    base = overlay.base
    overlay.hide()
    overlay.deleteLater()
    from PySide6 import QtCore

    def remove_leftovers():
        # A successful batch is rendered over these rows; remove them only when
        # nothing replaced them (error, cancellation or a stale response).
        try:
            if table.rowCount() != base + ROW_COUNT:
                return
            item = table.item(base, 0)
            if item is None or item.flags() != QtCore.Qt.ItemFlag.NoItemFlags:
                return
            bar = table.verticalScrollBar()
            table.blockSignals(True)
            bar.blockSignals(True)
            try:
                table.setRowCount(base)
            finally:
                bar.blockSignals(False)
                table.blockSignals(False)
        except RuntimeError:
            pass

    QtCore.QTimer.singleShot(0, remove_leftovers)
