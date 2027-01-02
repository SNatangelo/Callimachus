"""Settings page rendering, categories and footer for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any


SETTINGS_CATEGORIES = ("general", "resolution", "fetch", "personalization")
SETTINGS_TAB_ICONS = {
    "general": "settings", "resolution": "database", "fetch": "download",
    "personalization": "palette",
}


@lru_cache(maxsize=None)
def _settingspagecontroller_class(QtCore, QtWidgets):
    class SettingsPageController:
        def __init__(self, window, *, QtGui, provider_check_callback, clear_temporary_copies_callback, text):
            self.window = window
            self.QtGui = QtGui
            self.provider_check_callback = provider_check_callback
            self.clear_temporary_copies_callback = clear_temporary_copies_callback
            self.text = text

        def _settings_tab(self):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            from .chrome import build_save_bar, build_tabs
            tab = QtWidgets.QWidget()
            root = QtWidgets.QVBoxLayout(tab)
            root.setContentsMargins(30, 26, 30, 0)
            root.setSpacing(12)
            header = QtWidgets.QWidget(tab)
            header_layout = QtWidgets.QHBoxLayout(header)
            header_layout.setContentsMargins(0, 0, 0, 0)
            header_layout.setSpacing(20)
            heading = QtWidgets.QLabel(text["tab_settings"], header)
            heading.setObjectName("pageTitle")
            header_layout.addWidget(heading, 1)
            search_panel = QtWidgets.QWidget(header)
            window._settings_search_panel = search_panel
            window._settings_header_compact = None
            search_panel.setMinimumWidth(240)
            search_panel.setMaximumWidth(360)
            search_layout = QtWidgets.QVBoxLayout(search_panel)
            search_layout.setContentsMargins(0, 0, 0, 0)
            search_layout.setSpacing(0)
            header_layout.addWidget(search_panel, 1, QtCore.Qt.AlignmentFlag.AlignVCenter)
            root.addWidget(header)
            window.settings_search = QtWidgets.QLineEdit(search_panel)
            window.settings_search.setObjectName("settingsSearch")
            window.settings_search.setAccessibleName(text["settings_search_label"])
            window.settings_search.setPlaceholderText(text["settings_search_placeholder"])
            window.settings_search.setClearButtonEnabled(True)
            window.settings_search.textChanged.connect(window._refresh_settings_search_results)
            window.settings_search.installEventFilter(window)
            search_layout.addWidget(window.settings_search)
            window.settings_search_results = QtWidgets.QListWidget(tab)
            window.settings_search_results.setObjectName("settingsSearchResults")
            window.settings_search_results.setAccessibleName(text["settings_search_label"])
            window.settings_search_results.setWordWrap(True)
            window.settings_search_results.setTextElideMode(QtCore.Qt.TextElideMode.ElideNone)
            window.settings_search_results.setHorizontalScrollBarPolicy(
                QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            window.settings_search_results.setSelectionMode(
                QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
            )
            window.settings_search_results.setMaximumHeight(176)
            window.settings_search_results.hide()
            window._settings_search_size_update_pending = False
            window.settings_search_results.installEventFilter(window)
            window._settings_page = tab
            tab.installEventFilter(window)
            window.pages.currentChanged.connect(window._settings_search_page_changed)
            window.settings_search_results.itemClicked.connect(
                window._activate_settings_search_item
            )
            window.settings_search_results.itemActivated.connect(
                window._activate_settings_search_item
            )
            window.settings_search.returnPressed.connect(
                window._activate_first_settings_search_result
            )
            window.settings_tabs = build_tabs(
                QtCore, QtGui, QtWidgets, tab,
                categories=SETTINGS_CATEGORIES,
                labels={key: text.get("group_" + key, key.title()) for key in SETTINGS_CATEGORIES},
                icons=SETTINGS_TAB_ICONS, dark=window._dark,
                on_select=lambda key: window._render_settings_category(key),
            )
            root.addWidget(window.settings_tabs.bar)
            window.settings_stack = QtWidgets.QStackedWidget(tab)
            settings_panel = QtWidgets.QWidget(tab)
            panel_layout = QtWidgets.QVBoxLayout(settings_panel)
            panel_layout.setContentsMargins(0, 0, 0, 0)
            panel_layout.setSpacing(0)
            scroll = QtWidgets.QScrollArea(settings_panel)
            window.settings_scroll = scroll
            scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            window._settings_scroll_viewport = scroll.viewport()
            window._settings_scroll_viewport.installEventFilter(window)
            window.settings_content = QtWidgets.QWidget(scroll)
            window.settings_layout = QtWidgets.QVBoxLayout(window.settings_content)
            # The edge scrollbar overlays the viewport: keep the controls clear of it.
            window.settings_layout.setContentsMargins(4, 8, 24, 16)
            window.settings_layout.setSpacing(14)
            window.settings_layout.setSizeConstraint(
                QtWidgets.QLayout.SizeConstraint.SetMinAndMaxSize
            )
            window.settings_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
            scroll.setWidget(window.settings_content)
            scroll.verticalScrollBar().rangeChanged.connect(
                window._schedule_settings_search_reveal
            )
            scroll.verticalScrollBar().valueChanged.connect(
                window._settings_search_scroll_value_changed
            )
            panel_layout.addWidget(scroll, 1)
            bar, message, discard, save = build_save_bar(
                QtCore, QtWidgets, settings_panel, text,
                on_discard=window._discard_settings, on_save=window._save_settings,
            )
            window._settings_footer = bar
            window.settings_unsaved_label = message
            window.settings_discard_button = discard
            window.settings_save_button = save
            panel_layout.addWidget(bar)
            window.pages.currentChanged.connect(
                lambda _index: window._update_settings_footer_labels()
            )
            window.settings_stack.addWidget(settings_panel)
            window.settings_stack.addWidget(window._skeleton_widget(tab, kind="settings"))
            root.addWidget(window.settings_stack, 1)
            window._update_settings_footer_labels()
            from core.gui.shell.scroll import install_edge_scrollbar
            window._settings_edge_scrollbar = install_edge_scrollbar(
                tab, [scroll], QtCore, QtWidgets,
            )
            return tab

        def _settings_category(self, row: Mapping[str, Any]) -> str:
            from ..presentation.desktop_layout import settings_category
            return settings_category(row)

        def _render_settings(self, settings):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            window._settings_rows = [row for row in settings if isinstance(row, Mapping)]
            if not any(row.get("name") == "CITATION_VERIFIER_MAILTO" for row in window._settings_rows):
                window._settings_rows.append({
                    "name": "CITATION_VERIFIER_MAILTO", "group": "general",
                    "control": "text", "value": "", "configured": False,
                })
            window._settings_initial = {
                str(row.get("name") or ""): str(row.get("value") or "")
                for row in window._settings_rows if row.get("name")
            }
            window._settings_dirty.clear()
            window._settings_replacing.clear()
            window._settings_loaded = True
            if getattr(window, "_settings_transfer_restore_pending", False):
                window._settings_transfer_restore_pending = False
                accuracy = window._settings_initial.get("CITATION_VERIFIER_ACCURACY", "standard")
                if accuracy in window.mode_buttons:
                    window.mode_buttons[accuracy].setChecked(True)
                level = window._settings_initial.get("CITATION_VERIFIER_VERIFY_JURY2_LEVEL", "medium")
                for button in window.jury_buttons:
                    if button.property("jury2_level") == level:
                        button.setChecked(True)
                window._refresh_llm_status()
            window._render_settings_category(window.settings_tabs.current_key())
            if hasattr(window, "_standard_web_gate"):
                window._standard_web_gate.refresh()
            if hasattr(window, "_atlante_jury_chooser"):
                window._atlante_jury_chooser.refresh_settings()
            window._build_settings_search_index()
            window._refresh_settings_search_results()

        def _select_settings_category(self, index: int):
            window = self.window
            if index < 0:
                return
            window.settings_tabs.select(window._settings_categories_key(index))

        def _settings_categories_key(self, index: int) -> str:
            keys = self.window.settings_tabs.keys
            return keys[index] if 0 <= index < len(keys) else "advanced"

        def _render_settings_category(self, category: str):
            window = self.window
            text = self.text
            from . import rows as grid
            window.network_permissions_button = None
            window._settings_transfer_row = None
            while window.settings_layout.count():
                child = window.settings_layout.takeAt(0)
                if child.widget() is not None:
                    child.widget().hide()
                    child.widget().deleteLater()
                elif child.layout() is not None:
                    window._clear_layout(child.layout())
            window._settings_editors = {}
            window._secret_editors = {}
            window._settings_search_targets = {}
            window._provider_check_controls = {}
            window._provider_model_editors = {}
            window.signing_key_button = None
            window.signing_key_status = None
            rows = [row for row in window._settings_rows if window._settings_category(row) == category]
            built = False
            if category == "general":
                card = self._new_card()
                self._add_language_row(card)
                self._add_rows(card, rows)
                window._settings_providers_controller._add_signing_key_settings(card)
                window._settings_preferences_controller._add_settings_transfer_controls(card)
                self._add_temporary_copies_row(card)
                built = True
            elif category == "resolution":
                from core.gui.settings.services import group_service_rows
                service_groups, remaining = group_service_rows(rows, text)
                for group_id, icon_key, service_rows in service_groups:
                    card = self._new_card()
                    card.setProperty("serviceGroup", group_id)
                    grid.add_heading(card, self._service_heading(card, group_id, icon_key))
                    self._add_rows(card, service_rows)
                    built = True
                if remaining:
                    self._add_rows(self._new_card(), remaining)
                    built = True
            elif category == "fetch":
                card = self._new_card()
                self._add_rows(card, rows)
                window._settings_preferences_controller._add_search_settings(card)
                self._add_network_permissions_row(card)
                built = True
            elif category == "personalization":
                window._settings_preferences_controller._add_personalization_settings(
                    self._new_card()
                )
                built = True
            if not built and not rows:
                empty = QtWidgets.QLabel(text["settings_empty"], window.settings_content)
                empty.setWordWrap(True); window.settings_layout.addWidget(empty)
            window.settings_layout.addStretch()
            window._reflow_settings_header()
            window._schedule_settings_caption_alignment()

        def _new_card(self):
            from . import rows as grid
            window = self.window
            card = grid.new_section(QtWidgets, window.settings_content)
            window.settings_layout.addWidget(card)
            return card

        def _service_heading(self, card, group_id, icon_key):
            window = self.window
            QtGui = self.QtGui
            from ..presentation.icons import icon
            heading = QtWidgets.QWidget(card)
            heading_layout = QtWidgets.QHBoxLayout(heading)
            heading_layout.setContentsMargins(0, 18, 0, 8)
            heading_layout.setSpacing(10)
            mark = QtWidgets.QLabel(heading)
            mark.setObjectName("serviceGroupIcon")
            mark.setProperty("atlasIcon", icon_key)
            ink = "#afbfdb" if window._dark else "#455374"
            mark.setPixmap(icon(QtCore, QtGui, icon_key, ink, 22).pixmap(22, 22))
            heading_layout.addWidget(mark)
            label = QtWidgets.QLabel(self.text[f"service_group_{group_id}"], heading)
            label.setObjectName("sectionTitle")
            heading_layout.addWidget(label, 1)
            return heading

        def _add_rows(self, card, rows):
            """Add setting rows (grouped by provider) and their provider checks."""
            from . import rows as grid
            window = self.window
            providers: dict[str, list[Mapping[str, Any]]] = {}
            for row in rows:
                providers.setdefault(str(row.get("provider") or ""), []).append(row)
            for provider_rows in providers.values():
                for row in provider_rows:
                    if row.get("name") in {
                        "CITATION_VERIFIER_GUIDED_SEARCH_URL",
                        "CITATION_VERIFIER_GUIDED_SEARCH_QUERY",
                        "CITATION_VERIFIER_SIGNING_KEY_FILE",
                    }:
                        continue
                    window._settings_editors_controller._add_page_setting_row(card, row)
                if self.provider_check_callback is not None:
                    provider_ids = {
                        str(row.get("check_provider") or "") for row in provider_rows
                    } - {""}
                    for provider_id in sorted(provider_ids):
                        window._add_provider_check_control(
                            grid.CardForm(QtCore, QtWidgets, card), card, provider_id,
                        )

        def _add_language_row(self, card):
            from . import rows as grid
            window = self.window
            text = self.text
            selector = window._language_selector(card)
            window._settings_search_targets["__application_language__"] = selector
            grid.add_row(
                QtCore, self.QtGui, QtWidgets, card, name="__application_language__",
                label_text=text["application_language"],
                help_text=text["setting_application_language_help"],
                control=selector, dark=window._dark,
                help_accessible=text.get("setting_help_for", "Help for {setting}").format(
                    setting=text["application_language"]
                ),
            )

        def _add_network_permissions_row(self, card):
            from . import rows as grid
            window = self.window
            text = self.text
            button = QtWidgets.QPushButton(text["network_permissions_manage"], card)
            button.setObjectName("networkPermissionsButton")
            button.setToolTip(text["network_permissions_summary"])
            button.clicked.connect(window._manage_network_permissions)
            from ..presentation.icons import icon
            button.setProperty("atlasIcon", "shield")
            button.setProperty("atlasIconSize", 16)
            button.setIcon(icon(QtCore, self.QtGui, "shield", grid.theme_ink(window._dark), 16))
            window.network_permissions_button = button
            grid.add_row(
                QtCore, self.QtGui, QtWidgets, card, name="__network_permissions__",
                label_text=text["network_permissions_label"],
                help_text=text["network_permissions_help"], control=button,
                dark=window._dark, align_left=True,
                help_accessible=text.get("setting_help_for", "Help for {setting}").format(
                    setting=text["network_permissions_label"]
                ),
            )

        def _add_temporary_copies_row(self, card):
            from . import rows as grid
            window = self.window
            text = self.text
            button = QtWidgets.QPushButton(text["temporary_copies_clear"], card)
            button.setObjectName("dangerButton")
            button.setAccessibleName(text["temporary_copies_clear_accessible"])
            button.setEnabled(self.clear_temporary_copies_callback is not None)
            button.clicked.connect(self._clear_temporary_copies)
            window.temporary_copies_button = button
            grid.add_row(
                QtCore, self.QtGui, QtWidgets, card, name="__temporary_copies__",
                label_text=text["temporary_copies_label"],
                help_text=text["temporary_copies_help"], control=button,
                dark=window._dark, align_left=True,
                help_accessible=text.get("setting_help_for", "Help for {setting}").format(
                    setting=text["temporary_copies_label"]
                ),
            )

        def _clear_temporary_copies(self):
            window = self.window
            text = self.text
            title = text["temporary_copies_label"]
            if window._process is not None or window._console_controller.is_running:
                QtWidgets.QMessageBox.information(window, title, text["temporary_copies_busy"])
                return
            if not window._confirm_library_action(text["temporary_copies_confirm"], title=title):
                return
            from ..presentation.manuscript_drop import format_size
            try:
                freed = self.clear_temporary_copies_callback()
            except (OSError, RuntimeError, ValueError) as exc:
                QtWidgets.QMessageBox.warning(
                    window, title, text["temporary_copies_failed"].format(error=exc)
                )
                return
            QtWidgets.QMessageBox.information(
                window, title,
                text["temporary_copies_cleared"].format(size=format_size(freed))
                if freed else text["temporary_copies_none"],
            )

        def _update_settings_footer_labels(self):
            """Show the unsaved-changes bar only while settings are staged."""
            window = self.window
            bar = getattr(window, "_settings_footer", None)
            if bar is None:
                return
            from .chrome import unsaved_message
            count = len(window._settings_dirty)
            window.settings_unsaved_label.setText(unsaved_message(self.text, count))
            bar.setVisible(count > 0)

    return SettingsPageController


def build_settings_page_controller(window, QtCore, QtWidgets, **dependencies):
    return _settingspagecontroller_class(QtCore, QtWidgets)(window, **dependencies)
