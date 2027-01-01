# tests/test_desktop_projection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import pytest
from pathlib import Path
from types import SimpleNamespace

from core.app.desktop import (
    _accepted_jury1_outcomes,
    _progress_counts,
    _phase_progress,
    discover_run_briefs,
    discover_run_summaries,
    load_cache_inventory,
    load_claim_results,
    load_latest_run_brief,
    load_run_brief,
    load_run_overview,
    load_run_snapshot,
    load_run_summary,
    load_source_page,
    load_source_detail,
)
import core.app.desktop as desktop_projection
from core.fetch.storage import content_store
from core.infra.db.repository import RunRepository
from core.parse.parsing_common import _make_reference
from core.verify.claim_evidence.contracts.jury1_flow import JURY1_SYSTEM_PROMPT
from core.verify.claim_evidence.contracts.jury2 import JURY2_SYSTEM_PROMPT
from core.verify.claim_evidence.domain.fingerprint import (
    FINGERPRINT_VERSION_V2,
    candidate_fingerprint,
    payload_fingerprint,
    provider_prompt_fingerprint,
)


def _repo(path, name="run"):
    return RunRepository.create(
        str(path), run_id=name, input_path="/papers/example.pdf", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="fixture",
    )


def test_claim_results_follow_effective_citation_and_identity_overlays(tmp_path):
    repo = _repo(tmp_path, "effective-claim-results")
    repo.replace_parse_payload(
        claims=[
            {
                "claim_id": "c1", "sentence": "A corrected citation claim.",
                "marker_numbers": [2],
            },
            {
                "claim_id": "c2", "sentence": "A split-footnote claim.",
                "marker_numbers": [1],
            },
        ],
        references=[{
            "ref_id": "r1", "ref_number": 1,
            "raw_entry": "Original source title (2020).",
            "title": "Original source title",
        }, {
            "ref_id": "footnote-parent", "ref_number": 2,
            "raw_entry": "Combined manual footnote sources.",
        }],
        citations=[
            {
                "claim_id": "c1", "marker_raw": "(Corrected source, 2020)",
                "candidate_ref_ids": ["r1"],
            },
            {"claim_id": "c2", "ref_id": "footnote-parent", "ref_number": 2},
        ],
        footnote_notes=[{
            "note_id": "split-note", "manuscript_id": "m", "note_number": 1,
            "raw_note": (
                "First manual source title (2020). "
                "Second manual source title (2021)."
            ),
            "extraction_status": "ambiguous",
        }],
        footnote_note_sources=[],
        claim_footnotes=[{"claim_id": "c2", "note_id": "split-note"}],
        footnote_note_parents=[{
            "note_id": "split-note", "ref_id": "footnote-parent",
        }],
    )
    occurrence = repo.parse_payload()["ambiguities"][0]["occurrence_id"]
    repo.create_manual_parse_review(
        task_id="citation-review", review_kind="citation_reference_review",
        target_id=occurrence,
        candidates=[{"id": "r1", "origin": "parser", "score": 0.9}],
        instructions="Confirm the cited reference.",
    )
    target_hash = repo.get_task("citation-review").task_payload["target_sha256"]
    answer_id = "citation-answer"
    repo.submit_task_answer_with_provenance(
        task_id="citation-review", actor_type="user", answer_id=answer_id,
        raw_payload={
            "action": "select_reference", "target_sha256": target_hash,
            "ref_id": "r1",
        },
        provenance={
            "answer_id": answer_id, "producer_class": "operator",
            "producer_identity": "local-operator", "authenticated_uid": 1000,
            "ingress_kind": "controlled_metadata",
            "admitted_at": "2026-09-06T12:00:00+00:00", "file_count": 0,
            "authority_id": "local-unattested",
        },
        files=[], expected_assurance=repo.get_execution_assurance(),
    )
    repo.apply_manual_parse_review("citation-review")

    repo.create_manual_parse_review(
        task_id="identity-review", review_kind="reference_identity_review",
        target_id="r1", instructions="Correct the source identity.",
    )
    identity_hash = repo.get_task("identity-review").task_payload["target_sha256"]
    repo.submit_task_answer(
        task_id="identity-review", actor_type="user",
        raw_payload={
            "action": "correct_identity", "target_sha256": identity_hash,
            "reason": "publisher record", "title": "Canonical source title",
            "doi": "10.1/canonical",
        },
    )
    repo.apply_manual_parse_review("identity-review")

    repo.create_manual_parse_review(
        task_id="split-review", review_kind="footnote_source_review",
        target_id="split-note", instructions="Split the two cited sources.",
    )
    split_hash = repo.get_task("split-review").task_payload["target_sha256"]
    repo.submit_task_answer(
        task_id="split-review", actor_type="user",
        raw_payload={
            "action": "split_sources", "target_sha256": split_hash,
            "reason": "The note names two distinct works.",
            "source_texts": [
                "First manual source title (2020).",
                "Second manual source title (2021).",
            ],
        },
    )
    repo.apply_manual_parse_review("split-review")

    raw_citations = repo.list_citations()
    assert [(item.claim_id, item.ref_id) for item in raw_citations] == [
        ("c2", "footnote-parent"),
    ]
    effective = repo.effective_parse_payload()
    assert ("c1", "r1") in {
        (item["claim_id"], item["ref_id"]) for item in effective["citations"]
    }
    effective_references = {
        item["id"]: item for item in effective["references"]
    }
    assert effective_references["r1"]["title"] == "Canonical source title"
    child_refs = [
        item for item in effective["references"]
        if item.get("_manual_parse", {}).get("original_ref_id") == "footnote-parent"
    ]
    assert len(child_refs) == 2
    child = child_refs[0]
    child_text = "Verified full text for the first manual split source."
    source_path = tmp_path / "sources" / "first-manual-child.txt"
    source_path.parent.mkdir(parents=True)
    source_path.write_text(child_text, encoding="utf-8")
    repo.store_source_text(
        source_text_id="first-manual-child-text", ref_id=child["id"],
        identity_key="manual-child-source", tier="fulltext", origin="fixture",
        stored_path="sources/first-manual-child.txt",
        sha256=hashlib.sha256(child_text.encode("utf-8")).hexdigest(),
        char_count=len(child_text),
    )
    repo.close()

    result = load_claim_results(str(tmp_path))
    claims = {row["claim"]["id"]: row for row in result["claims"]}
    attributed_claim = claims["c1"]
    assert attributed_claim["citations"][0]["provenance"] == "manual_citation_attribution"
    assert attributed_claim["citations"][0]["ref_id"] == "r1"
    assert attributed_claim["pair_results"][0]["source_title"] == "Canonical source title"

    split_claim = claims["c2"]
    assert {item["ref_id"] for item in split_claim["citations"]} == {
        item["id"] for item in child_refs
    }
    child_pair = next(
        pair for pair in split_claim["pair_results"]
        if pair["ref_id"] == child["id"]
    )
    assert child_pair["source_title"] == "First manual source title (2020)."
    assert child_pair["current_text_availability"] == "fulltext"


def test_claim_results_keep_unresolved_source_correction_separate_from_pairs(tmp_path):
    repo = _repo(tmp_path, "unresolved-claim-correction")
    repo.replace_parse_payload(
        claims=[{
            "claim_id": "c1",
            "sentence": "The cited result is supported by two references [1, 2].",
            "marker_raw": "[1]",
            "marker_numbers": [1, 2],
        }],
        references=[{
            "ref_id": "ref-parent", "ref_number": 1,
            "raw_entry": "Aggregated OCR entry: Smith J. Trial. 2020. Jones J. Survey. 2021.",
        }, {
            "ref_id": "ref-other", "ref_number": 2,
            "raw_entry": "Independent source supporting the same claim.",
            "title": "Independent supporting source",
        }],
        citations=[{
            "claim_id": "c1", "ref_id": "ref-parent", "ref_number": 1,
            "marker_raw": "[1]",
        }, {
            "claim_id": "c1", "ref_id": "ref-other", "ref_number": 2,
            "marker_raw": "[2]",
        }],
    )
    target = repo.source_correction_target("ref-parent")
    request = repo.create_source_correction_request(
        target_ref_id=target["target_ref_id"],
        base_sha256=target["base_sha256"],
        source_texts=[
            "Smith J. Trial. 2020.",
            "Jones J. Survey. 2021.",
        ],
        attributions=None,
        origin_kind="source_inventory",
        channel_id="f" * 64,
        producer_class="local_operator_unattested",
        producer_identity="desktop-projection-test",
    )
    correction = repo.apply_source_correction_request(request["request_id"])
    _append_accepted_pair(repo, claim_id="c1", ref_id="ref-other")
    repo.close()

    result = load_claim_results(str(tmp_path))
    assert result["orphan_citations"] == 0
    claim = result["claims"][0]
    assert [pair["ref_id"] for pair in claim["pair_results"]] == ["ref-other"]
    assert [citation["ref_id"] for citation in claim["citations"]] == ["ref-other"]
    assert claim["source_correction_unresolved"] == [{
        "correction_id": correction["correction_id"],
        "occurrence_id": target["occurrences"][0]["occurrence_id"],
        "claim_id": "c1",
        "role": "claim_citation",
        "marker_raw": "[1]",
        "status": "needs_confirmation",
        "candidate_ref_ids": correction["child_ref_ids"],
    }]


def _ledger_hash(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def test_pair_activity_requires_a_started_live_dispatch_and_stays_scoped(tmp_path):
    repo = _repo(tmp_path)
    states = [{"claim_id": f"c{n}", "ref_id": f"r{n}",
               "scope": "fulltext_complete", "status": "open"} for n in (1, 2)]
    try:
        for n in (1, 2):
            repo.ensure_verification_pair(claim_id=f"c{n}", ref_id=f"r{n}", scope="fulltext_complete")
            request = {
                "logical_request_id": f"q{n}", "claim_id": f"c{n}", "ref_id": f"r{n}",
                "scope": "fulltext_complete", "candidate_cycle": 1, "stage": "explanation_evidence",
                **{name: "a" * 64 for name in (
                    "payload_hash", "source_hash", "context_hash", "retrieval_hash",
                    "prompt_hash", "model_hash", "policy_hash",
                )}, "created_at": "2026-10-22T00:00:00Z",
            }
            attempt = {
                "dispatch_attempt_id": f"a{n}", "logical_request_id": f"q{n}",
                "provider_id": "synthetic", "model_id": "synthetic-model",
                "credential_id": "synthetic:credentialless", "lane_id": "synthetic-lane",
                "credential_cursor": 0, "model_draw_index": 0,
                "selection_hash": "b" * 64, "pacing_hash": "c" * 64,
                "global_interval_ms": 0, "model_interval_ms": 0,
                "queued_at": "2026-10-22T00:00:00Z", "leased_at": "2026-10-22T00:00:00Z",
                "created_at": "2026-10-22T00:00:00Z",
            }
            for table, row in (("llm_logical_requests", request), ("llm_dispatch_attempts", attempt)):
                repo._conn.execute(
                    f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
                    tuple(row.values()),
                )
            repo._conn.execute("INSERT INTO llm_dispatch_leases VALUES (?,?,'live',?)",
                               (f"q{n}", f"a{n}", "2026-10-22T00:00:00Z"))
        assert not any(pair["in_progress"] for pair in desktop_projection._verification_pair_views(repo, states))
        repo._conn.commit()
        before = load_run_overview(str(tmp_path))
        repo._conn.execute("INSERT INTO llm_dispatch_events VALUES ('e1','q1','a1','started',?)",
                           ("2026-10-22T00:00:01Z",))
        repo._conn.commit()
        after = load_run_overview(str(tmp_path))
        assert after["verification_activity_revision"] > before["verification_activity_revision"]
        assert after["progress_counts"] == before["progress_counts"]
        assert after["phase_progress"] == before["phase_progress"]
        pairs = desktop_projection._verification_pair_views(repo, states)
        assert [pair["in_progress"] for pair in pairs] == [True, False]
        assert pairs[0]["status"] == "open" and pairs[0]["jury1_outcome"] is None
        assert not desktop_projection._verification_pair_views(repo, states[:1], ref_ids=["r2"])[0]["in_progress"]
        # Even a stale live lease cannot paint a completed call as still active.
        repo._conn.execute("INSERT INTO llm_dispatch_events VALUES ('e2','q1','a1','completed',?)",
                           ("2026-10-22T00:00:02Z",))
        assert not any(pair["in_progress"] for pair in desktop_projection._verification_pair_views(repo, states))
    finally:
        repo.close()


def _append_accepted_pair(
    repo, *, ref_id: str, claim_id: str, jury2_answer: bool | None = True,
    resolution: str = "jury2_accepted", assurance: str = "passed",
    status: str = "accepted",
    candidate_id: str | None = None, candidate_cycle: int = 1,
    terminalize: bool = True, jury2_reason: str = "verified",
    explanation_fields: dict | None = None, outcome: str = "supports",
) -> None:
    scope = "fulltext_complete"
    candidate_id = candidate_id or f"candidate-{ref_id}"
    source_hash = _ledger_hash(f"source-{ref_id}")
    context_hash = _ledger_hash(f"context-{ref_id}")
    retrieval_hash = _ledger_hash(f"retrieval-{ref_id}")
    model_hash = _ledger_hash(f"model-{ref_id}")
    policy_hash = _ledger_hash(f"policy-{ref_id}")
    evidence_text = "Quoted source evidence."

    origin_payload = {
        "source_spans": [{"span_id": f"span-{ref_id}", "text": evidence_text}],
        "source_hash": source_hash,
        "cited_source_mode": "full_text",
        "claim": f"Claim {ref_id}",
        "claim_context": "Manuscript context.",
        "citation_marker": "[1]",
        "task": {"task_id": "explanation_evidence", "instructions": "Explain."},
        "determined_outcome": "supports",
    }
    origin = {
        "logical_request_id": f"request-{candidate_id}",
        "claim_id": claim_id,
        "ref_id": ref_id,
        "scope": scope,
        "candidate_id": None,
        "candidate_cycle": candidate_cycle,
        "stage": "explanation_evidence",
        "payload": origin_payload,
        "payload_hash": payload_fingerprint(
            origin_payload, version=FINGERPRINT_VERSION_V2,
        ),
        "source_hash": source_hash,
        "context_hash": context_hash,
        "retrieval_hash": retrieval_hash,
        "model_hash": model_hash,
        "policy_hash": policy_hash,
    }
    origin["prompt_hash"] = provider_prompt_fingerprint(
        JURY1_SYSTEM_PROMPT,
        json.dumps(origin_payload, ensure_ascii=False, separators=(",", ":")).encode(),
    )

    record = {
        "outcome": outcome,
        "explanation": "The source states the claim.",
        "evidence": [evidence_text],
        "outcome_fields": {
            "claim_hash": _ledger_hash(f"claim-{ref_id}"),
            "source_hash": source_hash,
            "supported_part": f"Claim {ref_id}",
            "incompatible_proposition": None,
            "reason": None,
        },
        "grounded": [{
            "text": evidence_text,
            "span_id": f"span-{ref_id}",
            "raw_start": 0,
            "raw_end": len(evidence_text),
            "source_hash": source_hash,
            "match_mode": "exact_raw",
            "score": 1.0,
        }],
        "source_hash": source_hash,
        "context_hash": context_hash,
        "retrieval_hash": retrieval_hash,
        "prompt_hash": origin["prompt_hash"],
        "model_hash": model_hash,
        "policy_hash": policy_hash,
    }
    if explanation_fields is not None:
        record["explanation_fields"] = explanation_fields
    record["fingerprint"] = candidate_fingerprint(
        outcome=record["outcome"],
        evidence=tuple(record["evidence"]),
        outcome_fields=record["outcome_fields"],
        grounded=tuple({
            name: item[name]
            for name in ("span_id", "raw_start", "raw_end", "text", "source_hash")
        } for item in record["grounded"]),
        version=FINGERPRINT_VERSION_V2,
    )

    repo.ensure_verification_pair(claim_id=claim_id, ref_id=ref_id, scope=scope)
    adapter = repo.claim_evidence_adapter()
    adapter.append_logical_request(origin)
    adapter.append_candidate(
        candidate_id=candidate_id,
        claim_id=claim_id,
        ref_id=ref_id,
        scope=scope,
        candidate_cycle=candidate_cycle,
        origin_logical_request_id=origin["logical_request_id"],
        record=record,
    )
    jury2_payload = {
        "claim": "The manuscript claim [1].",
        "citation_marker": "[1]",
        "passages": [{"id": "p1", "text": evidence_text}],
    }
    jury2_request = {
        **origin,
        "logical_request_id": f"jury2-{candidate_id}",
        "candidate_id": candidate_id,
        "stage": "jury2",
        "payload": jury2_payload,
        "payload_hash": payload_fingerprint(
            jury2_payload, version=FINGERPRINT_VERSION_V2,
        ),
    }
    jury2_request["prompt_hash"] = provider_prompt_fingerprint(
        JURY2_SYSTEM_PROMPT,
        json.dumps(jury2_payload, ensure_ascii=False, separators=(",", ":")).encode(),
    )
    adapter.append_logical_request(jury2_request)
    adapter.append_candidate_event(
        event_id=f"{candidate_id}:guard",
        candidate_id=candidate_id,
        event_type="guard_accepted",
        payload={"guard_result": {"accepted": True}, "cause": None},
    )
    if jury2_answer is not None:
        adapter.append_candidate_event(
            event_id=f"{candidate_id}:jury2",
            candidate_id=candidate_id,
            event_type="jury2_yes" if jury2_answer else "jury2_no",
            payload={
                "answer": jury2_answer,
                "passages": [{
                    "id": "p1",
                    "fits_claim": jury2_answer,
                    "reason": jury2_reason if jury2_answer else "not established",
                    "provider_confidence": None,
                }],
                "logical_request_id": jury2_request["logical_request_id"],
                "jury2_payload_hash": jury2_request["payload_hash"],
            },
        )
    if not terminalize:
        return
    adapter.append_candidate_event(
        event_id=f"{candidate_id}:terminal",
        candidate_id=candidate_id,
        event_type="terminal",
        payload={"resolution": resolution, "assurance": assurance},
    )
    assert repo.claim_verification_pair_terminal(
        claim_id=claim_id,
        ref_id=ref_id,
        scope=scope,
        status=status,
        outcome=outcome,
        cause=resolution,
        call_id=candidate_id,
    )


def test_run_snapshot_and_history_are_read_only_and_isolate_corrupt_runs(tmp_path):
    root = tmp_path / "runs"
    good = root / "good"
    repo = _repo(good, "good")
    try:
        ref = _make_reference(1, "Doe. Example paper. Journal (2020).")
        ref["id"] = "r1"
        repo.replace_parse_payload(claims=[], references=[ref], citations=[])
        repo.set_run_setting("references_only", True)
        session_id = repo.start_session(pid=123, host="test-host")
        with repo._conn:
            repo._conn.execute(
                "UPDATE run_sessions SET heartbeat_at=? WHERE session_id=?",
                ("2000-01-01T00:00:00+00:00", session_id),
            )
    finally:
        repo.close()
    bad = root / "bad"
    bad.mkdir()
    (bad / "run.sqlite").write_text("not sqlite", encoding="utf-8")
    (good / "report.preview.html").write_text("<html></html>", encoding="utf-8")

    snapshot = load_run_snapshot(str(good))
    summaries = discover_run_summaries(str(root))

    assert snapshot["run_id"] == "good"
    assert snapshot["input"] == {"label": "example.pdf", "path": "/papers/example.pdf"}
    assert snapshot["action_required"] is False
    assert snapshot["references_only"] is True
    assert snapshot["source_inventory"][0]["ref_id"] == "r1"
    good_summary = next(row for row in summaries if row.get("available"))
    bad_summary = next(row for row in summaries if not row.get("available"))
    assert good_summary["source_counts"] == {
        "resolved": 0, "fulltext": 0, "abstract": 0, "none": 0, "unresolved": 1,
    }
    assert good_summary["verification_counts"] == {
        "total": 0, "open": 0, "outcomes": {},
    }
    assert good_summary["report_html_present"] is True
    assert good_summary["report_html_path"] == str(good / "report.preview.html")
    assert good_summary["crash_recoverable"] is True
    assert good_summary["references_only"] is True
    assert any(not row["available"] and row["run_dir"] == str(bad.resolve()) for row in summaries)
    assert load_run_summary(str(good)) == good_summary
    assert load_run_summary(str(bad)) == bad_summary
    assert (good / "run.sqlite").is_file()


def test_history_summary_projects_pending_parse_review_count(tmp_path):
    repo = _repo(tmp_path, "parse-review-summary")
    try:
        reference = _make_reference(1, "Smith. Example title. Journal (2020).")
        reference["id"] = "r1"
        repo.replace_parse_payload(claims=[], references=[reference], citations=[])
        repo.create_manual_parse_review(
            task_id="review-1", review_kind="reference_identity_review",
            target_id="r1", instructions="Review the reference identity.",
        )
        repo.update_run_phase("parse")
        repo.update_run_status("paused")
    finally:
        repo.close()

    summary = load_run_summary(str(tmp_path))

    assert summary["available"] is True
    assert summary["phase"] == "parse"
    assert summary["run_status"] == "paused"
    assert summary["action_required"] is True
    assert summary["parse_review_pending"] == 1


def test_source_page_and_snapshot_name_refs_with_pending_parse_review(tmp_path):
    repo = _repo(tmp_path, "parse-review-refs")
    try:
        references = []
        for number in (1, 2):
            reference = _make_reference(number, f"Smith. Title {number}. Journal (2020).")
            reference["id"] = f"r{number}"
            references.append(reference)
        repo.replace_parse_payload(claims=[], references=references, citations=[])
        repo.create_manual_parse_review(
            task_id="review-1", review_kind="reference_identity_review",
            target_id="r2", instructions="Review the reference identity.",
        )
        repo.update_run_phase("parse")
        repo.update_run_status("paused")
    finally:
        repo.close()

    page = load_source_page(str(tmp_path), offset=0, limit=2)
    snapshot = load_run_snapshot(str(tmp_path), include_fetch_attempts=False)

    assert page["parse_review_ref_ids"] == ["r2"]
    assert snapshot["parse_review_ref_ids"] == ["r2"]
    assert snapshot["parse_review_pending"] == 1
    assert load_source_page(str(tmp_path), offset=0, limit=1)["parse_review_ref_ids"] == []


def test_history_classifies_only_explicit_schema_rejections(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    (root / "old").mkdir(parents=True)
    (root / "old" / "run.sqlite").touch()
    (root / "broken").mkdir()
    (root / "broken" / "run.sqlite").touch()

    def load(run_dir):
        if run_dir.endswith("old"):
            raise RuntimeError("database schema version 106 is unsupported (current: 109)")
        raise sqlite3.DatabaseError("not a database")

    monkeypatch.setattr(desktop_projection, "load_run_snapshot", load)
    rows = {Path(row["run_dir"]).name: row for row in discover_run_summaries(str(root))}
    assert rows["old"]["unavailable_reason"] == "incompatible_schema"
    assert rows["broken"]["unavailable_reason"] == "unavailable"


def test_history_keeps_saved_reports_when_the_database_is_missing_or_unreadable(tmp_path):
    root = tmp_path / "runs"
    for name in ("report-only", "broken-database"):
        run = root / name
        run.mkdir(parents=True)
        (run / "report.html").write_text("<html>Saved historical report</html>", encoding="utf-8")
    broken_db = root / "broken-database" / "run.sqlite"
    broken_db.write_bytes(b"not a sqlite database")

    inventories = (
        desktop_projection.discover_run_briefs(str(root)),
        discover_run_summaries(str(root)),
        desktop_projection.load_history_page(str(root), offset=0, limit=10)["rows"],
    )
    for rows in inventories:
        assert {Path(row["run_dir"]).name for row in rows} == {"report-only", "broken-database"}
        for row in rows:
            assert row["available"] is False
            assert row["report_html_present"] is True
            assert Path(row["report_html_path"]) == Path(row["run_dir"]) / "report.html"
    assert broken_db.read_bytes() == b"not a sqlite database"
    assert not (root / "report-only" / "run.sqlite").exists()


def test_cache_inventory_lists_only_reusable_parsed_texts(tmp_path, monkeypatch):
    state = tmp_path / "state"
    run = tmp_path / "runs" / "one"
    environ = {content_store.ENV_STATE_DIR: str(state)}
    monkeypatch.setenv(content_store.ENV_STATE_DIR, str(state))
    ref = {"doi": "10.1000/example", "title": "Example", "year": 2020, "ay_surname": "Doe"}
    content_store.record_parsed_text(
        str(run), ref, "abstract", "fixture", "abstract body",
    )
    inventory = load_cache_inventory(str(run), environ=environ)

    assert inventory["available"] is True
    assert inventory["totals"]["works"] == 1
    assert inventory["totals"]["reusable"] == 1
    assert inventory["items"][0]["availability"] == "abstract"
    assert inventory["items"][0]["contents"][0]["file_present"] is True
    assert "source_ref" not in inventory["items"][0]["contents"][0]


@pytest.mark.parametrize("recorded_title", [None, "Non identificato", "2025", "ISBN: 978-0-674-00360-6"])
def test_cache_inventory_uses_citation_label_without_rewriting_recorded_title(
    tmp_path, monkeypatch, recorded_title,
):
    state = tmp_path / "state"
    run = tmp_path / "runs" / "one"
    environ = {content_store.ENV_STATE_DIR: str(state)}
    monkeypatch.setenv(content_store.ENV_STATE_DIR, str(state))
    ref = {
        "title": recorded_title, "year": 1990, "isbn": "978-0-674-00360-6",
        "raw_entry": "Bruner J. Acts of Meaning: Four Lectures on Mind and Culture. 1990.",
    }
    content_store.record_parsed_text(str(run), ref, "fulltext", "user", "The supplied book text.")

    inventory = load_cache_inventory(str(run), environ=environ)

    assert "acts of meaning" in inventory["items"][0]["title"].lower()
    store_db = Path(content_store.storage_root(str(run), environ)) / content_store.DB_FILENAME
    with sqlite3.connect(store_db.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        assert conn.execute("SELECT title FROM works").fetchone()[0] == recorded_title


def test_jury1_outcome_is_projected_only_for_a_valid_jury2_acceptance():
    state = {
        "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
        "status": "accepted", "terminal_outcome": "supports",
        "terminal_cause": "jury2_accepted", "winner_call_id": "winner",
    }
    candidate = {
        "candidate_id": "winner", "claim_id": "c1", "ref_id": "r1",
        "scope": "fulltext_complete", "outcome": "supports",
        "grounded": [{"text": "evidence"}], "evidence": ["evidence"],
    }
    event = {
        "candidate_id": "winner", "event_type": "terminal",
        "payload": {"resolution": "jury2_accepted", "assurance": "passed"},
    }
    raw = {"pair_states": [state], "candidates": [candidate], "candidate_events": [event]}

    assert _accepted_jury1_outcomes(raw) == {
        ("c1", "r1", "fulltext_complete"): "supports",
    }
    raw["pair_states"][0]["status"] = "open"
    assert _accepted_jury1_outcomes(raw) == {}


def test_phase_progress_uses_only_durable_phase_and_counts():
    assert _phase_progress({"phase": "parse"}) == 0
    assert _phase_progress({"phase": "resolve", "progress_counts": {
        "sources_total": 2, "resolve_completed": 1,
    }}) == 19
    assert _phase_progress({"phase": "fetch", "progress_counts": {
        "sources_total": 2, "fetch_completed": 1,
    }}) == 52
    assert _phase_progress({"phase": "verify", "progress_counts": {
        "verify_total": 2, "verify_completed": 1,
    }}) == 85
    assert _phase_progress({"phase": "done", "run_status": "completed"}) == 100


def test_progress_counts_use_distinct_durable_fetch_conclusions_and_actual_pairs():
    repo = SimpleNamespace(
        effective_parse_payload=lambda: {"citations": [
            {"claim_id": "c1", "ref_id": "r1"},
            {"claim_id": "c1", "ref_id": "r1"},
            {"claim_id": "c2", "ref_id": "r2"},
        ]},
        list_integrity_unit_completions=lambda group: [
            {"unit_id": "r1", "payload": {"ref_id": "r1", "status": "not_found"}},
            {"unit_id": "r1#2", "payload": {"ref_id": "r1", "status": "stored"}},
            {"unit_id": "r2", "payload": {"ref_id": "r2", "status": "failed"}},
            {"unit_id": "not-in-inventory", "payload": {"ref_id": "not-in-inventory"}},
            {"unit_id": "r3#2", "payload": {"ref_id": "r3"}},
        ] if group == "fetch_auto" else [],
    )
    references = [
        {"ref_id": "r1", "resolve": {}},
        {"ref_id": "r2", "resolve": None},
        {"ref_id": "r3", "resolve": {}},
    ]
    pairs = [{"status": "accepted"}, {"status": "open"}]

    assert _progress_counts(repo, references, pairs) == {
        "sources_total": 3,
        "resolve_completed": 2,
        "fetch_completed": 2,
        "citation_pairs_total": 2,
        "verify_total": 2,
        "verify_completed": 1,
    }


def test_snapshot_exposes_durable_progress_counts(tmp_path):
    repo = _repo(tmp_path, "progress")
    try:
        refs = []
        for number in (1, 2):
            ref = _make_reference(number, f"Doe. Source {number}. Journal (2020).")
            ref["id"] = f"r{number}"
            refs.append(ref)
        repo.replace_parse_payload(
            claims=[{"id": "c1", "sentence": "A claim.", "marker_raw": "[1]"}],
            references=refs,
            citations=[{"claim_id": "c1", "ref_id": "r1"}],
        )
        repo.append_integrity_unit_completion(
            "fetch_auto", "r1", {"ref_id": "r1", "status": "not_found"},
        )
        repo.ensure_verification_pair(claim_id="c1", ref_id="r1", scope="fulltext_complete")
    finally:
        repo.close()

    snapshot = load_run_snapshot(str(tmp_path))

    assert snapshot["progress_counts"] == {
        "sources_total": 2,
        "resolve_completed": 0,
        "fetch_completed": 1,
        "citation_pairs_total": 1,
        "verify_total": 1,
        "verify_completed": 0,
    }


def test_run_overview_matches_full_snapshot_without_projecting_inventory(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "overview")
    try:
        refs = []
        for number in (1, 2, 3):
            ref = _make_reference(number, f"Doe. Source {number}. Journal (2020).")
            ref["id"] = f"r{number}"
            refs.append(ref)
        repo.replace_parse_payload(
            claims=[{"id": "c1", "sentence": "Claim one.", "marker_raw": "[1]"}],
            references=refs,
            citations=[{"claim_id": "c1", "ref_id": "r1"}],
        )
        repo.upsert_resolve_result("r1", {"status": "resolved", "via": "fixture"})
        repo.append_integrity_unit_completion(
            "fetch_auto", "r1", {"ref_id": "r1", "status": "not_found"},
        )
        repo.ensure_verification_pair(
            claim_id="c1", ref_id="r1", scope="fulltext_complete",
        )
    finally:
        repo.close()

    snapshot = load_run_snapshot(str(tmp_path))

    def unexpected_projection(*_args, **_kwargs):
        raise AssertionError("run overview must use durable aggregates only")

    monkeypatch.setattr(desktop_projection, "build_source_inventory", unexpected_projection)
    monkeypatch.setattr(RunRepository, "list_references", unexpected_projection)
    monkeypatch.setattr(RunRepository, "verification_pair_state_payloads", unexpected_projection)

    overview = load_run_overview(str(tmp_path))

    for key in (
        "run_dir", "run_id", "phase", "active", "paused", "action_required",
        "fetch_paused", "references_only", "run_status", "input", "accuracy",
        "progress_counts", "phase_progress",
    ):
        assert overview[key] == snapshot[key]
    assert overview["updated_at"]
    assert "source_inventory" not in overview
    assert "verification_pairs" not in overview


def test_run_projections_classify_exclusive_pending_identity_reviews(tmp_path, monkeypatch):
    pending_by_run = {
        "none": [],
        "identity": [
            SimpleNamespace(task_kind="source_identity_attestation", slot="verify"),
            SimpleNamespace(task_kind="source_identity_attestation", slot="verify"),
        ],
        "mixed": [
            SimpleNamespace(task_kind="source_identity_attestation", slot="verify"),
            SimpleNamespace(task_kind="fetch", slot="fetch"),
        ],
    }
    run_dirs = {}
    for run_id in pending_by_run:
        run_dir = tmp_path / run_id
        repo = _repo(run_dir, run_id)
        repo.close()
        run_dirs[run_id] = run_dir

    monkeypatch.setattr(
        RunRepository, "list_pending_tasks",
        lambda repo, **_kwargs: pending_by_run[repo.get_run().run_id],
    )
    monkeypatch.setattr(
        desktop_projection, "build_source_inventory",
        lambda *_args, **_kwargs: {"references": []},
    )

    for run_id, expected in (("none", False), ("identity", True), ("mixed", False)):
        projections = (
            load_run_brief(str(run_dirs[run_id])),
            load_run_snapshot(str(run_dirs[run_id])),
            load_run_overview(str(run_dirs[run_id])),
        )
        assert all(row["identity_review_only"] is expected for row in projections)


def test_source_pages_are_bounded_ordered_and_pair_scoped(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "pages")
    try:
        references = []
        claims = []
        citations = []
        for number in (4, 1, 5, 2, 3):
            ref = _make_reference(number, f"Doe. Source {number}. Journal (2020).")
            ref["id"] = f"r{number}"
            references.append(ref)
            claim_id = f"c{number}"
            claims.append({"id": claim_id, "sentence": f"Claim {number}.", "marker_raw": f"[{number}]"})
            citations.append({"claim_id": claim_id, "ref_id": f"r{number}"})
        repo.replace_parse_payload(claims=claims, references=references, citations=citations)
        for number in range(1, 6):
            repo.ensure_verification_pair(
                claim_id=f"c{number}", ref_id=f"r{number}",
                scope="fulltext_complete",
            )
    finally:
        repo.close()

    full = load_run_snapshot(str(tmp_path))
    expected_order = [item["ref_id"] for item in full["source_inventory"]]
    expected_pairs = full["verification_pairs"]
    resolver_calls = []
    pair_queries = []
    original_get_resolve_result = RunRepository.get_resolve_result
    original_pair_states = RunRepository.verification_pair_state_payloads

    def track_resolve(repo, ref_id):
        resolver_calls.append(ref_id)
        return original_get_resolve_result(repo, ref_id)

    def track_pairs(repo, *, ref_ids=None):
        pair_queries.append(ref_ids)
        return original_pair_states(repo, ref_ids=ref_ids)

    monkeypatch.setattr(RunRepository, "get_resolve_result", track_resolve)
    monkeypatch.setattr(RunRepository, "verification_pair_state_payloads", track_pairs)

    first = load_source_page(str(tmp_path), offset=0, limit=2)
    second = load_source_page(str(tmp_path), offset=2, limit=2)

    first_ids = [item["ref_id"] for item in first["source_inventory"]]
    second_ids = [item["ref_id"] for item in second["source_inventory"]]
    assert first["total"] == second["total"] == len(expected_order) == 5
    assert first_ids == expected_order[:2]
    assert second_ids == expected_order[2:4]
    assert not set(first_ids) & set(second_ids)
    assert resolver_calls == [*first_ids, *second_ids]
    assert pair_queries == [first_ids, second_ids]
    assert first["verification_pairs"] == [
        pair for pair in expected_pairs if pair["ref_id"] in set(first_ids)
    ]
    assert second["verification_pairs"] == [
        pair for pair in expected_pairs if pair["ref_id"] in set(second_ids)
    ]
    assert first["phase"] == full["phase"]


def test_source_page_keeps_accepted_verdict_projection_scoped(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "accepted-pages")
    try:
        references = []
        claims = []
        citations = []
        for number in (1, 2):
            ref = _make_reference(number, f"Doe. Source {number}. Journal (2020).")
            ref["id"] = f"r{number}"
            references.append(ref)
            claim_id = f"c{number}"
            claims.append({"id": claim_id, "sentence": f"Claim {number}.", "marker_raw": f"[{number}]"})
            citations.append({"claim_id": claim_id, "ref_id": f"r{number}"})
        repo.replace_parse_payload(claims=claims, references=references, citations=citations)
        _append_accepted_pair(repo, ref_id="r1", claim_id="c1")
        _append_accepted_pair(repo, ref_id="r2", claim_id="c2")
    finally:
        repo.close()

    full = load_run_snapshot(str(tmp_path))
    expected = next(pair for pair in full["verification_pairs"] if pair["ref_id"] == "r1")
    assert expected["jury1_outcome"] == "supports"
    scoped_reads = []
    original_scoped_read = RunRepository.verification_pair_projection_payloads

    def tracked_scoped_read(repo, *, ref_ids):
        scoped_reads.append(list(ref_ids))
        return original_scoped_read(repo, ref_ids=ref_ids)

    def forbidden_full_read(*_args, **_kwargs):
        raise AssertionError("a source page must not validate the full verification ledger")

    monkeypatch.setattr(
        RunRepository,
        "verification_pair_projection_payloads",
        tracked_scoped_read,
    )
    monkeypatch.setattr(RunRepository, "verification_raw_payloads", forbidden_full_read)

    page = load_source_page(str(tmp_path), offset=0, limit=1)

    assert [item["ref_id"] for item in page["source_inventory"]] == ["r1"]
    assert page["verification_pairs"] == [expected]
    assert scoped_reads == [["r1"]]

    detail = load_source_detail(str(tmp_path), "r1")

    assert detail is not None
    assert detail["verification_pairs"] == [{
        **expected,
        "claim_text": "Claim 1.",
        "citation_marker": "[1]",
        "current_text_availability": "unknown",
        "verification_basis": "full_text",
        "jury1_record": {
            "outcome": "supports",
            "explanation": "The source states the claim.",
            "supported_content": "Claim r1",
            "unsupported_content": None,
            "incompatible_proposition": None,
            "narrative_reason": None,
            "citation_role": None,
            "discrepancies": [],
            "diagnostics_status": None,
            "overclaim": False,
            "non_decidable_reason": None,
            "verification_basis": "full_text",
            "evidence": [{
                "quotation": "Quoted source evidence.",
                "source_text": "Quoted source evidence.",
                "raw_start": 0,
                "raw_end": len("Quoted source evidence."),
            }],
        },
        "jury2_record": {
            "result": "accepted", "reason": "p1: verified",
            "passages": [{"id": "p1", "fits_claim": True, "reason": "verified"}],
        },
    }]
    assert scoped_reads == [["r1"], ["r1"]]


def test_source_page_rejects_unbounded_or_invalid_limits(tmp_path):
    repo = _repo(tmp_path, "page-bounds")
    repo.close()

    for offset, limit in (
        (-1, 10), (True, 10), (1 << 63, 10), (0, 0), (0, 101), (0, True),
    ):
        try:
            load_source_page(str(tmp_path), offset=offset, limit=limit)
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid source page bounds: {offset}, {limit}")


def test_latest_brief_uses_durable_update_time_without_loading_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "runs"
    root.mkdir()
    older = root / "older"
    newer = root / "newer"
    for path, name, updated_at in (
        (older, "older", "2024-01-01T00:00:00+00:00"),
        (newer, "newer", "2025-01-01T00:00:00+00:00"),
    ):
        repo = _repo(path, name)
        try:
            with repo._conn:
                repo._conn.execute(
                    "UPDATE run SET updated_at=? WHERE run_id=?",
                    (updated_at, name),
                )
        finally:
            repo.close()

    # Directory mtimes deliberately point at a different "latest" run.
    os.utime(older, (2_000_000_000, 2_000_000_000))
    os.utime(newer, (1_000_000_000, 1_000_000_000))
    broken = root / "broken"
    broken.mkdir()
    (broken / "run.sqlite").write_text("not sqlite", encoding="utf-8")
    opened, closed = [], []
    original_close = RunRepository.close
    original_open_readonly = RunRepository.open_readonly

    def tracked_open_readonly(cls, run_dir):
        repo = original_open_readonly(run_dir)
        opened.append(repo)
        return repo

    def tracked_close(repo):
        closed.append(repo)
        original_close(repo)

    def unexpected_full_projection(*_args, **_kwargs):
        raise AssertionError("latest brief must not load source or pair snapshots")

    original_list_pending_tasks = RunRepository.list_pending_tasks

    def pending_tasks_for_latest(repo, *, slot=None):
        if repo._run_dir == str(newer.resolve()):
            return [SimpleNamespace(task_id="pending-fetch", task_kind="fetch", slot="fetch")]
        return original_list_pending_tasks(repo, slot=slot)

    monkeypatch.setattr(RunRepository, "close", tracked_close)
    monkeypatch.setattr(RunRepository, "open_readonly", classmethod(tracked_open_readonly))
    monkeypatch.setattr(RunRepository, "list_pending_tasks", pending_tasks_for_latest)
    monkeypatch.setattr(desktop_projection, "build_source_inventory", unexpected_full_projection)
    monkeypatch.setattr(
        RunRepository, "verification_pair_state_payloads", unexpected_full_projection,
    )

    briefs = discover_run_briefs(str(root))
    latest = load_latest_run_brief(str(root))
    direct = load_run_brief(str(newer))

    assert [row.get("run_id") for row in briefs[:2]] == ["newer", "older"]
    assert briefs[2]["available"] is False
    assert all("source_counts" not in row for row in briefs)
    assert all("verification_counts" not in row for row in briefs)
    assert latest is not None
    assert latest["run_id"] == "newer"
    assert latest["updated_at"] == "2025-01-01T00:00:00+00:00"
    assert latest["run_dir"] == str(newer.resolve())
    assert latest["action_required"] is True
    assert direct["completed"] is False
    assert direct["action_required"] is True
    assert direct["report_html_present"] is False
    # Every successful selector/brief read closes its own handle; failed
    # schema validation also closes the corrupt run's partially opened handle.
    assert opened and all(sum(item is repo for item in closed) == 1 for repo in opened)
    assert {repo._run_dir for repo in opened} == {str(older.resolve()), str(newer.resolve())}
    assert any(repo._run_dir == str(broken.resolve()) for repo in closed)


def test_source_detail_is_scoped_and_snapshot_can_omit_fetch_attempts(tmp_path, monkeypatch):
    repo = _repo(tmp_path, "detail")
    try:
        references = []
        for number in (1, 2):
            reference = _make_reference(
                number, f"Doe. Source {number}. Journal (2020).",
            )
            reference["id"] = f"r{number}"
            references.append(reference)
        repo.replace_parse_payload(
            claims=[
                {"id": "c1", "sentence": "Claim one.", "marker_raw": "[1]"},
                {"id": "c2", "sentence": "Claim two.", "marker_raw": "[2]"},
            ],
            references=references,
            citations=[
                {"claim_id": "c1", "ref_id": "r1"},
                {"claim_id": "c2", "ref_id": "r2"},
            ],
        )
        for ref_id in ("r1", "r2"):
            repo.append_fetch_attempt(
                ref_id, method="GET", url=f"https://example.test/{ref_id}",
                kind="fulltext", final_url=f"https://example.test/{ref_id}",
                status_code=200, content_type="text/plain", outcome="stored",
                origin="fixture",
            )
            repo.ensure_verification_pair(
                claim_id=f"c{ref_id[-1]}", ref_id=ref_id,
                scope="fulltext_complete",
            )
            text = f"Source bytes for {ref_id}."
            source_path = tmp_path / "sources" / f"{ref_id}.txt"
            source_path.parent.mkdir(exist_ok=True)
            source_path.write_text(text, encoding="utf-8")
            repo.store_source_text(
                source_text_id=f"source-{ref_id}", ref_id=ref_id,
                identity_key=f"fixture:{ref_id}", tier="fulltext", origin="fixture",
                stored_path=f"sources/{ref_id}.txt",
                sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                char_count=len(text), source_ref=f"https://example.test/{ref_id}",
                extraction_method="fixture",
            )
            if ref_id == "r1":
                source_path.write_text("tampered after admission", encoding="utf-8")
    finally:
        repo.close()

    queried_fetch_refs = []
    original_list_fetch_attempts = RunRepository.list_fetch_attempts

    def tracked_list_fetch_attempts(repo, ref_id):
        queried_fetch_refs.append(ref_id)
        return original_list_fetch_attempts(repo, ref_id)

    monkeypatch.setattr(
        RunRepository, "list_fetch_attempts", tracked_list_fetch_attempts,
    )

    detail = load_source_detail(str(tmp_path), "r1")
    snapshot = load_run_snapshot(str(tmp_path), include_fetch_attempts=False)

    assert detail is not None
    assert detail["parsed"]["ref_id"] == "r1"
    assert detail["resolved"] is None
    assert [item["ref_id"] for item in detail["fetch"]["attempts"]] == ["r1"]
    assert [item["ref_id"] for item in detail["fetch"]["sources"]] == ["r1"]
    assert detail["fetch"]["sources"][0]["available"] is False
    assert "hash mismatch" in detail["fetch"]["sources"][0]["availability_diagnostics"][0]
    assert [pair["ref_id"] for pair in detail["verification_pairs"]] == ["r1"]
    assert queried_fetch_refs == ["r1"]
    assert all(
        not item["fetch"]["attempts"] for item in snapshot["source_inventory"]
    )
    assert load_source_detail(str(tmp_path), "missing") is None


def test_source_detail_reports_only_this_refs_pending_parse_review(tmp_path):
    repo = _repo(tmp_path, "source-detail-parse-review")
    try:
        repo.replace_parse_payload(
            claims=[],
            references=[
                {"ref_id": "r1", "ref_number": 1, "raw_entry": "First source (2020).",
                 "title": "First source"},
                {"ref_id": "r2", "ref_number": 2, "raw_entry": "Second source (2021).",
                 "title": "Second source"},
            ],
            citations=[],
        )
        repo.create_manual_parse_review(
            task_id="identity-review", review_kind="reference_identity_review",
            target_id="r1", instructions="Correct the source identity.",
        )
    finally:
        repo.close()

    first = load_source_detail(str(tmp_path), "r1")
    second = load_source_detail(str(tmp_path), "r2")

    assert first["parse_review"] == [{"kind": "reference_identity_review"}]
    assert second["parse_review"] == []


def test_source_detail_keeps_open_and_jury2_off_pairs_honest(tmp_path):
    repo = _repo(tmp_path, "jury-status-detail")
    try:
        references = []
        claims = []
        citations = []
        for number in (1, 2, 3):
            reference = _make_reference(
                number, f"Doe. Source {number}. Journal (2020).",
            )
            reference["id"] = f"r{number}"
            references.append(reference)
            claims.append({
                "id": f"c{number}", "sentence": f"Claim {number}.",
                "marker_raw": f"[{number}]",
            })
            citations.append({"claim_id": f"c{number}", "ref_id": f"r{number}"})
        repo.replace_parse_payload(claims=claims, references=references, citations=citations)
        repo.ensure_verification_pair(
            claim_id="c1", ref_id="r1", scope="fulltext_complete",
        )
        _append_accepted_pair(
            repo, ref_id="r2", claim_id="c2", jury2_answer=None,
            resolution="jury2_off", assurance="not_evaluated",
        )
        _append_accepted_pair(
            repo, ref_id="r3", claim_id="c3", jury2_answer=False,
            resolution="jury2_rejected_nonbinding", assurance="contested",
            status="uncertain",
        )
    finally:
        repo.close()

    open_detail = load_source_detail(str(tmp_path), "r1")
    off_detail = load_source_detail(str(tmp_path), "r2")
    rejected_detail = load_source_detail(str(tmp_path), "r3")

    assert open_detail is not None
    assert open_detail["verification_pairs"][0]["jury1_record"] is None
    assert open_detail["verification_pairs"][0]["jury2_record"] == {
        "result": "pending", "reason": None, "passages": [],
    }
    assert off_detail is not None
    off_pair = off_detail["verification_pairs"][0]
    assert off_pair["jury1_record"]["outcome"] == "supports"
    assert off_pair["jury2_record"] == {
        "result": "not_evaluated", "reason": None, "passages": [],
    }
    assert rejected_detail is not None
    rejected_pair = rejected_detail["verification_pairs"][0]
    assert [detail["verification_pairs"][0]["accepted_despite_refusal"]
            for detail in (open_detail, off_detail, rejected_detail)] == [False, False, True]
    assert rejected_pair["jury2_record"] == {
        "result": "rejected", "reason": "p1: not established",
        "passages": [{
            "id": "p1", "fits_claim": False, "reason": "not established",
        }],
    }


def test_source_detail_does_not_borrow_jury2_yes_from_another_candidate(tmp_path):
    repo = _repo(tmp_path, "winner-bound-jury-detail")
    try:
        reference = _make_reference(1, "Doe. Source. Journal (2020).")
        reference["id"] = "r1"
        repo.replace_parse_payload(
            claims=[{"id": "c1", "sentence": "Claim one.", "marker_raw": "[1]"}],
            references=[reference],
            citations=[{"claim_id": "c1", "ref_id": "r1"}],
        )
        _append_accepted_pair(
            repo, ref_id="r1", claim_id="c1", candidate_id="other-candidate",
            candidate_cycle=1, terminalize=False,
            jury2_reason="Acceptance from another candidate.",
        )
        _append_accepted_pair(
            repo, ref_id="r1", claim_id="c1", candidate_id="selected-winner",
            candidate_cycle=2, jury2_answer=None,
        )
    finally:
        repo.close()

    detail = load_source_detail(str(tmp_path), "r1")

    assert detail is not None
    pair = detail["verification_pairs"][0]
    assert pair["status"] == "accepted"
    assert pair["terminal_cause"] == "jury2_accepted"
    assert pair["winner_call_id"] == "selected-winner"
    assert pair["jury1_record"]["explanation"] == "The source states the claim."
    assert pair["jury1_record"]["citation_role"] is None
    assert pair["jury1_record"]["discrepancies"] == []
    assert pair["jury1_record"]["diagnostics_status"] is None
    assert pair["jury2_record"] == {"result": "pending", "reason": None, "passages": []}


def test_source_detail_carries_jury1_descriptive_diagnostics(tmp_path):
    repo = _repo(tmp_path, "jury1-diagnostics-detail")
    try:
        reference = _make_reference(1, "Doe. Source. Journal (2020).")
        reference["id"] = "r1"
        repo.replace_parse_payload(
            claims=[{"id": "c1", "sentence": "Claim one.", "marker_raw": "[1]"}],
            references=[reference],
            citations=[{"claim_id": "c1", "ref_id": "r1"}],
        )
        _append_accepted_pair(
            repo, ref_id="r1", claim_id="c1",
            explanation_fields={
                "unsupported_content": None,
                "narrative_reason": None,
                "citation_role": "premise",
            },
        )
    finally:
        repo.close()

    detail = load_source_detail(str(tmp_path), "r1")

    assert detail is not None
    record = detail["verification_pairs"][0]["jury1_record"]
    assert record["citation_role"] == "premise"
    assert record["discrepancies"] == []
    assert record["diagnostics_status"] is None


def test_source_detail_carries_the_overclaim_name_of_a_partial(tmp_path):
    repo = _repo(tmp_path, "jury1-overclaim-detail")
    try:
        reference = _make_reference(1, "Doe. Source. Journal (2020).")
        reference["id"] = "r1"
        repo.replace_parse_payload(
            claims=[{"id": "c1", "sentence": "Claim one.", "marker_raw": "[1]"}],
            references=[reference],
            citations=[{"claim_id": "c1", "ref_id": "r1"}],
        )
        _append_accepted_pair(
            repo, ref_id="r1", claim_id="c1", outcome="partial",
            explanation_fields={
                "unsupported_content": None,
                "narrative_reason": None,
                "overclaim": True,
            },
        )
    finally:
        repo.close()

    pair = load_source_detail(str(tmp_path), "r1")["verification_pairs"][0]

    assert pair["jury1_outcome"] == "partial"
    assert pair["jury1_record"]["overclaim"] is True


def test_the_sources_table_page_names_an_overclaim_and_still_records_partial(tmp_path):
    from core.app.commands.desktop import _reference_rows

    repo = _repo(tmp_path, "overclaim-page")
    try:
        references = [_make_reference(n, "Doe. Source. Journal (2020).") for n in (1, 2)]
        for number, reference in enumerate(references, 1):
            reference["id"] = f"r{number}"
        repo.replace_parse_payload(
            claims=[{"id": f"c{n}", "sentence": f"Claim {n}.", "marker_raw": f"[{n}]"} for n in (1, 2)],
            references=references,
            citations=[{"claim_id": f"c{n}", "ref_id": f"r{n}"} for n in (1, 2)],
        )
        for number, explained in (("1", {"overclaim": True}), ("2", {})):
            _append_accepted_pair(
                repo, ref_id=f"r{number}", claim_id=f"c{number}", outcome="partial",
                explanation_fields={
                    "unsupported_content": "The broader population.",
                    "narrative_reason": "The source studied adults only.", **explained,
                },
            )
    finally:
        repo.close()

    rows = _reference_rows(load_source_page(str(tmp_path), offset=0, limit=10), include_details=False)
    assert [(row["result"], row["partial_names"]) for row in rows] == [
        ("Jury1: partial", ["overclaim"]), ("Jury1: partial", ["partial"]),
    ]


def test_an_overclaim_jury2_did_not_settle_is_not_named_as_a_verdict():
    from core.app.desktop_verification_records import partial_outcome_names

    def pair(cause, outcome="partial", overclaim=True):
        return {"terminal_outcome": outcome, "terminal_cause": cause, "overclaim": overclaim}

    assert partial_outcome_names([
        pair("jury2_technical"), pair("jury2_provider_uncertain"), pair("jury2_accepted", "related"),
    ]) == []
    assert partial_outcome_names([
        pair("jury2_technical"), pair("jury2_accepted", overclaim=False),
    ]) == ["partial"]
    assert partial_outcome_names([
        pair("jury2_accepted"), pair("jury2_accepted", overclaim=False),
    ]) == ["overclaim", "partial"]


def _report_comparison_run(tmp_path):
    """Four cited pairs: credited, Jury 2 contested, two never verified; r4 not found."""
    repo = _repo(tmp_path, "history-matches-report")
    try:
        references, claims, citations = [], [], []
        for number in (1, 2, 3, 4):
            reference = _make_reference(number, f"Doe. Source {number}. Journal (2020).")
            reference["id"] = f"r{number}"
            references.append(reference)
            claims.append({
                "id": f"c{number}", "sentence": f"Claim {number}.",
                "marker_raw": f"[{number}]",
            })
            citations.append({"claim_id": f"c{number}", "ref_id": f"r{number}"})
        repo.replace_parse_payload(claims=claims, references=references, citations=citations)
        # r3 is resolved but not accepted: neither side counts it as matched.
        for number, tag in ((1, "verified"), (2, "weakly_verified"), (3, "weak_metadata_match")):
            repo.upsert_resolve_result(f"r{number}", {
                "status": "resolved", "via": "fixture", "reference_status_tag": tag})
        repo.upsert_resolve_result("r4", {"status": "not_found", "via": "fixture"})
        _append_accepted_pair(repo, ref_id="r1", claim_id="c1")
        _append_accepted_pair(
            repo, ref_id="r2", claim_id="c2", jury2_answer=False,
            resolution="jury2_rejected_nonbinding", assurance="contested",
            status="uncertain",
        )
    finally:
        repo.close()


def test_history_summary_counts_pairs_and_sources_as_the_report_does(tmp_path):
    """B13-01/02/04: History reads the report's pairs and existence buckets."""
    _report_comparison_run(tmp_path)

    summary = load_run_summary(str(tmp_path))

    # Every cited pair counts, as in the report: two were never verified, and the
    # Supports accepted although Jury 2 refused its passages credits the claim.
    assert summary["verification_counts"] == {
        "total": 4, "open": 2, "outcomes": {"supports": 2},
    }
    # Only an accepted source is matched; the weak and the not-found ones are not.
    assert summary["source_counts"] == {
        "resolved": 2, "fulltext": 0, "abstract": 0, "none": 2, "unresolved": 2,
    }


def test_history_counts_a_not_accepted_record_once_apart_from_its_text():
    from core.app.desktop_progress import source_counts

    def row(tag):
        return {"resolve": {"status": "resolved", "reference_status_tag": tag}, "parsed": {},
                "fetch": {"tier": "fulltext"}}

    assert source_counts([row("verified"), row("weak_metadata_match")]) == {
        "resolved": 1, "fulltext": 1, "abstract": 0, "none": 0, "unresolved": 1}


def test_sources_table_history_and_report_agree_on_the_same_run(tmp_path, monkeypatch):
    """B13-01..04: the Sources table and History say what the report says."""
    import core.report.io as report_io
    from core.app.commands.desktop import _reference_rows
    from core.gui.desktop import load_translations
    from core.gui.history.detail_data import history_result_text
    from core.gui.presentation.source_outcomes import source_outcome_counts
    from core.gui.sources.outcomes import parse_result_outcomes, worst_outcome
    from core.report import render
    from core.report.io import load_run_projection
    from core.report.verification_projection import select_verification_pair_rows

    _report_comparison_run(tmp_path)
    # The fixture ledger records no provider dispatches: the call metrics are
    # projected without them, every verdict fact is the real ledger.
    llm_metrics = report_io.project_llm_metrics
    monkeypatch.setattr(
        report_io, "project_llm_metrics",
        lambda _requests, _attempts, _events, _candidates, _candidate_events, states, rejections=():
            llm_metrics((), (), (), (), (), states, rejections),
    )
    _markdown, report = render(str(tmp_path))
    report_rows = {
        row["ref_id"]: row
        for row in select_verification_pair_rows(
            load_run_projection(str(tmp_path))["verification_projection"]
        )
    }
    history = load_run_summary(str(tmp_path))
    table = {row["ref_id"]: row for row in _reference_rows(
        load_run_snapshot(str(tmp_path)), include_details=False,
    )}

    # Pairs: History counts what the report counts, and credits what it credits.
    counts = history["verification_counts"]
    assert counts["total"] == report["pairs_total"] == 4
    assert counts["outcomes"]["supports"] == report["pairs_crediting_positive"] == 2
    for language in ("en", "it"):
        text = load_translations(language)
        assert history_result_text(history, text) == text[
            "history_result_supported"
        ].format(count=2, total=4)
    # Sources: only the report's resolved sources are matched, every other one is apart.
    assert history["source_counts"]["resolved"] == report["references_resolved"] == 2
    assert (report["references_unverified"], report["references_not_found"]) == (1, 1)
    assert history["source_counts"]["unresolved"] == 2
    # The table: both supports credit the claim, the one Jury 2 refused included.
    assert report_rows["r1"]["crediting"] is True
    assert report_rows["r2"]["assurance"] == "contested"
    assert report_rows["r2"]["crediting"] is True
    cell = {ref: worst_outcome(parse_result_outcomes(row["result"])[0]) for ref, row in table.items()}
    assert cell == {"r1": "supports", "r2": "supports", "r3": None, "r4": None}
    assert source_outcome_counts(table.values())["supports"] == 2
    for language in ("en", "it"):
        text = load_translations(language)
        assert text["source_outcome_uncertain"] == text["claim_status_uncertain"]


# Only the projected outcome, terminal flag and crediting drive the count; the
# ids name the terminal each row stands for.
@pytest.mark.parametrize(("row", "expected"), [
    pytest.param(
        {"operational_terminal": True, "semantic_outcome": "supports", "crediting": True},
        {"total": 1, "open": 0, "outcomes": {"supports": 1}}, id="jury2_accepted"),
    pytest.param(
        {"operational_terminal": True, "semantic_outcome": "supports", "crediting": False},
        {"total": 1, "open": 0, "outcomes": {"uncertain": 1}}, id="supports_without_credit"),
    pytest.param(
        {"operational_terminal": True, "semantic_outcome": "contradicts", "crediting": False},
        {"total": 1, "open": 0, "outcomes": {"contradicts": 1}},
        id="jury2_rejected_nonbinding"),
    *(pytest.param(
        {"operational_terminal": True, "semantic_outcome": outcome, "crediting": False,
         "assurance": assurance},
        {"total": 1, "open": 0, "outcomes": {"uncertain": 1}}, id=f"{assurance}_{outcome}")
      for assurance in ("pertinence_unchecked", "pertinence_uncertain")
      for outcome in ("supports", "partial", "contradicts")),
    pytest.param(
        {"operational_terminal": True, "semantic_outcome": None, "crediting": False},
        {"total": 1, "open": 0, "outcomes": {"unavailable": 1}}, id="jury1_technical"),
    pytest.param(
        {"operational_terminal": False, "semantic_outcome": None, "crediting": False},
        {"total": 1, "open": 1, "outcomes": {}}, id="open"),
])
def test_history_pair_counts_follow_each_projected_row(monkeypatch, row, expected):
    """One counted pair, one projected row.

    A row whose claim is not among the parsed claims (c9) is not counted, even
    though a citation names it, and neither is a citation without a source.
    """
    import core.app.desktop_progress as progress

    rows = [{"claim_id": "c1", "ref_id": "r1", **row},
            {"claim_id": "c9", "ref_id": "r9", "operational_terminal": True,
             "semantic_outcome": "supports", "crediting": True}]
    monkeypatch.setattr(progress, "select_verification_pair_rows", lambda projected: projected)
    parse = {"claims": [{"id": "c1"}], "citations": [
        {"claim_id": "c1", "ref_id": "r1"}, {"claim_id": "c9", "ref_id": "r9"},
        {"claim_id": "c1", "ref_id": None},
    ]}

    assert progress.pair_verdict_counts(parse, rows) == expected


def test_history_reads_and_projects_the_verification_ledger_once_per_run(tmp_path, monkeypatch):
    """History counts reuse the rows the run snapshot projected."""
    import sys

    from core.report import verification_projection

    _report_comparison_run(tmp_path)
    reads, projections = [], []
    read_payloads = RunRepository.current_verification_payloads
    monkeypatch.setattr(
        RunRepository, "current_verification_payloads",
        lambda self, *args, **kwargs: reads.append(1) or read_payloads(self, *args, **kwargs),
    )
    project = verification_projection.project_verification_pairs

    def counted(*args, **kwargs):
        projections.append(1)
        return project(*args, **kwargs)

    # Every module that imported the projection gets the counting one.
    for module in list(sys.modules.values()):
        if getattr(module, "project_verification_pairs", None) is project:
            monkeypatch.setattr(module, "project_verification_pairs", counted)

    summary = load_run_summary(str(tmp_path))

    assert summary["verification_counts"] == {
        "total": 4, "open": 2, "outcomes": {"supports": 2},
    }
    assert (len(reads), len(projections)) == (1, 1)


def test_a_writer_committing_between_ledger_selects_does_not_tear_the_read(tmp_path, monkeypatch):
    """A read-only ledger read keeps one database snapshot while the verifier commits."""
    from core.verify.claim_evidence.adapters.run_repository import ClaimEvidenceRunRepository

    _report_comparison_run(tmp_path)
    rows = ClaimEvidenceRunRepository._rows
    commits = []

    def commit_between_selects(self, table, order, **kwargs):
        # The logical requests are already read: the verifier now commits a
        # new request with its candidate before the candidates are read.
        if table == "verification_candidates" and not commits:
            commits.append(table)
            writer = RunRepository.open(str(tmp_path))
            try:
                _append_accepted_pair(writer, ref_id="r3", claim_id="c3", terminalize=False)
            finally:
                writer.close()
        return rows(self, table, order, **kwargs)

    monkeypatch.setattr(ClaimEvidenceRunRepository, "_rows", commit_between_selects)
    reader = RunRepository.open_readonly(str(tmp_path))
    try:
        during = reader.current_verification_payloads()
        after = reader.current_verification_payloads()
    finally:
        reader.close()

    assert commits == ["verification_candidates"]
    assert sorted(row["ref_id"] for row in during["candidates"]) == ["r1", "r2"]
    assert sorted(row["ref_id"] for row in after["candidates"]) == ["r1", "r2", "r3"]


def test_a_writer_committing_mid_bounded_read_does_not_tear_it(tmp_path, monkeypatch):
    """The bounded projection reads its pair states and candidates from one snapshot."""
    _report_comparison_run(tmp_path)
    pair_states = RunRepository.current_verification_pair_states
    commits = []

    def commit_after_pair_states(self, **kwargs):
        states = pair_states(self, **kwargs)
        if not commits:
            commits.append(1)
            writer = RunRepository.open(str(tmp_path))
            try:
                _append_accepted_pair(writer, ref_id="r3", claim_id="c3", terminalize=False)
            finally:
                writer.close()
        return states

    monkeypatch.setattr(RunRepository, "current_verification_pair_states", commit_after_pair_states)
    reader = RunRepository.open_readonly(str(tmp_path))
    try:
        reads = [
            reader.verification_pair_projection_payloads(ref_ids=["r1", "r2", "r3"])
            for _ in range(2)
        ]
    finally:
        reader.close()

    assert commits == [1]
    for read, refs in zip(reads, (["r1", "r2"], ["r1", "r2", "r3"])):
        assert sorted(row["ref_id"] for row in read["pair_states"]) == refs
        assert sorted(row["ref_id"] for row in read["candidates"]) == refs


def test_a_corrupt_ledger_fails_closed_while_every_pair_is_open(tmp_path):
    """History and the live snapshot still validate the ledger before any verdict."""
    import sqlite3

    from core.infra.db.repository import db_path

    repo = _repo(tmp_path, "corrupt-open-ledger")
    try:
        reference = _make_reference(1, "Doe. Source 1. Journal (2020).")
        reference["id"] = "r1"
        repo.replace_parse_payload(
            claims=[{"id": "c1", "sentence": "Claim 1.", "marker_raw": "[1]"}],
            references=[reference], citations=[{"claim_id": "c1", "ref_id": "r1"}],
        )
        repo.upsert_resolve_result("r1", {"status": "resolved", "via": "fixture"})
        _append_accepted_pair(repo, ref_id="r1", claim_id="c1", terminalize=False)
    finally:
        repo.close()
    snapshot = load_run_snapshot(str(tmp_path))
    assert [pair["status"] for pair in snapshot["verification_pairs"]] == ["open"]
    assert load_run_summary(str(tmp_path))["available"] is True

    # Tamper with the stored candidate, then restore the append-only guard.
    conn = sqlite3.connect(db_path(str(tmp_path)))
    try:
        (guard,) = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'verification_candidates_no_update'"
        ).fetchone()
        conn.execute("DROP TRIGGER verification_candidates_no_update")
        conn.execute("UPDATE verification_candidates SET fingerprint = ?", ("0" * 64,))
        conn.execute(guard)
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(ValueError, match="stored candidate fingerprint mismatch"):
        load_run_snapshot(str(tmp_path))
    summary = load_run_summary(str(tmp_path))
    assert summary["available"] is False
    assert summary["error"] == "run unavailable: ValueError"
