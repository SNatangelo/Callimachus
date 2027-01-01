# tests/report/test_report_phase_summary.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The report phase writes one report: with the summary, or without it when that fails."""

from __future__ import annotations

import _thread
import json
from pathlib import Path
import sqlite3
import threading
import time

import pytest

from core.app.phases import report_gate
from core.report import publication
from core.report.ai_summary import (
    config as summary_config, embedded, engine, generate_summary, waiting,
)
from core.report.human.sealing import verify_html_artifact
from core.verify.backends import transport
from tests.report.test_ai_summary import _build_run_with_html


def _run_before_its_report(
    tmp_path, monkeypatch, answer, *, enabled: bool = True, model: str = "fixture-model",
) -> Path:
    (tmp_path / "run").mkdir()
    run = Path(_build_run_with_html(tmp_path / "run"))
    for name in ("report.html", "report.md", "report.signature_status.md"):
        (run / name).unlink(missing_ok=True)
    _set_phase(run, "report", "active")
    summary_config.write_run_summary_config(run, {
        "enabled": True, "backend": "codex_cli", "model": model, "language": "en",
    } if enabled else summary_config.DEFAULT_CONFIG)
    monkeypatch.setattr(engine, "_provider_secret", lambda *_args: None)
    monkeypatch.setattr(transport, "call_registered_provider", answer)
    return run


def _set_phase(run: Path, phase: str, status: str) -> None:
    connection = sqlite3.connect(run / "run.sqlite")
    try:
        with connection:
            connection.execute("UPDATE run SET phase = ?, status = ?", (phase, status))
    finally:
        connection.close()


def _good_answer(_backend, _system, user, *_args, **_kwargs) -> str:
    packet = json.loads(user.split("INPUT_JSON:\n", 1)[1])
    return json.dumps({"language": packet["language"], "observations": [{
        "text": "The recorded source finding is summarized.",
        "evidence": [{"kind": "source", "ref_id": packet["sources"][0]["ref_id"]}],
    }]})


def _finish(run: Path) -> None:
    assert report_gate.phase_report({"run_dir": str(run)}) == "done"
    _set_phase(run, "done", "completed")


def _pages(run: Path) -> list[Path]:
    return sorted(run.rglob("*.html"))


def _summary_in(page: Path):
    return embedded.page_summary(page.read_text("utf-8"))


def test_one_report_is_written_and_it_has_the_summary(tmp_path, monkeypatch, capsys):
    run = _run_before_its_report(tmp_path, monkeypatch, _good_answer)
    _finish(run)

    assert _pages(run) == [run / "report.html"]
    summary, metadata = _summary_in(run / "report.html")
    assert summary["observations"][0]["text"] == "The recorded source finding is summarized."
    assert metadata["model"] == "fixture-model"
    assert not (run / "ai-summary").exists()
    # The page was written before the run was marked done, and still verifies after it.
    assert verify_html_artifact(str(run), require_signature=False)[0]["ok"]
    assert "Optional summary ready" in capsys.readouterr().out


def test_no_report_exists_while_the_summary_is_being_written(tmp_path, monkeypatch):
    seen = []

    def answer(*args, **kwargs):
        seen.append(_pages(run))
        return _good_answer(*args, **kwargs)

    run = _run_before_its_report(tmp_path, monkeypatch, answer)
    _finish(run)

    assert seen == [[]]


def test_a_run_without_the_summary_asks_no_model(tmp_path, monkeypatch, capsys):
    run = _run_before_its_report(
        tmp_path, monkeypatch, lambda *_a, **_k: pytest.fail("model called"), enabled=False,
    )
    _finish(run)

    assert _pages(run) == [run / "report.html"]
    assert _summary_in(run / "report.html") is None
    output = capsys.readouterr()
    assert "[ai-summary]" not in output.out + output.err


def _refused(*_args, **_kwargs):
    raise RuntimeError("private-provider-detail")


def _interrupted(*_args, **_kwargs):
    raise KeyboardInterrupt


@pytest.mark.parametrize(("answer", "line"), [
    (_refused, "Optional summary unavailable"),
    (lambda *_a, **_k: "not JSON", "Optional summary unavailable"),
    (_interrupted, "Optional summary cancelled"),
], ids=["provider error", "wrong answer", "stopped"])
def test_without_a_summary_the_classic_report_is_written(
    tmp_path, monkeypatch, capsys, answer, line,
):
    run = _run_before_its_report(tmp_path, monkeypatch, answer)
    _finish(run)

    assert _pages(run) == [run / "report.html"]
    assert _summary_in(run / "report.html") is None
    assert verify_html_artifact(str(run), require_signature=False)[0]["ok"]
    error = capsys.readouterr().err
    assert error.count(line) == 1
    assert "private-provider-detail" not in error


def test_a_page_that_cannot_hold_the_summary_is_the_classic_one(tmp_path, monkeypatch, capsys):
    # A model name that looks like a folder of this computer is refused by the page.
    run = _run_before_its_report(
        tmp_path, monkeypatch, _good_answer, model="C:/Users/someone/model",
    )
    _finish(run)

    assert _pages(run) == [run / "report.html"] and _summary_in(run / "report.html") is None
    assert verify_html_artifact(str(run), require_signature=False)[0]["ok"]
    printed = capsys.readouterr()
    assert printed.err.count("Optional summary unavailable") == 1
    assert "Optional summary ready" not in printed.out


def _silent_model(monkeypatch):
    """A model that never answers; the returned event lets its thread end."""
    release = threading.Event()
    asked = threading.Event()

    def answer(*_args, **_kwargs):
        asked.set()
        release.wait(30)
        return "too late"

    return answer, asked, release


def test_a_model_that_never_answers_does_not_hold_the_report(tmp_path, monkeypatch, capsys):
    answer, _asked, release = _silent_model(monkeypatch)
    run = _run_before_its_report(tmp_path, monkeypatch, answer)
    monkeypatch.setattr(engine, "answer_limit", lambda _backend: 0.3)
    try:
        _finish(run)
    finally:
        release.set()

    assert _summary_in(run / "report.html") is None
    assert "did not answer in time" in capsys.readouterr().err


def test_stop_ends_the_wait_at_once_and_the_report_is_written(tmp_path, monkeypatch, capsys):
    answer, asked, release = _silent_model(monkeypatch)
    run = _run_before_its_report(tmp_path, monkeypatch, answer)
    stopped = []

    def stop():
        asked.wait(30)
        stopped.append(time.monotonic())
        _thread.interrupt_main()

    noticed = []
    killed = waiting.live_trees.kill_all
    monkeypatch.setattr(
        waiting.live_trees, "kill_all",
        lambda *args, **kwargs: (noticed.append(time.monotonic()), killed(*args, **kwargs))[1],
    )
    threading.Thread(target=stop, daemon=True).start()
    try:
        _finish(run)
    finally:
        release.set()

    assert noticed[0] - stopped[0] < 2
    assert _summary_in(run / "report.html") is None
    assert "Optional summary cancelled" in capsys.readouterr().err


def test_without_the_html_page_no_model_is_asked(tmp_path, monkeypatch, capsys):
    run = _run_before_its_report(
        tmp_path, monkeypatch, lambda *_a, **_k: pytest.fail("model called"),
    )
    monkeypatch.setenv(report_gate.ENV_REPORT_HTML, "0")
    _finish(run)

    assert _pages(run) == []
    assert "Optional summary unavailable; the HTML report is turned off" in capsys.readouterr().err


def test_a_report_phase_after_a_regenerated_summary_makes_the_new_report_current(
    tmp_path, monkeypatch,
):
    run = _run_before_its_report(tmp_path, monkeypatch, _good_answer)
    _finish(run)
    first = (run / "report.html").read_bytes()
    regenerated = Path(generate_summary(run, regenerate=True)["html_path"])

    _set_phase(run, "report", "active")
    _finish(run)

    current = Path(publication.current(str(run))["directory"])
    assert current not in (run, regenerated.parent)
    assert _summary_in(current / "report.html") is not None
    assert (run / "report.html").read_bytes() == first
    assert regenerated.is_file()
