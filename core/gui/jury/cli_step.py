"""Status chip text and next-step guidance for a CLI provider page."""

from __future__ import annotations

from .catalog import _CLI_PROVIDERS, _provider_label, canonical_provider

_ACCOUNT_NAMES = {"codex_cli": "ChatGPT", "claude_cli": "Claude", "antigravity": "Gemini"}
# Setup action -> (chip key, chip fallback, chip style).
_CHIPS = {
    "install": ("jury_chip_cli_missing", "CLI not installed", "todo"),
    "update": ("jury_chip_cli_update", "Update needed", "todo"),
    "login": ("jury_chip_cli_login", "Sign-in needed", "todo"),
    "inspect": ("jury_chip_check_failed", "Check failed", "warn"),
}
# Setup action -> (sentence key, fallback) explaining the one next step.
_HINTS = {
    "install": (
        "cli_step_install",
        "Install the official {account} CLI on this computer, then sign in with your account.",
    ),
    "update": (
        "cli_step_update",
        "The installed {account} CLI is out of date. Update it to continue.",
    ),
    "login": (
        "cli_step_login",
        "Sign in with your {account} account in the CLI; Callimachus never sees your password.",
    ),
}


class CliStepController:
    """Owns the chip label and the one-sentence hint; state stays on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser
        self._detail: dict[str, str] = {}

    def build_hint(self, parent):
        label = self.chooser.QtWidgets.QLabel(parent)
        label.setObjectName("juryCliStepHint")
        label.setWordWrap(True)
        label.hide()
        self.chooser.cli_step_hint = label
        return label

    def chip(self, provider: str, state: str) -> tuple[str, str]:
        """Chip ``(text, style)`` for a provider whose ``state`` is ready or todo."""
        text = self.chooser.text
        action = self.chooser._cli_setup_actions.get(canonical_provider(provider))
        if state != "ready" and action in _CHIPS:
            key, fallback, style = _CHIPS[action]
            return text.get(key, fallback), style
        return text.get("jury_provider_ready", "Ready"), "ready"

    def refresh_hint(self, provider: str, detail: str | None = None) -> None:
        """Show the sentence for the active provider's current step, else hide it."""
        chooser = self.chooser
        provider = canonical_provider(provider)
        if detail is not None:
            self._detail[provider] = detail
        hint = ""
        if (
            provider == canonical_provider(chooser.active_provider)
            and provider in _CLI_PROVIDERS and not chooser.directory_open
        ):
            action = chooser._cli_setup_actions.get(provider)
            if action == "inspect":
                hint = self._detail.get(provider, "")
            elif action in _HINTS:
                key, fallback = _HINTS[action]
                hint = chooser.text.get(key, fallback).format(
                    account=_ACCOUNT_NAMES.get(provider, provider),
                )
        chooser.cli_step_hint.setText(hint)
        chooser.cli_step_hint.setVisible(bool(hint))

    def show_interrupted(self, provider: str) -> None:
        """A check ended without a result: say so and offer to check again."""
        chooser = self.chooser
        provider = canonical_provider(provider)
        if chooser._cli_setup_actions.get(provider) is None:
            chooser.cli_setup_button.setText(
                chooser.text.get("cli_setup_check_again", "Check again")
            )
            chooser._update_action_row_layout()
            chooser.cli_setup_button.setEnabled(
                callable(getattr(chooser.window, "_cli_setup_factory", None))
            )
        chooser.window.llm_picker_status.setText(
            f"{_provider_label(chooser.window, provider)}: "
            + chooser.text.get("cli_setup_check_interrupted", "The check was interrupted.")
        )
        self.refresh_hint(provider)
