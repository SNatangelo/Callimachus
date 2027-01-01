# tests/test_startup_splash_gui_optional.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from core.gui.startup_splash import run_with_splash


@pytest.fixture(autouse=True)
def _isolated_splash_preferences(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    from PySide6 import QtCore

    settings_type = QtCore.QSettings

    class IsolatedQSettings(settings_type):
        def __init__(self, *args):
            if args == ("Callimachus", "Callimachus"):
                super().__init__(str(tmp_path / "callimachus.ini"), settings_type.Format.IniFormat)
            else:
                super().__init__(*args)

    monkeypatch.setattr(QtCore, "QSettings", IsolatedQSettings)
    yield
    app = QtCore.QCoreApplication.instance()
    if app is not None:
        # Qt stays "quitting" after these tests, and every later dialog would close
        # at once. Only the end of a complete event loop clears that.
        app.processEvents()
        QtCore.QTimer.singleShot(0, app.quit)
        app.exec()


def _application(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_native_chrome_and_splash_use_packaged_blue_mark(monkeypatch):
    app = _application(monkeypatch)
    previous_app_icon = app.windowIcon()
    from PySide6 import QtCore, QtGui, QtWidgets
    from core.gui.guided_fetch import _callimachus_icon
    from core.gui.startup_splash import _create_splash

    chrome_icon = _callimachus_icon(QtCore, QtGui)
    splash = _create_splash(QtCore, QtGui, QtWidgets)
    try:
        splash_icon = splash.windowIcon()
        for icon in (chrome_icon, splash_icon, app.windowIcon()):
            assert not icon.isNull()
            image = icon.pixmap(96, 96).toImage().convertToFormat(
                QtGui.QImage.Format.Format_RGBA8888
            )
            blue_pixels = 0
            white_pixels = 0
            for y in range(image.height()):
                for x in range(image.width()):
                    color = image.pixelColor(x, y)
                    if color.alpha() > 200 and color.blue() > 100 and color.blue() > color.red() * 1.3:
                        blue_pixels += 1
                    if color.alpha() > 200 and color.red() > 220 and color.green() > 220 and color.blue() > 220:
                        white_pixels += 1
            assert blue_pixels > 100
            assert white_pixels > 5
        assert chrome_icon.pixmap(96, 96).toImage() == splash_icon.pixmap(96, 96).toImage()
    finally:
        splash.close()
        app.setWindowIcon(previous_app_icon)


@pytest.mark.parametrize(
    ("dark", "surface", "logo_name", "accent", "active_glyph"),
    [
        (False, "#ffffff", "logo.png", "#175fe6", "#11183c"),
        (True, "#182330", "logo-dark.png", "#7ab4ff", "#e6edf6"),
    ],
)
@pytest.mark.skipif(sys.platform == "darwin", reason="macOS uses the native traffic-light close control")
def test_splash_uses_saved_theme_and_atlante_close_glyph(
    monkeypatch, tmp_path, dark, surface, logo_name, accent, active_glyph
):
    app = _application(monkeypatch)
    from PySide6 import QtCore, QtGui, QtWidgets
    from core.gui.startup_splash import _create_splash

    settings_type = QtCore.QSettings

    def settings_factory(*_args, **_kwargs):
        return settings_type(
            str(tmp_path / "splash-preferences.ini"),
            settings_type.Format.IniFormat,
        )

    monkeypatch.setattr(QtCore, "QSettings", settings_factory)
    settings_factory().setValue("dark_theme", dark)
    previous_app_icon = app.windowIcon()
    splash = _create_splash(QtCore, QtGui, QtWidgets)
    try:
        close_button = splash.close_button
        assert splash.property("darkTheme") is dark
        assert close_button.objectName() == "startupSplashClose"
        assert close_button.accessibleName() == "Close startup splash"
        assert close_button.size() == QtCore.QSize(30, 30)
        assert not close_button.icon().isNull()
        splash.show()
        app.processEvents()
        assert splash.mask().isEmpty()
        image = splash.grab().toImage()
        extent = int(9 * image.devicePixelRatio())
        alphas = [image.pixelColor(x, y).alpha()
                  for x in range(extent) for y in range(extent)]
        assert image.pixelColor(0, 0).alpha() == 0
        assert any(0 < alpha < 255 for alpha in alphas)
        assert image.pixelColor(extent, extent).alpha() == 255
        assert image.pixelColor(extent, extent).name() == surface
        close_top = close_button.mapTo(splash, QtCore.QPoint())
        assert close_top.y() <= 1
        assert splash.width() - close_top.x() - close_button.width() <= 1
        logo_label = splash.findChild(QtWidgets.QLabel, "startupLogo")
        expected_logo = QtGui.QPixmap(
            str(Path(__file__).resolve().parents[1] / "core" / "gui" / "assets" / logo_name)
        ).scaled(
            270,
            106,
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )
        expected_image = expected_logo.toImage()
        visible_pixels = [
            (x, y)
            for y in range(expected_image.height())
            for x in range(expected_image.width())
            if expected_image.pixelColor(x, y).alpha() > 0
        ]
        left = min(x for x, _y in visible_pixels)
        right = max(x for x, _y in visible_pixels)
        top = min(y for _x, y in visible_pixels)
        bottom = max(y for _x, y in visible_pixels)
        expected_visible_logo = expected_logo.copy(
            QtCore.QRect(left, top, right - left + 1, bottom - top + 1)
        )
        logo_pixmap = logo_label.pixmap()
        assert logo_pixmap.toImage() == expected_visible_logo.toImage()

        visible_image = logo_pixmap.toImage()
        visible_points = [
            (x, y)
            for y in range(visible_image.height())
            for x in range(visible_image.width())
            if visible_image.pixelColor(x, y).alpha() > 0
        ]
        pixmap_top_left = logo_label.mapTo(
            splash,
            QtCore.QPoint(
                (logo_label.width() - logo_pixmap.width()) // 2,
                (logo_label.height() - logo_pixmap.height()) // 2,
            ),
        )
        ink_center_x = pixmap_top_left.x() + (
            min(x for x, _y in visible_points) + max(x for x, _y in visible_points)
        ) / 2
        ink_center_y = pixmap_top_left.y() + (
            min(y for _x, y in visible_points) + max(y for _x, y in visible_points)
        ) / 2
        assert abs(ink_center_x - splash.width() / 2) <= 1
        assert abs(ink_center_y - splash.height() / 2) <= 1
        close_image = close_button.icon().pixmap(QtCore.QSize(18, 18)).toImage()
        assert any(
            close_image.pixelColor(x, y).name().lower() == accent
            for y in range(close_image.height())
            for x in range(close_image.width())
        )
        active_glyph_image = close_button._active_glyph.pixmap(
            QtCore.QSize(18, 18)
        ).toImage()
        assert any(
            active_glyph_image.pixelColor(x, y).name().lower() == active_glyph
            for y in range(active_glyph_image.height())
            for x in range(active_glyph_image.width())
        )
        high_dpi_icon = close_button.icon().pixmap(QtCore.QSize(18, 18), 2.0)
        assert high_dpi_icon.size() == QtCore.QSize(36, 36)
        assert high_dpi_icon.devicePixelRatioF() == 2.0

        # The explicit QImage render below has DPR 1, unlike the screen's
        # default icon pixmap. Compare masks in the same coordinate space.
        icon_pixels = close_button.icon().pixmap(QtCore.QSize(18, 18), 1.0).toImage()
        expected_glyph = {
            (x + 6, y + 6)
            for y in range(icon_pixels.height())
            for x in range(icon_pixels.width())
            if icon_pixels.pixelColor(x, y).alpha() > 0
        }

        def rendered_close_button(*, hovered=False, pressed=False, focused=False):
            monkeypatch.setattr(close_button, "underMouse", lambda: hovered)
            monkeypatch.setattr(close_button, "isDown", lambda: pressed)
            monkeypatch.setattr(close_button, "hasFocus", lambda: focused)
            capture = QtGui.QImage(
                close_button.size(), QtGui.QImage.Format.Format_ARGB32_Premultiplied
            )
            capture.fill(QtGui.QColor(surface))
            painter = QtGui.QPainter(capture)
            close_button.render(
                painter,
                QtCore.QPoint(),
                QtGui.QRegion(),
                QtWidgets.QWidget.RenderFlag.DrawChildren,
            )
            painter.end()
            return capture

        def painted_pixels(image):
            return {
                (x, y)
                for y in range(image.height())
                for x in range(image.width())
                if image.pixelColor(x, y).name().lower() != surface
            }

        normal_image = rendered_close_button()
        assert painted_pixels(normal_image) == expected_glyph

        hover_image = rendered_close_button(hovered=True)
        assert painted_pixels(hover_image) == expected_glyph
        assert any(
            hover_image.pixelColor(x, y) != normal_image.pixelColor(x, y)
            for x, y in expected_glyph
        )

        focus_image = rendered_close_button(focused=True)
        assert painted_pixels(focus_image) == expected_glyph
        assert all(
            focus_image.pixelColor(x, y) == hover_image.pixelColor(x, y)
            for x, y in expected_glyph
        )

        pressed_image = rendered_close_button(pressed=True)
        assert painted_pixels(pressed_image) == expected_glyph
        assert all(
            pressed_image.pixelColor(x, y) == hover_image.pixelColor(x, y)
            for x, y in expected_glyph
        )
    finally:
        splash.close_programmatically()
        app.setWindowIcon(previous_app_icon)


def test_splash_has_no_duplicate_top_left_caption(monkeypatch):
    app = _application(monkeypatch)
    from PySide6 import QtCore, QtGui, QtWidgets
    from core.gui.startup_splash import _create_splash

    splash = _create_splash(QtCore, QtGui, QtWidgets)
    try:
        splash.show()
        app.processEvents()
        assert splash.findChild(QtWidgets.QLabel, "startupTitle") is None
        assert splash.findChild(QtWidgets.QLabel, "startupLogo") is not None
        if sys.platform == "darwin":
            assert splash.close_button is None
            assert splash.findChild(QtWidgets.QPushButton, "startupSplashClose") is None
            assert splash.windowFlags() & QtCore.Qt.WindowType.WindowCloseButtonHint
            assert not splash.windowFlags() & QtCore.Qt.WindowType.FramelessWindowHint
        else:
            assert splash.close_button.isVisible()
            assert splash.close_button.accessibleName() == "Close startup splash"
            assert splash.close_button.size() == QtCore.QSize(30, 30)
    finally:
        splash.close_programmatically()


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS close control is provided by the native title bar")
def test_splash_blank_close_button_area_remains_clickable(monkeypatch):
    app = _application(monkeypatch)
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtTest import QTest
    from core.gui.startup_splash import _create_splash

    previous_app_icon = app.windowIcon()
    splash = _create_splash(QtCore, QtGui, QtWidgets)
    try:
        splash.show()
        app.processEvents()
        close_button = splash.close_button
        assert close_button.size() == QtCore.QSize(30, 30)
        button_position = QtCore.QPoint(2, 2)
        click_position = close_button.mapTo(splash, button_position)
        recipient = splash.childAt(click_position)
        assert recipient is close_button
        QTest.mouseClick(
            recipient,
            QtCore.Qt.MouseButton.LeftButton,
            pos=button_position,
        )
        assert not splash.isVisible()
    finally:
        splash.close_programmatically()
        app.setWindowIcon(previous_app_icon)


def test_launcher_shows_splash_before_desktop_command_import(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    root = Path(__file__).resolve().parents[1]
    script = textwrap.dedent(
        """
        import importlib, json, os, sys, threading
        from PySide6 import QtCore, QtWidgets
        QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
        QtCore.QSettings.setPath(
            QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope,
            os.environ["CALLIMACHUS_TEST_SETTINGS_ROOT"],
        )
        app = QtWidgets.QApplication([])
        import run as entry
        from PySide6.QtWidgets import QWidget
        original_import = importlib.import_module
        observations = []
        windows = []
        module_path = entry._COMMANDS["app"]

        def desktop_main():
            window = QWidget()
            windows.append(window)
            window.show()
            app._callimachus_startup_session.window_ready(window)
            QtCore.QTimer.singleShot(60, window.close)
            return 0

        def watched_import(name, package=None):
            if name == module_path:
                session = app._callimachus_startup_session
                observations.append({
                    "splash_visible": session.splash.isVisible(),
                    "gui_thread": QtCore.QThread.currentThread() == app.thread(),
                    "thread_name": threading.current_thread().name,
                })
                module = original_import(name) if package is None else original_import(name, package)
                module.main = desktop_main
                return module
            return original_import(name) if package is None else original_import(name, package)

        preloaded = [
            name for name in (
                "core.gui.guided_fetch_viewmodel", "core.app.guided_fetch",
                "core.app.commands.desktop", "core.gui.desktop",
            ) if name in sys.modules
        ]
        entry.importlib.import_module = watched_import
        result = entry._launch_desktop(module_path, [], "run.py app")
        print("SPLASH_RESULT=" + json.dumps({
            "result": result, "preloaded": preloaded, "imports": observations,
        }))
        """
    )
    environment = os.environ.copy()
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["CALLIMACHUS_TEST_SETTINGS_ROOT"] = str(tmp_path)
    dependencies = str(root / ".deps")
    existing_pythonpath = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = os.pathsep.join(
        value for value in (dependencies, existing_pythonpath) if value
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result_line = next(
        line for line in completed.stdout.splitlines()
        if line.startswith("SPLASH_RESULT=")
    )
    observations = json.loads(result_line.removeprefix("SPLASH_RESULT="))
    assert observations["result"] == 0
    assert observations["preloaded"] == []
    assert [entry["splash_visible"] for entry in observations["imports"]] == [True, True]
    assert [entry["gui_thread"] for entry in observations["imports"]] == [False, True]
    assert observations["imports"][0]["thread_name"] == "callimachus-startup-prepare"


def test_splash_is_visible_while_prepare_runs_and_closes_after_handoff(monkeypatch):
    app = _application(monkeypatch)
    from PySide6.QtCore import QThread, QTimer
    from PySide6.QtWidgets import QWidget
    from core.gui import desktop

    previous_quit_setting = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(True)
    prepare_release = threading.Event()
    prepare_finished = threading.Event()
    observations = {}
    main_windows = []

    class MainWindow(QWidget):
        def _finish_startup(self):
            self._finish_library_startup()

        def _finish_library_startup(self):
            observations["callback_window_visible"] = self.isVisible()
            observations["callback_splash_visible"] = (
                app._callimachus_startup_session.splash.isVisible()
            )

        def paintEvent(self, event):
            session = app._callimachus_startup_session
            observations.setdefault(
                "splash_visible_during_main_paint", session.splash.isVisible()
            )
            super().paintEvent(event)

        def closeEvent(self, event):
            observations["main_window_closed"] = True
            super().closeEvent(event)

    def create_main_window(**kwargs):
        assert kwargs["background_loading"] is True
        window = MainWindow()
        main_windows.append(window)
        return window

    monkeypatch.setattr(desktop, "create_desktop_window", create_main_window)

    def prepare():
        prepare_release.wait(3)
        prepare_finished.set()

    def inspect_splash_before_prepare_finishes():
        session = app._callimachus_startup_session
        observations["splash_visible_while_preparing"] = session.splash.isVisible()
        observations["prepare_still_running"] = not prepare_finished.is_set()
        prepare_release.set()

    QTimer.singleShot(40, inspect_splash_before_prepare_finishes)

    def start():
        observations["start_ran_on_gui_thread"] = QThread.currentThread() == app.thread()
        result = desktop.run_desktop()
        window = main_windows[0]

        def close_main_window():
            observations["splash_closed_after_handoff"] = not (
                app._callimachus_startup_session.splash.isVisible()
            )
            observations["main_window_visible"] = window.isVisible()
            window.close()

        QTimer.singleShot(50, close_main_window)
        return result

    watchdog = QTimer(app)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: app.exit(99))

    try:
        watchdog.start(1500)
        assert run_with_splash(prepare=prepare, start=start) == 0
        watchdog.stop()
        assert observations == {
            "splash_visible_while_preparing": True,
            "prepare_still_running": True,
            "start_ran_on_gui_thread": True,
            "splash_visible_during_main_paint": True,
            "callback_window_visible": True,
            "callback_splash_visible": False,
            "splash_closed_after_handoff": True,
            "main_window_visible": True,
            "main_window_closed": True,
        }
        assert app.quitOnLastWindowClosed() is True
    finally:
        watchdog.stop()
        prepare_release.set()
        app.setQuitOnLastWindowClosed(previous_quit_setting)


def test_splash_window_close_cancels_promptly_without_waiting_for_prepare(monkeypatch):
    app = _application(monkeypatch)
    from PySide6.QtCore import Qt, QTimer
    from PySide6 import QtWidgets
    from PySide6.QtTest import QTest

    previous_quit_setting = app.quitOnLastWindowClosed()
    prepare_release = threading.Event()
    prepare_started = threading.Event()
    prepare_finished = threading.Event()
    start_called = threading.Event()
    observations = {}
    started_at = None
    watchdog_fired = False

    def prepare():
        prepare_started.set()
        # Stay in flight beyond the startup watchdog and cancellation bound.
        prepare_release.wait(15)
        prepare_finished.set()

    def click_custom_splash_close():
        nonlocal started_at
        session = app._callimachus_startup_session
        observations["accessible_name"] = session.splash.accessibleName()
        observations["window_icon"] = not session.splash.windowIcon().isNull()
        observations["native_close_button"] = bool(
            session.splash.windowFlags() & Qt.WindowType.WindowCloseButtonHint
        )
        close_button = session.splash.findChild(
            QtWidgets.QPushButton, "startupSplashClose"
        )
        observations["custom_close_button"] = close_button is not None
        started_at = time.monotonic()
        if sys.platform == "darwin":
            observations["custom_close_name"] = None
            session.splash.close()
        else:
            observations["custom_close_name"] = close_button.accessibleName()
            close_button.setFocus()
            QTest.keyClick(close_button, Qt.Key.Key_Space)

    poll_prepare = QTimer(app)
    poll_prepare.setInterval(10)

    def click_when_prepare_started():
        if prepare_started.is_set():
            poll_prepare.stop()
            click_custom_splash_close()

    poll_prepare.timeout.connect(click_when_prepare_started)
    startup_watchdog = QTimer(app)
    startup_watchdog.setSingleShot(True)

    def exit_on_startup_watchdog():
        nonlocal watchdog_fired
        watchdog_fired = True
        app.exit(99)

    startup_watchdog.timeout.connect(exit_on_startup_watchdog)
    try:
        startup_watchdog.start(10_000)
        poll_prepare.start()
        result = run_with_splash(
            prepare=prepare,
            start=lambda: start_called.set() or 0,
        )
    finally:
        poll_prepare.stop()
        startup_watchdog.stop()
        prepare_release.set()
        app.setQuitOnLastWindowClosed(previous_quit_setting)

    assert started_at is not None, "prepare worker did not start before the watchdog expired"
    assert not watchdog_fired, "startup watchdog expired before the close action completed"
    elapsed = time.monotonic() - started_at
    assert result == 130
    assert elapsed < 1.5
    assert prepare_started.is_set()
    assert prepare_finished.wait(1)
    assert not start_called.is_set()
    expected_observations = {
        "accessible_name": "Callimachus startup",
        "window_icon": True,
        "native_close_button": sys.platform == "darwin",
        "custom_close_button": sys.platform != "darwin",
        "custom_close_name": None if sys.platform == "darwin" else "Close startup splash",
    }
    assert observations == expected_observations


def test_macos_splash_uses_native_close_and_preserves_cancel_callback(monkeypatch):
    from types import SimpleNamespace

    app = _application(monkeypatch)
    from PySide6 import QtCore, QtGui, QtWidgets
    import core.gui.startup_splash as startup_splash

    monkeypatch.setattr(startup_splash, "sys", SimpleNamespace(platform="darwin"))
    splash = startup_splash._create_splash(QtCore, QtGui, QtWidgets)
    close_calls = []
    splash.set_close_handler(lambda: close_calls.append("cancel"))
    try:
        splash.show()
        app.processEvents()
        assert splash.windowFlags() & QtCore.Qt.WindowType.WindowCloseButtonHint
        assert not splash.windowFlags() & QtCore.Qt.WindowType.FramelessWindowHint
        assert not splash.testAttribute(
            QtCore.Qt.WidgetAttribute.WA_TranslucentBackground
        )
        assert splash.close_button is None
        assert splash.findChild(QtWidgets.QPushButton, "startupSplashClose") is None
        splash.close()
        assert close_calls == ["cancel"]
    finally:
        splash.close_programmatically()


def test_prepare_and_start_errors_are_reraised_and_zero_requires_handoff(monkeypatch):
    app = _application(monkeypatch)
    previous_quit_setting = app.quitOnLastWindowClosed()
    prepare_failure = RuntimeError("prepare failure")
    start_failure = RuntimeError("start failure")

    def fail_prepare():
        raise prepare_failure

    with pytest.raises(RuntimeError, match="prepare failure") as caught:
        run_with_splash(prepare=fail_prepare, start=lambda: 0)
    assert caught.value is prepare_failure

    def fail_start():
        raise start_failure

    with pytest.raises(RuntimeError, match="start failure") as caught:
        run_with_splash(prepare=lambda: None, start=fail_start)
    assert caught.value is start_failure

    with pytest.raises(RuntimeError, match="success without a window handoff"):
        run_with_splash(prepare=lambda: None, start=lambda: 0)

    assert run_with_splash(prepare=lambda: None, start=lambda: 7) == 7
    assert app.quitOnLastWindowClosed() is previous_quit_setting


def test_close_during_initial_show_skips_prepare_and_event_loop(monkeypatch):
    app = _application(monkeypatch)
    from PySide6.QtCore import QTimer

    prepare_called = threading.Event()
    start_called = threading.Event()

    def close_splash_during_initial_event_pump():
        session = app._callimachus_startup_session
        session.splash.close()

    QTimer.singleShot(0, close_splash_during_initial_event_pump)
    result = run_with_splash(
        prepare=lambda: prepare_called.set(),
        start=lambda: start_called.set() or 0,
    )
    assert result == 130
    assert not prepare_called.is_set()
    assert not start_called.is_set()
