# tests/verify/aggregate/test_verify_aggregate_step.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Verify step of the aggregator (Step 4) on a real run database.

The report-facing projection is synthetic (one citation group with two
admitted partial sources); the request/attempt/decision ledger, tasks and
pair states live in a real temporary run database. ``_call_cli`` is always
stubbed: no model is ever called.
"""
from __future__ import annotations

import dataclasses
import json

import pytest

from core.app.phases import verify as verify_phase
from core.app.phases import verify_aggregate
from core.app.runtime.settings import PROVIDER_RATE_LIMITED
from core.infra.db import RunRepository
from core.report.io import _claim_aggregate_projection
from core.verify.backends import claude_cli
from core.verify.backends.errors import (
    AuthError,
    BackendError,
    ConfigError,
    RateLimitError,
)
from tests.test_recovery_regressions import make_run

SENTENCE = "Attention and recurrence help translation [1, 2]."
MARKER = "[1, 2]"
CLAIM = "c1"
SCOPE = "fulltext_complete"
GENERATION = {"r1": "1" * 64, "r2": "2" * 64}


def _row(ref_id):
    return {
        "claim_id": CLAIM, "ref_id": ref_id, "scope": SCOPE, "semantic_outcome": "partial",
        "assurance": "jury2_passed", "resolution": "jury2_accepted",
        # No grounding rows in this fixture DB: the candidate FK stays NULL.
        "representative_candidate_id": None,
        "evidence": [{"text": f"{ref_id} grounded passage"}],
        "evidence_bearing": True, "operational_terminal": True,
        "result_class": "incomplete", "crediting": False,
    }


def _projection():
    start = SENTENCE.index(MARKER)
    claim = {
        "id": CLAIM, "manuscript_id": "m1", "sentence": SENTENCE,
        "context_window": "Before. " + SENTENCE + " After.",
        "marker_raw": MARKER, "marker_display": MARKER, "marker_numbers": [1, 2], "parser_sentence_index": 0,
        "marker_start": start, "marker_end": start + len(MARKER),
    }
    citations = [
        {"claim_id": CLAIM, "ref_id": f"r{n}", "ref_number": n, "marker_raw": MARKER}
        for n in (1, 2)
    ]
    return {
        "accuracy": "standard",
        "parse_effective": {
            "claims": [claim], "citations": citations,
            "references": [{"id": "r1", "ref_number": 1}, {"id": "r2", "ref_number": 2}],
        },
        "verification_projection": [_row("r1"), _row("r2")],
        "resolve_map": {},
        "manifest": {"entries": []},
    }


def _closed_states(_self, **_kwargs):
    return [
        {"claim_id": CLAIM, "ref_id": ref_id, "scope": SCOPE,
         "input_generation": GENERATION[ref_id], "status": "terminal"}
        for ref_id in ("r1", "r2")
    ]


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    run, repo, _refs = make_run(tmp_path, count=2)
    repo.close()
    monkeypatch.setattr(verify_aggregate, "load_run_projection", lambda _run: _projection())
    return run


class Provider:
    """Stub of ``claude_cli._call_cli``; ``answers`` are returned or raised in order."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, system, user, model):
        self.calls.append((system, user, model))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        if answer == "supports":
            payload = json.loads(user)
            return json.dumps({
                "outcome": "supports",
                "supporting_passage_ids": [row["id"] for row in payload["passages"]],
                "missing_parts": [], "author_owned_parts": [],
                "reason": "Together the passages cover the claim.",
            })
        return answer


def _install(monkeypatch, provider, *, closed=True):
    monkeypatch.setattr(claude_cli, "_call_cli", provider)
    if closed:
        monkeypatch.setattr(RunRepository, "current_verification_pair_states", _closed_states)


def _ledger(run):
    repo = RunRepository.open(run)
    try:
        conn = repo._conn
        return {
            "requests": [tuple(r) for r in conn.execute(
                "SELECT request_id, model, prompt_sha256 FROM claim_aggregate_requests")],
            "attempts": [tuple(r) for r in conn.execute(
                "SELECT request_id, attempt_no, error_code FROM claim_aggregate_attempts "
                "ORDER BY attempt_no")],
            "decisions": [tuple(r) for r in conn.execute(
                "SELECT request_id, valid, outcome, invalid_code FROM claim_aggregate_decisions")],
            "generations": sorted(tuple(r) for r in conn.execute(
                "SELECT ref_id, input_generation FROM claim_aggregate_request_passages")),
        }
    finally:
        repo.close()


def test_activated_group_gets_one_request_decision_and_attempt(run_dir, monkeypatch):
    provider = Provider("supports")
    _install(monkeypatch, provider)
    checkpoints = []
    st = {"run_dir": run_dir, "_integrity_unit_checkpoint": lambda *a: checkpoints.append(a)}

    assert verify_aggregate.run_claim_aggregation(st) == 1

    ledger = _ledger(run_dir)
    [(request_id, model, prompt_sha)] = ledger["requests"]
    assert request_id.startswith(f"aggregate:{CLAIM}:")
    assert model == verify_aggregate.AGGREGATE_MODEL == provider.calls[0][2] == "haiku"
    assert prompt_sha == verify_aggregate.AGGREGATE_PROMPT_SPEC.sha256
    assert ledger["attempts"] == [(request_id, 1, None)]
    assert ledger["decisions"] == [(request_id, 1, "supports", None)]
    assert ledger["generations"] == [("r1", GENERATION["r1"]), ("r2", GENERATION["r2"])]
    assert checkpoints == [("verify_aggregate", request_id)]


def test_resume_reuses_the_persisted_decision_without_calls(run_dir, monkeypatch):
    _install(monkeypatch, Provider("supports"))
    verify_aggregate.run_claim_aggregation({"run_dir": run_dir})
    before = _ledger(run_dir)

    resumed = Provider()
    _install(monkeypatch, resumed)
    checkpoints = []
    st = {"run_dir": run_dir, "_integrity_unit_checkpoint": lambda *a: checkpoints.append(a)}
    assert verify_aggregate.run_claim_aggregation(st) == 0

    assert resumed.calls == [] and checkpoints == []
    assert _ledger(run_dir) == before


def test_open_pair_blocks_the_group(run_dir, monkeypatch):
    repo = RunRepository.open(run_dir)
    try:
        for ref_id in ("r1", "r2"):
            repo.ensure_verification_pair(claim_id=CLAIM, ref_id=ref_id, scope=SCOPE)
    finally:
        repo.close()
    provider = Provider()
    _install(monkeypatch, provider, closed=False)

    assert verify_aggregate.run_claim_aggregation({"run_dir": run_dir}) == 0

    assert provider.calls == []
    assert _ledger(run_dir)["requests"] == []


def test_invalid_json_twice_records_two_attempts_and_an_invalid_decision(run_dir, monkeypatch):
    provider = Provider("not json", "still not json")
    _install(monkeypatch, provider)

    assert verify_aggregate.run_claim_aggregation({"run_dir": run_dir}) == 1

    ledger = _ledger(run_dir)
    [(request_id, _model, _sha)] = ledger["requests"]
    assert len(provider.calls) == 2
    assert ledger["attempts"] == [
        (request_id, 1, "json_invalid"), (request_id, 2, "json_invalid")]
    assert ledger["decisions"] == [(request_id, 0, None, "json_invalid")]


def test_rate_limit_stops_the_phase_like_the_pair_path_without_decision(
    run_dir, monkeypatch, capsys,
):
    import core.verify.backends._chat_transport as chat_transport

    monkeypatch.setattr(chat_transport, "configure_debug_trace", lambda *_: None)
    for name in (
        "_retire_web_secondhand_tasks", "_materialize_resolve_abstracts",
        "_apply_answered_source_identity_attestations",
    ):
        monkeypatch.setattr(verify_phase, name, lambda _run: None)
    monkeypatch.setattr(verify_phase, "_emit_verify_tasks", lambda _st: {"pairs": 2})
    monkeypatch.setattr(verify_phase, "_execute_claim_evidence_tasks", lambda _st: 0)
    provider = Provider(RateLimitError("429", backend="claude_cli"))
    _install(monkeypatch, provider)

    assert verify_phase.phase_verify({"run_dir": run_dir}) == PROVIDER_RATE_LIMITED

    assert len(provider.calls) == 1
    ledger = _ledger(run_dir)
    assert ledger["decisions"] == []
    assert [attempt[2] for attempt in ledger["attempts"]] == ["rate_limited"]
    assert "No aggregate model left (claude_cli:haiku)" in capsys.readouterr().err


def test_changed_prompt_sha_on_resume_fails_closed(run_dir, monkeypatch):
    _install(monkeypatch, Provider("supports"))
    verify_aggregate.run_claim_aggregation({"run_dir": run_dir})

    changed = dataclasses.replace(verify_aggregate.AGGREGATE_PROMPT_SPEC, sha256="b" * 64)
    monkeypatch.setattr(verify_aggregate, "AGGREGATE_PROMPT_SPEC", changed)
    provider = Provider()
    _install(monkeypatch, provider)

    with pytest.raises(SystemExit, match="frozen per run"):
        verify_aggregate.run_claim_aggregation({"run_dir": run_dir})
    assert provider.calls == []
    assert len(_ledger(run_dir)["requests"]) == 1


def test_two_technical_failures_record_a_provider_error_like_an_exhausted_pair(
    run_dir, monkeypatch,
):
    failing = Provider(BackendError("network down", backend="claude_cli"),
                       TimeoutError("timed out"))
    _install(monkeypatch, failing)
    checkpoints = []
    st = {"run_dir": run_dir, "_integrity_unit_checkpoint": lambda *a: checkpoints.append(a)}

    # No stop: the run goes on to Report, like a pair whose technical retries ran out.
    assert verify_aggregate.run_claim_aggregation(st) == 1
    ledger = _ledger(run_dir)
    [(request_id, _model, _sha)] = ledger["requests"]
    assert ledger["decisions"] == [(request_id, 0, None, "provider_error")]
    assert [attempt[2] for attempt in ledger["attempts"]] == [
        "provider_error:BackendError", "provider_error:TimeoutError"]
    assert checkpoints == [("verify_aggregate", request_id)]

    # Resume reuses the recorded decision: the provider is not called again.
    resumed = Provider()
    _install(monkeypatch, resumed)
    assert verify_aggregate.run_claim_aggregation({"run_dir": run_dir}) == 0
    assert resumed.calls == []
    assert _ledger(run_dir) == ledger


def _two_group_projection():
    first = _projection()
    second = json.loads(json.dumps(first).replace('"r1"', '"r3"').replace('"r2"', '"r4"')
                        .replace(f'"{CLAIM}"', '"c2"'))
    parse = first["parse_effective"]
    parse["claims"][0]["parser_sentence_index"] = 0
    claim2 = second["parse_effective"]["claims"][0]
    claim2["parser_sentence_index"] = 1
    claim2["marker_numbers"] = [3, 4]
    for citation, number in zip(second["parse_effective"]["citations"], (3, 4)):
        citation["ref_number"] = number
    parse["claims"].append(claim2)
    parse["citations"] += second["parse_effective"]["citations"]
    parse["references"] += [{"id": "r3", "ref_number": 3}, {"id": "r4", "ref_number": 4}]
    first["verification_projection"] += second["verification_projection"]
    return first


def _claims_in_request_order(run):
    repo = RunRepository.open(run)
    try:
        return [row[0] for row in repo._conn.execute(
            "SELECT claim_id FROM claim_aggregate_requests ORDER BY rowid")]
    finally:
        repo.close()


def _decisions_by_claim(run):
    repo = RunRepository.open(run)
    try:
        return {row[0]: tuple(row[1:]) for row in repo._conn.execute(
            "SELECT r.claim_id, d.valid, d.outcome, d.invalid_code "
            "FROM claim_aggregate_decisions d JOIN claim_aggregate_requests r USING(request_id)")}
    finally:
        repo.close()


def test_a_failing_group_does_not_block_the_other_group(tmp_path, monkeypatch, capsys):
    run, repo, _refs = make_run(tmp_path, count=4)
    repo.close()
    monkeypatch.setattr(verify_aggregate, "load_run_projection",
                        lambda _run: _two_group_projection())
    generation = {**GENERATION, "r3": "3" * 64, "r4": "4" * 64}
    monkeypatch.setattr(RunRepository, "current_verification_pair_states", lambda _self, **_k: [
        {"claim_id": claim_id, "ref_id": ref_id, "scope": SCOPE,
         "input_generation": generation[ref_id], "status": "terminal"}
        for claim_id, refs in ((CLAIM, ("r1", "r2")), ("c2", ("r3", "r4")))
        for ref_id in refs
    ])
    provider = Provider(BackendError("network down", backend="claude_cli"),
                        TimeoutError("timed out"), "supports")
    monkeypatch.setattr(claude_cli, "_call_cli", provider)
    checkpoints = []
    st = {"run_dir": run, "_integrity_unit_checkpoint": lambda *a: checkpoints.append(a)}

    assert verify_aggregate.run_claim_aggregation(st) == 2

    # The first group in the plan takes both failures; the second gets the answer.
    first, second = _claims_in_request_order(run)
    assert {first, second} == {CLAIM, "c2"}
    assert _decisions_by_claim(run) == {
        first: (0, None, "provider_error"), second: (1, "supports", None)}
    assert len(provider.calls) == 3 and len(checkpoints) == 2
    assert "decided=1, provider_error=1" in capsys.readouterr().err


@pytest.mark.parametrize("error", [AuthError, ConfigError])
def test_unavailable_claude_skips_the_group_and_resume_retries_it(
    run_dir, monkeypatch, capsys, error,
):
    provider = Provider(error("no usable Claude Code", backend="claude_cli"))
    _install(monkeypatch, provider)
    checkpoints = []
    st = {"run_dir": run_dir, "_integrity_unit_checkpoint": lambda *a: checkpoints.append(a)}

    assert verify_aggregate.run_claim_aggregation(st) == 0

    # One call, no technical retry, no decision: only the attempt is recorded.
    assert len(provider.calls) == 1
    ledger = _ledger(run_dir)
    [(request_id, _model, _sha)] = ledger["requests"]
    assert ledger["decisions"] == []
    assert [attempt[2] for attempt in ledger["attempts"]] == [
        f"provider_unavailable:{error.__name__}"]
    assert checkpoints == [("verify_aggregate", request_id)]
    err = capsys.readouterr().err
    assert "WARNING: set verdict skipped" in err and "provider_unavailable=1" in err
    assert _projected_unavailable(run_dir) == [True]

    _install(monkeypatch, Provider("supports"))
    assert verify_aggregate.run_claim_aggregation({"run_dir": run_dir}) == 1
    assert _ledger(run_dir)["decisions"] == [(request_id, 1, "supports", None)]
    assert _projected_unavailable(run_dir) == [False]


def _projected_unavailable(run):
    repo = RunRepository.open(run)
    try:
        return [record.get("provider_unavailable", False)
                for record in _claim_aggregate_projection(repo)]
    finally:
        repo.close()


def test_verify_reaches_the_report_when_claude_is_missing(run_dir, monkeypatch):
    import core.verify.backends._chat_transport as chat_transport

    monkeypatch.setattr(chat_transport, "configure_debug_trace", lambda *_: None)
    for name in (
        "_retire_web_secondhand_tasks", "_materialize_resolve_abstracts",
        "_apply_answered_source_identity_attestations",
    ):
        monkeypatch.setattr(verify_phase, name, lambda _run: None)
    monkeypatch.setattr(verify_phase, "_emit_verify_tasks", lambda _st: {"pairs": 2})
    monkeypatch.setattr(verify_phase, "_execute_claim_evidence_tasks", lambda _st: 0)
    monkeypatch.setattr(RunRepository, "current_verification_pair_states", _closed_states)
    # The real backend, with no Claude CLI on the machine.
    monkeypatch.setattr(claude_cli, "find_cli", lambda _name: None)

    assert verify_phase.phase_verify({"run_dir": run_dir}) == "report"

    ledger = _ledger(run_dir)
    assert ledger["decisions"] == []
    assert [attempt[2] for attempt in ledger["attempts"]] == ["provider_unavailable:ConfigError"]
