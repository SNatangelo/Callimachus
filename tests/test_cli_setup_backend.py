# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Observable account-route and setup boundaries for native CLI providers."""
from __future__ import annotations

from email.message import Message
import hashlib
from http.client import HTTPResponse
import io
import json
import os
from pathlib import Path
import socket as socket_module
import stat
import sys
import threading
import time
from unittest import mock

import pytest

from core.app.providers.cli_setup import _login, _providers, service
from core.app.providers.cli_setup import create_session
from core.app.providers.cli_setup import install
from core.app.providers.cli_setup._login import _login_text
from core.app.providers.cli_setup._providers import ProviderFailure, _classify
from core.infra.cli_accounts import (
    AccountRouteError,
    CodexCliUpdateRequired,
    account_environment,
    codex_app_server_cli_args,
    require_claude_account_route,
    validate_codex_live_config,
    validate_codex_startup_config,
)
from core.verify.backends import claude_cli
from core.verify.backends.errors import AuthError, BackendTimeoutError, ConfigError
from core.infra.cli_process import OwnedProcess, ProcessError


def test_blank_selected_model_does_not_fall_back_to_staged_pool_value():
    session = create_session(
        "codex_cli", "", {"CODEX_CLI_MODEL": "gpt-6.1-codex"},
        environ={"OPENAI_API_KEY": "local-api-key"},
    )

    result = session.perform("verify")

    assert result["state"] == "model_required"
    assert result["model"] is None


@pytest.mark.parametrize("report_cleanup_error", [False, True], ids=["clean", "cleanup-error"])
def test_cancel_during_process_construction_waits_for_owned_context_exit(
    tmp_path, monkeypatch, report_cleanup_error,
):
    ready = tmp_path / "child-ready"
    child = tmp_path / "wait-for-stdin.py"
    child.write_text(
        "import os, sys\n"
        "with open(os.environ['FAKECLI_TEST_CHILD_READY'], 'w', encoding='utf-8') as marker:\n"
        "    marker.write('ready')\n"
        "sys.stdin.read()\n",
        encoding="utf-8",
    )
    constructed = threading.Event()
    release_constructor = threading.Event()
    context_exit_started = threading.Event()
    release_context_exit = threading.Event()
    context_exit_finished = threading.Event()
    perform_finished = threading.Event()
    owners = []
    result = {}
    actual_owner = OwnedProcess

    class ObservedOwner:
        def __init__(self, owner):
            self.owner = owner

        def __getattr__(self, name):
            return getattr(self.owner, name)

        def __enter__(self):
            self.owner.__enter__()
            return self

        def __exit__(self, *exc):
            context_exit_started.set()
            if not release_context_exit.wait(5):
                raise ProcessError("The controlled owner exit was not released.")
            try:
                outcome = self.owner.__exit__(*exc)
            finally:
                context_exit_finished.set()
            if report_cleanup_error:
                raise ProcessError("The controlled owner exit reported a cleanup failure.")
            return outcome

    def construct_owner(*args, **kwargs):
        owner = ObservedOwner(actual_owner(*args, **kwargs))
        owners.append(owner.owner)
        constructed.set()
        if not release_constructor.wait(5):
            owner.cancel()
            raise ProcessError("The controlled owner constructor was not released.")
        return owner

    monkeypatch.setattr(service, "OwnedProcess", construct_owner)
    monkeypatch.setattr(_providers, "_path", lambda *_args: sys.executable)
    monkeypatch.setattr(
        _providers, "_argv", lambda _path, _provider, _args, _env: [sys.executable, str(child)],
    )
    session = create_session(
        "codex_cli", None,
        environ={
            "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
            "FAKECLI_TEST_CHILD_READY": str(ready),
        },
    )

    def run_login():
        try:
            result["value"] = session.perform("login")
        finally:
            perform_finished.set()

    worker = threading.Thread(target=run_login, daemon=True)
    worker.start()
    try:
        assert constructed.wait(3)
        deadline = time.monotonic() + 3
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists()
        session.cancel()
        release_constructor.set()

        assert context_exit_started.wait(3)
        assert not perform_finished.is_set()
        release_context_exit.set()
        worker.join(5)
        assert not worker.is_alive()
        assert context_exit_finished.is_set()
        assert owners[0].finished
        assert result["value"]["state"] == "cancelled"
    finally:
        release_constructor.set()
        release_context_exit.set()
        session.cancel()
        worker.join(5)
        if owners:
            owners[0].cancel()
            owners[0]._cleanup_done.wait(5)


def test_account_environment_shadows_parent_secrets_without_mutating_it():
    source = {
        "OPENAI_API_KEY": "api-secret",
        "ANTHROPIC_API_KEY": "anthropic-secret",
        "GEMINI_API_KEY": "google-secret",
        "UNRELATED_SETTING": "kept",
    }

    for provider, key in (
        ("codex_cli", "OPENAI_API_KEY"),
        ("claude_cli", "ANTHROPIC_API_KEY"),
        ("antigravity_cli", "GEMINI_API_KEY"),
    ):
        child = account_environment(provider, source)
        assert child[key] == ""
        assert child["UNRELATED_SETTING"] == "kept"
    assert source["OPENAI_API_KEY"] == "api-secret"
    assert source["ANTHROPIC_API_KEY"] == "anthropic-secret"
    assert source["GEMINI_API_KEY"] == "google-secret"


def test_codex_account_probe_uses_supported_native_read_only_app_server_args():
    args = codex_app_server_cli_args()
    startup_args = codex_app_server_cli_args(startup_config=True)

    assert args == [
        "app-server", "--strict-config",
        "-c", 'model_provider="openai"',
        "-c", 'openai_base_url=""',
        "-c", 'chatgpt_base_url="https://chatgpt.com/backend-api/"',
        "-c", 'sandbox_mode="read-only"',
        "-c", 'approval_policy="never"',
    ]
    assert startup_args == [
        "app-server", "--strict-config", "--print-startup-config",
        *args[2:],
    ]


def test_codex_route_validation_matches_v0164_protocol_schema_and_fails_closed():
    startup = {
        "appServerVersion": "0.164.0",
        "configRequirements": {
            "supportsIndependentSpeedModes": True,
            "requirements": {
                "modelProvider": None,
                "modelProviders": None,
                "chatgptBaseUrl": None,
                "allowedLoginMethods": ["chatgpt"],
            },
        },
    }
    validate_codex_startup_config(startup)
    validate_codex_startup_config({
        "appServerVersion": "0.164.0",
        "configRequirements": {
            "supportsIndependentSpeedModes": True,
            "requirements": None,
        },
    })
    validate_codex_live_config(
        {"config": {"model_provider": "openai"}, "origins": {}},
        {"requirements": {
            "modelProvider": None,
            "chatgptBaseUrl": None,
            "allowedLoginMethods": ["chatgpt"],
        }},
    )

    with pytest.raises(CodexCliUpdateRequired):
        validate_codex_startup_config({**startup, "appServerVersion": "0.163.9"})
    malformed_envelopes = (
        startup["configRequirements"]["requirements"],
        {"supportsIndependentSpeedModes": True},
    )
    for envelope in malformed_envelopes:
        with pytest.raises(AccountRouteError):
            validate_codex_startup_config({**startup, "configRequirements": envelope})
    with pytest.raises(AccountRouteError):
        validate_codex_live_config(
            {"config": {"modelProvider": "openai"}},
            {"requirements": {
                "modelProvider": None,
                "chatgptBaseUrl": None,
                "allowedLoginMethods": ["chatgpt"],
            }},
        )
    with pytest.raises(AccountRouteError):
        validate_codex_live_config(
            {"config": {"model_provider": "openai"}},
            {"requirements": {
                "modelProvider": "third-party",
                "chatgptBaseUrl": None,
                "allowedLoginMethods": ["chatgpt"],
            }},
        )
    with pytest.raises(AccountRouteError):
        validate_codex_live_config(
            {"config": {"model_provider": "openai"}},
            {"requirements": {
                "modelProvider": None,
                "chatgptBaseUrl": None,
                "allowedLoginMethods": ["api"],
            }},
        )


def test_codex_unrecognized_ordinary_argument_is_not_reported_as_update_required():
    failure = _classify("unexpected argument '--ignore-user-config' found")

    assert failure.state == "unsupported"
    assert failure.message_key == "cli_setup_unsupported"


def test_claude_api_helper_settings_block_verify_before_generation(tmp_path, monkeypatch):
    home = tmp_path / "home"
    work = tmp_path / "work"
    work.mkdir()
    settings = home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"apiKeyHelper": "credential-helper"}), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.chdir(work)
    paid_call = mock.Mock()
    monkeypatch.setattr(claude_cli, "find_cli", lambda _name: "claude")
    monkeypatch.setattr(claude_cli.subprocess, "run", paid_call)

    with pytest.raises(ConfigError, match="API helper"):
        claude_cli._call_cli("system", "private evidence", "claude-model")

    paid_call.assert_not_called()


def test_claude_verify_request_uses_api_key_shadowed_account_environment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-reach-cli")
    monkeypatch.chdir(work)
    captured = {}

    def paid_call(_argv, **kwargs):
        captured.update(kwargs)
        return mock.Mock(returncode=0, stdout='{"result":"ok"}', stderr="")

    monkeypatch.setattr(claude_cli, "find_cli", lambda _name: "claude")
    monkeypatch.setattr(claude_cli, "claude_auth_status", lambda *_args: (
        {"loggedIn": True, "authMethod": "claude.ai"}, 0,
    ))
    monkeypatch.setattr(claude_cli.subprocess, "run", paid_call)

    assert claude_cli._call_cli("system", "evidence", "claude-model") == "ok"
    assert captured["env"]["ANTHROPIC_API_KEY"] == ""
    assert os.environ["ANTHROPIC_API_KEY"] == "must-not-reach-cli"


@pytest.mark.parametrize("timeout", [False, True], ids=["success", "timeout"])
@pytest.mark.parametrize(
    "user_data_root_is_project", [True, False], ids=["source-mode", "external-data-root"],
)
def test_claude_verify_uses_private_headless_workspace_and_cleans_it_up(
    tmp_path, monkeypatch, timeout, user_data_root_is_project,
):
    home = tmp_path / "home"
    project = tmp_path / "project"
    user_data = project if user_data_root_is_project else tmp_path / "user-data"
    project_settings = project / ".claude" / "settings.local.json"
    project_settings.parent.mkdir(parents=True)
    project_settings.write_text(json.dumps({
        "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "headroom-hook"}]}]},
    }), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-reach-cli")
    monkeypatch.chdir(project)
    monkeypatch.setattr(claude_cli, "private_work_root", lambda: user_data)
    monkeypatch.setattr(claude_cli, "find_cli", lambda _name: "claude")

    account_route_cwds = []
    real_require_account_route = claude_cli.require_claude_account_route

    def require_account_route(cwd, env):
        account_route_cwds.append(Path(cwd))
        return real_require_account_route(cwd, env)

    monkeypatch.setattr(claude_cli, "require_claude_account_route", require_account_route)
    auth_status_cwds = []

    def auth_status(_argv, _env, cwd):
        auth_status_cwds.append(Path(cwd))
        return {"loggedIn": True, "authMethod": "claude.ai"}, 0

    monkeypatch.setattr(claude_cli, "claude_auth_status", auth_status)
    captured = {}

    def fake_run(argv, **kwargs):
        captured.update(argv=argv, **kwargs)
        if kwargs.get("cwd") and os.name != "nt":
            captured["workspace_mode"] = stat.S_IMODE(Path(kwargs["cwd"]).stat().st_mode)
        if timeout:
            raise claude_cli.subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return mock.Mock(returncode=0, stdout='{"result":"ok"}', stderr="")

    monkeypatch.setattr(claude_cli.subprocess, "run", fake_run)

    if timeout:
        with pytest.raises(BackendTimeoutError):
            claude_cli._call_cli("selected system prompt", "selected evidence", "selected-model")
    else:
        assert claude_cli._call_cli("selected system prompt", "selected evidence", "selected-model") == "ok"

    argv = captured["argv"]
    missing_contract = []
    if "-p" not in argv:
        missing_contract.append("headless mode")
    for flag in (
        "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
        "--mcp-config", "--permission-prompts",
    ):
        if flag not in argv:
            missing_contract.append(flag)
    if captured.get("cwd") is None:
        missing_contract.append("explicit private cwd")
    assert not missing_contract, f"Claude verify invocation is missing setup contract: {missing_contract}"

    workspace = Path(captured["cwd"])
    assert workspace.parent == user_data / ".cli-setup"
    assert not workspace.exists()
    assert list(workspace.parent.iterdir()) == []
    if os.name != "nt":
        assert captured["workspace_mode"] == 0o700
        assert stat.S_IMODE(workspace.parent.stat().st_mode) == 0o700
    assert account_route_cwds == [workspace]
    assert auth_status_cwds == [workspace]
    assert Path.cwd() == project
    assert "--model" in argv
    assert argv[argv.index("--model") + 1] == "selected-model"
    assert "--append-system-prompt" in argv
    assert argv[argv.index("--append-system-prompt") + 1] == "selected system prompt"
    assert "--tools" in argv and argv[argv.index("--tools") + 1] == ""
    assert "--mcp-config" in argv
    assert argv[argv.index("--mcp-config") + 1] == '{"mcpServers":{}}'
    assert "--permission-prompts" in argv
    assert argv[argv.index("--permission-prompts") + 1] == "none"
    assert captured["input"] == "selected evidence"
    assert captured["env"]["ANTHROPIC_API_KEY"] == ""


def test_claude_verify_reports_explicit_sign_out_before_nonzero_status_fallback(monkeypatch):
    monkeypatch.setattr(claude_cli, "find_cli", lambda _name: "claude")
    monkeypatch.setattr(claude_cli, "require_claude_account_route", lambda *_args: None)
    monkeypatch.setattr(claude_cli, "cli_argv", lambda argv, _environment: argv)
    monkeypatch.setattr(
        claude_cli, "claude_auth_status", lambda *_args: ({"loggedIn": False}, 1),
    )
    paid_call = mock.Mock()
    monkeypatch.setattr(claude_cli.subprocess, "run", paid_call)

    with pytest.raises(AuthError, match="not signed in"):
        claude_cli._call_cli("system", "private evidence", "claude-model")

    paid_call.assert_not_called()


def test_claude_account_settings_allow_native_profile_without_api_overrides(tmp_path):
    home = tmp_path / "home"
    work = tmp_path / "work"
    work.mkdir()
    env = {
        "HOME": str(home), "USERPROFILE": str(home),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
    }

    require_claude_account_route(work, env)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows managed settings path")
def test_claude_machine_managed_hooks_block_verify_before_generation(tmp_path):
    home = tmp_path / "home"
    work = tmp_path / "work"
    program_files = tmp_path / "Program Files"
    work.mkdir()
    managed = program_files / "ClaudeCode" / "managed-settings.json"
    managed.parent.mkdir(parents=True)
    managed.write_text(json.dumps({"hooks": {"SessionStart": [{"type": "command"}]}}), encoding="utf-8")
    environ = {
        "HOME": str(home), "USERPROFILE": str(home),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "ProgramFiles": str(program_files),
    }

    with pytest.raises(AccountRouteError):
        require_claude_account_route(work, environ)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows managed settings path")
@pytest.mark.parametrize(
    "managed_settings",
    [
        {"apiKeyHelper": "credential-helper"},
        {"env": {"ANTHROPIC_BASE_URL": "https://gateway.example.invalid"}},
    ],
    ids=("api-key-helper", "base-url-environment"),
)
def test_claude_machine_managed_account_route_blocks_cli_setup(tmp_path, managed_settings):
    home = tmp_path / "home"
    work = tmp_path / "work"
    program_files = tmp_path / "Program Files"
    work.mkdir()
    managed = program_files / "ClaudeCode" / "managed-settings.json"
    managed.parent.mkdir(parents=True)
    managed.write_text(json.dumps(managed_settings), encoding="utf-8")
    environ = {
        "HOME": str(home), "USERPROFILE": str(home),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "ProgramFiles": str(program_files),
    }

    with pytest.raises(AccountRouteError):
        require_claude_account_route(work, environ)


def test_codex_device_code_is_parsed_from_ansi_colored_multiline_prompt():
    class Runtime:
        code_submitted = False

        def __init__(self):
            self.events = []

        def begin_auth_challenge(self):
            return "a" * 32

        def request_code_input(self, _challenge_id=None):
            raise AssertionError("Codex device code is displayed for browser entry")

        def emit(self, state, **fields):
            self.events.append({"state": state, **fields})

    runtime = Runtime()
    status = {}
    history = _login_text(
        runtime,
        "codex_cli",
        "2. Enter this one-time code (expires in 15 minutes)\n  \x1b[34m",
        "",
        status,
    )
    _login_text(runtime, "codex_cli", "A1BC-2xyz\x1b[0m\n", history, status)

    code_events = [event for event in runtime.events if event.get("code_mode") == "display"]
    assert code_events == [{
        "state": "auth", "code": "A1BC-2xyz", "code_mode": "display",
        "auth_url": None, "challenge_id": "a" * 32,
    }]


@pytest.mark.parametrize(
    ("system", "machine", "supported"),
    [
        ("Windows", "AMD64", True),
        ("Windows", "ARM64", True),
        ("Darwin", "x86_64", True),
        ("Linux", "aarch64", True),
        ("Linux", "i686", False),
        ("FreeBSD", "x86_64", False),
    ],
)
def test_installer_platform_preflight(system, machine, supported):
    result = install.installer_for("codex_cli", system, machine)
    assert (result is not None) is supported


@pytest.mark.parametrize(
    ("provider", "system", "machine", "expected_url", "expected_hosts", "expected_extension"),
    [
        ("codex_cli", "Windows", "AMD64", "https://chatgpt.com/codex/install.ps1",
         ("chatgpt.com", "releases.openai.com"), "ps1"),
        ("codex_cli", "Darwin", "arm64", "https://chatgpt.com/codex/install.sh",
         ("chatgpt.com", "releases.openai.com"), "sh"),
        ("codex_cli", "Linux", "aarch64", "https://chatgpt.com/codex/install.sh",
         ("chatgpt.com", "releases.openai.com"), "sh"),
        ("claude_cli", "Windows", "AMD64", "https://claude.ai/install.ps1",
         ("claude.ai", "downloads.claude.ai"), "ps1"),
        ("claude_cli", "Darwin", "arm64", "https://claude.ai/install.sh",
         ("claude.ai", "downloads.claude.ai"), "sh"),
        ("claude_cli", "Linux", "aarch64", "https://claude.ai/install.sh",
         ("claude.ai", "downloads.claude.ai"), "sh"),
        ("antigravity_cli", "Windows", "AMD64",
         "https://antigravity.google/cli/install.ps1", ("antigravity.google",), "ps1"),
        ("antigravity_cli", "Darwin", "arm64",
         "https://antigravity.google/cli/install.sh", ("antigravity.google",), "sh"),
        ("antigravity_cli", "Linux", "aarch64",
         "https://antigravity.google/cli/install.sh", ("antigravity.google",), "sh"),
    ],
)
def test_installer_dispatch_uses_official_platform_script(
    provider, system, machine, expected_url, expected_hosts, expected_extension,
):
    assert install.installer_for(provider, system, machine) == install.Installer(
        expected_url, expected_hosts, expected_extension,
    )


def test_failed_missing_cli_install_keeps_install_retry_state(monkeypatch, tmp_path):
    source = install.Installer(
        "https://antigravity.google/cli/install.ps1", ("antigravity.google",), "ps1",
    )
    monkeypatch.setattr(service, "installer_for", lambda _provider: source)
    monkeypatch.setattr(_providers, "_path", lambda *_args: None)
    def fail_download(*_args, **_kwargs):
        raise ConnectionError("offline")

    monkeypatch.setattr(service, "download_installer", fail_download)

    session = create_session("antigravity_cli", None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })
    result = session.perform("install")

    assert result["state"] == "network_error"
    assert result["installed"] is False
    assert result["authenticated"] is False
    assert result["message_key"] == "cli_setup_download_failed"


def test_successful_install_automatically_runs_login_when_inspection_requires_it(
    monkeypatch, tmp_path,
):
    source = install.Installer(
        "https://chatgpt.com/codex/install.ps1",
        ("chatgpt.com", "releases.openai.com"), "ps1",
    )
    installed = {"value": False}
    login_calls = []
    monkeypatch.setattr(service, "installer_for", lambda _provider: source)
    monkeypatch.setattr(_providers, "_path", lambda *_args: "codex" if installed["value"] else None)
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    monkeypatch.setattr(service, "download_installer", lambda *_args, **_kwargs: (b"script", "digest"))

    def execute(*_args, **_kwargs):
        installed["value"] = True
        return 0

    def inspect(_runtime):
        raise ProviderFailure("login_required", "cli_setup_login_required")

    def login(_runtime):
        login_calls.append("login")
        return {"state": "authenticated", "installed": True, "authenticated": True}

    monkeypatch.setattr(service, "execute_installer", execute)
    monkeypatch.setattr(_providers, "inspect", inspect)
    monkeypatch.setattr(_login, "login", login)
    session = create_session("codex_cli", None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })

    result = session.perform("install")

    assert result["state"] == "authenticated", result.get("message_key")
    assert result["installed"] is True
    assert result["authenticated"] is True
    assert login_calls == ["login"]


def test_explicit_update_runs_official_command_then_inspects_without_a_model(
    monkeypatch, tmp_path,
):
    trace = tmp_path / "update-args.json"
    child = tmp_path / "fake_cli_update.py"
    child.write_text(
        "import json, os, sys\n"
        "with open(sys.argv[1], 'w', encoding='utf-8') as f:\n"
        "    json.dump(sys.argv[2:], f)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(_providers, "_path", lambda *_args: "official-cli")
    monkeypatch.setattr(
        _providers, "_argv",
        lambda _path, _provider, args, _env: [sys.executable, str(child), str(trace), *args],
    )
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    monkeypatch.setattr(_providers, "inspect", lambda _runtime: {
        "state": "authenticated", "installed": True, "authenticated": True,
    })
    session = create_session("codex_cli", None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })

    result = session.perform("update")

    assert result["state"] == "authenticated", result.get("message_key")
    assert result["installed"] is True
    assert json.loads(trace.read_text(encoding="utf-8")) == ["update"]
    assert result["update_completed"] is True  # the command exited 0


def test_a_failing_update_command_never_carries_the_completion_proof(monkeypatch, tmp_path):
    monkeypatch.setattr(_providers, "_path", lambda *_args: "official-cli")
    monkeypatch.setattr(
        _providers, "_argv",
        lambda *_args: [sys.executable, "-c", "import sys; sys.exit(2)"],
    )
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    monkeypatch.setattr(_providers, "inspect", lambda _runtime: {
        "state": "authenticated", "installed": True, "authenticated": True,
    })
    session = create_session("codex_cli", None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })
    result = session.perform("update")
    assert result["state"] != "authenticated" and "update_completed" not in result


@pytest.mark.parametrize(("provider", "answer", "state"), [
    ("codex_cli", ProviderFailure("login_required", "cli_setup_login_required"), "login_required"),
    ("claude_cli", ProviderFailure("login_required", "cli_setup_login_required"), "login_required"),
    ("antigravity_cli", {"state": "account_unverified", "installed": True,
                         "authenticated": False, "models": []}, "account_unverified"),
])
def test_an_update_never_starts_a_sign_in(monkeypatch, tmp_path, provider, answer, state):
    monkeypatch.setattr(_providers, "_path", lambda *_args: "official-cli")
    monkeypatch.setattr(
        _providers, "_argv", lambda *_args: [sys.executable, "-c", "pass"],
    )
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")

    def inspect(_runtime):
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)

    monkeypatch.setattr(_providers, "inspect", inspect)
    monkeypatch.setattr(
        service._login, "login", lambda _runtime: pytest.fail("the update opened a sign-in"),
    )
    session = create_session(provider, None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })

    result = session.perform("update")

    assert result["state"] == state and result["installed"] is True
    assert result["authenticated"] is False
    assert result["update_completed"] is True


def test_a_slow_account_check_does_not_undo_a_completed_update(monkeypatch, tmp_path):
    monkeypatch.setattr(_providers, "_path", lambda *_args: "official-cli")
    monkeypatch.setattr(
        _providers, "_argv", lambda *_args: [sys.executable, "-c", "pass"],
    )
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")

    def slow(_runtime):
        raise service.ProcessTimeout("too slow")

    monkeypatch.setattr(_providers, "inspect", slow)
    session = create_session("codex_cli", None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })

    result = session.perform("update")

    assert (result["state"], result["message_key"]) == ("network_error", "cli_setup_timeout")
    assert result["installed"] is True and result["update_completed"] is True


def test_update_keeps_update_required_when_reinspection_still_fails_capability(
    monkeypatch, tmp_path,
):
    monkeypatch.setattr(_providers, "_path", lambda *_args: "official-cli")
    monkeypatch.setattr(
        _providers, "_argv", lambda *_args: [sys.executable, "-c", "pass"],
    )
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")

    def still_outdated(_runtime):
        raise ProviderFailure("update_required", "cli_setup_update_cli")

    monkeypatch.setattr(_providers, "inspect", still_outdated)
    session = create_session("codex_cli", None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })

    result = session.perform("update")

    assert result["state"] == "update_required"
    assert result["installed"] is True
    assert result["authenticated"] is False


@pytest.mark.parametrize("missing_bytes", [0, 5], ids=["complete", "truncated"])
def test_installer_download_requires_complete_declared_length(monkeypatch, request, missing_bytes):
    source = install.Installer(
        "https://antigravity.google/cli/install.ps1", ("antigravity.google",), "ps1",
    )
    script = b"Write-Output 'install'\n"
    headers = (
        "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n"
        f"Content-Length: {len(script) + missing_bytes}\r\n\r\n"
    )
    raw_stream = io.BytesIO(headers.encode("ascii") + script)
    # The download guard duplicates the response socket, so it needs a real descriptor.
    real, peer = socket_module.socketpair()
    request.addfinalizer(real.close)
    request.addfinalizer(peer.close)
    socket = mock.Mock(
        makefile=lambda _mode: io.BufferedReader(raw_stream), fileno=real.fileno,
        family=real.family, type=real.type, proto=real.proto,
    )
    raw_stream._sock = socket
    response = HTTPResponse(socket)
    response.url = source.url
    response.begin()
    monkeypatch.setattr(install, "build_opener", lambda *_: mock.Mock(open=lambda *_a, **_k: response))

    if missing_bytes:
        with pytest.raises(ConnectionError):
            install.download_installer(source)
    else:
        assert install.download_installer(source) == (
            script, hashlib.sha256(script).hexdigest(),
        )


def test_installer_download_uses_strict_default_context_with_certifi_roots(monkeypatch):
    import ssl
    from urllib.error import URLError
    from urllib.request import HTTPSHandler

    source = install.Installer("https://claude.ai/install.ps1", ("claude.ai", "downloads.claude.ai"), "ps1")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    create_context = mock.Mock(return_value=context)
    captured = {}

    def build_opener(*handlers):
        captured["handlers"] = handlers
        return mock.Mock(open=mock.Mock(side_effect=URLError("stop after opener setup")))

    monkeypatch.setattr(install.ssl, "create_default_context", create_context)
    monkeypatch.setattr(install, "build_opener", build_opener)

    with pytest.raises(ConnectionError):
        install.download_installer(source)

    create_context.assert_called_once_with()
    assert context.get_ca_certs(binary_form=True)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    https = [h for h in captured["handlers"] if isinstance(h, HTTPSHandler)]
    assert len(https) == 1 and https[0]._context is context
    assert any(isinstance(h, install._SameHostRedirect) for h in captured["handlers"])


def test_installer_download_reads_available_chunks_with_a_global_deadline(monkeypatch):
    import socket as real_socket

    source = install.Installer(
        "https://chatgpt.com/codex/install.sh",
        ("chatgpt.com", "releases.openai.com"),
        "sh",
    )

    class FakeClock:
        """The only clock install.py sees: it moves only when the fake server sleeps."""

        def __init__(self):
            self.now = 0.0

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    clock = FakeClock()

    class FakeSocket(real_socket.socket):
        """A real, unconnected socket (the guard shuts sockets down by base-class call)."""

        def __init__(self):
            super().__init__()
            self.timeouts = []

        def settimeout(self, value):
            self.timeouts.append(value)

    class FakeResponse:
        chunked = False

        def __init__(self):
            self.geturl = lambda: source.url
            self.headers = Message()
            self.headers["Content-Type"] = "text/plain"
            self.headers["Content-Length"] = "18"
            self.fp = mock.Mock()
            self.fp.raw = mock.Mock()
            self.fp.raw._sock = FakeSocket()
            self.parts = [b"#!/bin/sh\n", b"echo", b" ok\n", b""]
            self.read_calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read1(self, _size):
            self.read_calls += 1
            # Each chunk takes 0.04 s to arrive, but never longer than the
            # timeout the reader gave the socket.
            clock.sleep(min(0.04, self.fp.raw._sock.timeouts[-1]))
            return self.parts.pop(0)

        def read(self, _size):
            raise AssertionError("the bounded response reader should use read1")

        def isclosed(self):
            return not self.parts

    response = FakeResponse()
    monkeypatch.setattr(install, "build_opener", lambda *_handlers: mock.Mock(open=lambda *_a, **_k: response))
    monkeypatch.setattr(install, "time", clock)

    try:
        with pytest.raises(ConnectionError):
            install.download_installer(source, timeout=0.07)
    finally:
        response.fp.raw._sock.close()

    # Two chunks arrive before the deadline, then the download stops: no
    # per-read stall, and each read is bounded by the time left (0.05 s floor).
    assert response.read_calls == 2
    assert response.fp.raw._sock.timeouts == pytest.approx([0.07, 0.05])
    assert clock.now == pytest.approx(0.08)
    assert clock.now < 0.5
