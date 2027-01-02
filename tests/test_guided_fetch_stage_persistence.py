# tests/test_guided_fetch_stage_persistence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from core.app.guided_fetch import GuidedFetchController, build_source_inventory, source_payload
from core.gui.guided.identity_warning_confirm import rejected_warnings
from core.app.commands import tasks
from core.infra.db import ExecutionAssuranceRecord
from core.infra.db.repository import RunRepository
from core.infra.integrity import FileAuthority, RunIntegrityGate
from core.parse.parsing_common import _make_reference
from core.app.fetch import answers as fetch_answers


def _run_with_browser_task(
    run_dir, ref_ids=("r1",), *, grouped=True, assurance=None, citation=None,
) -> None:
    repo = RunRepository.create(
        str(run_dir), run_id="guided-stage", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="fixture",
        execution_assurance=assurance,
    )
    try:
        references = []
        for number, ref_id in enumerate(ref_ids, start=1):
            reference = _make_reference(
                number,
                citation or (
                    f"Smith J (2020) A cited article {number}. "
                    "Journal of Tests 12(3): 10-20."
                ),
            )
            reference["id"] = ref_id
            references.append(reference)
        repo.replace_parse_payload(claims=[], references=references, citations=[])
        if not grouped:
            from core.infra.db.task_storage import _FETCH_REFERENCE_FIELDS

            for ref_id in ref_ids:
                repo.upsert_resolve_result(ref_id, {
                    "status": "unverified", "via": "fixture",
                    "reference_status_tag": "unverified", "fabrication_risk": "unknown",
                    "attempts": [],
                })
                reference = repo.get_reference(ref_id)
                result = repo.get_resolve_result(ref_id)
                repo.create_task(
                    task_id=f"fetch:{ref_id}", slot="fetch", ref_id=ref_id,
                    task_payload={
                        "kind": "fetch", "status": "pending", "answer": None,
                        "ref_id": ref_id, "ref_number": reference.ref_number,
                        "reference": {
                            key: getattr(reference, key) for key in _FETCH_REFERENCE_FIELDS
                        },
                        "source_identity": {
                            "reference_status_tag": result.reference_status_tag,
                            "fabrication_risk": result.fabrication_risk,
                            "tag_reason": result.tag_reason,
                            "matched_title": result.matched_title,
                            "metadata_match": None,
                        },
                        "instructions": "Supply a source.",
                    },
                )
            return
        repo.create_task(
            task_id="browser:one", slot="fetch", task_payload={
                "kind": "browser_challenge", "status": "pending", "answer": None,
                "domain": "example.test", "instructions": "Open the source.",
                "candidate_urls": ["https://example.test/source"],
                "references": [
                    {
                        "ref_id": ref_id,
                        **{
                            key: getattr(repo.get_reference(ref_id), key)
                            for key in ("ref_number", "raw_entry", "doi", "url")
                        },
                        "candidate_urls": ["https://example.test/source"],
                    }
                    for ref_id in ref_ids
                ],
            },
        )
    finally:
        repo.close()


def test_confirmed_stage_survives_controller_restart_and_is_admitted_once(tmp_path):
    _run_with_browser_task(tmp_path)
    original = tmp_path / "provided-fulltext.txt"
    original.write_text("The confirmed full text.", encoding="utf-8")

    first = GuidedFetchController(str(tmp_path))
    first.stage_source(
        "r1", source_payload(
            file_path=str(original), tier="fulltext",
            source_ref="https://example.test/source",
        ),
    )
    staged = build_source_inventory(str(tmp_path))["staged_sources"]
    assert len(staged) == 1
    expected_hash = hashlib.sha256(original.read_bytes()).hexdigest()
    assert staged[0]["ref_id"] == "r1"
    assert staged[0]["source_tier"] == "fulltext"
    assert staged[0]["identity_attested"] is True
    assert staged[0]["source_ref"] == "https://example.test/source"
    assert staged[0]["sha256"] == expected_hash
    assert staged[0]["original_filename"] == original.name
    assert staged[0]["original_path"] == str(original)
    assert (tmp_path / staged[0]["file_path"]).read_text(encoding="utf-8") == original.read_text(encoding="utf-8")

    resumed = GuidedFetchController(str(tmp_path))
    result = resumed.proceed()

    assert result["proceeded"] is True
    assert result["submitted_task_ids"] == ["browser:one"]
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        answer = repo.get_latest_task_answer("browser:one")
        assert answer is not None
        assert answer.accepted_for_processing is True
        assert answer.raw_payload["items"][0]["ref_id"] == "r1"
        assert answer.raw_payload["items"][0]["found"] is True
        admitted_file = tmp_path / answer.raw_payload["items"][0]["file_path"]
        assert hashlib.sha256(admitted_file.read_bytes()).hexdigest() == expected_hash
        assert repo.list_pending_tasks(slot="fetch") == []
    finally:
        repo.close()


def test_flagged_no_text_source_requires_explicit_request_and_keeps_resolve_finding(tmp_path):
    citation = (
        "Smith J (2020) A cited article. Journal of Tests 12(3): 10-20. "
        "doi:10.5555/cited.1"
    )
    repo = RunRepository.create(
        str(tmp_path), run_id="guided-flagged-source", input_path="in",
        input_sha256="x", accuracy="standard", style=None, model_id=None,
        http_profile=None, challenge_mode=None, fixture_fingerprint="fixture",
    )
    try:
        reference = _make_reference(1, citation)
        reference["id"] = "r1"
        repo.replace_parse_payload(claims=[], references=[reference], citations=[])
        repo.upsert_resolve_result("r1", {
            "status": "unverified", "via": "fixture",
            "reference_status_tag": "suspected_fabricated",
            "fabrication_risk": "high",
            "tag_reason": "fixture refutation remains recorded",
            "attempts": [],
        })
        repo.update_run_phase("fetch")
        repo.update_run_status("paused")
    finally:
        repo.close()

    with pytest.raises(ValueError, match="eligible for full-text retrieval"):
        tasks.request_guided_fulltext(str(tmp_path), "r1")

    task_id = tasks.request_guided_fulltext(
        str(tmp_path), "r1", allow_flagged_no_text=True,
    )
    assert tasks.request_guided_fulltext(
        str(tmp_path), "r1", allow_flagged_no_text=True,
    ) == task_id
    inventory = build_source_inventory(str(tmp_path), focus_ref_id="r1")
    entry = inventory["references"][0]
    assert entry["resolve"]["reference_status_tag"] == "suspected_fabricated"
    assert entry["fabrication_suspicion"]["reason"] == "fixture refutation remains recorded"
    assert entry["fetch"]["pending_tasks"][0]["task_id"] == task_id
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        instructions = repo.task_view(task_id)["instructions"]
        assert "manual check" in instructions
        assert "Resolve finding remains recorded" in instructions
        assert "Keep the abstract" not in instructions
    finally:
        repo.close()

    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        task_generation = repo.get_task(task_id).generation
    finally:
        repo.close()

    controller = GuidedFetchController(str(tmp_path))
    wrong_file = tmp_path / "wrong-source.txt"
    wrong_file.write_text(
        "A different article. " + "Unrelated source content. " * 24,
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="source metadata doi conflicts"):
        controller.stage_source(
            "r1",
            {
                **source_payload(file_path=str(wrong_file)),
                "source_metadata": {"doi": "10.5555/a-different-work"},
            },
            expected_task_id=task_id,
            expected_task_generation=task_generation,
        )
    assert build_source_inventory(str(tmp_path), focus_ref_id="r1")["staged_sources"] == []

    captured = tmp_path / "matching-source.txt"
    captured.write_text(
        "A cited article. John Smith.\n" + "Matching source content. " * 24,
        encoding="utf-8",
    )
    controller.stage_source(
        "r1", source_payload(file_path=str(captured)),
        expected_task_id=task_id,
        expected_task_generation=task_generation,
    )
    assert build_source_inventory(str(tmp_path), focus_ref_id="r1")["staged_sources"][0]["ref_id"] == "r1"
    assert controller.proceed()["staged_ref_ids"] == ["r1"]

    # The program did not find the cited work: the text is refused until the
    # user explicitly accepts that warning, and the task reopens naming it.
    fetch_answers._ingest_fetch_answers({"run_dir": str(tmp_path)})
    entry = build_source_inventory(str(tmp_path), focus_ref_id="r1")["references"][0]
    assert rejected_warnings(entry) == ("suspected_fabricated",)
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        assert repo.get_task(task_id).status == "pending"
        assert repo.list_source_texts("r1") == []
        task_generation = repo.get_task(task_id).generation
    finally:
        repo.close()

    controller = GuidedFetchController(str(tmp_path))
    controller.stage_source(
        "r1", {**source_payload(file_path=str(captured)),
               "accepted_identity_warnings": ["suspected_fabricated"]},
        expected_task_id=task_id,
        expected_task_generation=task_generation,
    )
    assert controller.proceed()["staged_ref_ids"] == ["r1"]

    fetch_answers._ingest_fetch_answers({"run_dir": str(tmp_path)})
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        assert repo.list_source_texts("r1")[0].accepted_identity_warnings == "suspected_fabricated"
        resolution = repo.get_resolve_result("r1")
        assert resolution.reference_status_tag == "suspected_fabricated"
        assert repo.get_task(task_id).status == "applied"
        answer = repo.get_latest_task_answer(task_id)
        assert answer is not None and answer.accepted_for_processing is True
        source = repo.list_source_texts("r1")[0]
        assert source.tier == "fulltext"
        assert Path(source.stored_path,).suffix == ".txt"
    finally:
        repo.close()


def test_browser_edited_metadata_survives_guided_fetch_admission_into_library(tmp_path):
    from core.app.library import catalog
    from core.app.phases import fetch as fetch_phase

    citation = (
        "Smith J (2020) A cited article 1. Journal of Tests 12(3): 10-20. "
        "doi:10.5555/cited.1"
    )
    _run_with_browser_task(
        tmp_path, grouped=False,
        citation=citation,
    )
    original = tmp_path / "browser-confirmed.txt"
    original.write_text(
        "A cited article 1.\nJohn Smith\n"
        + (
            "This study presents a careful evaluation of deterministic citation "
            "verification across a broad collection of scholarly records. "
            "The authors compare structured reference data, source pages, and "
            "full text to measure whether each record preserves the cited work. "
        ) * 45,
        encoding="utf-8",
    )
    metadata = {
        "title": "A cited article 1",
        "subtitle": "Browser edited subtitle",
        "authors": [{"name": "John Smith", "given": "John", "family": "Smith"}],
        "editors": [{"name": "Ada Editor", "given": "Ada", "family": "Editor"}],
        "year": 2020,
        "journal": "Journal of Tests",
        "volume": "12",
        "issue": "3",
        "pages": "10-20",
    }
    controller = GuidedFetchController(str(tmp_path))
    payload = source_payload(
        file_path=str(original), tier="fulltext",
        source_ref="https://example.test/source",
    )
    payload["source_metadata"] = metadata
    controller.stage_source(
        "r1",
        payload,
        expected_task_id="fetch:r1",
        expected_task_generation=0,
    )
    assert controller.proceed()["proceeded"] is True

    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        reference = repo.get_reference("r1")
        answer = repo.get_latest_task_answer("fetch:r1")
        assert reference is not None and reference.raw_entry == citation
        assert answer is not None and answer.accepted_for_processing is True
        assert answer.raw_payload["source_metadata"]["subtitle"] == metadata["subtitle"]
        assert answer.raw_payload["source_metadata"]["editors"] == metadata["editors"]
        source_answer = answer.raw_payload
    finally:
        repo.close()

    authenticated_supplier, controlled_ingress = (
        fetch_answers._controlled_answer_source_provenance(str(tmp_path), "fetch:r1")
    )
    supplied_by, supplied_via = fetch_answers._source_provenance_for_answer(
        source_answer, authenticated_supplier, controlled_ingress,
    )
    admitted = fetch_answers._admit_controlled_fetch_answer(
        str(tmp_path), ref_id="r1", answer=source_answer, origin="webfetch",
        supplied_by=supplied_by, supplied_via=supplied_via,
    )

    assert admitted["status"] == "stored"
    item = catalog.inventory(str(tmp_path))["items"][0]
    assert item["raw_entry"] == citation
    assert item["year"] == 2020
    assert item["journal"] == "Journal of Tests"
    assert item["pages"] == "10-20"
    assert item["metadata"]["subtitle"] == "Browser edited subtitle"
    assert item["authors"][0]["family"] == "Smith"
    assert item["metadata"]["editors"][0]["family"] == "Editor"

    from core.app.commands.tasks import request_guided_fulltext
    from core.app.guided_fetch import build_source_inventory

    repo = RunRepository.open(str(tmp_path))
    try:
        repo.apply_task("fetch:r1")
        repo.update_run_phase("fetch")
        repo.update_run_status("paused")
        previous = repo.list_source_texts("r1")[0]
    finally:
        repo.close()

    with pytest.raises(ValueError, match="eligible for full-text retrieval"):
        request_guided_fulltext(str(tmp_path), "r1")
    replacement_task = request_guided_fulltext(str(tmp_path), "r1", replace_existing=True)
    assert request_guided_fulltext(str(tmp_path), "r1", replace_existing=True) == replacement_task

    replacement = tmp_path / "replacement-edition.txt"
    replacement.write_text(
        original.read_text(encoding="utf-8") + "\nThe replacement includes a new appendix.",
        encoding="utf-8",
    )
    controller = GuidedFetchController(str(tmp_path))
    controller.stage_source("r1", source_payload(file_path=str(replacement)))

    def current_source():
        inventory = build_source_inventory(str(tmp_path), focus_ref_id="r1")
        return inventory["references"][0]["fetch"]["best_source"]

    assert current_source()["sha256"] == previous.sha256
    assert controller.proceed()["proceeded"] is True
    assert current_source()["sha256"] == previous.sha256
    fetch_answers._ingest_fetch_answers({"run_dir": str(tmp_path)})
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        assert repo.get_task(replacement_task).status == "applied"
        newest = repo.list_source_texts("r1")[0]
        assert newest.sha256 != previous.sha256
        assert current_source()["sha256"] == newest.sha256
        assert "The replacement includes a new appendix." in (tmp_path / newest.stored_path).read_text(encoding="utf-8")
        assert Path(source_answer["file_path"]).read_text(encoding="utf-8") == original.read_text(encoding="utf-8")
    finally:
        repo.close()


def test_conflicting_browser_identity_metadata_is_rejected_before_catalogue_write(tmp_path):
    from core.app.library import catalog

    citation = (
        "Smith J (2020) A cited article 1. Journal of Tests 12(3): 10-20. "
        "doi:10.5555/cited.1"
    )
    _run_with_browser_task(tmp_path, grouped=False, citation=citation)
    initial_catalogue = catalog.inventory(str(tmp_path))["items"]
    original = tmp_path / "conflicting-browser-metadata.txt"
    original.write_text("A cited article 1. " + "Full text content. " * 60, encoding="utf-8")
    controller = GuidedFetchController(str(tmp_path))

    with pytest.raises(ValueError, match="source metadata doi conflicts"):
        controller.stage_source(
            "r1",
            {
                **source_payload(
                    file_path=str(original), tier="fulltext",
                    source_ref="https://example.test/source",
                ),
                "source_metadata": {"doi": "10.5555/a-different-work"},
            },
            expected_task_id="fetch:r1",
            expected_task_generation=0,
        )

    final_catalogue = catalog.inventory(str(tmp_path))["items"]
    assert final_catalogue == initial_catalogue
    assert all(item.get("doi") != "10.5555/a-different-work" for item in final_catalogue)


@pytest.mark.parametrize(
    ("skip_remaining_confirmed", "expected_intent_count"),
    [(False, 0), (True, 1)],
)
def test_proceed_journals_identity_skip_only_with_explicit_confirmation(
    tmp_path, skip_remaining_confirmed, expected_intent_count,
):
    _run_with_browser_task(tmp_path)
    original = tmp_path / "confirmed.txt"
    original.write_text("The exact source supplied in Guided Fetch.", encoding="utf-8")
    controller = GuidedFetchController(str(tmp_path))
    controller.stage_source("r1", source_payload(file_path=str(original)))

    result = controller.proceed(
        skip_remaining_confirmed=skip_remaining_confirmed,
    )

    assert result["proceeded"] is True
    stage_state = tasks.load_guided_fetch_stage_artifacts(str(tmp_path))
    stage_record = stage_state["latest"][hashlib.sha256(b"r1").hexdigest()[:16]]["record"]
    intents = stage_state["identity_skip_intents"]
    assert len(intents) == expected_intent_count
    if intents:
        intent = intents[0]
        assert intent["action"] == "identity_skip"
        assert intent["actor_type"] == "user"
        assert intent["task_id"] == "browser:one"
        assert intent["task_generation"] == stage_record["task_generation"]
        assert intent["ref_id"] == "r1"
        assert intent["source_tier"] == stage_record["source_tier"]
        assert intent["source_sha256"] == stage_record["sha256"]
        assert intent["source_stage_event_id"] == stage_record["event_id"]
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        answer = repo.get_latest_task_answer("browser:one")
        task = repo.get_task("browser:one")
        assert answer is not None and task is not None
        assert answer.generation == task.generation
        item = answer.raw_payload["items"][0]
        assert "keep_unverified_identity_review" not in item
        assert item["guided_fetch"] is True
        assert item["ref_id"] == "r1"
    finally:
        repo.close()


def test_agent_cannot_record_guided_identity_skip_confirmation(tmp_path):
    _run_with_browser_task(tmp_path)
    controller = GuidedFetchController(str(tmp_path), agent_identity="codex-agent")

    with pytest.raises(ValueError, match="human operator"):
        controller.proceed(skip_remaining_confirmed=True)

    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        assert repo.get_latest_task_answer("browser:one") is None
    finally:
        repo.close()


def test_malformed_identity_skip_event_fails_closed(tmp_path):
    _run_with_browser_task(tmp_path)
    original = tmp_path / "confirmed.txt"
    original.write_text("The exact source supplied in Guided Fetch.", encoding="utf-8")
    controller = GuidedFetchController(str(tmp_path))
    controller.stage_source("r1", source_payload(file_path=str(original)))
    controller.proceed(skip_remaining_confirmed=True)

    ref_key = hashlib.sha256(b"r1").hexdigest()[:16]
    stage_dir = tmp_path / "sources" / "guided_fetch_stages" / ref_key
    event_path = max(
        (path for path in stage_dir.glob("*.json") if path.name != ""),
        key=lambda path: path.name,
    )
    event = json.loads(event_path.read_text(encoding="utf-8"))
    assert event["action"] == "identity_skip"
    event["actor_type"] = "agent"
    event_path.write_text(json.dumps(event, sort_keys=True), encoding="utf-8")

    loaded = tasks.load_guided_fetch_stage_artifacts(str(tmp_path))
    assert ref_key in loaded["issues"]
    assert not loaded["identity_skip_intents"]


def test_partial_browser_group_replacement_and_discard_survive_restart(tmp_path):
    _run_with_browser_task(tmp_path, ("r1", "r2"))
    first = tmp_path / "first.txt"
    replacement = tmp_path / "replacement.txt"
    discarded = tmp_path / "discarded.txt"
    first.write_text("First confirmed source.", encoding="utf-8")
    replacement.write_text("Replacement abstract.", encoding="utf-8")
    discarded.write_text("Source later discarded.", encoding="utf-8")

    controller = GuidedFetchController(str(tmp_path))
    controller.stage_source("r1", source_payload(file_path=str(first)))
    controller.stage_source(
        "r1", source_payload(
            file_path=str(replacement), tier="abstract",
            source_ref="https://example.test/replacement",
        ),
    )
    controller.stage_source("r2", source_payload(file_path=str(discarded)))
    assert controller.discard_source("r2") is True

    staged = build_source_inventory(str(tmp_path))["staged_sources"]
    assert [item["ref_id"] for item in staged] == ["r1"]
    assert staged[0]["source_tier"] == "abstract"
    assert Path(staged[0]["file_path"]).read_text(encoding="utf-8") == "Replacement abstract."

    resumed = GuidedFetchController(str(tmp_path))
    result = resumed.proceed()

    assert result["proceeded"] is True
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        answer = repo.get_latest_task_answer("browser:one")
        assert answer is not None and answer.accepted_for_processing is True
        items = answer.raw_payload["items"]
        assert [item["ref_id"] for item in items] == ["r1", "r2"]
        assert items[0]["found"] is True
        assert items[0]["source_tier"] == "abstract"
        assert items[1]["found"] is False
        assert items[1]["disposition"] == "user_waived"
    finally:
        repo.close()
    assert len(list((tmp_path / "sources" / "guided_fetch_stages").rglob("*.json"))) == 4


@pytest.mark.parametrize("target", ["controlled_file", "stage_record"])
def test_tampered_latest_committed_stage_fails_closed_without_older_fallback(tmp_path, target):
    _run_with_browser_task(tmp_path)
    old_source = tmp_path / "old.txt"
    latest_source = tmp_path / "latest.txt"
    old_source.write_text("Older confirmed source.", encoding="utf-8")
    latest_source.write_text("Latest confirmed source.", encoding="utf-8")
    controller = GuidedFetchController(str(tmp_path))
    controller.stage_source("r1", source_payload(file_path=str(old_source)))
    controller.stage_source("r1", source_payload(file_path=str(latest_source)))
    latest = build_source_inventory(str(tmp_path))["staged_sources"][0]
    if target == "controlled_file":
        Path(latest["file_path"]).write_text("tampered bytes", encoding="utf-8")
    else:
        record_path = sorted((tmp_path / "sources" / "guided_fetch_stages").rglob("*.json"))[-1]
        record_path.write_text("{broken record", encoding="utf-8")

    resumed = GuidedFetchController(str(tmp_path))

    assert resumed._staged == {}
    assert "r1" in resumed._stage_issues
    assert "r1" in {
        item["ref_id"] for item in build_source_inventory(str(tmp_path))["staging_issues"]
    }
    with pytest.raises(ValueError, match="draft|stage"):
        resumed.proceed()


@pytest.mark.parametrize("has_predecessor", [True, False])
def test_corrupt_replacement_before_identity_skip_blocks_fallback_until_restage(
    tmp_path, has_predecessor,
):
    _run_with_browser_task(tmp_path)
    older = tmp_path / "older.txt"
    replacement = tmp_path / "replacement.txt"
    recovered_source = tmp_path / "reconfirmed.txt"
    older.write_text("Older confirmed source.", encoding="utf-8")
    replacement.write_text("Replacement confirmed source.", encoding="utf-8")
    recovered_source.write_text("Explicitly reconfirmed source.", encoding="utf-8")

    def interrupt_answer_submission(*_args, **_kwargs):
        raise RuntimeError("simulated answer submission interruption")

    controller = GuidedFetchController(
        str(tmp_path), admit=interrupt_answer_submission,
    )
    if has_predecessor:
        controller.stage_source("r1", source_payload(file_path=str(older)))
    controller.stage_source("r1", source_payload(file_path=str(replacement)))
    with pytest.raises(RuntimeError, match="simulated answer submission interruption"):
        controller.proceed(skip_remaining_confirmed=True)

    staged_record = controller._staged_records["r1"]
    ref_key = hashlib.sha256(b"r1").hexdigest()[:16]
    stage_dir = tmp_path / "sources" / "guided_fetch_stages" / ref_key
    replacement_event = stage_dir / (
        f"{staged_record['sequence']:08d}-{staged_record['event_id']}.json"
    )
    replacement_event.write_text("{broken replacement event", encoding="utf-8")

    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        assert repo.get_task("browser:one").status == "pending"
    finally:
        repo.close()

    state = tasks.load_guided_fetch_stage_artifacts(str(tmp_path))
    assert ref_key in state["issues"]
    assert ref_key not in state["latest"]
    assert state["identity_skip_intents"] == []

    resumed = GuidedFetchController(str(tmp_path))
    assert resumed._staged == {}
    assert "r1" in resumed._stage_issues
    with pytest.raises(ValueError, match="draft|stage"):
        resumed.proceed()
    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        assert repo.get_task("browser:one").status == "pending"
    finally:
        repo.close()

    resumed.stage_source("r1", source_payload(file_path=str(recovered_source)))
    recovered = tasks.load_guided_fetch_stage_artifacts(str(tmp_path))
    assert ref_key not in recovered["issues"]
    assert recovered["latest"][ref_key]["record"]["action"] == "stage"
    assert Path(recovered["latest"][ref_key]["payload"]["file_path"]).read_text(
        encoding="utf-8",
    ) == "Explicitly reconfirmed source."
    assert recovered["identity_skip_intents"] == []


@pytest.mark.parametrize("grouped", [True, False])
def test_task_generation_change_does_not_restore_a_confirmed_draft(tmp_path, grouped):
    _run_with_browser_task(tmp_path, grouped=grouped)
    task_id = "browser:one" if grouped else "fetch:r1"
    original = tmp_path / "confirmed.txt"
    original.write_text("Confirmed source for generation zero.", encoding="utf-8")
    controller = GuidedFetchController(str(tmp_path))
    controller.stage_source("r1", source_payload(file_path=str(original)))

    repo = RunRepository.open(str(tmp_path))
    try:
        task = repo.get_task(task_id)
        payload = dict(task.task_payload)
        repo.mark_task_answered(task_id)
        repo.reopen_task(task_id, task_payload=payload)
        assert repo.get_task(task_id).generation == 1
    finally:
        repo.close()

    resumed = GuidedFetchController(str(tmp_path))
    assert resumed._staged == {}
    assert "r1" in resumed._stage_issues
    with pytest.raises(ValueError, match=r"Source \[1\].*generation"):
        resumed.proceed()

    # An explicit fresh confirmation binds the retained file to the current task.
    assert original.is_file()
    resumed.stage_source("r1", source_payload(file_path=str(original)))
    assert resumed._stage_issues == {}
    assert resumed._staged_records["r1"]["task_generation"] == 1


class _DirectAuthorityClient:
    def __init__(self, authority: FileAuthority):
        self.authority = authority

    def enroll(self, run_dir: str):
        return self.authority.enroll(run_dir, caller_role="trusted_writer")

    def check(self, run_dir: str):
        return self.authority.check(run_dir, authenticated_caller="uid:test")

    def check_content_store(self, run_dir: str):
        return self.authority.check_content_store(authenticated_caller="uid:test")

    def begin_transition(
        self, run_dir: str, checkpoint_kind: str, *, transition_id: str,
        content_store_required: bool,
    ):
        return self.authority.begin_transition(
            run_dir, checkpoint_kind=checkpoint_kind,
            caller_role="trusted_writer", authenticated_caller="uid:test",
            authenticated_process="process:test", transition_id=transition_id,
            content_store_required=content_store_required,
        )

    def commit_transition(self, run_dir: str, lease_id: str):
        return self.authority.commit_transition(
            run_dir, lease_id=lease_id, caller_role="trusted_writer",
            authenticated_caller="uid:test", authenticated_process="process:test",
        )

    def abort_transition(self, run_dir: str, lease_id: str, reason: str):
        return self.authority.abort_transition(
            run_dir, lease_id=lease_id, reason=reason,
            caller_role="trusted_writer", authenticated_caller="uid:test",
            authenticated_process="process:test",
        )

    def recover_pipeline_transition(self, run_dir: str):
        return self.authority.recover_pipeline_transition(
            run_dir, caller_role="trusted_writer", authenticated_caller="uid:test",
            authenticated_process="process:resume",
        )


def _protected_gate(tmp_path, protected_root, *, content_store_root=None) -> RunIntegrityGate:
    authority_root = tmp_path / "authority"
    authority_root.mkdir()
    key_file = authority_root / "key"
    key_file.write_text("k" * 64, encoding="ascii")
    os.chmod(key_file, 0o600)
    authority = FileAuthority(
        authority_root=str(authority_root), key_file=str(key_file),
        protected_root=str(protected_root), authority_id="guided-stage-test",
        content_store_root=content_store_root,
        enforce_permissions=False,
        owner_liveness=lambda _owner: "dead",
    )
    return RunIntegrityGate(_DirectAuthorityClient(authority))


def test_uncommitted_later_stage_does_not_hide_committed_stage_after_recovery(
    monkeypatch, tmp_path,
):
    protected_root = tmp_path / "protected"
    protected_root.mkdir()
    run_dir = protected_root / "run"
    _run_with_browser_task(
        run_dir, assurance=ExecutionAssuranceRecord(
            "agent", "agent_attested", agent_identity="test-runner",
        ),
    )
    gate = _protected_gate(tmp_path, protected_root)
    gate.enroll(str(run_dir))
    monkeypatch.setattr(tasks, "_answer_gate", lambda _args: gate)

    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("Committed source.", encoding="utf-8")
    second.write_text("Interrupted replacement.", encoding="utf-8")
    controller = GuidedFetchController(
        str(run_dir), admit=lambda *_args, **_kwargs: {"answer_id": "test"},
    )
    controller.stage_source("r1", source_payload(file_path=str(first)))

    commit = gate.client.commit_transition

    def interrupt_before_checkpoint(_run_dir: str, _lease_id: str):
        raise KeyboardInterrupt("simulated process death before checkpoint commit")

    monkeypatch.setattr(gate.client, "commit_transition", interrupt_before_checkpoint)
    try:
        controller.stage_source("r1", source_payload(file_path=str(second)))
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("second stage should stop before its signed commit")
    monkeypatch.setattr(gate.client, "commit_transition", commit)

    before_recovery = tasks.load_guided_fetch_stage_artifacts(str(run_dir))
    ref_key = hashlib.sha256(b"r1").hexdigest()[:16]
    latest = before_recovery["latest"][ref_key]
    assert latest["record"]["sequence"] == 1
    assert Path(latest["payload"]["file_path"]).read_text(encoding="utf-8") == "Committed source."

    recovered = gate.recover_pipeline_transition(str(run_dir))
    assert recovered["status"] == "recovered"
    resumed = GuidedFetchController(
        str(run_dir), admit=lambda *_args, **_kwargs: {"answer_id": "test"},
    )
    assert Path(resumed._staged["r1"]["file_path"]).read_text(encoding="utf-8") == "Committed source."
    assert resumed.proceed()["submitted_task_ids"] == ["browser:one"]


def test_partial_admission_restart_restores_only_unanswered_fetch_task(tmp_path):
    _run_with_browser_task(tmp_path, ("r1", "r2"), grouped=False)
    original = tmp_path / "confirmed.txt"
    original.write_text("Confirmed source content.", encoding="utf-8")

    def admit_until_second(run_dir, task_id, payload, **kwargs):
        if task_id == "fetch:r2":
            raise OSError("simulated second admission failure")
        return tasks.admit_fetch_payload(run_dir, task_id, payload, **kwargs)

    controller = GuidedFetchController(str(tmp_path), admit=admit_until_second)
    for ref_id in ("r1", "r2"):
        controller.stage_source(ref_id, source_payload(file_path=str(original)))
    original.unlink()

    with pytest.raises(OSError, match="second admission"):
        controller.proceed()
    assert controller.summary["submitted_task_ids"] == ["fetch:r1"]

    resumed = GuidedFetchController(str(tmp_path))
    assert set(resumed._staged) == {"r2"}
    assert [item["ref_id"] for item in build_source_inventory(str(tmp_path))["staged_sources"]] == ["r2"]
    assert resumed.proceed()["submitted_task_ids"] == ["fetch:r2"]
    assert GuidedFetchController(str(tmp_path)).proceed()["submitted_task_ids"] == []

    repo = RunRepository.open_readonly(str(tmp_path))
    try:
        for ref_id in ("r1", "r2"):
            answers = repo.list_task_answers(f"fetch:{ref_id}")
            assert len(answers) == 1
            assert answers[0].accepted_for_processing is True
            assert answers[0].raw_payload["found"] is True
    finally:
        repo.close()


@pytest.fixture()
def library_root(tmp_path, monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    return tmp_path


def _library_refresh_run(
    run_dir, *, grouped=False, ref_ids=("r1",), resolved=True, assurance=None,
    arxiv=False,
):
    citation = (
        "Smith J (2020) Deterministic identity for shared research sources. "
        "Journal of Tests 12(3): 10-20. doi:10.5555/cited.1"
    )
    if arxiv:
        citation = citation.replace("10.5555/cited.1", "10.48550/arXiv.2001.12345v2")
    _run_with_browser_task(
        run_dir, ref_ids, grouped=grouped, citation=citation, assurance=assurance,
    )
    repo = RunRepository.open(str(run_dir))
    try:
        references = {
            item["id"]: item for item in repo.effective_parse_payload()["references"]
        }
        if resolved:
            for ref_id, reference in references.items():
                repo.upsert_resolve_result(ref_id, {
                    "status": "resolved", "via": "crossref",
                    "matched_title": reference["title"],
                    "resolved_identifier": {
                        "type": "doi", "value": reference["doi"], "validated_via": "crossref",
                    },
                    "reference_status_tag": "verified", "fabrication_risk": "low", "attempts": [],
                })
        repo.mark_run_phase("fetch", status="paused")
        return str(run_dir), references
    finally:
        repo.close()


def _publish_library_fulltext(root, reference, *, arxiv_header=""):
    from core.app.library.importer import LibraryImporter

    title = reference["title"]
    text = (
        f"{title}\nJohn Smith\n2020\nDOI: {reference['doi']}\n{arxiv_header}"
        "Abstract\nWe examine the reliability of reference identification.\n"
        "Introduction\n"
        + "Independent readers can verify the identity and provenance of this document. " * 18
    )
    original = root / "library-source.txt"
    original.write_text(text, encoding="utf-8")
    importer = LibraryImporter(str(root / "runs" / "library-seed"), dict(os.environ), [reference])
    inspected, = importer.inspect([str(original)])
    assert inspected["status"] == "identified", inspected.get("reason")
    saved, = importer.save([inspected], protect_existing_fulltext=True)
    assert saved["status"] == "stored", saved.get("reason")
    return original


def test_paused_guided_fetch_materializes_new_library_fulltext_with_provenance(library_root, monkeypatch):
    from core.fetch.storage import content_store
    from core.resolve import sources

    runs = library_root / "runs"
    run_dir, refs = _library_refresh_run(
        runs / "active",
        assurance=ExecutionAssuranceRecord("agent", "agent_attested", agent_identity="test-runner"),
    )
    sources.store_text(
        run_dir, refs["r1"], "abstract", "crossref", "A preserved abstract.",
        source_ref="resolve:crossref", record_in_library=False,
    )
    content_store.preflight(run_dir)
    gate = _protected_gate(library_root, runs, content_store_root=content_store.storage_root(run_dir))
    gate.enroll(run_dir)
    monkeypatch.setattr(RunIntegrityGate, "from_environment", classmethod(lambda cls: gate))
    controller = GuidedFetchController(run_dir)
    assert controller.refresh_library_sources() == []
    original = _publish_library_fulltext(library_root, refs["r1"])
    gate.client.authority.enroll_content_store(caller_role="trusted_writer")

    assert controller.refresh_library_sources() == ["r1"]
    assert controller.refresh_library_sources() == []
    assert gate.preflight(run_dir)["status"] == "clean"
    assert controller.proceed()["proceeded"] is True
    repo = RunRepository.open_readonly(run_dir)
    try:
        rows = repo.list_source_texts("r1")
        abstract, = [row for row in rows if row.tier == "abstract"]
        assert Path(run_dir, abstract.stored_path).read_text() == "A preserved abstract."
        source, = [row for row in rows if row.tier == "fulltext"]
        assert source.sha256 == hashlib.sha256(Path(run_dir, source.stored_path).read_bytes()).hexdigest()
        assert Path(run_dir, source.stored_path).read_text(encoding="utf-8").strip() == original.read_text(encoding="utf-8").strip()
        assert source.source_ref == str(original)
        assert source.identity_status == "user_library_reviewed"
        assert source.mapping == source.supplied_via == "user_library_review"
        assert source.supplied_by == source.origin == "user"
        assert repo.get_task("fetch:r1").status == "applied"
    finally:
        repo.close()


def test_library_refresh_leaves_a_text_with_an_unreadable_source_address(library_root, monkeypatch):
    from core.fetch.storage import content_store

    run_dir, refs = _library_refresh_run(library_root / "runs" / "active")
    _publish_library_fulltext(library_root, refs["r1"])
    find = content_store.find_reusable_parsed_text

    def _with_unreadable_source(*args, **kwargs):
        found = find(*args, **kwargs)
        return found and dict(found, source_ref="http://[www.example.org]/paper.html")

    monkeypatch.setattr(content_store, "find_reusable_parsed_text", _with_unreadable_source)

    assert GuidedFetchController(run_dir).refresh_library_sources() == []


def test_library_refresh_reuses_a_text_for_a_reference_with_an_unreadable_url(
    library_root, monkeypatch,
):
    run_dir, refs = _library_refresh_run(library_root / "runs" / "active")
    _publish_library_fulltext(library_root, refs["r1"])
    payload = RunRepository.effective_parse_payload

    def _with_unreadable_url(repo):
        value = payload(repo)
        for reference in value["references"]:
            reference["url"] = "http://[www.example.org]/paper.html"
        return value

    monkeypatch.setattr(RunRepository, "effective_parse_payload", _with_unreadable_url)

    assert GuidedFetchController(run_dir).refresh_library_sources() == ["r1"]


def test_library_refresh_respects_staged_draft_and_retries_after_discard(library_root):
    run_dir, refs = _library_refresh_run(library_root / "runs" / "active")
    controller = GuidedFetchController(run_dir)
    _publish_library_fulltext(library_root, refs["r1"])
    manual = library_root / "manual.txt"
    manual.write_text("An explicitly staged manual draft.", encoding="utf-8")
    other_window = GuidedFetchController(run_dir)
    other_window.stage_source("r1", source_payload(file_path=str(manual)))
    assert controller.refresh_library_sources() == []
    assert other_window.discard_source("r1") is True
    assert controller.refresh_library_sources() == ["r1"]


@pytest.mark.parametrize("case", ["group", "unverified", "active", "wrong_revision"])
def test_library_refresh_respects_admission_boundaries(library_root, case):
    run_dir, refs = _library_refresh_run(
        library_root / "runs" / "active", resolved=case != "unverified",
        grouped=case == "group", ref_ids=("r1", "r2") if case == "group" else ("r1",),
        arxiv=case == "wrong_revision",
    )
    _publish_library_fulltext(
        library_root, refs["r1"], arxiv_header="arXiv:2001.12345v1\n" if case == "wrong_revision" else "",
    )
    repo = RunRepository.open(run_dir)
    try:
        if case == "active":
            repo.update_run_status("active")
        assert GuidedFetchController(run_dir).refresh_library_sources() == []
        assert repo.list_source_texts("r1") == []
        task = repo.get_task("browser:one" if case == "group" else "fetch:r1")
        assert task.status == "pending"
    finally:
        repo.close()


def test_library_refresh_preserves_explicit_replacement_of_same_fulltext(library_root):
    run_dir, refs = _library_refresh_run(library_root / "runs" / "active")
    _publish_library_fulltext(library_root, refs["r1"])
    controller = GuidedFetchController(run_dir)
    assert controller.refresh_library_sources() == ["r1"]
    replacement_id = tasks.request_guided_fulltext(run_dir, "r1", replace_existing=True)
    assert controller.refresh_library_sources() == []
    repo = RunRepository.open_readonly(run_dir)
    try:
        assert len(repo.list_source_texts("r1")) == 1
        assert repo.get_task(replacement_id).status == "pending"
    finally:
        repo.close()


def test_library_refresh_accepts_matching_explicit_arxiv_revision(library_root):
    run_dir, refs = _library_refresh_run(library_root / "runs" / "active", arxiv=True)
    _publish_library_fulltext(library_root, refs["r1"], arxiv_header="arXiv:2001.12345v2\n")
    assert GuidedFetchController(run_dir).refresh_library_sources() == ["r1"]
    repo = RunRepository.open_readonly(run_dir)
    try:
        source, = repo.list_source_texts("r1")
        assert source.arxiv_version["version"] == 2
        assert repo.get_task("fetch:r1").status == "applied"
    finally:
        repo.close()


@pytest.mark.parametrize("change_generation", [False, True])
def test_library_refresh_retires_only_its_own_task_generation(monkeypatch, library_root, change_generation):
    from core.app.runtime import tasks as runtime_tasks

    run_dir, refs = _library_refresh_run(library_root / "runs" / "active")
    _publish_library_fulltext(library_root, refs["r1"])
    controller = GuidedFetchController(run_dir)
    update_task = runtime_tasks._update_task

    def interrupt_retirement(run, slot, handle, task, **options):
        monkeypatch.setattr(runtime_tasks, "_update_task", update_task)
        if change_generation:
            update_task(run, slot, handle, task, status="pending")
            return update_task(run, slot, handle, task, **options)
        raise OSError("temporary task storage failure")

    monkeypatch.setattr(runtime_tasks, "_update_task", interrupt_retirement)
    with pytest.raises((OSError, ValueError), match="temporary task storage failure|task changed"):
        controller.refresh_library_sources()
    assert controller.refresh_library_sources() == ([] if change_generation else ["r1"])
    repo = RunRepository.open_readonly(run_dir)
    try:
        source, = repo.list_source_texts("r1")
        assert Path(run_dir, source.stored_path).is_file()
        task = repo.get_task("fetch:r1")
        assert task.status == ("pending" if change_generation else "applied")
        assert task.generation == (1 if change_generation else 0)
    finally:
        repo.close()


@pytest.mark.parametrize("competitor", ["resume", "source"])
def test_library_refresh_serializes_other_process_before_publication(library_root, monkeypatch, competitor):
    import subprocess
    import sys
    from core.resolve import sources

    run_dir, refs = _library_refresh_run(library_root / "runs" / "active")
    _publish_library_fulltext(library_root, refs["r1"])
    materialize = sources.materialize_cached_text
    # The other process enters a real writer after the listener's final
    # eligibility check. A short lock timeout makes the contention deterministic.
    competing_writer = """
import sqlite3
import sys
from core.app.run import _claim_driver_session
from core.app.runtime.settings import RUN_LOCKED
from core.infra.db import connection, RunRepository
from core.resolve.sources import store_text
run, action = sys.argv[1:]
connection.DEFAULT_BUSY_TIMEOUT_MS = 100
try:
    if action == "resume":
        _claim_driver_session({"run_dir": run, "phase": "fetch"}, resumed=True)
    else:
        repo = RunRepository.open_readonly(run)
        try:
            ref, = repo.effective_parse_payload()["references"]
        finally:
            repo.close()
        store_text(run, ref, "fulltext", "manual", "concurrent input", record_in_library=False)
except sqlite3.OperationalError as exc:
    if "database is locked" not in str(exc):
        raise
    print("writer deferred")
except SystemExit as exc:
    # _claim_driver_session exits RUN_LOCKED when SQLite stays busy past the timeout.
    if exc.code != RUN_LOCKED:
        raise
    print("writer deferred")
"""

    def contend(run, reference, cached):
        result = subprocess.run(
            [sys.executable, "-c", competing_writer, run, competitor],
            capture_output=True, text=True, timeout=30, check=True,
        )
        assert result.stdout.strip() == "writer deferred"
        return materialize(run, reference, cached)

    monkeypatch.setattr(sources, "materialize_cached_text", contend)
    assert GuidedFetchController(run_dir).refresh_library_sources() == ["r1"]
    repo = RunRepository.open_readonly(run_dir)
    try:
        assert repo.get_run().status == "paused"
        assert repo.get_active_session() is None
        source, = repo.list_source_texts("r1")
        assert source.supplied_via == "user_library_review"
        assert repo.get_task("fetch:r1").status == "applied"
    finally:
        repo.close()

def test_library_refresh_preserves_other_windows_completed_queue_ocr(library_root, monkeypatch):
    from core.fetch.extraction import ocr
    from core.resolve import sources

    run_dir, refs = _library_refresh_run(library_root / "runs" / "active")
    scan = library_root / "queued-scan.pdf"
    scan.write_bytes(b"%PDF-1.4\nqueued scan")
    sources.park_unreadable(
        run_dir, refs["r1"], str(scan), origin="webfetch", reason="scan",
    )
    scan_info, = build_source_inventory(run_dir)["ocr_queue"]
    listener = GuidedFetchController(run_dir)
    other_window = GuidedFetchController(run_dir)
    monkeypatch.setattr(ocr, "ocr_pdf", lambda *args, **kwargs: (
        "The scanned document records the experiment and the results in detail. " * 40,
        "ocr:tesseract",
    ))
    outcome, = other_window.run_ocr([{"ref_id": "r1", "scan_id": scan_info["scan_id"]}])
    assert outcome["status"] == "done", outcome.get("reason")
    _publish_library_fulltext(library_root, refs["r1"])
    assert listener.refresh_library_sources() == []
    repo = RunRepository.open_readonly(run_dir)
    try:
        assert repo.list_source_texts("r1") == []
        assert repo.get_task("fetch:r1").status == "pending"
    finally:
        repo.close()
    assert other_window.discard_source("r1") is True
    assert listener.refresh_library_sources() == ["r1"]


def test_stage_paths_are_short_and_a_key_collision_fails_closed(tmp_path, monkeypatch):
    import re
    from core.app.commands import tasks_stage_validation

    _run_with_browser_task(tmp_path)
    original = tmp_path / "confirmed.txt"
    original.write_text("The exact source supplied in Guided Fetch.", encoding="utf-8")
    GuidedFetchController(str(tmp_path)).stage_source(
        "r1", source_payload(file_path=str(original)),
    )
    ref_key = hashlib.sha256(b"r1").hexdigest()[:16]
    assert tasks_stage_validation.guided_fetch_stage_key("r1") == ref_key
    stage_dir = tmp_path / "sources" / "guided_fetch_stages" / ref_key
    names = sorted(path.name for path in stage_dir.iterdir())
    assert len(names) == 2
    assert re.fullmatch(r"00000001-[0-9a-f]{12}\.json", names[1])
    assert re.fullmatch(r"00000001-[0-9a-f]{12}-source\.txt", names[0])
    assert ref_key in tasks.load_guided_fetch_stage_artifacts(str(tmp_path))["latest"]

    # A second reference whose truncated key collides must not inherit r1's draft.
    record = json.loads((stage_dir / names[1]).read_text(encoding="utf-8"))
    copy_name = f"00000002-{'b' * 12}-source.txt"
    (stage_dir / copy_name).write_bytes((stage_dir / names[0]).read_bytes())
    record.update(
        ref_id="r2", sequence=2, event_id="b" * 12,
        controlled_path=f"sources/guided_fetch_stages/{ref_key}/{copy_name}",
    )
    (stage_dir / f"00000002-{'b' * 12}.json").write_text(
        json.dumps(record, sort_keys=True), encoding="utf-8",
    )
    real_key = tasks_stage_validation.guided_fetch_stage_key
    monkeypatch.setattr(
        tasks_stage_validation, "guided_fetch_stage_key",
        lambda ref_id: real_key("r1") if ref_id == "r2" else real_key(ref_id),
    )
    state = tasks.load_guided_fetch_stage_artifacts(str(tmp_path))
    assert ref_key in state["issues"]
    assert ref_key not in state["latest"]


def test_existing_stage_copy_name_is_refused_and_left_unchanged(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core.app.commands import tasks_stage_journal

    _run_with_browser_task(tmp_path)
    original = tmp_path / "confirmed.txt"
    original.write_text("The exact source supplied in Guided Fetch.", encoding="utf-8")
    ref_key = hashlib.sha256(b"r1").hexdigest()[:16]
    stage_dir = tmp_path / "sources" / "guided_fetch_stages" / ref_key
    stage_dir.mkdir(parents=True)
    occupied = stage_dir / f"00000001-{'a' * 12}-source.txt"
    occupied.write_bytes(b"bytes already published")
    monkeypatch.setattr(
        tasks_stage_journal, "uuid",
        SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="a" * 32)),
    )

    with pytest.raises(ValueError):
        GuidedFetchController(str(tmp_path)).stage_source(
            "r1", source_payload(file_path=str(original)),
        )

    assert occupied.read_bytes() == b"bytes already published"
    assert not list(stage_dir.glob("*.json"))


def test_duplicate_stage_sequence_is_reported_as_damaged(tmp_path):
    _run_with_browser_task(tmp_path)
    original = tmp_path / "confirmed.txt"
    original.write_text("The exact source supplied in Guided Fetch.", encoding="utf-8")
    GuidedFetchController(str(tmp_path)).stage_source(
        "r1", source_payload(file_path=str(original)),
    )
    ref_key = hashlib.sha256(b"r1").hexdigest()[:16]
    stage_dir = tmp_path / "sources" / "guided_fetch_stages" / ref_key
    record_path = next(stage_dir.glob("00000001-*.json"))
    copy_path = next(stage_dir.glob("00000001-*-source.txt"))
    twin_id = "b" * 12 if "b" * 12 not in record_path.name else "c" * 12
    twin_copy = f"00000001-{twin_id}-source.txt"
    (stage_dir / twin_copy).write_bytes(copy_path.read_bytes())
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record.update(
        event_id=twin_id,
        controlled_path=f"sources/guided_fetch_stages/{ref_key}/{twin_copy}",
    )
    (stage_dir / f"00000001-{twin_id}.json").write_text(
        json.dumps(record, sort_keys=True), encoding="utf-8",
    )

    state = tasks.load_guided_fetch_stage_artifacts(str(tmp_path))

    assert ref_key in state["issues"]
    assert ref_key not in state["latest"]


def _foreign_ref_stage_state(tmp_path):
    _run_with_browser_task(tmp_path)
    original = tmp_path / "confirmed.txt"
    original.write_text("The exact source supplied in Guided Fetch.", encoding="utf-8")
    controller = GuidedFetchController(str(tmp_path))
    controller.stage_source("r1", source_payload(file_path=str(original)))
    state = tasks.load_guided_fetch_stage_artifacts(str(tmp_path))
    ref_key = hashlib.sha256(b"r1").hexdigest()[:16]
    foreign = dict(state["latest"][ref_key]["record"], ref_id="r2")
    state["latest"][ref_key] = dict(state["latest"][ref_key], record=foreign)
    return controller, state, foreign


def test_inventory_never_binds_a_stage_record_of_another_reference(tmp_path):
    from core.app.guided_fetch_inventory import _project_guided_fetch_stages

    _controller, state, foreign = _foreign_ref_stage_state(tmp_path)
    pending = {"r1": [{
        "kind": foreign["task_kind"], "task_id": foreign["task_id"],
        "task_generation": foreign["task_generation"],
    }]}

    staged, issues, _superseded = _project_guided_fetch_stages(state, pending, {"r1"})

    assert staged == []
    assert [item["ref_id"] for item in issues] == ["r1"]


def test_controller_never_binds_a_stage_record_of_another_reference(tmp_path, monkeypatch):
    controller, state, _foreign = _foreign_ref_stage_state(tmp_path)
    monkeypatch.setattr(controller, "_stage_artifact_loader", lambda _run: state)

    with pytest.raises(ValueError):
        controller._verify_staged_drafts()
