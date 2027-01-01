# core/gui/reviews/progress_strip.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Adaptive review progress strip.

One bar summarises the state of every reviewed item.  While each item can get a
readable segment the bar draws separate rounded segments; when there are too
many items for the available width it falls back to a continuous bar made of
merged runs of equal state.  The mode is recomputed whenever the number of
items or the widget width changes.

The widget has no dependency on any particular window and imports no Qt module
at import time: the Qt modules are passed to
:func:`create_review_progress_strip`.
"""
from __future__ import annotations

from typing import Callable

STATES = ("decided", "draft", "pending")

STRIP_HEIGHT = 14
BAR_HEIGHT = 6
SEGMENT_GAP = 3
MIN_SEGMENT = 8

def legend_colors(dark: bool) -> dict[str, str]:
    """Dot colours for the legend under the bar, keyed like the legend."""
    palette = _PALETTE[dark]
    return {
        "saved": palette["decided"],
        "unsaved": palette["draft"],
        # The pending fill is too pale for a text-sized dot.
        "pending": "#6f8199" if dark else "#8a9bbd",
    }


_PALETTE = {
    False: {
        "decided": "#218447",
        "draft": "#175fe6",
        "pending": "#d1def2",
        "ink": "#11183c",
    },
    True: {
        "decided": "#3fae6b",
        "draft": "#7ab4ff",
        "pending": "#34455b",
        "ink": "#e6edf6",
    },
}


def strip_mode(
    count: int, width: int, min_segment: int = MIN_SEGMENT, gap: int = SEGMENT_GAP
) -> str:
    """``"empty"``, ``"segments"`` or ``"continuous"`` for this count and width."""
    if count <= 0:
        return "empty"
    usable = width - gap * (count - 1)
    if usable / count >= min_segment:
        return "segments"
    return "continuous"


def merge_runs(states: list[str]) -> list[tuple[str, int, int]]:
    """Consecutive equal states as ``(state, start, length)``."""
    runs: list[tuple[str, int, int]] = []
    for index, state in enumerate(states):
        if runs and runs[-1][0] == state:
            last_state, start, length = runs[-1]
            runs[-1] = (last_state, start, length + 1)
        else:
            runs.append((state, index, 1))
    return runs


def index_at(x: float, width: float, count: int) -> int:
    """Item under horizontal position ``x``, clamped to ``0..count-1``."""
    if count <= 0 or width <= 0:
        return 0
    index = int(x * count / width)
    return max(0, min(count - 1, index))


def create_review_progress_strip(
    QtCore,
    QtGui,
    QtWidgets,
    parent=None,
    *,
    on_activate: Callable[[int], None] | None = None,
    tooltip_provider: Callable[[int], str] | None = None,
):
    """Build the progress strip widget (a ``QWidget`` subclass instance)."""

    # These are parameters: PySide never frees a Qt class whose methods refer
    # to a window that also holds an object of that class.
    class ReviewProgressStrip(QtWidgets.QWidget):
        def __init__(self, parent, on_activate, tooltip_provider):
            super().__init__(parent)
            self._states: list[str] = []
            self._current: int | None = None
            self._dark = False
            self._focus_index = 0
            self._hover_index: int | None = None
            self._on_activate = on_activate
            self._tooltip_provider = tooltip_provider
            self.setFixedHeight(STRIP_HEIGHT)
            self.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )
            self.setMouseTracking(True)
            self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

        # -- state -------------------------------------------------------
        def set_states(self, states: list[str]):
            values = list(states)
            for value in values:
                if value not in STATES:
                    raise ValueError(f"unknown progress state: {value!r}")
            self._states = values
            if self._current is not None and self._current >= len(values):
                self._current = None
            self._focus_index = max(0, min(self._focus_index, len(values) - 1))
            self._hover_index = None
            self.update()

        def set_current(self, index: int | None):
            if index is not None and not 0 <= index < len(self._states):
                index = None
            self._current = index
            if index is not None:
                self._focus_index = index
            self.update()

        def set_dark(self, dark: bool):
            self._dark = bool(dark)
            self.update()

        def states(self) -> list[str]:
            return list(self._states)

        def mode(self) -> str:
            return strip_mode(len(self._states), self.width())

        def sizeHint(self):  # noqa: N802 - Qt API name
            return QtCore.QSize(200, STRIP_HEIGHT)

        def minimumSizeHint(self):  # noqa: N802 - Qt API name
            return QtCore.QSize(40, STRIP_HEIGHT)

        # -- geometry ----------------------------------------------------
        def _item_at(self, x: float) -> int:
            return index_at(x, self.width(), len(self._states))

        def _segment_rect(self, index: int):
            count = len(self._states)
            seg = (self.width() - SEGMENT_GAP * (count - 1)) / count
            left = index * (seg + SEGMENT_GAP)
            top = (STRIP_HEIGHT - BAR_HEIGHT) / 2
            return QtCore.QRectF(left, top, seg, BAR_HEIGHT)

        # -- painting ----------------------------------------------------
        def resizeEvent(self, event):  # noqa: N802 - Qt API name
            super().resizeEvent(event)
            self.update()

        def paintEvent(self, event):  # noqa: N802 - Qt API name
            mode = self.mode()
            if mode == "empty":
                return
            palette = _PALETTE[self._dark]
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            top = (STRIP_HEIGHT - BAR_HEIGHT) / 2
            ink = QtGui.QColor(palette["ink"])
            if mode == "segments":
                for index, state in enumerate(self._states):
                    rect = self._segment_rect(index)
                    painter.setBrush(QtGui.QColor(palette[state]))
                    painter.drawRoundedRect(rect, 2, 2)
                # A lone segment needs no "you are here" marker.
                if self._current is not None and len(self._states) > 1:
                    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                    painter.setPen(QtGui.QPen(ink, 1.5))
                    painter.drawRoundedRect(
                        self._segment_rect(self._current).adjusted(-1.5, -1.5, 1.5, 1.5), 3, 3
                    )
            else:
                count = len(self._states)
                unit = self.width() / count
                clip = QtGui.QPainterPath()
                clip.addRoundedRect(
                    QtCore.QRectF(0, top, self.width(), BAR_HEIGHT), 3, 3
                )
                painter.setClipPath(clip)
                for state, start, length in merge_runs(self._states):
                    painter.setBrush(QtGui.QColor(palette[state]))
                    painter.drawRect(
                        QtCore.QRectF(start * unit, top, length * unit, BAR_HEIGHT)
                    )
                painter.setClipping(False)
                if self._current is not None:
                    centre = (self._current + 0.5) * unit
                    painter.setBrush(ink)
                    painter.drawRect(QtCore.QRectF(centre - 1, 0, 2, STRIP_HEIGHT))
            if self.hasFocus() and self._states:
                focus = max(0, min(self._focus_index, len(self._states) - 1))
                if mode == "segments":
                    rect = self._segment_rect(focus)
                else:
                    unit = self.width() / len(self._states)
                    rect = QtCore.QRectF(focus * unit, top, max(unit, 2), BAR_HEIGHT)
                pen = QtGui.QPen(ink, 1, QtCore.Qt.PenStyle.DotLine)
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.setPen(pen)
                painter.drawRect(rect.adjusted(-1, -1, 1, 1))
            painter.end()

        # -- pointer -----------------------------------------------------
        def _event_x(self, event) -> float:
            return event.position().x()

        def mouseMoveEvent(self, event):  # noqa: N802 - Qt API name
            if not self._states:
                super().mouseMoveEvent(event)
                return
            index = self._item_at(self._event_x(event))
            if index != self._hover_index:
                self._hover_index = index
                if self._tooltip_provider is not None:
                    text = self._tooltip_provider(index)
                    QtWidgets.QToolTip.showText(
                        QtGui.QCursor.pos(), text or "", self
                    )
            super().mouseMoveEvent(event)

        def leaveEvent(self, event):  # noqa: N802 - Qt API name
            self._hover_index = None
            QtWidgets.QToolTip.hideText()
            super().leaveEvent(event)

        def mousePressEvent(self, event):  # noqa: N802 - Qt API name
            if event.button() == QtCore.Qt.MouseButton.LeftButton and self._states:
                self._focus_index = self._item_at(self._event_x(event))
                self._activate(self._focus_index)
                event.accept()
                return
            super().mousePressEvent(event)

        # -- keyboard ----------------------------------------------------
        def keyPressEvent(self, event):  # noqa: N802 - Qt API name
            key = event.key()
            Key = QtCore.Qt.Key
            if self._states and key in (Key.Key_Left, Key.Key_Right):
                step = -1 if key == Key.Key_Left else 1
                self._focus_index = max(
                    0, min(len(self._states) - 1, self._focus_index + step)
                )
                self.update()
                event.accept()
                return
            if self._states and key in (
                Key.Key_Return,
                Key.Key_Enter,
                Key.Key_Space,
            ):
                self._activate(self._focus_index)
                event.accept()
                return
            super().keyPressEvent(event)

        def focus_index(self) -> int:
            return self._focus_index

        def _activate(self, index: int):
            if self._on_activate is not None:
                self._on_activate(index)

        def focusInEvent(self, event):  # noqa: N802 - Qt API name
            super().focusInEvent(event)
            self.update()

        def focusOutEvent(self, event):  # noqa: N802 - Qt API name
            super().focusOutEvent(event)
            self.update()

    return ReviewProgressStrip(parent, on_activate, tooltip_provider)
