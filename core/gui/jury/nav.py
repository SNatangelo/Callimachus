"""Provider navigation, directory and provider selection for the Jury chooser."""

from __future__ import annotations


from .catalog import current_platform, _JURY2_ONLY_PROVIDERS, _MACOS_UNSUPPORTED_PROVIDERS, _CLI_PROVIDERS, _DIRECTORY, _QUICK, _is_cli_provider, _provider_label, PROVIDER_ROW_ICON, PROVIDER_ROW_HEIGHT, _setting_provider_ids, canonical_provider
from collections.abc import Mapping
from typing import Any


class NavigationController:
    """Owns provider navigation, directory listing and provider selection; state stays on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser

    def _provider_available_for_role(self, provider: str, role: str | None = None) -> bool:
        chooser = self.chooser
        role = str(
            role or (
                "summary" if chooser.summary_mode
                else getattr(chooser.window, "_llm_picker_role", "jury1")
            )
        )
        provider = canonical_provider(provider)
        if current_platform() == "darwin" and provider in _MACOS_UNSUPPORTED_PROVIDERS:
            return False
        return not (
            provider in _JURY2_ONLY_PROVIDERS
            and role in {"jury1", "summary"}
        )

    def _provider_role_tooltip(self, provider: str, role: str | None = None) -> str:
        chooser = self.chooser
        if self._provider_available_for_role(provider, role):
            return ""
        if (
            current_platform() == "darwin"
            and canonical_provider(provider) in _MACOS_UNSUPPORTED_PROVIDERS
        ):
            return chooser.text.get(
                "jury_provider_macos_unsupported", "Not yet supported on macOS",
            )
        return chooser.text.get(
            "jury_provider_jury2_only", "Available only for Jury 2",
        )

    def _provider_icon(self, provider: str):
        chooser = self.chooser
        from ..presentation.icons import icon
        provider = canonical_provider(provider)
        key = "more" if provider == "other" else provider
        if provider == "antigravity":
            key = "gemini_cli"
        palette = chooser._palette()
        return icon(
            chooser.QtCore, chooser.QtGui, key, color=palette["icon"], size=24,
            background=palette["background"],
        )

    def _refresh_provider_availability(self, role: str | None = None):
        chooser = self.chooser
        role = str(
            role or (
                "summary" if chooser.summary_mode
                else getattr(chooser.window, "_llm_picker_role", "jury1")
            )
        )
        palette = chooser._palette()
        enabled = chooser.QtCore.Qt.ItemFlag.ItemIsEnabled
        selectable = chooser.QtCore.Qt.ItemFlag.ItemIsSelectable
        for index in range(chooser.directory_list.count()):
            item = chooser.directory_list.item(index)
            provider = canonical_provider(
                item.data(chooser.QtCore.Qt.ItemDataRole.UserRole)
            )
            available = chooser._provider_available_for_role(provider, role)
            flags = item.flags()
            if available:
                flags |= enabled | selectable
            else:
                flags &= ~(enabled | selectable)
                item.setSelected(False)
            item.setFlags(flags)
            item.setToolTip(chooser._provider_role_tooltip(provider, role))
            item.setForeground(chooser.QtGui.QBrush(chooser.QtGui.QColor(
                palette["text"] if available else palette["muted"]
            )))
        for provider, row in getattr(chooser, "_directory_rows", {}).items():
            row.setEnabled(chooser._provider_available_for_role(provider, role))
        for provider, button in getattr(chooser, "_provider_buttons", {}).items():
            available = chooser._provider_available_for_role(provider, role)
            button.setEnabled(available)
            button.setAttribute(
                chooser.QtCore.Qt.WidgetAttribute.WA_AlwaysShowToolTips,
                not available,
            )
            button.setToolTip(chooser._provider_role_tooltip(provider, role))
            button.setProperty("providerAvailable", available)
            if not available:
                button.setChecked(False)
                button.setProperty("providerSelected", False)
            button.style().unpolish(button)
            button.style().polish(button)

    def _rebuild_navigation(self):
        chooser = self.chooser
        QtWidgets = chooser.QtWidgets
        while chooser.nav_layout.count():
            item = chooser.nav_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        chooser._provider_buttons = {}
        chooser._provider_badges = {}
        chooser._provider_dots = {}
        chooser._directory_rows = {}
        for provider, label in _QUICK:
            chooser._add_nav_button(provider, label)
        for provider in chooser.added_providers:
            chooser._add_nav_button(provider, _provider_label(chooser.window, provider))
        chooser.nav_layout.addStretch(1)
        # Narrow window: the other providers are listed under a group label.
        group = QtWidgets.QWidget(chooser.nav)
        group_layout = QtWidgets.QVBoxLayout(group)
        group_layout.setContentsMargins(0, 8, 0, 0)
        group_layout.setSpacing(2)
        title = QtWidgets.QLabel(chooser.text.get("jury_other_providers", "Altri provider"), group)
        title.setObjectName("juryNavGroupTitle")
        group_layout.addWidget(title)
        for provider, label in _DIRECTORY:
            if provider in chooser.added_providers:
                continue
            row = self._nav_row(provider, label, group)
            row.setObjectName("juryDirectoryRow_" + provider)
            row.clicked.connect(lambda _c=False, value=provider: chooser.show_provider(value))
            chooser._directory_rows[provider] = row
            group_layout.addWidget(row)
        chooser.nav_group = group
        chooser.nav_layout.addWidget(group)
        chooser.nav_separator = QtWidgets.QFrame(chooser.nav)
        chooser.nav_separator.setObjectName("juryNavSeparator")
        chooser.nav_separator.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        chooser.nav_layout.addWidget(chooser.nav_separator)
        other = self._nav_row("other", chooser.text.get("jury_other_providers", "Altri provider"), chooser.nav)
        other.setObjectName("juryOtherProviders")
        other.setProperty(
            "groupSelected",
            chooser.directory_open or chooser.active_provider in {provider for provider, _label in _DIRECTORY},
        )
        other.clicked.connect(chooser._show_directory)
        chooser.other_button = other
        chooser.nav_layout.addWidget(other)
        self._set_nav_mode(bool(getattr(chooser, "narrow", False)))
        chooser._refresh_badges()
        chooser.apply_theme()

    def _set_nav_mode(self, narrow: bool):
        """Wide: quick providers plus the "Altri provider" entry; narrow: grouped list."""
        chooser = self.chooser
        chooser.nav_group.setVisible(narrow)
        for button in chooser._provider_buttons.values():
            button._chevron.setVisible(narrow)
        chooser.nav_separator.setVisible(not narrow)
        chooser.other_button.setVisible(not narrow)

    def _nav_row(self, provider: str, label: str, parent):
        """A provider row: logo, name, and right-hand state dot, count and chevron."""
        chooser = self.chooser
        QtWidgets = chooser.QtWidgets
        button = QtWidgets.QPushButton(label, parent)
        button.setProperty("providerRow", True)
        button.setCheckable(provider != "other")
        button.setIcon(chooser._provider_icon(provider))
        button.setIconSize(chooser.QtCore.QSize(*PROVIDER_ROW_ICON))
        button.setMinimumHeight(PROVIDER_ROW_HEIGHT)
        layout = QtWidgets.QHBoxLayout(button)
        layout.setContentsMargins(0, 0, 10, 0)
        layout.setSpacing(6)
        layout.addStretch(1)
        transparent = chooser.QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
        dot = QtWidgets.QLabel(button)
        dot.setObjectName("juryProviderDot_" + provider)
        dot.setFixedSize(7, 7)
        dot.setAttribute(transparent, True)
        dot.hide()
        layout.addWidget(dot, 0, chooser.QtCore.Qt.AlignmentFlag.AlignVCenter)
        badge = QtWidgets.QLabel(button)
        badge.setObjectName("juryProviderBadge_" + provider)
        badge.setAlignment(chooser.QtCore.Qt.AlignmentFlag.AlignCenter)
        badge.setMinimumWidth(18)
        badge.setFixedHeight(18)
        badge.setAttribute(transparent, True)
        badge.hide()
        layout.addWidget(badge, 0, chooser.QtCore.Qt.AlignmentFlag.AlignVCenter)
        chevron = QtWidgets.QLabel(button)
        chevron.setObjectName("juryProviderChevron")
        chevron.setAttribute(transparent, True)
        chevron.setVisible(provider == "other" or parent is not chooser.nav)
        layout.addWidget(chevron, 0, chooser.QtCore.Qt.AlignmentFlag.AlignVCenter)
        button._chevron = chevron
        button._dot, button._badge = dot, badge
        return button

    def _add_nav_button(self, provider: str, label: str, *, extra: bool = False):
        chooser = self.chooser
        provider_id = canonical_provider(provider)
        label = {
            "codex_cli": "ChatGPT", "claude_cli": "Claude",
            "antigravity": "Gemini", "openai": "OpenAI API",
        }.get(provider_id, label)
        button = self._nav_row(provider, label, chooser.nav)
        button.setObjectName("juryProvider_" + provider)
        button.setProperty("providerId", provider)
        selected = provider == chooser.active_provider and not chooser.directory_open
        button.setChecked(selected)
        button.setProperty("providerSelected", selected)
        available = chooser._provider_available_for_role(provider)
        button.setProperty("providerAvailable", available)
        button.setEnabled(available)
        button.setToolTip(chooser._provider_role_tooltip(provider))
        button.clicked.connect(lambda _checked=False, value=provider: chooser.show_provider(value))
        chooser.nav_layout.addWidget(button)
        chooser._provider_buttons[provider] = button
        chooser._provider_badges[provider] = button._badge
        chooser._provider_dots[provider] = button._dot

    def _provider_state(self, provider: str) -> str | None:
        """``ready`` / ``todo`` from state the chooser already holds, else ``None``."""
        chooser = self.chooser
        provider = canonical_provider(provider)
        if provider in _CLI_PROVIDERS:
            action = chooser._cli_setup_actions.get(provider)
            if action is None:
                return None
            return "ready" if action == "verify" else "todo"
        for provider_id, value in getattr(chooser.window, "_provider_check_state", {}).items():
            if canonical_provider(provider_id) == provider and value.get("status") == "success":
                return "ready"
        return None

    def _refresh_provider_state(self):
        chooser = self.chooser
        for provider, dot in getattr(chooser, "_provider_dots", {}).items():
            state = self._provider_state(provider)
            dot.setProperty("dotState", state or "")
            dot.setVisible(state is not None)
            dot.setToolTip(chooser.text.get(
                "jury_provider_ready" if state == "ready" else "jury_provider_todo",
                "Pronto" if state == "ready" else "Da configurare",
            ) if state else "")
            dot.style().unpolish(dot)
            dot.style().polish(dot)
        state = None if chooser.directory_open else self._provider_state(chooser.active_provider)
        chip_text, chip_style = (
            chooser._cli_step_ctl.chip(chooser.active_provider, state) if state else ("", "")
        )
        for chip in (chooser.provider_chip, chooser.header_chip):
            chip.setText(chip_text)
            chip.setProperty("state", chip_style)
            chip.style().unpolish(chip)
            chip.style().polish(chip)
        chooser.provider_chip.setVisible(state is not None and not (chooser.narrow and chooser.narrow_level == "page"))
        chooser.header_chip.setVisible(state is not None and chooser.narrow and chooser.narrow_level == "page")
        chooser._cli_step_ctl.refresh_hint(chooser.active_provider)

    def _apply_model_filter(self):
        """Hide model rows that do not match the filter; selection is untouched."""
        chooser = self.chooser
        needle = chooser.model_filter.text().strip().casefold()
        tree = chooser.window.llm_choices
        for index in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(index)
            for child_index in range(group.childCount()):
                child = group.child(child_index)
                shown = not needle or needle in chooser._model_rows_ctl.display_name(child).casefold()
                child.setHidden(not shown)

    def _show_directory(self):
        chooser = self.chooser
        chooser._cli_status_debounce.stop()
        chooser._cli_status_queue.activate("")
        chooser.directory_open = True
        for button in chooser._provider_buttons.values():
            button.setChecked(False)
            button.setProperty("providerSelected", False)
            button.style().unpolish(button)
            button.style().polish(button)
        chooser.other_button.setProperty("groupSelected", True)
        chooser.other_button.style().unpolish(chooser.other_button)
        chooser.other_button.style().polish(chooser.other_button)
        chooser.model_stack.setCurrentWidget(chooser.directory_page)
        chooser.content_layout.setStretch(chooser.content_layout.indexOf(chooser.model_stack), 1)
        chooser.content_layout.setStretch(chooser._advanced_space_index, 0)
        chooser.models_heading.setText(chooser.text.get("jury_other_providers", "Altri provider"))
        chooser.provider_heading.setText(chooser.text.get("jury_other_providers", "Altri provider"))
        chooser.config.hide()
        chooser.advanced_toggle.hide()
        chooser.advanced_panel.hide()
        chooser.actions_row.hide()
        chooser.cli_setup_button.hide()
        chooser.cli_model_feedback_box.hide()
        chooser.config_scope.hide()
        chooser.window.llm_picker_check.hide()
        chooser.content_scroll.verticalScrollBar().setValue(0)
        chooser.window.llm_picker_status.setText(
            chooser.text.get("jury_provider_directory_help", "Choose a supported provider")
        )
        chooser._raise_cli_popups()

    def _row_matches(self, row: Mapping[str, Any], provider: str) -> bool:
        return canonical_provider(provider) in _setting_provider_ids(row)

    def _populate_directory(self):
        chooser = self.chooser
        for provider, label in _DIRECTORY:
            item = chooser.QtWidgets.QListWidgetItem(label)
            item.setData(chooser.QtCore.Qt.ItemDataRole.UserRole, provider)
            item.setIcon(chooser._provider_icon(provider))
            chooser.directory_list.addItem(item)
        chooser.directory_list.itemClicked.connect(
            lambda item: chooser.show_provider(str(item.data(chooser.QtCore.Qt.ItemDataRole.UserRole)))
        )

    def _refresh_empty_catalog_hint(self) -> bool:
        chooser = self.chooser
        tree = chooser.window.llm_choices
        child_count = 0
        for index in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(index)
            if canonical_provider(group.data(0, chooser.QtCore.Qt.ItemDataRole.UserRole)) == chooser.active_provider:
                child_count = group.childCount()
        empty = chooser.active_provider == "freetoken" and not chooser.directory_open and child_count == 0
        state = next((
            value for provider_id, value in getattr(chooser.window, "_provider_check_state", {}).items()
            if canonical_provider(provider_id) == chooser.active_provider
        ), {})
        suffix = {
            "checking": "checking", "error": "error", "stale": "stale", "success": "empty",
        }.get(state.get("status"), "idle")
        chooser.empty_catalog_hint.setText(chooser.text.get(
            "jury_freetoken_catalog_" + suffix,
            "Press Check to load the models available from FreeToken.",
        ))
        chooser.empty_catalog_hint.setVisible(empty)
        return empty

    def show_provider(self, provider: str):
        chooser = self.chooser
        provider = canonical_provider(provider)
        if not chooser._provider_available_for_role(provider):
            return
        chooser.directory_open = False
        if provider not in {item[0] for item in _QUICK}:
            if provider not in {item[0] for item in _DIRECTORY}:
                return
            chooser.directory_open = False
            if provider not in chooser.added_providers:
                chooser.added_providers.append(provider)
                chooser._rebuild_navigation()
        chooser.active_provider = provider
        chooser._set_cli_account_warning(False)
        chooser.cli_model_feedback_box.hide()
        chooser.other_button.setProperty(
            "groupSelected", provider in {item[0] for item in _DIRECTORY}
        )
        chooser.content_scroll.verticalScrollBar().setValue(0)
        chooser.model_stack.setCurrentWidget(chooser.models_page)
        chooser.content_layout.setStretch(chooser.content_layout.indexOf(chooser.model_stack), 0)
        chooser.content_layout.setStretch(chooser._advanced_space_index, 1)
        chooser.config.show()
        chooser.config.layout().activate()
        chooser.advanced_toggle.show()
        chooser.advanced_panel.setVisible(chooser.advanced_toggle.isChecked())
        chooser.actions_row.show()
        chooser.model_stack.setCurrentWidget(chooser.models_page)
        chooser.config_scope.show()
        chooser.window.llm_picker_check.show()
        chooser._set_cli_discovery_label(provider)
        chooser.config_scope.setVisible(not _is_cli_provider(provider))
        chooser.cli_setup_button.setVisible(
            canonical_provider(provider) in _CLI_PROVIDERS
        )
        chooser._render_provider_settings(provider)
        for key, button in chooser._provider_buttons.items():
            button.setChecked(key == provider)
            button.setProperty("providerSelected", key == provider)
            button.style().unpolish(button)
            button.style().polish(button)
        chooser.other_button.style().unpolish(chooser.other_button)
        chooser.other_button.style().polish(chooser.other_button)
        chooser._header_ctl.show_page_level()
        chooser.model_filter.clear()
        chooser._update_header_role()
        chooser.refresh()
        chooser.apply_theme()
        chooser._raise_cli_popups()

    def refresh(self, role: str | None = None):
        chooser = self.chooser
        if getattr(chooser, "_applied_dark", None) != bool(getattr(chooser.window, "_dark", False)):
            chooser.apply_theme()
        tree = chooser.window.llm_choices
        if role in {"jury1", "jury2"}:
            was_summary = bool(chooser.summary_mode)
            chooser.summary_mode = False
            chooser.window._llm_picker_role = role
            if was_summary:
                chooser._restore_role_workspace()
        elif role == "summary":
            chooser.summary_mode = True
        active_role = (
            "summary" if chooser.summary_mode
            else str(getattr(chooser.window, "_llm_picker_role", "jury1"))
        )
        chooser._refresh_provider_availability(active_role)
        if (
            not chooser.directory_open
            and not chooser._provider_available_for_role(chooser.active_provider, active_role)
        ):
            chooser.show_provider("codex_cli")
            return
        selected_column = (
            3 if chooser.summary_mode
            else 1 if active_role == "jury1" else 2
        )
        tree.setColumnHidden(1, selected_column != 1)
        tree.setColumnHidden(2, selected_column != 2)
        tree.setColumnHidden(3, selected_column != 3)
        header = tree.header()
        visual_column = header.visualIndex(selected_column)
        if visual_column != 0:
            header.moveSection(visual_column, 0)
        if not chooser._provider_columns_initialized:
            header.setSectionResizeMode(0, chooser.QtWidgets.QHeaderView.ResizeMode.Stretch)
            for role_column in (1, 2):
                header.setSectionResizeMode(role_column, chooser.QtWidgets.QHeaderView.ResizeMode.Fixed)
                tree.setColumnWidth(role_column, 52)
            header.setSectionResizeMode(
                3, chooser.QtWidgets.QHeaderView.ResizeMode.ResizeToContents,
            )
            summary_header = chooser.text.get("ai_summary_tab", "AI summary")
            tree.setColumnWidth(
                3, max(52, header.fontMetrics().horizontalAdvance(summary_header) + 20),
            )
            chooser._provider_columns_initialized = True
        selected = chooser.active_provider
        visible_group = None
        for index in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(index)
            provider = canonical_provider(group.data(0, chooser.QtCore.Qt.ItemDataRole.UserRole))
            group.setHidden(provider != selected or chooser.directory_open)
            if provider == selected and not chooser.directory_open:
                visible_group = group
                tree.setRootIndex(tree.indexFromItem(group))
        if visible_group is None:
            tree.setRootIndex(chooser.QtCore.QModelIndex())
        child_count = visible_group.childCount() if visible_group is not None else 0
        empty_catalog = chooser._refresh_empty_catalog_hint()
        tree_height = max(110 if empty_catalog else 44, min(8, child_count) * 38 + 14)
        tree.setMinimumHeight(tree_height)
        tree.setMaximumHeight(tree_height)
        if not chooser.directory_open:
            chooser.model_stack.setCurrentWidget(chooser.models_page)
        extra_providers = {provider for provider, _ in _DIRECTORY}
        for index in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(index)
            provider = canonical_provider(group.data(0, chooser.QtCore.Qt.ItemDataRole.UserRole))
            if provider in extra_providers and provider not in chooser.added_providers and chooser._selected_count(provider):
                chooser.added_providers.append(provider)
                chooser._rebuild_navigation()
        previous = tuple(chooser.added_providers)
        chooser.added_providers = [
            provider for provider in chooser.added_providers
            if provider == chooser.active_provider or chooser._selected_count(provider) > 0
        ]
        if tuple(chooser.added_providers) != previous:
            chooser._rebuild_navigation()
        chooser._refresh_badges()
        chooser._header_ctl.refresh_cards()
        chooser._model_rows_ctl.refresh()
        self._apply_model_filter()
        if hasattr(chooser.window, "_refresh_jury_picker_check"):
            chooser.window._refresh_jury_picker_check()
        chooser._schedule_cli_status()
        chooser._update_summary()
