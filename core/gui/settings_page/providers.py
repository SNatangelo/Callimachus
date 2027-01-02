"""Settings provider key checks, secrets and signing key for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import import_module
from pathlib import Path

_SIGNING_KEY_FILE = "CITATION_VERIFIER_SIGNING_KEY_FILE"


@lru_cache(maxsize=None)
def _settingsproviderscontroller_class(QtCore, QtWidgets):
    class SettingsProvidersController:
        def __init__(self, window, *, QtGui, credential_recovery_callback, credential_recovery_state_loader, provider_check_callback, signing_key_generator, source_service_check_callback, text):
            self.window = window
            self.QtGui = QtGui
            self.credential_recovery_callback = credential_recovery_callback
            self.credential_recovery_state_loader = credential_recovery_state_loader
            self.provider_check_callback = provider_check_callback
            self.signing_key_generator = signing_key_generator
            self.source_service_check_callback = source_service_check_callback
            self.text = text

        def _stop_source_service_check_watchdog(
            self, kind: str, token: int | None = None,
        ):
            window = self.window
            current = window._source_service_check_watchdogs.get(kind)
            if current is None or (token is not None and current[0] != token):
                return
            window._source_service_check_watchdogs.pop(kind, None)
            timer = current[1]
            timer.stop()
            timer.deleteLater()

        def _attach_api_key_action(self, name, editor, provider):
            window = self.window
            QtGui = self.QtGui
            source_service_check_callback = self.source_service_check_callback
            import weakref
            from core.gui.settings.services import KEY_PORTALS
            if name not in KEY_PORTALS:
                return
            action = QtWidgets.QPushButton(editor)
            action.setObjectName("apiKeyAction")
            action.setFixedHeight(28)
            action.setMinimumWidth(76)
            action.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            layout = QtWidgets.QHBoxLayout(editor)
            layout.setContentsMargins(0, 0, 5, 0)
            layout.addStretch()
            layout.addWidget(action, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
            editor.setTextMargins(0, 0, 88, 0)
            window._api_key_actions[name] = (weakref.ref(action), weakref.ref(editor), provider)

            def changed(_value):
                window._service_check_state.pop(name, None)
                window._invalidate_load("source_service_check:" + name)
                window._refresh_api_key_actions()
            editor.textEdited.connect(changed)
            action.clicked.connect(
                lambda: window._settings_providers_controller._api_key_action_clicked(
                    name, editor, provider,
                )
            )
            window._refresh_api_key_actions()

        def _api_key_action_clicked(self, name, editor, provider):
            window = self.window
            QtGui = self.QtGui
            from core.gui.settings.services import KEY_PORTALS
            if not editor.text().strip() and not editor.property("secretConfigured"):
                QtGui.QDesktopServices.openUrl(QtCore.QUrl(KEY_PORTALS[name]))
            elif provider:
                window._start_provider_check(provider)
                window._refresh_api_key_actions()
            elif self.source_service_check_callback is not None:
                window._start_source_service_check(name)

        def _attach_api_key_row(
            self, name, editor, provider, layout, *, configured, external,
        ):
            """Key row controls: state chip and actions after the field."""
            window = self.window
            QtGui = self.QtGui
            text = self.text
            import weakref
            from core.gui.settings.services import KEY_PORTALS
            from . import rows as grid
            field = editor.parentWidget()
            hidden_value = external and configured
            if hidden_value:
                editor.setReadOnly(True)
                editor.setEchoMode(QtWidgets.QLineEdit.EchoMode.Normal)
                editor.setText(text["api_key_env_value"])
                editor.setPlaceholderText("")
                # A managed value cannot be replaced from the app.
                editor.removeEventFilter(window)
            elif not configured:
                editor.setPlaceholderText(text["api_key_paste"])
            chip = grid.make_chip(QtCore, QtWidgets, field)
            layout.addWidget(chip)
            portal = KEY_PORTALS.get(name, "")
            if not portal:
                if external:
                    grid.set_chip(
                        QtCore, QtGui, chip, text["setting_chip_external"],
                        icon_key="console",
                    )
                else:
                    grid.set_chip(
                        QtCore, QtGui, chip,
                        text["setting_configured" if configured else "setting_unconfigured"],
                    )
                return
            chip.setVisible(False)
            primary = QtWidgets.QPushButton(field)
            primary.setObjectName("apiKeyAction")
            primary.setProperty("keyRow", True)
            primary.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            primary.setProperty("atlasIconSize", 14)
            primary.setIconSize(QtCore.QSize(14, 14))
            link = grid.make_icon_button(
                QtCore, QtGui, QtWidgets, field, "external", 16, window._dark,
                name="apiKeyPortal",
            )
            link.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            link.clicked.connect(
                lambda _checked=False: QtGui.QDesktopServices.openUrl(QtCore.QUrl(portal))
            )
            layout.addWidget(primary)
            layout.addWidget(link)
            primary._key_row = {"chip": chip, "link": link, "external": external}
            window._api_key_actions[name] = (weakref.ref(primary), weakref.ref(editor), provider)

            def changed(_value):
                window._service_check_state.pop(name, None)
                window._invalidate_load("source_service_check:" + name)
                window._refresh_api_key_actions()
            editor.textEdited.connect(changed)
            primary.clicked.connect(
                lambda _checked=False: self._api_key_action_clicked(name, editor, provider)
            )
            window._refresh_api_key_actions()

        def _fail_source_service_check(self, name: str, message: str):
            window = self.window
            window._service_check_state[name] = {"ok": False, "error": message}
            window._refresh_api_key_actions()
            window._show_provider_check_warning(message)

        def _expire_source_service_check(self, name: str, kind: str, token: int):
            window = self.window
            text = self.text
            current = window._source_service_check_watchdogs.get(kind)
            if current is None or current[0] != token:
                return
            if window._load_closed or window._load_tokens.get(kind) != token:
                window._stop_source_service_check_watchdog(kind, token)
                return
            window._invalidate_load(kind)
            window._fail_source_service_check(
                name, text["source_service_check_timeout"],
            )

        def _start_source_service_check(self, name: str):
            window = self.window
            source_service_check_callback = self.source_service_check_callback
            text = self.text
            _SOURCE_SERVICE_CHECK_TIMEOUT_MS = import_module("core.gui.desktop")._SOURCE_SERVICE_CHECK_TIMEOUT_MS
            kind = "source_service_check:" + name
            if (
                window._load_closed or window._load_pool is None
                or kind in window._loading_kinds
            ):
                return
            window._service_check_state[name] = {"checking": True}
            window._refresh_api_key_actions()
            try:
                window._queue_load(
                    kind,
                    lambda delta=dict(window._settings_dirty):
                        source_service_check_callback(name, delta),
                )
            except Exception:
                window._invalidate_load(kind)
                window._fail_source_service_check(name, text["provider_check_error"])
                return
            token = window._load_tokens.get(kind, 0)
            if kind not in window._loading_kinds or kind not in window._load_futures:
                window._fail_source_service_check(name, text["provider_check_error"])
                return
            watchdog = QtCore.QTimer(window)
            watchdog.setSingleShot(True)
            watchdog.timeout.connect(
                lambda n=name, k=kind, t=token:
                    window._expire_source_service_check(n, k, t)
            )
            window._source_service_check_watchdogs[kind] = (token, watchdog)
            watchdog.start(max(1, int(_SOURCE_SERVICE_CHECK_TIMEOUT_MS)))

        def _refresh_api_key_actions(self):
            window = self.window
            provider_check_callback = self.provider_check_callback
            source_service_check_callback = self.source_service_check_callback
            text = self.text
            for name, (button_ref, editor_ref, provider) in list(window._api_key_actions.items()):
                button, editor = button_ref(), editor_ref()
                if button is None or editor is None:
                    window._api_key_actions.pop(name, None)
                    continue
                try:
                    filled = bool(editor.text().strip()) or bool(editor.property("secretConfigured"))
                    state = (window._provider_check_state.get(provider) or {}) if provider else (window._service_check_state.get(name) or {})
                    checking = bool(state.get("checking") or state.get("status") == "checking")
                    can_check = provider_check_callback is not None if provider else source_service_check_callback is not None
                    button.setEnabled(not checking and (not filled or can_check))
                    # Checking a model provider also saves its pending changes.
                    saves = bool(provider and window._provider_check_updates(provider))
                    recheck_tip = text["api_key_recheck_saves" if saves else "api_key_recheck"]
                    status = "success" if state.get("ok") or state.get("status") == "success" else "error" if state.get("ok") is False or state.get("status") == "error" else ""
                    key_row = getattr(button, "_key_row", None)
                    if key_row is not None:
                        self._present_key_row(name, button, key_row, filled, checking, status, recheck_tip)
                    else:
                        from core.gui.settings.services import KEY_PORTALS
                        button.setText(
                            text["api_key_checking"] if checking and filled
                            else text["api_key_verified"] if filled and status == "success"
                            else text["api_key_check"] if filled else text["api_key_get"]
                        )
                        editor.setTextMargins(0, 0, max(76, button.sizeHint().width()) + 12, 0)
                        button.setToolTip(KEY_PORTALS[name] if not filled else recheck_tip if status == "success" else text["provider_check_saves_tip" if provider else "provider_check_button"])
                    button.setProperty("checkStatus", status if filled else "")
                    button.style().unpolish(button)
                    button.style().polish(button)
                except RuntimeError:
                    window._api_key_actions.pop(name, None)

        def _present_key_row(self, name, button, key_row, filled, checking, status, recheck_tip):
            """Show the state chip and the right actions for one API-key row."""
            window = self.window
            text = self.text
            from urllib.parse import urlsplit
            from core.gui.settings.services import KEY_PORTALS
            from ..presentation.icons import icon
            from . import rows as grid
            host = urlsplit(KEY_PORTALS[name]).hostname or KEY_PORTALS[name]
            open_text = text["api_key_open_portal"].format(host=host)
            # A model provider's check saves its pending changes; a source
            # service check does not.
            provider = window._api_key_actions[name][2]
            check_tip = text["provider_check_saves_tip" if provider else "provider_check_button"]
            chip, link = key_row["chip"], key_row["link"]
            link.setToolTip(open_text)
            link.setAccessibleName(open_text)
            link.setVisible(filled)
            failed = filled and status == "error" and not checking
            verified = filled and status == "success" and not checking
            if not filled:
                label, glyph, tip = text["api_key_get"], "external", open_text
            elif checking:
                label, glyph, tip = text["api_key_checking"], "check", check_tip
            elif verified:
                label, glyph, tip = "", "refresh", recheck_tip
            elif failed:
                label, glyph, tip = text["api_key_retry"], "refresh", check_tip
            else:
                label, glyph, tip = text["api_key_check"], "check", check_tip
            button.setText(label)
            button.setToolTip(tip)
            button.setAccessibleName(label or text["api_key_check"])
            button.setProperty("atlasIcon", glyph)
            button.setIcon(icon(
                QtCore, self.QtGui, glyph,
                grid.theme_ink(window._dark), 14,
            ))
            if key_row["external"]:
                grid.set_chip(
                    QtCore, self.QtGui, chip, text["setting_chip_external"],
                    icon_key="console",
                )
                chip.setVisible(True)
            elif verified:
                grid.set_chip(
                    QtCore, self.QtGui, chip, text["api_key_verified"],
                    kind="success", icon_key="check",
                )
                chip.setVisible(True)
            elif failed:
                grid.set_chip(
                    QtCore, self.QtGui, chip, text["api_key_invalid"],
                    kind="danger", icon_key="warning",
                )
                chip.setVisible(True)
            else:
                chip.setVisible(False)

        def _begin_secret_replacement(self, name, editor):
            window = self.window
            if name not in window._settings_replacing:
                window._settings_replacing.add(name)
                editor.setReadOnly(False)
                editor.clear()
                window._invalidate_provider_catalog_for_setting(name)
            editor.setFocus()

        def _stage_secret(self, name: str, value: str):
            window = self.window
            window._settings_revision += 1
            # An empty field means "do not replace"; the existing secret remains intact.
            window._invalidate_provider_catalog_for_setting(name)
            if value:
                window._settings_dirty[name] = value
            else:
                window._settings_dirty.pop(name, None)
            window._update_settings_footer_labels()

        def _restore_empty_secret(self, name, editor):
            window = self.window
            if name in window._settings_replacing and not editor.text() and name not in window._settings_dirty:
                window._settings_replacing.discard(name)
                editor.setReadOnly(True)
                editor.setText("••••••••")

        def _add_signing_key_settings(self, card=None):
            window = self.window
            credential_recovery_callback = self.credential_recovery_callback
            credential_recovery_state_loader = self.credential_recovery_state_loader
            text = self.text
            from . import rows as grid
            if credential_recovery_state_loader is not None and credential_recovery_callback is not None:
                if credential_recovery_state_loader().get("pending"):
                    recover = QtWidgets.QPushButton(text["credential_recovery_title"], window)
                    recover.setObjectName("credentialRecoveryButton")
                    recover.clicked.connect(window._offer_credential_recovery)
                    window.settings_layout.insertWidget(0, recover)
            if card is None:
                card = grid.new_section(QtWidgets, window.settings_content)
                window.settings_layout.addWidget(card)
            control = QtWidgets.QWidget(card)
            stack = QtWidgets.QVBoxLayout(control)
            stack.setContentsMargins(0, 0, 0, 0)
            stack.setSpacing(8)
            actions = QtWidgets.QHBoxLayout()
            actions.setSpacing(8)
            stack.addLayout(actions)
            button = QtWidgets.QPushButton(text["generate_signing_key"], control)
            button.setObjectName("signingKeyAction")
            button.setProperty("atlasIcon", "refresh")
            button.setProperty("atlasIconSize", 16)
            from ..presentation.icons import icon
            button.setIcon(icon(QtCore, self.QtGui, "refresh", grid.theme_ink(window._dark), 16))
            button.clicked.connect(window._generate_signing_key)
            window.signing_key_button = button
            window._settings_search_targets["signingKeyAction"] = button
            actions.addWidget(button)
            if any(
                row.get("name") == _SIGNING_KEY_FILE for row in window._settings_rows
            ):
                choose = QtWidgets.QPushButton(text["signing_key_choose_file"], control)
                choose.setObjectName("signingKeyFileButton")
                choose.clicked.connect(self._choose_signing_key_file)
                actions.addWidget(choose)
            actions.addStretch(1)
            status = QtWidgets.QLabel(window._signing_key_feedback, control)
            status.setObjectName("settingNote")
            status.setWordWrap(True)
            window.signing_key_status = status
            stack.addWidget(status)
            grid.add_row(
                QtCore, self.QtGui, QtWidgets, card, name="signingKeyAction",
                label_text=text["signing_key_label"], help_text=text["signing_key_help"],
                control=control, dark=window._dark, align_left=False,
                help_accessible=text.get("setting_help_for", "Help for {setting}").format(
                    setting=text["signing_key_label"]
                ),
            )
            window._refresh_signing_key_controls()

        def _signing_key_action_state(self) -> str:
            window = self.window
            if not window._settings_loaded:
                return "unknown"
            key_row = next((
                row for row in window._settings_rows
                if row.get("name") == "CITATION_VERIFIER_SIGNING_KEY"
            ), None)
            if key_row is not None:
                source = str(key_row.get("source") or "")
                configured = bool(key_row.get("configured"))
                if source == "credential_store" and configured:
                    return "configured"
                if source == "environment":
                    return "external_configured" if configured else "external_unconfigured"
                if source == "env_file" and configured:
                    return "external_configured"
                if configured:
                    return "external_configured"

            path_row = next((
                row for row in window._settings_rows
                if row.get("name") == "CITATION_VERIFIER_SIGNING_KEY_FILE"
            ), None)
            if path_row is not None and path_row.get("configured"):
                path = str(path_row.get("value") or "").strip()
                if not path:
                    return "unknown"
                try:
                    if Path(path).exists():
                        return "configured"
                except OSError:
                    return "unknown"
            return "absent"

        def _refresh_signing_key_controls(self):
            window = self.window
            text = self.text
            button = getattr(window, "signing_key_button", None)
            status_label = getattr(window, "signing_key_status", None)
            state = window._signing_key_action_state()
            try:
                if button is not None:
                    button.setText(
                        text["signing_key_regenerate"]
                        if state in {"configured", "external_configured"}
                        else text["signing_key_action_unknown"]
                        if state == "unknown"
                        else text["generate_signing_key"]
                    )
                    button.setEnabled(state in {"absent", "configured"})
                if status_label is not None:
                    status = window._signing_key_feedback
                    state_message = (
                        text["signing_key_external"]
                        if state in {"external_configured", "external_unconfigured"}
                        else text["signing_key_status_unknown"]
                        if state == "unknown" else ""
                    )
                    location = self._signing_key_file_value()
                    file_message = (
                        text["signing_key_file_at"].format(path=location)
                        if location and location not in status else ""
                    )
                    status_label.setText("\n".join(
                        part for part in (status, file_message, state_message) if part
                    ))
                    status_label.setVisible(bool(status_label.text()))
                    # The wrapped note changes height with its text: drop every cached
                    # layout above it so the row, card and page grow to fit.
                    ancestor = status_label
                    while ancestor is not None and ancestor is not window.settings_content:
                        if ancestor.layout() is not None:
                            ancestor.layout().invalidate()
                        ancestor = ancestor.parentWidget()
                    status_label.updateGeometry()
                    window.settings_content.layout().invalidate()
            except RuntimeError:
                # A category rebuild can retire the previous controls before
                # Qt delivers their deferred deletion events.
                return

        def _signing_key_file_value(self) -> str:
            """The configured key-file path, staged edits first."""
            window = self.window
            if _SIGNING_KEY_FILE in window._settings_dirty:
                return window._settings_dirty[_SIGNING_KEY_FILE].strip()
            return next((
                str(row.get("value") or "").strip() for row in window._settings_rows
                if row.get("name") == _SIGNING_KEY_FILE
            ), "")

        def _choose_signing_key_file(self):
            window = self.window
            text = self.text
            current = self._signing_key_file_value()
            path, _filter = QtWidgets.QFileDialog.getOpenFileName(
                window, text["signing_key_choose_title"], current,
            )
            if not path:
                return
            window._stage_setting(_SIGNING_KEY_FILE, path)
            self._refresh_signing_key_controls()

        def _generate_signing_key(self):
            window = self.window
            QtGui = self.QtGui
            signing_key_generator = self.signing_key_generator
            text = self.text
            state = window._signing_key_action_state()
            if state in {"unknown", "external_configured", "external_unconfigured"}:
                window._refresh_signing_key_controls()
                return
            regenerate = state == "configured"
            if regenerate:
                dialog = QtWidgets.QMessageBox(window)
                dialog.setObjectName("signingKeyRegenerationDialog")
                dialog.setIcon(QtWidgets.QMessageBox.Icon.Question)
                QtWidgets.QWidget.setWindowTitle(
                    dialog, text["signing_key_regenerate_title"]
                )
                dialog.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                dialog.setText(text["signing_key_regenerate_confirmation"])
                regenerate_button = dialog.addButton(
                    text["signing_key_regenerate_action"],
                    QtWidgets.QMessageBox.ButtonRole.DestructiveRole,
                )
                regenerate_button.setObjectName("dangerButton")
                cancel = dialog.addButton(
                    text["cancel_action"],
                    QtWidgets.QMessageBox.ButtonRole.RejectRole,
                )
                cancel.setObjectName("signingKeyCancel")
                dialog.setDefaultButton(cancel)
                dialog.setEscapeButton(cancel)
                from ..presentation.icons import icon as atlas_icon
                icon_color = "#e6edf6" if window._dark else "#11183c"
                dialog.setIconPixmap(
                    atlas_icon(QtCore, QtGui, "help", color=icon_color, size=36).pixmap(
                        QtCore.QSize(36, 36)
                    )
                )
                window._prepare_confirmation_dialog(dialog)
                dialog.exec()
                confirmed = dialog.clickedButton() is regenerate_button
                dialog.deleteLater()
                if not confirmed:
                    return
            staged = dict(window._settings_dirty)
            replacing = set(window._settings_replacing)
            try:
                result = (
                    signing_key_generator(regenerate=True)
                    if regenerate else signing_key_generator()
                ) or {}
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(window, text["tab_settings"], str(exc))
                return
            path = str(result.get("path") or "")
            created = bool(result.get("created"))
            status = (
                text["signing_key_regenerated"] if result.get("regenerated")
                else text["signing_key_created"] if created
                else text["signing_key_exists"]
            )
            storage = str(result.get("storage") or "")
            storage_label = (
                text.get("signing_key_source_" + storage, "")
                if storage in {"keyring", "environment"} else ""
            )
            location = path or storage_label
            message = f"{status}{': ' + location if location else ''}"
            window._signing_key_feedback = message
            # Reload inventory state, retaining the current settings draft.
            window._settings_loaded = False
            window._refresh_signing_key_controls()
            window._refresh_static_tabs()
            window._settings_dirty.update(staged)
            window._settings_replacing.update(replacing)
            window.settings_tabs.select("general")
            window._render_settings_category("general")
            window._refresh_signing_key_controls()

            window.statusBar().showMessage(message, 12_000)

    return SettingsProvidersController


def build_settings_providers_controller(window, QtCore, QtWidgets, **dependencies):
    return _settingsproviderscontroller_class(QtCore, QtWidgets)(window, **dependencies)
