"""Settings staged changes, save, language and transfer for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache

from core.gui.settings.preferences import _is_secret_setting_name


@lru_cache(maxsize=None)
def _settingspreferencescontroller_class(QtCore, QtWidgets):
    class SettingsPreferencesController:
        def __init__(self, window, *, QtGui, preference_saver, settings_loader, settings_saver, settings_transfer_callback, text):
            self.window = window
            self.QtGui = QtGui
            self.preference_saver = preference_saver
            self.settings_loader = settings_loader
            self.settings_saver = settings_saver
            self.settings_transfer_callback = settings_transfer_callback
            self.text = text

        def _show_library_transfer_notice(self, message: str, *, details=None):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            from ..shell.messages import compact_message_dialog
            dialog = compact_message_dialog(
                window, QtCore, QtGui, QtWidgets,
                title=text["tab_cache"], message=message, dark=window._dark,
                confirm_label=text["close"], icon_name="warning",
                details=details, details_label=text["details"],
                object_name="libraryTransferNotice",
            )
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()

        def _apply_settings_payload(self, settings_payload):
            window = self.window
            if not window._settings_loaded or not window._settings_dirty:
                staged = dict(window._settings_dirty)
                replacing = set(window._settings_replacing)
                if isinstance(settings_payload, Mapping):
                    settings = [{"group": "advanced", "label": key, "name": key,
                                 "control": "secret" if _is_secret_setting_name(str(key)) else "text",
                                 "configured": bool(value), "value": "" if _is_secret_setting_name(str(key)) else value,
                                 "source": ""}
                                for key, value in sorted(settings_payload.items())]
                else:
                    settings = list(settings_payload)
                window._render_settings(settings)
                if staged or replacing:
                    window._settings_dirty.update(staged)
                    window._settings_replacing.update(replacing)
                    window._render_settings_category(
                        window.settings_tabs.current_key()
                    )

        def _add_personalization_settings(self, card=None):
            window = self.window
            text = self.text
            from . import rows as grid
            card = card or self._standalone_card()
            def row(name, label_key, default, control):
                label = text.get(label_key, default)
                grid.add_row(
                    QtCore, self.QtGui, QtWidgets, card, name=name, label_text=label,
                    help_text="", control=control,
                    dark=window._dark, align_left=True,
                )
            theme = QtWidgets.QWidget(card)
            theme.setObjectName("appearanceTheme")
            themes = QtWidgets.QHBoxLayout(theme)
            themes.setContentsMargins(0, 0, 0, 0)
            group = QtWidgets.QButtonGroup(theme)
            group.setExclusive(True)
            theme_target = None
            for dark, name, key in ((False, "appearanceLight", "theme_light_choice"), (True, "appearanceDark", "theme_dark_choice")):
                button = QtWidgets.QPushButton(text[key], theme)
                button.setObjectName(name)
                button.setCheckable(True)
                button.setChecked(window._dark == dark)
                group.addButton(button)
                button.clicked.connect(lambda _checked=False, value=dark: window._apply_theme(value))
                themes.addWidget(button)
                if theme_target is None:
                    theme_target = button
            window._settings_search_targets["appearanceTheme"] = theme_target
            row("appearanceTheme", "appearance_theme", "Theme", theme)
            font = QtWidgets.QWidget(card)
            font.setObjectName("appearanceFont")
            sizes = QtWidgets.QHBoxLayout(font)
            sizes.setContentsMargins(0, 0, 0, 0)
            font_targets = []
            for name, label, delta, enabled in (("appearanceSmaller", "A−", -1, window._font_size > 11), ("appearanceReset", text["appearance_reset"], None, window._font_size != 16), ("appearanceLarger", "A+", 1, window._font_size < 18)):
                button = QtWidgets.QPushButton(label, font)
                button.setObjectName(name)
                button.setEnabled(enabled)
                button.clicked.connect(lambda _checked=False, change=delta: window._change_font_size(16 - window._font_size if change is None else change))
                sizes.addWidget(button)
                if button.isEnabled():
                    font_targets.append(button)
            if font_targets:
                window._settings_search_targets["appearanceFont"] = font_targets[0]
            row("appearanceFont", "appearance_font", "Text size", font)
            console = QtWidgets.QCheckBox(card)
            console.setObjectName("enableCliConsole")
            console.setAccessibleName(text.get("enable_cli_console", "Enable CLI console"))
            console.setChecked(window._console_enabled)
            console.setEnabled(not window._console_controller.is_running)
            console.toggled.connect(window._set_console_enabled)
            window._settings_search_targets["enableCliConsole"] = console
            row("enableCliConsole", "enable_cli_console", "Enable CLI console", console)

        def _standalone_card(self):
            """A section card appended straight to the page (callers without a card)."""
            from . import rows as grid
            window = self.window
            card = grid.new_section(QtWidgets, window.settings_content)
            window.settings_layout.addWidget(card)
            return card

        def _add_search_settings(self, card=None):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            from core.gui.settings.services import SEARCH_PRESETS
            from ..presentation.icons import icon
            from . import rows as grid
            card = card or self._standalone_card()
            selector = QtWidgets.QComboBox(card)
            selector.setObjectName("guidedSearchProvider")
            window._settings_search_targets["guidedSearchProvider"] = selector
            window._style_combo_popup(selector)
            for label, key, url in SEARCH_PRESETS:
                selector.addItem(icon(QtCore, QtGui, key), label, url)
            selector.addItem(text["search_custom"], "custom")
            url_name = "CITATION_VERIFIER_GUIDED_SEARCH_URL"
            query_name = "CITATION_VERIFIER_GUIDED_SEARCH_QUERY"
            current_url = window._settings_dirty.get(url_name, window._settings_initial.get(url_name, SEARCH_PRESETS[0][2]))
            current_query = window._settings_dirty.get(query_name, window._settings_initial.get(query_name, "{raw_entry}"))
            found = selector.findData(current_url)
            selector.setCurrentIndex(found if found >= 0 and current_query == "{raw_entry}" else selector.findData("custom"))
            draft = {"url": current_url, "query": current_query} if selector.currentData() == "custom" else {"url": "", "query": "{raw_entry}"}
            url = QtWidgets.QLineEdit(current_url, card)
            url.setObjectName("guidedSearchUrl")
            url.setPlaceholderText("https://example.com/search?q={query}")
            query = QtWidgets.QLineEdit(current_query, card)
            query.setObjectName("guidedSearchQuery")
            query.setPlaceholderText("{raw_entry}")
            help_for = text.get("setting_help_for", "Help for {setting}")
            url_label = text["setting_CITATION_VERIFIER_GUIDED_SEARCH_URL_label"]
            query_label = text["setting_CITATION_VERIFIER_GUIDED_SEARCH_QUERY_label"]
            url_help = text["setting_CITATION_VERIFIER_GUIDED_SEARCH_URL_help"].replace(
                "https://www.google.com/search?q={query}", "https://example.com/search?q={query}"
            )
            grid.add_row(
                QtCore, QtGui, QtWidgets, card, name="guidedSearchProvider",
                label_text=text["search_engine"], help_text="", control=selector,
                dark=window._dark,
            )
            url_row = grid.add_row(
                QtCore, QtGui, QtWidgets, card, name=url_name, label_text=url_label,
                help_text=url_help, control=url, dark=window._dark,
                help_accessible=help_for.format(setting=url_label),
            )
            query_row = grid.add_row(
                QtCore, QtGui, QtWidgets, card, name=query_name, label_text=query_label,
                help_text=text["setting_CITATION_VERIFIER_GUIDED_SEARCH_QUERY_help"],
                control=query, dark=window._dark,
                help_accessible=help_for.format(setting=query_label),
            )
            is_custom = selector.currentData() == "custom"
            if is_custom:
                window._settings_search_targets[url_name] = url
                window._settings_search_targets[query_name] = query
            for custom_row in (url_row, query_row):
                grid.set_row_visible(custom_row, is_custom)
            def edit_url(value):
                draft["url"] = value
                window._stage_setting(url_name, value)
            def edit_query(value):
                draft["query"] = value
                window._stage_setting(query_name, value)
            url.textEdited.connect(edit_url)
            query.textEdited.connect(edit_query)
            def choose(_index):
                is_custom = selector.currentData() == "custom"
                for custom_row in (url_row, query_row):
                    grid.set_row_visible(custom_row, is_custom)
                if is_custom:
                    url.setText(draft["url"])
                    query.setText(draft["query"])
                    window._settings_search_targets[url_name] = url
                    window._settings_search_targets[query_name] = query
                else:
                    url.setText(str(selector.currentData()))
                    query.setText("{raw_entry}")
                    window._settings_search_targets.pop(url_name, None)
                    window._settings_search_targets.pop(query_name, None)
                window._stage_setting(url_name, url.text())
                window._stage_setting(query_name, query.text())
                window._build_settings_search_index()
                window._refresh_settings_search_results()
            selector.currentIndexChanged.connect(choose)

        def _add_settings_transfer_controls(self, card=None):
            window = self.window
            settings_transfer_callback = self.settings_transfer_callback
            text = self.text
            from . import rows as grid
            card = card or self._standalone_card()
            control = QtWidgets.QWidget(card)
            row = QtWidgets.QHBoxLayout(control)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            window._settings_transfer_row = row
            for action in ("export", "import", "reset"):
                if action == "reset":
                    row.addSpacing(12)
                    window._settings_transfer_reset_gap_index = row.count() - 1
                button = QtWidgets.QPushButton(text["settings_action_" + action], control)
                button.setObjectName("dangerButton" if action == "reset" else "settingsTransfer" + action.title())
                button.setAccessibleName(text["settings_" + action])
                button.setToolTip(text["settings_" + action + "_note"])
                button.setEnabled(settings_transfer_callback is not None)
                button.clicked.connect(lambda _checked=False, value=action: window._transfer_settings(value))
                row.addWidget(button)
            grid.add_row(
                QtCore, self.QtGui, QtWidgets, card, name="__settings_transfer__",
                label_text=text["settings_saved_label"], help_text=text["settings_saved_help"],
                control=control, dark=window._dark,
                align_left=True,
                help_accessible=text.get("setting_help_for", "Help for {setting}").format(
                    setting=text["settings_saved_label"]
                ),
            )

        def _transfer_settings(self, action):
            window = self.window
            settings_transfer_callback = self.settings_transfer_callback
            text = self.text
            if settings_transfer_callback is None or window._loading_kinds.intersection({"settings_transfer", "settings_inspect"}):
                return
            if window._process is not None or window._console_controller.is_running or any(
                kind.startswith(("provider_check:", "source_service_check:", "jury_readiness", "llm_preflight"))
                for kind in window._loading_kinds
            ):
                QtWidgets.QMessageBox.information(window, text["tab_settings"], text["settings_transfer_busy"])
                return
            from core.gui.settings.transfer import options
            if action == "import":
                path, _filter = QtWidgets.QFileDialog.getOpenFileName(window, text["settings_import"], "", "JSON (*.json)")
                if path:
                    window._settings_import_path = path
                    window._queue_settings_operation("inspect", {"path": path})
                return
            payload = options(window, QtWidgets, text, action)
            if payload is None:
                return
            if action == "export":
                path, _filter = QtWidgets.QFileDialog.getSaveFileName(window, text["settings_export"], "callimachus-settings.json", "JSON (*.json)")
                if not path:
                    return
                payload["path"] = path
            if action == "export":
                if not window._save_settings():
                    return
                from core.app.settings.preferences import default_preferences, validate_preferences
                prefs = QtCore.QSettings("Callimachus", "Callimachus")
                try:
                    payload["preferences"] = validate_preferences({
                        key: prefs.value(key, default) for key, default in default_preferences().items()
                    })
                except (TypeError, ValueError):
                    QtWidgets.QMessageBox.warning(window, text["tab_settings"], text["settings_transfer_failed"])
                    return
            window._queue_settings_operation(action, payload)

        def _queue_settings_operation(self, action, payload):
            window = self.window
            settings_transfer_callback = self.settings_transfer_callback
            text = self.text
            window.centralWidget().setEnabled(False)
            window._invalidate_load("settings")
            window.statusBar().showMessage(text["settings_transfer_working"])
            window._queue_load("settings_inspect" if action == "inspect" else "settings_transfer", lambda: settings_transfer_callback(action, payload))

        def _apply_transferred_preferences(self, values, *, reset):
            window = self.window
            text = self.text
            from core.app.settings.preferences import validate_preferences
            values = validate_preferences(values)
            # An open Jury chooser must not write its earlier choices back.
            chooser = getattr(window, "_atlante_jury_chooser", None)
            if chooser is not None:
                chooser._session_ctl.discard()
            prefs = QtCore.QSettings("Callimachus", "Callimachus")
            if reset:
                prefs.clear()
                # The window holds its own copy of the consents and the summary
                # choice, which the next save would write back.
                window._network_permissions_store = None
                window._ai_summary_selector = ""
                blocked = window.ai_summary_enabled.blockSignals(True)
                window.ai_summary_enabled.setChecked(False)
                window.ai_summary_enabled.blockSignals(blocked)
            else:
                # The marker names the Jury selection that the file replaces.
                prefs.remove("llm_role_unsaved_overlay")
            # An imported file holds only the portable preferences: consents and
            # choices kept on this computer stay as they are.
            for key, value in values.items():
                prefs.setValue(key, value)
            prefs.sync()
            saved = prefs.status() == QtCore.QSettings.Status.NoError
            if saved:
                window._llm_overlay_marker_unwritable = False
            elif reset:
                # The old grants may still be on disk: none may be honoured.
                window._get_network_permissions_store().clear_memory()
            window._font_size = int(values["font_size"])
            window._selected_language = values["language"]
            window._set_console_enabled(values["cli_console_enabled"])
            window._apply_theme(values["dark_theme"])
            window._llm_catalogs.clear()
            window._provider_check_state.clear()
            window._service_check_state.clear()
            window._llm_role_preferences_loaded = False
            window._llm_role_preferences_invalid = False
            window.llm_role_choices.clear()
            window._refresh_llm_choices()
            window._refresh_llm_status()
            window._refresh_ai_summary_models()
            if saved:
                window.statusBar().showMessage(text["language_restart"], 12000)
            return saved

        def _set_console_enabled(self, enabled):
            window = self.window
            window._console_enabled = bool(enabled)
            QtCore.QSettings("Callimachus", "Callimachus").setValue("cli_console_enabled", window._console_enabled)
            window._console_nav_button.setVisible(window._console_enabled)
            if not window._console_enabled and window._page_index == 4:
                window.navigation.setCurrentRow(3)

        def _stage_setting(self, name: str, value: str):
            window = self.window
            window._settings_revision += 1
            window._invalidate_provider_catalog_for_setting(name)
            initial = window._settings_initial.get(name, "")
            if name not in window._settings_initial:
                # Match the defaults displayed by the search controls. Returning
                # to an implicit default must not create an unsaved override.
                if name == "CITATION_VERIFIER_GUIDED_SEARCH_URL":
                    from core.gui.settings.services import SEARCH_PRESETS
                    initial = SEARCH_PRESETS[0][2]
                elif name == "CITATION_VERIFIER_GUIDED_SEARCH_QUERY":
                    initial = "{raw_entry}"
            if value == initial:
                window._settings_dirty.pop(name, None)
            else:
                window._settings_dirty[name] = value
            window._update_settings_footer_labels()
            # A verified key row says whether its next check also saves.
            window._refresh_api_key_actions()

        def _save_settings(self) -> bool:
            window = self.window
            settings_loader = self.settings_loader
            settings_saver = self.settings_saver
            text = self.text
            if not window._settings_dirty:
                return True
            updates = dict(window._settings_dirty)
            try:
                if "CITATION_VERIFIER_MAILTO" in updates:
                    from core.gui.settings.services import valid_email
                    value = updates["CITATION_VERIFIER_MAILTO"].strip()
                    if value and not valid_email(value):
                        raise ValueError(text["source_contact_invalid"])
                    updates["CITATION_VERIFIER_MAILTO"] = value
                search_names = {"CITATION_VERIFIER_GUIDED_SEARCH_URL", "CITATION_VERIFIER_GUIDED_SEARCH_QUERY"}
                if search_names.intersection(updates):
                    if "CITATION_VERIFIER_GUIDED_SEARCH_URL" in updates and not updates["CITATION_VERIFIER_GUIDED_SEARCH_URL"].strip():
                        raise ValueError(text["search_custom_required"])
                    from ..guided_fetch_viewmodel import GuidedFetchViewModel
                    search_values = {name: value for name, value in window._settings_initial.items() if name in search_names}
                    GuidedFetchViewModel({"references": []}, env={**search_values, **updates})
                context_names = {"CITATION_VERIFIER_VERIFY_CONTEXT_MODE",
                                 "CITATION_VERIFIER_CONTEXT_PROFILE",
                                 "CITATION_VERIFIER_MAX_SOURCE_CHARS"}
                if context_names.intersection(updates):
                    from core.verify.claim_evidence.context_config import resolve_context_settings
                    context = {str(row["name"]): str(row.get("value") or "")
                               for row in window._settings_rows if row.get("name") in context_names}
                    resolve_context_settings({**context, **updates})
                gate = getattr(window, "_standard_web_gate", None)
                refused = gate.refusal(updates) if gate is not None else None
                if refused: raise ValueError(refused)
                if updates: settings_saver(updates)
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(window, text["tab_settings"], str(exc)); return False
            accuracy = updates.get("CITATION_VERIFIER_ACCURACY")
            if accuracy in window.mode_buttons:
                window.mode_buttons[accuracy].setChecked(True)
            window._settings_dirty.clear(); window._settings_replacing.clear(); window._settings_loaded = False
            window._refresh_llm_choices()
            selected_preview = window._selected_llm_preview()
            overlay = selected_preview.get("overlay")
            overlay_already_saved = (
                bool(selected_preview.get("available"))
                and isinstance(overlay, Mapping)
                and bool(overlay)
                and not any(_is_secret_setting_name(str(name)) for name in overlay)
                and all(
                    window._settings_initial.get(str(name)) == str(value)
                    for name, value in overlay.items()
                )
            )
            overlay_saved = (
                True if window._jury_action_selection_active
                else overlay_already_saved or window._persist_selected_llm_overlay(
                    selected_preview
                )
            )
            window._refresh_llm_status(preview=selected_preview)
            if window._background_loading:
                window._queue_load("settings", settings_loader)
            window._refresh_static_tabs()
            if not overlay_saved:
                QtWidgets.QMessageBox.warning(
                    window,
                    text["llm_role_save_failed_title"],
                    text["llm_role_save_failed"],
                )
                return False
            return True

        def _discard_settings(self):
            window = self.window
            window._settings_dirty.clear(); window._settings_replacing.clear(); window._settings_loaded = False
            window._update_settings_footer_labels()
            window._refresh_static_tabs()

        def _confirm_settings_changes(self, *, exiting=False) -> str:
            text = self.text
            return self._confirm_unsaved_changes(
                self.window,
                text["unsaved_settings_exit" if exiting else "unsaved_settings"],
                text["save_and_exit" if exiting else "save_changes"],
            )

        def _confirm_unsaved_changes(self, parent, question, save_label) -> str:
            """Ask what to do with unsaved changes: "save", "discard" or "cancel"."""
            text = self.text
            prompt = QtWidgets.QMessageBox(parent)
            prompt.setWindowTitle(text["unsaved_settings_title"])
            prompt.setProperty("fitMessageButtons", True)
            # Qt may clear word wrapping on the primary label when it refits.
            prompt.setInformativeText(question)
            # Left to right: discard, keep editing, save.  ActionRole keeps the
            # insertion order on every platform's button layout.
            action = QtWidgets.QMessageBox.ButtonRole.ActionRole
            discard = prompt.addButton(text["discard_unsaved"], action)
            discard.setObjectName("dangerButton")
            keep_editing = prompt.addButton(text["keep_editing"], action)
            keep_editing.setObjectName("settingsKeepEditing")
            save = prompt.addButton(save_label, action)
            save.setObjectName("primaryButton")
            prompt.setDefaultButton(keep_editing)
            prompt.setEscapeButton(keep_editing)
            # No icon: the text column takes the spare width, so the message
            # starts at the left margin instead of after an empty icon column.
            grid = prompt.layout()
            grid.setColumnStretch(0, 0)
            grid.setColumnStretch(1, 1)
            grid.setColumnMinimumWidth(0, 0)
            grid.setHorizontalSpacing(0)
            for name in ("qt_msgbox_label", "qt_msgbox_informativelabel"):
                label = prompt.findChild(QtWidgets.QLabel, name)
                if label is not None:
                    grid.setAlignment(
                        label,
                        QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop,
                    )
            prompt.exec()
            clicked = prompt.clickedButton()
            prompt.deleteLater()
            return "save" if clicked is save else "discard" if clicked is discard else "cancel"

        def _language_selector(self, parent):
            window = self.window
            text = self.text
            selector = QtWidgets.QComboBox(parent)
            selector.setObjectName("applicationLanguage")
            selector.addItem("English", "en")
            selector.addItem("Italiano", "it")
            selector.setCurrentIndex(max(0, selector.findData(window._selected_language)))
            window._style_combo_popup(selector)
            selector.currentIndexChanged.connect(lambda _index: window._change_language(str(selector.currentData())))
            selector.setToolTip(text["language_restart"])
            return selector

        def _change_language(self, language):
            window = self.window
            preference_saver = self.preference_saver
            text = self.text
            preference_saver(language)
            window._selected_language = language
            if language == window._language:
                window._restart_language = None
                return
            answer = QtWidgets.QMessageBox.question(
                window, text["tab_settings"], text["language_restart_question"],
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            if window._settings_dirty:
                decision = window._confirm_settings_changes()
                if decision == "cancel":
                    return
                if decision == "save" and not window._save_settings():
                    return
                if decision == "discard":
                    window._discard_settings()
            window._restart_language = language
            window.close()
            # Busy work and cancelled unsaved-changes prompts must not leave a
            # surprise restart armed for an unrelated later close.
            if window.isVisible() and not getattr(window, "_close_after_guided", False):
                window._restart_language = None

    return SettingsPreferencesController


def build_settings_preferences_controller(window, QtCore, QtWidgets, **dependencies):
    return _settingspreferencescontroller_class(QtCore, QtWidgets)(window, **dependencies)
