# core/gui/presentation/source_columns.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Keep the source title column readable in the completed-analysis table.

The title minimum itself is enforced by the table resize helper (see
``source_label_column_minimums``); this module only gives the title room in a
narrow table by hiding the secondary text-tier column."""
from __future__ import annotations

TITLE_COLUMN = 1
TEXT_COLUMN = 4


def _text_column_belongs(table) -> bool:
    """Whether the phase logic wants the text column visible (not compact-hidden)."""
    return not table.isColumnHidden(7) or table.isColumnHidden(6)


def fit_source_columns(window) -> None:
    """Hide the text-tier column in the compact (narrow page) layout; restore it when wide again."""
    import shiboken6

    table = window.source_table
    # A deferred refit can outlive the window: the table is already destroyed.
    if not shiboken6.isValid(table):
        return
    viewport = table.viewport().width()
    if not table.isVisible() or viewport <= 0 or table.isColumnHidden(TITLE_COLUMN):
        return
    compact = bool(getattr(window, "_atlas_source_detail_compact", False))
    hidden_by_fit = bool(getattr(window, "_atlas_text_column_compact_hidden", False))
    if compact and not table.isColumnHidden(TEXT_COLUMN):
        table.setColumnHidden(TEXT_COLUMN, True)
        window._atlas_text_column_compact_hidden = True
    elif not compact and hidden_by_fit:
        window._atlas_text_column_compact_hidden = False
        if _text_column_belongs(table):
            table.setColumnHidden(TEXT_COLUMN, False)
    _trim_trailing_overflow(table)


def _trim_trailing_overflow(table) -> None:
    """Shrink the trailing column so the table never scrolls sideways."""
    header = table.horizontalHeader()
    overflow = header.length() - table.viewport().width()
    last = next((
        header.logicalIndex(visual) for visual in range(header.count() - 1, -1, -1)
        if not table.isColumnHidden(header.logicalIndex(visual))
    ), None)
    if overflow <= 0 or last is None or last == TITLE_COLUMN:
        return
    minimum = header.minimumSectionSize()
    table.setColumnWidth(last, max(minimum, table.columnWidth(last) - overflow))


def install_source_column_fit(window, QtCore) -> None:
    """Refit after the table is shown or resized, once its own layout settled."""

    class _Refit(QtCore.QObject):
        def __init__(self):
            super().__init__(window.source_table)
            self._queued = False

        def eventFilter(self, watched, event):
            if event.type() in (QtCore.QEvent.Type.Show, QtCore.QEvent.Type.Resize):
                self._queue()
            return False

        def _queue(self):
            if not self._queued:
                self._queued = True
                QtCore.QTimer.singleShot(0, self._run)

        def _run(self):
            self._queued = False
            fit_source_columns(window)

    refit = _Refit()
    window.source_table.installEventFilter(refit)
    window.source_table.viewport().installEventFilter(refit)
