# core/gui/guided/header_layout.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Responsive Guided Fetch header: title, phase steps, Open LLM and file name.

Wide: title, steps and Open LLM share one row, with the file name below.
Narrow: title (one size smaller) and Open LLM on top, then the file name, then
the steps on their own full-width row. The decision is measured from the
widgets, never from a pixel constant. The Open LLM button is optional: the
citation review shares this header without it.
"""
from __future__ import annotations

from functools import lru_cache

_CONNECTOR_MINIMUM = 16
_CONNECTOR_COMPACT = 4
_RAIL_SPACING = 6
_RAIL_COMPACT_SPACING = 3
# Index in the page layout: heading, file name, then (narrow only) the steps.
_STEPS_ROW_INDEX = 2


def _restore_rail(steps, QtWidgets):
    import shiboken6

    if not shiboken6.isValid(steps):
        return
    steps.layout().setSpacing(_RAIL_SPACING)
    for connector in steps.findChildren(QtWidgets.QFrame, "phaseConnector"):
        connector.setMinimumWidth(_CONNECTOR_MINIMUM)


@lru_cache(maxsize=None)
def build_header_layout_controller(QtCore, QtWidgets):
    class HeaderLayoutController(QtCore.QObject):
        def __init__(self, page_layout, heading, title, steps, open_llm, manuscript):
            super().__init__(heading)
            self._page_layout = page_layout
            self._heading = heading
            self._heading_layout = heading.layout()
            self._title = title
            self._steps = steps
            self._open_llm = open_llm
            self._manuscript = manuscript
            self._wide = None
            self._compressed = None
            title.setWordWrap(True)
            title.setMinimumWidth(0)
            policy = title.sizePolicy()
            policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Preferred)
            policy.setHeightForWidth(True)
            title.setSizePolicy(policy)
            manuscript.setMinimumWidth(0)
            self._file_name = manuscript.text()
            manuscript.setToolTip(self._file_name)
            manuscript_policy = manuscript.sizePolicy()
            manuscript_policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
            manuscript.setSizePolicy(manuscript_policy)
            heading.installEventFilter(self)
            # The desktop takes the steps back when the guided page closes: give
            # them their normal spacing again. Only the rail is captured.
            heading.destroyed.connect(
                lambda _=None, rail=steps: _restore_rail(rail, QtWidgets)
            )

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API name
            if watched is self._heading and event.type() in {
                QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show,
            }:
                self.reflow()
            return False

        def _set_compressed(self, compressed):
            if compressed == self._compressed:
                return
            self._compressed = compressed
            rail = self._steps.layout()
            rail.setSpacing(_RAIL_COMPACT_SPACING if compressed else _RAIL_SPACING)
            minimum = _CONNECTOR_COMPACT if compressed else _CONNECTOR_MINIMUM
            for connector in self._steps.findChildren(QtWidgets.QFrame, "phaseConnector"):
                connector.setMinimumWidth(minimum)
            rail.invalidate()

        def _set_compact_title(self, compact):
            if self._title.property("compactTitle") == compact:
                return
            self._title.setProperty("compactTitle", compact)
            self._title.style().unpolish(self._title)
            self._title.style().polish(self._title)

        def _place(self, wide):
            if wide == self._wide:
                return
            self._wide = wide
            # Detach explicitly from whichever layout currently holds the steps.
            for layout in (self._heading_layout, self._page_layout):
                if layout.indexOf(self._steps) >= 0:
                    layout.removeWidget(self._steps)
            if wide:
                self._heading_layout.insertWidget(1, self._steps, 2)
            else:
                self._steps.setParent(self._page_layout.parentWidget())
                self._page_layout.insertWidget(_STEPS_ROW_INDEX, self._steps)
            self._steps.show()

        def rehome(self):
            """The desktop took the steps back and gave them to this header again."""
            self._wide = None
            self.reflow()

        def reflow(self):
            available = self._heading.width()
            if available <= 0:
                return
            self._set_compressed(False)
            # Measure at full size so the decision cannot oscillate.
            self._set_compact_title(False)
            spacing = self._heading_layout.spacing()
            title_width = self._title.fontMetrics().horizontalAdvance(self._title.text())
            needed = (
                title_width + self._steps.minimumSizeHint().width()
                + (self._open_llm.sizeHint().width() if self._open_llm else 0)
                + 2 * spacing
            )
            wide = available >= needed
            # The title never wraps when everything fits on one row.
            self._title.setMinimumWidth(title_width if wide else 0)
            self._set_compact_title(not wide)
            self._manuscript.setText(self._manuscript.fontMetrics().elidedText(
                self._file_name, QtCore.Qt.TextElideMode.ElideMiddle, available
            ))
            self._place(wide)
            self._set_compressed(
                not wide and available < self._steps.minimumSizeHint().width()
            )

    return HeaderLayoutController
