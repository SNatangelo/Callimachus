# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Guided Fetch status box before a link, after a lost one and on real failures."""
from pathlib import Path

import pytest


@pytest.fixture
def linking_window(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import core.app.browser_capture as browser_capture
    import core.app.browser_capture.install as native_install
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    reported = {
        "status": "disconnected", "extension_installed": True, "host_registered": True,
        "guided_fetch": None,
    }
    monkeypatch.setattr(browser_capture, "extension_status", lambda *, service=None: dict(reported))
    windows = []

    def create(access_issue=None):
        monkeypatch.setattr(
            native_install, "native_host_access_issue", lambda *_args, **_kwargs: access_issue,
        )
        window = create_guided_fetch_window(
            str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
            proceed=lambda: None, inventory_loader=lambda _run: {"references": []},
        )
        windows.append(window)
        window.show()
        app.processEvents()
        return window

    def report(window, **values):
        reported.update(values)
        window._refresh_browser_extension_status()
        app.processEvents()
        return window._extension_status_tone, window._extension_status_title_key

    yield create, report
    for window in windows:
        window.close()
    app.processEvents()


WAITING = ("neutral", "guided_fetch_connection_automatic")
LOST = ("neutral", "guided_fetch_connection_returns")
UNLINKED = ("amber", "guided_fetch_connection_unlinked")


def proof(window, **values):
    return {
        "session_id": window._guided_session_id,
        "run_dir": str(Path(window._run_dir).resolve()),
        "linked": False, **values,
    }


def test_a_window_waiting_for_chrome_is_neutral_and_can_still_reconnect(linking_window):
    create, report = linking_window
    window = create()
    assert report(window) == WAITING
    assert window.browser_extension_status.text() == "Extension not connected yet"
    assert window.browser_extension_detail.text() == "Switch to Chrome: it connects by itself."
    assert window.install_extension_button.isVisible()
    assert window.install_extension_button.isEnabled()
    assert window._extension_status_action_mode == "reconnect"
    assert not window._extension_status_spinner_timer.isActive()
    # The Library connection of the same extension does not change the answer.
    assert report(window, status="connected", guided_fetch=proof(window)) == WAITING


@pytest.mark.parametrize("values", [
    {"host_registered": False},
    {"extension_installed": None},
])
def test_an_incomplete_setup_keeps_the_warning(linking_window, values):
    create, report = linking_window
    assert report(create(), **values) == UNLINKED


def test_a_macos_location_problem_keeps_the_warning(linking_window):
    create, report = linking_window
    window = create("translocated")
    assert report(window) == UNLINKED
    assert window.browser_extension_access_warning.isVisible()
    link(window, report)
    for _check in range(5):
        state = report(window, guided_fetch=proof(window))
    assert state == UNLINKED
    assert window.browser_extension_access_warning.isVisible()


def test_a_timed_out_reconnection_keeps_the_error(linking_window):
    create, report = linking_window
    window = create()
    window._begin_extension_status_ack_wait()
    assert window._extension_status_tone == "blue"
    window._extension_status_ack_timeout()
    assert report(window) == ("red", "guided_fetch_connection_error")


def link(window, report):
    state = report(window, status="connected", guided_fetch=proof(window, linked=True))
    assert state == ("green", "guided_fetch_connection_linked")


def test_a_lost_link_says_that_it_comes_back_by_itself(linking_window):
    create, report = linking_window
    window = create()
    link(window, report)
    lost = proof(window)
    for _check in range(4):
        assert report(window, guided_fetch=lost)[0] == "green"
    assert report(window, guided_fetch=lost) == LOST
    assert window.browser_extension_status.text() == "Extension disconnected"
    assert window.browser_extension_detail.text() == (
        "It reconnects by itself when you return to Chrome."
    )
    assert window.install_extension_button.isVisible()
    assert window.install_extension_button.isEnabled()
    assert window._extension_status_action_mode == "reconnect"
    # Chrome closed: no contact for more than 45 seconds is no warning either.
    assert report(window, status="disconnected", guided_fetch=proof(window)) == LOST
    # A real failure is.
    assert report(window, host_registered=False) == UNLINKED


def test_a_link_that_is_only_late_never_shows_a_warning(linking_window):
    create, report = linking_window
    window = create()
    for _time in range(3):
        link(window, report)
        for late in (None, proof(window), None):
            assert report(window, guided_fetch=late)[0] == "green"
