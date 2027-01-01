"""Advanced settings, save state and summary selection for the Jury chooser."""

from __future__ import annotations

from .catalog import _CLI_PROVIDERS, _CONTEXT_RAG_NAMES, _DIRECTORY, _QUICK, _advanced_row, _is_cli_provider, _provider_label, canonical_provider
from collections.abc import Mapping


class AdvancedSummaryController:
    """Owns the advanced editor, save state and summary selection; state stays on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser

    def _save_settings(self):
        chooser = self.chooser
        saved = chooser.window._save_settings()
        chooser.refresh_settings()
        chooser.refresh()
        return saved

    def _build_advanced(self):
        chooser = self.chooser
        for name, editor in getattr(chooser, "_advanced_editors", {}).items():
            if chooser.window._settings_editors.get(name) is editor:
                chooser.window._settings_editors.pop(name, None)
        chooser._clear_form(chooser.advanced_form)
        rows = [
            row for row in getattr(chooser.window, "_settings_rows", ())
            if isinstance(row, Mapping) and _advanced_row(row)
        ]
        if not rows:
            chooser.advanced_toggle.setEnabled(False)
            return
        previous_editors = dict(getattr(chooser.window, "_settings_editors", {}))
        previous_secrets = dict(getattr(chooser.window, "_secret_editors", {}))
        previous_model_editors = {
            key: list(value) for key, value in getattr(chooser.window, "_provider_model_editors", {}).items()
        }
        context_rows = [
            row for row in rows
            if str(row.get("name") or "").upper() in _CONTEXT_RAG_NAMES
        ]
        other_rows = [row for row in rows if row not in context_rows]
        try:
            if context_rows:
                heading = chooser.QtWidgets.QLabel(
                    chooser.text.get("jury_context_rag_heading", "Verification context and RAG"),
                    chooser.advanced_form_host,
                )
                heading.setObjectName("juryContextRagHeading")
                chooser.advanced_form.addRow(heading)
                hint = chooser.QtWidgets.QLabel(
                    chooser.text.get(
                        "jury_context_rag_scope",
                        "These settings apply to new analyses. Existing runs keep their frozen context policy. Extractive RAG requires the optional BM25 runtime.",
                    ),
                    chooser.advanced_form_host,
                )
                hint.setObjectName("juryContextRagScope")
                hint.setWordWrap(True)
                chooser._context_rag_hint = hint
                chooser._context_rag_scope_text = chooser.text.get(
                    "jury_context_rag_scope",
                    "These settings apply to new analyses. Existing runs keep their frozen context policy.",
                )
                try:
                    from importlib.util import find_spec
                    rag_available = find_spec("bm25s") is not None
                except (ImportError, ValueError):
                    rag_available = False
                chooser._context_rag_unavailable_text = (
                    "" if rag_available else chooser.text.get(
                        "jury_context_rag_unavailable",
                        "Extractive RAG is unavailable because the optional BM25 runtime is not installed.",
                    )
                )
                hint.setText(" ".join(filter(None, (
                    chooser._context_rag_scope_text,
                    chooser._context_rag_unavailable_text,
                ))))
                chooser.advanced_form.addRow(hint)
            first_model_row = other_rows[0] if other_rows and context_rows else None
            for row in (*context_rows, *other_rows):
                if row is first_model_row:
                    section = chooser.QtWidgets.QLabel(
                        chooser.text.get("jury_advanced_model_heading", "Model behavior"),
                        chooser.advanced_form_host,
                    )
                    section.setObjectName("juryAdvancedModelHeading")
                    chooser.advanced_form.addRow(section)
                previous_count = chooser.advanced_form.rowCount()
                chooser.window._add_setting_editor(chooser.advanced_form, chooser.advanced_form_host, row)
                if chooser.advanced_form.rowCount() > previous_count:
                    item = chooser.advanced_form.itemAt(previous_count, chooser.QtWidgets.QFormLayout.ItemRole.FieldRole)
                    field = item.widget() if item else None
                    note = field.findChild(chooser.QtWidgets.QLabel, "settingNote") if field else None
                    summary = chooser.text.get("setting_" + str(row.get("name") or "") + "_summary")
                    if note is not None and summary:
                        note.setText(summary)
            advanced_editors = {
                key: value for key, value in chooser.window._settings_editors.items()
                if key not in previous_editors or value is not previous_editors[key]
            }
        finally:
            chooser.window._settings_editors = {**previous_editors, **advanced_editors}
            chooser.window._secret_editors = previous_secrets
            chooser.window._provider_model_editors = previous_model_editors
        chooser._advanced_editors = advanced_editors
        for editor in advanced_editors.values():
            for signal_name in (
                "textEdited", "currentTextChanged", "valueChanged", "currentIndexChanged",
            ):
                signal = getattr(editor, signal_name, None)
                if signal is not None:
                    signal.connect(chooser._sync_save_state)
        chooser.advanced_toggle.setEnabled(True)

    def _sync_save_state(self, *_args):
        chooser = self.chooser
        if hasattr(chooser, "save_button"):
            chooser.save_button.setEnabled(bool(getattr(chooser.window, "_settings_dirty", {})))

    def refresh_settings(self):
        """Rebuild the chooser's staged forms after settings metadata loads."""
        chooser = self.chooser
        chooser._render_provider_settings(chooser.active_provider)
        chooser._build_advanced()
        chooser.apply_theme()

    def _toggle_advanced(self, checked: bool):
        chooser = self.chooser
        chooser.advanced_panel.setVisible(checked)
        chooser.advanced_toggle.setArrowType(
            chooser.QtCore.Qt.ArrowType.DownArrow if checked else chooser.QtCore.Qt.ArrowType.RightArrow
        )

    def _update_header_role(self):
        chooser = self.chooser
        role = str(getattr(chooser.window, "_llm_picker_role", "jury1"))
        number = 1 if role == "jury1" else 2
        summary = bool(getattr(chooser, "summary_mode", False))
        provider_label = _provider_label(chooser.window, chooser.active_provider)
        role_label = (
            chooser.text.get("ai_summary_tab", "Sintesi AI") if summary
            else chooser.text.get(role + "_role", f"Jury {number}")
        )
        chooser.window.llm_choice_dialog.setWindowTitle(
            chooser.text.get("ai_summary_tab", "AI summary") if summary
            else chooser.text.get("atlas_choose_jury", "Choose Jury {number}").format(number=number)
        )
        chooser.provider_heading.setText(provider_label)
        chooser.provider_logo.setPixmap(
            chooser._provider_icon(chooser.active_provider).pixmap(24, 24)
        )
        chooser.models_heading.setText(
            chooser.text.get("jury_models_for_role", "Modelli per {role}").format(role=role_label)
        )
        chooser._refresh_summary_selection_hint()
        chooser._refresh_provider_state()
        chooser._header_ctl.apply_level()
        chooser._header_ctl.refresh_cards()

    def _toggle_summary_enabled(self, checked: bool):
        """The card switch drives the same setting as the analysis page checkbox."""
        chooser = self.chooser
        setting = getattr(chooser.window, "ai_summary_enabled", None)
        if setting is not None and setting.isChecked() != bool(checked):
            setting.setChecked(bool(checked))
        chooser._header_ctl.refresh_cards()

    def _refresh_summary_selection_hint(self):
        chooser = self.chooser
        hint = getattr(chooser, "summary_selection_hint", None)
        if hint is None:
            return
        selector = str(getattr(chooser.window, "_ai_summary_selector", "") or "")
        state_loader = getattr(chooser.window, "_ai_summary_selection_state", None)
        label_loader = getattr(chooser.window, "_ai_summary_selection_label", None)
        if not chooser.summary_mode or not selector or not callable(state_loader):
            hint.hide()
            return
        state = state_loader(selector)
        if state == "available":
            hint.hide()
            return
        label = label_loader(selector) if callable(label_loader) else selector
        key = (
            "ai_summary_model_not_verified"
            if state == "pending"
            else "ai_summary_model_unavailable_context"
        )
        hint.setText(chooser.text.get(key, "{model}").format(model=label))
        hint.setVisible(True)

    def _summary_enabled_for_picker(self):
        chooser = self.chooser
        override = getattr(
            chooser.window, "_jury_action_summary_enabled_override", None,
        )
        if override is not None:
            return bool(override)
        return bool(
            getattr(chooser.window, "ai_summary_enabled", None)
            and chooser.window.ai_summary_enabled.isChecked()
        )

    def _show_summary_tab(self, *_args):
        chooser = self.chooser
        summary_enabled = chooser._summary_enabled_for_picker()
        if not summary_enabled:
            chooser._update_header_role()
            return
        chooser.summary_mode = True
        if not chooser.directory_open:
            chooser.model_stack.setCurrentWidget(chooser.models_page)
            chooser.content_layout.setStretch(chooser.content_layout.indexOf(chooser.model_stack), 0)
            chooser.content_layout.setStretch(chooser._advanced_space_index, 1)
            chooser.config.show()
            chooser.config_scope.setVisible(not _is_cli_provider(chooser.active_provider))
            chooser.advanced_toggle.show()
            chooser.advanced_panel.setVisible(chooser.advanced_toggle.isChecked())
            chooser.actions_row.show()
            chooser.window.llm_picker_check.show()
        chooser.refresh()

    def _restore_role_workspace(self):
        chooser = self.chooser
        provider = chooser.active_provider
        chooser.directory_open = False
        chooser.nav_scroll.setEnabled(True)
        chooser.other_button.setEnabled(True)
        chooser.model_stack.setCurrentWidget(chooser.models_page)
        chooser.content_layout.setStretch(chooser.content_layout.indexOf(chooser.model_stack), 0)
        chooser.content_layout.setStretch(chooser._advanced_space_index, 1)
        chooser.config.show()
        chooser.config.layout().activate()
        chooser.config_scope.setVisible(not _is_cli_provider(provider))
        chooser.advanced_toggle.show()
        chooser.advanced_panel.setVisible(chooser.advanced_toggle.isChecked())
        chooser.actions_row.show()
        chooser.window.llm_picker_check.show()
        chooser._set_cli_account_warning(False)
        chooser.cli_model_feedback_box.hide()
        chooser._set_cli_discovery_label(provider)
        chooser.cli_setup_button.setVisible(
            canonical_provider(provider) in _CLI_PROVIDERS
        )

    def _selected_summary_selector(self) -> str:
        chooser = self.chooser
        selector = str(getattr(chooser.window, "_ai_summary_selector", "") or "")
        checkbox = getattr(chooser.window, "_ai_summary_choices", {}).get(selector)
        if checkbox is not None and checkbox.isChecked() and checkbox.isEnabled():
            return selector
        return ""

    def _selected_count(self, provider: str) -> int:
        chooser = self.chooser
        if chooser.summary_mode:
            selector = chooser._selected_summary_selector()
            selected = (selector,) if selector else ()
        else:
            role = str(getattr(chooser.window, "_llm_picker_role", "jury1"))
            selected = getattr(chooser.window, "_selected_llm_roles", lambda: {})().get(role, ())
        expected = canonical_provider(provider)
        return sum(
            canonical_provider(str(selector).partition(":")[0]) == expected
            for selector in selected
        )

    def _refresh_badges(self):
        chooser = self.chooser
        for provider, button in getattr(chooser, "_provider_buttons", {}).items():
            count = chooser._selected_count(provider)
            badge = chooser._provider_badges.get(provider)
            if badge is not None:
                badge.setText(str(count))
                badge.setVisible(count > 0)
        chooser._refresh_provider_state()

    def _update_summary(self):
        chooser = self.chooser
        if chooser.summary_mode:
            selector = chooser._selected_summary_selector()
            selected = (selector,) if selector else ()
        else:
            role = str(getattr(chooser.window, "_llm_picker_role", "jury1"))
            selected = getattr(chooser.window, "_selected_llm_roles", lambda: {})().get(role, ())
        service_ids = [provider for provider, _ in (*_QUICK, *_DIRECTORY)]
        provider_count = sum(1 for provider in service_ids if chooser._selected_count(provider))
        models = len(selected)
        models_text = chooser.text.get(
            "jury_selection_models_one" if models == 1 else "jury_selection_models_other",
            "{count} modello selezionato" if models == 1 else "{count} modelli selezionati",
        ).format(count=models)
        providers_text = chooser.text.get(
            "jury_selection_providers_one" if provider_count == 1 else "jury_selection_providers_other",
            "{count} provider",
        ).format(count=provider_count)
        chooser.selection_summary.setText(f"{models_text} · {providers_text}")
        chooser._update_header_role()
        chooser.save_button.setEnabled(bool(getattr(chooser.window, "_settings_dirty", {})))
