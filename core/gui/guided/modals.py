# core/gui/guided/modals.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch application-modal dialogs (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=None)
def build_modals_controller(QtCore, QtGui, QtWidgets):
    class ModalsController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def position_browser_modal(self, dialog):
            dialog.adjustSize()
            application = QtWidgets.QApplication.instance()
            cursor = QtGui.QCursor.pos()
            screen = application.screenAt(cursor) if application is not None else None
            if screen is None and application is not None:
                screen = application.primaryScreen()
            if screen is not None:
                bounds = screen.availableGeometry()
                dialog.move(bounds.center() - dialog.rect().center())

        def application_modal_question(self, title: str, text: str) -> bool:
            window = self._window
            labels = self._labels
            from ..shell.messages import compact_message_dialog
            box = compact_message_dialog(
                window, QtCore, QtGui, QtWidgets, title=title, message=text,
                dark=window._dark_theme, confirm_label=labels["guided_fetch_confirm_action"],
                cancel_label=labels["guided_fetch_cancel_action"],
                object_name="guidedFetchConfirmationDialog",
            )
            window._prepare_browser_modal(box)
            accepted = box.exec() == QtWidgets.QDialog.DialogCode.Accepted
            box.deleteLater()
            return accepted

        def confirm_chrome_launch(self, *, replacing_source: bool) -> bool:
            window = self._window
            labels = self._labels
            from ..shell.messages import compact_message_dialog

            message = labels["guided_fetch_chrome_open_instruction"]
            if replacing_source:
                message = labels["guided_fetch_replace_source_question"] + "\n\n" + message
            box = compact_message_dialog(
                window, QtCore, QtGui, QtWidgets,
                title=labels["guided_fetch_chrome_browser"], message=message,
                dark=window._dark_theme, confirm_label="OK",
                cancel_label=labels["guided_fetch_cancel_action"],
                object_name="guidedFetchChromeLaunchDialog", icon_name="chrome",
            )
            guide = window._chrome_toolbar_illustration(box)
            root = box.layout()
            margins = root.contentsMargins()
            guide.setFixedWidth(box.width() - margins.left() - margins.right())
            root.insertWidget(root.count() - 1, guide)
            window._prepare_browser_modal(box)
            accepted = box.exec() == QtWidgets.QDialog.DialogCode.Accepted
            box.deleteLater()
            return accepted

        def chrome_toolbar_illustration(self, parent):
            window = self._window
            labels = self._labels
            from ..presentation.icons import icon

            guide = QtWidgets.QWidget(parent)
            column = QtWidgets.QVBoxLayout(guide)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(8)
            frame = QtWidgets.QFrame(guide)
            frame.setObjectName("guidedFetchChromeToolbarIllustration")
            toolbar = QtWidgets.QHBoxLayout(frame)
            toolbar.setContentsMargins(10, 7, 10, 7)
            toolbar.setSpacing(8)
            surface, border, address_fill, ink, highlight, outline_color = (
                ("#293544", "#435570", "#16202e", "#c3d2e8", "#263e60", "#ff777f")
                if window._dark_theme else
                ("#dce3ee", "#b9c9df", "#f6f8fc", "#425471", "#e4efff", "#b51f3d")
            )
            frame.setStyleSheet(
                f"QFrame#guidedFetchChromeToolbarIllustration {{ background: {surface}; "
                f"border: 1px solid {border}; border-radius: 8px; }}"
                "QLabel { background: transparent; }"
                f"QLabel#guidedFetchChromeAddress {{ background: {address_fill}; "
                f"color: {ink}; border-radius: 12px; padding: 4px 9px; }}"
                f"QLabel#guidedFetchChromeExtensionIcon {{ background: {highlight}; "
                "border: 2px solid transparent; border-radius: 7px; }"
            )
            back = QtWidgets.QLabel(frame)
            back.setPixmap(icon(QtCore, QtGui, "arrow-left", color=ink).pixmap(16, 16))
            center_row = QtCore.Qt.AlignmentFlag.AlignVCenter
            toolbar.addWidget(back, 0, center_row)
            address = QtWidgets.QLabel("example.org/article", frame)
            address.setObjectName("guidedFetchChromeAddress")
            address.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
            )
            toolbar.addWidget(address, 1)
            extension = QtWidgets.QLabel(frame)
            extension.setObjectName("guidedFetchChromeExtensionIcon")
            extension.setFixedSize(36, 36)
            extension.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            extension.setAccessibleName("Callimachus")
            app_icon = Path(__file__).resolve().parent.parent / "assets" / "app-icon.png"
            extension.setPixmap(QtGui.QIcon(str(app_icon)).pixmap(20, 20))
            outline = QtWidgets.QFrame(extension)
            outline.setGeometry(extension.rect())
            outline.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            outline.setStyleSheet(
                f"background: transparent; border: 2px solid {outline_color}; border-radius: 7px;"
            )
            if outline.style().styleHint(QtWidgets.QStyle.StyleHint.SH_Widget_Animation_Duration) > 0:
                opacity = QtWidgets.QGraphicsOpacityEffect(outline)
                opacity.setOpacity(1.0)
                outline.setGraphicsEffect(opacity)
                pulse = QtCore.QPropertyAnimation(opacity, b"opacity", outline)
                pulse.setDuration(1300)
                pulse.setStartValue(1.0)
                pulse.setEndValue(0.45)
                pulse.setEasingCurve(QtCore.QEasingCurve.Type.SineCurve)
                pulse.setLoopCount(-1)
                parent.finished.connect(pulse.stop)
                pulse.start()
            toolbar.addWidget(extension, 0, center_row)
            puzzle = QtWidgets.QLabel(frame)
            puzzle.setPixmap(icon(QtCore, QtGui, "chrome-extensions", color=ink).pixmap(20, 20))
            toolbar.addWidget(puzzle, 0, center_row)
            column.addWidget(frame)

            hint = QtWidgets.QLabel(labels["guided_fetch_chrome_extensions_hint"], guide)
            hint.setWordWrap(True)
            column.addWidget(hint)
            return guide

        def application_modal_information(self, title: str, text: str):
            window = self._window
            box = QtWidgets.QMessageBox(window)
            box.setIcon(QtWidgets.QMessageBox.Icon.Information)
            box.setWindowTitle(title)
            box.setText(text)
            box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
            window._prepare_browser_modal(box)
            box.exec()
            box.deleteLater()

        def application_modal_warning(self, title: str, text: str):
            window = self._window
            box = QtWidgets.QMessageBox(window)
            box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
            box.setWindowTitle(title)
            box.setText(text)
            box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
            window._prepare_browser_modal(box)
            box.exec()
            box.deleteLater()

        def application_modal_critical(self, title: str, text: str):
            window = self._window
            box = QtWidgets.QMessageBox(window)
            box.setIcon(QtWidgets.QMessageBox.Icon.Critical)
            box.setWindowTitle(title)
            box.setText(text)
            box.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok)
            window._prepare_browser_modal(box)
            box.exec()
            box.deleteLater()

        def prepare_browser_modal(self, box):
            window = self._window
            box.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
            box.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
            window._position_browser_modal(box)
            box.show()
            box.raise_()
            box.activateWindow()

    return ModalsController
