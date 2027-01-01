# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused tests for no-generation Verify startup checks."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from core.app.providers import readiness


def _freetoken_env():
    return {
        "CITATION_VERIFIER_VERIFY_BACKENDS": "freetoken_authenticated",
        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "off",
        "FREETOKEN_MODEL": "model-one",
        "FREETOKEN_API_KEY": "key-one",
    }


def test_startup_worker_validates_policy_without_calling_a_model(monkeypatch):
    monkeypatch.setattr(
        "core.verify.backends.transport.call_registered_provider",
        lambda *_args, **_kwargs: pytest.fail("startup check must not make a model request"),
    )

    result = readiness._worker_startup_check(_freetoken_env())

    assert result == {"ok": True}


def test_startup_maps_structured_codex_config_refusal_without_raw_diagnostics(monkeypatch):
    from core.infra.cli_accounts import CodexCliInvalidConfig
    from core.verify.backends import codex_cli
    from core.verify.backends.errors import ConfigError

    env = {
        "CITATION_VERIFIER_VERIFY_BACKENDS": "codex_cli",
        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "off",
        "CODEX_CLI_MODEL": "gpt-6.1-codex",
        "OPENAI_API_KEY": "private-config-value",
    }
    monkeypatch.setattr(readiness, "find_cli", lambda *_args: "codex")

    def reject(_path, _env):
        try:
            raise CodexCliInvalidConfig("mcp_servers", 27)
        except CodexCliInvalidConfig:
            raise ConfigError("safe wrapper") from None

    monkeypatch.setattr(codex_cli, "_require_native_account", reject)
    monkeypatch.setattr(
        "core.verify.backends.transport.call_registered_provider",
        lambda *_args, **_kwargs: pytest.fail("startup check must not make a model request"),
    )

    result = readiness._worker_startup_check(env)

    assert result == {
        "ok": False,
        "selector": "codex_cli:gpt-6.1-codex",
        "message_key": "cli_setup_codex_config_rejected",
        "config_field": "mcp_servers",
        "config_line": 27,
        "message": "Codex rejected mcp_servers in config.toml at line 27.",
    }
    assert "private-config-value" not in repr(result)


def test_startup_maps_missing_cli_and_bad_selected_model_to_actionable_keys(monkeypatch):
    missing = {
        "CITATION_VERIFIER_VERIFY_BACKENDS": "gemini_cli",
        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "off",
        "GEMINI_CLI_MODEL": "gemini-2.5-pro",
    }
    monkeypatch.setattr(readiness, "find_cli", lambda *_args: None)

    result = readiness._worker_startup_check(missing)

    assert result["message_key"] == "cli_setup_missing"
    assert result["selector"] == "gemini_cli:gemini-2.5-pro"

    invalid_model = {**missing, "GEMINI_CLI_MODEL": "latest"}
    monkeypatch.setattr(readiness, "find_cli", lambda *_args: pytest.fail("model check precedes lookup"))
    result = readiness._worker_startup_check(invalid_model)
    assert result["message_key"] == "jury_startup_model_required"


def test_startup_reports_missing_selected_model_field_without_echoing_input():
    env = {
        "CITATION_VERIFIER_VERIFY_BACKENDS": "claude_cli",
        "CLAUDE_CLI_MODEL": "",
    }

    result = readiness._startup_config_refusal(
        env, ValueError("CLAUDE_CLI_MODEL must be non-empty unique CSV"),
    )

    assert result["message_key"] == "jury_startup_model_required"
    assert "CLAUDE_CLI_MODEL" not in repr(result)


@pytest.mark.parametrize(
    ("error_type", "expected_key"),
    [
        ("rate", "cli_setup_rate_limited"),
        ("timeout", "cli_setup_timeout"),
        ("transient", "cli_setup_network_error"),
    ],
)
def test_startup_keeps_rate_limit_timeout_and_network_reasons_distinct(error_type, expected_key):
    from core.verify.backends.errors import BackendTimeoutError, RateLimitError, TransientError

    error = {
        "rate": RateLimitError("raw provider text"),
        "timeout": BackendTimeoutError("raw provider text"),
        "transient": TransientError("raw provider text"),
    }[error_type]

    result = readiness._startup_failure(error, "codex_cli", "codex_cli:model-one")

    assert result["message_key"] == expected_key
    assert "raw provider text" not in repr(result)


def test_parent_startup_check_uses_private_child_and_sanitizes_payload(monkeypatch):
    captured = {}

    class FakeSession:
        def __init__(self, argv, environ, *, cwd=None):
            captured.update(argv=argv, environ=dict(environ), cwd=cwd)
            self.deadline = 1.0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def frame(self):
            return {
                "ok": False,
                "message_key": "cli_setup_codex_config_rejected",
                "selector": "codex_cli:gpt-6.1-codex",
                "config_field": "approval_policy",
                "config_line": 8,
                "message": "SECRET RAW STDERR",
                "unexpected": "also not returned",
            }

    monkeypatch.setattr(readiness, "_Session", FakeSession)
    monkeypatch.setattr(readiness, "application_argv", lambda flag: ["app.exe", flag])
    env = _freetoken_env()

    result = readiness.check_verify_startup(env)

    assert captured["argv"] == ["app.exe", "--jury-startup-check"]
    assert captured["cwd"] == Path.cwd()
    assert captured["environ"]["FREETOKEN_API_KEY"] == "key-one"
    assert result == {
        "ok": False,
        "selector": "codex_cli:gpt-6.1-codex",
        "message_key": "cli_setup_codex_config_rejected",
        "config_field": "approval_policy",
        "config_line": 8,
        "message": "Codex rejected approval_policy in config.toml at line 8.",
    }
    assert "SECRET RAW STDERR" not in repr(result)


def test_run_dispatches_private_startup_endpoint_without_reloading_environment(monkeypatch):
    import run as entrypoint

    monkeypatch.setattr(entrypoint, "is_frozen", lambda: False)
    monkeypatch.setattr(entrypoint.sys, "argv", ["run.py", "--jury-startup-check"])
    monkeypatch.setattr(readiness, "startup_main", lambda: 17)

    assert entrypoint._main() == 17


@pytest.mark.parametrize("provider", ["codex_cli", "claude_cli"])
@pytest.mark.parametrize(
    ("error_name", "expected_key"),
    [
        ("ProcessTimeout", "jury_startup_check_timeout"),
        ("ProcessError", "jury_startup_check_failed"),
    ],
)
def test_a_cli_that_did_not_answer_is_not_called_blocked(
    monkeypatch, provider, error_name, expected_key,
):
    from core.infra import cli_process

    def stopped(*_args, **_kwargs):
        raise getattr(cli_process, error_name)("raw process text")

    class Stopped:
        def __init__(self, *_args, **_kwargs):
            self.process = type("Child", (), {"stdin": None})()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def cancel(self):
            return None

        drain = write = wait = read_chunk = stopped

    monkeypatch.setattr(cli_process, "OwnedProcess", Stopped)
    monkeypatch.setattr("core.infra.cli_accounts.require_claude_account_route", lambda *_args: None)
    monkeypatch.setattr("core.verify.backends.claude_cli.require_claude_account_route", lambda *_args: None)
    monkeypatch.setattr(readiness, "find_cli", lambda *_args: sys.executable)
    model = {"codex_cli": "CODEX_CLI_MODEL", "claude_cli": "CLAUDE_CLI_MODEL"}[provider]
    checking = []

    result = readiness._worker_startup_check({
        "CITATION_VERIFIER_VERIFY_BACKENDS": provider,
        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "off",
        model: "model-one",
    }, checking.append)

    assert checking == [f"{provider}:model-one"]
    assert result["message_key"] == expected_key
    assert result["selector"] == f"{provider}:model-one"
    assert "raw process text" not in repr(result)


def _check_with_child(monkeypatch, source, *, seconds=None):
    monkeypatch.setattr(
        readiness, "application_argv", lambda _flag: [sys.executable, "-I", "-c", source],
    )
    if seconds is not None:
        class ShortSession(readiness._Session):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.deadline += seconds - 60

        monkeypatch.setattr(readiness, "_Session", ShortSession)
    return readiness.check_verify_startup(_freetoken_env())


def test_parent_takes_the_answer_without_waiting_for_a_pipe_left_open(monkeypatch):
    started = time.monotonic()

    result = _check_with_child(monkeypatch, (
        "import time\n"
        "print('{\"checking\": \"codex_cli:model-one\"}', flush=True)\n"
        "print('{\"ok\": true}', flush=True)\n"
        "time.sleep(40)\n"
    ))

    assert result == {"ok": True}
    assert time.monotonic() - started < 20


def test_parent_timeout_names_the_cli_and_does_not_blame_the_account(monkeypatch):
    result = _check_with_child(monkeypatch, (
        "import time\n"
        "print('{\"checking\": \"claude_cli:sonnet\"}', flush=True)\n"
        "time.sleep(40)\n"
    ), seconds=5)

    assert result["message_key"] == "jury_startup_check_timeout"
    assert result["selector"] == "claude_cli:sonnet"


@pytest.mark.parametrize("source", ["pass", "print('not json')", "print('{\"ok\": 1}')"])
def test_parent_reports_a_check_without_an_answer_as_not_completed(monkeypatch, source):
    result = _check_with_child(monkeypatch, source)

    assert result["message_key"] == "jury_startup_check_failed"
    assert "selector" not in result


def test_startup_messages_exist_in_every_language():
    import json

    locales = Path(readiness.__file__).parents[2] / "gui" / "assets" / "locales"
    for path in sorted(locales.glob("*.json")):
        text = json.loads(path.read_text(encoding="utf-8"))
        assert not [key for key in readiness._STARTUP_MESSAGE_KEYS if not text.get(key)], path.name
