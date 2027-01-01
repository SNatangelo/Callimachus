# core/gui/jury/widgets.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Qt widget classes used by the Jury chooser.

Qt is supplied by the caller; no Qt module is imported at module level.  Each
class receives the owning chooser through its constructor.
"""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=None)
def build_content_scroll_area(QtCore, QtWidgets):
    class ContentScrollArea(QtWidgets.QScrollArea):
        def __init__(self, chooser, parent=None):
            self._chooser = chooser
            super().__init__(parent)

        def resizeEvent(scroll_area, event):
            chooser = scroll_area._chooser
            super().resizeEvent(event)
            if hasattr(chooser, "content"):
                viewport_width = scroll_area.viewport().width()
                chooser._update_action_row_layout(viewport_width)

    return ContentScrollArea


@lru_cache(maxsize=None)
def build_content_widget(QtCore, QtWidgets):
    class ContentWidget(QtWidgets.QWidget):
        def minimumSizeHint(content_widget):
            hint = super().minimumSizeHint()
            return QtCore.QSize(0, hint.height())

    return ContentWidget


@lru_cache(maxsize=None)
def build_current_page_stack(QtWidgets):
    class CurrentPageStack(QtWidgets.QWidget):
        """Shows one page at a time; size and height-for-width follow that page.

        QStackedWidget (QStackedLayout) reports the maximum over all pages for
        both, so a tall hidden page inflates the visible one.  Here hidden
        pages are excluded from the box layout.
        """

        def __init__(stack, parent=None):
            super().__init__(parent)
            stack._current = None
            layout = QtWidgets.QVBoxLayout(stack)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)

        def addWidget(stack, page):
            stack.layout().addWidget(page)
            if stack._current is None:
                stack._current = page
            else:
                page.setVisible(page is stack._current)

        def currentWidget(stack):
            return stack._current

        def setCurrentWidget(stack, page):
            if page is stack._current:
                return
            previous, stack._current = stack._current, page
            if previous is not None:
                previous.setVisible(False)
            page.setVisible(True)
            stack.updateGeometry()

    return CurrentPageStack


@lru_cache(maxsize=None)
def build_directory_delegate(QtCore, QtGui, QtWidgets):
    class DirectoryDelegate(QtWidgets.QStyledItemDelegate):
        def __init__(self, chooser, parent=None):
            self._chooser = chooser
            super().__init__(parent)

        def paint(delegate, painter, option, index):
            chooser = delegate._chooser
            super().paint(painter, option, index)
            from ..presentation.icons import icon
            arrow = QtCore.QRect(option.rect.right()-28, option.rect.center().y()-10, 20, 20)
            icon(QtCore, QtGui, "chevron-right", chooser._palette()["blue"]).paint(painter, arrow)

    return DirectoryDelegate


@lru_cache(maxsize=None)
def build_dialog_geometry_filter(QtCore):
    class DialogGeometryFilter(QtCore.QObject):
        def __init__(self, chooser, dialog, parent=None):
            self._chooser = chooser
            self._dialog = dialog
            super().__init__(parent)

        def application_state_changed(self, state):
            chooser = self._chooser
            if state == chooser.QtCore.Qt.ApplicationState.ApplicationActive:
                chooser.QtCore.QTimer.singleShot(0, self._dialog, chooser._restore_active_jury_dialog)

        def eventFilter(self, watched, event):
            chooser = self._chooser
            dialog = self._dialog
            kind = event.type()
            if watched is dialog and kind == chooser.QtCore.QEvent.Type.Show:
                chooser._sync_jury_backdrop()
                chooser._fit_dialog_to_parent()
                if chooser._cli_popup_providers:
                    chooser.QtCore.QTimer.singleShot(
                        0, chooser._reapply_cli_popup_modality,
                    )
            elif watched is dialog and kind == chooser.QtCore.QEvent.Type.Resize:
                chooser._update_header_controls()
            elif watched is dialog and kind == chooser.QtCore.QEvent.Type.Hide:
                backdrop = getattr(chooser.window, "_atlas_jury_backdrop", None)
                if backdrop is not None:
                    backdrop.hide()
                # A hidden chooser must not keep owning an open popup.
                if chooser._cli_popup_providers:
                    chooser._refresh_cli_popup_transient_parent()
            elif watched is chooser.window and kind == chooser.QtCore.QEvent.Type.WindowActivate:
                chooser.QtCore.QTimer.singleShot(0, dialog, chooser._restore_active_jury_dialog)
            elif (
                chooser._cli_popup_providers
                and any(
                    watched is context
                    for context in chooser._cli_popup_transient_contexts.values()
                )
                and kind in (
                    chooser.QtCore.QEvent.Type.Hide,
                    chooser.QtCore.QEvent.Type.Close,
                )
            ):
                chooser._set_cli_popup_transient_parent(chooser.window)
                chooser.QtCore.QTimer.singleShot(
                    0, chooser._refresh_cli_popup_transient_parent,
                )
            elif (
                chooser._cli_popup_providers
                and any(
                    watched is context
                    for context in chooser._cli_popup_transient_contexts.values()
                )
                and kind == chooser.QtCore.QEvent.Type.Show
            ):
                chooser.QtCore.QTimer.singleShot(
                    0, chooser._refresh_cli_popup_transient_parent,
                )
            elif (
                watched is not dialog
                and kind in (
                    chooser.QtCore.QEvent.Type.Resize,
                    chooser.QtCore.QEvent.Type.Move,
                )
                and dialog.isVisible()
            ):
                chooser.QtCore.QTimer.singleShot(
                    0, chooser._fit_dialog_to_parent,
                )
            return False

    return DialogGeometryFilter


def build_dialog_resize_filter(QtCore):
    class DialogResizeFilter(QtCore.QObject):
        """Recompute the chooser's responsive level when the dialog is resized."""

        def __init__(self, chooser, dialog):
            self._chooser = chooser
            super().__init__(dialog)

        def eventFilter(self, watched, event):
            if event.type() == QtCore.QEvent.Type.Resize:
                self._chooser._update_header_controls()
            return False

    return DialogResizeFilter
