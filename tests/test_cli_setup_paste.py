"""The Paste button of the sign-in window pastes and confirms once.

The clipboard is always a fake: these tests never touch the real one.
"""
from threading import Event

import pytest

from core.gui import cli_setup_paste as paste
from tests.test_cli_setup_gui import _wait, gui_world  # noqa: F401
from tests.test_desktop_gui_optional import _isolated_gui_preferences  # noqa: F401


class _Clipboard:
    value = ""

    def text(self):
        return self.value


def _sign_in(create, app, monkeypatch, QtWidgets, *, provider, length=None):
    clipboard, submitted, emit_box = _Clipboard(), [], []
    release = Event()
    monkeypatch.setattr(QtWidgets.QApplication, "clipboard", lambda: clipboard)
    first = {"state": "auth", "code_mode": "input", "challenge_id": "first"}
    if length:
        first["code_length"] = length

    class Session:
        def perform(self, action, emit=None):
            emit_box.append(emit)
            emit(first)
            release.wait(5)
            return {"state": "cancelled"}

        def submit_code(self, code):
            submitted.append(code)

        def cancel(self):
            release.set()

    _parent, controller = create(lambda *_args: Session(), provider=provider)
    assert controller.start("login")
    assert _wait(app, lambda: controller.code_input.isVisible())
    return controller, clipboard, submitted, emit_box


@pytest.mark.parametrize(("provider", "length"), [
    ("codex_cli", None), ("claude_cli", None), ("antigravity", 6), ("claude_cli", 9),
])
def test_paste_trims_replaces_and_submits_exactly_once(
    gui_world, monkeypatch, provider, length,
):
    app, _QtCore, _QtGui, QtWidgets, create = gui_world
    controller, clipboard, submitted, emit_box = _sign_in(
        create, app, monkeypatch, QtWidgets, provider=provider, length=length,
    )
    button = controller.paste_button
    assert button.isVisible() and button.isEnabled()
    assert not controller.code_input.isClearButtonEnabled()
    controller.code_input.setText("old")
    clipboard.value = " \r\n A7Bc-9 \n"

    button.click()

    assert controller.code_input.text() == "A7Bc-9"
    assert submitted == ["A7Bc-9"]
    assert not controller.code_input.isEnabled() and not button.isEnabled()
    assert not controller.submit_code_button.isEnabled()
    button.click()
    controller.submit_code_button.click()
    assert submitted == ["A7Bc-9"]

    # The provider refuses it and asks again: Paste works a second time.
    emit_box[0]({"state": "auth", "code_mode": "input", "challenge_id": "second"})
    assert _wait(app, button.isEnabled)
    clipboard.value = "Z9"
    button.click()
    assert submitted == ["A7Bc-9", "Z9"]


@pytest.mark.parametrize("value", ["", " \r\n\t "])
def test_paste_with_nothing_to_paste_changes_and_sends_nothing(
    gui_world, monkeypatch, value,
):
    app, _QtCore, _QtGui, QtWidgets, create = gui_world
    controller, clipboard, submitted, _emit = _sign_in(
        create, app, monkeypatch, QtWidgets, provider="codex_cli",
    )
    controller.code_input.setText("typed")
    clipboard.value = value

    controller.paste_button.click()

    assert controller.code_input.text() == "typed" and submitted == []
    assert controller.status.text() == "There is no text to paste"
    assert controller.paste_button.isEnabled()


@pytest.mark.parametrize("value", ["ab\ncd", "x" * 257, "cod\u00e9"])
def test_pasted_text_that_is_not_a_code_stays_and_is_not_sent(
    gui_world, monkeypatch, value,
):
    app, _QtCore, _QtGui, QtWidgets, create = gui_world
    controller, clipboard, submitted, _emit = _sign_in(
        create, app, monkeypatch, QtWidgets, provider="claude_cli",
    )
    clipboard.value = value

    controller.paste_button.click()

    assert submitted == [] and controller.code_input.text()
    assert controller.status.text() == "The pasted text is not a valid code."
    assert controller.code_input.isEnabled() and controller.paste_button.isEnabled()
    assert not controller.submit_code_button.isEnabled()


@pytest.mark.parametrize("font_size", [13, 22])
def test_paste_button_sits_concentric_inside_the_narrowest_field(
    gui_world, monkeypatch, font_size,
):
    app, QtCore, _QtGui, QtWidgets, create = gui_world
    controller, *_ = _sign_in(
        create, app, monkeypatch, QtWidgets, provider="codex_cli",
    )
    controller.dialog.parentWidget()._font_size = font_size
    controller.paste_button.setText("Incolla")
    font = controller.dialog.font()
    font.setPixelSize(font_size)
    controller.dialog.setFont(font)
    controller._appearance = None
    controller._sync_appearance()
    controller.dialog.resize(320, controller.dialog.height())
    app.processEvents()
    field, button = controller.code_input, controller.paste_button
    place = button.geometry()

    assert place.top() == field.width() - place.right() - 1 == paste.GAP
    assert field.height() - place.bottom() - 1 == paste.GAP
    assert paste.BUTTON_RADIUS == paste.FIELD_RADIUS - paste.GAP > 0
    assert button.width() >= button.sizeHint().width()
    assert button.height() >= button.fontMetrics().height()
    # The text area ends before the button begins.
    assert field.width() - field.textMargins().right() <= place.left()
    assert button.focusPolicy() & QtCore.Qt.FocusPolicy.TabFocus
    assert button.accessibleName() and button.toolTip()
