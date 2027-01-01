"""Public provider disclosures and explicit privacy links, not account attestations.

Sources and scope were reviewed on 2026-11-13; see
docs/reference/provider-data-training.md. No account setting is read or changed.
"""
from __future__ import annotations

from urllib.parse import urlsplit


# Localized summary, localized caveat, action label, public destination.
_NOTICES: dict[str, tuple[str, str, str, str]] = {
    "codex_cli": (
        "jury_privacy_codex_choice", "jury_privacy_codex_detail",
        "jury_privacy_settings_button", "https://chatgpt.com/#settings/DataControls",
    ),
    "claude_cli": (
        "jury_privacy_account_choice", "jury_privacy_claude_detail",
        "jury_privacy_settings_button", "https://claude.ai/settings/data-privacy-controls",
    ),
    "antigravity": (
        "jury_privacy_antigravity_choice", "jury_privacy_antigravity_detail",
        "jury_privacy_help_button",
        "https://antigravity.google/docs/settings#ai-credits-and-feedback",
    ),
    "openai": (
        "jury_privacy_no_training_default", "jury_privacy_openai_detail",
        "jury_privacy_settings_button",
        "https://platform.openai.com/settings/organization/data-controls/sharing",
    ),
    "anthropic": (
        "jury_privacy_no_training_default", "jury_privacy_anthropic_detail",
        "jury_privacy_policy_button",
        "https://privacy.claude.com/en/articles/7996868-is-my-data-used-for-model-training",
    ),
    "deepseek": (
        "jury_privacy_may_train", "jury_privacy_deepseek_detail",
        "jury_privacy_policy_button",
        "https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html",
    ),
    "gemini": (
        "jury_privacy_gemini_terms", "jury_privacy_gemini_detail",
        "jury_privacy_policy_button", "https://ai.google.dev/gemini-api/terms#data-use-paid",
    ),
    "gemini_cli": (
        "jury_privacy_auth_terms", "jury_privacy_gemini_cli_detail",
        "jury_privacy_help_button",
        "https://geminicli.com/docs/resources/tos-privacy/",
    ),
    "glm": (
        "jury_privacy_unverified", "jury_privacy_glm_detail",
        "jury_privacy_policy_button", "https://docs.bigmodel.cn/cn/terms/privacy-policy",
    ),
    "xai": (
        "jury_privacy_no_training_default", "jury_privacy_xai_detail",
        "jury_privacy_policy_button", "https://docs.x.ai/developers/faq/security",
    ),
    "groq": (
        "jury_privacy_no_training_default", "jury_privacy_groq_detail",
        "jury_privacy_policy_button", "https://console.groq.com/docs/legal/services-agreement",
    ),
    "mistral": (
        "jury_privacy_plan_model", "jury_privacy_mistral_detail",
        "jury_privacy_help_button",
        "https://help.mistral.ai/en/articles/455207-can-i-opt-out-of-my-input-or-output-data-being-used-for-training",
    ),
    "opencode": (
        "jury_privacy_model_terms", "jury_privacy_opencode_detail",
        "jury_privacy_policy_button", "https://opencode.ai/docs/console/models/#privacy",
    ),
    "opencode_cli": (
        "jury_privacy_model_terms", "jury_privacy_opencode_go_detail",
        "jury_privacy_policy_button", "https://opencode.ai/docs/console/go/#privacy",
    ),
    "openrouter": (
        "jury_privacy_routing", "jury_privacy_openrouter_detail",
        "jury_privacy_settings_button", "https://openrouter.ai/settings/privacy",
    ),
    "typesafe": (
        "jury_privacy_no_training_inputs", "jury_privacy_typesafe_detail",
        "jury_privacy_policy_button", "https://typesafe.ai/legal/privacy-policy",
    ),
    "ollama": (
        "jury_privacy_no_training", "jury_privacy_ollama_detail",
        "jury_privacy_policy_button", "https://ollama.com/privacy",
    ),
    "freetoken": (
        "jury_privacy_upstream", "jury_privacy_bridge_detail", "", "",
    ),
    "host": (
        "jury_privacy_upstream", "jury_privacy_bridge_detail", "", "",
    ),
}


def training_notice_tone(summary_key: str) -> str:
    if summary_key in {
        "jury_privacy_no_training", "jury_privacy_no_training_default", "jury_privacy_no_training_inputs",
    }:
        return "green"
    if summary_key in {
        "jury_privacy_account_choice", "jury_privacy_codex_choice", "jury_privacy_antigravity_choice",
        "jury_privacy_gemini_terms", "jury_privacy_auth_terms",
        "jury_privacy_plan_model", "jury_privacy_model_terms", "jury_privacy_routing",
    }:
        return "yellow"
    if summary_key == "jury_privacy_training_required":
        return "red"
    return "neutral"


def provider_privacy_notice(provider: str, endpoint: str = "") -> tuple[str, str, str, str]:
    """Return public guidance for a canonical chooser provider and staged endpoint."""
    if provider in {"openai", "anthropic", "ollama"} and endpoint.strip():
        try:
            parsed = urlsplit(endpoint.strip())
            host = (parsed.hostname or "").casefold()
            port = parsed.port
            clean_authority = parsed.username is None and parsed.password is None
            official_api = (
                parsed.scheme == "https" and port in {None, 443}
                and host == {"openai": "api.openai.com", "anthropic": "api.anthropic.com"}.get(provider)
            )
            official_ollama = provider == "ollama" and (
                (parsed.scheme in {"http", "https"} and host in {"localhost", "127.0.0.1", "::1"}
                 and port in {None, 11434})
                or (parsed.scheme == "https" and host == "ollama.com" and port in {None, 443})
            )
            standard = clean_authority and (official_api or official_ollama)
        except ValueError:
            standard = False
        if not standard:
            return (
                "jury_privacy_custom_endpoint", "jury_privacy_custom_detail",
                "", "",
            )
    return _NOTICES.get(provider, (
        "jury_privacy_unverified", "jury_privacy_unknown_detail", "", "",
    ))
