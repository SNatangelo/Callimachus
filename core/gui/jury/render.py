"""Provider settings form rendering for the Jury chooser."""

from __future__ import annotations

from .catalog import _provider_configuration_row, canonical_provider
from collections.abc import Mapping


class SettingsRenderController:
    """Owns provider settings form rendering; state and widgets stay on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser

    def _clear_form(self, form):
        chooser = self.chooser
        while form.count():
            item = form.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                chooser._clear_form(item.layout())

    def _render_provider_settings(self, provider: str):
        chooser = self.chooser
        for name, editor in getattr(chooser, "_chooser_editors", {}).items():
            for registry in (chooser.window._settings_editors, chooser.window._secret_editors):
                if registry.get(name) is editor:
                    registry.pop(name, None)
        chooser._clear_form(chooser.config_layout)
        built_editors = {}
        rows = [
            row for row in getattr(chooser.window, "_settings_rows", ())
            if isinstance(row, Mapping)
            and str(row.get("group") or "").lower() == "models"
            and _provider_configuration_row(row, provider)
        ]
        card = chooser.QtWidgets.QFrame(chooser.config)
        card.setObjectName("juryProviderSettings")
        card.setProperty(
            "compactPage", bool(getattr(chooser, "_header_compact", False)),
        )
        card_layout = chooser.QtWidgets.QVBoxLayout(card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_heading = chooser.QtWidgets.QLabel(
            chooser.text.get("jury_provider_configuration", "Configurazione del provider"), card,
        )
        card_heading.setObjectName("juryProviderConfigurationHeading")
        card_layout.addWidget(card_heading)
        account_hints = {
            "codex_cli": "jury_cli_codex_hint",
            "claude_cli": "jury_cli_claude_hint",
            "antigravity": "jury_cli_gemini_hint",
        }
        hint_key = account_hints.get(canonical_provider(provider))
        card_heading.setVisible(bool(rows))
        api_provider = {
            "codex_cli": "openai", "claude_cli": "anthropic",
            "antigravity": "gemini",
        }.get(canonical_provider(provider))
        if hint_key:
            # One description paragraph that ends with the link to the API page.
            api_link = chooser.QtWidgets.QLabel("", card)
            api_link.setObjectName("juryCliApiLink")
            api_link.setProperty("juryApiLinkTarget", api_provider or "")
            api_link.setProperty("juryApiLinkPrefix", chooser.text.get(
                hint_key, "Uses your account through the official CLI on this device.",
            ))
            api_link.setProperty(
                "juryApiLinkLabel",
                chooser.text.get(
                    "jury_cli_api_link",
                    "Use the API instead →",
                ),
            )
            api_link.setOpenExternalLinks(False)
            api_link.linkActivated.connect(
                lambda _url, target=api_provider: chooser.show_provider(target)
            )
            api_link.setWordWrap(True)
            card_layout.addWidget(api_link)
            chooser._apply_api_link_theme(api_link)
        scope = chooser.QtWidgets.QLabel(
            chooser.text.get(
                "jury_provider_shared",
                "Credenziali ed endpoint sono condivisi; i modelli dei due Jury restano separati.",
            ), card,
        )
        scope.setObjectName("juryProviderSharedScope")
        scope.setWordWrap(True)
        scope.setVisible(not hint_key)
        scope.setToolTip(chooser.text.get(
            "jury_provider_shared_tooltip",
            "Le scelte degli altri provider restano salvate.",
        ))
        card_layout.addWidget(scope)
        form_host = chooser.QtWidgets.QWidget(card)
        form = chooser.QtWidgets.QFormLayout(form_host)
        form.setContentsMargins(0, 6, 0, 0)
        form.setRowWrapPolicy(chooser.QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(chooser.QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        card_layout.addWidget(form_host)
        if rows:
            previous_editors = dict(getattr(chooser.window, "_settings_editors", {}))
            previous_secrets = dict(getattr(chooser.window, "_secret_editors", {}))
            previous_model_editors = {
                key: list(value) for key, value in getattr(chooser.window, "_provider_model_editors", {}).items()
            }
            built_editors = {}
            built_secrets = {}
            built_model_editors = {}
            try:
                for row in rows:
                    name = str(row.get("name") or "").upper()
                    api_label = chooser.text.get("jury_api_key_label")
                    if not api_label:
                        api_label = (
                            "Chiave API"
                            if str(chooser.text.get("setting_OPENAI_API_KEY_label", "")).lower().startswith("chiave")
                            else "API key"
                        )
                    label = "Endpoint" if name.endswith(("_BASE_URL", "_HOST")) else api_label
                    if name == "CITATION_VERIFIER_LLM_HOST_COMMAND":
                        label = chooser.text.get(
                            "setting_CITATION_VERIFIER_LLM_HOST_COMMAND_label", "Host integration command"
                        )
                    if name == "CITATION_VERIFIER_MODEL":
                        label = chooser.text.get(
                            "setting_CITATION_VERIFIER_MODEL_label", "Fallback model IDs"
                        )
                    if provider == "freetoken" and name == "FREETOKEN_API_KEY":
                        label = chooser.text.get("jury_freetoken_api_key_label", "API key (optional)")
                    chooser.window._add_setting_editor(form, form_host, {**row, "label": label})
                    label_item = form.itemAt(form.rowCount() - 1, chooser.QtWidgets.QFormLayout.ItemRole.LabelRole)
                    if label_item and label_item.widget():
                        label_item.widget().setText(label)
                    field_item = form.itemAt(form.rowCount() - 1, chooser.QtWidgets.QFormLayout.ItemRole.FieldRole)
                    field = field_item.widget() if field_item else None
                    if field is not None:
                        note = field.findChild(chooser.QtWidgets.QLabel, "settingNote")
                        help_icon = field.findChild(chooser.QtWidgets.QLabel, "settingHelpIcon")
                        if help_icon is not None:
                            help_icon.hide()
                        if note is not None:
                            if provider == "freetoken" and name == "FREETOKEN_API_KEY":
                                note.setText(chooser.text.get(
                                    "jury_freetoken_api_key_hint",
                                    "Leave blank if your FreeToken server does not require authentication.",
                                ))
                                note.show()
                            elif label == "Endpoint":
                                note.setText(chooser.text.get("jury_endpoint_hint", "Lascia vuoto per il servizio standard."))
                                note.show()
                            elif name == "CITATION_VERIFIER_LLM_HOST_COMMAND":
                                note.setText(chooser.text.get(
                                    "setting_CITATION_VERIFIER_LLM_HOST_COMMAND_help",
                                    "The command receives JSON on standard input and returns the response on standard output. Keep credentials outside the command.",
                                ))
                                note.show()
                            elif name == "CITATION_VERIFIER_MODEL":
                                note.setText(chooser.text.get(
                                    "setting_CITATION_VERIFIER_MODEL_help",
                                    "Enter comma-separated model IDs; provider-specific choices take precedence.",
                                ))
                                note.show()
                            else:
                                note.hide()
                    if label == "Endpoint" and field is not None:
                        editor = field.findChild(chooser.QtWidgets.QLineEdit)
                        if editor is None:
                            editor = field.findChild(chooser.QtWidgets.QComboBox)
                        if editor is not None:
                            editor.setPlaceholderText(chooser._endpoint_placeholder(name))
                built_editors = {
                    key: value for key, value in chooser.window._settings_editors.items()
                    if key not in previous_editors or value is not previous_editors[key]
                }
                built_secrets = {
                    key: value for key, value in chooser.window._secret_editors.items()
                    if key not in previous_secrets or value is not previous_secrets[key]
                }
                built_model_editors = {
                    key: [editor for editor in values if editor not in previous_model_editors.get(key, ())]
                    for key, values in chooser.window._provider_model_editors.items()
                }
            finally:
                chooser.window._settings_editors = {**previous_editors, **built_editors}
                chooser.window._secret_editors = {**previous_secrets, **built_secrets}
                chooser_models = getattr(chooser, "_chooser_model_editors", {})
                for key, editors in chooser_models.items():
                    previous_model_editors[key] = [
                        editor for editor in previous_model_editors.get(key, ())
                        if editor not in editors
                    ]
                for key, editors in built_model_editors.items():
                    previous_model_editors.setdefault(key, []).extend(editors)
                chooser.window._provider_model_editors = previous_model_editors
                chooser._chooser_model_editors = built_model_editors
        elif not hint_key:
            note = chooser.QtWidgets.QLabel(
                chooser._provider_configuration_hint(provider),
                card,
            )
            note.setWordWrap(True)
            card_layout.addWidget(note)
        fixed_endpoints = {
            "deepseek": "https://api.deepseek.com",
            "groq": "https://api.groq.com/openai/v1",
            "xai": "https://api.x.ai/v1",
            "mistral": "https://api.mistral.ai/v1",
        }
        if provider in fixed_endpoints:
            endpoint = chooser.QtWidgets.QLineEdit(fixed_endpoints[provider], form_host)
            endpoint.setReadOnly(True)
            endpoint.setObjectName("juryProviderFixedEndpoint")
            form.addRow(chooser.text.get("jury_fixed_service_label", "Servizio"), endpoint)
            service_note = chooser.QtWidgets.QLabel(
                chooser.text.get("jury_fixed_service_hint", "Endpoint predefinito di Mistral."), form_host,
            )
            service_note.setObjectName("juryFixedServiceHint")
            form.addRow("", service_note)
        chooser._chooser_editors = built_editors
        cli_without_settings = provider in {
            "codex_cli", "claude_cli", "gemini_cli", "antigravity", "opencode_cli",
        } and not built_editors
        chooser.save_button.setVisible(not cli_without_settings)
        chooser._provider_privacy_provider = canonical_provider(provider)
        privacy_box = chooser.QtWidgets.QFrame(card)
        privacy_box.setObjectName("juryProviderPrivacyBox")
        chooser.provider_privacy_box = privacy_box
        privacy_layout = chooser.QtWidgets.QVBoxLayout(privacy_box)
        privacy_layout.setContentsMargins(10, 7, 10, 7)
        privacy_layout.setSpacing(3)
        chooser.provider_privacy_heading = chooser.QtWidgets.QLabel(
            chooser.text.get("jury_privacy_heading", "Data use for training"), privacy_box,
        )
        chooser.provider_privacy_heading.setObjectName("juryProviderPrivacyHeading")
        chooser.provider_privacy_heading.setWordWrap(True)
        chooser.provider_privacy_heading.setTextFormat(chooser.QtCore.Qt.TextFormat.PlainText)
        privacy_layout.addWidget(chooser.provider_privacy_heading)
        chooser.provider_privacy_summary = chooser.QtWidgets.QLabel(privacy_box)
        chooser.provider_privacy_summary.setObjectName("juryProviderPrivacySummary")
        chooser.provider_privacy_summary.setTextFormat(chooser.QtCore.Qt.TextFormat.PlainText)
        chooser.provider_privacy_summary.setWordWrap(True)
        privacy_layout.addWidget(chooser.provider_privacy_summary)
        chooser.provider_privacy_button = chooser.QtWidgets.QPushButton(privacy_box)
        chooser.provider_privacy_button.setObjectName("juryProviderPrivacyAction")
        chooser.provider_privacy_button.setFlat(True)
        chooser.provider_privacy_button.clicked.connect(chooser._open_provider_privacy_link)
        privacy_layout.addWidget(chooser.provider_privacy_button, alignment=chooser.QtCore.Qt.AlignmentFlag.AlignLeft)
        card_layout.addWidget(privacy_box)
        for endpoint_name in (
            "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "OLLAMA_HOST",
        ):
            editor = built_editors.get(endpoint_name)
            if editor is not None:
                signal = getattr(editor, "textChanged", None)
                if signal is None:
                    signal = getattr(editor, "currentTextChanged", None)
                if signal is not None:
                    signal.connect(chooser._refresh_provider_privacy_notice)
        chooser._refresh_provider_privacy_notice()
        chooser.config_layout.addWidget(card)
        chooser.save_button.setEnabled(bool(getattr(chooser.window, "_settings_dirty", {})))
        for editor in built_editors.values():
            for signal_name in (
                "textEdited", "currentTextChanged", "valueChanged", "currentIndexChanged",
            ):
                signal = getattr(editor, signal_name, None)
                if signal is not None:
                    signal.connect(chooser._sync_save_state)
        chooser._update_action_row_layout()

    def _cli_setting_value(self, name: str) -> str:
        chooser = self.chooser
        dirty = getattr(chooser.window, "_settings_dirty", {})
        if name in dirty:
            return str(dirty[name])
        for row in getattr(chooser.window, "_settings_rows", ()):
            if isinstance(row, Mapping) and str(row.get("name") or "") == name:
                return str(row.get("value") or "")
        return ""
