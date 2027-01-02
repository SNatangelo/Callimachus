# core/app/providers/readiness.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated Verify startup checks and the explicit pre-run response probe."""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from core.app.providers.cli_discovery import _Session
from core.app.runtime_paths import application_argv
from core.infra._local_executables import find_cli


_CLI_COMMANDS = {
    "codex_cli": "codex",
    "claude_cli": "claude",
    "gemini_cli": "gemini",
    "antigravity_cli": "agy",
    "opencode_cli": "opencode",
}
_SAFE_PROVIDER = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_SAFE_SELECTOR = re.compile(
    r"[a-z][a-z0-9_]{0,63}:[A-Za-z0-9][A-Za-z0-9._:/@+\-\[\]()]{0,199}\Z")
_SAFE_CONFIG_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}\Z")
_STARTUP_MESSAGE_KEYS = frozenset({
    "jury_startup_check_failed",
    "jury_startup_check_timeout",
    "jury_startup_invalid",
    "jury_startup_model_required",
    "cli_setup_missing",
    "cli_setup_update_required",
    "cli_setup_login_required",
    "cli_setup_account_route_blocked",
    "cli_setup_account_unverified",
    "cli_setup_network_error",
    "cli_setup_rate_limited",
    "cli_setup_timeout",
    "cli_setup_model_unavailable",
    "cli_setup_unsupported",
    "cli_setup_codex_config_rejected",
})
_STARTUP_MESSAGES = {
    "jury_startup_check_failed": "The jury check could not be completed; nothing was established about the account.",
    "jury_startup_check_timeout": "The jury check did not finish in time; nothing was established about the account.",
    "jury_startup_invalid": "The selected Verify startup settings are invalid.",
    "jury_startup_model_required": "Select a valid model for every active jury lane.",
    "cli_setup_missing": "A selected CLI is not installed or could not be found.",
    "cli_setup_update_required": "Update the installed CLI to continue.",
    "cli_setup_login_required": "Sign in to the selected CLI account before continuing.",
    "cli_setup_account_route_blocked": "The selected CLI account route is blocked by its configuration.",
    "cli_setup_account_unverified": "Selected CLI account access could not be confirmed.",
    "cli_setup_network_error": "The selected CLI could not reach a required service.",
    "cli_setup_rate_limited": "The selected CLI account is rate limited or out of quota.",
    "cli_setup_timeout": "The selected CLI startup check timed out.",
    "cli_setup_model_unavailable": "A selected jury model is invalid or unavailable.",
    "cli_setup_unsupported": "A selected CLI or account mode cannot be checked here.",
}


def _verify_inputs(environ: Mapping[str, str]):
    """Resolve the same fail-closed Verify policy without contacting a model."""
    from core.verify.claim_evidence.config import (
        GENERIC_MODEL_ENV, ProviderEnvSpec, resolve_config,
    )
    from core.verify.claim_evidence.adapters.llm.registry import registered_provider_metadata
    from core.verify.claim_evidence.adapters.llm.credentials import credentials_from_config
    from core.app.providers.discovery import normalize_endpoint

    specs = tuple(ProviderEnvSpec(name, key, model or GENERIC_MODEL_ENV, keyless, capability)
                  for name, key, model, keyless, capability in registered_provider_metadata())
    config = resolve_config(environ, specs, run_id="desktop-readiness-probe")
    selected_names = {provider.name for provider in config.providers}
    for name, providers in (
        ("OPENAI_BASE_URL", {"openai_compatible"}),
        ("ANTHROPIC_BASE_URL", {"anthropic"}),
        ("OLLAMA_HOST", {"ollama", "ollama_local"}),
        ("FREETOKEN_HOST", {"freetoken", "freetoken_authenticated"}),
    ):
        if selected_names & providers and environ.get(name):
            normalize_endpoint(environ[name])
    credentials = credentials_from_config(config, specs, environ)
    return config, credentials


def _failure(exc: Exception, selector: str) -> dict:
    from core.verify.backends.errors import (
        AuthError, BackendTimeoutError, ConfigError, LaneError, RateLimitError,
    )
    status = None
    current = exc
    for _ in range(4):
        code = getattr(current, "code", None) or getattr(current, "status_code", None)
        if isinstance(code, int) and 400 <= code < 600:
            status = code
            break
        match = re.search(r"(?:HTTP|status(?:_code)?)\s*[:=]?\s*(401|403|429)\b", str(current), re.I)
        if match:
            status = int(match[1])
            break
        current = current.__cause__ or current.__context__
        if current is None:
            break
    if status == 401:
        message = "The API key was rejected or has expired."
    elif status == 403:
        message = "The API key was rejected or lacks permission to use this model."
    elif isinstance(exc, AuthError):
        message = "Authentication failed. Check the API key or sign in to the CLI."
    elif status == 429 or isinstance(exc, RateLimitError):
        message = "The provider rate limit or account quota was reached."
    elif isinstance(exc, (BackendTimeoutError, TimeoutError)):
        message = "The provider response timed out."
    elif isinstance(exc, LaneError):
        message = "The selected model is unavailable for this account."
    elif isinstance(exc, ConfigError):
        message = "The selected provider configuration is invalid."
    else:
        message = "The selected model did not return a usable response."
    return {"ok": False, "selector": selector, "message": message, "status_code": status}


def _worker_check(environ: Mapping[str, str]) -> dict:
    """Run only in a dedicated child, whose env is the exact proposed run env."""
    from core.verify.backends.transport import call_registered_provider
    from core.app.providers.discovery import _model_id

    if not str(environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or "").strip():
        return {"ok": True, "checked": []}
    try:
        config, credentials = _verify_inputs(environ)
    except Exception:
        return {"ok": False, "message": "The selected jury configuration is invalid.", "checked": []}
    checked = []
    for provider in config.providers:
        for lane in provider.lanes:
            if not lane.jury1_eligible and not (config.jury2_level != "off" and lane.jury2_eligible):
                continue
            selector = f"{provider.name}:{lane.model}"
            try:
                if _model_id(lane.model) != lane.model:
                    raise ValueError("invalid model identifier")
                secret = credentials.resolve(lane.key_alias, lane.key_fingerprint)
                if secret is not None and any(ord(char) < 32 or ord(char) == 127 for char in secret):
                    raise ValueError("invalid credential")
                raw = call_registered_provider(
                    provider.name, "Connectivity check. Reply briefly with OK.",
                    json.dumps({"task": {"task_id": "provider_readiness",
                                          "instructions": "Reply briefly with OK."}}),
                    lane.model, secret, max_tokens=256, reasoning="off",
                )
                if not isinstance(raw, str) or not raw.strip():
                    raise ValueError("empty response")
                try:
                    envelope = json.loads(raw)
                except ValueError:
                    envelope = None
                if isinstance(envelope, dict) and (
                    not envelope or envelope.get("is_error") is True or envelope.get("error")
                ):
                    raise ValueError("provider error envelope")
            except Exception as exc:
                return {**_failure(exc, selector), "checked": checked}
            checked.append(selector)
    return {"ok": bool(checked), "checked": checked,
            "message": "Selected juries responded." if checked else "No active jury is configured."}


def _active_lanes(config):
    for provider in config.providers:
        lanes = tuple(
            lane for lane in provider.lanes
            if lane.jury1_eligible or (config.jury2_level != "off" and lane.jury2_eligible)
        )
        if lanes:
            yield provider, lanes


def _safe_selector(provider: str, model: str, model_id) -> str | None:
    if not _SAFE_PROVIDER.fullmatch(provider) or model_id(model) != model:
        return None
    return f"{provider}:{model}"


def _startup_refusal(
    message_key: str, selector: str | None = None, *,
    config_field: str | None = None, config_line: int | None = None,
) -> dict:
    payload = {"ok": False, "message_key": message_key}
    if selector is not None:
        payload["selector"] = selector
    if message_key == "cli_setup_codex_config_rejected":
        if (
            isinstance(config_field, str) and _SAFE_CONFIG_FIELD.fullmatch(config_field)
            and type(config_line) is int and 1 <= config_line <= 1_000_000
        ):
            payload.update(
                config_field=config_field,
                config_line=config_line,
                message=f"Codex rejected {config_field} in config.toml at line {config_line}.",
            )
            return payload
        message_key = "cli_setup_account_route_blocked"
        payload["message_key"] = message_key
    payload["message"] = _STARTUP_MESSAGES[message_key]
    return payload


def _startup_config_refusal(environ: Mapping[str, str], exc: Exception) -> dict:
    """Recognize only selected model-field CSV errors; hide all parser text."""
    match = re.fullmatch(
        r"([A-Z][A-Z0-9_]*) must be non-empty unique CSV", str(exc),
    )
    if match is not None:
        field = match.group(1)
        try:
            from core.verify.claim_evidence.config import GENERIC_MODEL_ENV
            from core.verify.claim_evidence.adapters.llm.registry import registered_provider_metadata

            model_fields = {
                model or GENERIC_MODEL_ENV
                for name, _key, model, _keyless, _capability in registered_provider_metadata()
                if name in {
                    item.strip()
                    for item in str(environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or "").split(",")
                }
            }
            if field in model_fields:
                return _startup_refusal("jury_startup_model_required")
        except Exception:
            pass
    return _startup_refusal("jury_startup_invalid")


def _exception_chain(exc: BaseException):
    seen = set()
    current = exc
    for _ in range(8):
        if current is None or id(current) in seen:
            break
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _startup_failure(exc: Exception, provider: str, selector: str | None) -> dict:
    from core.infra.cli_accounts import (
        AccountRouteError, CodexCliInvalidConfig, CodexCliNetworkError,
        CodexCliUpdateRequired,
    )
    from core.infra.cli_process import ProcessError, ProcessTimeout
    from core.verify.backends.errors import (
        AuthError, BackendTimeoutError, ConfigError, LaneError, RateLimitError,
        TransientError,
    )

    chain = tuple(_exception_chain(exc))
    for cause in chain:
        if isinstance(cause, CodexCliInvalidConfig):
            return _startup_refusal(
                "cli_setup_codex_config_rejected", selector,
                config_field=getattr(cause, "field", None),
                config_line=getattr(cause, "line", None),
            )
    if any(isinstance(cause, CodexCliUpdateRequired) for cause in chain):
        return _startup_refusal("cli_setup_update_required", selector)
    if any(isinstance(cause, CodexCliNetworkError) for cause in chain):
        return _startup_refusal("cli_setup_network_error", selector)
    if any(isinstance(cause, AuthError) for cause in chain):
        return _startup_refusal("cli_setup_login_required", selector)
    # The guards wrap these in a route error, but a CLI that was slow or could
    # not be run says nothing about its account or its configuration.
    if any(isinstance(cause, ProcessTimeout) for cause in chain):
        return _startup_refusal("jury_startup_check_timeout", selector)
    if any(isinstance(cause, ProcessError) for cause in chain):
        return _startup_refusal("jury_startup_check_failed", selector)
    if any(isinstance(cause, AccountRouteError) for cause in chain):
        return _startup_refusal("cli_setup_account_route_blocked", selector)
    if any(isinstance(cause, RateLimitError) for cause in chain):
        return _startup_refusal("cli_setup_rate_limited", selector)
    if any(isinstance(cause, (BackendTimeoutError, TimeoutError)) for cause in chain):
        return _startup_refusal("cli_setup_timeout", selector)
    if any(isinstance(cause, TransientError) for cause in chain):
        return _startup_refusal("cli_setup_network_error", selector)
    if any(isinstance(cause, LaneError) for cause in chain):
        return _startup_refusal("cli_setup_model_unavailable", selector)
    if provider == "antigravity_cli" and any(isinstance(cause, ConfigError) for cause in chain):
        return _startup_refusal("cli_setup_account_route_blocked", selector)
    # These strings are produced by the Verify account guards themselves; no
    # child stderr, configuration values, or credential text is consulted.
    route_messages = {
        "Codex CLI is using an API or external provider; sign in with the native ChatGPT account.",
        "Claude Code is using an API or third-party provider; sign in with claude.ai.",
        "Antigravity account settings select an API, ADC, or unsupported provider route.",
    }
    if any(isinstance(cause, ConfigError) and str(cause) in route_messages for cause in chain):
        return _startup_refusal("cli_setup_account_route_blocked", selector)
    if any(isinstance(cause, ConfigError) for cause in chain):
        return _startup_refusal("cli_setup_account_unverified", selector)
    return _startup_refusal("cli_setup_account_unverified", selector)


def _require_selected_cli_account(provider: str, path: str, environ: Mapping[str, str]) -> None:
    from core.infra._local_executables import cli_environment
    from core.infra.cli_accounts import account_environment

    if provider == "codex_cli":
        from core.verify.backends import codex_cli

        env = account_environment(provider, cli_environment("codex", environ))
        codex_cli._require_native_account(path, env)
    elif provider == "claude_cli":
        from core.verify.backends import claude_cli

        env = account_environment(provider, cli_environment("claude", environ))
        claude_cli._require_native_account(path, env)
    elif provider == "antigravity_cli":
        from core.verify.backends import antigravity_cli

        antigravity_cli._require_native_account_route(environ)
        with tempfile.TemporaryDirectory(prefix="callimachus-agy-") as temporary:
            antigravity_cli._require_hook_guard(Path(temporary).resolve(), environ)


def _worker_startup_check(
    environ: Mapping[str, str], checking: Callable[[str], None] | None = None,
) -> dict:
    """Check Verify configuration and selected CLI routes without a model turn.

    ``checking`` is told which selector is about to be checked.
    """
    if not str(environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or "").strip():
        return {"ok": True}
    try:
        config, credentials = _verify_inputs(environ)
        from core.app.providers.discovery import _model_id
    except Exception as exc:
        return _startup_config_refusal(environ, exc)

    active = tuple(_active_lanes(config))
    if not active:
        return _startup_refusal("jury_startup_model_required")
    for provider, lanes in active:
        first_selector = None
        for lane in lanes:
            selector = _safe_selector(provider.name, lane.model, _model_id)
            if first_selector is None:
                first_selector = selector
            if selector is None:
                return _startup_refusal("jury_startup_model_required")
            if provider.name == "antigravity_cli":
                try:
                    from core.verify.backends import antigravity_cli

                    antigravity_cli._require_slug(lane.model)
                except Exception:
                    return _startup_refusal("jury_startup_model_required", selector)
            elif provider.name == "gemini_cli":
                try:
                    from core.verify.backends import gemini_cli

                    gemini_cli._validate_model(lane.model)
                except Exception:
                    return _startup_refusal("jury_startup_model_required", selector)
            elif provider.name == "opencode_cli":
                try:
                    from core.verify.backends import opencode_cli

                    opencode_cli._validate_model(lane.model)
                except Exception:
                    return _startup_refusal("jury_startup_model_required", selector)
            try:
                secret = credentials.resolve(lane.key_alias, lane.key_fingerprint)
            except Exception:
                return _startup_refusal("jury_startup_invalid", selector)
            if secret is not None and any(ord(char) < 32 or ord(char) == 127 for char in secret):
                return _startup_refusal("jury_startup_invalid", selector)

        command = _CLI_COMMANDS.get(provider.name)
        if command is None:
            if provider.name.endswith("_cli"):
                return _startup_refusal("cli_setup_unsupported", first_selector)
            continue
        path = find_cli(command, environ)
        if path is None:
            return _startup_refusal("cli_setup_missing", first_selector)
        if checking is not None and first_selector is not None:
            checking(first_selector)
        try:
            if provider.name in {"codex_cli", "claude_cli", "antigravity_cli"}:
                _require_selected_cli_account(provider.name, path, environ)
        except Exception as exc:
            return _startup_failure(exc, provider.name, first_selector)

    return {"ok": True}


def check_verify_readiness(environ: Mapping[str, str]) -> dict:
    if not str(environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or "").strip():
        return {"ok": True, "checked": []}
    # Adapters read endpoints/timeouts from os.environ. A child avoids changing
    # shared GUI state or racing other provider/catalog checks.
    values = {**environ, "CITATION_VERIFIER_LLM_TIMEOUT": "15", "PYTHONIOENCODING": "utf-8"}
    try:
        with _Session(application_argv("--jury-readiness-probe"), values) as session:
            # Multiple explicitly selected lanes may each need one response.
            session.deadline += 52
            result = session.document()
            if result.get("ok") is True and isinstance(result.get("checked"), list):
                return result
            if result.get("ok") is False:
                return result
    except Exception:
        pass
    return {"ok": False, "checked": [], "message": "The jury response check failed or timed out."}


def _safe_startup_selector(value: object) -> str | None:
    return value if isinstance(value, str) and _SAFE_SELECTOR.fullmatch(value) else None


def _safe_startup_payload(value: object) -> dict:
    if not isinstance(value, dict) or type(value.get("ok")) is not bool:
        return _startup_refusal("jury_startup_check_failed")
    if value["ok"]:
        return {"ok": True}

    message_key = value.get("message_key")
    if not isinstance(message_key, str) or message_key not in _STARTUP_MESSAGE_KEYS:
        return _startup_refusal("jury_startup_check_failed")
    return _startup_refusal(
        message_key,
        _safe_startup_selector(value.get("selector")),
        config_field=value.get("config_field"),
        config_line=value.get("config_line"),
    )


def check_verify_startup(environ: Mapping[str, str]) -> dict:
    """Check the selected Verify configuration and CLI accounts without a model turn."""
    if not str(environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or "").strip():
        return {"ok": True}
    values = {
        **environ,
        "CITATION_VERIFIER_LLM_TIMEOUT": "15",
        "PYTHONIOENCODING": "utf-8",
    }
    selector = None
    timed_out = False
    try:
        with _Session(
            application_argv("--jury-startup-check"), values, cwd=Path.cwd(),
        ) as session:
            # Codex's non-generative startup-policy check can include its bounded
            # network request in addition to local account and config checks.
            session.deadline += 52
            try:
                # The answer is the first line with a verdict: a helper that a
                # CLI left behind may keep the pipe open long after it.
                while "ok" not in (frame := session.frame()):
                    selector = _safe_startup_selector(frame.get("checking"))
            except Exception:
                timed_out = time.monotonic() >= session.deadline
                raise
            return _safe_startup_payload(frame)
    except Exception:
        return _startup_refusal(
            "jury_startup_check_timeout" if timed_out else "jury_startup_check_failed", selector,
        )


def main() -> int:
    print(json.dumps(_worker_check(dict(os.environ))), flush=True)
    return 0


def startup_main() -> int:
    def checking(selector: str) -> None:
        print(json.dumps({"checking": selector}), flush=True)

    print(json.dumps(_worker_startup_check(dict(os.environ), checking)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
