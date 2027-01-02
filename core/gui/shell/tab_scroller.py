# core/gui/shell/tab_scroller.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Firefox-style scrolling for an overflowing ``QTabBar``.

The helper has no dependency on any particular window.  It builds on Qt's own
scroll buttons: it forbids eliding, shows the arrow buttons only while the tabs
overflow, lets the mouse wheel move the visible range, and keeps the active tab
inside the visible range after any change.
"""
from __future__ import annotations

from typing import Callable


def install_tab_scroller(
    tab_bar_or_widget,
    QtCore,
    QtGui,
    QtWidgets,
    *,
    icon_factory: Callable[[str], object] | None = None,
    button_size: int = 24,
    object_name_prefix: str = "tabScroll",
):
    """Install the scroller on a ``QTabBar`` (or a ``QTabWidget``'s bar).

    ``icon_factory(direction)`` may return a themed ``QIcon`` for ``"left"`` or
    ``"right"``; call :meth:`TabScroller.refresh` after a theme change.
    """
    tab_bar = (
        tab_bar_or_widget.tabBar()
        if isinstance(tab_bar_or_widget, QtWidgets.QTabWidget)
        else tab_bar_or_widget
    )
    existing = getattr(tab_bar, "_tab_scroller", None)
    if existing is not None:
        return existing

    # Its methods take the bar from self: PySide never frees a Qt class whose
    # methods refer to a widget that also holds an object of that class.
    class TabScroller(QtCore.QObject):
        def __init__(self, tab_bar, icon_factory):
            super().__init__(tab_bar)
            self.tab_bar = tab_bar
            self._icon_factory = icon_factory
            self._buttons: dict[str, object] = {}
            self._busy = False
            tab_bar.setUsesScrollButtons(True)
            tab_bar.setElideMode(QtCore.Qt.TextElideMode.ElideNone)
            tab_bar.setExpanding(False)
            tab_bar.installEventFilter(self)
            tab_bar.currentChanged.connect(self._schedule_refresh)
            self.refresh()

        # -- discovery and theming ------------------------------------
        def buttons(self) -> dict[str, object]:
            """The ``left``/``right`` scroll buttons Qt created for the bar."""
            found = {}
            for button in self.tab_bar.findChildren(QtWidgets.QToolButton):
                direction = button.property("tabScrollDirection") or {
                    QtCore.Qt.ArrowType.LeftArrow: "left",
                    QtCore.Qt.ArrowType.RightArrow: "right",
                }.get(button.arrowType())
                if direction in {"left", "right"}:
                    found[direction] = button
            return found

        def refresh(self):
            """Re-theme the arrows and re-evaluate overflow and visibility."""
            self._buttons = self.buttons()
            for direction, button in self._buttons.items():
                if button.property("tabScrollDirection") is None:
                    button.setProperty("tabScrollDirection", direction)
                    button.setArrowType(QtCore.Qt.ArrowType.NoArrow)
                    button.setObjectName(f"{object_name_prefix}{direction.title()}")
                    if not button.property("tabScrollConnected"):
                        button.setProperty("tabScrollConnected", True)
                        # A manual arrow click must not be undone by snapping
                        # back to the active tab; only re-place the arrows.
                        button.clicked.connect(self._schedule_geometry)
                if self._icon_factory is not None:
                    button.setIcon(self._icon_factory(direction))
                    button.setIconSize(QtCore.QSize(button_size - 6, button_size - 6))
            self._apply_geometry()

        # -- state -------------------------------------------------------
        def is_overflowing(self) -> bool:
            if self.tab_bar.count() == 0 or self.tab_bar.width() <= 0:
                return False
            return self._content_width() > self.tab_bar.width()

        def _content_width(self) -> int:
            # Natural (unscrolled) width of every tab plus its gap.
            total = 0
            for index in range(self.tab_bar.count()):
                total += self.tab_bar.tabSizeHint(index).width()
            return total

        def _apply_geometry(self):
            if self._busy:
                return
            overflow = self.is_overflowing()
            self._busy = True
            try:
                for direction, button in self._buttons.items():
                    # An arrow appears only while the tabs overflow and only
                    # in a direction that can still scroll, so it never
                    # covers a tab that is already fully visible.
                    shown = overflow and button.isEnabled()
                    if shown:
                        button.setFixedSize(button_size, button_size)
                    else:
                        button.setMinimumSize(0, 0)
                        button.setMaximumSize(16777215, 16777215)
                    button.setVisible(shown)
                    if shown:
                        width = min(button_size, self.tab_bar.width())
                        height = min(button_size, self.tab_bar.height())
                        x = 0 if direction == "left" else self.tab_bar.width() - width
                        button.setGeometry(
                            x, max(0, (self.tab_bar.height() - height) // 2),
                            width, height,
                        )
                        button.raise_()
            finally:
                self._busy = False

        def _schedule_refresh(self, *_args):
            QtCore.QTimer.singleShot(0, self, self._after_change)

        def _schedule_geometry(self, *_args):
            QtCore.QTimer.singleShot(0, self, self._apply_geometry)

        def _after_change(self):
            self.ensure_current_visible()
            self._apply_geometry()

        # -- scrolling -----------------------------------------------------
        def _visible_span(self) -> tuple[int, int]:
            overflow = self.is_overflowing()
            left_button = self._buttons.get("left")
            right_button = self._buttons.get("right")
            left = button_size if overflow and left_button is not None and left_button.isEnabled() else 0
            right = self.tab_bar.width() - (
                button_size if overflow and right_button is not None and right_button.isEnabled() else 0
            )
            return left, right

        def scroll_by(self, steps: int) -> bool:
            """Scroll the visible range; negative moves towards the first tab."""
            if not self.is_overflowing() or steps == 0:
                return False
            button = self._buttons.get("left" if steps < 0 else "right")
            if button is None or not button.isEnabled():
                return False
            before = self.tab_bar.tabRect(0).left()
            for _ in range(abs(steps)):
                if not button.isEnabled():
                    break
                button.click()
            self._apply_geometry()
            return self.tab_bar.tabRect(0).left() != before

        def ensure_current_visible(self):
            """Scroll until the active tab lies inside the visible range."""
            index = self.tab_bar.currentIndex()
            if index < 0 or not self.is_overflowing():
                return
            for _ in range(2 * self.tab_bar.count() + 2):
                left, right = self._visible_span()
                rect = self.tab_bar.tabRect(index)
                if rect.left() < left:
                    direction = "left"
                elif rect.right() > right:
                    direction = "right"
                else:
                    return
                button = self._buttons.get(direction)
                if button is None or not button.isEnabled():
                    return
                button.click()

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API name
            if watched is self.tab_bar:
                kind = event.type()
                if kind == QtCore.QEvent.Type.Wheel:
                    if not self.is_overflowing():
                        return False
                    delta = event.angleDelta()
                    amount = delta.y() or delta.x()
                    if amount:
                        self.scroll_by(-1 if amount > 0 else 1)
                    event.accept()
                    return True
                if kind == QtCore.QEvent.Type.LayoutRequest:
                    # Qt re-lays out the bar after every manual arrow scroll,
                    # so only re-place the arrows; snapping back to the active
                    # tab here would undo the user's scrolling.
                    self._schedule_geometry()
                elif kind in {
                    QtCore.QEvent.Type.Resize,
                    QtCore.QEvent.Type.Show,
                    QtCore.QEvent.Type.FontChange,
                    QtCore.QEvent.Type.StyleChange,
                }:
                    self._schedule_refresh()
            return False

    scroller = TabScroller(tab_bar, icon_factory)
    tab_bar._tab_scroller = scroller
    return scroller
