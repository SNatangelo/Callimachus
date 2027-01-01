# tests/test_tasks_skip_fetch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from types import SimpleNamespace
from unittest import mock

import pytest

from core.app import run as app_run
from core.app.commands import tasks


def _args():
    return SimpleNamespace(
        run="run-dir",
        agent_identity=None,
        debug_override_artifact_integrity=False,
        debug_override_reason=None,
    )


def _task(task_id, *, status="pending", kind="fetch"):
    return SimpleNamespace(task_id=task_id, status=status, task_kind=kind)


def test_skip_fetch_answers_all_and_only_pending_ordinary_fetch_tasks():
    repo = mock.Mock()
    repo.list_tasks.return_value = [
        _task("fetch:b"),
        _task("fetch:done", status="answered"),
        _task("fetch:a"),
    ]
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch", return_value=0) as answer:
        assert tasks.cmd_skip_fetch(_args()) == 0

    repo.list_tasks.assert_called_once_with(slot="fetch")
    repo.close.assert_called_once_with()
    assert [call.args[0].task for call in answer.call_args_list] == ["fetch:a", "fetch:b"]
    assert all(call.args[0].not_found is True for call in answer.call_args_list)
    assert all(call.args[0].file_path is None for call in answer.call_args_list)


def test_skip_fetch_rejects_nonordinary_pending_tasks_before_writing_any_answer():
    repo = mock.Mock()
    repo.list_tasks.return_value = [
        _task("fetch:a"),
        _task("browser:challenge", kind="browser_challenge"),
    ]
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch") as answer:
        with pytest.raises(SystemExit, match="non-ordinary"):
            tasks.cmd_skip_fetch(_args())
    answer.assert_not_called()


def test_skip_fetch_leaves_source_identity_attestation_pending(capsys):
    repo = mock.Mock()
    repo.list_tasks.return_value = [_task("verify-identity:abc", kind="source_identity_attestation")]
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch") as answer:
        assert tasks.cmd_skip_fetch(_args()) == 0
    answer.assert_not_called()
    assert "1 source-identity review(s) remain" in capsys.readouterr().out


def test_skip_fetch_answers_ordinary_tasks_and_leaves_identity_pending(capsys):
    repo = mock.Mock()
    repo.list_tasks.return_value = [
        _task("fetch:a"),
        _task("verify-identity:abc", kind="source_identity_attestation"),
    ]
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch", return_value=0) as answer:
        assert tasks.cmd_skip_fetch(_args()) == 0
    assert [call.args[0].task for call in answer.call_args_list] == ["fetch:a"]
    assert "1 source-identity review(s) remain" in capsys.readouterr().out


def test_skip_fetch_is_a_noop_when_nothing_is_pending():
    repo = mock.Mock()
    repo.list_tasks.return_value = [_task("fetch:done", status="answered")]
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch") as answer:
        assert tasks.cmd_skip_fetch(_args()) == 0
    answer.assert_not_called()


def test_guided_proceed_closes_fetch_and_complete_browser_group_as_user_waived():
    repo = mock.Mock()
    repo.list_tasks.return_value = [_task("fetch:a"), _task("browser:b", kind="browser_challenge")]
    repo.task_view.side_effect = [
        {"task_id": "fetch:a", "kind": "fetch"},
        {"task_id": "browser:b", "kind": "browser_challenge", "references": [{"ref_id": "r1"}, {"ref_id": "r2"}]},
    ]
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch", return_value=0) as answer:
        assert tasks.cmd_guided_proceed(_args()) == 0
    browser_args, fetch_args = [call.args[0] for call in answer.call_args_list]
    assert fetch_args.not_found is True and fetch_args.guided_fetch is True
    assert browser_args.item_not_found == ["r1", "r2"] and browser_args.guided_fetch is True


def test_guided_proceed_leaves_source_identity_attestation_pending(capsys):
    repo = mock.Mock()
    repo.list_tasks.return_value = [_task("verify-identity:abc", kind="source_identity_attestation")]
    repo.task_view.return_value = {
        "task_id": "verify-identity:abc", "kind": "source_identity_attestation",
    }
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch") as answer:
        assert tasks.cmd_guided_proceed(_args()) == 0
    answer.assert_not_called()
    assert "1 source-identity review(s) remain" in capsys.readouterr().out


def test_guided_proceed_closes_retrieval_and_leaves_identity_pending(capsys):
    repo = mock.Mock()
    repo.list_tasks.return_value = [
        _task("fetch:a"),
        _task("verify-identity:abc", kind="source_identity_attestation"),
    ]
    repo.task_view.side_effect = [
        {"task_id": "fetch:a", "kind": "fetch"},
        {"task_id": "verify-identity:abc", "kind": "source_identity_attestation"},
    ]
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch", return_value=0) as answer:
        assert tasks.cmd_guided_proceed(_args()) == 0
    assert [call.args[0].task for call in answer.call_args_list] == ["fetch:a"]
    assert "1 source-identity review(s) remain" in capsys.readouterr().out


def test_guided_proceed_rejects_unknown_task_before_writing_any_answer():
    repo = mock.Mock()
    repo.list_tasks.return_value = [_task("fetch:a"), _task("ocr:a", kind="ocr")]
    repo.task_view.side_effect = [
        {"task_id": "fetch:a", "kind": "fetch"},
        {"task_id": "ocr:a", "kind": "ocr"},
    ]
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "cmd_answer_fetch") as answer:
        with pytest.raises(SystemExit, match="non-retrieval"):
            tasks.cmd_guided_proceed(_args())
    answer.assert_not_called()


def test_resume_no_fetch_overrides_the_persisted_fetch_policy(monkeypatch, tmp_path):
    captured = {}

    monkeypatch.setattr(app_run.atexit, "register", lambda *_args: None)
    monkeypatch.setattr(app_run, "_acquire_run_lock", lambda _run_dir: None)
    monkeypatch.setattr(
        app_run,
        "resolve_existing",
        lambda *_args, **_kwargs: SimpleNamespace(gate=None, assurance=None),
    )
    monkeypatch.setattr(app_run, "_preflight_content_store", lambda _run_dir: None)
    monkeypatch.setattr(app_run, "_debug_directives_from_parse", lambda: (False, []))
    monkeypatch.setattr(
        app_run,
        "_runtime_state_from_repo",
        lambda run_dir: {
            "run_dir": run_dir,
            "accuracy": "standard",
            "phase": "fetch",
            "no_fetch": False,
            "verify_table_citations": False,
        },
    )

    monkeypatch.setattr(app_run, "_claim_driver_session", lambda *_args, **_kwargs: "s1")
    monkeypatch.setattr(app_run, "_save_state", lambda _state: None)
    monkeypatch.setattr(app_run, "_ensure_resume_verification_integrity", lambda _run: None)
    heartbeat = mock.Mock()
    monkeypatch.setattr(app_run, "_start_driver_heartbeat", lambda *_args, **_kwargs: heartbeat)
    monkeypatch.setattr(app_run, "_repo_open", lambda _run: None)
    monkeypatch.setattr(app_run, "_end_driver_session", lambda *_args, **_kwargs: None)

    def capture_drive(state, **_kwargs):
        captured.update(state)
        return 0

    monkeypatch.setattr(app_run, "drive", capture_drive)
    monkeypatch.setattr(
        app_run.sys,
        "argv",
        ["run.py", "--run", str(tmp_path), "--resume", "--no-fetch"],
    )

    with pytest.raises(SystemExit) as stopped:
        app_run.main()

    assert stopped.value.code == 0
    assert captured["phase"] == "fetch"
    assert captured["no_fetch"] is True


def test_answering_an_already_answered_task_is_refused_cleanly():
    # The first stored answer is final; a second one used to reach the
    # repository and fail with "accepted task answers require pending task".
    repo = mock.Mock()
    repo.get_task.return_value = _task("fetch:r1", status="answered")
    args = SimpleNamespace(**vars(_args()), task="fetch:r1", not_found=False,
                           file_path=None, text_file="real text", url=None)
    with mock.patch.object(tasks, "_repo", return_value=repo), \
         mock.patch.object(tasks, "admit_task_answer_locally") as admit, \
         pytest.raises(SystemExit, match="task already answered: fetch:r1"):
        tasks.cmd_answer_fetch(args)
    admit.assert_not_called()
    repo.close.assert_called_once_with()


def _fetch_args(**overrides):
    fields = dict(
        task="fetch:r1", not_found=False, file_path=None, text_file=None, url=None,
        ocr_text_file=None, item_file=None, item_text_file=None, item_not_found=None,
    )
    fields.update(overrides)
    return SimpleNamespace(**vars(_args()), **fields)


def _fetch_repo(kind="fetch"):
    repo = mock.Mock()
    repo.get_task.return_value = _task("fetch:r1", kind=kind)
    repo.task_view.return_value = {"kind": kind, "ref_id": "r1"}
    return repo


@pytest.mark.parametrize("overrides, message", [
    # A missing path used to be stored verbatim as the source text.
    ({"text_file": "no/such/article.txt"}, "--text-file must name an existing text file"),
    # --not-found used to win silently over the supplied source.
    ({"not_found": True, "file_path": "article.pdf"}, "--not-found cannot be combined"),
    ({"not_found": True, "text_file": "article.txt"}, "--not-found cannot be combined"),
])
def test_contradictory_or_missing_fetch_answer_inputs_are_refused(overrides, message):
    with mock.patch.object(tasks, "_repo", return_value=_fetch_repo()), \
         mock.patch.object(tasks, "admit_fetch_payload") as admit, \
         pytest.raises(SystemExit, match=message):
        tasks.cmd_answer_fetch(_fetch_args(**overrides))
    admit.assert_not_called()


@pytest.mark.parametrize("overrides, message", [
    # Top-level flags used to be ignored silently on a browser challenge.
    ({"not_found": True, "item_file": ["r1=capture.pdf"]}, "answered per reference"),
    ({"file_path": "capture.pdf"}, "answered per reference"),
    # One reference answered both found and not found.
    ({"item_file": ["r1=capture.pdf"], "item_not_found": ["r1"]},
     "--item-not-found cannot name a reference also supplied"),
])
def test_contradictory_browser_challenge_answers_are_refused(overrides, message):
    args = _fetch_args(task="browser:r1", **overrides)
    with mock.patch.object(tasks, "_repo", return_value=_fetch_repo("browser_challenge")), \
         mock.patch.object(tasks, "admit_fetch_payload") as admit, \
         pytest.raises(SystemExit, match=message):
        tasks.cmd_answer_fetch(args)
    admit.assert_not_called()


def test_missing_item_text_file_is_refused_for_a_browser_challenge():
    args = _fetch_args(task="browser:r1", item_text_file=["r1=no/such/capture.txt"])
    with mock.patch.object(tasks, "_repo", return_value=_fetch_repo("browser_challenge")), \
         mock.patch.object(tasks, "admit_fetch_payload") as admit, \
         pytest.raises(SystemExit, match="--item-text-file must name an existing text file"):
        tasks.cmd_answer_fetch(args)
    admit.assert_not_called()


def test_existing_text_file_is_read_as_the_answer(tmp_path):
    source = tmp_path / "article.txt"
    source.write_text("Full article text.", encoding="utf-8")
    with mock.patch.object(tasks, "_repo", return_value=_fetch_repo()), \
         mock.patch.object(tasks, "admit_fetch_payload",
                           return_value={"provenance": {"producer_class": "operator",
                                                        "producer_identity": "x"}}) as admit:
        tasks.cmd_answer_fetch(_fetch_args(text_file=str(source)))
    assert admit.call_args.args[2]["text"] == "Full article text."


@pytest.mark.parametrize("flag", ["--no-fetch", "--references-only"])
def test_resume_policy_flags_are_refused_on_a_completed_run(monkeypatch, tmp_path, capsys, flag):
    # They used to be persisted onto the done run, rewriting its recorded policy.
    monkeypatch.setattr(app_run.atexit, "register", lambda *_args: None)
    monkeypatch.setattr(app_run, "_acquire_run_lock", lambda _run_dir: None)
    monkeypatch.setattr(
        app_run, "resolve_existing",
        lambda *_args, **_kwargs: SimpleNamespace(gate=None, assurance=None),
    )
    monkeypatch.setattr(
        app_run, "_runtime_state_from_repo",
        lambda run_dir: {"run_dir": run_dir, "accuracy": "standard", "phase": "done", "no_fetch": False,
                         "references_only": False, "verify_table_citations": False},
    )
    save, drive = mock.Mock(), mock.Mock(return_value=0)
    monkeypatch.setattr(app_run, "_save_state", save)
    monkeypatch.setattr(app_run, "drive", drive)
    monkeypatch.setattr(app_run.sys, "argv", ["run.py", "--run", str(tmp_path), "--resume", flag])

    with pytest.raises(SystemExit) as stopped:
        app_run.main()

    assert stopped.value.code == 2
    assert "completed run is immutable" in capsys.readouterr().err
    save.assert_not_called()
    drive.assert_not_called()
