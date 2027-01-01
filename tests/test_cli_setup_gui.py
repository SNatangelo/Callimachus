# tests/test_cli_setup_gui.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Observable behavior of the application-owned CLI setup controller."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from threading import Event
import time

import pytest

from tests.test_desktop_gui_optional import _isolated_gui_preferences  # noqa: F401

from core.gui.cli_setup import CliSetupWizard


def _gui(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtGui, QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app, QtCore, QtGui, QtWidgets


@pytest.fixture
def gui_world(monkeypatch):
    app, QtCore, QtGui, QtWidgets = _gui(monkeypatch)
    from shiboken6 import isValid
    parents = []
    controllers = []

    def create(factory, *, provider="codex_cli", text=None, updates=None, **callbacks):
        parent = QtWidgets.QWidget()
        controller = CliSetupWizard(
            parent, QtCore, QtGui, QtWidgets, text or {},
            provider=provider, updates=updates or {}, factory=factory,
            **callbacks,
        )
        parents.append(parent)
        controllers.append(controller)
        return parent, controller

    yield app, QtCore, QtGui, QtWidgets, create

    for controller in controllers:
        controller.shutdown()
    for parent in parents:
        if isValid(parent):
            parent.close()
            parent.deleteLater()
    app.processEvents()


def _wait(app, predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        from PySide6.QtTest import QTest
        QTest.qWait(5)
    app.processEvents()
    return bool(predicate())


def _locale(language):
    path = (
        Path(__file__).resolve().parents[1] / "core" / "gui" / "assets"
        / "locales" / f"{language}.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))


def _large_test_font(QtGui, app, pixels):
    font_id = -1
    font_path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts" / "segoeui.ttf"
    if font_path.is_file():
        font_id = QtGui.QFontDatabase.addApplicationFont(str(font_path))
        families = (
            QtGui.QFontDatabase.applicationFontFamilies(font_id)
            if font_id >= 0 else []
        )
        family = next(
            (name for name in families if name.casefold() == "segoe ui"),
            "",
        )
    else:
        family = ""
    if family:
        font = QtGui.QFont(family)
    else:
        if font_id >= 0:
            QtGui.QFontDatabase.removeApplicationFont(font_id)
        font_id = -1
        font = QtGui.QFont(app.font())
    font.setPixelSize(pixels)
    return font, font_id


@pytest.mark.parametrize("action", ["inspect", "install", "login", "update"])
def test_direct_actions_run_without_a_preliminary_popup_or_model_request(gui_world, action):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    calls = []
    factories = []
    changed = []
    popup = []
    snapshot = {"selection": action}
    updates = {"channel": "stable"}
    text = _locale("en")

    class Session:
        def perform(self, action, emit):
            calls.append(action)
            return {"state": "authenticated", "installed": True}

        def cancel(self):
            pass

        def submit_code(self, _code):
            pass

    def factory(provider, model, selected_updates):
        factories.append((provider, model, selected_updates))
        return Session()

    _parent, controller = create(
        factory, text=text, updates=updates,
        state_changed=lambda *values: changed.append(values),
        popup_changed=lambda *values: popup.append(values),
    )

    assert not controller.dialog.isVisible()
    assert controller.start(action, snapshot=snapshot)
    title_key = {
        "inspect": "cli_setup_check_account", "install": "cli_setup_install",
        "login": "cli_setup_login", "update": "cli_setup_update",
    }[action]
    assert controller.dialog.windowTitle() == text[title_key]
    assert _wait(app, lambda: len(changed) == 1)

    assert factories == [("codex_cli", None, updates)]
    # Install's session owns its install→login chain; the controller dispatches
    # the requested action once and does not start a second login or model test.
    assert calls == [action]
    assert changed == [("codex_cli", action, {"state": "authenticated", "installed": True}, snapshot, "")]
    assert popup == []
    assert not controller.dialog.isVisible()


def test_model_verification_is_a_separate_explicit_captured_action(gui_world):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    calls = []
    factory_args = []
    changed = []
    snapshot = "jury-selection-7"
    text = _locale("en")

    class Session:
        def perform(self, action, emit):
            calls.append(action)
            return {"state": "verified"}

        def cancel(self):
            pass

        def submit_code(self, _code):
            pass

    def factory(provider, model, updates):
        factory_args.append((provider, model, updates))
        return Session()

    _parent, controller = create(
        factory, text=text, updates={"channel": "stable"},
        state_changed=lambda *values: changed.append(values),
    )
    assert controller.start("verify", snapshot=snapshot, model="codex-model-x")
    assert _wait(app, lambda: changed)

    assert factory_args == [("codex_cli", "codex-model-x", {"channel": "stable"})]
    assert calls == ["verify"]
    assert controller.dialog.isVisible()
    assert controller.quota_notice.isVisible()
    assert controller.dialog.windowTitle() == text["cli_setup_test_model"]
    assert "codex-model-x" in controller.heading.text()
    assert changed == [(
        "codex_cli", "verify", {"state": "verified"}, snapshot, "codex-model-x",
    )]


def test_codex_configuration_refusal_is_highlighted_below_models_and_repeated_in_popup(monkeypatch):
    from core.gui.desktop import create_desktop_window

    app, _QtCore, _QtGui, _QtWidgets = _gui(monkeypatch)
    field = "computer_use.windows.always_allowed_app_ids"
    text = _locale("it")
    expected = text["cli_setup_codex_config_rejected_detail"].format(field=field, line=159)
    blocked = True

    class Session:
        def perform(self, action, emit=None):
            assert action == "inspect"
            if not blocked:
                return {"state": "authenticated", "installed": True, "authenticated": True}
            return {
                "state": "account_route_blocked", "installed": True,
                "message_key": "cli_setup_codex_config_rejected",
                "config_field": field, "config_line": 159,
                "path": "private-directory/config.toml", "stdout": "PRIVATE_ACCESS_TOKEN",
            }

        def cancel(self):
            pass

    window = create_desktop_window(language="it", cli_setup_factory=lambda *_: Session())
    try:
        window.show()
        window._show_jury_models("jury1")
        chooser = window._atlante_jury_chooser
        status = window.llm_picker_status
        assert _wait(app, lambda: status.text() == f"ChatGPT: {expected}")
        assert status.isVisible() and status.property("cliAccountWarning") is True
        assert status.y() > window.llm_choices.y()

        chooser.cli_setup_button.click()
        assert _wait(app, lambda: (
            "codex_cli" in window._cli_setup_controllers
            and window._cli_setup_controllers["codex_cli"].retry_button.isVisible()
        ))
        controller = window._cli_setup_controllers["codex_cli"]
        assert controller.title.text() == text["cli_setup_codex_config_rejected_title"]
        assert controller.status.text() == expected
        assert not controller.details_button.isVisible()
        assert status.text() == f"ChatGPT: {expected}"

        blocked = False
        controller.retry_button.click()
        assert _wait(app, lambda: status.text() == f"ChatGPT: {text['cli_setup_authenticated']}")
        assert status.property("cliAccountWarning") is False
        assert not controller.dialog.isVisible()
    finally:
        window.llm_choice_dialog.reject()
        window.close()
        app.processEvents()


def test_jury2_close_releases_main_window_during_and_after_account_check(monkeypatch):
    from core.gui.desktop import create_desktop_window
    from PySide6.QtTest import QTest

    app, QtCore, _QtGui, QtWidgets = _gui(monkeypatch)
    started, complete = Event(), Event()
    finished_checks = []

    class Session:
        def perform(self, action, emit=None):
            assert action == "inspect"
            if emit is not None:
                started.set()
                complete.wait(5)
                finished_checks.append(True)
            return {"state": "account_route_blocked", "installed": True,
                    "message_key": "cli_setup_codex_config_rejected"}

        def cancel(self):
            complete.set()

    def click_through_window(widget):
        top = widget.window()
        QTest.mouseClick(
            top.windowHandle(), QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.KeyboardModifier.NoModifier, widget.mapTo(top, widget.rect().center()),
        )

    window = create_desktop_window(language="en", cli_setup_factory=lambda *_: Session())
    try:
        window.show()
        chooser = window._atlante_jury_chooser
        dialog = window.llm_choice_dialog

        def close_picker():
            if chooser.close_header.isVisible():
                click_through_window(chooser.close_header)
            else:
                dialog.close()

        clicks = []
        probe = QtWidgets.QPushButton(window.centralWidget())
        probe.setGeometry(10, 10, 80, 30)
        probe.clicked.connect(lambda: clicks.append(True))
        probe.show()
        probe.raise_()

        window.jury_model_buttons["jury2"].click()
        assert _wait(app, chooser.cli_setup_button.isEnabled)
        chooser.cli_setup_button.click()
        assert _wait(app, started.is_set)
        controller = window._cli_setup_controllers["codex_cli"]
        close_picker()
        assert _wait(app, dialog.isHidden)
        complete.set()
        assert _wait(app, lambda: finished_checks and not controller._busy)
        assert controller.dialog.isHidden()
        assert app.activeModalWidget() is None
        assert window._atlas_jury_backdrop.isHidden()
        click_through_window(probe)
        assert clicks == [True]

        window.jury_model_buttons["jury2"].click()
        assert _wait(app, chooser.cli_setup_button.isEnabled)
        chooser.cli_setup_button.click()
        assert _wait(app, controller.dialog.isVisible)
        controller.dialog.close()
        assert _wait(app, controller.dialog.isHidden)
        assert dialog.isVisible() and app.activeModalWidget() is None
        click_through_window(chooser.cli_setup_button)
        assert _wait(app, controller.dialog.isVisible)
        close_picker()
        assert _wait(app, dialog.isHidden)
        assert controller.dialog.isHidden()
        assert app.activeModalWidget() is None
        assert window._atlas_jury_backdrop.isHidden()
        click_through_window(probe)
        assert clicks == [True, True]
    finally:
        complete.set()
        window.llm_choice_dialog.reject()
        window.close()
        app.processEvents()


def test_display_code_opens_official_browser_once_and_copies_exactly(gui_world, monkeypatch):
    app, _QtCore, QtGui, QtWidgets, create = gui_world
    opened = []
    popup_events = []
    login_started = Event()
    continue_login = Event()
    snapshot = "login-selection"
    auth_url = "https://auth.openai.com/device"
    challenge = {
        "state": "auth", "code_mode": "display", "code": "ABCD-12",
        "auth_url": auth_url, "challenge_id": "device-1",
    }
    monkeypatch.setattr(
        QtGui.QDesktopServices, "openUrl",
        staticmethod(lambda url: opened.append(url.toString()) or True),
    )

    class Session:
        def perform(self, action, emit):
            assert action == "login"
            emit(challenge)
            emit(dict(challenge))
            login_started.set()
            continue_login.wait(3)
            return {"state": "authenticated"}

        def cancel(self):
            continue_login.set()

        def submit_code(self, code):
            pass

    _parent, controller = create(
        lambda *_args: Session(),
        text={"cli_setup_code_copied": "Copied"},
        popup_changed=lambda *values: popup_events.append(values),
    )
    assert controller.start("login", snapshot=snapshot)
    assert _wait(app, lambda: login_started.is_set() and controller.code_label.isVisible())

    assert not controller.dialog.isModal()
    assert not controller.quota_notice.isVisible()
    assert controller.title.text() == "Sign in to ChatGPT"
    assert controller.status.text() == "Waiting for sign-in…"
    assert controller.open_button.isVisible()
    assert controller.code_label.text() == "ABCD-12"
    assert opened == [auth_url]
    controller.copy_button.click()
    assert QtWidgets.QApplication.clipboard().text() == "ABCD-12"
    assert controller.status.text() == "Copied"

    continue_login.set()
    assert _wait(app, lambda: popup_events[-1:] == [("codex_cli", False, snapshot)])
    assert popup_events == [
        ("codex_cli", True, snapshot), ("codex_cli", False, snapshot),
    ]


def test_a_page_the_cli_already_opened_is_not_opened_again(gui_world, monkeypatch):
    app, _QtCore, QtGui, _QtWidgets, create = gui_world
    opened = []
    monkeypatch.setattr(
        QtGui.QDesktopServices, "openUrl",
        staticmethod(lambda url: opened.append(url.toString()) or True),
    )
    page = "https://claude.ai/oauth/authorize?x=1"
    device = "https://claude.ai/device"
    steps = [Event(), Event(), Event()]

    class Session:
        def perform(self, _action, emit):
            emit({"state": "auth", "code_mode": "automatic", "auth_url": page,
                  "challenge_id": "page-1", "opened_by_cli": True})
            steps[0].wait(5)
            emit({"state": "auth", "code_mode": "input", "challenge_id": "page-1"})
            emit({"state": "auth", "code_mode": "input", "challenge_id": "page-2"})
            steps[1].wait(5)
            emit({"state": "auth", "code_mode": "automatic", "auth_url": device,
                  "challenge_id": "page-3"})
            steps[2].wait(5)
            return {"state": "authenticated"}

        def cancel(self):
            for step in steps:
                step.set()

        def submit_code(self, _code):
            pass

    _parent, controller = create(lambda *_args: Session(), provider="claude_cli")
    try:
        assert controller.start("login", snapshot="page")
        assert _wait(app, lambda: controller.open_button.isVisible())
        assert "If the page does not open" in controller.instructions.text()
        assert opened == []

        steps[0].set()
        assert _wait(app, lambda: controller.code_input.isVisible())
        app.processEvents()
        assert "only if the page shows one" in controller.instructions.text()
        assert controller.open_button.isVisible()
        assert opened == []
        controller.open_button.click()
        assert opened == [page]

        steps[1].set()
        assert _wait(app, lambda: opened == [page, device])
        assert controller.instructions.text() == "Complete sign-in in the browser."
    finally:
        for step in steps:
            step.set()


@pytest.mark.parametrize(("provider", "child", "expected"), [
    ("claude_cli", """
print("If the browser didn't open, visit: https://claude.ai/oauth/authorize?x=1", flush=True)
print("Paste code here if prompted > ", end="", flush=True)
time.sleep(60)
""", []),
    ("codex_cli", """
if "--device-auth" not in sys.argv:
    print("Failed to open browser. Visit https://auth.openai.com/oauth/authorize?x=1", flush=True)
    sys.exit(1)
print("Open https://auth.openai.com/codex/device", flush=True)
print("2. Enter this one-time code (expires in 15 minutes)\\nABCD-12345", flush=True)
time.sleep(60)
""", ["https://auth.openai.com/codex/device"]),
])
def test_real_login_session_opens_only_pages_the_cli_did_not_open(
    gui_world, monkeypatch, tmp_path, provider, child, expected,
):
    from core.app.providers.cli_setup import _login, _providers, create_session

    app, _QtCore, QtGui, _QtWidgets, create = gui_world
    opened = []
    monkeypatch.setattr(
        QtGui.QDesktopServices, "openUrl",
        staticmethod(lambda url: opened.append(url.toString()) or True),
    )
    script = tmp_path / "fake_cli.py"
    script.write_text("import sys, time\n" + child, encoding="utf-8")
    monkeypatch.setattr(_providers, "_path", lambda *_args: sys.executable)
    monkeypatch.setattr(
        _providers, "_argv", lambda _path, _provider, args, _env: [sys.executable, str(script), *args],
    )
    monkeypatch.setattr(_login, "require_claude_account_route", lambda *_args: None)
    session = create_session(
        provider, None, environ={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)},
    )
    _parent, controller = create(lambda *_args: session, provider=provider)

    def settled(predicate):
        # QTest.qWait starves the thread that starts the child process.
        deadline = time.monotonic() + 15
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        app.processEvents()
        return predicate()

    try:
        assert controller.start("login", snapshot="real")
        shown = controller.code_label if expected else controller.code_input
        assert settled(shown.isVisible)
        assert controller.open_button.isVisible()
        assert opened == expected
    finally:
        session.cancel()
        assert settled(lambda: controller._session is None)


def test_fixed_length_browser_code_auto_submits_once(gui_world):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    submitted = []
    changed = []
    login_started = Event()
    continue_login = Event()

    class Session:
        def perform(self, action, emit):
            assert action == "login"
            emit({
                "state": "auth", "code_mode": "input", "code_length": 6,
                "challenge_id": "browser-1",
            })
            login_started.set()
            continue_login.wait(3)
            return {"state": "authenticated"}

        def cancel(self):
            continue_login.set()

        def submit_code(self, code):
            submitted.append(code)
            continue_login.set()

    _parent, controller = create(
        lambda *_args: Session(),
        state_changed=lambda *values: changed.append(values),
    )
    assert controller.start("login", snapshot="browser-return")
    assert _wait(app, lambda: login_started.is_set() and controller.code_input.isVisible())
    controller.code_input.setText("A7Bc-9")
    assert _wait(app, lambda: submitted == ["A7Bc-9"])
    assert not controller.submit_code_button.isEnabled()
    controller.submit_code_button.click()
    assert submitted == ["A7Bc-9"]

    assert _wait(app, lambda: changed and changed[-1][2].get("state") == "authenticated")


def test_replacement_unknown_length_code_rejects_blank_then_requires_confirmation(gui_world):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    submitted = []
    login_started = Event()
    continue_login = Event()
    sender = {}

    class Session:
        def perform(self, action, emit):
            assert action == "login"
            sender["emit"] = emit
            emit({
                "state": "auth", "code_mode": "input", "code_length": 4,
                "challenge_id": "first",
            })
            login_started.set()
            continue_login.wait(3)
            return {"state": "authenticated"}

        def cancel(self):
            continue_login.set()

        def submit_code(self, code):
            submitted.append(code)
            if len(submitted) == 1:
                sender["emit"]({
                    "state": "auth", "code_mode": "input",
                    "challenge_id": "replacement",
                })
            else:
                continue_login.set()

    changed = []
    _parent, controller = create(
        lambda *_args: Session(),
        state_changed=lambda *values: changed.append(values),
    )
    assert controller.start("login", snapshot="browser-return")
    assert _wait(app, lambda: login_started.is_set() and controller.code_input.isVisible())
    controller.code_input.setText("A1B2")
    assert _wait(app, lambda: submitted == ["A1B2"] and controller.code_input.text() == "")
    controller.code_input.setText("   ")
    assert not controller.submit_code_button.isEnabled()
    controller.submit_code_button.click()
    assert submitted == ["A1B2"]
    controller.code_input.setText("C3D4")
    assert controller.submit_code_button.isEnabled()
    controller.submit_code_button.click()
    assert submitted == ["A1B2", "C3D4"]
    assert _wait(app, lambda: changed and changed[-1][2].get("state") == "authenticated")


@pytest.mark.parametrize("dismissal", ["hide", "close", "escape", "close_button"])
def test_hiding_or_dismissing_code_popup_keeps_login_running(gui_world, dismissal):
    app, QtCore, _QtGui, _QtWidgets, create = gui_world
    started, release, cancelled, finished = Event(), Event(), Event(), Event()
    popup = []
    changed = []

    class Session:
        def perform(self, action, emit):
            emit({"state": "auth", "code_mode": "input", "challenge_id": "keep-running"})
            started.set()
            release.wait(3)
            finished.set()
            return {"state": "authenticated"}

        def cancel(self):
            cancelled.set()
            release.set()

        def submit_code(self, _code):
            pass

    _parent, controller = create(
        lambda *_args: Session(),
        popup_changed=lambda *values: popup.append(values),
        state_changed=lambda *values: changed.append(values),
    )
    assert controller.start("login", snapshot="keep-running")
    assert _wait(app, lambda: started.is_set() and controller.dialog.isVisible())

    if dismissal == "hide":
        controller.hide()
    elif dismissal == "close":
        controller.dialog.close()
    elif dismissal == "escape":
        from PySide6.QtTest import QTest
        QTest.keyClick(controller.dialog, QtCore.Qt.Key.Key_Escape)
    else:
        assert controller.close_button.isVisible()
        controller.close_button.click()

    assert _wait(app, lambda: not controller.dialog.isVisible())
    assert not cancelled.is_set()
    assert not finished.is_set()
    assert popup == [
        ("codex_cli", True, "keep-running"),
        ("codex_cli", False, "keep-running"),
    ]
    release.set()
    assert _wait(
        app, lambda: finished.is_set() and changed
        and changed[-1][2].get("state") == "authenticated",
    )
    assert not cancelled.is_set()


@pytest.mark.parametrize("completion_state", ["cancelled", "network_error"])
def test_explicit_cancel_stops_the_active_session_and_releases_popup_owner(gui_world, completion_state):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    started, cancelled = Event(), Event()
    popup = []
    changed = []

    class Session:
        def perform(self, action, emit):
            emit({"state": "auth", "code_mode": "input", "challenge_id": "cancel-me"})
            started.set()
            cancelled.wait(3)
            return {"state": completion_state, "message_key": "cli_setup_timeout"}

        def cancel(self):
            cancelled.set()

        def submit_code(self, _code):
            pass

    _parent, controller = create(
        lambda *_args: Session(),
        popup_changed=lambda *values: popup.append(values),
        state_changed=lambda *values: changed.append(values),
    )
    assert controller.start("login", snapshot="explicit-cancel")
    assert _wait(app, lambda: started.is_set() and controller.dialog.isVisible())
    controller.cancel_button.click()

    assert cancelled.wait(1)
    assert _wait(app, lambda: changed and changed[-1][2].get("state") == "cancelled")
    assert popup == [
        ("codex_cli", True, "explicit-cancel"),
        ("codex_cli", False, "explicit-cancel"),
    ]


def test_cancel_during_session_construction_cancels_the_session_before_perform(gui_world):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    factory_started, finish_factory = Event(), Event()
    cancelled = Event()
    performed = []
    changed = []

    class Session:
        def perform(self, action, emit):
            performed.append(action)
            return {"state": "authenticated"}

        def cancel(self):
            cancelled.set()

        def submit_code(self, _code):
            pass

    def factory(*_args):
        factory_started.set()
        finish_factory.wait(3)
        return Session()

    _parent, controller = create(
        factory, state_changed=lambda *values: changed.append(values),
    )
    assert controller.start("login", snapshot="factory-in-flight")
    assert factory_started.wait(1)
    controller.cancel()
    finish_factory.set()

    assert _wait(app, lambda: changed and changed[-1][2].get("state") == "cancelled")
    assert cancelled.is_set()
    assert performed == []


def test_parent_destruction_cancels_only_its_owned_session(gui_world):
    app, _QtCore, _QtGui, QtWidgets, create = gui_world
    sessions = {}
    started = {"codex_cli": Event(), "claude_cli": Event()}
    cancelled = {"codex_cli": Event(), "claude_cli": Event()}
    finished = {"codex_cli": Event(), "claude_cli": Event()}
    release = {"codex_cli": Event(), "claude_cli": Event()}

    class Session:
        def __init__(self, provider):
            self.provider = provider

        def perform(self, action, emit):
            started[self.provider].set()
            release[self.provider].wait(3)
            finished[self.provider].set()
            return {"state": "cancelled" if cancelled[self.provider].is_set() else "authenticated"}

        def cancel(self):
            cancelled[self.provider].set()
            release[self.provider].set()

        def submit_code(self, _code):
            pass

    _codex_parent, codex = create(
        lambda *_args: sessions.setdefault("codex_cli", Session("codex_cli")),
        provider="codex_cli",
    )
    claude_parent, claude = create(
        lambda *_args: sessions.setdefault("claude_cli", Session("claude_cli")),
        provider="claude_cli",
    )
    assert codex.start("login", snapshot="codex-parent")
    assert claude.start("login", snapshot="claude-parent")
    assert started["codex_cli"].wait(1) and started["claude_cli"].wait(1)

    _codex_parent.deleteLater()
    _QtCore.QCoreApplication.sendPostedEvents(None, _QtCore.QEvent.Type.DeferredDelete)
    assert cancelled["codex_cli"].wait(1)
    app.processEvents()
    assert not cancelled["claude_cli"].is_set()
    assert started["claude_cli"].is_set()

    claude.cancel()
    assert cancelled["claude_cli"].wait(1)
    assert _wait(app, lambda: all(event.is_set() for event in finished.values()))


def test_late_challenge_from_prior_model_generation_cannot_change_current_popup(gui_world):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    emitters = []
    factory_args = []
    changed = []
    progress = []
    snapshot_old, snapshot_new = "jury-selection-a", "jury-selection-b"
    current_started, finish_current = Event(), Event()

    class Session:
        def __init__(self, model):
            self.model = model
            self.cancelled = False

        def perform(self, action, emit):
            emitters.append(emit)
            if self.model == "model-b":
                current_started.set()
                finish_current.wait(5)
            return {"state": "cancelled" if self.cancelled else "verified"}

        def cancel(self):
            self.cancelled = True
            finish_current.set()

        def submit_code(self, _code):
            pass

    def factory(provider, model, updates):
        factory_args.append((provider, model, updates))
        return Session(model)

    _parent, controller = create(
        factory,
        text={"cli_setup_verifying": "Testing the captured model…"},
        state_changed=lambda *values: changed.append(values),
        progress_changed=lambda *values: progress.append(values),
    )
    assert controller.start("verify", snapshot=snapshot_old, model="model-a")
    assert _wait(app, lambda: len(changed) == 1)
    assert controller.start("verify", snapshot=snapshot_new, model="model-b")
    assert _wait(app, current_started.is_set)
    progress_count = len(progress)
    emitters[0]({
        "state": "auth", "code_mode": "input", "challenge_id": "stale",
        "auth_url": "https://auth.openai.com/stale",
    })
    app.processEvents()

    assert len(progress) == progress_count
    assert controller.status.text() == "Testing the captured model…"
    assert not controller.code_input.isVisible()
    assert controller.dialog.isVisible()
    assert factory_args == [
        ("codex_cli", "model-a", {}), ("codex_cli", "model-b", {}),
    ]
    finish_current.set()
    assert _wait(app, lambda: len(changed) == 2)
    assert changed[-1] == (
        "codex_cli", "verify", {"state": "verified"}, snapshot_new, "model-b",
    )


def test_verify_retry_keeps_the_failed_action_model_and_snapshot(gui_world):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    requests = []

    class Session:
        def perform(self, action, emit):
            assert action == "verify"
            return {"state": "network_error", "message_key": "cli_setup_network_error"}

        def cancel(self):
            pass

        def submit_code(self, _code):
            pass

    _parent, controller = create(
        lambda *_args: Session(),
        retry_requested=lambda *values: requests.append(values) or True,
    )
    assert controller.start("verify", snapshot="jury-selection", model="model-c")
    assert _wait(app, lambda: controller.retry_button.isVisible())
    controller.retry_button.click()

    assert requests == [("codex_cli", "verify", "model-c")]
    assert not controller.dialog.isVisible()


@pytest.mark.parametrize(
    ("language", "font_pixels", "theme"),
    [("en", 16, "light"), ("en", 16, "dark"), ("it", 18, "light"), ("it", 18, "dark")],
)
def test_wrapped_localized_auth_and_error_fit_compact_popup(
    gui_world, tmp_path, language, font_pixels, theme,
):
    app, _QtCore, QtGui, QtWidgets, create = gui_world
    old_font, old_palette = app.font(), app.palette()
    font, font_id = _large_test_font(QtGui, app, font_pixels)
    app.setFont(font)
    palette = QtGui.QPalette()
    role = QtGui.QPalette.ColorRole
    colors = (
        {role.Window: "#20242b", role.WindowText: "#f5f6fa", role.Base: "#16191f",
         role.Text: "#f5f6fa", role.PlaceholderText: "#9ca3af",
         role.Button: "#2d323a", role.ButtonText: "#f5f6fa"}
        if theme == "dark" else
        {role.Window: "#ffffff", role.WindowText: "#20242b", role.Base: "#ffffff",
         role.Text: "#20242b", role.PlaceholderText: "#777777",
         role.Button: "#f0f2f5", role.ButtonText: "#20242b"}
    )
    for palette_role, color in colors.items():
        palette.setColor(palette_role, QtGui.QColor(color))
    app.setPalette(palette)

    started, release = Event(), Event()
    private_path = r"C:\Users\PRIVATE\cli.exe"
    private_output = "PRIVATE_ACCESS_TOKEN"

    class Session:
        def perform(self, action, emit):
            emit({
                "state": "auth", "code_mode": "input",
                "challenge_id": "layout-check",
            })
            started.set()
            release.wait(3)
            return {
                "state": "error", "message_key": "cli_setup_account_route_blocked",
                "stdout": private_output, "path": private_path,
            }

        def cancel(self):
            release.set()

        def submit_code(self, _code):
            pass

    def visible_text_metrics(controller):
        label = controller.status
        screen = app.primaryScreen()
        return {
            "visible": label.isVisible(),
            "word_wrap": label.wordWrap(),
            "inside_dialog": controller.dialog.contentsRect().contains(label.geometry()),
            "height": label.height(),
            "required_height": label.heightForWidth(label.width()),
            "line_height": QtGui.QFontMetrics(label.font()).height(),
            "dialog_width": controller.dialog.width(),
            "screen_height": screen.availableGeometry().height() if screen else 0,
            "on_screen": screen.availableGeometry().contains(
                controller.dialog.frameGeometry(),
            ) if screen else False,
        }

    try:
        _parent, controller = create(
            lambda *_args: Session(), provider="claude_cli", text=_locale(language),
        )
        assert controller.start("login", snapshot=f"{language}-{theme}")
        assert _wait(app, lambda: started.is_set() and controller.code_input.isVisible())
        controller.dialog.resize(320, controller.dialog.height())
        app.processEvents()
        auth_path = tmp_path / f"popup-{language}-{theme}-auth.png"
        assert controller.dialog.grab().save(str(auth_path))
        assert auth_path.stat().st_size > 0
        auth_metrics = visible_text_metrics(controller)

        release.set()
        assert _wait(app, lambda: controller.retry_button.isVisible())
        assert controller.code_input.isHidden()
        assert controller.submit_code_button.isHidden()
        assert controller.copy_button.isHidden()
        assert controller.title.text() == _locale(language)["cli_setup_account_route_blocked_title"]
        assert controller.details_button.isVisible()
        assert not controller.details.isVisible()
        controller.details_button.click()
        assert controller.details.isVisible()
        assert "account_route_blocked" in controller.details.text()
        displayed = " ".join(
            widget.text() for widget in controller.dialog.findChildren(QtWidgets.QLabel)
            if widget.isVisible()
        )
        assert private_path not in displayed and private_output not in displayed
        error_path = tmp_path / f"popup-{language}-{theme}-error.png"
        assert controller.dialog.grab().save(str(error_path))
        assert error_path.stat().st_size > 0
        error_metrics = visible_text_metrics(controller)

        for phase, metrics in (("auth", auth_metrics), ("error", error_metrics)):
            assert metrics["visible"] and metrics["word_wrap"]
            assert metrics["inside_dialog"]
            assert metrics["height"] >= metrics["required_height"], (
                f"{phase} status clips wrapped text: "
                f"height={metrics['height']} required={metrics['required_height']}"
            )
            assert metrics["dialog_width"] == 320
            assert metrics["height"] <= metrics["screen_height"]
            assert metrics["on_screen"]
        assert error_metrics["required_height"] > error_metrics["line_height"]
    finally:
        app.setFont(old_font)
        app.setPalette(old_palette)
        if font_id >= 0:
            QtGui.QFontDatabase.removeApplicationFont(font_id)


@pytest.mark.parametrize(("completed", "title", "again"), [
    (True, "Account check failed", "inspect"), (False, "Update failed", "update"),
])
def test_a_failed_check_after_an_update_is_named_and_retried_as_a_check(
    gui_world, completed, title, again,
):
    app, _QtCore, _QtGui, _QtWidgets, create = gui_world
    calls = []

    class Session:
        def perform(self, action, emit):
            calls.append(action)
            result = {"state": "error", "message_key": "cli_setup_error", "installed": True}
            return {**result, "update_completed": True} if completed else result

        def cancel(self):
            pass

    _parent, controller = create(lambda *_args: Session(), provider="codex_cli")
    assert controller.start("update")
    assert _wait(app, lambda: not controller._busy)
    assert controller.title.text() == title

    controller.retry_button.click()
    assert _wait(app, lambda: not controller._busy)
    assert calls == ["update", again]
