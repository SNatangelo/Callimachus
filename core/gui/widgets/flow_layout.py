# core/gui/widgets/flow_layout.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Wrapping layout that flows child widgets onto new lines as needed.

Qt is never imported at import time: the Qt modules are passed to
:func:`build_flow_layout`, which builds the classes once per process.
"""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def build_flow_layout(QtCore, QtWidgets):
    class FlowLayout(QtWidgets.QLayout):
        """Wrapping layout: items flow left to right and wrap, never clip."""

        def __init__(self, parent=None, *, spacing: int = 6, right_align_last=False):
            super().__init__(parent)
            self._items = []
            self._flow_spacing = spacing
            self._right_align_last = right_align_last
            self.setContentsMargins(0, 0, 0, 0)

        def addItem(self, item):  # noqa: N802 - Qt API name
            self._items.append(item)
            self.invalidate()

        def count(self):
            return len(self._items)

        def itemAt(self, index):  # noqa: N802 - Qt API name
            return self._items[index] if 0 <= index < len(self._items) else None

        def takeAt(self, index):  # noqa: N802 - Qt API name
            if 0 <= index < len(self._items):
                self.invalidate()
                return self._items.pop(index)
            return None

        def hasHeightForWidth(self):  # noqa: N802 - Qt API name
            return True

        def heightForWidth(self, width):  # noqa: N802 - Qt API name
            return self._arrange(QtCore.QRect(0, 0, width, 0), apply=False)

        def setGeometry(self, rect):  # noqa: N802 - Qt API name
            super().setGeometry(rect)
            self._arrange(rect, apply=True)

        def sizeHint(self):  # noqa: N802 - Qt API name
            return self.minimumSize()

        def minimumSize(self):  # noqa: N802 - Qt API name
            width = height = 0
            for item in self._items:
                hint = item.sizeHint()
                width = max(width, min(hint.width(), 1))
                height = max(height, hint.height())
            margins = self.contentsMargins()
            return QtCore.QSize(
                width + margins.left() + margins.right(),
                height + margins.top() + margins.bottom(),
            )

        def _arrange(self, rect, *, apply: bool) -> int:
            margins = self.contentsMargins()
            area = rect.adjusted(
                margins.left(), margins.top(), -margins.right(), -margins.bottom()
            )
            gap = self._flow_spacing
            lines: list[list] = [[]]
            line_width = 0
            for item in self._items:
                if item.isEmpty():
                    continue
                width = min(item.sizeHint().width(), max(1, area.width()))
                needed = width if not lines[-1] else line_width + gap + width
                if lines[-1] and needed > area.width():
                    lines.append([])
                    needed = width
                lines[-1].append((item, width))
                line_width = needed
            y = area.y()
            for line_index, line in enumerate(lines):
                line_height = max(
                    (item.sizeHint().height() for item, _w in line), default=0
                )
                x = area.x()
                for position, (item, width) in enumerate(line):
                    if (
                        self._right_align_last
                        and line_index == len(lines) - 1
                        and position == len(line) - 1
                    ):
                        x = max(x, area.right() + 1 - width)
                    if apply:
                        item.setGeometry(
                            QtCore.QRect(x, y, width, line_height)
                        )
                    x += width + gap
                y += line_height + (gap if line_index < len(lines) - 1 else 0)
            return y - rect.y() + margins.bottom()

    return FlowLayout
