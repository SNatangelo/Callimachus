# tests/test_fetch_late_answers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""An answer recorded while Fetch is running is never lost."""
from __future__ import annotations

from unittest import mock

import pytest

from core.app import run as driver
from core.app.phases import fetch as fetch_phase, fetch_entry
from core.infra.db import RunRepository
from tests import test_run_report

_make_fetch_run = test_run_report.TestFetchCompletionGate()._make_fetch_run
_fetch_task_payload = test_run_report.TestFetchCompletionGate._fetch_task_payload


@pytest.fixture()
def run_dir():
    tmp, run = _make_fetch_run()
    with tmp:
        repo = RunRepository.open(run)
        try:
            repo.create_task(
                task_id="fetch:r1", slot="fetch", ref_id="r1", claim_id=None, scope=None,
                task_payload=_fetch_task_payload(repo),
            )
        finally:
            repo.close()
        yield run


def _answer(run):
    repo = RunRepository.open(run)
    try:
        repo.submit_task_answer(
            task_id="fetch:r1", actor_type="user", raw_payload={"found": False},
        )
    finally:
        repo.close()


def _status(run):
    repo = RunRepository.open(run)
    try:
        return repo.get_task("fetch:r1").status
    finally:
        repo.close()


def test_retiring_a_task_leaves_an_answer_that_just_landed(run_dir):
    listed = fetch_phase._pending_tasks(run_dir, "fetch")
    _answer(run_dir)
    with mock.patch.object(fetch_phase, "_pending_tasks", return_value=listed):
        assert fetch_entry._retire_retrieval_tasks(run_dir, {"r1"}) == []
    assert _status(run_dir) == "answered"


def test_retiring_an_unanswered_covered_task_still_works(run_dir):
    assert fetch_entry._retire_retrieval_tasks(run_dir, {"r1"}) == ["fetch:r1"]
    assert _status(run_dir) == "applied"


def test_a_first_pass_after_a_correction_pauses_for_a_late_answer(run_dir):
    parse = {**fetch_phase._load_parse_payload(run_dir), "source_corrections": [{"ref_id": "r1"}]}

    def answered_meanwhile(*_args, **_kwargs):
        _answer(run_dir)
        return []

    state = {"run_dir": run_dir, "accuracy": "standard", "challenge_mode": "off"}
    with mock.patch.object(fetch_phase, "_load_parse_payload", return_value=parse), \
         mock.patch.object(fetch_phase, "_auto_fetch_fulltexts", side_effect=answered_meanwhile), \
         mock.patch.object(fetch_phase, "_save_state") as save:
        assert driver.phase_fetch(state) == driver.ACTION_REQUIRED
    assert state["fetch_paused"] is True
    save.assert_called()
    assert _status(run_dir) == "answered"
