# tests/test_guided_fetch_runtime_prompt.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

from core.app import guided_fetch
from core.app import run as app_run
from core.gui import launcher


class _TTY(io.StringIO):
    def isatty(self):
        return True


def _paused_state(tmp_path):
    return {"phase": "fetch", "fetch_paused": True, "run_dir": str(tmp_path)}


def test_guided_offer_prints_resume_guidance_without_tty(monkeypatch, tmp_path):
    asked = []
    stderr = io.StringIO()
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    stdout = io.StringIO()
    monkeypatch.setattr(app_run.sys, "stdout", stdout)
    monkeypatch.setattr(app_run.sys, "stderr", stderr)

    result = app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path),
        app_run.ACTION_REQUIRED,
        autonomous=False,
        ask=lambda prompt: asked.append(prompt) or "yes",
    )

    assert result is None
    assert asked == []
    assert stderr.getvalue() == ""
    assert "Guided Fetch needs an interactive terminal" in stdout.getvalue()
    assert app_run._guided_fetch_command(str(tmp_path)) in stdout.getvalue()


def test_guided_offer_preserves_agent_identity_in_non_tty_launch_command(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    stdout = io.StringIO()
    monkeypatch.setattr(app_run.sys, "stdout", stdout)

    result = app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path),
        app_run.ACTION_REQUIRED,
        autonomous=False,
        agent_identity="codex-agent",
    )

    assert result is None
    assert app_run._guided_fetch_command(
        str(tmp_path), agent_identity="codex-agent"
    ) in stdout.getvalue()


def test_explicit_guided_fetch_launches_without_tty_or_installing(monkeypatch, tmp_path):
    resume_calls = []

    class Controller:
        def __init__(self, run_dir, *, agent_identity=None):
            assert run_dir == str(tmp_path)
            assert agent_identity == "codex-agent"
            self.proceeded = False

        def stage_source(self, _ref_id, _payload):
            return None

        def discard_source(self, _ref_id):
            return False

        def withdraw_answer(self, _task_id, **_kwargs):
            return None

        def refresh_library_sources(self):
            return []

        def submit_identity_decision(self, *_args):
            return None

        identity_review_allowed = False

        def proceed(self, *, skip_remaining_confirmed=False):
            self.proceeded = True

    def launch(
        _run_dir, *, submit_source, proceed, prepare_proceed, discard_source, withdraw_answer,
        submit_identity_review, identity_review_allowed, refresh_library_sources,
    ):
        assert callable(submit_source)
        assert callable(prepare_proceed)
        assert callable(discard_source)
        assert callable(withdraw_answer)
        assert callable(submit_identity_review)
        assert identity_review_allowed is False
        prepare_proceed(skip_remaining_confirmed=False)
        proceed()
        return launcher.GuiLaunchResult(True)

    def resume_runner(argv, *, check):
        resume_calls.append((argv, check))
        return SimpleNamespace(returncode=8)

    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    monkeypatch.setattr(launcher, "missing_guided_dependencies", lambda: [])
    monkeypatch.setattr(launcher, "launch_guided_fetch", launch)
    monkeypatch.setattr(
        launcher,
        "install_guided_dependencies",
        lambda: (_ for _ in ()).throw(AssertionError("explicit launch must not install")),
    )
    monkeypatch.setattr(guided_fetch, "GuidedFetchController", Controller)

    result = app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path),
        app_run.ACTION_REQUIRED,
        autonomous=False,
        guided_fetch_requested=True,
        agent_identity="codex-agent",
        ask=lambda _prompt: (_ for _ in ()).throw(AssertionError("must not prompt")),
        resume_runner=resume_runner,
    )

    assert result == 8
    assert resume_calls == [
        ([
            app_run.sys.executable,
            str(app_run.Path(app_run.__file__).resolve().parents[2] / "run.py"),
            "--run",
            str(tmp_path),
            "--resume",
            "--agent-identity",
            "codex-agent",
        ], False)
    ]


def test_explicit_guided_fetch_missing_components_never_installs(monkeypatch, tmp_path):
    stderr = io.StringIO()
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    monkeypatch.setattr(app_run.sys, "stderr", stderr)
    monkeypatch.setattr(launcher, "missing_guided_dependencies", lambda: ["PySide6"])
    monkeypatch.setattr(
        launcher,
        "install_guided_dependencies",
        lambda: (_ for _ in ()).throw(AssertionError("explicit launch must not install")),
    )

    result = app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path),
        app_run.ACTION_REQUIRED,
        autonomous=False,
        guided_fetch_requested=True,
        ask=lambda _prompt: (_ for _ in ()).throw(AssertionError("must not prompt")),
    )

    assert result is None
    assert "Install requirements-gui.txt and retry" in stderr.getvalue()


def test_guided_fetch_flag_requires_resume_and_conflicts_with_autonomous(monkeypatch, capsys):
    for argv, message in (
        (["run.py", "--guided-fetch"], "requires --run <run-dir> --resume"),
        (["run.py", "--run", "runs/example", "--resume", "--guided-fetch", "--autonomous"],
         "cannot be combined with --autonomous"),
    ):
        monkeypatch.setattr(app_run.sys, "argv", argv)
        with pytest.raises(SystemExit) as raised:
            app_run._main()
        assert raised.value.code == 2
        assert message in capsys.readouterr().err


def test_guided_offer_asks_when_output_is_piped_but_input_is_interactive(
    monkeypatch, tmp_path
):
    prompts = []
    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    monkeypatch.setattr(app_run.sys, "stdout", io.StringIO())

    result = app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path),
        app_run.ACTION_REQUIRED,
        autonomous=False,
        ask=lambda prompt: prompts.append(prompt) or "no",
    )

    assert result is None
    assert prompts == [
        "Start Guided Fetch? [y/N/skip] "
        "(skip waives the remaining source retrievals): "
    ]


def test_guided_offer_skip_waives_pending_tasks_and_resumes(monkeypatch, tmp_path):
    resume_calls = []

    class Controller:
        def __init__(self, run_dir, *, agent_identity=None):
            assert run_dir == str(tmp_path)
            assert agent_identity is None

        def proceed(self):
            return {"waived_ref_ids": ["r1", "r2"]}

    def resume_runner(argv, *, check):
        resume_calls.append((argv, check))
        return SimpleNamespace(returncode=9)

    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    monkeypatch.setattr(app_run.sys, "stdout", _TTY())
    monkeypatch.setattr(guided_fetch, "GuidedFetchController", Controller)
    monkeypatch.setattr(
        launcher,
        "missing_guided_dependencies",
        lambda: (_ for _ in ()).throw(AssertionError("GUI must not be inspected")),
    )

    result = app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path),
        app_run.ACTION_REQUIRED,
        autonomous=False,
        ask=lambda _prompt: "skip",
        resume_runner=resume_runner,
    )

    assert result == 9
    assert resume_calls == [
        (
            [
                app_run.sys.executable,
                str(app_run.Path(app_run.__file__).resolve().parents[2] / "run.py"),
                "--run",
                str(tmp_path),
                "--resume",
            ],
            False,
        )
    ]


def test_guided_offer_does_not_install_optional_extra_without_second_consent(
    monkeypatch, tmp_path
):
    answers = iter(("yes", "no"))
    installed = []
    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    monkeypatch.setattr(app_run.sys, "stdout", _TTY())
    monkeypatch.setattr(launcher, "missing_guided_dependencies", lambda: ["PySide6"])
    monkeypatch.setattr(
        launcher,
        "install_guided_dependencies",
        lambda: installed.append(True) or (True, None),
    )

    result = app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path),
        app_run.ACTION_REQUIRED,
        autonomous=False,
        ask=lambda _prompt: next(answers),
    )

    assert result is None
    assert installed == []


def test_guided_offer_installs_launches_and_resumes_after_proceed(monkeypatch, tmp_path):
    answers = iter(("yes", "yes"))
    resume_calls = []

    class Controller:
        def __init__(self, run_dir, *, agent_identity=None):
            self.run_dir = run_dir
            assert agent_identity is None
            self.proceeded = False

        def stage_source(self, _ref_id, _payload):
            return None

        def discard_source(self, _ref_id):
            return False

        def withdraw_answer(self, _task_id, **_kwargs):
            return None

        def refresh_library_sources(self):
            return []

        def submit_identity_decision(self, *_args):
            return None

        identity_review_allowed = True

        def proceed(self, *, skip_remaining_confirmed=False):
            self.proceeded = True

    def launch(
        _run_dir, *, submit_source, proceed, prepare_proceed, discard_source, withdraw_answer,
        submit_identity_review, identity_review_allowed, refresh_library_sources,
    ):
        assert callable(submit_source)
        assert callable(prepare_proceed)
        assert callable(discard_source)
        assert callable(withdraw_answer)
        assert callable(submit_identity_review)
        assert identity_review_allowed is True
        prepare_proceed(skip_remaining_confirmed=False)
        proceed()
        return launcher.GuiLaunchResult(True)

    def resume_runner(argv, *, check):
        resume_calls.append((argv, check))
        return SimpleNamespace(returncode=7)

    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    monkeypatch.setattr(app_run.sys, "stdout", _TTY())
    monkeypatch.setattr(launcher, "missing_guided_dependencies", lambda: ["PySide6"])
    monkeypatch.setattr(launcher, "install_guided_dependencies", lambda: (True, None))
    monkeypatch.setattr(launcher, "launch_guided_fetch", launch)
    monkeypatch.setattr(guided_fetch, "GuidedFetchController", Controller)

    result = app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path),
        app_run.ACTION_REQUIRED,
        autonomous=False,
        ask=lambda _prompt: next(answers),
        resume_runner=resume_runner,
    )

    assert result == 7
    assert resume_calls == [
        ([
            app_run.sys.executable,
            str(app_run.Path(app_run.__file__).resolve().parents[2] / "run.py"),
            "--run",
            str(tmp_path),
            "--resume",
        ], False)
    ]


# --- B4-06: an agent-launched run asks a human before the window's sources are the operator's ---


@pytest.fixture(autouse=True)
def _human_launched_run(monkeypatch):
    """The runs above carry no run DB; they stand for runs a human launched."""
    from core.app.runtime import guided_launch

    monkeypatch.setattr(guided_launch, "run_launched_by_agent", lambda _run_dir: False)


def _agent_launched_run(monkeypatch):
    from core.app.runtime import guided_launch

    monkeypatch.setattr(guided_launch, "run_launched_by_agent", lambda _run_dir: True)


def _refuse_launch(monkeypatch):
    launched = []
    monkeypatch.setattr(launcher, "missing_guided_dependencies", lambda: [])
    monkeypatch.setattr(
        launcher, "launch_guided_fetch",
        lambda *_a, **_k: launched.append(True) or launcher.GuiLaunchResult(True),
    )
    monkeypatch.setattr(
        guided_fetch, "GuidedFetchController",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no controller before a yes")),
    )
    return launched


def _explicit(tmp_path, *, ask, agent_identity=None):
    return app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path), app_run.ACTION_REQUIRED, autonomous=False,
        guided_fetch_requested=True, agent_identity=agent_identity, ask=ask,
        resume_runner=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no resume")),
    )


def test_an_agent_run_window_without_identity_needs_a_human_on_a_tty(monkeypatch, tmp_path):
    _agent_launched_run(monkeypatch)
    launched = _refuse_launch(monkeypatch)
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    with pytest.raises(SystemExit, match="human confirmation required on an interactive TTY"):
        _explicit(tmp_path, ask=lambda _p: (_ for _ in ()).throw(AssertionError("no prompt")))
    assert launched == []


def test_an_agent_run_window_is_refused_when_the_human_declines(monkeypatch, tmp_path):
    _agent_launched_run(monkeypatch)
    launched = _refuse_launch(monkeypatch)
    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    prompts = []
    with pytest.raises(SystemExit, match="declined"):
        _explicit(tmp_path, ask=lambda prompt: prompts.append(prompt) or "no")
    assert launched == []
    assert prompts == [
        "Human user: record the sources submitted in this window as yours? [yes/no] "
    ]


def test_an_agent_run_window_opens_once_the_human_confirms(monkeypatch, tmp_path):
    _agent_launched_run(monkeypatch)
    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    seen = []

    class Controller:
        proceeded = False
        identity_review_allowed = False

        def __init__(self, run_dir, *, agent_identity=None):
            seen.append(agent_identity)

        stage_source = proceed = discard_source = withdraw_answer = refresh_library_sources = (
            submit_identity_decision
        ) = staticmethod(lambda *_a, **_k: None)

    monkeypatch.setattr(launcher, "missing_guided_dependencies", lambda: [])
    monkeypatch.setattr(
        launcher, "launch_guided_fetch", lambda *_a, **_k: launcher.GuiLaunchResult(True),
    )
    monkeypatch.setattr(guided_fetch, "GuidedFetchController", Controller)
    assert _explicit(tmp_path, ask=lambda _p: "yes") is None  # opened, no proceed
    assert seen == [None]


def test_an_agent_identity_opens_the_window_without_asking(monkeypatch, tmp_path):
    from core.app.runtime import guided_launch

    monkeypatch.setattr(
        guided_launch, "run_launched_by_agent",
        lambda _run_dir: (_ for _ in ()).throw(AssertionError("identity given: not read")),
    )
    monkeypatch.setattr(launcher, "missing_guided_dependencies", lambda: ["PySide6"])
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    assert _explicit(
        tmp_path, agent_identity="claude-code",
        ask=lambda _p: (_ for _ in ()).throw(AssertionError("no prompt")),
    ) is None


def test_a_run_whose_origin_cannot_be_read_is_asked_as_an_agent_run(monkeypatch, tmp_path):
    from core.app.runtime import guided_launch

    def unreadable(_run_dir):
        raise OSError("no run database")

    monkeypatch.setattr(guided_launch, "run_launched_by_agent", unreadable)
    launched = _refuse_launch(monkeypatch)
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    with pytest.raises(SystemExit, match="human confirmation required"):
        _explicit(tmp_path, ask=lambda _p: "yes")
    assert launched == []


def test_an_agent_run_skip_without_identity_waives_nothing_until_a_human_confirms(
    monkeypatch, tmp_path,
):
    _agent_launched_run(monkeypatch)
    waived = []

    class Controller:
        def __init__(self, run_dir, *, agent_identity=None):
            pass

        def proceed(self):
            waived.append(True)
            return {"waived_ref_ids": ["r1"]}

    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    monkeypatch.setattr(app_run.sys, "stdout", _TTY())
    monkeypatch.setattr(guided_fetch, "GuidedFetchController", Controller)
    answers = iter(("skip", "no"))
    with pytest.raises(SystemExit, match="declined"):
        app_run._maybe_run_guided_fetch(
            _paused_state(tmp_path), app_run.ACTION_REQUIRED, autonomous=False,
            ask=lambda _prompt: next(answers),
            resume_runner=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no resume")),
        )
    assert waived == []


@pytest.mark.parametrize("yes", ["y", "sì"])
def test_an_agent_run_yes_without_identity_opens_nothing_until_a_human_confirms(
    monkeypatch, tmp_path, yes,
):
    _agent_launched_run(monkeypatch)
    launched = _refuse_launch(monkeypatch)
    monkeypatch.setattr(
        launcher, "missing_guided_dependencies",
        lambda: (_ for _ in ()).throw(AssertionError("no install check before a yes")),
    )
    monkeypatch.setattr(app_run.sys, "stdin", _TTY())
    monkeypatch.setattr(app_run.sys, "stdout", _TTY())
    answers = iter((yes, "no"))
    with pytest.raises(SystemExit, match="declined"):
        app_run._maybe_run_guided_fetch(
            _paused_state(tmp_path), app_run.ACTION_REQUIRED, autonomous=False,
            ask=lambda _prompt: next(answers),
            resume_runner=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no resume")),
        )
    assert launched == []


def test_the_origin_is_read_from_the_run_database(tmp_path):
    from core.app.runtime.operator_confirmation import run_launched_by_agent
    from core.infra.db import ExecutionAssuranceRecord, RunRepository

    for name, assurance, expected in (
        ("agent", ExecutionAssuranceRecord(
            initial_origin="agent", protection="agent_attested",
            agent_identity="claude-code",
        ), True),
        ("human", None, False),
    ):
        run = str(tmp_path / name)
        RunRepository.create(
            run, run_id=name, input_path="manuscript.txt", input_sha256="a" * 64,
            accuracy="standard", style="vancouver", model_id=None, http_profile="plain",
            challenge_mode="off", fixture_fingerprint=name, execution_assurance=assurance,
        ).close()
        assert run_launched_by_agent(run) is expected


def test_a_real_agent_run_database_asks_before_the_window_opens(monkeypatch, tmp_path):
    from core.app.runtime import guided_launch, operator_confirmation
    from core.infra.db import ExecutionAssuranceRecord, RunRepository

    monkeypatch.setattr(
        guided_launch, "run_launched_by_agent", operator_confirmation.run_launched_by_agent)
    run = tmp_path / "agent-run"
    RunRepository.create(
        str(run), run_id="agent-run", input_path="manuscript.txt", input_sha256="a" * 64,
        accuracy="standard", style="vancouver", model_id=None, http_profile="plain",
        challenge_mode="off", fixture_fingerprint="agent-run",
        execution_assurance=ExecutionAssuranceRecord(
            initial_origin="agent", protection="agent_attested", agent_identity="claude-code",
        ),
    ).close()
    launched = _refuse_launch(monkeypatch)
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    with pytest.raises(SystemExit, match="human confirmation required on an interactive TTY"):
        _explicit(run, ask=lambda _p: "yes")
    assert launched == []


def test_the_no_tty_hint_says_a_human_runs_it_on_an_agent_run(monkeypatch, tmp_path):
    monkeypatch.setattr(app_run.sys, "stdin", io.StringIO())
    stdout = io.StringIO()
    monkeypatch.setattr(app_run.sys, "stdout", stdout)
    app_run._maybe_run_guided_fetch(
        _paused_state(tmp_path), app_run.ACTION_REQUIRED, autonomous=False,
        ask=lambda _p: (_ for _ in ()).throw(AssertionError("no prompt")),
    )
    assert "a human must run it from an interactive terminal" in stdout.getvalue()
