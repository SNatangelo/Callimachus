# core/gui/shell/sidebar.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Presentation of the main navigation sidebar: docked, rail and drawer modes.

The responsive controller in ``navigation`` decides which mode applies; this
module only restyles the existing navigation list and its Console/Guide
actions, marks the active page and shows the pending-review badge.  Qt is bound
lazily so the module imports without PySide6.
"""
from __future__ import annotations

from functools import lru_cache

ICON_SIZE = 18
RAIL_WIDTH = 56
BADGE_HEIGHT = 16
BADGE_DOT = 8
_ICON_KEYS = ("analysis", "history", "library", "settings")
_LIBRARY_ROW = 2
_BADGE_CAP = 99


def _repolish(widget):
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


@lru_cache(maxsize=None)
def _classes(QtCore, QtWidgets):
    class RailDelegate(QtWidgets.QStyledItemDelegate):
        """Hide the item text in rail mode; the label stays in the model."""

        def initStyleOption(self, option, index):  # noqa: N802 - Qt API name
            super().initStyleOption(option, index)
            if self.parent().property("navMode") == "rail":
                option.text = ""
                option.features = (
                    option.features
                    & ~QtWidgets.QStyleOptionViewItem.ViewItemFeature.HasDisplay
                )
                option.decorationAlignment = QtCore.Qt.AlignmentFlag.AlignCenter

    class SidebarPresenter(QtCore.QObject):
        def __init__(self, window, shell, actions, QtGui):
            super().__init__(shell)
            self.window = window
            self.shell = shell
            self._QtGui = QtGui
            self.navigation = window.navigation
            self.actions = tuple(actions)  # (button, page index, label, icon key)
            self.mode = "docked"
            self.count = None
            navigation = self.navigation
            navigation.setIconSize(QtCore.QSize(ICON_SIZE, ICON_SIZE))
            navigation.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            navigation.setItemDelegate(RailDelegate(navigation))
            for row in range(len(_ICON_KEYS)):
                item = navigation.item(row)
                item.setData(QtCore.Qt.ItemDataRole.AccessibleTextRole, item.text())
            for button, _page, label, key in self.actions:
                button.setIconSize(QtCore.QSize(ICON_SIZE, ICON_SIZE))
                button.setAccessibleName(label)
                button.setProperty("sidebarIcon", key)
                button.setProperty("navActive", False)
            self.badge = QtWidgets.QLabel(navigation.viewport())
            self.badge.setObjectName("sidebarBadge")
            self.badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.badge.hide()
            navigation.viewport().installEventFilter(self)
            navigation.currentRowChanged.connect(lambda _row: self.refresh_active())
            self.refresh_active()

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API name
            if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Show):
                self._place_badge()
            return False

        def set_mode(self, mode):
            rail = mode == "rail"
            self.mode = mode
            for widget in (self.shell, self.navigation, self.badge,
                           *(action[0] for action in self.actions)):
                widget.setProperty("navMode", mode)
                _repolish(widget)
            for row in range(len(_ICON_KEYS)):
                item = self.navigation.item(row)
                item.setToolTip(str(item.data(QtCore.Qt.ItemDataRole.AccessibleTextRole)) if rail else "")
            for button, _page, label, _key in self.actions:
                button.setText("" if rail else label)
                button.setToolTip(label if rail else "")
            self.navigation.viewport().update()
            self._refresh_badge()

        def refresh_active(self):
            row = self.navigation.currentRow()
            for button, page, _label, _key in self.actions:
                active = row == page
                if button.property("navActive") is not active:
                    button.setProperty("navActive", active)
                    _repolish(button)
            self.refresh_action_icons()

        def refresh_action_icons(self):
            from core.gui.presentation.icons import icon

            dark = bool(getattr(self.window, "_dark", False))
            accent = "#7ab4ff" if dark else "#175fe6"
            ink = "#afbfdb" if dark else "#455374"
            for button, _page, _label, key in self.actions:
                color = accent if button.property("navActive") else ink
                button.setIcon(icon(QtCore, self._QtGui, key, color, ICON_SIZE))

        def set_pending_count(self, count):
            self.count = count if count else None
            self._refresh_badge()

        def _refresh_badge(self):
            count = self.count
            rail = self.mode == "rail"
            if count is None:
                self.badge.hide()
                return
            label = f"{_BADGE_CAP}+" if count > _BADGE_CAP else str(count)
            self.badge.setText("" if rail else label)
            self.badge.setAccessibleName(str(count))
            self.badge.setToolTip(str(count) if rail else "")
            self.badge.show()
            self._place_badge()

        def _place_badge(self):
            if self.count is None:
                return
            badge = self.badge
            rect = self.navigation.visualItemRect(self.navigation.item(_LIBRARY_ROW))
            if self.mode == "rail":
                badge.setFixedSize(BADGE_DOT, BADGE_DOT)
                badge.move(rect.center().x() + 5, rect.top() + 7)
            else:
                width = max(BADGE_HEIGHT, badge.sizeHint().width())
                badge.setFixedSize(width, BADGE_HEIGHT)
                badge.move(rect.right() - width - 18, rect.center().y() - BADGE_HEIGHT // 2 + 1)
            badge.raise_()

    return SidebarPresenter


def build_sidebar_presenter(window, shell, QtCore, QtGui, QtWidgets, actions):
    """Restyle ``window.navigation`` and its ``actions`` for the shell's modes."""
    return _classes(QtCore, QtWidgets)(window, shell, actions, QtGui)
