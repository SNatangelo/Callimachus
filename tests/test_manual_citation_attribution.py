# tests/test_manual_citation_attribution.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
from core.infra.db.repository import RunRepository
from core.app.phases.parse import _emit_manual_parse_review_tasks
from core.parse import authoryear, orphan_match, parse_manuscript
from core.report.io import load_run_projection
import sys
import pytest


def _repo(tmp_path):
    repo = RunRepository.create(str(tmp_path), run_id="attribution", input_path="in",
        input_sha256="x", accuracy="standard", style=None, model_id=None,
        http_profile=None, challenge_mode=None, fixture_fingerprint="f")
    repo.replace_parse_payload(
        claims=[
            {"claim_id": "c1", "sentence": "Claim"},
            {"claim_id": "c2", "sentence": "Other claim"},
        ],
        references=[{"ref_id": "r1", "ref_number": 1, "raw_entry": "Smith 2020"}],
        citations=[{"claim_id": "c1", "marker_raw": "(Smyth 2020)", "surname": "smyth", "year": 2020, "candidate_ref_ids": ["r1"]}],
    )
    occurrence = repo.parse_payload()["ambiguities"][0]["occurrence_id"]
    repo.create_manual_parse_review(task_id="review", review_kind="citation_reference_review",
        target_id=occurrence, candidates=[{"id": "r1", "origin": "parser", "score": 1.0}], instructions="Review.")
    return repo


def _submit_operator_answer(repo, *, task_id, raw_payload):
    answer_id = f"answer-{task_id}"
    return repo.submit_task_answer_with_provenance(
        task_id=task_id,
        actor_type="user",
        raw_payload=raw_payload,
        answer_id=answer_id,
        provenance={
            "answer_id": answer_id,
            "producer_class": "operator",
            "producer_identity": "local-operator",
            "authenticated_uid": 1000,
            "ingress_kind": "controlled_metadata",
            "admitted_at": "2026-09-06T12:00:00+00:00",
            "file_count": 0,
            "authority_id": "local-unattested",
        },
        files=[],
        expected_assurance=repo.get_execution_assurance(),
    )


def test_manual_citation_attribution_is_overlay_and_raw_fact_survives(tmp_path):
    repo = _repo(tmp_path)
    try:
        task = repo.get_task("review")
        _submit_operator_answer(repo, task_id="review", raw_payload={"action": "select_reference", "target_sha256": task.task_payload["target_sha256"], "reason": "checked", "ref_id": "r1"})
        repo.apply_manual_parse_review("review")
        raw = repo.parse_payload()
        assert raw["citations"][-1]["candidate_ref_ids"] == ["r1"]
        effective = repo.effective_parse_payload()
        assert effective["citations"][0]["provenance"] == "manual_citation_attribution"
        assert effective["citations"][0]["manual_attribution"]["reason"] == "checked"
        interventions = load_run_projection(str(tmp_path))["remediation"]["interventions"]
        assert any(
            intervention["kind"] == "manual_parse_override"
            and intervention["task_id"] == "review"
            for intervention in interventions
        )
    finally:
        repo.close()


def test_inverse_attribution_adds_only_an_effective_edge(tmp_path):
    repo = RunRepository.create(str(tmp_path), run_id="inverse", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None, challenge_mode=None, fixture_fingerprint="f")
    try:
        repo.replace_parse_payload(claims=[{"claim_id": "c1", "sentence": "Winkleman"}], references=[{"ref_id": "r1", "ref_number": 1, "raw_entry": "Winkelman 2012"}], citations=[])
        repo.create_manual_parse_review(task_id="inverse-review", review_kind="reference_claim_review", target_id="r1", candidates=[{"id": "c1", "origin": "orphan_match_inverse", "score": 0.9}], instructions="Review.")
        task = repo.get_task("inverse-review")
        _submit_operator_answer(repo, task_id="inverse-review", raw_payload={"action": "select_claim", "target_sha256": task.task_payload["target_sha256"], "reason": "checked", "claim_id": "c1"})
        repo.apply_manual_parse_review("inverse-review")
        assert repo.parse_payload()["citations"] == []
        assert repo.effective_parse_payload()["citations"][0]["manual_attribution"]["direction"] == "reference_to_claim"
    finally:
        repo.close()


@pytest.mark.parametrize("reason", [None, "   "])
def test_operator_attribution_selection_does_not_require_a_reason(tmp_path, reason):
    repo = _repo(tmp_path)
    try:
        task = repo.get_task("review")
        payload = {
            "action": "select_reference",
            "target_sha256": task.task_payload["target_sha256"],
            "ref_id": "r1",
        }
        if reason is not None:
            payload["reason"] = reason

        _submit_operator_answer(repo, task_id="review", raw_payload=payload)
        repo.apply_manual_parse_review("review")

        effective = repo.effective_parse_payload()["citations"][0]
        assert effective["ref_id"] == "r1"
        assert effective["manual_attribution"]["reason"] == ""
        projection = repo.manual_parse_review_projection()
        assert any(row["action"] == "select_reference" and row["reason"] == "" for row in projection)
    finally:
        repo.close()


def test_manual_review_emits_fuzzy_orphan_and_inverse_candidates(tmp_path):
    repo = RunRepository.create(str(tmp_path), run_id="emit", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None, challenge_mode=None, fixture_fingerprint="f")
    try:
        repo.replace_parse_payload(
            claims=[{"claim_id": "c1", "sentence": "Winkleman discussed this."}],
            references=[{
                "ref_id": "r1", "ref_number": 1, "raw_entry": "Winkelman 2012",
                "ay_surname": "winkelman", "ay_year": 2012,
            }],
            citations=[{
                "claim_id": "c1", "marker_raw": "(Winkleman 2012)",
                "candidate_ref_ids": [],
            }],
            orphan_diagnostics=[{
                "claim_id": "c1", "marker_raw": "(Winkleman 2012)",
                "surname": "winkleman", "year": 2012,
            }],
            coverage={
                "cited": 0, "total": 1, "pct": 0.0, "in_prose": 0,
                "in_tables": 0, "uncited": [1], "warning": None,
                "fatal": False,
            },
        )
        parse = repo.parse_payload()
        assert parse["_debug"]["orphans"][0]["surname"] == "winkleman"
        assert parse["_debug"]["reference_coverage"]["uncited"] == [1]
        _emit_manual_parse_review_tasks({"manual_review_ref_numbers": []}, repo, parse)
        views = repo.list_task_views(slot="parse_review")
        assert {view["review_kind"] for view in views} == {"citation_reference_review", "reference_claim_review"}
        forward = next(view for view in views if view["review_kind"] == "citation_reference_review")
        assert forward["candidates"] == [{"id": "r1", "origin": "orphan_match", "score": forward["candidates"][0]["score"]}]
    finally:
        repo.close()


def test_mla_orphan_survives_storage_projection_and_creates_ranked_task(
    tmp_path, monkeypatch,
):
    source = tmp_path / "mla-orphan.txt"
    source.write_text(
        "The novel's memory returns (Morrison 42). "
        "A related passage appears (Morris 43).\n\n"
        "Works Cited\n"
        "Morrison, Toni. Beloved. Vintage Books, 1999.\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        hashlib,
        "file_digest",
        lambda *_args, **_kwargs: pytest.fail("Python 3.11 file_digest must not be required"),
        raising=False,
    )

    parsed, _debug = parse_manuscript.parse(
        str(source), window=1, citations_mode="auto",
    )
    assert parsed["manuscript"]["citation_mode"] == "mla"
    assert parsed["manuscript"]["sha256"] == hashlib.sha256(
        source.read_bytes()
    ).hexdigest()
    assert len(parsed["_debug"]["orphans"]) == 1

    run_dir = tmp_path / "run"
    repo = RunRepository.create(
        str(run_dir), run_id="mla-orphan", input_path=str(source),
        input_sha256=parsed["manuscript"]["sha256"], accuracy="standard",
        style=None, model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="f",
    )
    try:
        repo.replace_parse_payload(
            claims=parsed["claims"], references=parsed["references"],
            citations=parsed["citations"],
            manuscript_text=parsed["manuscript"]["full_text"],
            manuscript_identity=parsed["manuscript"]["title_evidence"],
            table_only_citations=parsed["table_only_citations"],
            coverage=parsed["_debug"]["reference_coverage"],
            parse_extract=parsed["_debug"]["extract"],
            ambiguities=parsed["ambiguities"],
            orphan_diagnostics=parsed["_debug"]["orphans"],
        )

        projected = repo.parse_payload()
        orphan = projected["_debug"]["orphans"][0]
        unresolved = next(
            row for row in projected["citations"]
            if row.get("marker_raw") == "(Morris 43)"
        )
        assert orphan["occurrence_id"] == unresolved["occurrence_id"]
        assert unresolved["surname"] == orphan["surname"] == "morris"

        ranked = orphan_match.rank_candidates(
            orphan["surname"], orphan["year"], projected["references"],
        )
        assert ranked and ranked[0][1]["id"] == parsed["references"][0]["id"]
        assert _emit_manual_parse_review_tasks(
            {"manual_review_ref_numbers": []}, repo, projected,
        ) == 1
        tasks = repo.list_task_views(slot="parse_review")
        assert len(tasks) == 1
        assert tasks[0]["review_kind"] == "citation_reference_review"
        assert tasks[0]["candidates"][0]["origin"] == "orphan_match"
        assert tasks[0]["candidates"][0]["id"] == parsed["references"][0]["id"]
    finally:
        repo.close()


def test_multi_year_marker_keeps_separate_occurrences_through_review(tmp_path):
    from core.parse.citation_schemes import author_year

    refs = [
        {"id": f"r{year}", "ref_number": number, "raw_entry": f"Winkelman ({year}).",
         "ay_surname": "winkelman", "ay_year": year, "ay_suffix": ""}
        for number, year in enumerate((2012, 2020), 1)
    ]
    claims, citations, _, debug = author_year.build(
        ["Earlier studies disagree (Winkleman, 2012, 2020)."], refs, 1, "ms"
    )
    repo = RunRepository.create(
        str(tmp_path), run_id="multi-year", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="f",
    )
    try:
        repo.replace_parse_payload(claims=claims, references=refs, citations=citations,
                                   orphan_diagnostics=debug["orphans"])
        raw = repo.parse_payload()
        first, second = raw["citations"]
        assert first["marker_raw"] == second["marker_raw"] == "(Winkleman, 2012, 2020)"
        assert [first["year"], second["year"]] == [2012, 2020]
        assert first["occurrence_id"] != second["occurrence_id"]

        _emit_manual_parse_review_tasks({}, repo, raw)
        tasks = {task.scope: task for task in repo.list_tasks(slot="parse_review")
                 if task.task_payload["review_kind"] == "citation_reference_review"}
        for row in (first, second):
            candidates = tasks[row["occurrence_id"]].task_payload["candidates"]
            assert candidates[0]["id"] == f"r{row['year']}"
        task = tasks[second["occurrence_id"]]
        _submit_operator_answer(repo, task_id=task.task_id, raw_payload={
            "action": "select_reference", "target_sha256": task.task_payload["target_sha256"],
            "ref_id": "r2020",
        })
        repo.apply_manual_parse_review(task.task_id)
        unresolved, selected = repo.effective_parse_payload()["citations"]
        assert unresolved["occurrence_id"] == first["occurrence_id"]
        assert unresolved.get("ref_id") is None
        assert selected["ref_id"] == "r2020"
        assert repo.parse_payload()["citations"] == raw["citations"]
    finally:
        repo.close()


def test_authoryear_resolve_refuses_before_opening_or_mutating_run(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    try:
        before = repo.parse_payload()
        monkeypatch.setattr(sys, "argv", ["authoryear.py", "resolve", "--run", str(tmp_path), "--marker", "(Smyth 2020)", "--ref", "r1"])
        monkeypatch.setattr(RunRepository, "open", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not open run")))
        try:
            authoryear.main()
        except SystemExit as exc:
            assert "tasks answer-review" in str(exc)
        else:
            raise AssertionError("legacy mutator did not fail closed")
        assert repo.parse_payload() == before
        assert repo.list_tasks() == [repo.get_task("review")]
    finally:
        repo.close()


def test_effective_keeps_other_unresolved_occurrences_in_same_claim(tmp_path):
    repo = RunRepository.create(str(tmp_path), run_id="two", input_path="in", input_sha256="x", accuracy="standard", style=None, model_id=None, http_profile=None, challenge_mode=None, fixture_fingerprint="f")
    try:
        repo.replace_parse_payload(claims=[{"claim_id": "c1", "sentence": "Claim"}], references=[{"ref_id": "r1", "ref_number": 1, "raw_entry": "One"}], citations=[{"claim_id": "c1", "marker_raw": "(A)", "candidate_ref_ids": ["r1"]}, {"claim_id": "c1", "marker_raw": "(B)"}])
        first = repo.parse_payload()["ambiguities"][0]
        repo.create_manual_parse_review(task_id="one", review_kind="citation_reference_review", target_id=first["occurrence_id"], candidates=[{"id": "r1", "origin": "parser", "score": 1.0}], instructions="Review")
        task = repo.get_task("one")
        _submit_operator_answer(repo, task_id="one", raw_payload={"action": "select_reference", "target_sha256": task.task_payload["target_sha256"], "reason": "checked", "ref_id": "r1"})
        repo.apply_manual_parse_review("one")
        effective = repo.effective_parse_payload()["citations"]
        assert {x.get("marker_raw") for x in effective} == {"(A)", "(B)"}
        assert next(x for x in effective if x.get("marker_raw") == "(B)").get("ref_id") is None
    finally:
        repo.close()


def test_outside_candidate_and_stale_hash_are_rejected(tmp_path):
    repo = _repo(tmp_path)
    try:
        task = repo.get_task("review")
        with pytest.raises(ValueError, match="outside the candidate set"):
            repo.submit_task_answer(task_id="review", actor_type="user", raw_payload={"action": "select_reference", "target_sha256": task.task_payload["target_sha256"], "reason": "checked", "ref_id": "not-a-candidate"})
        with pytest.raises(ValueError, match="action or target hash"):
            repo.submit_task_answer(task_id="review", actor_type="user", raw_payload={"action": "select_reference", "target_sha256": "0" * 64, "reason": "checked", "ref_id": "r1"})
        assert repo.get_latest_task_answer("review") is None
    finally:
        repo.close()


def test_agent_answer_is_rejected_at_apply_without_overlay(tmp_path):
    repo = _repo(tmp_path)
    try:
        task = repo.get_task("review")
        with pytest.raises(ValueError, match="requires a user"):
            repo.submit_task_answer(task_id="review", actor_type="agent", raw_payload={"action": "select_reference", "target_sha256": task.task_payload["target_sha256"], "reason": "checked", "ref_id": "r1"})
        assert repo.get_task("review").status == "pending"
        assert repo.get_latest_task_answer("review") is None
        assert not list(repo._conn.execute("SELECT * FROM manual_citation_attribution_overrides"))
    finally:
        repo.close()


@pytest.mark.parametrize("review_kind", ["citation_reference_review", "reference_claim_review"])
def test_provenance_less_citation_attribution_is_rejected_without_overlay(tmp_path, review_kind):
    repo = _repo(tmp_path) if review_kind == "citation_reference_review" else RunRepository.create(
        str(tmp_path), run_id="inverse-unprovenanced", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="f",
    )
    try:
        if review_kind == "reference_claim_review":
            repo.replace_parse_payload(
                claims=[{"claim_id": "c1", "sentence": "Winkleman"}],
                references=[{"ref_id": "r1", "ref_number": 1, "raw_entry": "Winkelman 2012"}],
                citations=[],
            )
            repo.create_manual_parse_review(
                task_id="inverse-review", review_kind=review_kind, target_id="r1",
                candidates=[{"id": "c1", "origin": "orphan_match_inverse", "score": 0.9}],
                instructions="Review.",
            )
            task_id = "inverse-review"
            payload = {"action": "select_claim", "claim_id": "c1"}
        else:
            task_id = "review"
            payload = {"action": "select_reference", "ref_id": "r1"}
        task = repo.get_task(task_id)
        repo.submit_task_answer(
            task_id=task_id, actor_type="user", raw_payload={
                **payload, "target_sha256": task.task_payload["target_sha256"],
                "reason": "Unprovenanced answer.",
            },
        )
        with pytest.raises(ValueError, match="requires operator provenance"):
            repo.apply_manual_parse_review(task_id)
        assert repo.get_task(task_id).status == "answered"
        assert not list(repo._conn.execute("SELECT * FROM manual_parse_review_applications"))
        assert not list(repo._conn.execute("SELECT * FROM manual_citation_attribution_overrides"))
        assert all(
            citation.get("provenance") != "manual_citation_attribution"
            for citation in repo.effective_parse_payload()["citations"]
        )
    finally:
        repo.close()


def test_second_apply_is_rejected_and_keep_is_projected(tmp_path):
    repo = _repo(tmp_path)
    try:
        task = repo.get_task("review")
        _submit_operator_answer(repo, task_id="review", raw_payload={"action": "keep_unresolved", "target_sha256": task.task_payload["target_sha256"], "reason": "not enough evidence"})
        repo.apply_manual_parse_review("review")
        with pytest.raises(ValueError, match="not awaiting application"):
            repo.apply_manual_parse_review("review")
        projection = repo.manual_parse_review_projection()
        assert any(x["action"] == "keep_unresolved" and x["reason"] == "not enough evidence" for x in projection)
        assert repo.parse_payload()["ambiguities"]
        assert repo.effective_parse_payload()["citations"][0].get("ref_id") is None
    finally:
        repo.close()


def test_stale_keep_unresolved_is_not_applied(tmp_path):
    repo = _repo(tmp_path)
    try:
        task = repo.get_task("review")
        _submit_operator_answer(repo, task_id="review", raw_payload={"action": "keep_unresolved", "target_sha256": task.task_payload["target_sha256"], "reason": "wait"})
        repo._conn.execute("UPDATE claims SET sentence='changed' WHERE claim_id='c1'")
        with pytest.raises(ValueError, match="target changed"):
            repo.apply_manual_parse_review("review")
        assert repo.get_task("review").status == "answered"
        assert not list(repo._conn.execute("SELECT * FROM manual_parse_review_applications"))
        assert not list(repo._conn.execute("SELECT * FROM manual_citation_attribution_overrides"))
    finally:
        repo.close()


def test_attribution_confirming_existing_edge_is_audited_without_effective_duplicate(tmp_path):
    repo = RunRepository.create(str(tmp_path), run_id="same-edge", input_path="in", input_sha256="x", accuracy="standard", style=None, model_id=None, http_profile=None, challenge_mode=None, fixture_fingerprint="f")
    try:
        repo.replace_parse_payload(claims=[{"claim_id": "c1", "sentence": "Claim"}], references=[{"ref_id": "r1", "ref_number": 1, "raw_entry": "One"}], citations=[{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}, {"claim_id": "c1", "marker_raw": "(One)", "candidate_ref_ids": ["r1"]}])
        occurrence = repo.parse_payload()["ambiguities"][0]["occurrence_id"]
        repo.create_manual_parse_review(task_id="same", review_kind="citation_reference_review", target_id=occurrence, candidates=[{"id": "r1", "origin": "parser", "score": 1.0}], instructions="Review")
        task = repo.get_task("same")
        _submit_operator_answer(repo, task_id="same", raw_payload={"action": "select_reference", "target_sha256": task.task_payload["target_sha256"], "reason": "same source", "ref_id": "r1"})
        repo.apply_manual_parse_review("same")
        assert len(repo.effective_parse_payload()["citations"]) == 1
        assert any(x["task_id"] == "same" for x in repo.manual_parse_review_projection())
    finally:
        repo.close()


def test_diagnostic_only_ambiguity_candidates_roundtrip_and_emit_task(tmp_path):
    repo = RunRepository.create(str(tmp_path), run_id="diagnostic", input_path="in", input_sha256="x", accuracy="standard", style=None, model_id=None, http_profile=None, challenge_mode=None, fixture_fingerprint="f")
    try:
        repo.replace_parse_payload(claims=[{"claim_id": "c1", "sentence": "Claim"}], references=[{"ref_id": "r1", "ref_number": 1, "raw_entry": "Smith (2020) full"}], citations=[], ambiguities=[{"claim_id": "c1", "marker_raw": "(Smith 2020)", "surname": "smith", "year": 2020, "candidates": [{"ref_number": 1, "raw_entry": "Smith (2020) full"}]}], orphan_diagnostics=[])
        raw = repo.parse_payload()
        assert raw["citations"] == []
        assert raw["ambiguities"][0]["candidates"][0]["ref_number"] == 1
        assert raw["_debug"]["orphans"] == []
        from core.app.phases.parse import _emit_manual_parse_review_tasks
        _emit_manual_parse_review_tasks({"manual_review_ref_numbers": []}, repo, raw)
        assert any(x.task_payload.get("review_kind") == "citation_reference_review" for x in repo.list_tasks())
    finally:
        repo.close()


def test_malformed_and_wrong_direction_candidates_fail_closed(tmp_path):
    repo = RunRepository.create(str(tmp_path), run_id="invalid", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None, challenge_mode=None, fixture_fingerprint="f")
    try:
        repo.replace_parse_payload(
            claims=[{"claim_id": "c1", "sentence": "Claim"}],
            references=[{"ref_id": "r1", "ref_number": 1, "raw_entry": "Smith 2020"}],
            citations=[{"claim_id": "c1", "marker_raw": "(Smith 2020)", "candidate_ref_ids": ["r1"]}],
        )
        occurrence = repo.parse_payload()["ambiguities"][0]["occurrence_id"]
        with pytest.raises(ValueError, match="candidate is invalid"):
            repo.create_manual_parse_review(
                task_id="malformed", review_kind="citation_reference_review", target_id=occurrence,
                candidates=[{"id": "r1"}], instructions="Review.",
            )
        with pytest.raises(ValueError, match="candidate provenance is invalid"):
            repo.create_manual_parse_review(
                task_id="wrong-direction", review_kind="citation_reference_review", target_id=occurrence,
                candidates=[{"id": "r1", "origin": "orphan_match_inverse", "score": 0.5}],
                instructions="Review.",
            )
        assert repo.list_tasks() == []
    finally:
        repo.close()


def test_typed_task_tampering_is_rejected_on_read_and_apply(tmp_path):
    repo = _repo(tmp_path)
    try:
        task = repo.get_task("review")
        repo._conn.execute(
            "UPDATE task_manual_parse_review_candidates SET candidate_origin='orphan_match_inverse' WHERE task_id='review'"
        )
        with pytest.raises(RuntimeError, match="typed manual citation review is inconsistent"):
            repo.get_task("review")
        repo._conn.execute(
            "UPDATE task_manual_parse_review_candidates SET candidate_origin='parser' WHERE task_id='review'"
        )
        task = repo.get_task("review")
        _submit_operator_answer(
            repo, task_id="review",
            raw_payload={"action": "select_reference", "target_sha256": task.task_payload["target_sha256"], "reason": "checked", "ref_id": "r1"},
        )
        repo._conn.execute("UPDATE tasks SET claim_id='c2' WHERE task_id='review'")
        with pytest.raises(ValueError, match="manual citation target changed"):
            repo.apply_manual_parse_review("review")
        assert not list(repo._conn.execute("SELECT * FROM manual_citation_attribution_overrides"))
    finally:
        repo.close()
