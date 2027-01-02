# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""CLI setup children must not inherit Callimachus-managed settings or secrets."""
from __future__ import annotations

import hashlib
import json
import os
import types

import pytest

from core.app import runtime_paths
from core.app.providers.cli_setup import (
    _environment, _login, _providers, create_session, install, service,
)

_SECRETS = {
    "ANTHROPIC_API_KEY": "sk-" + "ant-fake",
    "GEMINI_API_KEY": "gem-fake",
    "SEMANTIC_SCHOLAR_API_KEY": "s2-fake",
    "CITATION_VERIFIER_MAILTO": "someone@example.org",
    "MY_SERVICE_API_TOKEN": "tok-fake",
}
_KEPT = {
    "LANG": "en_US.UTF-8",
    "HTTPS_PROXY": "http://user:pw@proxy.example:8080",
    "FOO_BAR": "unrelated",
}
_WINDOWS_PINNED = (
    "SystemRoot", "windir", "ComSpec", "PATHEXT", "APPDATA", "LOCALAPPDATA",
    "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
    "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS", "PSModulePath",
    "SystemDrive",
)


def _set_environment(monkeypatch) -> dict[str, str]:
    for name, value in {**_SECRETS, **_KEPT}.items():
        monkeypatch.setenv(name, value)
    overlay = {"DEEPSEEK_API_KEY": "ds-fake", "ELSEVIER_API_KEY": "els-fake",
               "CALLIMACHUS_PROFILE": "p", "OVERLAY_OK": "yes"}
    overlay.update(_SECRETS)
    return overlay


def test_session_environment_drops_managed_settings_and_secrets(monkeypatch):
    overlay = _set_environment(monkeypatch)
    template_only = sorted(
        name for name in _environment.managed_setting_names()
        if not name.startswith("CITATION_VERIFIER_")
        and not _environment.is_secret_setting(name)
    )
    assert template_only
    monkeypatch.setenv(template_only[0], "managed-value")
    overlay[template_only[1 % len(template_only)]] = "managed-overlay"

    session = create_session("codex_cli", None, environ=overlay)

    visible = session.environ
    lowered = {key.casefold() for key in visible}
    for name in (*_SECRETS, "DEEPSEEK_API_KEY", "ELSEVIER_API_KEY",
                 "CALLIMACHUS_PROFILE", *template_only[:2]):
        assert name.casefold() not in lowered, name
    assert not any(v in set(visible.values()) for v in
                   (*_SECRETS.values(), "ds-fake", "els-fake", "managed-value"))
    assert visible["LANG"] == "en_US.UTF-8"
    assert visible["HTTPS_PROXY"] == _KEPT["HTTPS_PROXY"]
    assert visible["OVERLAY_OK"] == "yes"


def test_install_child_gets_only_the_allowlist(monkeypatch, tmp_path):
    overlay = _set_environment(monkeypatch)
    overlay.update({"HOME": str(tmp_path), "USERPROFILE": str(tmp_path)})
    source = install.Installer("https://chatgpt.com/codex/install.ps1",
                               ("chatgpt.com",), "ps1")
    captured = {}

    def execute(*_args, environ, **_kwargs):
        captured.update(environ)
        return 0

    monkeypatch.setattr(service, "installer_for", lambda _provider: source)
    monkeypatch.setattr(_providers, "_path", lambda *_args: None)
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    monkeypatch.setattr(service, "download_installer", lambda *_a, **_k: (b"x", "d"))
    monkeypatch.setattr(service, "execute_installer", execute)
    monkeypatch.setattr(_providers, "inspect", lambda _r: {"state": "authenticated"})
    session = create_session("codex_cli", None, environ=overlay)

    session.perform("install")

    assert captured, "installer was not started"
    names = {key.casefold() for key in captured}
    assert "path" in names and "home" in names
    assert captured["HTTPS_PROXY"] == _KEPT["HTTPS_PROXY"]
    assert captured["LANG"] == "en_US.UTF-8"
    for name in (*_SECRETS, "DEEPSEEK_API_KEY", "ELSEVIER_API_KEY", "FOO_BAR",
                 "OVERLAY_OK", "CALLIMACHUS_PROFILE"):
        assert name.casefold() not in names, name
    assert not any(key.casefold().startswith("citation_verifier_") for key in captured)


def test_installer_environment_allowlist_posix_names_and_prefixes():
    env = {
        "PATH": "p", "HOME": "h", "LC_ALL": "C", "XDG_CONFIG_HOME": "x",
        "http_proxy": "u", "NO_PROXY": "n", "SSL_CERT_FILE": "c",
        "CODEX_HOME": "ch", "CLAUDE_CONFIG_DIR": "cc", "TZ": "UTC",
        "GITHUB_TOKEN": "t", "FOO_BAR": "f", "SystemRoot": "s",
    }
    kept = _environment.installer_environment(env, windows=False)
    assert kept == {k: v for k, v in env.items()
                    if k not in {"GITHUB_TOKEN", "FOO_BAR", "SystemRoot"}}


def test_installer_environment_windows_list_is_pinned():
    assert _environment.WINDOWS_REQUIRED_NAMES == frozenset(_WINDOWS_PINNED)
    env = {name: name.lower() for name in _WINDOWS_PINNED}
    env.update({"ANTHROPIC_API_KEY": "k", "FOO_BAR": "f", "PATH": "p"})
    kept = _environment.installer_environment(env, windows=True)
    assert set(kept) == {*_WINDOWS_PINNED, "PATH"}
    extras = {name: "e" for name in _environment.WINDOWS_EXTRA_NAMES}
    assert _environment.installer_environment(extras, windows=True) == extras
    assert _environment.installer_environment(env, windows=False) == {"PATH": "p"}


@pytest.mark.skipif(os.name != "nt", reason="Windows environment names are case-insensitive")
def test_windows_matching_is_case_insensitive_and_keeps_spelling():
    env = {"Path": "p", "SYSTEMROOT": "s", "programfiles(x86)": "pf", "psmodulepath": "m",
           "anthropic_api_key": "k", "citation_verifier_mailto": "m", "Foo": "f"}
    kept = _environment.installer_environment(env)
    assert kept == {"Path": "p", "SYSTEMROOT": "s", "programfiles(x86)": "pf",
                    "psmodulepath": "m"}
    scrubbed = _environment.scrub_managed_settings(env, ["FOO"])
    assert set(scrubbed) == {"Path", "SYSTEMROOT", "programfiles(x86)", "psmodulepath"}


def test_unreadable_template_fails_closed_without_starting_a_child(monkeypatch, tmp_path):
    _set_environment(monkeypatch)
    monkeypatch.setattr(_environment, "settings_template_file",
                        lambda *_a, **_k: tmp_path / "missing-template")
    started = []

    def forbidden(*_args, **_kwargs):
        started.append(True)
        raise AssertionError("a child must not start")

    monkeypatch.setattr(service, "OwnedProcess", forbidden)
    monkeypatch.setattr(service, "execute_installer", forbidden)
    monkeypatch.setattr(service, "download_installer", forbidden)
    monkeypatch.setattr(_providers, "inspect", forbidden)
    monkeypatch.setattr(_login, "login", forbidden)
    monkeypatch.setattr(_providers, "verify", forbidden)
    session = create_session("codex_cli", "gpt-x", environ={"ANTHROPIC_API_KEY": "k"})

    assert session.environ == {}
    for action in ("inspect", "install", "update", "login", "verify"):
        result = session.perform(action)
        assert result["state"] == "error"
        assert result["message_key"] == "cli_setup_error"
    assert started == []


_CODEX_RPC_RESULTS = {
    "initialize": {},
    "config/read": {"config": {"model_provider": "openai"}},
    "configRequirements/read": {"requirements": None},
    "account/read": {"account": {"type": "chatgpt"}},
    "model/list": {"data": []},
}


class _FakeChild:
    """Minimal fake OwnedProcess: no real child, EOF on both streams, exit code 0.

    Just enough output is scripted for a flow to reach its later children: the
    Claude status JSON, the Codex startup snapshot, and a Codex app-server that
    answers each JSON-RPC request. Everything else is empty output.
    """

    def __init__(self, argv) -> None:
        self.argv = list(argv)
        text = " ".join(self.argv)
        self._rpc = "app-server" in self.argv and "--print-startup-config" not in self.argv
        stdout = b""
        if "--print-startup-config" in self.argv:
            stdout = b'{"appServerVersion":"0.164.0","configRequirements":{"requirements":null}}'
        elif self.argv[-2:] == ["auth", "status"] or text.endswith("auth status"):
            stdout = b'{"loggedIn":true,"authMethod":"claude.ai"}'
        self.process = types.SimpleNamespace(stdin=object() if self._rpc else None)
        self._chunks: list[tuple[str, bytes]] = [("stdout", stdout)] if stdout else []
        self._hold_eof = self._rpc
        self._eof: set[str] = set()
        self.finished = False

    @property
    def eof_streams(self):
        return frozenset(self._eof)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def read_chunk(self, _timeout=None):
        if self._chunks:
            return self._chunks.pop(0)
        if self._hold_eof:
            return None
        for name in ("stdout", "stderr"):
            if name not in self._eof:
                self._eof.add(name)
                return name, b""
        return None

    def drain(self, sink=None, *, exit_grace, idle=None):
        while self._eof != {"stdout", "stderr"}:
            item = self.read_chunk(0)
            if item is not None and item[1] and sink is not None:
                sink(*item)

    def write(self, data, *, close=False):
        if self._rpc:
            for raw in data.splitlines():
                request = json.loads(raw)
                if "id" in request:
                    result = _CODEX_RPC_RESULTS.get(request.get("method"), {})
                    reply = {"id": request["id"], "result": result}
                    self._chunks.append(("stdout", json.dumps(reply).encode() + b"\n"))

    def close_stdin(self):
        self._hold_eof = False

    def cancel(self):
        return None

    def wait(self):
        self.finished = True
        return 0


# Children each flow records with the scripted fakes (a lower count means a flow
# stopped before its later children, which would go unchecked).
_MIN_CHILDREN = {
    ("codex_cli", "inspect"): 2, ("codex_cli", "update"): 3, ("codex_cli", "login"): 3,
    ("codex_cli", "verify"): 3,
    ("claude_cli", "inspect"): 2, ("claude_cli", "update"): 3, ("claude_cli", "login"): 2,
    ("claude_cli", "verify"): 2,
    ("antigravity_cli", "inspect"): 1, ("antigravity_cli", "update"): 2,
    ("antigravity_cli", "login"): 1, ("antigravity_cli", "verify"): 1,
}


@pytest.mark.parametrize("provider", ["codex_cli", "claude_cli", "antigravity_cli"])
@pytest.mark.parametrize("action", ["inspect", "update", "login", "verify"])
def test_cli_children_do_not_regain_process_secrets(monkeypatch, tmp_path, provider, action):
    # Secrets live in os.environ (the desktop loads the vault there); the CLI
    # environment helpers must not merge them back into the child's env.
    # Every child is recorded (none raises), so multi-step flows are checked
    # on all of their children, not just the first.
    overlay = _set_environment(monkeypatch)
    executable = str(tmp_path / ("cli.exe" if os.name == "nt" else "cli"))
    envs = []

    def spawn(argv, *, env, **_kwargs):
        envs.append(dict(env))
        return _FakeChild(argv)

    monkeypatch.setattr(_providers, "find_cli", lambda *_a, **_k: executable)
    monkeypatch.setattr(service, "OwnedProcess", spawn)
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    session = create_session(provider, "model-x", environ=overlay)

    session.perform(action)

    assert envs, f"{action} started no child"
    # Multi-step flows must record every child, not stop at the first.
    assert len(envs) >= _MIN_CHILDREN[(provider, action)], (provider, action, len(envs))
    for env in envs:
        # A provider's own key names may be present but blanked on purpose.
        present = {key.casefold(): value for key, value in env.items() if value}
        for name in (*_SECRETS, "DEEPSEEK_API_KEY", "ELSEVIER_API_KEY", "CALLIMACHUS_PROFILE"):
            assert name.casefold() not in present, name
        assert not {*_SECRETS.values(), "ds-fake", "els-fake"} & set(env.values())


def _stub_spawn(monkeypatch):
    spawned = []

    def spawn(argv, *, env, **_kwargs):
        spawned.append(dict(env))
        raise service.ProcessError("no child in tests")

    monkeypatch.setattr(service, "OwnedProcess", spawn)
    return spawned


def test_process_refuses_any_scrubbed_name_with_a_value_and_builds_nothing(monkeypatch, tmp_path):
    template_only = sorted(
        name for name in _environment.managed_setting_names()
        if not name.startswith("CITATION_VERIFIER_")
        and not _environment.is_secret_setting(name)
    )
    monkeypatch.setattr(runtime_paths, "_LOADED_ENV_VALUES", {"PLAIN_LOADED_NAME": "v"})
    spawned = _stub_spawn(monkeypatch)
    session = create_session("codex_cli", None)
    base = {"PATH": str(tmp_path), "ANTHROPIC_API_KEY": ""}  # blanked keys are allowed

    leaks = [
        {"ANTHROPIC_API_KEY": "sk-leak"}, {"MY_SERVICE_API_TOKEN": "t"},
        {"CITATION_VERIFIER_MAILTO": "m"}, {"CALLIMACHUS_PROFILE": "p"},
        {template_only[0]: "managed"},
    ]
    for leak in leaks:
        with pytest.raises(service.ProcessError):
            with session.process(["cli"], env={**base, **leak}, cwd=tmp_path, timeout=1.0):
                pytest.fail("a child must not start")
    assert spawned == []

    # The session snapshot also covers names loaded before it was created.
    with pytest.raises(service.ProcessError):
        with session.process(["cli"], env={**base, "PLAIN_LOADED_NAME": "x"},
                             cwd=tmp_path, timeout=1.0):
            pytest.fail("a child must not start")
    assert spawned == []

    with pytest.raises(service.ProcessError, match="no child in tests"):
        with session.process(["cli"], env=base, cwd=tmp_path, timeout=1.0):
            pytest.fail("the stub never yields")
    assert spawned == [base]


def test_install_refuses_a_leaky_installer_environment(monkeypatch, tmp_path):
    source = install.Installer("https://chatgpt.com/codex/install.ps1",
                               ("chatgpt.com",), "ps1")
    started = []
    monkeypatch.setattr(service, "installer_for", lambda _provider: source)
    monkeypatch.setattr(_providers, "_path", lambda *_args: None)
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    monkeypatch.setattr(service, "download_installer", lambda *_a, **_k: (b"x", "d"))
    monkeypatch.setattr(service, "execute_installer",
                        lambda *_a, **_k: started.append(True) or 0)
    # A future allowlist change that let a managed name through must still fail.
    monkeypatch.setattr(_environment, "installer_environment",
                        lambda env: {**env, "ANTHROPIC_API_KEY": "sk-leak"})
    session = create_session("codex_cli", None)

    result = session.perform("install")

    assert started == []
    assert result["state"] == "error"
    assert result["message_key"] == "cli_setup_process_error"


def test_dotenv_loaded_names_never_reach_session_or_children(monkeypatch, tmp_path):
    loaded = {
        "HF_TOKEN": "hf-fake", "GITHUB_TOKEN": "gh-fake",
        "AWS_SECRET_ACCESS_KEY": "aws-fake", "PLAIN_LOADED_SETTING": "plain-fake",
    }
    env_file = tmp_path / ".env"
    env_file.write_text("".join(f"{k}={v}\n" for k, v in loaded.items()), encoding="utf-8")
    for name in loaded:  # recorded so monkeypatch restores the real environment
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)
    monkeypatch.setattr(runtime_paths, "_LOADED_ENV_VALUES", {})
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: False)
    monkeypatch.setenv("MY_OWN_SHELL_VARIABLE", "from-the-shell")
    runtime_paths.load_environment_file(env_file)
    assert runtime_paths.loaded_environment_names() == frozenset(loaded)
    assert "MY_OWN_SHELL_VARIABLE" not in runtime_paths.loaded_environment_names()
    assert all(os.environ[name] == value for name, value in loaded.items())

    spawned = _stub_spawn(monkeypatch)
    executable = str(tmp_path / ("cli.exe" if os.name == "nt" else "cli"))
    monkeypatch.setattr(_providers, "find_cli", lambda *_a, **_k: executable)
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    # The desktop overlay re-reads the dotenv, so the names come back through it.
    session = create_session("codex_cli", "model-x", environ={**loaded, "OVERLAY_OK": "yes"})

    visible = session.environ
    for name in loaded:
        assert name not in visible, name
    assert not set(loaded.values()) & set(visible.values())
    assert visible["MY_OWN_SHELL_VARIABLE"] == "from-the-shell"
    assert visible["OVERLAY_OK"] == "yes"

    for action in ("inspect", "update", "login", "verify"):
        session.perform(action)
    assert spawned, "no child was started"
    for env in spawned:
        assert env["MY_OWN_SHELL_VARIABLE"] == "from-the-shell"
        assert not set(loaded.values()) & set(env.values())
        assert not {name for name in loaded if env.get(name)}


def test_loaded_environment_names_follow_clear_and_refresh(monkeypatch):
    monkeypatch.setattr(runtime_paths, "_LOADED_ENV_VALUES", {"A_NAME": "1"})
    monkeypatch.setenv("A_NAME", "1")
    assert runtime_paths.loaded_environment_names() == frozenset({"A_NAME"})
    runtime_paths.clear_loaded_environment(["A_NAME"])
    assert runtime_paths.loaded_environment_names() == frozenset()


def test_provider_argv_never_reads_the_process_environment(monkeypatch):
    seen = {}

    def fake_cli_argv(argv, environ=None, *, inherit=True):
        seen.update(argv=argv, environ=environ, inherit=inherit)
        return list(argv)

    monkeypatch.setattr(_providers, "cli_argv", fake_cli_argv)
    env = {"PATH": "p"}

    assert _providers._argv("cli", "codex_cli", ["login"], env) == ["cli", "login"]
    assert seen == {"argv": ["cli", "login"], "environ": env, "inherit": False}


@pytest.mark.parametrize("code, expected_state", [(0, "authenticated"), (3, "error")])
def test_install_result_carries_the_executed_installer_digest(
    monkeypatch, tmp_path, code, expected_state,
):
    script = b"Write-Output 'installer script'"
    digest = hashlib.sha256(script).hexdigest()
    source = install.Installer("https://chatgpt.com/codex/install.ps1",
                               ("chatgpt.com",), "ps1")
    monkeypatch.setattr(service, "installer_for", lambda _provider: source)
    monkeypatch.setattr(_providers, "_path", lambda *_args: None)
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    monkeypatch.setattr(service, "download_installer", lambda *_a, **_k: (script, digest))
    monkeypatch.setattr(service, "execute_installer", lambda *_a, **_k: code)
    monkeypatch.setattr(_providers, "inspect", lambda _r: {"state": "authenticated"})
    events = []
    session = create_session("codex_cli", None)

    result = session.perform("install", events.append)

    assert result["state"] == expected_state
    assert result["installer_sha256"] == digest
    assert session.snapshot["result"]["installer_sha256"] == digest
    assert events[-1]["installer_sha256"] == digest


def test_install_result_has_no_digest_when_no_script_was_executed(monkeypatch, tmp_path):
    source = install.Installer("https://chatgpt.com/codex/install.ps1",
                               ("chatgpt.com",), "ps1")
    monkeypatch.setattr(service, "installer_for", lambda _provider: source)
    monkeypatch.setattr(service, "private_work_root", lambda: tmp_path / "user-data")
    monkeypatch.setattr(service, "download_installer", lambda *_a, **_k: (b"x", "0" * 64))
    monkeypatch.setattr(_providers, "inspect", lambda _r: {"state": "authenticated"})

    def refuse(*_a, **_k):
        raise ValueError("installer rejected before it ran")

    monkeypatch.setattr(service, "execute_installer", refuse)
    monkeypatch.setattr(_providers, "_path", lambda *_args: None)
    session = create_session("codex_cli", None)

    assert "installer_sha256" not in session.perform("install")

    monkeypatch.setattr(_providers, "_path", lambda *_args: "/existing/codex")
    assert "installer_sha256" not in session.perform("install")
