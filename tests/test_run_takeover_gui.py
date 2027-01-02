# tests/test_run_takeover_gui.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The desktop app asks before it closes the program that processes a run."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6 import QtCore, QtWidgets  # noqa: E402

from core.app.runtime import run_takeover  # noqa: E402
from core.gui.history.detail_data import MISSING  # noqa: E402
from core.gui.desktop import create_desktop_window, load_translations  # noqa: E402


DRIVER = object()
PROVEN = {
    "free": False, "driver": DRIVER, "pid": 4321, "host": "this-pc",
    "program": "python.exe", "since": "2026-12-22T09:30:00+00:00",
}
UNPROVEN = {**PROVEN, "driver": None, "program": None, "host": "other-pc"}
FREE = {"free": True, "driver": None, "pid": None, "host": "this-pc",
        "program": None, "since": None}


class _Desktop:
    def __init__(self, monkeypatch, run_dir, *, found, answer, closes=True):
        self.found = found
        self.questions: list[QtWidgets.QMessageBox] = []
        self.asked: list[str] = []  # A closed question is deleted, its text is kept here.
        self.told: list[str] = []
        self.closed: list[tuple] = []
        self.started: list[list[str]] = []
        self.text = load_translations("en")
        self.row = {
            "run_dir": run_dir, "run_status": "active", "phase": "verify",
            "available": True, "paper": "paper.pdf", "crash_recoverable": False,
        }

        def answer_question(dialog):
            self.questions.append(dialog)
            self.asked.append(dialog.text())
            dialog.clickedButton = lambda: next(
                button for button in dialog.buttons()
                if button.text() == self.text[f"run_takeover_{answer}"]
            )
            return 0

        def close(path, driver):
            assert QtCore.QThread.currentThread() is not self.window.thread()
            self.closed.append((path, driver))
            if closes:
                self.row["run_status"] = "interrupted"
            return closes

        monkeypatch.setattr(QtWidgets.QMessageBox, "exec", answer_question)
        monkeypatch.setattr(
            QtWidgets.QMessageBox, "information",
            lambda _parent, _title, message: self.told.append(message),
        )
        self.window = create_desktop_window(
            language="en",
            history_loader=lambda: [dict(self.row)],
            history_detail_loader=lambda _run_dir: dict(self.row),
            resume_command_builder=lambda path: ["run", "--run", path, "--resume"],
            run_driver_loader=lambda _run_dir: self.found,
            run_driver_closer=close,
        )
        self.window._start_process = lambda command, **_options: self.started.append(command)


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    opened = []

    def build(**options):
        opened.append(_Desktop(monkeypatch, str(tmp_path), **options))
        return opened[-1]

    yield build
    for item in opened:
        item.window.close()
    app.processEvents()


def test_yes_closes_the_other_program_and_resumes_here(desktop):
    shown = desktop(found=PROVEN, answer="yes")
    shown.window._update_run_controls()
    assert shown.window.resume_latest_button.isEnabled()

    shown.window._resume_latest_or_stop()

    question = shown.asked[0]
    assert "python.exe (process 4321)" in question
    assert "Since: " in question and f"Since: {MISSING}" not in question
    assert shown.closed == [(shown.row["run_dir"], DRIVER)]
    assert shown.started == [["run", "--run", shown.row["run_dir"], "--resume"]]
    assert not shown.told


def test_no_is_the_default_and_leaves_the_other_program_running(desktop):
    shown = desktop(found=PROVEN, answer="no")

    shown.window._resume_latest_or_stop()

    dialog = shown.questions[0]
    assert dialog.defaultButton().text() == shown.text["run_takeover_no"]
    assert dialog.escapeButton().text() == shown.text["run_takeover_no"]
    assert not shown.closed and not shown.started


@pytest.mark.parametrize("found", [UNPROVEN, None])
def test_a_program_that_cannot_be_proven_is_only_explained(desktop, found):
    shown = desktop(found=found, answer="yes")

    shown.window._resume_latest_or_stop()

    assert not shown.questions and not shown.closed and not shown.started
    assert "does not close it" in shown.told[0]


def test_nothing_starts_when_the_other_program_did_not_end(desktop):
    shown = desktop(found=PROVEN, answer="yes", closes=False)

    shown.window._resume_latest_or_stop()

    assert shown.told == [shown.text["run_takeover_failed"]]
    assert not shown.started


@pytest.mark.parametrize("language", ["en", "it"])
def test_the_announced_wait_is_the_longest_one(language):
    longest = (
        run_takeover.CLEAN_STOP_SECONDS + run_takeover.FORCED_STOP_SECONDS
        + run_takeover.LOCK_RELEASE_SECONDS
    )
    assert f" {longest:.0f} second" in load_translations(language)["run_takeover_closing"]


def test_a_run_that_became_free_resumes_without_a_question(desktop):
    shown = desktop(found=FREE, answer="no")

    shown.window._resume_latest_or_stop()

    assert not shown.questions and len(shown.started) == 1


@pytest.mark.parametrize(("found", "asked"), [(PROVEN, True), (UNPROVEN, False), (FREE, False)])
def test_a_refused_start_asks_only_about_a_driver_of_this_run(desktop, found, asked):
    # The same exit code also means that another run is using the Library.
    shown = desktop(found=found, answer="yes")
    shown.window._run_dir = shown.row["run_dir"]

    shown.window._on_process_finished(3, QtCore.QProcess.ExitStatus.NormalExit)
    assert not shown.questions
    QtWidgets.QApplication.processEvents()

    assert bool(shown.questions) is asked
    assert len(shown.started) == len(shown.closed) == int(asked)
    assert shown.window.phase_label.text() == shown.text["process_run_locked"] or asked


def test_the_run_of_this_window_is_never_offered(desktop):
    shown = desktop(found=PROVEN, answer="yes")
    shown.window._process = object()
    try:
        assert not shown.window._run_takeover_controller.is_offered(shown.row)
    finally:
        shown.window._process = None


def test_history_offers_the_question_too(desktop):
    from core.gui.history.rows import history_primary_action

    shown = desktop(found=PROVEN, answer="yes")
    assert history_primary_action(shown.window, shown.row) == ("resume", True)
    shown.window._single_history_action_row = lambda: shown.row

    shown.window._history_actions_controller._resume_selected_history()

    assert len(shown.questions) == len(shown.closed) == len(shown.started) == 1
