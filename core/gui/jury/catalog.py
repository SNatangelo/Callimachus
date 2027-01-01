# core/gui/jury/catalog.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Provider catalogue constants and pure helpers for the Jury chooser."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


_ALIASES = {
    "ollama_local": "ollama", "freetoken_authenticated": "freetoken",
    "antigravity_cli": "antigravity", "openai_compatible": "openai",
    "codex-cli": "codex_cli", "claude-code": "claude_cli",
}
_QUICK = (
    ("codex_cli", "Codex CLI"),
    ("claude_cli", "Claude Code"),
    ("antigravity", "Antigravity CLI"),
    ("ollama", "Ollama"),
    ("freetoken", "FreeToken"),
)
_DIRECTORY = (
    ("openai", "OpenAI / compatible API"),
    ("anthropic", "Anthropic API"),
    ("deepseek", "DeepSeek"),
    ("gemini", "Gemini API"),
    ("gemini_cli", "Gemini CLI"),
    ("glm", "GLM (ZhipuAI)"),
    ("xai", "Grok (xAI)"),
    ("groq", "Groq"),
    ("mistral", "Mistral AI"),
    ("opencode_cli", "OpenCode CLI"),
    ("opencode", "OpenCode Zen"),
    ("openrouter", "OpenRouter"),
    ("typesafe", "TypeSafe AI"),
    ("host", "Host integration"),
)
_JURY2_ONLY_PROVIDERS = frozenset({"typesafe"})
_MACOS_UNSUPPORTED_PROVIDERS = frozenset({"freetoken"})
_ADVANCED_NAMES = {
    "REASONING", "REASONING_EFFORT", "VERIFY_CONTEXT_MODE",
    "CONTEXT_PROFILE", "MAX_SOURCE_CHARS",
}
_CLI_PROVIDERS = frozenset({"codex_cli", "claude_cli", "antigravity"})
_CONTEXT_RAG_NAMES = frozenset({
    "CITATION_VERIFIER_VERIFY_CONTEXT_MODE",
    "CITATION_VERIFIER_CONTEXT_PROFILE",
    "CITATION_VERIFIER_MAX_SOURCE_CHARS",
})


# Provider rows (left list and "Altri provider" directory) share one icon size and height.
PROVIDER_ROW_ICON = (24, 24)
PROVIDER_ROW_HEIGHT = 55


def canonical_provider(value: Any) -> str:
    provider = str(value or "").strip().lower()
    return _ALIASES.get(provider, provider)


def _is_cli_provider(value: Any) -> bool:
    provider = canonical_provider(value)
    return provider in _CLI_PROVIDERS or provider.endswith("_cli")


def _provider_label(window, provider: str) -> str:
    display_labels = {
        "codex_cli": "ChatGPT", "claude_cli": "Claude", "antigravity": "Gemini · Antigravity",
    }
    display = display_labels.get(canonical_provider(provider))
    if display:
        return display
    for provider_id, label in (*_QUICK, *_DIRECTORY):
        if canonical_provider(provider_id) == canonical_provider(provider):
            return label
    try:
        label = str(window._llm_provider_name(provider) or "").strip()
    except (AttributeError, TypeError, ValueError):
        label = ""
    return label or provider.replace("_", " ").title()


def _setting_provider_ids(row: Mapping[str, Any]) -> set[str]:
    ids = {
        canonical_provider(row.get("check_provider")),
        canonical_provider(row.get("model_provider")),
    }
    name = str(row.get("name") or "").upper()
    if name in {"CITATION_VERIFIER_LLM_HOST_COMMAND", "CITATION_VERIFIER_MODEL"}:
        ids.add("host")
    prefixes = (
        ("OPENAI_", "openai"), ("ANTHROPIC_", "anthropic"),
        ("GEMINI_CLI_", "gemini_cli"), ("GEMINI_", "gemini"),
        ("OPENROUTER_", "openrouter"), ("OLLAMA_", "ollama"),
        ("DEEPSEEK_", "deepseek"), ("GROQ_", "groq"), ("XAI_", "xai"),
        ("FREETOKEN_", "freetoken"), ("TYPESAFE_", "typesafe"),
        ("ZHIPUAI_", "glm"), ("MISTRAL_", "mistral"),
        ("OPENCODE_CLI_", "opencode_cli"), ("OPENCODE_", "opencode"),
        ("CLAUDE_CLI_", "claude_cli"), ("CODEX_CLI_", "codex_cli"),
        ("ANTIGRAVITY_CLI_", "antigravity"), ("CALLIMACHUS_HOST_", "host"),
    )
    for prefix, provider in prefixes:
        if name.startswith(prefix):
            ids.add(canonical_provider(provider))
            break
    ids.discard("")
    return ids


def _advanced_row(row: Mapping[str, Any]) -> bool:
    name = str(row.get("name") or "").upper()
    return name in {"CITATION_VERIFIER_" + item for item in _ADVANCED_NAMES}


def _provider_configuration_row(row: Mapping[str, Any], provider: str) -> bool:
    """Expose provider credentials, endpoints, and the explicit host command."""
    if canonical_provider(provider) not in _setting_provider_ids(row):
        return False
    name = str(row.get("name") or "").upper()
    if _is_cli_provider(provider) and name.endswith("_API_KEY"):
        return False
    if row.get("control") == "secret" and name.endswith("_API_KEY"):
        return True
    return name in {
        "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "OLLAMA_HOST", "FREETOKEN_HOST",
        "CITATION_VERIFIER_LLM_HOST_COMMAND", "CITATION_VERIFIER_MODEL",
    }


def current_platform() -> str:
    """Platform string read through the chooser module so tests can patch it."""
    from .. import jury_chooser

    return jury_chooser.sys.platform
