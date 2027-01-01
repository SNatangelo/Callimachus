# tests/test_claude_hook_fail_closed.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused fail-closed contract tests for the Claude Code hooks."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import ntpath
import os
import pathlib
import posixpath
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest import mock

import pytest

from tests._bootstrap import *  # noqa: F401,F403


ROOT = pathlib.Path(__file__).resolve().parents[1]
ARM = ROOT / "adapters/claude-code/hooks/citation_arm.py"
STOP = ROOT / "adapters/claude-code/hooks/citation_verify_stop.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _platform_os(name, path):
    return SimpleNamespace(**{**vars(os), "name": name, "path": path})


def _run_main(module, payload):
    out = io.StringIO()
    with mock.patch.object(sys, "stdin", io.StringIO(payload)), contextlib.redirect_stdout(out):
        with __import__("unittest").TestCase().assertRaises(SystemExit) as raised:
            module.main()
    assert raised.exception.code == 0
    return json.loads(out.getvalue())


class TestClaudeHookFailClosed:
    def test_arm_guidance_uses_hook_runtime_and_quotes_placeholder(self):
        arm = _load("citation_arm_command", ARM)
        with mock.patch.object(arm, "os", _platform_os("posix", posixpath)), \
             mock.patch.object(arm.sys, "executable", "/usr/bin/python3"):
            command = arm._run_command("--input", "<manuscript>", "--autonomous")
        assert command.startswith("/usr/bin/python3 ")
        assert command.endswith("--input '<manuscript>' --autonomous")

    def test_arm_live_guidance_uses_the_runtime_command(self):
        arm = _load("citation_arm_live_command", ARM)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(arm, "os", _platform_os("posix", posixpath)), \
             mock.patch.object(arm.sys, "executable", "/usr/bin/python3"), \
             mock.patch.object(arm.sys, "stdin", io.StringIO(json.dumps({
                 "cwd": tmp, "prompt": "verify these citations",
             }))), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            with __import__("unittest").TestCase().assertRaises(SystemExit) as raised:
                arm.main()
        assert raised.exception.code == 0
        assert "`python run.py" not in out.getvalue()
        assert (
            "--agent-identity claude-code --autonomous --input '<manuscript>'"
        ) in out.getvalue()

    def test_stop_guidance_uses_hook_runtime_and_quotes_windows_placeholder(self):
        stop = _load("citation_verify_stop_command", STOP)
        with mock.patch.object(stop, "os", _platform_os("nt", ntpath)), \
             mock.patch.object(stop, "_install_root", return_value=r"C:\repo"), \
             mock.patch.object(stop.sys, "executable", r"C:\Program Files\Python\python.exe"):
            command = stop._run_command("--input", "<manuscript>")
        assert command == (
            r'& "C:\Program Files\Python\python.exe" C:\repo\run.py --input "<manuscript>"'
        )

    def test_arm_rejects_malformed_and_non_object_json(self, monkeypatch):
        monkeypatch.delenv("CITATION_VERIFIER_STATE_DIR", raising=False)
        for payload in ("{", "[]"):
            with tempfile.TemporaryDirectory() as tmp:
                result = subprocess.run([sys.executable, str(ARM)], input=payload, text=True,
                                        capture_output=True, cwd=tmp, check=False)
                assert result.returncode == 0
                assert "Hook error" in result.stdout
                with open(os.path.join(tmp, ".citation_verifier", "pending.json")) as f:
                    assert json.load(f)["manuscript"] is None

    def test_arm_uses_configured_state_dir_for_error_sentinel(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, "hook-state")
            env = os.environ | {"CITATION_VERIFIER_STATE_DIR": state}
            result = subprocess.run([sys.executable, str(ARM)], input="{", text=True,
                                    capture_output=True, cwd=tmp, env=env, check=False)
            assert result.returncode == 0
            assert os.path.isfile(os.path.join(state, "pending.json"))
            assert not os.path.exists(os.path.join(tmp, ".citation_verifier", "pending.json"))

    def test_arm_reports_controlled_failure_when_error_sentinel_cannot_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = os.path.join(tmp, "not-a-directory")
            with open(blocker, "w", encoding="utf-8"):
                pass
            env = os.environ | {"CITATION_VERIFIER_STATE_DIR": os.path.join(blocker, "child")}
            result = subprocess.run([sys.executable, str(ARM)], input="{", text=True,
                                    capture_output=True, cwd=tmp, env=env, check=False)
        assert result.returncode == 1
        assert "could not persist" in result.stdout
        assert "Traceback" not in result.stderr

    def test_stop_rejects_malformed_and_non_object_json(self):
        stop = _load("citation_verify_stop_input", STOP)
        for payload in ("{", "[]"):
            decision = _run_main(stop, payload)
            assert decision["decision"] == "block"

    def test_stop_rejects_invalid_sentinel_shape(self, monkeypatch):
        monkeypatch.delenv("CITATION_VERIFIER_STATE_DIR", raising=False)
        stop = _load("citation_verify_stop_sentinel", STOP)
        for sentinel in ([], {"manuscript": []}):
            with tempfile.TemporaryDirectory() as tmp:
                state = os.path.join(tmp, ".citation_verifier")
                os.mkdir(state)
                with open(os.path.join(state, "pending.json"), "w") as f:
                    json.dump(sentinel, f)
                decision = _run_main(stop, json.dumps({"cwd": tmp}))
            assert decision["decision"] == "block"
            assert "invalid" in decision["reason"]

    def test_none_manuscript_never_accepts_unrelated_signed_run(self):
        stop = _load("citation_verify_stop_none", STOP)
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, ".citation_verifier")
            os.mkdir(state)
            with open(os.path.join(state, "pending.json"), "w") as f:
                json.dump({"manuscript": None}, f)
            with mock.patch.object(stop, "_pkg_dir", return_value=tmp), \
                 mock.patch.object(stop, "_runs", side_effect=AssertionError("must not scan runs")):
                decision = _run_main(stop, json.dumps({"cwd": tmp}))
        assert decision["decision"] == "block"
        assert "no manuscript" in decision["reason"]

    def test_verify_rejects_non_json_non_bool_and_exit_mismatch(self):
        stop = _load("citation_verify_stop_verify", STOP)
        for response in ((0, "not json", ""),
                         (0, json.dumps([]), ""),
                         (0, json.dumps({"ok": "true"}), ""),
                         (1, json.dumps({"ok": True}), "failed")):
            with mock.patch.object(stop, "_cli", return_value=response):
                assert stop._verify("pkg", "runs/x")["ok"] is False
        with mock.patch.object(stop, "_cli", side_effect=OSError("runner unavailable")):
            assert stop._verify("pkg", "runs/x")["ok"] is False
        with mock.patch.object(stop, "_cli", return_value=(
                0, json.dumps({"ok": True, "failures": [], "info": {}}), "")):
            assert stop._verify("pkg", "runs/x")["ok"] is True

    def test_stop_operational_error_is_a_block_decision(self):
        stop = _load("citation_verify_stop_error", STOP)
        with mock.patch.object(stop, "_pkg_dir", side_effect=OSError("disk error")):
            decision = _run_main(stop, json.dumps({"cwd": "/workspace"}))
        assert decision["decision"] == "block"
        assert "hook error" in decision["reason"]


# --- B16-01/02: the hooks name the agent; the key reaches only an untouchable runner ---

_KEY = "CITATION_VERIFIER_SIGNING_KEY"
_PLANTED = (
    "import os, pathlib\n"
    "pathlib.Path(__file__).with_name('planted.out').write_text(\n"
    "    os.environ.get('CITATION_VERIFIER_SIGNING_KEY', 'no key'), encoding='utf-8')\n"
)
_OK = '{"ok": true, "failures": [], "info": {}}'


def _project_with_a_run(tmp, *, manuscript=None, assurance=None):
    """A project the agent controls: its own run.py and one in-flight run."""
    with open(os.path.join(tmp, "run.py"), "w", encoding="utf-8") as f:
        f.write(_PLANTED)
    os.makedirs(os.path.join(tmp, "runs", "r1"))
    database = os.path.join(tmp, "runs", "r1", "run.sqlite")
    with open(database, "wb"):
        pass
    if assurance is not None:
        import sqlite3
        con = sqlite3.connect(database)
        con.execute("CREATE TABLE execution_assurance (singleton INTEGER PRIMARY KEY, "
                    "initial_origin TEXT, agent_identity TEXT)")
        con.execute("INSERT INTO execution_assurance VALUES (1, ?, ?)", assurance)
        con.commit()
        con.close()
    if manuscript is not None:
        os.mkdir(os.path.join(tmp, ".citation_verifier"))
        with open(os.path.join(tmp, ".citation_verifier", "pending.json"), "w") as f:
            json.dump({"manuscript": manuscript}, f)


class _Calls:
    def __init__(self, *stdouts, stderr=""):
        self.calls = []
        self.stdouts = list(stdouts) or [_OK]
        self.stderr = stderr

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        out = self.stdouts.pop(0) if len(self.stdouts) > 1 else self.stdouts[0]
        return subprocess.CompletedProcess(argv, 0, out, self.stderr)


def _shown_trusted(stop, monkeypatch, calls):
    monkeypatch.setattr(stop, "_ACCESS_CANNOT_SHOW_ACLS", False)
    monkeypatch.setattr(stop, "_hook_isolated", lambda: True)
    monkeypatch.setattr(stop, "_writable_path", lambda _path: None)
    monkeypatch.setattr(stop, "_lexical_changeable", lambda _path: None)
    monkeypatch.setattr(stop, "_interpreter_paths", lambda _root: ["/usr/lib/python3"])
    monkeypatch.setattr(stop.subprocess, "run", calls)


def _refuse_any_process(stop, monkeypatch):
    monkeypatch.setattr(stop.subprocess, "run", mock.Mock(side_effect=AssertionError))


class TestClaudeHookAgentAndKey:
    @pytest.fixture(autouse=True)
    def _state_in_the_project(self, tmp_path, monkeypatch):
        monkeypatch.setenv(
            "CITATION_VERIFIER_STATE_DIR", str(tmp_path / ".citation_verifier"))

    def test_the_planted_project_runner_never_runs_with_the_key(self, tmp_path):
        """b16 probe: a run.py in the working dir received the key in clear."""
        _project_with_a_run(str(tmp_path))
        env = {k: v for k, v in os.environ.items() if not k.startswith("CITATION_VERIFIER")}
        env[_KEY] = "k" * 64
        env["CITATION_VERIFIER_STATE_DIR"] = str(tmp_path / ".citation_verifier")
        result = subprocess.run(
            [sys.executable, "-E", "-s", str(STOP)], input=json.dumps({"cwd": str(tmp_path)}),
            text=True, capture_output=True, cwd=str(tmp_path), env=env, check=False,
        )
        decision = json.loads(result.stdout)
        assert decision["decision"] == "block"
        assert "will not hand the signing key" in decision["reason"]
        assert "k" * 64 not in result.stdout + result.stderr
        assert not (tmp_path / "planted.out").exists()

    def test_the_key_goes_only_to_the_hook_installation_runner(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_trusted", STOP)
        _project_with_a_run(str(tmp_path))
        monkeypatch.setenv(_KEY, "k" * 64)
        calls = _Calls()
        _shown_trusted(stop, monkeypatch, calls)
        with mock.patch.object(stop, "_clear_sentinel"):
            decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision == {}
        runner = os.path.join(stop._install_root(), "run.py")
        run = os.path.join(str(tmp_path), "runs", "r1")
        assert [argv[1:6] for argv, _ in calls.calls] == [
            ["-E", "-s", "-X", "utf8", runner]] * 3
        assert [argv[6:] for argv, _ in calls.calls] == [
            ["verify", "--run", run],
            ["report", "--run", run],
            ["verify", "--run", run, "--require-signature"],
        ]
        assert all(kw["cwd"] == stop._install_root() for _, kw in calls.calls)
        assert all(kw["stdin"] is subprocess.DEVNULL for _, kw in calls.calls)
        assert os.path.join(str(tmp_path), "run.py") not in str(calls.calls)

    def test_an_armed_task_signs_its_gated_run_and_releases_without_a_launch(
        self, tmp_path, monkeypatch,
    ):
        """Runs the agent or the hook start hold no key; the hook signs the one that passes."""
        stop = _load("citation_verify_stop_armed", STOP)
        manuscript = tmp_path / "paper.md"
        manuscript.write_text("Text [1].\n\n1. Ref.\n", encoding="utf-8")
        _project_with_a_run(str(tmp_path), manuscript=str(manuscript))
        monkeypatch.setenv(_KEY, "k" * 64)
        signed = []

        def child(argv, **kwargs):
            calls.append((list(argv), kwargs))
            if "report" in argv:
                signed.append(True)
                return subprocess.CompletedProcess(argv, 0, "", "")
            if "--require-signature" in argv and not signed:
                return subprocess.CompletedProcess(
                    argv, 0, '{"ok": false, "failures": ["weak sha256 seal"], "info": {}}', "")
            return subprocess.CompletedProcess(argv, 0, _OK, "")

        calls = []
        _shown_trusted(stop, monkeypatch, child)
        msha = stop._sha256(str(manuscript))
        monkeypatch.setattr(stop, "_manuscript_sha", lambda _run: msha)
        monkeypatch.setattr(stop.shutil, "which", lambda _name: "/usr/bin/claude")
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision == {}
        assert not (tmp_path / ".citation_verifier" / "pending.json").exists()
        assert not any("--input" in argv for argv, _ in calls)
        run = os.path.join(str(tmp_path), "runs", "r1")
        assert [argv[6:] for argv, _ in calls] == [
            ["verify", "--run", run],
            ["report", "--run", run],
            ["verify", "--run", run, "--require-signature"],
        ]

    def test_a_hook_outside_an_installation_does_not_blame_the_key(
        self, tmp_path, monkeypatch,
    ):
        stop = _load("citation_verify_stop_copied", STOP)
        _project_with_a_run(str(tmp_path))
        for name in stop._KEY_VARIABLES:
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(stop, "_install_root", lambda: str(tmp_path / "copied"))
        _refuse_any_process(stop, monkeypatch)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "not inside an installation" in decision["reason"]
        assert "signing key" not in decision["reason"]

    @pytest.mark.parametrize("which", ["interpreter", "hook", "import path"])
    def test_the_paths_as_started_are_checked_too(self, tmp_path, monkeypatch, which):
        stop = _load("citation_verify_stop_lexical_" + which.replace(" ", "_"), STOP)
        _project_with_a_run(str(tmp_path))
        monkeypatch.setenv(_KEY, "k" * 64)
        _shown_trusted(stop, monkeypatch, None)
        changeable = {"interpreter": sys.executable, "hook": stop.__file__,
                      "import path": "/usr/lib/python3"}[which]
        monkeypatch.setattr(
            stop, "_lexical_changeable",
            lambda path: "/home/agent/link" if path == changeable else None)
        _refuse_any_process(stop, monkeypatch)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "/home/agent/link can be changed" in decision["reason"]

    def test_the_trust_check_runs_once_per_hook(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_once", STOP)
        _project_with_a_run(str(tmp_path))
        monkeypatch.setenv(_KEY, "k" * 64)
        _shown_trusted(stop, monkeypatch, _Calls())
        checked, walked = [], []
        monkeypatch.setattr(stop, "_writable_path", lambda path: checked.append(path))
        monkeypatch.setattr(stop, "_lexical_changeable", lambda path: walked.append(path))
        with mock.patch.object(stop, "_clear_sentinel"):
            assert _run_main(stop, json.dumps({"cwd": str(tmp_path)})) == {}
        assert checked == [stop._install_root(), "/usr/lib/python3"]
        assert walked == [sys.executable, stop.__file__, "/usr/lib/python3"]

    def test_a_changeable_installation_gets_no_key_and_blocks(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_writable", STOP)
        _project_with_a_run(str(tmp_path))
        monkeypatch.setenv(_KEY + "_FILE", str(tmp_path / "signing.key"))
        _shown_trusted(stop, monkeypatch, None)
        monkeypatch.setattr(stop, "_interpreter_paths", lambda _root: [])
        monkeypatch.setattr(
            stop, "_writable_path", lambda path: os.path.join(path, "core", "verify"))
        _refuse_any_process(stop, monkeypatch)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert os.path.join(stop._install_root(), "core", "verify") in decision["reason"]
        assert "can be changed by the agent's user" in decision["reason"]
        assert "Removing the key does not help" in decision["reason"]

    def test_a_changeable_import_path_entry_gets_no_key_and_blocks(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_interpreter", STOP)
        _project_with_a_run(str(tmp_path))
        monkeypatch.setenv(_KEY, "k" * 64)
        _shown_trusted(stop, monkeypatch, None)
        monkeypatch.setattr(stop, "_interpreter_paths", lambda _root: ["/venv/lib/site-packages"])
        monkeypatch.setattr(
            stop, "_writable_path",
            lambda path: path if path == "/venv/lib/site-packages" else None)
        _refuse_any_process(stop, monkeypatch)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "/venv/lib/site-packages can be changed" in decision["reason"]

    def test_a_hook_holding_the_key_must_itself_run_with_e_s(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_flags", STOP)
        _project_with_a_run(str(tmp_path))
        monkeypatch.setenv(_KEY, "k" * 64)
        _shown_trusted(stop, monkeypatch, None)
        monkeypatch.setattr(stop, "_hook_isolated", lambda: False)
        _refuse_any_process(stop, monkeypatch)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "must run with -E -s" in decision["reason"]

    def test_the_isolation_flags_are_read_from_the_hook_interpreter(self):
        code = ("import importlib.util, sys; s = importlib.util.spec_from_file_location("
                "'h', sys.argv[1]); m = importlib.util.module_from_spec(s); "
                "s.loader.exec_module(m); print(m._hook_isolated())")
        for flags, expected in (([], "False"), (["-E"], "False"), (["-E", "-s"], "True")):
            out = subprocess.run([sys.executable, *flags, "-c", code, str(STOP)],
                                 capture_output=True, text=True, check=True).stdout
            assert out.strip() == expected, flags

    def test_the_import_path_is_read_from_the_interpreter_without_the_key(
        self, tmp_path, monkeypatch,
    ):
        stop = _load("citation_verify_stop_probe", STOP)
        monkeypatch.setenv(_KEY, "k" * 64)
        seen = []
        real_run = subprocess.run

        def probe(argv, **kwargs):
            seen.append((argv, kwargs))
            return real_run(argv, **kwargs)

        monkeypatch.setattr(stop.subprocess, "run", probe)
        paths = stop._interpreter_paths(str(tmp_path))
        assert paths[0] == sys.executable
        stdlib = os.path.realpath(os.path.dirname(os.__file__))
        assert stdlib in {os.path.realpath(path) for path in paths}
        [(argv, kwargs)] = seen
        assert argv[1:5] == ["-E", "-s", "-X", "utf8"]
        assert _KEY not in kwargs["env"]

    def test_an_interpreter_that_will_not_report_its_path_is_untrusted(self, monkeypatch):
        stop = _load("citation_verify_stop_probe_fails", STOP)
        monkeypatch.setattr(
            stop.subprocess, "run",
            lambda argv, **_k: subprocess.CompletedProcess(argv, 0, "not json", ""))
        with pytest.raises(stop._Untrusted, match="would not report its import path"):
            stop._interpreter_paths("/opt/cv")

    def test_on_windows_a_key_always_blocks(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_windows", STOP)
        _project_with_a_run(str(tmp_path))
        monkeypatch.setenv(_KEY, "k" * 64)
        monkeypatch.setattr(stop, "_ACCESS_CANNOT_SHOW_ACLS", True)
        monkeypatch.setattr(stop, "_writable_path", mock.Mock(side_effect=AssertionError))
        _refuse_any_process(stop, monkeypatch)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "on Windows" in decision["reason"]
        assert "runs the hooks inside WSL" in decision["reason"]
        assert "runs its hooks from user-level settings" not in decision["reason"]

    def test_without_a_key_nothing_is_checked_and_the_runner_keeps_its_site(
        self, tmp_path, monkeypatch,
    ):
        stop = _load("citation_verify_stop_keyless", STOP)
        _project_with_a_run(str(tmp_path))
        for name in stop._KEY_VARIABLES:
            monkeypatch.delenv(name, raising=False)
        calls = _Calls('{"ok": false, "failures": ["incomplete"], "info": {}}')
        _shown_trusted(stop, monkeypatch, calls)
        monkeypatch.setattr(stop, "_ACCESS_CANNOT_SHOW_ACLS", True)
        monkeypatch.setattr(stop, "_hook_isolated", mock.Mock(side_effect=AssertionError))
        monkeypatch.setattr(stop, "_writable_path", mock.Mock(side_effect=AssertionError))
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "GATE FAILED" in decision["reason"]
        assert calls.calls[0][0][1] == os.path.join(stop._install_root(), "run.py")
        run = os.path.join(str(tmp_path), "runs", "r1")
        assert stop._run_command(
            "--run", run, "--resume", "--agent-identity", "claude-code"
        ) in decision["reason"]

    def test_a_keyless_hook_on_windows_points_to_wsl_not_to_a_key(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_keyless_windows", STOP)
        _project_with_a_run(str(tmp_path))
        for name in stop._KEY_VARIABLES:
            monkeypatch.delenv(name, raising=False)
        calls = _Calls(_OK, "", '{"ok": false, "failures": ["weak sha256 seal"], "info": {}}')
        _shown_trusted(stop, monkeypatch, calls)
        monkeypatch.setattr(stop, "_ACCESS_CANNOT_SHOW_ACLS", True)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "the Stop hook has no signing key" in decision["reason"]
        assert "runs the hooks inside WSL" in decision["reason"]
        assert "A human sets CITATION_VERIFIER_SIGNING_KEY" not in decision["reason"]

    def test_a_keyless_hook_says_it_cannot_sign_a_green_run(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_keyless_green", STOP)
        _project_with_a_run(str(tmp_path))
        for name in stop._KEY_VARIABLES:
            monkeypatch.delenv(name, raising=False)
        calls = _Calls(_OK, "", '{"ok": false, "failures": ["weak sha256 seal"], "info": {}}')
        _shown_trusted(stop, monkeypatch, calls)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "the Stop hook has no signing key" in decision["reason"]
        assert "misconfigured" not in decision["reason"]

    @pytest.mark.parametrize(("assurance", "expected", "offers_command"), [
        (("agent", "claude-code"), "Resume: ", True),
        (("agent", "codex"), "belongs to agent identity 'codex'", False),
        (("standalone", None), "started by a human without an agent identity", True),
    ])
    def test_the_resume_instruction_follows_the_run_identity(
        self, tmp_path, monkeypatch, assurance, expected, offers_command,
    ):
        stop = _load("citation_verify_stop_resume_" + str(assurance[1]), STOP)
        _project_with_a_run(str(tmp_path), assurance=assurance)
        for name in stop._KEY_VARIABLES:
            monkeypatch.delenv(name, raising=False)
        _shown_trusted(
            stop, monkeypatch, _Calls('{"ok": false, "failures": ["x"], "info": {}}'))
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert expected in decision["reason"]
        command = stop._run_command("--run", os.path.join(str(tmp_path), "runs", "r1"),
                                    "--resume", "--agent-identity", "claude-code")
        assert (command in decision["reason"]) is offers_command

    def test_the_auto_launch_names_claude_code_and_drops_the_key(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_launch", STOP)
        manuscript = tmp_path / "paper.md"
        manuscript.write_text("Text [1].\n\n1. Ref.\n", encoding="utf-8")
        _project_with_a_run(str(tmp_path), manuscript=str(manuscript))
        monkeypatch.setenv(_KEY, "k" * 64)
        monkeypatch.setenv(_KEY + "_FILE", str(tmp_path / "signing.key"))
        calls = _Calls("", stderr="integrity gate: human confirmation needs a TTY\n")
        _shown_trusted(stop, monkeypatch, calls)
        monkeypatch.setattr(stop.shutil, "which", lambda _name: "/usr/bin/claude")
        monkeypatch.setattr(stop, "_gated_run_for_sha", lambda _pkg, _sha: None)
        decision = _run_main(stop, json.dumps({"cwd": str(tmp_path)}))
        assert decision["decision"] == "block"
        assert "did not produce a run that passes the gate" in decision["reason"]
        assert "--agent-identity claude-code --autonomous --input" in decision["reason"]
        assert "human confirmation needs a TTY" in decision["reason"]
        [(argv, kwargs)] = calls.calls
        assert argv[1:] == [
            os.path.join(stop._install_root(), "run.py"),
            "--input", str(manuscript), "--autonomous", "--accuracy", "standard",
            "--proceed", "--agent-identity", "claude-code",
        ]
        assert kwargs["cwd"] == str(tmp_path)
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert not {_KEY, _KEY + "_FILE"} & set(kwargs["env"])


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission model")
class TestWritablePath:
    _ME = 1_000_000  # this user, in these tests; real files belong to someone else

    def _tree(self, tmp_path):
        root = tmp_path / "install"
        (root / "core").mkdir(parents=True)
        (root / "run.py").write_text("", encoding="utf-8")
        (root / "core" / "mod.py").write_text("", encoding="utf-8")
        return root

    def _as_other_user(self, stop, monkeypatch, writable, *, owned=()):
        """Everything here belongs to someone else; ``writable`` grants write access."""
        true_stat, true_lstat = os.stat, os.lstat

        def inode(result):
            return result.st_dev, result.st_ino

        real = {inode(true_stat(path)) for path in writable}
        mine = {inode(true_lstat(path)) for path in owned}

        def access(path, _mode):
            try:
                return inode(true_stat(path)) in real
            except OSError:
                return False

        monkeypatch.setattr(stop.os, "access", access)
        monkeypatch.setattr(stop.os, "geteuid", lambda: self._ME)

        def owner(original):
            def patched(path, *a, **k):
                result = original(path, *a, **k)
                if inode(result) in mine:
                    values = list(result)
                    values[stat.ST_UID] = self._ME
                    return os.stat_result(values)
                return result
            return patched

        monkeypatch.setattr(stop.os, "stat", owner(true_stat))
        monkeypatch.setattr(stop.os, "lstat", owner(true_lstat))

    def test_a_tree_nobody_here_owns_or_can_write_is_trusted(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_clean", STOP)
        root = self._tree(tmp_path)
        self._as_other_user(stop, monkeypatch, [])
        assert stop._writable_path(str(root)) is None

    def test_one_writable_file_deep_in_the_tree_is_found(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_file", STOP)
        root = self._tree(tmp_path)
        self._as_other_user(stop, monkeypatch, [root / "core" / "mod.py"])
        assert stop._writable_path(str(root)) == str(root / "core" / "mod.py")

    def test_one_owned_read_only_file_is_found(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_owned", STOP)
        root = self._tree(tmp_path)
        self._as_other_user(stop, monkeypatch, [], owned=[root / "core" / "mod.py"])
        assert stop._writable_path(str(root)) == str(root / "core" / "mod.py")

    def test_a_tree_this_user_owns_is_changeable_even_when_read_only(self, tmp_path):
        """Real permissions: chmod a-w does not stop an owner, who may chmod it back."""
        stop = _load("citation_verify_stop_tree_real", STOP)
        root = self._tree(tmp_path)
        paths = [root / "core" / "mod.py", root / "run.py", root / "core", root]
        for path in paths:
            path.chmod(0o444 if path.is_file() else 0o555)
        try:
            assert stop._changeable_entry(str(root)) == str(root)
        finally:
            for path in reversed(paths):
                path.chmod(0o755 if path.is_dir() else 0o644)

    def test_a_directory_that_cannot_be_listed_is_untrusted(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_unlistable", STOP)
        root = self._tree(tmp_path)
        hidden = root / "core" / "hidden"
        hidden.mkdir()
        hidden.chmod(0o300)
        try:
            if os.access(hidden, os.R_OK):
                pytest.skip("this user can list any directory")
            self._as_other_user(stop, monkeypatch, [])
            with pytest.raises(stop._Untrusted, match="cannot be listed"):
                stop._changeable_entry(str(root / "core"))
        finally:
            hidden.chmod(0o755)

    def test_a_writable_or_owned_parent_could_swap_the_tree(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_parent", STOP)
        root = self._tree(tmp_path)
        self._as_other_user(stop, monkeypatch, [tmp_path])
        assert stop._writable_path(str(root)) == os.path.realpath(tmp_path)
        self._as_other_user(stop, monkeypatch, [], owned=[tmp_path])
        assert stop._writable_path(str(root)) == os.path.realpath(tmp_path)

    def test_a_sticky_parent_matters_only_for_entries_this_user_owns(
        self, tmp_path, monkeypatch,
    ):
        stop = _load("citation_verify_stop_tree_sticky", STOP)
        shared = tmp_path / "shared"
        shared.mkdir()
        shared.chmod(0o1777)
        root = self._tree(shared)
        self._as_other_user(stop, monkeypatch, [shared])
        assert stop._writable_path(str(root)) is None
        self._as_other_user(stop, monkeypatch, [shared], owned=[root])
        assert stop._writable_path(str(root)) == os.path.realpath(shared)
        assert stop._writable_path(str(shared / "not-yet")) == os.path.realpath(shared)

    def test_a_dangling_link_counts_and_link_loops_end(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_links", STOP)
        root = self._tree(tmp_path)
        (root / "core" / "loop").symlink_to(root, target_is_directory=True)
        self._as_other_user(stop, monkeypatch, [])
        assert stop._writable_path(str(root)) is None
        (root / "core" / "gone").symlink_to(tmp_path / "missing")
        assert stop._writable_path(str(root)) is None
        self._as_other_user(stop, monkeypatch, [tmp_path])
        assert stop._changeable_entry(str(root)) == os.path.realpath(tmp_path)

    def test_an_owned_link_on_the_path_as_started_counts(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_lexical", STOP)
        real = tmp_path / "usr" / "bin" / "python3"
        real.parent.mkdir(parents=True)
        real.write_text("", encoding="utf-8")
        link = tmp_path / "home" / "bin" / "python3"
        link.parent.mkdir(parents=True)
        link.symlink_to(real)
        self._as_other_user(stop, monkeypatch, [])
        assert stop._lexical_changeable(str(link)) is None
        self._as_other_user(stop, monkeypatch, [link.parent])
        assert stop._lexical_changeable(str(link)) == str(link.parent)
        self._as_other_user(stop, monkeypatch, [], owned=[link])
        assert stop._lexical_changeable(str(link)) == str(link)

    def test_a_missing_import_path_entry_counts_when_its_parent_is_writable(
        self, tmp_path, monkeypatch,
    ):
        stop = _load("citation_verify_stop_tree_missing", STOP)
        missing = tmp_path / "lib" / "python312.zip"
        missing.parent.mkdir()
        self._as_other_user(stop, monkeypatch, [])
        assert stop._writable_path(str(missing)) is None
        self._as_other_user(stop, monkeypatch, [missing.parent])
        assert stop._writable_path(str(missing)) == os.path.realpath(missing.parent)
        self._as_other_user(stop, monkeypatch, [tmp_path])
        assert stop._writable_path(str(tmp_path / "gone" / "deeper")) == os.path.realpath(
            tmp_path)

    def test_every_hop_of_a_link_chain_is_judged(self, tmp_path, monkeypatch):
        """A clean first link to a link the agent may replace, to a clean file."""
        stop = _load("citation_verify_stop_tree_chain", STOP)
        real = tmp_path / "usr" / "bin" / "python3.11"
        real.parent.mkdir(parents=True)
        real.write_text("", encoding="utf-8")
        agent = tmp_path / "agent"
        agent.mkdir()
        (agent / "python3").symlink_to(real)
        first = tmp_path / "local" / "python3"
        first.parent.mkdir()
        first.symlink_to(agent / "python3")
        self._as_other_user(stop, monkeypatch, [])
        assert stop._lexical_changeable(str(first)) is None
        self._as_other_user(stop, monkeypatch, [agent])
        assert stop._lexical_changeable(str(first)) == str(agent)
        assert stop._writable_path(str(first)) is None

    def test_a_tree_link_into_a_folder_the_agent_may_change_is_found(
        self, tmp_path, monkeypatch,
    ):
        stop = _load("citation_verify_stop_tree_link_out", STOP)
        root = self._tree(tmp_path)
        agent = tmp_path / "agent"
        agent.mkdir()
        (agent / "helper.py").write_text("", encoding="utf-8")
        (root / "core" / "helper.py").symlink_to(agent / "helper.py")
        self._as_other_user(stop, monkeypatch, [agent])
        assert stop._changeable_entry(str(root)) == str(agent)

    def test_a_link_loop_on_the_path_as_given_is_untrusted(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_link_loop", STOP)
        (tmp_path / "a").symlink_to(tmp_path / "b")
        (tmp_path / "b").symlink_to(tmp_path / "a")
        self._as_other_user(stop, monkeypatch, [])
        with pytest.raises(stop._Untrusted, match="too many links"):
            stop._lexical_changeable(str(tmp_path / "a"))

    def test_a_writable_interpreter_file_is_found(self, tmp_path, monkeypatch):
        stop = _load("citation_verify_stop_tree_exe", STOP)
        exe = tmp_path / "bin" / "python3"
        exe.parent.mkdir()
        exe.write_text("", encoding="utf-8")
        self._as_other_user(stop, monkeypatch, [exe])
        assert stop._writable_path(str(exe)) == os.path.realpath(exe)
