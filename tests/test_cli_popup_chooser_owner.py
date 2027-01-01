"""The visible Jury chooser owns the CLI setup popup, without taking its input.

Offscreen Qt has no real stacking order, so these check the native owner
relation that the desktop system stacks by, plus focus and click delivery.
"""

import time
from threading import Event

import pytest


def _wait(app, predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


@pytest.mark.parametrize("provider", ["codex_cli", "claude_cli", "antigravity"])
def test_open_popup_follows_the_chooser_and_leaves_it_usable(monkeypatch, provider):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    from PySide6.QtTest import QTest
    from core.gui.desktop import create_desktop_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    release = Event()

    class Session:
        def perform(self, action, emit=None):
            if action == "inspect":
                return {"state": "login_required", "installed": True, "authenticated": False}
            emit({"state": "auth", "challenge_id": "c", "code_mode": "input"})
            release.wait(5)
            return {"state": "cancelled"}

        def cancel(self):
            release.set()

    window = create_desktop_window(language="en", cli_setup_factory=lambda *_: Session())

    def owner(widget):
        return widget.windowHandle().transientParent()

    def click(widget):
        top = widget.window()
        QTest.mouseClick(
            top.windowHandle(), QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.KeyboardModifier.NoModifier, widget.mapTo(top, widget.rect().center()),
        )

    try:
        window.show()
        window._show_jury_models("jury1")
        chooser = window._atlante_jury_chooser
        dialog = window.llm_choice_dialog
        chooser.show_provider(provider)
        assert _wait(app, lambda: chooser._cli_setup_actions.get(provider) == "login"
                     and chooser.cli_setup_button.isEnabled())

        # Chooser open, then popup opened.
        chooser.cli_setup_button.click()
        assert _wait(app, lambda: (
            provider in window._cli_setup_controllers
            and window._cli_setup_controllers[provider].dialog.isVisible()
        ))
        popup = window._cli_setup_controllers[provider].dialog
        assert _wait(app, lambda: owner(popup) is dialog.windowHandle())
        assert not popup.isModal() and not dialog.isModal()
        assert app.activeModalWidget() is None
        assert not popup.windowFlags() & QtCore.Qt.WindowType.WindowStaysOnTopHint
        assert owner(dialog) is not popup.windowHandle()

        # A chooser click is delivered and the popup does not take focus back.
        dialog.activateWindow()
        assert _wait(app, lambda: app.activeWindow() is dialog)
        other = next(key for key in chooser._provider_buttons if key != provider)
        clicks = []
        chooser._provider_buttons[other].clicked.connect(lambda: clicks.append(True))
        click(chooser._provider_buttons[other])
        app.processEvents()
        assert clicks == [True] and chooser.active_provider == other
        assert app.activeWindow() is dialog
        assert popup.isVisible() and owner(popup) is dialog.windowHandle()

        # Closing the chooser keeps the popup open, owned by the main window.
        dialog.close()
        assert _wait(app, dialog.isHidden)
        assert popup.isVisible()
        assert owner(popup) is window.windowHandle()

        # Popup open, then chooser opened. The system reads the owner only on
        # show, so the open popup must be shown again.
        class Shows(QtCore.QObject):
            quiet = []

            def eventFilter(self, watched, event):
                if event.type() == QtCore.QEvent.Type.Show:
                    self.quiet.append(watched.testAttribute(
                        QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating))
                return False

        shows = Shows()
        popup.installEventFilter(shows)
        window._show_jury_models("jury1")
        assert _wait(app, lambda: owner(popup) is dialog.windowHandle())
        assert shows.quiet and all(shows.quiet) and popup.isVisible()
        assert not popup.testAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)

        # Modality toggles hide and show the chooser.
        for modality in ("WindowModal", "NonModal"):
            chooser._change_dialog_modality(
                dialog, getattr(QtCore.Qt.WindowModality, modality),
            )
            assert _wait(app, lambda: not dialog.isModal()
                         and owner(popup) is dialog.windowHandle())

        # A recreated chooser native window becomes the owner again.
        dialog.close()
        window._set_jury_picker_parent(window)
        assert owner(popup) is window.windowHandle()
        window._show_jury_models("jury1")
        assert _wait(app, lambda: owner(popup) is dialog.windowHandle())
        assert popup.isVisible()
    finally:
        release.set()
        window.llm_choice_dialog.reject()
        window._settings_dirty.clear()
        window.close()
        app.processEvents()
