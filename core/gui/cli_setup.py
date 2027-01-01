# core/gui/cli_setup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Application-owned asynchronous controller for official native CLI actions."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from collections.abc import Callable, Mapping
import re
import threading
from typing import Any
from urllib.parse import urlsplit

from .cli_setup_paste import build_paste_button, fit_paste_button, paste_stylesheet


_ERROR_TITLES = {
    "account_denied": "Account access denied",
    "account_route_blocked": "Account configuration blocked",
    "account_unverified": "Account could not be verified",
    "busy": "CLI action already in progress",
    "choose_model": "Select a model",
    "codex_config_rejected": "Codex configuration rejected",
    "device_auth_unavailable": "Device sign-in unavailable",
    "download_failed": "Installer download failed",
    "install_failed": "Installation failed",
    "login_required": "Sign-in required",
    "missing": "CLI unavailable",
    "model_unavailable": "Model unavailable",
    "network_error": "Could not reach the service",
    "npm_update_failed": "Update failed",
    "process_error": "CLI process failed",
    "quota_exhausted": "Account quota exhausted",
    "switch_not_used": "Still using the npm copy",
    "rate_limited": "Service temporarily rate limited",
    "terminal_required": "Sign in from the official CLI",
    "timeout": "CLI action timed out",
    "unsupported": "CLI or account mode unsupported",
    "update_cli": "CLI update required",
    "update_failed": "Update failed",
    "update_required": "CLI update required",
}


def codex_setup_diagnostic(result: Mapping[str, Any]) -> dict[str, Any]:
    if result.get("message_key") != "cli_setup_codex_config_rejected":
        return {}
    field, line = result.get("config_field"), result.get("config_line")
    if (
        isinstance(field, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", field)
        and type(line) is int and 1 <= line <= 1_000_000
    ):
        return {"config_field": field, "config_line": line}
    return {}


def cli_setup_message(text: Mapping[str, str], result: Mapping[str, Any]) -> str:
    key = str(result.get("message_key") or "cli_setup_" + str(result.get("state") or "error"))
    diagnostic = codex_setup_diagnostic(result)
    if diagnostic and "cli_setup_codex_config_rejected_detail" in text:
        return text["cli_setup_codex_config_rejected_detail"].format(
            field=diagnostic["config_field"], line=diagnostic["config_line"],
        )
    return text.get(key, text.get("cli_setup_error", "The CLI action could not be completed."))


class CliSetupWizard:
    """Run one provider's native CLI actions beyond any chooser window."""

    def __init__(
        self, parent, QtCore, QtGui, QtWidgets, text: Mapping[str, str], *,
        provider: str, updates: Mapping[str, str],
        factory: Callable[..., Any],
        state_changed: Callable[..., None] | None = None,
        action_started: Callable[..., None] | None = None,
        progress_changed: Callable[..., None] | None = None,
        popup_changed: Callable[..., None] | None = None,
        retry_requested: Callable[..., Any] | None = None,
        inline_verification: bool = False,
    ) -> None:
        self.QtCore, self.QtGui, self.QtWidgets = QtCore, QtGui, QtWidgets
        self.text = text
        self.provider = provider
        self._factory = factory
        self._updates = dict(updates)
        self._state_changed = state_changed
        self._action_started = action_started
        self._progress_changed = progress_changed
        self._popup_changed = popup_changed
        self._retry_requested = retry_requested
        self._inline_verification = inline_verification
        self._session = None
        self._session_lock = threading.RLock()
        self._generation = 0
        self._inspect_feedback_dismissed = False
        self._operation_snapshot: Any = None
        self._operation_model = ""
        self._operation_updates: dict[str, str] = {}
        self._current_action = ""
        self._retry_action = ""
        self._retry_model = ""
        self._switching = False
        self._busy = False
        self._cancel_requested = False
        self._shutdown = False
        self._future: Future | None = None
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="callimachus-cli-setup",
        )
        self._opened_challenges: set[Any] = set()
        self._auth_challenge = None
        self._auth_url = ""
        self._cli_opened_url = ""
        self.code_length: int | None = None
        self._code_submitted = False

        class Signals(QtCore.QObject):
            event = QtCore.Signal(object)
            completed = QtCore.Signal(object)

        class SetupDialog(QtWidgets.QDialog):
            def reject(dialog):
                wizard = getattr(dialog, "_wizard", None)
                if wizard is not None:
                    wizard.hide()
                else:
                    super(SetupDialog, dialog).reject()

            def closeEvent(dialog, event):
                wizard = getattr(dialog, "_wizard", None)
                if wizard is not None:
                    event.ignore()
                    wizard.hide()
                else:
                    event.accept()

            def changeEvent(dialog, event):
                super(SetupDialog, dialog).changeEvent(event)
                wizard = getattr(dialog, "_wizard", None)
                if wizard is not None and event.type() in {
                    QtCore.QEvent.Type.FontChange, QtCore.QEvent.Type.PaletteChange,
                    QtCore.QEvent.Type.StyleChange,
                }:
                    wizard._sync_appearance()

            def resizeEvent(dialog, event):
                super(SetupDialog, dialog).resizeEvent(event)
                wizard = getattr(dialog, "_wizard", None)
                if wizard is not None and event.oldSize().width() != event.size().width():
                    wizard._reflow_rows(event.size().width())
                    QtCore.QTimer.singleShot(0, dialog, wizard._fit_visible_popup)

        self._signals = Signals(parent)
        self._signals.event.connect(self._on_event)
        self._signals.completed.connect(self._on_completed)
        if parent is not None:
            try:
                parent.destroyed.connect(self.shutdown)
            except (AttributeError, RuntimeError):
                pass
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

        Qt = QtCore.Qt
        self.dialog = SetupDialog(parent, Qt.WindowType.Tool)
        self.dialog.setObjectName("cliSetupDialog")
        self.dialog.setWindowTitle(self._popup_title("inspect"))
        self.dialog.setWindowModality(Qt.WindowModality.NonModal)
        self.dialog.setMinimumWidth(320)
        self.dialog.setMaximumWidth(480)
        self.dialog.resize(420, 180)
        self.dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        layout = QtWidgets.QVBoxLayout(self.dialog)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        def label(name, value="", parent_widget=self.dialog):
            widget = QtWidgets.QLabel(value, parent_widget)
            widget.setObjectName(name)
            widget.setWordWrap(True)
            widget.setMinimumWidth(0)
            widget.setTextFormat(Qt.TextFormat.PlainText)
            return widget

        header = QtWidgets.QVBoxLayout()
        header.setSpacing(3)
        self.heading = label("cliSetupHeading", self._provider_title())
        header.addWidget(self.heading)
        self.title = label("cliSetupTitle")
        header.addWidget(self.title)
        layout.addLayout(header)

        self.instructions = label("cliSetupInstructions")
        self.instructions.hide()
        layout.addWidget(self.instructions)

        self.quota_notice = label(
            "cliSetupQuotaNotice",
            text.get(
                "cli_setup_quota_notice",
                "This explicit model test may use a small amount of account quota.",
            ),
        )
        self.quota_notice.hide()
        layout.addWidget(self.quota_notice)

        self.code_card = QtWidgets.QFrame(self.dialog)
        self.code_card.setObjectName("cliSetupCodeCard")
        self.code_row = QtWidgets.QHBoxLayout(self.code_card)
        self.code_row.setContentsMargins(10, 7, 10, 7)
        self.code_row.setSpacing(8)
        self.code_label = label("cliSetupCode", parent_widget=self.code_card)
        self.code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.code_row.addWidget(self.code_label, 1)
        self.copy_button = QtWidgets.QPushButton(
            text.get("cli_setup_copy_code", "Copy code"), self.code_card,
        )
        self.copy_button.setObjectName("cliSetupCopyCode")
        self.copy_button.clicked.connect(self._copy_code)
        self.code_row.addWidget(self.copy_button)
        self.code_card.hide()
        layout.addWidget(self.code_card)

        self.code_input = QtWidgets.QLineEdit(self.dialog)
        self.code_input.setObjectName("cliSetupCodeInput")
        code_prompt = text.get(
            "cli_setup_code_placeholder", "Enter the code returned by the browser",
        )
        self.code_input.setPlaceholderText(text.get("cli_setup_code_input_label", "Sign-in code"))
        self.code_input.setAccessibleName(code_prompt)
        self.code_input.setMinimumWidth(0)
        self.code_input.hide()
        self.code_input.textChanged.connect(self._maybe_submit_fixed_code)
        layout.addWidget(self.code_input)
        self.paste_button = build_paste_button(
            QtCore, QtWidgets, self.code_input, text.get("cli_setup_paste", "Paste"),
            text.get("cli_setup_paste_tooltip", "Paste the code and confirm it"),
            self._paste_code,
        )
        self.submit_code_button = QtWidgets.QPushButton(
            text.get("cli_setup_confirm_code", "Confirm code"), self.dialog,
        )
        self.submit_code_button.setObjectName("cliSetupSubmitCode")
        self.submit_code_button.clicked.connect(
            lambda: self._submit_code(self.code_input.text())
        )
        self.submit_code_button.hide()
        layout.addWidget(self.submit_code_button, alignment=Qt.AlignmentFlag.AlignRight)

        self.status = label("cliSetupStatus")
        layout.addWidget(self.status)
        self.details_button = QtWidgets.QToolButton(self.dialog)
        self.details_button.setObjectName("cliSetupDetailsButton")
        self.details_button.setText(text.get("cli_setup_technical_details", "Technical details"))
        self.details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_button.setCheckable(True)
        self.details_button.setArrowType(Qt.ArrowType.RightArrow)
        self.details_button.toggled.connect(self._show_details)
        self.details_button.hide()
        layout.addWidget(self.details_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.details = label("cliSetupDetails")
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.hide()
        layout.addWidget(self.details)

        divider = QtWidgets.QFrame(self.dialog)
        divider.setObjectName("cliSetupDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)

        self.buttons = QtWidgets.QHBoxLayout()
        self.buttons.setSpacing(7)
        self.cancel_button = QtWidgets.QPushButton(
            text.get("cli_setup_cancel", "Cancel"), self.dialog,
        )
        self.cancel_button.setObjectName("cliSetupCancel")
        self.cancel_button.clicked.connect(self.cancel)
        self.buttons.addWidget(self.cancel_button)
        self.buttons.addStretch(1)
        self.close_button = QtWidgets.QPushButton(
            text.get("cli_setup_close", "Close"), self.dialog,
        )
        self.close_button.setObjectName("cliSetupClose")
        self.close_button.clicked.connect(self.hide)
        self.close_button.hide()
        self.buttons.addWidget(self.close_button)
        self.open_button = QtWidgets.QPushButton(
            text.get("cli_setup_open_browser", "Open in browser"), self.dialog,
        )
        self.open_button.setObjectName("cliSetupOpenBrowser")
        self.open_button.clicked.connect(self._open_browser)
        self.open_button.hide()
        self.buttons.addWidget(self.open_button)
        self.retry_button = QtWidgets.QPushButton(
            text.get("cli_setup_retry", "Retry"), self.dialog,
        )
        self.retry_button.setObjectName("cliSetupRetry")
        self.retry_button.clicked.connect(self._retry)
        self.retry_button.hide()
        self.buttons.addWidget(self.retry_button)
        self.switch_button = QtWidgets.QPushButton(
            text.get("cli_setup_switch_native", "Switch to the version without npm"),
            self.dialog,
        )
        self.switch_button.setObjectName("cliSetupSwitchNative")
        self.switch_button.clicked.connect(self._switch_native)
        self.switch_button.hide()
        self.buttons.addWidget(self.switch_button)
        layout.addLayout(self.buttons)
        for button in self.dialog.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
        self._state = "idle"
        self._appearance = None
        self.dialog._wizard = self
        self._sync_appearance()

    def _sync_appearance(self) -> None:
        parent = self.dialog.parentWidget()
        dark = getattr(parent, "_dark", None)
        if dark is None:
            window = self.dialog.palette().color(self.QtGui.QPalette.ColorRole.Window)
            dark = window.lightness() < 128
        font_size = getattr(parent, "_font_size", None)
        if font_size is None:
            font_size = self.QtGui.QFontInfo(self.dialog.font()).pixelSize()
        appearance = (dark, font_size)
        if appearance == self._appearance:
            return
        self._appearance = appearance
        surface, ink, muted, border, inset, primary, primary_ink, alert, alert_ink = (
            ("#172230", "#edf3ff", "#b6c4d8", "#415674", "#233853", "#7ab4ff",
             "#101722", "#44262e", "#ffc4be") if dark else
            ("#f8fbfe", "#18202a", "#52627d", "#cad8ee", "#eef4ff", "#175fe6",
             "#ffffff", "#fff0ef", "#84251d")
        )
        fixed_font = self.QtGui.QFontDatabase.systemFont(
            self.QtGui.QFontDatabase.SystemFont.FixedFont,
        ).family()
        self.dialog.setStyleSheet(f"""
            QDialog#cliSetupDialog {{ background: {surface}; color: {ink}; }}
            #cliSetupDialog QLabel {{ background: transparent; color: {ink}; }}
            #cliSetupDialog QLabel#cliSetupTitle {{ font-size: {font_size + 7}px; font-weight: 700; }}
            #cliSetupDialog QLabel#cliSetupHeading, #cliSetupDialog QLabel#cliSetupStatus,
            #cliSetupDialog QLabel#cliSetupDetails, #cliSetupDialog QLabel#cliSetupQuotaNotice {{
                color: {muted};
            }}
            #cliSetupDialog QLabel#cliSetupStatus[cliSetupError="true"] {{
                background: {alert}; color: {alert_ink};
                border-radius: 5px;
            }}
            #cliSetupDialog QFrame#cliSetupCodeCard {{ background: {inset}; border-radius: 7px; }}
            #cliSetupDialog QLabel#cliSetupCode {{
                font-family: '{fixed_font}'; font-size: {font_size + 3}px; font-weight: 700;
            }}
            #cliSetupDialog QFrame#cliSetupDivider {{ background: {border}; }}
            #cliSetupDialog QPushButton, #cliSetupDialog QToolButton {{
                color: {ink}; background: {surface}; border: 1px solid {border};
                border-radius: 6px; padding: 6px 9px;
            }}
            #cliSetupDialog QPushButton#cliSetupOpenBrowser,
            #cliSetupDialog QPushButton#cliSetupRetry,
            #cliSetupDialog QPushButton#cliSetupSwitchNative {{
                color: {primary_ink}; background: {primary}; border-color: {primary};
                font-weight: 600;
            }}
            #cliSetupDialog QPushButton#cliSetupCopyCode {{ background: transparent; }}
            #cliSetupDialog QPushButton#cliSetupCancel, #cliSetupDialog QToolButton#cliSetupDetailsButton {{
                color: {muted}; background: transparent; border-color: transparent; font-weight: 400;
            }}
            #cliSetupDialog QPushButton:hover, #cliSetupDialog QToolButton:hover,
            #cliSetupDialog QPushButton#cliSetupCancel:hover,
            #cliSetupDialog QToolButton#cliSetupDetailsButton:hover {{ border-color: {primary}; }}
            #cliSetupDialog QPushButton:focus, #cliSetupDialog QToolButton:focus,
            #cliSetupDialog QPushButton#cliSetupOpenBrowser:focus,
            #cliSetupDialog QPushButton#cliSetupRetry:focus,
            #cliSetupDialog QPushButton#cliSetupSwitchNative:focus,
            #cliSetupDialog QPushButton#cliSetupCancel:focus,
            #cliSetupDialog QToolButton#cliSetupDetailsButton:focus {{ border: 2px solid {ink}; padding: 5px 8px; }}
            #cliSetupDialog QPushButton:disabled {{ color: {muted}; background: {inset}; }}
        """ + paste_stylesheet(
            dark=dark, surface=surface, ink=ink, muted=muted, border=border,
            inset=inset, primary=primary,
        ))
        fit_paste_button(
            self.QtCore, self.QtGui, self.code_input, self.paste_button,
            color=primary, font_size=font_size,
        )
        if self.dialog.isVisible():
            self._fit_popup()

    def _provider_title(self) -> str:
        display = {
            "codex_cli": "ChatGPT · Codex CLI",
            "claude_cli": "Claude · Claude Code CLI",
            "antigravity": "Gemini · Antigravity CLI",
        }.get(self.provider, self.provider.replace("_", " ").title())
        return self.text.get("cli_setup_provider_title", "{provider}").format(
            provider=display,
        )

    def _popup_title(self, action: str | None = None, *, auth=False) -> str:
        if auth or action == "login":
            key, fallback = "cli_setup_login", "Sign in"
        elif action == "install":
            key, fallback = "cli_setup_install", "Install CLI"
        elif action == "update":
            key, fallback = "cli_setup_update", "Update CLI"
        elif action == "verify":
            key, fallback = "cli_setup_test_model", "Test model"
        else:
            key, fallback = "cli_setup_check_account", "Check account"
        return self.text.get(key, fallback)

    def _provider_heading(self, model: str = "") -> str:
        provider = self._provider_title()
        if not model:
            return provider
        return self.text.get(
            "cli_setup_verify_heading", "{provider} · {model}",
        ).format(provider=provider, model=model)

    def _auth_title(self) -> str:
        account = {
            "codex_cli": "ChatGPT", "claude_cli": "Claude", "antigravity": "Gemini",
        }.get(self.provider)
        if account is None:
            return self._popup_title(auth=True)
        return self.text.get("cli_setup_auth_title", "Sign in to {account}").format(account=account)

    def show(self) -> bool:
        """Raise a retained challenge without starting another action."""
        if self._shutdown or self._auth_challenge is None:
            return False
        self._raise_popup()
        try:
            return self.dialog.isVisible()
        except RuntimeError:
            return False

    def start(
        self, action: str, *, snapshot: Any = None, model: str | None = None,
        updates: Mapping[str, str] | None = None, switch_npm: bool = False,
    ) -> bool:
        """``switch_npm``: an install that replaces an npm copy, asked by a click."""
        if action not in {"inspect", "install", "update", "login", "verify"}:
            return False
        if self._busy or self._shutdown:
            return False
        self._generation += 1
        generation = self._generation
        self._current_action = action
        self._switching = switch_npm and action == "install"
        perform = "switch_npm" if self._switching else action
        self._inspect_feedback_dismissed = False
        self._operation_snapshot = snapshot
        self._operation_model = str(model or "").strip() if action == "verify" else ""
        self._operation_updates = dict(self._updates if updates is None else updates)
        self._cancel_requested = False
        self._busy = True
        self._state = {
            "inspect": "checking", "install": "installing",
            "update": "updating", "login": "logging_in", "verify": "verifying",
        }[action]
        self._retry_action = ""
        self._retry_model = ""
        self.retry_button.hide()
        self.retry_button.setDefault(False)
        self.switch_button.hide()
        self.close_button.hide()
        self.cancel_button.setText(self.text.get("cli_setup_cancel", "Cancel"))
        self.cancel_button.show()
        self.details_button.setChecked(False)
        self.details_button.hide()
        self.details.clear()
        self._set_error_style(False)
        self.quota_notice.setVisible(action == "verify")
        self.dialog.setWindowTitle(self._popup_title(action))
        self.heading.setText(self._provider_heading(self._operation_model))
        self.title.setText(self._popup_title(action))
        self.status.setText(self._action_message(action))
        self._clear_challenge()
        if action == "verify" and not self._inline_verification:
            self._raise_popup()
        self._notify(self._action_started, self.provider, action, snapshot)
        self._notify(
            self._progress_changed, self.provider, action, snapshot,
            {"state": self._state},
        )
        selected_model = self._operation_model
        selected_updates = dict(self._operation_updates)

        def work():
            session = None
            try:
                if self._cancel_requested or self._shutdown:
                    return self._envelope(
                        generation, action, selected_model, snapshot,
                        {"state": "cancelled"},
                    )
                session = self._factory(
                    self.provider,
                    selected_model if action == "verify" else None,
                    selected_updates,
                )
                with self._session_lock:
                    if self._cancel_requested or self._shutdown:
                        cancelled = True
                    else:
                        self._session = session
                        cancelled = False
                if cancelled:
                    try:
                        session.cancel()
                    except Exception:
                        pass
                    return self._envelope(
                        generation, action, selected_model, snapshot,
                        {"state": "cancelled"},
                    )
                result = session.perform(
                    perform,
                    emit=lambda event: self._emit_event(
                        event, generation, action, selected_model, snapshot,
                    ),
                )
                result = dict(result) if isinstance(result, Mapping) else {"state": "error"}
                return self._envelope(
                    generation, action, selected_model, snapshot, result,
                )
            except Exception:
                return self._envelope(
                    generation, action, selected_model, snapshot,
                    {"state": "error", "message_key": "cli_setup_error"},
                )
            finally:
                with self._session_lock:
                    if self._session is session:
                        self._session = None

        self._future = self._executor.submit(work)
        self._future.add_done_callback(
            lambda future: self._worker_done(future, generation, action),
        )
        return True

    def _envelope(self, generation, action, model, snapshot, result):
        return {
            "generation": generation, "provider": self.provider,
            "action": action, "model": model, "snapshot": snapshot,
            "result": result,
        }

    def _emit_event(self, event, generation, action, model, snapshot) -> None:
        if isinstance(event, Mapping):
            try:
                self._signals.event.emit({
                    "generation": generation, "provider": self.provider,
                    "action": action, "model": model, "snapshot": snapshot,
                    "event": dict(event),
                })
            except RuntimeError:
                pass

    def _worker_done(self, future: Future, generation: int, action: str) -> None:
        try:
            result = future.result()
        except Exception:
            result = self._envelope(
                generation, action, self._operation_model,
                self._operation_snapshot,
                {"state": "error", "message_key": "cli_setup_error"},
            )
        try:
            self._signals.completed.emit(result)
        except RuntimeError:
            pass

    def _on_event(self, envelope: Mapping[str, Any]) -> None:
        if self._shutdown or self._cancel_requested or not self._matches(envelope):
            return
        event = envelope.get("event")
        if not isinstance(event, Mapping):
            return
        state = str(event.get("state") or "")
        if state:
            self._state = state
            self.status.setText(self._message(event))
        self._notify(
            self._progress_changed, self.provider, self._current_action,
            self._operation_snapshot, dict(event),
        )
        challenge_fields = {"code_mode", "code", "auth_url", "challenge_id", "code_length"}
        if state == "auth" or challenge_fields.intersection(event):
            self.dialog.setWindowTitle(self._popup_title(auth=True))
            self.heading.setText(self._provider_title())
            self.title.setText(self._auth_title())
            self.quota_notice.hide()
            self.close_button.show()
            self.cancel_button.setText(self.text.get("cli_setup_cancel_signin", "Cancel sign-in"))
            mode = str(event.get("code_mode") or "")
            code = event.get("code")
            auth_url = event.get("auth_url")
            challenge_id = event.get("challenge_id")
            challenge = (
                challenge_id if isinstance(challenge_id, str) and challenge_id
                else (mode, code if isinstance(code, str) else None,
                      auth_url if isinstance(auth_url, str) else None)
            )
            if challenge != self._auth_challenge:
                self._auth_challenge = challenge
                self._code_submitted = False
                self.code_length = None
                self.code_input.setEnabled(True)
                self.code_input.clear()
            if "auth_url" in event:
                self._cli_opened_url = (
                    self._validated_auth_url(auth_url) if event.get("opened_by_cli") else ""
                )
            if "code_mode" in event:
                display_code = mode == "display" and isinstance(code, str) and bool(code)
                input_code = mode == "input"
                if display_code:
                    self.code_label.setText(code)
                else:
                    self.code_label.clear()
                self.code_label.setVisible(display_code)
                self.copy_button.setVisible(display_code)
                self.code_card.setVisible(display_code)
                self.code_input.setVisible(input_code)
                self.submit_code_button.setVisible(input_code)
                instruction = self.text.get("cli_setup_auth", "Complete sign-in in the browser.")
                if self._cli_opened_url and not input_code:
                    instruction = self.text.get(
                        "cli_setup_auth_cli_opened",
                        "Complete sign-in in the browser. If the page does not open, select Open in browser.",
                    )
                if display_code:
                    instruction = self.text.get(
                        "cli_setup_auth_display_code", "Enter this code on the sign-in page.",
                    )
                elif input_code and self._cli_opened_url:
                    instruction = self.text.get(
                        "cli_setup_auth_code_if_shown",
                        "Complete sign-in in the browser. If the page does not open, select Open in browser. "
                        "Enter a code only if the page shows one.",
                    )
                elif input_code:
                    instruction = self.code_input.accessibleName() + "."
                self.instructions.setText(instruction)
                self.instructions.show()
            if "code_length" in event:
                length = event.get("code_length")
                self.code_length = length if type(length) is int and length > 0 else None
            if "auth_url" in event:
                self._auth_url = self._validated_auth_url(auth_url)
                self.open_button.setVisible(bool(self._auth_url))
            self.submit_code_button.setDefault(not self.code_input.isHidden())
            self.open_button.setDefault(bool(self._auth_url) and self.code_input.isHidden())
            self.status.setText(self.text.get("cli_setup_auth_waiting", "Waiting for sign-in…"))
            self._raise_popup()
            if (
                self._auth_url and self._auth_url != self._cli_opened_url
                and challenge not in self._opened_challenges
            ):
                self._opened_challenges.add(challenge)
                self._open_browser()
        if state == "auth":
            self.submit_code_button.setEnabled(
                _valid_code(self.code_input.text()) and not self._code_submitted
            )

    def _on_completed(self, envelope: Any) -> None:
        if not isinstance(envelope, Mapping) or not self._matches(envelope):
            return
        self._busy = False
        self._future = None
        result = envelope.get("result")
        if not isinstance(result, Mapping):
            result = {"state": "error", "message_key": "cli_setup_error"}
        result = dict(result)
        # The CLI's own words stay in this window: no callback receives them.
        output = result.pop("cli_output", "")
        if self._cancel_requested:
            result = {"state": "cancelled"}
        action = str(envelope.get("action") or self._current_action)
        state = str(result.get("state") or "error")
        self._state = state
        self._notify(
            self._progress_changed, self.provider, action,
            envelope.get("snapshot"), {"state": state, "busy": False},
        )
        if state == "cancelled":
            self._clear_challenge()
            self.hide()
            self._notify(
                self._state_changed, self.provider, action, result,
                envelope.get("snapshot"), envelope.get("model") or "",
            )
            return
        if state != "auth":
            self._clear_challenge()
        self.status.setText(self._message(result))
        self.cancel_button.hide()
        self.close_button.show()
        self._notify(
            self._state_changed, self.provider, action, result,
            envelope.get("snapshot"), envelope.get("model") or "",
        )
        if action == "inspect" and self._inspect_feedback_dismissed:
            return
        if action == "verify" and self._inline_verification:
            self.hide()
            return
        if (
            state in {
                "error", "network_error", "unsupported", "update_required",
                "account_denied", "model_unavailable", "rate_limited",
                "quota_exhausted",
            }
            or (action == "install" and state == "missing")
            or (action == "login" and state == "login_required")
            or (action == "verify" and state in {"login_required", "account_unverified"})
        ):
            retry_action = (
                "login" if action == "verify" and state in {
                    "login_required", "account_unverified",
                } else action
            )
            if action == "update" and result.get("update_completed") is True and state != "update_required":
                # The update itself went through; only the check after it failed.
                retry_action = "inspect"
            self._show_error(
                result, action=retry_action,
                model=str(envelope.get("model") or ""), output=output,
            )
        elif state in {"authenticated", "account_unverified", "verified", "login_required", "missing"}:
            self.retry_button.hide()
            self._retry_action = ""
            if action != "verify":
                self.quota_notice.hide()
                self._clear_challenge()
                self.hide()
            else:
                self._raise_popup()
        else:
            self._show_error(
                result, action=action, model=str(envelope.get("model") or ""), output=output,
            )

    def _show_error(
        self, result: Mapping[str, Any], *, action=None, model="", output="",
    ) -> None:
        action = str(action or self._current_action)
        self._retry_action = action
        self._retry_model = model
        state = result.get("state")
        if not isinstance(state, str) or state not in _ERROR_TITLES:
            state = "error"
        reason = result.get("message_key")
        if not isinstance(reason, str) or not reason.startswith("cli_setup_"):
            reason = ""
        reason = reason.removeprefix("cli_setup_")
        if reason not in _ERROR_TITLES:
            reason = state
        message_key = f"cli_setup_{reason}"
        title = (
            self.text.get(f"{message_key}_title", _ERROR_TITLES[reason])
            if reason != "error" else self._action_error_title(checking=action == "inspect")
        )
        self.dialog.setWindowTitle(self.text.get("cli_setup_popup_title", "CLI setup"))
        self.heading.setText(self._provider_heading(model if action == "verify" else ""))
        self.title.setText(title)
        self.quota_notice.hide()
        self.retry_button.setText(self._retry_label(action))
        # A switch is offered instead of retrying an update npm cannot do, and
        # never as the default button: it starts on a click, not on Enter.
        offer = reason == "npm_update_failed" and result.get("switch_available") is True
        self.switch_button.setVisible(offer)
        retry = not offer and reason != "switch_not_used"
        self.retry_button.setDefault(retry)
        self.retry_button.setVisible(retry)
        self.cancel_button.hide()
        self.close_button.show()
        detail = self._message({**result, "message_key": message_key})
        if reason == "process_error":
            detail = self.text.get(
                "cli_setup_process_popup_detail",
                "Callimachus could not complete the CLI process. Check that the CLI runs on this computer.",
            )
        self.status.setText(detail)
        self._set_error_style(True)
        show_details = reason != "codex_config_rejected" and (state != "error" or reason != "error")
        if show_details:
            self.details.setText(self.text.get(
                "cli_setup_technical_summary", "CLI status: {state}\nReason: {reason}",
            ).format(state=state, reason=reason) + (
                "\n\n" + self.text.get("cli_setup_cli_output", "What the CLI printed:")
                + "\n" + output if isinstance(output, str) and output else ""
            ))
        else:
            self.details_button.setChecked(False)
        self.details_button.setVisible(show_details)
        self._raise_popup()

    def _action_error_title(self, *, checking: bool = False) -> str:
        key, title = {
            "install": ("cli_setup_install_failed_title", "Installation failed"),
            "update": ("cli_setup_update_failed_title", "Update failed"),
            "login": ("cli_setup_signin_failed_title", "Sign-in failed"),
            "verify": ("cli_setup_test_failed", "Model test failed"),
        }.get(
            # After a completed update only the account check can have failed.
            "inspect" if checking else self._current_action,
            ("cli_setup_inspect_failed_title", "Account check failed"),
        )
        return self.text.get(key, title)

    def _set_error_style(self, active: bool) -> None:
        self.status.setProperty("cliSetupError", active)
        self.status.setMargin(8 if active else 0)
        style = self.status.style()
        style.unpolish(self.status)
        style.polish(self.status)

    def _show_details(self, expanded: bool) -> None:
        arrow = self.QtCore.Qt.ArrowType
        self.details_button.setArrowType(arrow.DownArrow if expanded else arrow.RightArrow)
        self.details.setVisible(expanded)
        if self.dialog.isVisible():
            self._fit_popup()

    def _retry_label(self, action: str) -> str:
        keys = {
            "install": "cli_setup_retry_install",
            "update": "cli_setup_retry_update",
            "login": "cli_setup_retry_login",
            "verify": "cli_setup_retry_verify",
            "inspect": "cli_setup_retry_inspect",
        }
        defaults = {
            "install": "Retry installation", "update": "Retry update",
            "login": "Retry sign-in", "verify": "Retry model test",
            "inspect": "Detect again",
        }
        return self.text.get(keys.get(action, "cli_setup_retry"), defaults.get(action, "Retry"))

    def _switch_native(self) -> None:
        self.start(
            "install", snapshot=self._operation_snapshot,
            updates=self._operation_updates, switch_npm=True,
        )

    def _retry(self) -> None:
        action = self._retry_action
        if not action or self._busy or self._shutdown:
            return
        if self._switching:
            self._switch_native()  # a plain install would stop at the npm copy
            return
        if self._retry_requested is not None:
            try:
                started = self._retry_requested(
                    self.provider, action, self._retry_model,
                )
            except Exception:
                started = False
            if started:
                self.hide()
            return
        started = self.start(
            action, snapshot=self._operation_snapshot,
            model=self._retry_model or None, updates=self._operation_updates,
        )
        if started:
            self.hide()

    def _action_message(self, action: str) -> str:
        key = {
            "inspect": "cli_setup_checking",
            "install": "cli_setup_installing",
            "update": "cli_setup_updating",
            "login": "cli_setup_logging_in",
            "verify": "cli_setup_verifying",
        }[action]
        defaults = {
            "inspect": "Checking the official CLI account…",
            "install": "Installing the official CLI…",
            "update": "Updating the official CLI…",
            "login": "Waiting for account sign-in…",
            "verify": "Testing the selected model…",
        }
        return self.text.get(key, defaults[action])

    def _message(self, result: Mapping[str, Any]) -> str:
        return cli_setup_message(self.text, result)

    def _validated_auth_url(self, value: Any) -> str:
        if not isinstance(value, str):
            return ""
        try:
            parts = urlsplit(value)
            host = (parts.hostname or "").casefold().rstrip(".")
            allowed = {
                "codex_cli": ("openai.com", "chatgpt.com"),
                "claude_cli": ("anthropic.com", "claude.ai"),
                "antigravity": ("google.com", "googleusercontent.com", "antigravity.google"),
            }.get(self.provider, ())
            trusted = any(host == domain or host.endswith("." + domain) for domain in allowed)
            return value if parts.scheme == "https" and trusted and not parts.username and not parts.password else ""
        except ValueError:
            return ""

    def _open_browser(self) -> None:
        if self._auth_url:
            opened = self.QtGui.QDesktopServices.openUrl(self.QtCore.QUrl(self._auth_url))
            if not opened:
                self.status.setText(self.text.get(
                    "cli_setup_browser_failed", "Could not open the browser. Select Open in browser to try again."
                ))
                self._fit_popup()

    def _copy_code(self) -> None:
        try:
            self.QtWidgets.QApplication.clipboard().setText(self.code_label.text())
            self.status.setText(self.text.get("cli_setup_code_copied", "Code copied."))
        except Exception:
            self.status.setText(self.text.get(
                "cli_setup_copy_failed", "Could not copy the code. Select it and copy manually."
            ))
        self._fit_popup()

    def _paste_code(self) -> None:
        """Paste and confirm. The clipboard is read only here and never logged."""
        value = (self.QtWidgets.QApplication.clipboard().text() or "").strip()
        if not value:
            self.status.setText(self.text.get(
                "cli_setup_paste_empty", "There is no text to paste",
            ))
        else:
            # textChanged would also send a fixed-length code: send it once, here.
            blocked = self.code_input.blockSignals(True)
            self.code_input.setText(value)
            self.code_input.blockSignals(blocked)
            if _valid_code(value):
                self._submit_code(value)
            else:
                self.status.setText(self.text.get(
                    "cli_setup_paste_invalid", "The pasted text is not a valid code.",
                ))
            self.submit_code_button.setEnabled(
                _valid_code(value) and not self._code_submitted
            )
        self._fit_popup()

    def _maybe_submit_fixed_code(self, value: str) -> None:
        if (
            self.code_length and len(value) == self.code_length
            and _valid_code(value) and not self._code_submitted
        ):
            self._submit_code(value)
        else:
            self.submit_code_button.setEnabled(
                _valid_code(value) and not self._code_submitted
            )

    def _submit_code(self, value: str) -> None:
        if self._code_submitted or not _valid_code(value):
            return
        with self._session_lock:
            session = self._session
        if session is None:
            return
        self._code_submitted = True
        self.code_input.setEnabled(False)
        try:
            session.submit_code(value.strip())
            self.status.setText(self.text.get("cli_setup_code_submitted", "Code submitted."))
        except Exception:
            self._code_submitted = False
            self.code_input.setEnabled(True)
            self.status.setText(self.text.get("cli_setup_error", "The CLI action could not be completed."))
        self._fit_popup()

    def cancel(self) -> None:
        """Explicitly cancel this controller's currently owned process."""
        if not self._busy:
            self.hide()
            return
        self._cancel_requested = True
        self._clear_challenge()
        self.hide()
        with self._session_lock:
            session = self._session
        if session is not None:
            try:
                session.cancel()
            except Exception:
                pass

    def dismiss_inspection_feedback(self) -> None:
        """An account check can finish after its Jury panel closes."""
        if self._current_action == "inspect":
            self._inspect_feedback_dismissed = True
            self.hide()

    def hide(self) -> None:
        """Hide the popup; the active process and challenge continue."""
        try:
            was_visible = self.dialog.isVisible()
            self.dialog.hide()
            if was_visible:
                self._notify(
                    self._popup_changed, self.provider, False,
                    self._operation_snapshot,
                )
        except RuntimeError:
            pass

    def shutdown(self, *_args) -> None:
        """Cancel this provider's process only when the application shuts down."""
        if self._shutdown:
            return
        self._shutdown = True
        self._cancel_requested = True
        self.hide()
        with self._session_lock:
            session = self._session
        if session is not None:
            try:
                session.cancel()
            except Exception:
                pass
        future = self._future
        if future is not None:
            future.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _clear_challenge(self) -> None:
        self._auth_challenge = None
        self._auth_url = ""
        self._cli_opened_url = ""
        self.instructions.hide()
        self.code_card.hide()
        self.code_label.clear()
        self.code_label.hide()
        self.copy_button.hide()
        self.open_button.hide()
        self.open_button.setDefault(False)
        self.code_input.clear()
        self.code_input.hide()
        self.submit_code_button.hide()
        self.submit_code_button.setDefault(False)
        self.code_length = None
        self._code_submitted = False

    def _raise_popup(self) -> None:
        was_visible = self.dialog.isVisible()
        self._sync_appearance()
        self._fit_popup()
        if not was_visible:
            self._notify(
                self._popup_changed, self.provider, True,
                self._operation_snapshot,
            )
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _reflow_rows(self, width: int) -> None:
        direction = self.QtWidgets.QBoxLayout.Direction
        margins = self.dialog.layout().contentsMargins()
        content_width = width - margins.left() - margins.right()
        visible_actions = [
            button for button in (
                self.cancel_button, self.close_button, self.open_button, self.retry_button,
                self.switch_button,
            )
            if not button.isHidden()
        ]
        actions_width = sum(button.sizeHint().width() for button in visible_actions)
        actions_width += self.buttons.spacing() * max(0, len(visible_actions) - 1)
        row_direction = direction.LeftToRight if actions_width <= content_width else direction.TopToBottom
        if self.buttons.direction() != row_direction:
            self.buttons.setDirection(row_direction)
        if not self.code_card.isHidden():
            card_margins = self.code_row.contentsMargins()
            card_width = (
                self.code_label.fontMetrics().horizontalAdvance(self.code_label.text())
                + self.copy_button.sizeHint().width() + self.code_row.spacing()
                + card_margins.left() + card_margins.right()
            )
            code_direction = direction.LeftToRight if card_width <= content_width else direction.TopToBottom
            if self.code_row.direction() != code_direction:
                self.code_row.setDirection(code_direction)

    def _fit_popup(self) -> None:
        screen = self.dialog.screen()
        maximum_width = 480
        maximum_height = 640
        if screen is not None:
            available = screen.availableGeometry()
            maximum_width = min(maximum_width, max(280, available.width() - 40))
            maximum_height = max(180, available.height() - 40)
        self.dialog.setMinimumWidth(min(320, maximum_width))
        self.dialog.setMaximumWidth(maximum_width)
        self.dialog.setMaximumHeight(maximum_height)
        width = min(maximum_width, max(self.dialog.minimumWidth(), self.dialog.width()))
        self._reflow_rows(width)
        labels = (
            self.heading, self.title, self.instructions, self.status,
            self.quota_notice, self.code_label, self.details,
        )
        for label in labels:
            label.setMinimumHeight(0)
        layout = self.dialog.layout()
        layout.invalidate()
        layout.activate()
        # QLabel's word-wrap height is width-dependent. Recompute it after the
        # dialog width has been constrained, then let the dialog grow vertically.
        height = self.dialog.minimumHeight()
        self.dialog.resize(width, max(height, layout.totalHeightForWidth(width)))
        for _ in range(2):
            for label in labels:
                if label.isVisibleTo(self.dialog) and label.hasHeightForWidth() and label.width() > 0:
                    label.setMinimumHeight(max(0, label.heightForWidth(label.width())))
            layout.invalidate()
            layout.activate()
            desired_height = max(layout.sizeHint().height(), layout.totalHeightForWidth(width))
            height = min(
                maximum_height,
                max(self.dialog.minimumHeight(), desired_height),
            )
            self.dialog.resize(width, height)
            layout.invalidate()
            layout.activate()
        if screen is not None and self.dialog.isVisible():
            frame = self.dialog.frameGeometry()
            x = min(max(frame.x(), available.x()), available.right() - frame.width() + 1)
            y = min(max(frame.y(), available.y()), available.bottom() - frame.height() + 1)
            if (x, y) != (frame.x(), frame.y()):
                self.dialog.move(x, y)

    def _fit_visible_popup(self) -> None:
        if self.dialog.isVisible():
            self._fit_popup()

    def _matches(self, envelope: Mapping[str, Any]) -> bool:
        return (
            envelope.get("generation") == self._generation
            and envelope.get("provider") == self.provider
            and envelope.get("action") == self._current_action
            and envelope.get("model") == self._operation_model
            and envelope.get("snapshot") == self._operation_snapshot
        )

    @staticmethod
    def _notify(callback, *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:
            pass


def _valid_code(value: str) -> bool:
    # The same text the setup service accepts: printable ASCII, 256 at most.
    return isinstance(value, str) and 0 < len(value.strip()) <= 256 and not any(
        not 32 <= ord(character) < 127 for character in value
    )
