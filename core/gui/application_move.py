# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Offer to move the macOS app into Applications before the desktop starts."""
from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import sys
import threading
from typing import Any

from core.infra.platforms import macos_app_move
from core.infra.platforms.macos_app_move import AppPlace, MoveError


_DONT_ASK_KEY = "application_move_dont_ask"
_application: Any = None  # Qt destroys an application nobody refers to.


def _colors(dark: bool) -> dict[str, str]:
    if dark:
        return {"surface": "#182330", "ink": "#e6edf6", "muted": "#9faec4", "band": "#22324a",
                "bracket": "#7ab4ff", "accent": "#7ab4ff", "on_accent": "#101a26",
                "error": "#ff9c9c"}
    return {"surface": "#ffffff", "ink": "#11183c", "muted": "#4d587d", "band": "#edf3ff",
            "bracket": "#2459ad", "accent": "#1a5ee6", "on_accent": "#ffffff",
            "error": "#b3261e"}


def _picture(QtCore: Any, QtGui: Any, QtWidgets: Any, parent: Any, colors: dict[str, str]) -> Any:
    """Draw the app icon, an arrow and Applications between the logo's brackets."""
    app_icon = QtGui.QPixmap(str(Path(__file__).resolve().parent / "assets" / "app-icon.png"))
    folder = QtWidgets.QFileIconProvider().icon(QtCore.QFileInfo(str(macos_app_move.APPLICATIONS)))

    class MovePicture(QtWidgets.QWidget):
        def paintEvent(self, event: Any) -> None:
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor(colors["band"]))
            painter.drawRoundedRect(self.rect(), 8, 8)
            painter.translate((self.width() - 496) / 2, 0)
            painter.drawPixmap(QtCore.QRect(92, 28, 76, 76), app_icon)
            folder.paint(painter, QtCore.QRect(319, 28, 76, 76))
            pen = QtGui.QPen(QtGui.QColor(colors["bracket"]), 4)
            pen.setCapStyle(QtCore.Qt.PenCapStyle.FlatCap)
            pen.setJoinStyle(QtCore.Qt.PenJoinStyle.MiterJoin)
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.setPen(pen)
            for outer, inner in ((306, 318), (408, 396)):
                painter.drawPolyline(QtGui.QPolygon([
                    QtCore.QPoint(inner, 22), QtCore.QPoint(outer, 22),
                    QtCore.QPoint(outer, 110), QtCore.QPoint(inner, 110)]))
            pen = QtGui.QPen(QtGui.QColor(colors["accent"]), 4)
            pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(206, 66, 268, 66)
            painter.drawPolyline(QtGui.QPolygon([
                QtCore.QPoint(253, 51), QtCore.QPoint(269, 66), QtCore.QPoint(253, 81)]))
            painter.end()

    picture = MovePicture(parent)
    picture.setFixedHeight(132)
    return picture


def create_move_dialog(
    text: dict[str, str], place: AppPlace, *, installed: str | None, version: str,
    move: Callable[[bool], bool], dark: bool = False,
) -> Any:
    """Build the question. ``dialog.outcome`` becomes "moved", "dont_ask", "quit" or "stay"."""
    from PySide6 import QtCore, QtGui, QtWidgets

    colors = _colors(dark)

    class ApplicationMoveDialog(QtWidgets.QDialog):
        def __init__(self) -> None:
            super().__init__(None, QtCore.Qt.WindowType.Dialog
                             | QtCore.Qt.WindowType.WindowTitleHint
                             | QtCore.Qt.WindowType.WindowCloseButtonHint)
            self.outcome = "stay"
            self._result: tuple[str, bool] | None = None
            self._working = False
            self.setObjectName("applicationMove")
            self.setWindowTitle("Callimachus")
            self.setStyleSheet(
                f"QDialog#applicationMove {{ background: {colors['surface']}; }}"
                f"QLabel {{ background: transparent; color: {colors['muted']}; font-size: 15px; }}"
                f"QLabel#moveTitle {{ color: {colors['ink']}; font-size: 22px; font-weight: 700; }}"
                f"QLabel#moveBody[failed=\"true\"] {{ color: {colors['error']}; }}"
                "QPushButton { min-height: 24px; padding: 8px 20px; border-radius: 6px;"
                f" font-size: 15px; font-weight: 600; color: {colors['accent']};"
                f" background: {colors['surface']}; border: 2px solid {colors['accent']}; }}"
                f"QPushButton#moveNow {{ background: {colors['accent']}; color: {colors['on_accent']}; }}"
                f"QPushButton#moveDontAsk {{ color: {colors['muted']}; border-color: transparent;"
                " padding: 8px 4px; font-weight: 400; text-decoration: underline; }"
                f"QPushButton:focus, QPushButton#moveDontAsk:focus {{ border-color: {colors['ink']}; }}"
                "QPushButton:disabled { color: #8a94ad; background: transparent; border-color: #8a94ad; }"
                "QPushButton#moveDontAsk:disabled { color: #8a94ad; }"
            )
            layout = QtWidgets.QVBoxLayout(self)
            layout.setContentsMargins(32, 30, 32, 26)
            layout.setSpacing(0)
            layout.addWidget(_picture(QtCore, QtGui, QtWidgets, self, colors))
            layout.addSpacing(24)
            self.title = QtWidgets.QLabel(text["application_move_title"], self)
            self.title.setObjectName("moveTitle")
            self.title.setWordWrap(True)
            layout.addWidget(self.title)
            layout.addSpacing(10)
            body = f"{text['application_move_from_' + place.place]} {text['application_move_effect']}"
            if installed is not None:
                body += "\n\n" + text["application_move_replace"].format(
                    installed=installed or "?", version=version or "?")
            self.body = QtWidgets.QLabel(body, self)
            self.body.setObjectName("moveBody")
            self.body.setWordWrap(True)
            layout.addWidget(self.body)
            layout.addStretch(1)
            layout.addSpacing(26)
            buttons = QtWidgets.QHBoxLayout()
            buttons.setSpacing(12)
            self.dont_ask = QtWidgets.QPushButton(text["application_move_dont_ask"], self)
            self.dont_ask.setObjectName("moveDontAsk")
            self.dont_ask.setAutoDefault(False)
            self.dont_ask.clicked.connect(self._never_again)
            buttons.addWidget(self.dont_ask)
            buttons.addStretch(1)
            self.later = QtWidgets.QPushButton(text["application_move_later"], self)
            self.later.setObjectName("moveLater")
            self.later.setAutoDefault(False)
            self.later.clicked.connect(self.accept)
            buttons.addWidget(self.later)
            self.now = QtWidgets.QPushButton(text[
                "application_move_now" if installed is None else "application_move_now_replace"], self)
            self.now.setObjectName("moveNow")
            self.now.setDefault(True)
            self.now.clicked.connect(self._start)
            buttons.addWidget(self.now)
            layout.addLayout(buttons)
            self._fit()
            self._timer = QtCore.QTimer(self)
            self._timer.setInterval(100)
            self._timer.timeout.connect(self._collect)

        def _never_again(self) -> None:
            self.outcome = "dont_ask"
            self.accept()

        def _start(self) -> None:
            if self.outcome == "moved":
                self.accept()
                return
            self._working = True
            for button in (self.now, self.later, self.dont_ask):
                button.setEnabled(False)
            self._say(text["application_move_working"])
            threading.Thread(target=self._work, name="application-move", daemon=True).start()
            self._timer.start()

        def _work(self) -> None:
            try:
                self._result = ("moved", move(installed is not None))
            except MoveError as exc:
                self._result = (exc.reason, False)
            except Exception:  # The app must still start from where it is.
                self._result = ("failed", False)

        def _collect(self) -> None:
            if self._result is None:
                return
            self._timer.stop()
            self._working = False
            reason, old_copy_gone = self._result
            self._result = None
            if reason != "moved":
                self._say(text["application_move_error_" + reason], failed=True)
                self.later.setEnabled(True)
                self.dont_ask.setEnabled(True)
                self.later.setText(text["application_move_continue"])
                # Another try only helps when the user can remove the cause.
                self.now.setVisible(reason == "running")
                self.now.setEnabled(True)
                return
            self.outcome = "moved"
            if old_copy_gone:
                self.accept()
                return
            self.title.setText(text["application_move_done_title"])
            self._say(text["application_move_old_copy_left"])
            self.later.hide()
            self.dont_ask.hide()
            self.now.setText(text["application_move_reopen"])
            self.now.setEnabled(True)
            self.now.setFocus()

        def _say(self, message: str, *, failed: bool = False) -> None:
            self.body.setProperty("failed", failed)
            self.body.style().unpolish(self.body)
            self.body.style().polish(self.body)
            self.body.setText(message)
            self._fit()

        def _fit(self) -> None:
            # Wrapped text needs its real height; never shrink under the pointer.
            self.ensurePolished()
            layout = self.layout()
            layout.invalidate()
            self.setFixedWidth(max(560, layout.totalMinimumSize().width()))
            self.setFixedHeight(max(self.minimumHeight(), layout.totalHeightForWidth(self.width())))

        def eventFilter(self, receiver: Any, event: Any) -> bool:
            # Quitting from the menu or the Dock must not start the desktop.
            if event.type() == QtCore.QEvent.Type.Quit:
                if self._working:
                    event.ignore()
                    return True
                self.outcome = "quit"
            return False

        def reject(self) -> None:
            # Escape and the close button wait for a copy already under way.
            if not self._working:
                super().reject()

        def closeEvent(self, event: Any) -> None:
            if self._working:
                event.ignore()
                return
            super().closeEvent(event)

    return ApplicationMoveDialog()


def _texts(language: str) -> dict[str, str]:
    # Importing the desktop only for its translations would delay the question.
    locales = Path(__file__).resolve().parent / "assets" / "locales"
    return json.loads((locales / f"{language}.json").read_text(encoding="utf-8"))


def _move_to_trash(path: Path) -> Path | None:
    from PySide6 import QtCore

    file = QtCore.QFile(str(path))
    return Path(file.fileName()) if file.moveToTrash() else None


def offer_application_move() -> bool:
    """Ask when needed. True means exit now: the installed copy opens, or the user quit."""
    global _application
    place = macos_app_move.find_misplaced_app(sys.executable, Path.home())
    if place is None:
        return False
    from PySide6 import QtCore, QtWidgets
    from core.gui.settings.preferences import _load_language_preference

    settings = QtCore.QSettings("Callimachus", "Callimachus")
    if settings.value(_DONT_ASK_KEY, False, type=bool):
        return False
    version = str(macos_app_move.bundle_info(place.bundle).get("CFBundleShortVersionString") or "")
    _application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    quit_with_last_window = _application.quitOnLastWindowClosed()
    # Closing this window must not end the desktop event loop that follows it.
    _application.setQuitOnLastWindowClosed(False)
    try:
        dialog = create_move_dialog(
            _texts(_load_language_preference() or "en"), place,
            installed=macos_app_move.installed_version(), version=version,
            move=lambda replace: macos_app_move.move_to_applications(
                place, replace=replace, trash=_move_to_trash),
            dark=bool(settings.value("dark_theme", False, type=bool)),
        )
        _application.installEventFilter(dialog)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        dialog.exec()
        _application.removeEventFilter(dialog)
    finally:
        _application.setQuitOnLastWindowClosed(quit_with_last_window)
    if dialog.outcome == "moved":
        macos_app_move.reopen_from_applications()
        return True
    if dialog.outcome == "dont_ask":
        settings.setValue(_DONT_ASK_KEY, True)
        settings.sync()
    return dialog.outcome == "quit"
