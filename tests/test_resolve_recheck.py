# tests/test_resolve_recheck.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Citations an archive never answered are searched once more, then declared unfinished."""

from __future__ import annotations

import contextlib
import tempfile
import time
from types import SimpleNamespace

import pytest

from core.app.phases import resolve as resolve_phase
from core.app.phases import resolve_recheck
from core.app.runtime.repository import _load_resolve_map
from core.app.runtime.resolve_failures import _resolve_exception_result
from core.infra.db import RunRepository
from core.resolve import service as resolve_service
from core.resolve import sources as resolve_sources
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.blocked_lookups import blocked_archives, blocked_hosts
from tests import test_pipeline_parallel as pipeline_parallel


def _attempt(via, reason, status="unresolved", **more):
    return {"via": via, "status": status, "reason": reason, **more}


_COOLDOWN = _attempt("crossref_metadata", "no candidate; Crossref title query failed: HostCooldownExceeded")
_ANSWERED = _attempt("crossref_metadata", "no metadata candidate on Crossref", "unverified")


@pytest.mark.parametrize("reason", [
    "network: HostCooldownExceeded", "HTTP 429", "rate_limited (HTTP 429) - NOT fabrication", "HTTP 503",
    "network: TimeoutError", "book catalogs unreachable (transient): URLError", "network: URLError",
])
def test_no_answer_is_a_blocked_archive(reason):
    assert blocked_archives([_attempt("crossref_coordinate_occupancy", reason)]) == ["Crossref"]


@pytest.mark.parametrize("attempt", [
    _attempt("crossref", "HTTP 404"),
    _attempt("crossref_coordinate_occupancy", "Crossref coordinate result cardinality is incomplete"),
    _attempt("semantic_scholar", "rate_limit_deferred (no request sent)"),
    _attempt("openalex_search", "network: HostCooldownExceeded"),
    _attempt("crossref", "network: HostCooldownExceeded", enrichment_only=True),
    _ANSWERED,
], ids=["definite answer", "unreadable answer", "optional index", "optional quota", "enrichment", "answered"])
def test_other_failures_leave_the_search_finished(attempt):
    assert blocked_archives([attempt]) == []


def test_a_later_answer_of_the_same_lookup_settles_it():
    assert blocked_archives([_COOLDOWN, _ANSWERED]) == []
    assert blocked_archives([_ANSWERED, _COOLDOWN]) == ["Crossref"]


def test_every_blocked_archive_is_named_with_its_host():
    attempts = [_COOLDOWN, _attempt("doi.org", "HTTP 503"), _attempt("pubmed", "network: TimeoutError")]
    assert blocked_archives(attempts) == ["Crossref", "DOI.org", "PubMed"]
    assert blocked_hosts(attempts) == {"api.crossref.org", "doi.org", "eutils.ncbi.nlm.nih.gov"}


def test_the_acl_anthology_counts_as_an_archive_that_decides_identity():
    timed_out = _attempt("acl_search", "network: TimeoutError")
    assert (blocked_archives([timed_out]), blocked_hosts([timed_out])) == (["ACL Anthology"], {"api.github.com"})
    assert blocked_archives([_attempt("acl_search", "no plausible ACL Anthology collection", "unverified")]) == []


def test_the_verdict_says_the_search_is_incomplete_and_stays_grey():
    verdict = bibliographic_verdict({"reference_status_tag": "unverified", "attempts": [_COOLDOWN]})
    assert (verdict["level"], verdict["findings"]) == (
        0, [{"code": "search_incomplete", "params": {"searches": ["Crossref"]}}])
    finished = bibliographic_verdict({"reference_status_tag": "unverified", "attempts": [_ANSWERED]})
    assert (finished["level"], finished["findings"]) == (0, [])


def test_a_confirmed_work_carries_no_incomplete_search_note():
    verdict = bibliographic_verdict({"reference_status_tag": "verified", "attempts": [_COOLDOWN]})
    assert "search_incomplete" not in [item["code"] for item in verdict["findings"]]


def _result(*attempts, **more):
    return {"status": "unverified", "via": "metadata", "reason": "not found", "attempts": list(attempts), **more}


@pytest.fixture
def recheck(monkeypatch):
    """Store first results, run the recheck over a scripted second search."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        run = pipeline_parallel.PipelineParallelTests()._make_run(folder)
        waits, searched, sleep = [], [], time.sleep
        monkeypatch.setattr(resolve_recheck.time, "sleep", lambda s: waits.append(s) if s > 1 else sleep(s))
        limiter = SimpleNamespace(cooldown_until=lambda host: 0.0)
        monkeypatch.setattr(resolve_service._http, "_shared_host_limiter", lambda: limiter)

        def go(first, second, *, before=None, **state):
            repo = RunRepository.open(run)
            try:
                refs = repo.effective_parse_payload()["references"]
                ids = [ref["id"] for ref in refs][:len(first)]
                for ref_id, result in zip(ids, first):
                    repo.upsert_resolve_result(ref_id, result, trace_state="trace_not_produced")
            finally:
                repo.close()
            if before is not None:
                before(run, {ref["id"]: ref for ref in refs}, ids)

            def one_pass(st):
                named = sorted(st[resolve_recheck.RECHECK_REFS])
                searched.append([ids.index(ref_id) for ref_id in named])
                repo = RunRepository.open(run)
                try:
                    for ref_id in named:
                        repo.upsert_resolve_result(ref_id, second, trace_state="trace_not_produced")
                finally:
                    repo.close()
                st["_fetch_run_context"] = "second"

            st = {"run_dir": run, "_fetch_run_context": "first", **state}
            resolve_recheck.recheck_blocked_references(st, one_pass)
            assert resolve_recheck.RECHECK_REFS not in st
            assert st["_fetch_run_context"] == "first"
            stored = _load_resolve_map(run)
            return [stored[ref_id] for ref_id in ids]

        yield SimpleNamespace(go=go, run=run, waits=waits, searched=searched, limiter=limiter)


def test_only_the_unanswered_references_are_searched_again_once(recheck):
    results = recheck.go([_result(_COOLDOWN), _result(_ANSWERED)], _result(_COOLDOWN))
    assert recheck.searched == [[0]]
    assert blocked_archives(results[0]["attempts"]) == ["Crossref"]


def test_archives_that_still_do_not_answer_stop_the_recheck(recheck, monkeypatch):
    monkeypatch.setattr(resolve_recheck, "_PROBE_SIZE", 1)
    recheck.go([_result(_COOLDOWN), _result(_COOLDOWN)], _result(_COOLDOWN))
    assert len(recheck.searched) == 1


def test_an_answering_archive_lets_the_recheck_go_on(recheck, monkeypatch):
    monkeypatch.setattr(resolve_recheck, "_PROBE_SIZE", 1)
    results = recheck.go([_result(_COOLDOWN), _result(_COOLDOWN)], _result(_ANSWERED))
    assert sorted(sum(recheck.searched, [])) == [0, 1] and len(recheck.searched) == 2
    assert [blocked_archives(result["attempts"]) for result in results] == [[], []]


def test_a_confirmed_or_reused_result_is_not_searched_again(recheck):
    recheck.go([
        _result(_COOLDOWN, reference_status_tag="verified", status="resolved"),
        _result(_COOLDOWN, library_reuse=True, checked_at="2026-12-01T00:00:00+00:00"),
    ], _result(_ANSWERED))
    assert recheck.searched == []


def test_the_recheck_waits_out_the_refusal_within_a_bound(recheck):
    recheck.limiter.cooldown_until = lambda host: time.monotonic() + 40 if host == "api.crossref.org" else 0.0
    recheck.go([_result(_COOLDOWN)], _result(_ANSWERED))
    recheck.limiter.cooldown_until = lambda host: time.monotonic() + 9000
    recheck.go([_result(_COOLDOWN)], _result(_ANSWERED))
    assert [round(wait) for wait in recheck.waits] == [40, 300]


@pytest.mark.parametrize("second, kept", [
    # Crossref had answered the first time and does not the second: an answer is lost.
    (_result(_COOLDOWN), True),
    (_result(_COOLDOWN, _attempt("europepmc", "HTTP 429")), True),
    # The same archive is still silent: nothing new.
    (_result(_attempt("europepmc", "HTTP 429")), True),
    # The whole second search failed.
    ({"status": "unresolved", "via": "resolver_exception", "attempts": []}, True),
    # Every archive answered, or the work is confirmed anyway.
    (_result(_ANSWERED), False),
    (_result(_COOLDOWN, reference_status_tag="verified"), False),
])
def test_the_second_search_replaces_the_first_only_when_it_adds_something(monkeypatch, second, kept):
    first = _result(_ANSWERED, _attempt("europepmc", "HTTP 429"))
    monkeypatch.setattr(resolve_recheck, "_load_resolve_map", lambda _run: {"r1": first})
    ask = resolve_recheck.second_search_adds_nothing
    assert ask({resolve_recheck.RECHECK_REFS: frozenset({"r1"})}, "run", {"id": "r1"}, second) is kept
    # Outside a recheck every result is stored.
    assert ask({}, "run", {"id": "r1"}, second) is False


@pytest.mark.parametrize("outcome, discovered", [
    (_result(_COOLDOWN), False), (RuntimeError("provider down"), False),
    (RuntimeError("provider down"), True), (_result(_ANSWERED), False),
], ids=["an answer is lost", "the search fails", "the discovery fails", "every archive answers"])
def test_the_pipeline_stores_a_second_result_only_when_it_adds_something(monkeypatch, outcome, discovered):
    persisted = []
    monkeypatch.setattr(
        resolve_phase, "_persist_resolve_with_bibliographic_integrity",
        lambda _run, _ref, result, **_kwargs: persisted.append(result),
    )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        run = pipeline_parallel.PipelineParallelTests()._make_run(folder)
        repo = RunRepository.open(run)
        try:
            ref = repo.effective_parse_payload()["references"][0]
            repo.upsert_resolve_result(
                ref["id"], _result(_ANSWERED, _attempt("europepmc", "HTTP 429")), trace_state="trace_not_produced")
        finally:
            repo.close()

        def resolve(_ref):
            if isinstance(outcome, Exception):
                raise outcome
            return dict(outcome)

        monkeypatch.setattr(resolve_service, "resolve", resolve)
        st = {"run_dir": run, "accuracy": "abstract", "no_fetch": True,
              resolve_recheck.RECHECK_REFS: frozenset({ref["id"]})}
        state = {"exception_result": _resolve_exception_result(ref, outcome)} if discovered else None
        resolve_phase._resolve_reference_pipeline(st, run, ref, None, discovery_state=state)
    assert bool(persisted) is (outcome == _result(_ANSWERED))


def test_a_stored_full_text_keeps_its_result(recheck, monkeypatch):
    monkeypatch.setattr(resolve_phase, "_ref_has_source_tier", lambda *_args: True)
    recheck.go([_result(_COOLDOWN)], _result(_ANSWERED))
    assert recheck.searched == []


def test_a_frozen_fetch_plan_keeps_its_result(recheck, monkeypatch):
    from core.app.phases import resolve_resume
    monkeypatch.setattr(resolve_resume, "_fetch_plan_state", lambda _run: (set(), True))
    recheck.go([_result(_COOLDOWN)], _result(_ANSWERED))
    assert recheck.searched == []


def test_the_abstract_of_a_superseded_record_is_replaced(recheck):
    first = _result(_COOLDOWN, abstract="Abstract of the wrong record.", abstract_via="openalex",
                    matched_title="Wrong")
    second = _result(_ANSWERED, abstract="Abstract of the cited work.", abstract_via="crossref",
                     matched_title="Right")

    def store_first(run, refs, ids):
        resolve_phase._store_resolve_abstract_if_needed(run, refs[ids[0]], first)

    recheck.go([first], second, before=store_first)
    repo = RunRepository.open(recheck.run)
    try:
        ref_id = repo.effective_parse_payload()["references"][0]["id"]
    finally:
        repo.close()
    kept = [entry for entry in resolve_sources.load_manifest(recheck.run)["entries"] if entry["ref_id"] == ref_id]
    assert [entry["origin"] for entry in kept] == ["crossref"]


def test_the_whole_phase_searches_again_only_what_was_blocked(monkeypatch):
    """Through the real scheduler: discovery is scripted, everything after it is not."""
    from core.app.phases import wrappers
    from tests.test_resolve_scheduler_characterization import _RESULT, ResolveSchedulerCharacterizationTests

    monkeypatch.setattr("core.app.commands.journal_catalog.ensure_for_resolve", lambda **_kwargs: None)
    finalized = []
    case = ResolveSchedulerCharacterizationTests()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, contextlib.ExitStack() as stack:
        run, refs = case._run_with_refs(folder, 2)
        blocked, answered = refs[0]["id"], refs[1]["id"]

        def pipeline(_st, target, ref, _context, **_kwargs):
            finalized.append(ref["id"])
            first = finalized.count(ref["id"]) == 1
            repo = RunRepository.open(target)
            try:
                repo.upsert_resolve_result(
                    ref["id"], _result(_COOLDOWN if ref["id"] == blocked and first else _ANSWERED),
                    trace_state="trace_not_produced",
                )
            finally:
                repo.close()
            return {}

        case._patch(
            stack, refs, clock=[0.0], sleeps=[],
            _discover_reference={"return_value": _RESULT},
            _resolve_reference_pipeline={"side_effect": pipeline},
        )
        assert wrappers.phase_resolve({"run_dir": run, "accuracy": "standard"}) == "fetch"
        stored = _load_resolve_map(run)
    assert sorted(finalized) == sorted([blocked, blocked, answered])
    assert blocked_archives(stored[blocked]["attempts"]) == []
