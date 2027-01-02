"""The Claude CLI must advertise --permission-prompts; otherwise it is refused."""
import subprocess
import sys
from unittest import mock

import pytest

from core.app.providers.cli_setup import _providers, create_session
from core.infra.cli_process import ProcessError
from core.infra import claude_cli_capabilities as capabilities
from core.verify.backends import claude_cli
from core.verify.backends.errors import ConfigError

_HELP_WITH = "Usage: claude\n  --permission-prompts <mode>  Permission prompt policy\n"
_HELP_WITHOUT = "Usage: claude\n  --permission-mode <mode>\n  --safe-mode\n"


def _fake_run(help_text=_HELP_WITH, *, error=None, version="2.1.173 (Claude Code)"):
    calls = []

    def run(argv, env, cwd):
        calls.append(argv)
        if error is not None:
            raise error
        return version if "--version" in argv else help_text

    run.calls = calls
    return run


def _install(monkeypatch, tmp_path, run):
    exe = tmp_path / "claude.exe"
    exe.write_bytes(b"MZ")
    # The probe cache is keyed by (path, mtime); a rewritten fake exe can keep
    # the same key on coarse-mtime filesystems, so isolate it per install.
    monkeypatch.setattr(capabilities, "_cache", {})
    monkeypatch.setattr(capabilities, "_run", run)
    monkeypatch.setattr(capabilities, "cli_argv", lambda argv, _env, **_kw: list(argv))
    return str(exe)


def test_supported_flag_passes_and_is_cached_per_path_and_mtime(monkeypatch, tmp_path):
    run = _fake_run()
    path = _install(monkeypatch, tmp_path, run)
    capabilities.require_permission_prompts_support(path, {})
    capabilities.require_permission_prompts_support(path, {})
    assert len(run.calls) == 1
    import os
    stat = os.stat(path)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))
    capabilities.require_permission_prompts_support(path, {})
    assert len(run.calls) == 2


def test_absent_flag_is_refused_with_actionable_message(monkeypatch, tmp_path):
    path = _install(monkeypatch, tmp_path, _fake_run(_HELP_WITHOUT))
    with pytest.raises(capabilities.ClaudeCliCapabilityError) as caught:
        capabilities.require_permission_prompts_support(path, {})
    assert caught.value.update_required is True
    message = str(caught.value)
    assert path in message and "2.1.173" in message
    assert "does not support --permission-prompts; update Claude Code." in message


@pytest.mark.parametrize("error", [
    subprocess.TimeoutExpired(["claude"], 10),
    OSError("probe exited non-zero"),
    FileNotFoundError("claude"),
])
def test_probe_failure_is_refused_and_not_cached(monkeypatch, tmp_path, error):
    path = _install(monkeypatch, tmp_path, _fake_run(error=error))
    for _ in range(2):
        with pytest.raises(capabilities.ClaudeCliCapabilityError) as caught:
            capabilities.require_permission_prompts_support(path, {})
        assert caught.value.update_required is False
        assert "could not be checked" in str(caught.value)
    assert not capabilities._cache


def test_probe_runs_help_with_bounded_timeout_and_nonzero_exit(monkeypatch):
    seen = {}

    def fake_subprocess_run(argv, **kwargs):
        seen.update(argv=argv, **kwargs)
        return mock.Mock(returncode=2, stdout=_HELP_WITH, stderr="")

    monkeypatch.setattr(capabilities, "_run", capabilities._run.real_run)  # the real probe runner
    monkeypatch.setattr(capabilities.subprocess, "run", fake_subprocess_run)
    with pytest.raises(OSError):
        capabilities._run(["claude", "--help"], {}, None)
    assert seen["timeout"] == capabilities._PROBE_TIMEOUT


def _call_backend(monkeypatch, tmp_path, run):
    path = _install(monkeypatch, tmp_path, run)
    monkeypatch.setattr(claude_cli, "find_cli", lambda _name: path)
    monkeypatch.setattr(claude_cli, "private_work_root", lambda: tmp_path / "data")
    monkeypatch.setattr(claude_cli, "cli_argv", lambda argv, _env: list(argv))
    monkeypatch.setattr(claude_cli, "require_claude_account_route", lambda *_a: None)
    monkeypatch.setattr(
        claude_cli, "claude_auth_status",
        lambda *_a: ({"loggedIn": True, "authMethod": "claude.ai"}, 0),
    )
    captured = {}

    def model_call(argv, **kwargs):
        captured["argv"] = argv
        return mock.Mock(returncode=0, stdout='{"result":"ok"}', stderr="")

    monkeypatch.setattr(claude_cli.subprocess, "run", model_call)
    return captured


def test_backend_passes_flag_when_supported(monkeypatch, tmp_path):
    captured = _call_backend(monkeypatch, tmp_path, _fake_run())
    assert claude_cli._call_cli("system", "evidence", "model") == "ok"
    argv = captured["argv"]
    assert argv[argv.index("--permission-prompts") + 1] == "none"


@pytest.mark.parametrize("run", [
    _fake_run(_HELP_WITHOUT),
    _fake_run(error=subprocess.TimeoutExpired(["claude"], 10)),
])
def test_backend_refuses_without_calling_the_model(monkeypatch, tmp_path, run):
    captured = _call_backend(monkeypatch, tmp_path, run)
    with pytest.raises(ConfigError) as caught:
        claude_cli._call_cli("system", "evidence", "model")
    assert caught.value.retryable is False
    assert "update Claude Code" in str(caught.value) or "could not be checked" in str(caught.value)
    assert "argv" not in captured


def test_setup_verify_maps_failures_to_gui_states(monkeypatch, tmp_path):
    runtime = mock.Mock(environ={})
    monkeypatch.setattr(_providers, "_cli_environment", lambda _p, e: dict(e))
    monkeypatch.setattr(_providers, "require_claude_account_route", lambda *_a: None)
    monkeypatch.setattr(_providers, "_claude_status", lambda *_a: {})
    for run, state, key in (
        (_fake_run(_HELP_WITHOUT), "update_required", "cli_setup_update_cli"),
        (_fake_run(error=OSError("x")), "error", "cli_setup_error"),
    ):
        path = _install(monkeypatch, tmp_path, run)
        with pytest.raises(_providers.ProviderFailure) as caught:
            _providers._verify_claude(runtime, path, tmp_path, "claude-model")
        assert (caught.value.state, caught.value.message_key) == (state, key)
        runtime.process.assert_not_called()


def test_setup_verify_passes_inherit_false_to_the_probe(monkeypatch, tmp_path):
    runtime = mock.Mock(environ={})
    monkeypatch.setattr(_providers, "_cli_environment", lambda _p, e: dict(e))
    monkeypatch.setattr(_providers, "require_claude_account_route", lambda *_a: None)
    monkeypatch.setattr(_providers, "_claude_status", lambda *_a: {})
    seen = []
    monkeypatch.setattr(
        _providers, "require_permission_prompts_support",
        lambda *a, **kw: seen.append(kw) or (_ for _ in ()).throw(OSError("stop here")),
    )

    with pytest.raises(OSError, match="stop here"):
        _providers._verify_claude(runtime, str(tmp_path / "claude"), tmp_path, "claude-model")

    assert seen == [{"inherit": False}]
    runtime.require_scrubbed_environment.assert_called_once()


def test_setup_verify_refuses_a_leaky_environment_before_any_probe(monkeypatch, tmp_path):
    session = create_session("claude_cli", "claude-model")
    leaky = {"PATH": str(tmp_path), "ANTHROPIC_API_KEY": "sk-leak"}
    monkeypatch.setattr(session, "_environ", {})
    monkeypatch.setattr(_providers, "_cli_environment", lambda _p, _e: dict(leaky))
    monkeypatch.setattr(_providers, "require_claude_account_route", lambda *_a: None)
    monkeypatch.setattr(_providers, "_claude_status", lambda *_a: {})

    def forbidden(*_args, **_kwargs):
        raise AssertionError("no subprocess may start with a leaky environment")

    monkeypatch.setattr(capabilities.subprocess, "run", forbidden)
    monkeypatch.setattr(session, "process", forbidden)

    with pytest.raises(ProcessError):
        _providers._verify_claude(session, str(tmp_path / "claude"), tmp_path, "claude-model")


def test_setup_verify_runs_the_probe_with_a_clean_environment(monkeypatch, tmp_path):
    session = create_session("claude_cli", "claude-model")
    monkeypatch.setattr(_providers, "_cli_environment", lambda _p, _e: {"ANTHROPIC_API_KEY": ""})
    monkeypatch.setattr(_providers, "require_claude_account_route", lambda *_a: None)
    monkeypatch.setattr(_providers, "_claude_status", lambda *_a: {})
    run = _fake_run(_HELP_WITHOUT)
    path = _install(monkeypatch, tmp_path, run)

    with pytest.raises(_providers.ProviderFailure) as caught:
        _providers._verify_claude(session, path, tmp_path, "claude-model")

    assert caught.value.state == "update_required"
    assert run.calls, "the probe did not run"


@pytest.mark.skipif(sys.platform != "win32", reason="npm .cmd launchers are Windows-only")
def test_probe_inherit_false_does_not_find_node_through_the_process_path(monkeypatch, tmp_path):
    npm, node_dir, home = tmp_path / "npm", tmp_path / "node", tmp_path / "home"
    package = npm / "node_modules" / "@openai" / "codex" / "bin"
    for directory in (package, node_dir, home):
        directory.mkdir(parents=True)
    (package / "codex.js").write_text("", encoding="utf-8")
    launcher = npm / "codex.cmd"
    launcher.write_text("", encoding="utf-8")
    (node_dir / "node.exe").write_bytes(b"MZ")
    monkeypatch.setenv("PATH", str(node_dir))  # reachable only via os.environ
    env = {
        "USERPROFILE": str(home), "APPDATA": str(home / "a"),
        "LOCALAPPDATA": str(home / "l"), "PROGRAMFILES": str(home / "pf"),
    }
    monkeypatch.setattr(capabilities, "_cache", {})
    run = _fake_run()
    monkeypatch.setattr(capabilities, "_run", run)

    with pytest.raises(capabilities.ClaudeCliCapabilityError) as caught:
        capabilities.require_permission_prompts_support(str(launcher), env, inherit=False)
    assert caught.value.update_required is False
    assert run.calls == []

    capabilities.require_permission_prompts_support(str(launcher), env)
    assert run.calls[0][0] == str(node_dir / "node.exe")
