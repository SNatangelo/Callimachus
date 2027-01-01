# tests/test_unsaved_resolve_result.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A result storage refuses leaves its own reference without one, not the others."""

import sqlite3
from unittest import mock

import pytest

from tests._bootstrap import *  # noqa: F401,F403
from tests.test_cross_reference_resolution import _not_found_trace
from core.app import run as driver
from core.app.phases import resolve as phase
from core.app.phases.resolve_recheck import RECHECK_REFS
from core.app.runtime.resolve_failures import _resolve_exception_result
from core.infra.db import RunRepository
from core.resolve.bibliographic_verdict import bibliographic_verdict

_IDS = [f"r{number}" for number in range(1, 7)]


@pytest.fixture
def run(tmp_path):
    repo = RunRepository.create(
        str(tmp_path), run_id="c", input_path="p.pdf", input_sha256="x", accuracy="standard",
        style=None, model_id=None, http_profile="default", challenge_mode="off",
        fixture_fingerprint="f",
    )
    repo.replace_parse_payload(claims=[], citations=[], references=[
        {"id": ref_id, "ref_number": number, "raw_entry": f"Doe J. Title number {number}. Journal. 2020.",
         "title": f"Title number {number}"}
        for number, ref_id in enumerate(_IDS, 1)
    ])
    repo.close()
    return str(tmp_path)


def _ref(number):
    return {"id": f"r{number}", "ref_number": number, "title": f"Title number {number}",
            "raw_entry": f"Doe J. Title number {number}. Journal. 2020."}


def _found(ref, **more):
    return {"ref_id": ref["id"], "status": "not_found", "via": "crossref", "reason": "nothing found",
            "reference_status_tag": "unverified", "attempts": [], "trace": _not_found_trace(), **more}


def _stored(run):
    repo = RunRepository.open_readonly(run)
    try:
        return repo.resolve_payload_map()
    finally:
        repo.close()


def _resolve_phase(run, **more):
    return driver.phase_resolve(
        {"run_dir": run, "phase": "resolve", "accuracy": "standard", "no_fetch": True, **more})


def _waves(monkeypatch):
    """Discovery in checkpointed waves, as with a provider's batch session."""
    monkeypatch.setattr(driver._resolve, "new_pmc_idconv_batch_session", mock.MagicMock())
    monkeypatch.setattr(phase, "_prime_phase_batch_sessions", lambda *a, **k: None)
    monkeypatch.setattr(phase, "_discover_reference",
                        lambda run, ref, **k: {"result": _found(ref), "attempts": []})
    monkeypatch.setattr(phase, "_finalize_reference_discovery", lambda ref, *a, **k: _found(ref))
    # A reference left alone by a later pass needs no wave.
    monkeypatch.setattr(driver._resolve, "resolve", lambda ref, *a, **k: _found(ref))


def _refuse(monkeypatch, refused, error):
    """Storage refuses the results of *refused*, but not the exception result."""
    real = RunRepository.upsert_resolve_result

    def upsert(self, ref_id, payload, **options):
        if ref_id in refused and payload.get("via") != "resolver_exception":
            raise error
        return real(self, ref_id, payload, **options)

    monkeypatch.setattr(RunRepository, "upsert_resolve_result", upsert)


@pytest.mark.parametrize("waves", [False, True])
@pytest.mark.parametrize("error", [
    ValueError("title aliases have no selected identifier binding"), KeyError("status"),
    sqlite3.IntegrityError("CHECK constraint failed"),
])
def test_only_the_refused_reference_is_left_without_a_result(monkeypatch, capsys, run, waves, error):
    if waves:
        _waves(monkeypatch)
    else:
        monkeypatch.setattr(driver._resolve, "resolve", lambda ref, *a, **k: _found(ref))
    recorded = []
    monkeypatch.setattr(phase, "_record_library_resolution",
                        lambda run, ref, *a, **k: recorded.append(ref["id"]))
    _refuse(monkeypatch, {"r4"}, error)
    for _attempt in range(2):
        assert _resolve_phase(run) == "fetch"
        stored = _stored(run)
        assert sorted(stored) == _IDS
        assert [ref_id for ref_id in _IDS if stored[ref_id]["via"] == "resolver_exception"] == ["r4"]
    assert "r4" not in recorded
    printed = capsys.readouterr().out
    assert "reference 4: the result could not be saved" in printed
    assert printed.count("WARNING: 1 of 6 reference(s) left without a result") == 2
    assert "run Resolve again: 4" in printed
    verdict = bibliographic_verdict(stored["r4"], reference=_ref(4))
    assert (verdict["level"], verdict["findings"]) == (0, [{"code": "internal_error", "params": {}}])
    monkeypatch.undo()
    monkeypatch.setattr(driver._resolve, "resolve", lambda ref, *a, **k: _found(ref))
    _resolve_phase(run)
    assert _stored(run)["r4"]["via"] == "crossref"
    assert "left without a result" not in capsys.readouterr().out


@pytest.mark.parametrize("error", [
    sqlite3.OperationalError("database or disk is full"), RuntimeError("lease lost"),
])
def test_a_fault_of_the_run_still_stops_the_phase(monkeypatch, run, error):
    monkeypatch.setattr(driver._resolve, "resolve", lambda ref, *a, **k: _found(ref))
    _refuse(monkeypatch, {"r4"}, error)
    with pytest.raises(type(error)):
        _resolve_phase(run)
    assert "r4" not in _stored(run)


def test_storage_that_refuses_the_exception_result_too_stops_the_phase(monkeypatch, run):
    monkeypatch.setattr(driver._resolve, "resolve", lambda ref, *a, **k: _found(ref))

    def upsert(self, ref_id, payload, **options):
        raise ValueError("run creation time without a time zone")

    monkeypatch.setattr(RunRepository, "upsert_resolve_result", upsert)
    with pytest.raises(ValueError, match="time zone"):
        _resolve_phase(run)


def test_a_refused_checkpoint_costs_nothing_but_the_checkpoint(monkeypatch, capsys, run):
    _waves(monkeypatch)
    real = RunRepository.append_integrity_unit_completion
    kept = []

    def append(self, group, unit_id, payload):
        if unit_id == "r4":
            raise ValueError("refused")
        kept.append(unit_id)
        return real(self, group, unit_id, payload)

    monkeypatch.setattr(RunRepository, "append_integrity_unit_completion", append)
    assert _resolve_phase(run) == "fetch"
    assert {_stored(run)[ref_id]["via"] for ref_id in _IDS} == {"crossref"}
    assert "r4" not in kept and "r5" in kept
    assert "reference 4: the search could not be checkpointed" in capsys.readouterr().out


def test_a_second_checkpoint_of_one_reference_is_still_a_fault(run):
    waves = [(_ref(4), {"result": _found(_ref(4)), "attempts": []})]
    phase._persist_discovery_wave({}, run, waves)
    with pytest.raises(sqlite3.IntegrityError):
        phase._persist_discovery_wave({}, run, waves)


def test_a_refused_second_search_keeps_the_first_result(monkeypatch, run):
    ref = _ref(4)
    assert phase._persist_or_block({}, run, ref, _found(ref), trace_state="produced")[0]
    _refuse(monkeypatch, {"r4"}, ValueError("refused"))
    state = {RECHECK_REFS: frozenset({"r4"})}
    assert phase._persist_or_block(state, run, ref, _found(ref), trace_state="produced") == (False, None)
    assert _stored(run)["r4"]["via"] == "crossref"


def test_a_refused_back_reference_does_not_stop_the_phase(monkeypatch, run):
    phase._persist_or_block({}, run, _ref(1), _found(_ref(1)), trace_state="produced")
    _refuse(monkeypatch, {"r4"}, ValueError("refused"))
    assert phase._inherit_cross_reference({}, run, _ref(4), "r1", 1) is True
    assert _stored(run)["r4"]["via"] == "resolver_exception"


@pytest.mark.parametrize("fetched", [RuntimeError("stub"), {"status": "not_found", "method": "auto"}])
def test_a_refused_repair_keeps_the_result_before_it(monkeypatch, run, fetched):
    ref = _ref(4)
    result = _found(ref)
    phase._persist_or_block({}, run, ref, result, trace_state="produced")
    monkeypatch.setattr(phase, "_resolve_repair_trigger", lambda _result: "weak")

    def fetch(*_args, **_options):
        if isinstance(fetched, Exception):
            raise fetched
        return dict(fetched)

    monkeypatch.setattr(driver._fetch, "fetch_fulltext", fetch)
    _refuse(monkeypatch, {"r4"}, ValueError("refused"))
    state = {"run_dir": run, "accuracy": "standard"}
    assert phase._maybe_inline_resolve_repair(state, ref, result, fetch_context=None) is result
    assert [attempt["via"] for attempt in _stored(run)["r4"]["attempts"] or ()] == []


def test_a_resolver_failure_says_it_is_a_program_error():
    ref = _ref(4)
    verdict = bibliographic_verdict(_resolve_exception_result(ref, RuntimeError("x")), reference=ref)
    assert [finding["code"] for finding in verdict["findings"]] == ["internal_error"]
