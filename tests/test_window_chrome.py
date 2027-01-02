# tests/test_window_chrome.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import Mock
import ctypes

import pytest


# Only a safety net against a hang. A loaded machine can take seconds over one
# paint, so the tests wait for the state they need, never for a duration.
_WAIT_LIMIT_SECONDS = 120


def _wait_until(predicate, what):
    from PySide6 import QtTest

    deadline = time.monotonic() + _WAIT_LIMIT_SECONDS
    while not predicate():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        QtTest.QTest.qWait(10)


def _wait_for_navigation(window, *, mode, opened=False):
    """Wait for the layout pass and the drawer animation to be over."""
    from PySide6 import QtCore, QtWidgets

    # A resize or a show just requested reaches the controller first.
    QtWidgets.QApplication.processEvents()
    controller = window._atlas_navigation_controller
    running = QtCore.QAbstractAnimation.State.Running
    _wait_until(
        lambda: (
            controller.mode == mode
            and controller._open is opened
            and not controller._timer.isActive()
            and controller._overlay_animation.state() != running
            and controller._dock_animation.state() != running
        ),
        f"navigation to settle as {mode}, open={opened}",
    )


def _wait_for_quiet_layout(dialog, limit=200):
    """Wait for a 100 ms pause in the dialog's layout requests.

    A dialog that keeps asking for layout is caught by the number of requests:
    a time limit would also reject a machine that is merely slow.
    """
    from PySide6 import QtCore, QtWidgets

    app = QtWidgets.QApplication.instance()
    loop = QtCore.QEventLoop()
    quiet_timer = QtCore.QTimer()
    quiet_timer.setSingleShot(True)
    quiet_timer.timeout.connect(loop.quit)
    requests = []

    class LayoutObserver(QtCore.QObject):
        def eventFilter(self, watched, event):
            if watched is dialog and event.type() == QtCore.QEvent.Type.LayoutRequest:
                requests.append(event.type())
                if len(requests) > limit:
                    loop.quit()
                else:
                    quiet_timer.start(100)
            return False

    observer = LayoutObserver()
    app.installEventFilter(observer)
    try:
        quiet_timer.start(100)
        loop.exec()
    finally:
        quiet_timer.stop()
        app.removeEventFilter(observer)
    return len(requests) <= limit


@pytest.fixture
def qapp(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    qsettings = QtCore.QSettings

    class IsolatedQSettings(qsettings):
        def __init__(self, *args):
            if args == ("Callimachus", "Callimachus"):
                super().__init__(str(tmp_path / "preferences.ini"), qsettings.Format.IniFormat)
            else:
                super().__init__(*args)

    QtCore.QSettings = IsolatedQSettings
    try:
        settings = QtCore.QSettings("Callimachus", "Callimachus")
        assert Path(settings.fileName()).is_relative_to(tmp_path)
        yield app
    finally:
        QtCore.QSettings = qsettings


@pytest.mark.parametrize("outcome", ["newer", "failure", "source"])
def test_startup_update_check_runs_once_for_github_builds_only(qapp, monkeypatch, outcome):
    from PySide6 import QtTest, QtWidgets
    from core.app import release_updates
    from core.app.runtime_paths import resource_root
    from core.gui.desktop import create_desktop_window
    from core.gui.window_shell import update_check

    calls = []
    version = (resource_root() / "VERSION").read_text(encoding="utf-8").strip()

    def check(installed):
        calls.append(installed)
        if outcome == "failure":
            raise release_updates.ReleaseCheckError("offline")
        return "99.0.0"

    monkeypatch.setattr(
        release_updates, "is_github_distribution", lambda _root: outcome != "source",
    )
    monkeypatch.setattr(release_updates, "check_for_update", check)
    monkeypatch.setattr(update_check, "STARTUP_DELAY_MS", 10)
    window = create_desktop_window(settings_loader=lambda: [], verify_candidates_loader=lambda: [])
    window.show()
    try:
        button = window.findChild(QtWidgets.QToolButton, "updateAvailableButton")
        assert calls == [] and button.isHidden()
        if outcome != "source":
            _wait_until(
                lambda: calls and (outcome != "newer" or button.isVisible()),
                "the startup update check",
            )
        # Leaves time for a check that must not happen.
        QtTest.QTest.qWait(100)
        if outcome == "source":
            assert calls == [] and button.isHidden()
            return
        assert calls == [version]
        if outcome == "failure":
            assert button.isHidden()
            return
        assert button.isVisible() and window._available_version == "99.0.0"
        window.hide()
        window.show()
        QtTest.QTest.qWait(100)
        assert calls == [version]
    finally:
        window.close()


@pytest.mark.parametrize("github_distribution", [False, True])
def test_about_button_checks_updates_only_on_github_request(qapp, monkeypatch, github_distribution):
    from PySide6 import QtCore, QtGui, QtWidgets
    from core.app import release_updates
    from core.app.runtime_paths import resource_root
    from core.gui.desktop import create_desktop_window, load_translations
    from core.gui.window_shell import update_check

    calls = []
    urls = []
    allow_result = threading.Event()
    text = load_translations()
    version = (resource_root() / "VERSION").read_text(encoding="utf-8").strip()

    def check(installed):
        calls.append(installed)
        if len(calls) == 2:
            raise RuntimeError("Unexpected failure during retry")
        if not allow_result.wait(_WAIT_LIMIT_SECONDS):
            raise release_updates.ReleaseCheckError("Test timed out")
        return "99.0.0"

    monkeypatch.setattr(release_updates, "is_github_distribution", lambda _root: github_distribution)
    monkeypatch.setattr(release_updates, "check_for_update", check)
    # This test drives the manual About check; keep the startup check out of it.
    monkeypatch.setattr(update_check, "STARTUP_DELAY_MS", 10**7)
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", lambda url: urls.append(url.toString()) or True)
    window = create_desktop_window(settings_loader=lambda: [], verify_candidates_loader=lambda: [])
    window.show()
    dialog = None
    try:
        if sys.platform == "darwin":
            # macOS has no header About button: About lives in the native
            # application menu, as the platform guidelines require.
            assert window.findChild(QtWidgets.QToolButton, "aboutButton") is None
            about_action = window.findChild(QtGui.QAction, "aboutMenuAction")
            assert about_action.menuRole() == QtGui.QAction.MenuRole.AboutRole
            about_action.trigger()
        else:
            info = window.findChild(QtWidgets.QToolButton, "aboutButton")
            assert info.isVisible() and not info.icon().isNull()
            header = window.findChild(QtWidgets.QFrame, "brandHeader")
            maximize = window.findChild(QtWidgets.QToolButton, "windowControl")
            assert info.height() == 34
            # Flat like the window controls; the focus ring is keyboard-only.
            assert "QToolButton#aboutButton { padding: 0; border: 0;" in window.styleSheet()
            def focus(kind, reason):
                QtWidgets.QApplication.sendEvent(info, QtGui.QFocusEvent(kind, reason))
                return info.property("keyboardFocus")

            assert focus(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.ActiveWindowFocusReason) is not True
            assert focus(QtCore.QEvent.Type.FocusIn, QtCore.Qt.FocusReason.TabFocusReason) is True
            assert focus(QtCore.QEvent.Type.FocusOut, QtCore.Qt.FocusReason.TabFocusReason) is False
            assert info.mapTo(header, QtCore.QPoint()).y() == maximize.mapTo(
                header, QtCore.QPoint(),
            ).y()
            info.click()
        dialog = window.findChild(QtWidgets.QDialog, "aboutDialog")
        assert dialog.isVisible()
        assert version in {label.text() for label in dialog.findChildren(QtWidgets.QLabel)}
        assert calls == []
        check_button = dialog.findChild(QtWidgets.QPushButton, "aboutCheckUpdates")
        release_button = dialog.findChild(QtWidgets.QPushButton, "aboutOpenRelease")
        if not github_distribution:
            assert check_button is None and release_button is None
            return
        assert release_button.isHidden()
        check_button.click()
        status = dialog.findChild(QtWidgets.QLabel, "aboutUpdateStatus")
        assert status.text() == text["about_checking"]
        assert not check_button.isEnabled()
        allow_result.set()
        _wait_until(check_button.isEnabled, "the update check to finish")
        assert status.text() == text["about_update_available"].format(version="99.0.0")
        assert check_button.isEnabled()
        assert calls == [version] and urls == []
        assert release_button.isVisible()
        update_notice = window.findChild(
            QtWidgets.QToolButton, "updateAvailableButton",
        )
        assert update_notice.isVisible()
        assert update_notice.text() == text["about_header_update"]
        assert update_notice.toolTip() == text["about_update_available"].format(
            version="99.0.0",
        )
        assert "99.0.0" in update_notice.accessibleName()
        window.resize(480, 700)
        qapp.processEvents()
        assert update_notice.text() == ""
        assert update_notice.toolButtonStyle() == (
            QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        assert "99.0.0" in update_notice.accessibleName()
        window.resize(900, 700)
        qapp.processEvents()
        assert update_notice.text() == text["about_header_update"]
        update_notice.click()
        assert len(window.findChildren(QtWidgets.QDialog, "aboutDialog")) == 1
        release_button.click()
        assert urls == ["https://github.com/SNatangelo/Callimachus/releases/latest"]
        check_button.click()
        _wait_until(check_button.isEnabled, "the update check to finish")
        assert check_button.isEnabled()
        assert status.text() == text["about_check_error"]
        assert release_button.isHidden()
        assert update_notice.isVisible()
        assert all(
            button.height() >= button.sizeHint().height()
            for button in dialog.findChildren(QtWidgets.QPushButton)
            if button.property("aboutLink")
        )
        dialog.close()
        qapp.processEvents()
        dialog = None
        update_notice.click()
        qapp.processEvents()
        reopened = window.findChild(QtWidgets.QDialog, "aboutDialog")
        assert reopened is not None and reopened.isVisible()
        assert reopened.findChild(QtWidgets.QLabel, "aboutUpdateStatus").text() == (
            text["about_update_available"].format(version="99.0.0")
        )
        reopened.close()
    finally:
        allow_result.set()
        if dialog is not None:
            dialog.close()
        window.close()
        qapp.processEvents()


def test_native_windows_main_window_does_not_use_layered_presentation():
    if sys.platform != "win32":
        pytest.skip("requires a native Windows Qt window")
    pyside = pytest.importorskip("PySide6")

    project_root = Path(__file__).resolve().parents[1]
    pyside_package_root = Path(pyside.__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory(
        prefix=".native-window-chrome-", dir=project_root
    ) as settings_root:
        child_environment = {
            name: os.environ[name]
            for name in ("PATH", "SYSTEMROOT", "WINDIR")
            if name in os.environ
        }
        child_environment.update({
            "QT_QPA_PLATFORM": "windows",
            "TEMP": settings_root,
            "TMP": settings_root,
            "APPDATA": settings_root,
            "LOCALAPPDATA": settings_root,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONPATH": str(pyside_package_root),
        })
        script = f"""
import ctypes
from pathlib import Path
from PySide6 import QtCore, QtWidgets

settings_root = {settings_root!r}
base_qsettings = QtCore.QSettings

class IsolatedQSettings(base_qsettings):
    def __init__(self, *args, **kwargs):
        if args != ("Callimachus", "Callimachus") or kwargs:
            raise AssertionError(f"unexpected QSettings constructor: {{args!r}} {{kwargs!r}}")
        super().__init__(
            str(Path(settings_root) / "preferences.ini"),
            base_qsettings.Format.IniFormat,
        )
        self.setFallbacksEnabled(False)
        resolved_path = Path(self.fileName()).resolve()
        if not resolved_path.is_relative_to(Path(settings_root).resolve()):
            raise AssertionError(f"QSettings path escaped child root: {{resolved_path}}")

QtCore.QSettings = IsolatedQSettings
QtCore.QCoreApplication.setOrganizationName("Callimachus")
QtCore.QCoreApplication.setApplicationName("Callimachus")
app = QtWidgets.QApplication([])

from core.gui.desktop import create_desktop_window
window = create_desktop_window(
    settings_loader=lambda: [], verify_candidates_loader=lambda: []
)
hwnd = int(window.winId())
user32 = ctypes.WinDLL("user32", use_last_error=True)
get_style = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
get_style.argtypes = (ctypes.c_void_p, ctypes.c_int)
get_style.restype = ctypes.c_ssize_t
extended_style = int(get_style(hwnd, -20)) & 0xFFFFFFFF
if extended_style & 0x00080000:
    raise SystemExit("main HWND unexpectedly has WS_EX_LAYERED")
window.close()
app.processEvents()
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=project_root,
            env=child_environment,
            capture_output=True,
            text=True,
            timeout=_WAIT_LIMIT_SECONDS,
            check=False,
        )

    assert result.returncode == 0, (
        "native Windows main-window presentation probe failed:\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def test_nested_dialogs_follow_theme_changes_and_preserve_local_styles(qapp):
    from PySide6 import QtGui, QtWidgets
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window(settings_loader=lambda: [])
    window._apply_theme(False)
    outer = QtWidgets.QDialog(window)
    QtWidgets.QVBoxLayout(outer)
    nested = QtWidgets.QDialog(outer)
    layout = QtWidgets.QVBoxLayout(nested)
    label = QtWidgets.QLabel("Dialog content", nested)
    label.setObjectName("retainedDialogLabel")
    layout.addWidget(label)
    local_style = "QLabel#retainedDialogLabel { font-weight: 700; }"
    nested.setStyleSheet(local_style)
    outer.show()
    nested.show()
    qapp.processEvents()
    role = QtGui.QPalette.ColorRole.Window
    initial = nested.palette().color(role).lightness()
    try:
        window._apply_theme(True)
        qapp.processEvents()
        assert initial > nested.palette().color(role).lightness() + 80
        assert nested.styleSheet().count(local_style) == 1
        window._apply_theme(False)
        qapp.processEvents()
        assert abs(nested.palette().color(role).lightness() - initial) <= 1
        assert nested.styleSheet().count(local_style) == 1
    finally:
        nested.close()
        outer.close()
        window.close()
        qapp.processEvents()


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("label", ["Cancel", "&Cancel", "Annulla", "&Annulla"])
def test_cancel_labels_render_destructively_across_dialog_button_paths(qapp, dark, label):
    from PySide6 import QtWidgets
    from core.gui.desktop import create_desktop_window

    language = "it" if "Annulla" in label else "en"
    window = create_desktop_window(language=language, settings_loader=lambda: [])
    window.resize(900, 700)
    window._apply_theme(dark)
    window.show()

    message = QtWidgets.QMessageBox(window)
    message.setText("Confirm the operation")
    message.setStyleSheet(window.styleSheet())
    message.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Cancel)
    message_cancel = message.button(QtWidgets.QMessageBox.StandardButton.Cancel)
    message_cancel.setText(label)

    container = QtWidgets.QWidget(window)
    container.setGeometry(20, 100, 320, 100)
    container_layout = QtWidgets.QVBoxLayout(container)
    button_box = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Cancel, container,
    )
    box_cancel = button_box.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
    box_cancel.setText(label)
    custom_cancel = QtWidgets.QPushButton(label, container)
    container_layout.addWidget(button_box)
    container_layout.addWidget(custom_cancel)
    message.show()
    container.show()
    qapp.processEvents()

    def red_coverage(button):
        image = button.grab().toImage()
        pixels = [
            image.pixelColor(x, y)
            for x in range(4, image.width() - 4)
            for y in range(3, image.height() - 3)
        ]
        return sum(
            color.red() > 90
            and color.red() > color.green() * 1.3
            and color.red() > color.blue() * 1.3
            for color in pixels
        ) / len(pixels)

    try:
        for button in (message_cancel, box_cancel, custom_cancel):
            assert red_coverage(button) > 0.35, (label, type(button).__name__)
    finally:
        message.close()
        container.close()
        window.close()
        qapp.processEvents()


def test_compact_library_review_uses_back_and_retains_its_busy_close_guard(qapp):
    from PySide6 import QtCore, QtWidgets
    from core.gui.desktop import create_desktop_window, load_translations
    from core.gui.reviews.library import create_library_review_dialog

    native_macos = sys.platform == "darwin"
    window = create_desktop_window(language="it", settings_loader=lambda: [])
    dialog = create_library_review_dialog(
        QtCore, QtWidgets, load_translations("it"), [], parent=window,
    )
    dialog.show()
    qapp.processEvents()
    dialog.resize(1200, 900)
    qapp.processEvents()
    header = dialog._atlas_dialog_header
    button = header.findChild(QtWidgets.QToolButton, "windowClose")
    wide_close_presentation = (
        button.minimumSize(), button.maximumSize(), button.iconSize(),
        button.styleSheet(), button.text(), button.toolButtonStyle(),
    )
    try:
        for width in (1200, 600, 1200, 600):
            window.resize(width, 1000)
            dialog.resize(width, 900)
            qapp.processEvents()
            heading = header.findChild(QtWidgets.QLabel, "sectionTitle")
            compact = width < 700
            assert dialog.width() == width
            assert button.accessibleName() == ("Indietro" if compact else "Chiudi")
            assert button.toolTip() == button.accessibleName()
            assert button.property("atlasIcon") == ("arrow-left" if compact else "close")
            assert button.text() == ""
            if native_macos:
                assert dialog.layout().contentsMargins().left() >= 16
            else:
                assert dialog.layout().contentsMargins().left() == (16 if compact else 20)
            if compact or not native_macos:
                assert not button.geometry().intersects(heading.geometry())
            if compact:
                assert button.size() == QtCore.QSize(30 if native_macos else 44,
                                                      30 if native_macos else 44)
                assert button.iconSize() == QtCore.QSize(20, 20)
                assert button.property("atlasBackButton") is True
                assert "border: 1px solid" in button.styleSheet()
                assert button.geometry().right() < heading.geometry().left()
                previous_dark = window._dark
                window._dark = not previous_dark
                window._atlas_window_chrome.sync_dialog_navigation(dialog)
                expected_border = "#34465e" if window._dark else "#c9d7eb"
                assert f"border: 1px solid {expected_border}" in button.styleSheet()
                assert button.size() == QtCore.QSize(30 if native_macos else 44,
                                                     30 if native_macos else 44)
                window._dark = previous_dark
                window._atlas_window_chrome.sync_dialog_navigation(dialog)
            else:
                if native_macos:
                    assert button.isHidden()
                else:
                    assert button.property("atlasBackButton") is None
                assert (
                    button.minimumSize(), button.maximumSize(), button.iconSize(),
                    button.styleSheet(), button.text(), button.toolButtonStyle(),
                ) == wide_close_presentation
                if not native_macos:
                    assert button.geometry().left() > heading.geometry().right()
        dialog.set_busy(True)
        button.click()
        qapp.processEvents()
        assert dialog.isVisible()
        dialog.set_busy(False)
        button.click()
        qapp.processEvents()
        assert not dialog.isVisible()
    finally:
        dialog.set_busy(False)
        dialog.close()
        window.close()
        qapp.processEvents()


def test_main_hamburger_balances_edge_and_wordmark_gap_in_small_window_states(qapp):
    from PySide6 import QtCore, QtWidgets
    from core.gui.desktop import create_desktop_window

    if sys.platform == "darwin":
        pytest.skip("the macOS header reserves its leading area for native traffic lights")
    window = create_desktop_window(settings_loader=lambda: [])
    try:
        window.resize(600, 600)
        for show in (window.showNormal, window.showMaximized, window.showFullScreen):
            show()
            _wait_for_navigation(window, mode="overlay")
            header = window.findChild(QtWidgets.QFrame, "brandHeader")
            button = window.navigation_toggle
            image = button.icon().pixmap(button.iconSize()).toImage()
            columns = [x for x in range(image.width())
                       if any(image.pixelColor(x, y).alpha() > 128
                              for y in range(image.height()))]
            assert columns
            scale = image.devicePixelRatio()
            icon_width = image.width() / scale
            origin = button.mapTo(header, QtCore.QPoint()).x()
            icon_left = origin + (button.width() - icon_width) / 2
            visible_left = icon_left + min(columns) / scale
            visible_right = icon_left + (max(columns) + 1) / scale
            logo_left = window.brand_logo.mapTo(header, QtCore.QPoint()).x()
            assert abs(visible_left - (logo_left - visible_right)) <= 2
            assert visible_left <= 20
            assert button.isVisible()
    finally:
        window.close()
        qapp.processEvents()


def test_main_and_jury_windows_use_application_chrome(qapp):
    from PySide6 import QtCore, QtTest, QtWidgets
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window(settings_loader=lambda: [], verify_candidates_loader=lambda: [])
    native_macos = sys.platform == "darwin"
    try:
        window.show()
        qapp.processEvents()

        frameless = QtCore.Qt.WindowType.FramelessWindowHint
        header = window.findChild(QtWidgets.QFrame, "brandHeader")
        if native_macos:
            native_flags = (
                QtCore.Qt.WindowType.WindowTitleHint
                | QtCore.Qt.WindowType.WindowCloseButtonHint
            )
            assert window.windowFlags() & native_flags == native_flags
            assert not window.windowFlags() & frameless
            assert not window.unifiedTitleAndToolBarOnMac()
            assert window.findChild(QtWidgets.QFrame, "windowOutline") is None
            assert not hasattr(window, "_atlas_size_grip")
            assert header.findChild(QtWidgets.QToolButton, "windowClose") is None
            assert header.findChild(QtWidgets.QWidget, "windowControls") is None
            logo_left = window.brand_logo.mapTo(header, QtCore.QPoint()).x()
            assert logo_left < header.width() // 2
        else:
            assert window.windowFlags() & frameless
            outline = window.findChild(QtWidgets.QFrame, "windowOutline")
            assert outline is not None
            assert outline.testAttribute(
                QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
            assert "border: 1px solid" in outline.styleSheet()
            controls = {
                button.property("atlasIcon")
                for button in window.findChildren(QtWidgets.QToolButton)
                if button.objectName() == "windowControl"
            }
            assert controls == {"window-minimize", "window-maximize"}
            close_button = window.findChild(QtWidgets.QToolButton, "windowClose")
            assert close_button is not None
            assert close_button.property("atlasIcon") == "close"
            close_top = close_button.mapTo(header, QtCore.QPoint())
            assert close_top.y() <= 1
            assert header.width() - close_top.x() - close_button.width() <= 1
            assert close_button.width() >= 34 and close_button.height() >= 30
            assert window._atlas_size_grip.isVisibleTo(window)

        style = qapp.style()
        assert style.styleHint(
            QtWidgets.QStyle.StyleHint.SH_ToolTip_WakeUpDelay
        ) == 150
        assert style.styleHint(
            QtWidgets.QStyle.StyleHint.SH_ToolTip_FallAsleepDelay
        ) == 150

        help_button = window.findChild(QtWidgets.QToolButton, "inlineHelp")
        assert help_button is not None and help_button.toolTip()
        QtWidgets.QToolTip.hideText()
        QtTest.QTest.mouseClick(help_button, QtCore.Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert QtWidgets.QToolTip.text() == help_button.toolTip()

        window._show_jury_models("jury1")
        dialog = window.llm_choice_dialog
        qapp.processEvents()
        if native_macos:
            assert not dialog.windowFlags() & frameless
            assert dialog.windowFlags() & QtCore.Qt.WindowType.WindowCloseButtonHint
            assert dialog.findChild(QtWidgets.QToolButton, "juryChooserClose").isHidden()
            assert dialog.findChild(QtWidgets.QFrame, "windowOutline") is None
        else:
            assert dialog.windowFlags() & frameless
            assert dialog.findChild(QtWidgets.QToolButton, "juryChooserClose") is not None
            chooser_outline = dialog.findChild(QtWidgets.QFrame, "windowOutline")
            assert chooser_outline is not None
            assert chooser_outline.testAttribute(
                QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
            )
        dialog.close()
        prompt = QtWidgets.QDialog(window)
        prompt.setWindowTitle("A later dialog")
        prompt_layout = QtWidgets.QVBoxLayout(prompt)
        prompt_layout.addWidget(QtWidgets.QLabel("Body", prompt))
        danger_button = QtWidgets.QPushButton("Reset", prompt)
        danger_button.setObjectName("dangerButton")
        prompt_layout.addWidget(danger_button)
        prompt.show()
        qapp.processEvents()
        if native_macos:
            assert not prompt.windowFlags() & frameless
            assert prompt.windowFlags() & QtCore.Qt.WindowType.WindowCloseButtonHint
        else:
            assert prompt.windowFlags() & frameless
        assert prompt.findChild(QtWidgets.QFrame, "dialogTitleBar") is not None
        assert (prompt.findChild(QtWidgets.QFrame, "windowOutline") is None
                if native_macos else
                prompt.findChild(QtWidgets.QFrame, "windowOutline") is not None)
        native_back = prompt.findChild(QtWidgets.QToolButton, "windowClose")
        if native_macos:
            assert native_back is not None
            assert native_back.property("atlasIcon") == "close"
            assert native_back.isHidden()
        else:
            assert native_back is not None
        assert prompt.styleSheet() == window.styleSheet()
        button_pixel = danger_button.grab().toImage().pixelColor(
            4, danger_button.height() // 2
        )
        assert button_pixel.red() > button_pixel.green()
        assert button_pixel.red() > button_pixel.blue()
        prompt.close()
    finally:
        window.close()
        qapp.processEvents()


def test_macos_chrome_keeps_native_frame_and_separate_client_header(
    qapp, monkeypatch,
):
    from types import SimpleNamespace

    from PySide6 import QtCore, QtGui, QtWidgets
    import core.gui.desktop as desktop
    import core.gui.jury_chooser as jury_chooser
    import core.gui.shell.chrome as window_chrome
    monkeypatch.setattr(
        desktop, "sys", SimpleNamespace(platform="darwin", executable=sys.executable),
    )
    monkeypatch.setattr(
        window_chrome, "sys", SimpleNamespace(platform="darwin"),
    )
    monkeypatch.setattr(
        jury_chooser, "sys", SimpleNamespace(platform="darwin"),
    )
    window = desktop.create_desktop_window(
        language="it",
        settings_loader=lambda: [], verify_candidates_loader=lambda: [],
    )
    dialog = None
    try:
        window.show()
        qapp.processEvents()
        flags = window.windowFlags()
        assert not flags & QtCore.Qt.WindowType.FramelessWindowHint
        assert not flags & QtCore.Qt.WindowType.ExpandedClientAreaHint
        assert not flags & QtCore.Qt.WindowType.NoTitleBarBackgroundHint
        assert flags & QtCore.Qt.WindowType.WindowCloseButtonHint
        assert window.findChild(QtWidgets.QFrame, "windowOutline") is None
        assert not hasattr(window, "_atlas_size_grip")
        assert window.findChild(QtWidgets.QToolButton, "windowClose") is None
        assert window.findChild(QtWidgets.QToolButton, "aboutButton") is None
        update_notice = window.findChild(
            QtWidgets.QToolButton, "updateAvailableButton",
        )
        assert update_notice is not None and update_notice.isHidden()
        about_action = window.findChild(QtGui.QAction, "aboutMenuAction")
        assert about_action.menuRole() == QtGui.QAction.MenuRole.AboutRole
        assert about_action.text() == "Informazioni su Callimachus"
        assert window.menuBar().actions()[0].text() == "Callimachus"
        about_action.trigger()
        qapp.processEvents()
        about_dialog = window.findChild(QtWidgets.QDialog, "aboutDialog")
        assert about_dialog is not None and about_dialog.isVisible()
        about_dialog.close()
        brand_header = window.findChild(QtWidgets.QFrame, "brandHeader")
        native_safe = window.windowHandle().safeAreaMargins()
        assert brand_header.height() >= 44
        window._on_version_checked("99.0.0")
        qapp.processEvents()
        assert update_notice.isVisible()
        # Centred in the area the header lays out in, which excludes its 1px
        # bottom border (header.height() would be one pixel taller).
        assert update_notice.mapTo(brand_header, QtCore.QPoint()).y() == (
            brand_header.contentsRect().height() - update_notice.height()
        ) // 2
        assert window.navigation_toggle.width() >= 30
        assert window.brand_logo.mapTo(brand_header, QtCore.QPoint()).x() < brand_header.width() // 2
        toggle_left = window.navigation_toggle.mapTo(
            brand_header, QtCore.QPoint(),
        ).x()
        assert 0 <= toggle_left < 40
        logo = window.brand_logo.mapTo(brand_header, QtCore.QPoint())
        logo_right = logo.x() + window.brand_logo.width()
        logo_pixmap = window.brand_logo.pixmap()
        assert logo_pixmap is not None
        assert logo_pixmap.height() / logo_pixmap.devicePixelRatio() <= 38
        # No version label in the header (the About dialog shows it).
        assert brand_header.findChild(QtWidgets.QLabel, "mutedText") is None
        assert logo_right <= brand_header.width() - 10
        shell = window.centralWidget()
        assert shell.layout().contentsMargins().top() == 8
        window.showFullScreen()
        qapp.processEvents()
        assert shell.layout().contentsMargins().top() == 0
        image = window.brand_logo.pixmap().toImage()
        ink_rows = [y for y in range(image.height()) if any(
            image.pixelColor(x, y).alpha() > 16 for x in range(image.width())
        )]
        dpr = image.devicePixelRatio()
        position = window.brand_logo.mapTo(brand_header, QtCore.QPoint())
        pixmap_top = (window.brand_logo.height() - image.height() / dpr) / 2
        ink_top = position.y() + pixmap_top + min(ink_rows) / dpr
        ink_bottom = position.y() + pixmap_top + (max(ink_rows) + 1) / dpr
        assert abs(ink_top - (brand_header.height() - ink_bottom)) <= 2
        window.showNormal()
        qapp.processEvents()
        assert shell.layout().contentsMargins().top() == 8

        dialog = QtWidgets.QDialog(window)
        dialog.setWindowTitle("Compact navigation")
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(QtWidgets.QLabel("Dialog body", dialog))
        dialog.resize(1000, 360)
        dialog.show()
        qapp.processEvents()
        assert not dialog.windowFlags() & QtCore.Qt.WindowType.ExpandedClientAreaHint
        assert dialog.windowFlags() & QtCore.Qt.WindowType.WindowCloseButtonHint
        assert dialog.findChild(QtWidgets.QFrame, "windowOutline") is None
        back = dialog.findChild(QtWidgets.QToolButton, "windowClose")
        assert back is not None and back.isHidden()
        window.resize(600, 760)
        dialog.resize(600, 360)
        qapp.processEvents()
        heading = dialog.findChild(QtWidgets.QLabel, "sectionTitle")
        assert back.isVisible()
        assert back.property("atlasIcon") == "arrow-left"
        assert back.size() == QtCore.QSize(30, 30)
        assert back.geometry().right() < heading.geometry().left()
        dialog_safe = dialog.windowHandle().safeAreaMargins()
        back_position = back.mapTo(dialog, QtCore.QPoint())
        assert back_position.x() >= 16
        assert back_position.y() >= 16

        window._show_jury_models("jury1", modal_parent=dialog)
        jury_dialog = window.llm_choice_dialog
        qapp.processEvents()
        assert not jury_dialog.windowFlags() & QtCore.Qt.WindowType.FramelessWindowHint
        assert jury_dialog.windowModality() == QtCore.Qt.WindowModality.ApplicationModal
        native_flags = (
            QtCore.Qt.WindowType.WindowCloseButtonHint
            | QtCore.Qt.WindowType.WindowTitleHint
            | QtCore.Qt.WindowType.ExpandedClientAreaHint
            | QtCore.Qt.WindowType.NoTitleBarBackgroundHint
        )
        assert jury_dialog.windowFlags() & native_flags == native_flags
        jury_back = jury_dialog.findChild(
            QtWidgets.QToolButton, "juryChooserClose",
        )
        chooser = window._atlante_jury_chooser
        jury_handle = jury_dialog.windowHandle()
        monkeypatch.setattr(
            jury_handle, "safeAreaMargins", lambda: QtCore.QMargins(0, 32, 0, 0),
        )

        def assert_jury_header_below_native_titlebar():
            safe_top = jury_dialog.windowHandle().safeAreaMargins().top()
            assert chooser.role_controls.isVisible()
            # The redesigned chooser has no sidebar toggle: the title (list level)
            # or the back button (provider page, narrow) leads the header.
            for widget in (chooser.role_controls, chooser.title_label, chooser.back_button):
                if not widget.isVisible():
                    continue
                rect = QtCore.QRect(
                    widget.mapTo(jury_dialog, QtCore.QPoint()), widget.size(),
                )
                assert rect.top() >= max(16, safe_top)
                assert jury_dialog.rect().contains(rect)
                header_rect = QtCore.QRect(
                    widget.mapTo(chooser.header, QtCore.QPoint()), widget.size(),
                )
                assert chooser.header.rect().contains(header_rect)

        jury_dialog.resize(1000, 640)
        qapp.processEvents()
        assert not chooser.narrow
        assert jury_back.isHidden()
        assert_jury_header_below_native_titlebar()
        jury_dialog.resize(320, 760)
        qapp.processEvents()
        assert jury_dialog.width() == 320
        assert chooser.narrow
        # Native macOS window controls close the chooser even when narrow, so
        # there is no redundant close button. The narrow chooser shows one level
        # at a time: the provider list first, then a provider page with a back
        # button that returns to the list.
        assert jury_back.isHidden()
        assert chooser.nav_scroll.isVisible() and chooser.content_scroll.isHidden()
        assert chooser.back_button.isHidden()
        assert_jury_header_below_native_titlebar()
        chooser.show_provider("codex_cli")
        qapp.processEvents()
        assert chooser.content_scroll.isVisible() and chooser.nav_scroll.isHidden()
        assert chooser.content_scroll.width() >= chooser.provider_splitter.width() - 1
        assert chooser.back_button.isVisible()
        back_position = chooser.back_button.mapTo(jury_dialog, QtCore.QPoint())
        assert back_position.x() >= jury_dialog.windowHandle().safeAreaMargins().left()
        assert_jury_header_below_native_titlebar()
        from PySide6.QtTest import QTest
        QTest.mouseClick(chooser.back_button, QtCore.Qt.MouseButton.LeftButton)
        qapp.processEvents()
        assert chooser.nav_scroll.isVisible() and chooser.content_scroll.isHidden()
        assert chooser.back_button.isHidden()
        assert chooser.header_layout.contentsMargins().left() == 16
        assert jury_dialog.windowFlags() & native_flags == native_flags
        assert chooser.close_footer.isVisible()
        jury_dialog.resize(1000, 640)
        qapp.processEvents()
        assert not chooser.narrow
        assert jury_back.isHidden()
        assert jury_back.property("atlasBackButton") is None
        assert_jury_header_below_native_titlebar()
        jury_dialog.reject()
        qapp.processEvents()
        assert jury_dialog.parentWidget() is window
        assert jury_dialog.windowModality() == QtCore.Qt.WindowModality.NonModal
        assert qapp.activeModalWidget() is None
        assert jury_dialog.windowFlags() & native_flags == native_flags
        window._show_jury_models("jury1")
        qapp.processEvents()
        assert qapp.activeModalWidget() is None
        assert jury_dialog.windowModality() == QtCore.Qt.WindowModality.NonModal
        assert_jury_header_below_native_titlebar()
        assert jury_dialog.windowFlags() & native_flags == native_flags
        jury_dialog.reject()
        qapp.processEvents()

    finally:
        if dialog is not None:
            dialog.close()
        window.close()
        qapp.processEvents()


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS uses native window decorations")
def test_main_window_smooth_corners_track_restored_maximized_and_fullscreen_states(qapp):
    from PySide6 import QtCore
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window(settings_loader=lambda: [])
    def assert_corners(rounded=True):
        image = window.grab().toImage()
        ratio = image.devicePixelRatio()
        extent = int(8 * ratio)
        for x0, y0 in ((0, 0), (image.width()-extent, 0),
                       (0, image.height()-extent),
                       (image.width()-extent, image.height()-extent)):
            alphas = [image.pixelColor(x0+x, y0+y).alpha()
                      for y in range(extent) for x in range(extent)]
            if rounded:
                assert 0 in alphas
                assert any(0 < alpha < 255 for alpha in alphas)
                assert 255 in alphas
            else:
                assert all(alpha == 255 for alpha in alphas)
    try:
        window.resize(1100, 760)
        window.showNormal()
        qapp.processEvents()
        restored_geometry = window.geometry()
        outline = window._atlas_window_outline
        assert "border-radius: 6px" in outline.styleSheet()
        window.clearMask()
        window._atlas_window_chrome.update_main_corner_mask(window)
        assert window.mask().isEmpty()
        assert_corners()
        assert window.geometry() == restored_geometry

        window.showMaximized()
        qapp.processEvents()
        assert window.isMaximized()
        assert window.mask().isEmpty()
        assert "border-radius: 0px" in outline.styleSheet()
        assert_corners(False)

        window.showFullScreen()
        qapp.processEvents()
        assert window.isFullScreen()
        assert window.mask().isEmpty()
        assert "border-radius: 0px" in outline.styleSheet()
        assert_corners(False)

        window._apply_theme(True)
        qapp.processEvents()
        assert "border-radius: 0px" in outline.styleSheet()
        assert "border: 2px solid #6b86a6" in outline.styleSheet()

        window.showNormal()
        qapp.processEvents()
        assert window.mask().isEmpty()
        assert_corners()
        assert "border-radius: 6px" in outline.styleSheet()
        assert "border: 2px solid #6b86a6" in outline.styleSheet()

        window._apply_theme(False)
        qapp.processEvents()
        assert "border-radius: 6px" in outline.styleSheet()
        assert "border: 1px solid #aebdce" in outline.styleSheet()

        window.resize(1110, 770)
        qapp.processEvents()
        assert window.mask().isEmpty()
        assert_corners()
    finally:
        window.close()
        qapp.processEvents()


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS uses native window decorations")
def test_dialog_outline_layout_requests_reach_quiescence_after_theme_resize(qapp):
    from PySide6 import QtCore, QtWidgets
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window(settings_loader=lambda: [])
    dialog = QtWidgets.QDialog(window)
    layout = QtWidgets.QVBoxLayout(dialog)
    layout.setContentsMargins(24, 18, 28, 20)
    layout.addWidget(QtWidgets.QLabel("Dialog content", dialog))
    action = QtWidgets.QPushButton("Continue", dialog)
    layout.addWidget(action)
    window._apply_theme(False)
    window.resize(1200, 800)
    dialog.resize(600, 400)
    dialog.show()
    window.show()
    qapp.processEvents()

    def assert_action_inset():
        rect = QtCore.QRect(action.mapTo(dialog, QtCore.QPoint()), action.size())
        expected_margins = (
            (16, 16, 16, 16)
            if window.width() < 700
            else (24, 18, 28, 20)
        )
        assert action.isVisible()
        assert layout.getContentsMargins() == expected_margins
        assert dialog.rect().contains(rect)
        assert rect.left() >= 16
        assert dialog.width() - rect.right() - 1 >= 16
        assert dialog.height() - rect.bottom() - 1 >= 16

    light_style = dialog.styleSheet()
    assert dialog._atlas_window_outline is not None
    light_outline_style = dialog._atlas_window_outline.styleSheet()
    assert "border: 1px solid #aebdce" in light_outline_style
    try:
        assert_action_inset()
        window._apply_theme(True)
        dialog.resize(1200, 400)
        window._apply_theme(True)
        assert_action_inset()
        assert _wait_for_quiet_layout(dialog), (
            "dialog kept posting LayoutRequest events instead of reaching a "
            "100 ms idle interval"
        )
        assert window._dark is True
        assert dialog.styleSheet() != light_style
        assert dialog._atlas_window_outline.styleSheet() != light_outline_style
        image = dialog.grab().toImage()
        edge_points = (
            (image.width() // 2, 0),
            (0, image.height() // 2),
            (image.width() - 1, image.height() // 2),
            (image.width() // 2, image.height() - 1),
        )
        edge_colors = [image.pixelColor(x, y).name() for x, y in edge_points]
        assert edge_colors == ["#6b86a6"] * 4, (
            "dark dialog outline pixels should be visible at the midpoint of "
            f"all four edges; observed {edge_colors}"
        )
        assert "border: 2px solid #6b86a6" in dialog._atlas_window_outline.styleSheet()
        assert "border-radius: 6px" in dialog._atlas_window_outline.styleSheet()

        dialog.resize(600, 400)
        qapp.processEvents()
        assert_action_inset()
        window._apply_theme(False)
        qapp.processEvents()
        assert_action_inset()
        dialog.resize(1200, 400)
        qapp.processEvents()
        assert_action_inset()

        window.showMaximized()
        qapp.processEvents()
        assert window.isMaximized()
        assert "border-radius: 0px" in window._atlas_window_outline.styleSheet()

        window.showNormal()
        qapp.processEvents()
        assert not window.isMaximized()
        assert "border-radius: 6px" in window._atlas_window_outline.styleSheet()
    finally:
        dialog.close()
        window.close()
        qapp.processEvents()


def test_closed_window_no_longer_intercepts_application_events(qapp, monkeypatch):
    from PySide6 import QtCore, QtTest, QtWidgets
    from core.gui.desktop import create_desktop_window
    window = create_desktop_window()
    window.show()
    qapp.processEvents()
    help_button = window.findChild(QtWidgets.QToolButton, "inlineHelp")
    assert help_button is not None and help_button.toolTip()
    calls = []
    monkeypatch.setattr(QtWidgets.QToolTip, "showText", lambda *_args: calls.append(True))
    QtTest.QTest.mouseClick(help_button, QtCore.Qt.MouseButton.LeftButton)
    assert calls
    calls.clear()
    window.close()
    qapp.processEvents()
    QtTest.QTest.mouseClick(help_button, QtCore.Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert not calls


def test_native_frame_style_keeps_qt_window_visible_and_adds_windows_controls():
    from core.gui.platforms.window_frame.windows import (
        _WS_CAPTION,
        _WS_MAXIMIZEBOX,
        _WS_MINIMIZEBOX,
        _WS_POPUP,
        _WS_SYSMENU,
        _WS_THICKFRAME,
        _native_frame_style,
    )

    visible = 0x10000000
    style = _native_frame_style(_WS_POPUP | visible | 0x00000008)

    assert style & visible
    assert style & 0x00000008
    assert not style & _WS_POPUP
    assert style & (
        _WS_CAPTION
        | _WS_THICKFRAME
        | _WS_SYSMENU
        | _WS_MINIMIZEBOX
        | _WS_MAXIMIZEBOX
    ) == (
        _WS_CAPTION
        | _WS_THICKFRAME
        | _WS_SYSMENU
        | _WS_MINIMIZEBOX
        | _WS_MAXIMIZEBOX
    )


def test_windows_frame_helper_applies_styles_and_notifies_windows():
    from core.gui.platforms.window_frame.windows import (
        _WS_POPUP,
        _apply_windows_frame,
    )

    user32 = Mock()
    user32.GetWindowLongPtrW.return_value = _WS_POPUP | 0x10000000
    user32.SetWindowPos.return_value = 1

    class Target:
        def winId(self):
            return 42

    assert _apply_windows_frame(
        Target(), user32=user32, platform_name="win32"
    )

    style_call = user32.SetWindowLongPtrW.call_args.args
    assert style_call[1] == -16
    assert style_call[2] & 0x10000000
    assert not style_call[2] & _WS_POPUP
    assert user32.SetWindowPos.call_args.args[-1] & 0x0020


def test_maximized_nccalcsize_uses_monitor_work_area_in_native_pixels():
    from ctypes import wintypes
    from core.gui.platforms.window_frame.windows import (
        _MonitorInfo,
        _NccalcsizeParams,
        _native_message_hwnd,
        _set_maximized_work_area,
    )

    params = _NccalcsizeParams()
    params.rgrc[0].left = -8
    params.rgrc[0].top = -8
    params.rgrc[0].right = 1928
    params.rgrc[0].bottom = 1088
    user32 = Mock()
    user32.IsZoomed.return_value = 1
    user32.MonitorFromWindow.return_value = 73

    def get_monitor_info(_monitor, info_pointer):
        monitor_info = ctypes.cast(
            info_pointer, ctypes.POINTER(_MonitorInfo)
        ).contents
        monitor_info.rcWork.left = -1600
        monitor_info.rcWork.top = 40
        monitor_info.rcWork.right = 320
        monitor_info.rcWork.bottom = 1120
        return 1

    user32.GetMonitorInfoW.side_effect = get_monitor_info
    message = wintypes.MSG()
    message.hWnd = 42
    message.wParam = 1
    message.lParam = ctypes.addressof(params)

    assert _native_message_hwnd(message) == 42
    assert _set_maximized_work_area(message, user32=user32)
    assert (
        params.rgrc[0].left,
        params.rgrc[0].top,
        params.rgrc[0].right,
        params.rgrc[0].bottom,
    ) == (-1600, 40, 320, 1120)


def test_native_frame_filter_uses_cached_hwnd_without_reentering_winid(qapp, monkeypatch):
    from ctypes import wintypes
    from PySide6 import QtWidgets
    from core.gui.desktop import create_desktop_window
    import core.gui.platforms.window_frame.windows as windows_frame

    window = create_desktop_window(
        settings_loader=lambda: [], verify_candidates_loader=lambda: []
    )
    chrome = window._atlas_window_chrome
    header = window.findChild(QtWidgets.QFrame, "brandHeader")
    assert header is not None

    win_id_calls = []
    handled_hwnds = []
    monkeypatch.setattr(
        window,
        "winId",
        lambda: win_id_calls.append(4242) or 4242,
    )
    monkeypatch.setattr(windows_frame, "_apply_windows_frame", lambda _target: True)
    monkeypatch.setattr(
        windows_frame,
        "_set_maximized_work_area",
        lambda message: handled_hwnds.append(int(message.hWnd or 0)) or True,
    )

    try:
        chrome.install_windows_frame(window, header)
        assert win_id_calls == [4242]
        native_filter = chrome.native_event_filter
        assert native_filter is not None

        def unexpected_win_id_call():
            raise AssertionError("native event handling must use the cached HWND")

        monkeypatch.setattr(window, "winId", unexpected_win_id_call)

        message = wintypes.MSG()
        message.hWnd = 4242
        message.message = 0x0083  # WM_NCCALCSIZE
        assert native_filter.nativeEventFilter(
            b"windows_generic_MSG", ctypes.addressof(message)
        ) == (True, 0)
        assert handled_hwnds == [4242]

        wrong_window_message = wintypes.MSG()
        wrong_window_message.hWnd = 4243
        wrong_window_message.message = 0x0083
        assert native_filter.nativeEventFilter(
            b"windows_generic_MSG", ctypes.addressof(wrong_window_message)
        ) == (False, 0)
        assert handled_hwnds == [4242]

        window.close()
        qapp.processEvents()
        assert chrome.native_event_filter is None
    finally:
        if chrome.native_event_filter is not None:
            chrome.uninstall()
        window.close()
        qapp.processEvents()


def test_windows_hit_test_exposes_header_and_resize_edges_but_keeps_controls_client(qapp):
    from PySide6 import QtCore, QtWidgets
    from core.gui.platforms.window_frame.windows import (
        _HTCAPTION,
        _HTCLIENT,
        _HTTOPLEFT,
        _windows_hit_test,
    )

    window = QtWidgets.QWidget()
    window.resize(120, 100)
    header = QtWidgets.QFrame(window)
    header.setGeometry(10, 10, 100, 28)
    control = QtWidgets.QToolButton(header)
    control.setGeometry(65, 2, 30, 24)
    window.show()
    qapp.processEvents()
    try:
        header_point = window.mapToGlobal(QtCore.QPoint(35, 20))
        control_point = control.mapToGlobal(control.rect().center())
        corner_point = window.mapToGlobal(QtCore.QPoint(0, 0))
        body_point = window.mapToGlobal(QtCore.QPoint(50, 60))

        assert _windows_hit_test(
            window, header, header_point, QtCore, QtWidgets
        ) == _HTCAPTION
        assert _windows_hit_test(
            window, header, control_point, QtCore, QtWidgets
        ) == _HTCLIENT
        assert _windows_hit_test(
            window, header, corner_point, QtCore, QtWidgets
        ) == _HTTOPLEFT
        assert _windows_hit_test(
            window, header, body_point, QtCore, QtWidgets
        ) == _HTCLIENT
    finally:
        window.close()


def test_qt_resize_edges_follow_window_geometry_and_resizable_axes(qapp, monkeypatch):
    from PySide6 import QtCore, QtWidgets
    from core.gui.platforms.window_frame import linux as linux_frame

    _qt_resize_edges = linux_frame._qt_resize_edges

    window = QtWidgets.QWidget()
    window.resize(120, 100)
    window.setMinimumSize(60, 50)
    window.show()
    qapp.processEvents()
    try:
        left_top = QtCore.Qt.Edge.LeftEdge | QtCore.Qt.Edge.TopEdge
        assert _qt_resize_edges(window, QtCore.QPoint(0, 0), QtCore) == left_top
        assert (
            _qt_resize_edges(window, QtCore.QPoint(0, 50), QtCore)
            == QtCore.Qt.Edge.LeftEdge
        )
        assert (
            _qt_resize_edges(window, QtCore.QPoint(119, 50), QtCore)
            == QtCore.Qt.Edge.RightEdge
        )
        assert (
            _qt_resize_edges(window, QtCore.QPoint(60, 0), QtCore)
            == QtCore.Qt.Edge.TopEdge
        )
        assert _qt_resize_edges(window, QtCore.QPoint(60, 50), QtCore) is None
        assert _qt_resize_edges(window, QtCore.QPoint(120, 50), QtCore) is None
        with monkeypatch.context() as platform:
            platform.setattr(linux_frame.sys, "platform", "linux")
            assert _qt_resize_edges(window, QtCore.QPoint(11, 50), QtCore) == QtCore.Qt.Edge.LeftEdge
            assert _qt_resize_edges(window, QtCore.QPoint(12, 50), QtCore) is None
        with monkeypatch.context() as platform:
            platform.setattr(linux_frame.sys, "platform", "win32")
            assert _qt_resize_edges(window, QtCore.QPoint(11, 50), QtCore) is None

        window.showMaximized()
        qapp.processEvents()
        assert _qt_resize_edges(window, QtCore.QPoint(0, 0), QtCore) is None
        window.showFullScreen()
        qapp.processEvents()
        assert _qt_resize_edges(window, QtCore.QPoint(0, 0), QtCore) is None

        window.showNormal()
        window.setMinimumSize(120, 100)
        window.setMaximumSize(120, 500)
        assert _qt_resize_edges(window, QtCore.QPoint(0, 50), QtCore) is None
        assert (
            _qt_resize_edges(window, QtCore.QPoint(0, 0), QtCore)
            == QtCore.Qt.Edge.TopEdge
        )

        window.setFixedSize(120, 100)
        assert _qt_resize_edges(window, QtCore.QPoint(0, 0), QtCore) is None
    finally:
        window.close()


@pytest.mark.skipif(
    sys.platform != "linux", reason="requires Linux window resize routing"
)
def test_linux_resize_events_route_owned_edges_and_leave_controls_and_other_windows(
    qapp, monkeypatch,
):
    from PySide6 import QtCore, QtGui, QtWidgets
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window(
        settings_loader=lambda: [], verify_candidates_loader=lambda: []
    )
    window.resize(960, 640)
    window.show()
    qapp.processEvents()
    handle = window.windowHandle()
    assert handle is not None
    requested = []
    monkeypatch.setattr(
        handle,
        "startSystemResize",
        lambda edges: requested.append(edges) or True,
    )

    def send_mouse(receiver, kind, local_pos, button, buttons):
        global_pos = receiver.mapToGlobal(local_pos.toPoint())
        event = QtGui.QMouseEvent(
            kind,
            local_pos,
            local_pos,
            QtCore.QPointF(global_pos),
            button,
            buttons,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        qapp.sendEvent(receiver, event)

    unmanaged = QtWidgets.QWidget(window, QtCore.Qt.WindowType.Window)
    unmanaged.resize(240, 160)
    unmanaged.show()
    foreign = QtWidgets.QWidget()
    foreign.resize(240, 160)
    foreign.show()
    button = QtWidgets.QToolButton(window)
    button.setGeometry(0, 170, 42, 36)
    button.show()
    button.raise_()
    clicked = []
    button.clicked.connect(lambda: clicked.append(True))
    qapp.processEvents()

    try:
        send_mouse(
            window,
            QtCore.QEvent.Type.MouseButtonPress,
            QtCore.QPointF(0, window.height() // 2),
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.MouseButton.LeftButton,
        )
        assert requested == [QtCore.Qt.Edge.LeftEdge]

        requested.clear()
        button_pos = QtCore.QPointF(2, button.height() // 2)
        send_mouse(
            button,
            QtCore.QEvent.Type.MouseButtonPress,
            button_pos,
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.MouseButton.LeftButton,
        )
        send_mouse(
            button,
            QtCore.QEvent.Type.MouseButtonRelease,
            button_pos,
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.MouseButton.NoButton,
        )
        assert requested == []
        assert clicked == [True]

        for other_window in (unmanaged, foreign):
            send_mouse(
                other_window,
                QtCore.QEvent.Type.MouseButtonPress,
                QtCore.QPointF(0, other_window.height() // 2),
                QtCore.Qt.MouseButton.LeftButton,
                QtCore.Qt.MouseButton.LeftButton,
            )
            assert requested == []
    finally:
        foreign.close()
        unmanaged.close()
        window.close()
        qapp.processEvents()


@pytest.mark.skipif(
    sys.platform != "linux", reason="requires Linux window presentation"
)
def test_linux_main_window_outline_is_visible_in_light_and_dark_themes(qapp):
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window(settings_loader=lambda: [])
    window.resize(1000, 700)
    window.show()
    qapp.processEvents()
    try:
        for dark, expected in ((False, "#aebdce"), (True, "#6b86a6")):
            window._apply_theme(dark)
            qapp.processEvents()
            image = window.grab().toImage()
            edge_pixels = (
                image.pixelColor(image.width() // 2, 0).name(),
                image.pixelColor(0, image.height() // 2).name(),
                image.pixelColor(image.width() - 1, image.height() // 2).name(),
                image.pixelColor(image.width() // 2, image.height() - 1).name(),
            )
            assert edge_pixels == (expected,) * 4
    finally:
        window.close()
        qapp.processEvents()


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS uses native window decorations")
def test_static_message_box_keeps_one_header_and_full_outline_until_destroyed(qapp):
    from PySide6 import QtCore, QtWidgets
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window()
    window.show()
    qapp.processEvents()
    observed = []
    timed_out = []
    watchdog = QtCore.QTimer(window)
    watchdog.setSingleShot(True)

    def expire():
        timed_out.append(True)
        for dialog in window.findChildren(QtWidgets.QMessageBox):
            dialog.done(int(QtWidgets.QMessageBox.StandardButton.No))

    watchdog.timeout.connect(expire)

    def inspect():
        dialog = next((item for item in window.findChildren(QtWidgets.QMessageBox)
                       if item.isVisible() and item.text() == "Restart the application?"), None)
        if dialog is None:
            if not timed_out:
                QtCore.QTimer.singleShot(10, window, inspect)
            return
        # Found: from here the inspection itself always closes the dialog.
        watchdog.stop()
        try:
            samples = []
            for dark, width in ((True, 640), (False, 1000), (True, 640)):
                window._apply_theme(dark)
                dialog.resize(width, max(360, dialog.height()))
                qapp.processEvents()
                quiescent = _wait_for_quiet_layout(dialog)
                buttons = dialog.buttons()
                button_insets = []
                for button in buttons:
                    rect = QtCore.QRect(
                        button.mapTo(dialog, QtCore.QPoint()), button.size(),
                    )
                    button_insets.append((
                        rect.left(), dialog.width() - rect.right() - 1,
                        dialog.height() - rect.bottom() - 1,
                    ))
                close_button = dialog.findChild(QtWidgets.QToolButton, "windowClose")
                close_rect = QtCore.QRect(
                    close_button.mapTo(dialog, QtCore.QPoint()), close_button.size(),
                ) if close_button is not None else QtCore.QRect()
                samples.append((
                    dark, width, dialog.width(), quiescent,
                    tuple(button_insets),
                    min(close_rect.left(), dialog.width() - close_rect.right() - 1)
                    if close_button is not None else -1,
                ))
            headers = dialog.findChildren(QtWidgets.QFrame, "dialogTitleBar")
            outlines = dialog.findChildren(QtWidgets.QFrame, "windowOutline")
            observed.append((
                len(headers), len(outlines),
                dialog.layout().menuBar() is headers[0] if headers else False,
                outlines[0].geometry() == dialog.rect() if outlines else False,
                tuple(samples),
            ))
        finally:
            dialog.done(int(QtWidgets.QMessageBox.StandardButton.No))

    try:
        watchdog.start(_WAIT_LIMIT_SECONDS * 1000)
        QtCore.QTimer.singleShot(30, window, inspect)
        QtWidgets.QMessageBox.question(window, "Restart", "Restart the application?")
        watchdog.stop()
        qapp.processEvents()
        assert not timed_out, "confirmation dialog did not become inspectable"
        assert len(observed) == 1
        headers, outlines, menu_attached, outline_covers, samples = observed[0]
        assert (headers, outlines, menu_attached, outline_covers) == (1, 1, True, True)
        assert [sample[:2] for sample in samples] == [
            (True, 640), (False, 1000), (True, 640),
        ]
        assert all(sample[3] for sample in samples), samples
        assert all(
            sample[4]
            and all(min(left, right) >= 16 and bottom >= 16
                    for left, right, bottom in sample[4])
            and sample[5] >= 16
            for sample in samples
        ), samples
        assert not any(isinstance(dialog, QtWidgets.QMessageBox)
                       for dialog in window._atlas_window_chrome.managed)
    finally:
        watchdog.stop()
        window.close()


@pytest.mark.parametrize(("language", "keep_label"), [
    ("en", "Keep editing"),
    ("it", "Continua a modificare"),
])
@pytest.mark.parametrize(("dark", "font_size", "window_width", "native_macos"), [
    (False, 16, 1000, True),
    (True, 18, 1000, True),
    (False, 18, 360, True),
    (True, 16, 360, True),
    (False, 22, 540, False),
])
def test_settings_confirmation_refits_after_late_style_change(
    qapp, monkeypatch, language, keep_label, dark, font_size, window_width, native_macos,
):
    if sys.platform == "darwin" and not native_macos:
        pytest.skip("macOS never builds the application-drawn window chrome (no size grip)")
    from PySide6 import QtCore, QtTest, QtWidgets
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window(
        language=language,
        settings_loader=lambda: [],
    )
    qt_callback_errors = []
    monkeypatch.setattr(
        sys,
        "excepthook",
        lambda error_type, error, _traceback: qt_callback_errors.append(
            f"{error_type.__name__}: {error}"
        ),
    )
    window._font_size = 16
    window.resize(window_width, 720)
    window._apply_theme(not dark)
    chrome = window._atlas_window_chrome
    monkeypatch.setattr(chrome, "native_macos", native_macos)
    original_fit = chrome.fit_native_message
    fit_calls = []
    exiting = not native_macos

    def fit_at_requested_width(target):
        fit_calls.append(window._font_size)
        actual_width = window.width
        window.width = lambda: min(actual_width(), window_width)
        try:
            return original_fit(target)
        finally:
            window.width = actual_width

    monkeypatch.setattr(chrome, "fit_native_message", fit_at_requested_width)
    window.show()
    qapp.processEvents()

    observed = {}
    watchdog = QtCore.QTimer(window)
    watchdog.setSingleShot(True)

    def dismiss_visible_prompt():
        observed.setdefault("error", "settings confirmation was left open")
        active = qapp.activeModalWidget()
        if isinstance(active, QtWidgets.QMessageBox):
            active.reject()
            return
        for candidate in window.findChildren(QtWidgets.QMessageBox):
            if candidate.isVisible():
                candidate.reject()
                return

    watchdog.timeout.connect(dismiss_visible_prompt)

    def inspect_and_keep_editing():
        prompt = qapp.activeModalWidget()
        if not isinstance(prompt, QtWidgets.QMessageBox):
            prompt = next((
                candidate for candidate in window.findChildren(QtWidgets.QMessageBox)
                if candidate.isVisible()
            ), None)
        if not isinstance(prompt, QtWidgets.QMessageBox):
            if "error" not in observed:
                QtCore.QTimer.singleShot(10, window, inspect_and_keep_editing)
            return
        # The nested event processing below must not let the watchdog reject the
        # prompt under inspection; it returns only for the closing click.
        watchdog.stop()
        buttons = {}
        try:
            by_name = {
                "primaryButton": "save", "dangerButton": "discard",
                "settingsKeepEditing": "keep",
            }
            for button in prompt.buttons():
                if button.objectName() in by_name:
                    buttons[by_name[button.objectName()]] = button
            if set(buttons) != {"save", "discard", "keep"}:
                raise AssertionError("confirmation choices were not available")

            # Let the first polished layout settle, then change the global
            # theme/font and require a second deferred fit.
            qapp.processEvents()
            initial_fit_count = len(fit_calls)
            assert initial_fit_count >= 1
            window._font_size = font_size
            window._apply_theme(dark)
            qapp.processEvents()
            qapp.processEvents()
            assert len(fit_calls) > initial_fit_count
            assert fit_calls[-1] == font_size

            dpr_change = getattr(
                QtCore.QEvent.Type, "DevicePixelRatioChange", None,
            )
            if dpr_change is not None:
                fit_count_before_dpr_change = len(fit_calls)
                qapp.sendEvent(prompt, QtCore.QEvent(dpr_change))
                qapp.processEvents()
                assert len(fit_calls) > fit_count_before_dpr_change
                assert fit_calls[-1] == font_size

            assert buttons["save"].objectName() == "primaryButton"
            assert buttons["discard"].objectName() == "dangerButton"
            # QMessageBox::setWindowTitle is a no-op on macOS (platform guidelines).
            expected_title = "Modifiche non salvate" if language == "it" else "Unsaved changes"
            assert prompt.windowTitle() == ("" if sys.platform == "darwin" else expected_title)
            assert buttons["save"].text() == {
                ("it", True): "Salva ed esci", ("it", False): "Salva modifiche",
                ("en", True): "Save and exit", ("en", False): "Save changes",
            }[language, exiting]
            assert buttons["keep"].text() == keep_label
            assert prompt.defaultButton() is buttons["keep"]
            assert prompt.escapeButton() is buttons["keep"]
            native_flags = (
                QtCore.Qt.WindowType.WindowTitleHint
                | QtCore.Qt.WindowType.WindowCloseButtonHint
            )
            if native_macos:
                assert prompt.windowFlags() & native_flags == native_flags
                assert not prompt.windowFlags() & QtCore.Qt.WindowType.FramelessWindowHint
                assert prompt.findChild(QtWidgets.QFrame, "dialogTitleBar") is None
                assert prompt.findChild(QtWidgets.QFrame, "windowOutline") is None
            else:
                assert prompt.findChild(QtWidgets.QFrame, "dialogTitleBar") is not None

            button_box = prompt.findChild(
                QtWidgets.QDialogButtonBox, "qt_msgbox_buttonbox",
            )
            assert button_box is not None
            body = prompt.findChild(QtWidgets.QLabel, "qt_msgbox_informativelabel")
            assert body is not None and body.isVisible() and body.wordWrap()
            assert body.height() >= body.heightForWidth(body.width()) > 0
            if window_width <= 360:
                assert button_box.orientation() == QtCore.Qt.Orientation.Vertical
            elif button_box.orientation() == QtCore.Qt.Orientation.Horizontal:
                margins = prompt.layout().getContentsMargins()
                assert button_box.sizeHint().width() <= (
                    prompt.width() - margins[0] - margins[2]
                )
            for button in buttons.values():
                rect = QtCore.QRect(
                    button.mapTo(prompt, QtCore.QPoint()), button.size(),
                )
                assert rect.left() >= 16
                assert prompt.width() - rect.right() - 1 >= 16
                assert button.width() >= max(
                    button.sizeHint().width(),
                    button.minimumSizeHint().width(),
                )
                assert button.fontMetrics().horizontalAdvance(button.text()) <= button.width()
            observed["checked"] = True
            watchdog.start(_WAIT_LIMIT_SECONDS * 1000)
            QtTest.QTest.mouseClick(
                buttons["keep"], QtCore.Qt.MouseButton.LeftButton,
            )
        except Exception as exc:
            observed["error"] = repr(exc)
            prompt.reject()

    watchdog.start(_WAIT_LIMIT_SECONDS * 1000)
    QtCore.QTimer.singleShot(0, window, inspect_and_keep_editing)
    try:
        assert window._confirm_settings_changes(exiting=exiting) == "cancel"
        watchdog.stop()
        assert "error" not in observed, observed.get("error")
        assert observed.get("checked") is True
        assert not qt_callback_errors, qt_callback_errors
    finally:
        watchdog.stop()
        window.close()
        qapp.processEvents()


def test_main_logo_has_inset_only_when_hamburger_is_hidden(qapp):
    from core.gui.desktop import create_desktop_window

    window = create_desktop_window(settings_loader=lambda: [])
    try:
        window.resize(1400, 900)
        window.show()
        _wait_for_navigation(window, mode="docked")
        assert window.navigation_toggle.isHidden()
        assert window.brand_logo.contentsMargins().left() == 12
        assert window.brand_logo.width() == 192
        window.resize(600, 600)
        _wait_for_navigation(window, mode="overlay")
        assert not window.navigation_toggle.isHidden()
        assert window.brand_logo.contentsMargins().left() == 0
        assert window.brand_logo.width() == 180
    finally:
        window.close()
        qapp.processEvents()


def test_windows_drawer_routes_moved_toggle_and_outside_header_to_qt(qapp):
    from PySide6 import QtCore, QtTest, QtWidgets
    from core.gui.desktop import create_desktop_window
    from core.gui.platforms.window_frame.windows import (
        _HTCAPTION, _HTCLIENT, _HTTOPLEFT, _windows_hit_test,
    )

    window = create_desktop_window(settings_loader=lambda: [])
    window.resize(600, 700)
    window.show()
    _wait_for_navigation(window, mode="overlay")
    controller = window._atlas_navigation_controller
    header = window.findChild(QtWidgets.QFrame, "brandHeader")
    button = window.navigation_toggle
    try:
        assert controller.is_overlay and not controller._open
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        _wait_for_navigation(window, mode="overlay", opened=True)
        assert controller.overlay.isVisible() and controller._open
        assert not header.isAncestorOf(button)
        moved_point = button.mapToGlobal(button.rect().center())
        assert _windows_hit_test(window, header, moved_point, QtCore, QtWidgets) == _HTCLIENT
        # The drawer covers the normal draggable header and moves its toggle.
        # Both repeated-toggle and outside-header presses must remain client
        # events, so Windows cannot turn them into a titlebar drag.
        outside_local = QtCore.QPoint(controller.overlay.geometry().right() + 4,
            header.mapTo(window, QtCore.QPoint()).y() + header.height() // 2)
        outside_global = window.mapToGlobal(outside_local)
        assert not controller.overlay.geometry().contains(outside_local)
        assert _windows_hit_test(window, header, outside_global, QtCore, QtWidgets) == _HTCLIENT
        corner = window.mapToGlobal(QtCore.QPoint())
        assert _windows_hit_test(window, header, corner, QtCore, QtWidgets) == _HTTOPLEFT

        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        _wait_for_navigation(window, mode="overlay", opened=False)
        assert not controller.overlay.isVisible() and not controller._open
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        _wait_for_navigation(window, mode="overlay", opened=True)
        assert controller._open
        QtTest.QTest.mouseClick(header, QtCore.Qt.MouseButton.LeftButton,
            pos=header.mapFromGlobal(outside_global))
        _wait_for_navigation(window, mode="overlay", opened=False)
        assert not controller.overlay.isVisible() and not controller._open
        assert _windows_hit_test(window, header, outside_global, QtCore, QtWidgets) == _HTCAPTION

        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        _wait_for_navigation(window, mode="overlay", opened=True)
        assert controller._open
        QtTest.QTest.mouseClick(window, QtCore.Qt.MouseButton.LeftButton,
            pos=QtCore.QPoint(window.width() - 20, window.height() // 2))
        _wait_for_navigation(window, mode="overlay", opened=False)
        assert not controller._open and not controller.overlay.isVisible()
    finally:
        window.close()
        qapp.processEvents()
