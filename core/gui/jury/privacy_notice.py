"""Provider privacy notice rendering for the Jury chooser."""

from __future__ import annotations

from core.gui.presentation.provider_privacy import provider_privacy_notice, training_notice_tone


class PrivacyNoticeController:
    """Owns the provider privacy notice; chooser state and widgets stay on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser

    def _provider_privacy_endpoint(self) -> str:
        chooser = self.chooser
        name = {
            "openai": "OPENAI_BASE_URL",
            "anthropic": "ANTHROPIC_BASE_URL",
            "ollama": "OLLAMA_HOST",
        }.get(getattr(chooser, "_provider_privacy_provider", ""))
        if not name:
            return ""
        editor = getattr(chooser, "_chooser_editors", {}).get(name)
        if editor is not None:
            value = getattr(editor, "text", None)
            if callable(value):
                return str(value())
            value = getattr(editor, "currentText", None)
            if callable(value):
                return str(value())
        return chooser._cli_setting_value(name)

    def _refresh_provider_privacy_notice(self, *_args) -> None:
        chooser = self.chooser
        heading = getattr(chooser, "provider_privacy_heading", None)
        summary_label = getattr(chooser, "provider_privacy_summary", None)
        button = getattr(chooser, "provider_privacy_button", None)
        if heading is None or summary_label is None or button is None:
            return
        summary_key, _detail_key, action_key, url = provider_privacy_notice(
            getattr(chooser, "_provider_privacy_provider", ""),
            chooser._provider_privacy_endpoint(),
        )
        summary_label.setText(chooser.text.get(summary_key, "Training use not verified"))
        tone = training_notice_tone(summary_key)
        dark = bool(getattr(chooser.window, "_dark", False))
        background, edge, ink = {
            "green": ("#17362a", "#63d98a", "#ddf9e9") if dark else ("#edf9f0", "#348247", "#153e25"),
            "yellow": ("#3c321b", "#efc36e", "#fff2ce") if dark else ("#fff7e2", "#a47416", "#503509"),
            "red": ("#421f25", "#ff8c8a", "#ffe3e3") if dark else ("#fff0ef", "#b42318", "#661f17"),
            "neutral": tuple(chooser._palette()[key] for key in ("accent", "border", "text")),
        }[tone]
        box = chooser.provider_privacy_box
        box.setProperty("trainingTone", tone)
        box.setStyleSheet(
            f"QFrame#juryProviderPrivacyBox {{ background: {background}; border: 1px solid {edge}; "
            f"border-radius: 6px; }}"
            f"QLabel {{ background: transparent; color: {ink}; }}"
            "QLabel#juryProviderPrivacyHeading { font-weight: 650; }"
            f"QPushButton#juryProviderPrivacyAction {{ padding: 2px 4px; color: {ink}; "
            "background: transparent; border: 1px solid transparent; text-decoration: underline; }"
            f"QPushButton#juryProviderPrivacyAction:hover, QPushButton#juryProviderPrivacyAction:focus "
            f"{{ border-color: {edge}; }}"
        )
        caveat = chooser.text.get(
            "jury_privacy_public_caveat",
            "Account settings and retention are not verified.",
        )
        button.setText(chooser.text.get(action_key, "Privacy"))
        button.setProperty(
            "providerId", getattr(chooser, "_provider_privacy_provider", ""),
        )
        action_help_key = {
            "jury_privacy_settings_button": "jury_privacy_settings_action_help",
            "jury_privacy_policy_button": "jury_privacy_policy_action_help",
            "jury_privacy_help_button": "jury_privacy_help_action_help",
        }.get(action_key, "jury_privacy_policy_action_help")
        action_help = chooser.text.get(action_help_key, "Opens public provider privacy guidance.")
        button.setToolTip(f"{action_help} {caveat}")
        button.setVisible(bool(url))

    def _open_provider_privacy_link(self) -> None:
        chooser = self.chooser
        provider = getattr(chooser, "_provider_privacy_provider", "")
        _summary, _detail, _action, url = provider_privacy_notice(
            provider, chooser._provider_privacy_endpoint(),
        )
        if url:
            chooser.QtGui.QDesktopServices.openUrl(chooser.QtCore.QUrl(url))
