#!/usr/bin/env python3
# tests/test_user_source_confirmation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A source document the user supplies confirms the reference's identity."""
from __future__ import annotations

import copy
import hashlib
import json
import types
import unittest
from pathlib import Path

import pytest

from tests._bootstrap import *  # noqa: F401,F403
import tests.test_report_html_projection as projection_tests
from tests.test_infra import _current_fetch_task
from tests.test_recovery_regressions import make_run

from core.app.commands import report_bibliography
from core.app.guided_fetch import build_source_inventory
from core.infra.db import RunRepository
from core.report.human.projection import build_human_report_projection
from core.report.user_source_confirmation import (
    CONFIRMED_TAG,
    apply_user_source_confirmation,
    kept_unverified_refs,
    task_answer_refs,
)

LOW = "unverified_low_indexability"
ANSWERS = {"answer-1": "r2"}


def _entry(ref_id="r2", via="controlled_task_answer:answer-1", by="user", tier="fulltext", **extra):
    return {
        "source_text_id": f"src-{ref_id}", "ref_id": ref_id, "tier": tier,
        "supplied_by": by, "supplied_via": via, "sha256": "ab" * 32,
        "recorded_at": "2026-12-15T10:00:00Z", **extra,
    }


def _resolve(tag=LOW):
    return {"r2": {"status": "unverified", "reference_status_tag": tag, "tag_reason": "weak index"}}


def _derive(entries, tag=LOW, answers=ANSWERS):
    return apply_user_source_confirmation(_resolve(tag), entries, answers, ())["r2"]


class TestUserSourceConfirmation(unittest.TestCase):
    def test_controlled_task_answer_confirms_and_records_provenance(self):
        stored = _resolve()
        out = apply_user_source_confirmation(stored, [_entry()], ANSWERS, ())["r2"]
        self.assertEqual(out["reference_status_tag"], CONFIRMED_TAG)
        proof = out["user_source_confirmation"]
        self.assertEqual(proof["source_text_id"], "src-r2")
        self.assertEqual(proof["sha256"], "ab" * 32)
        self.assertEqual(proof["supplied_via"], "controlled_task_answer:answer-1")
        self.assertEqual(proof["original_reference_status_tag"], LOW)
        self.assertEqual(stored["r2"]["reference_status_tag"], LOW)  # stored row untouched
        self.assertEqual(out["status"], "unverified")  # resolver verdict not rewritten

    def test_user_manifest_row_supplied_in_this_run_confirms(self):
        # A fulltext-index.txt row without a Library-reuse marker is a fresh
        # supply by the user, exactly like a Guided-Fetch upload.
        out = _derive([_entry(via="user_manifest")])
        self.assertEqual(out["reference_status_tag"], CONFIRMED_TAG)
        proof = out["user_source_confirmation"]
        self.assertEqual(proof["supplied_via"], "user_manifest")
        self.assertNotIn("reused_from_library", proof)
        self.assertIn("confirmed by user:", out["tag_reason"])
        self.assertNotIn("reused", out["tag_reason"])

    def test_user_manifest_row_of_a_script_or_another_ref_does_not_confirm(self):
        self.assertEqual(_derive([_entry(via="user_manifest", by="script")])["reference_status_tag"], LOW)
        self.assertEqual(_derive([_entry(via="user_manifest", ref_id="r9")])["reference_status_tag"], LOW)
        self.assertEqual(_derive([_entry(via="user_manifest", tier="abstract")])["reference_status_tag"], LOW)

    def test_automatic_fetch_keeps_low_indexability(self):
        auto = _entry(by="script", via="webfetch_fulltext")
        self.assertEqual(_derive([auto])["reference_status_tag"], LOW)
        self.assertEqual(_derive([])["reference_status_tag"], LOW)

    def test_library_reuse_with_user_provenance_does_not_trigger(self):
        # Reuse carries the original supplier, but no answer of this run exists.
        reused = _entry(via="controlled_task_answer:answer-from-another-run")
        self.assertEqual(_derive([reused])["reference_status_tag"], LOW)
        self.assertEqual(_derive([_entry(via="user_library_review")])["reference_status_tag"], LOW)
        self.assertEqual(_derive([_entry(via="library_backup_import")])["reference_status_tag"], LOW)
        # An answer of this run that targets a different reference does not count.
        self.assertEqual(
            _derive([_entry()], answers={"answer-1": "r9"})["reference_status_tag"], LOW)

    def test_suspected_fabricated_and_identifier_errors_keep_their_status(self):
        for tag in (
            "suspected_fabricated", "identifier_error_unresolved",
            "identifier_error_weak_metadata", "verified_with_identifier_error",
            "unverified", "weak_metadata_match",
        ):
            self.assertEqual(_derive([_entry()], tag=tag)["reference_status_tag"], tag, tag)
            self.assertNotIn("user_source_confirmation", _derive([_entry()], tag=tag))

    def test_document_for_another_ref_id_does_not_trigger(self):
        self.assertEqual(_derive([_entry(ref_id="r9")])["reference_status_tag"], LOW)

    def test_abstract_tier_user_row_does_not_trigger(self):
        self.assertEqual(_derive([_entry(tier="abstract")])["reference_status_tag"], LOW)

    def test_task_answer_refs_reads_accepted_answers_of_this_run(self):
        answers = {
            "t1": [types.SimpleNamespace(answer_id="a1", accepted_for_processing=True),
                   types.SimpleNamespace(answer_id="a2", accepted_for_processing=False)],
        }
        repo = types.SimpleNamespace(
            list_tasks=lambda: [types.SimpleNamespace(task_id="t1", ref_id="r2"),
                                types.SimpleNamespace(task_id="t2", ref_id=None)],
            list_task_answers=lambda task_id: answers.get(task_id, []),
        )
        self.assertEqual(task_answer_refs(repo), {"a1": "r2"})

    def _attention_sources(self, resolve_entry):
        base = projection_tests.TestHumanReportProjection._run_projection(None)
        base["resolve_map"]["r2"] = resolve_entry
        result = build_human_report_projection(base).as_dict()
        return [item["ref_id"] for item in result["attention"] if item["entity"] == "source"]

    def test_confirmed_source_is_absent_from_source_to_inspect(self):
        flagged = {"status": "unverified", "reference_status_tag": LOW, "tag_reason": "weak"}
        self.assertIn("r2", self._attention_sources(copy.deepcopy(flagged)))
        confirmed = apply_user_source_confirmation(
            {"r2": flagged}, [_entry()], ANSWERS, ())["r2"]
        self.assertNotIn("r2", self._attention_sources(confirmed))
        # A user upload never clears a retraction.
        retracted = dict(confirmed, retracted=True)
        self.assertIn("r2", self._attention_sources(retracted))

    def test_locales_label_the_new_tag(self):
        root = Path(__file__).resolve().parents[1] / "core" / "report" / "human" / "assets" / "locales"
        en = json.loads((root / "en.json").read_text(encoding="utf-8"))
        it = json.loads((root / "it.json").read_text(encoding="utf-8"))
        self.assertEqual(en["messages"]["status.confirmed_by_user_source"],
                         "Identity confirmed by you (source you provided)")
        self.assertEqual(it["messages"]["status.confirmed_by_user_source"],
                         "Identità confermata da te (fonte fornita da te)")
        self.assertEqual(en["messages"]["status.confirmed_by_user_source_reused"],
                         "confirmed by user on {date}, reused from Library")
        self.assertEqual(it["messages"]["status.confirmed_by_user_source_reused"],
                         "confermato dall'utente il {date}, riutilizzato dalla Libreria")


    def test_explicit_keep_unverified_decision_wins_over_the_upload(self):
        out = apply_user_source_confirmation(
            _resolve(), [_entry()], ANSWERS, frozenset({"r2"}))["r2"]
        self.assertEqual(out["reference_status_tag"], LOW)
        self.assertNotIn("user_source_confirmation", out)
        # Another reference's decision does not block this one.
        out = apply_user_source_confirmation(
            _resolve(), [_entry()], ANSWERS, frozenset({"r9"}))["r2"]
        self.assertEqual(out["reference_status_tag"], CONFIRMED_TAG)

    def test_kept_unverified_refs_reads_decisions_and_fails_closed(self):
        decisions = {
            "src-r1": {"action": "keep_unverified", "ref_id": "r1"},
            "src-r2": {"action": "attest_identity", "ref_id": "r2"},
            "src-r3": None,
        }

        def lookup(source_id):
            if source_id == "src-r4":
                raise RuntimeError("binding incomplete")
            return decisions[source_id]

        repo = types.SimpleNamespace(source_identity_attestation_for=lookup)
        entries = [_entry(ref_id=f"r{i}") for i in (1, 2, 3, 4)]
        self.assertEqual(kept_unverified_refs(repo, entries), frozenset({"r1", "r4"}))


SUPPLIED_AT = "2026-12-10T23:30:00-05:00"  # the UTC date is the next day
SUPPLIED_ON = "2026-12-11"


def _reused(via="user_manifest", supplied_at=SUPPLIED_AT, **extra):
    row = _entry(via=via, library_reuse=True, library_checked_at="2026-12-19T08:00:00+00:00", **extra)
    if supplied_at is not None:
        row["library_user_supplied_at"] = supplied_at
    return row


class TestReusedUserSourceConfirmation(unittest.TestCase):
    def test_reused_rows_with_a_supply_date_confirm_for_both_origins(self):
        # The answer of a reused controlled_task_answer row belongs to another
        # run, so it is not looked up in this run's answers.
        for via in ("user_manifest", "controlled_task_answer:answer-from-another-run"):
            out = _derive([_reused(via=via)])
            self.assertEqual(out["reference_status_tag"], CONFIRMED_TAG, via)
            proof = out["user_source_confirmation"]
            self.assertIs(proof["reused_from_library"], True)
            self.assertEqual(proof["user_supplied_at"], SUPPLIED_AT)
            self.assertEqual(proof["user_supplied_on"], SUPPLIED_ON)
            self.assertEqual(proof["original_reference_status_tag"], LOW)
            self.assertIn(f"confirmed by user on {SUPPLIED_ON}, reused from Library", out["tag_reason"])

    def test_reused_row_without_a_usable_supply_date_keeps_its_tag(self):
        for supplied_at in (None, "", "yesterday", "2026-12-10T08:00:00", 20261210):
            for via in ("user_manifest", "controlled_task_answer:answer-from-another-run"):
                out = _derive([_reused(via=via, supplied_at=supplied_at)])
                self.assertEqual(out["reference_status_tag"], LOW, (via, supplied_at))
                self.assertNotIn("user_source_confirmation", out)

    def test_library_last_check_date_is_not_a_supply_date(self):
        # library_checked_at alone must never stand in for the supply date.
        row = _reused(supplied_at=None)
        self.assertIn("library_checked_at", row)
        self.assertEqual(_derive([row])["reference_status_tag"], LOW)

    def test_a_row_from_the_library_is_never_reported_as_fresh(self):
        # Even with an answer of this run, the reuse marker decides.
        out = _derive([_reused(via="controlled_task_answer:answer-1")])
        self.assertIs(out["user_source_confirmation"]["reused_from_library"], True)
        # A reused row that lost its date is not rescued by a matching answer.
        out = _derive([_reused(via="controlled_task_answer:answer-1", supplied_at=None)])
        self.assertEqual(out["reference_status_tag"], LOW)

    def test_malformed_reuse_markers_fail_closed(self):
        broken = _entry(via="user_manifest", library_reuse=False, library_user_supplied_at=SUPPLIED_AT)
        self.assertEqual(_derive([broken])["reference_status_tag"], LOW)
        # A Library date without the reuse marker is a defect, not a fresh row.
        orphan = _entry(via="user_manifest", library_user_supplied_at=SUPPLIED_AT)
        self.assertEqual(_derive([orphan])["reference_status_tag"], LOW)

    def test_reused_rows_of_other_suppliers_or_origins_do_not_confirm(self):
        self.assertEqual(_derive([_reused(by="script")])["reference_status_tag"], LOW)
        self.assertEqual(_derive([_reused(ref_id="r9")])["reference_status_tag"], LOW)
        for via in ("user_library_review", "library_backup_import", "webfetch_fulltext"):
            self.assertEqual(_derive([_reused(via=via)])["reference_status_tag"], LOW, via)

    def test_a_document_supplied_in_this_run_outranks_a_reused_one(self):
        fresh = _entry(via="user_manifest", recorded_at="2026-12-01T00:00:00Z", source_text_id="src-fresh")
        reused = _reused(recorded_at="2026-12-19T00:00:00Z", source_text_id="src-reused")
        proof = _derive([reused, fresh])["user_source_confirmation"]
        self.assertEqual(proof["source_text_id"], "src-fresh")
        self.assertNotIn("reused_from_library", proof)

    def test_keep_unverified_still_wins_over_a_reused_confirmation(self):
        out = apply_user_source_confirmation(_resolve(), [_reused()], ANSWERS, frozenset({"r2"}))["r2"]
        self.assertEqual(out["reference_status_tag"], LOW)


STORE_REF = {
    "id": "ref-1", "ref_number": 1, "raw_entry": "Smith J. Example article. Journal. 2020.",
    "title": "Example article", "doi": "10.1000/example", "pmid": None, "isbn": None,
    "url": None, "year": 2020, "ay_surname": "smith", "ay_year": 2020,
}
STORE_TEXT = "Example article full text."


def _store_run(tmp_path, name):
    from core.infra.db import RunRepository

    run = str(tmp_path / name)
    repo = RunRepository.create(
        run, run_id=name, input_path="C:\\paper.pdf", input_sha256="abc123",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture-1",
    )
    repo.replace_parse_payload(claims=[], references=[dict(STORE_REF)], citations=[])
    repo.close()
    return run


def _parsed_row(run):
    from core.fetch.storage import content_store

    rows = content_store.debug_snapshot(run)["tables"]["parsed_texts"]
    assert len(rows) == 1
    return rows[0]


def test_library_row_records_the_user_supply_and_keeps_it_across_later_stores(tmp_path, monkeypatch):
    from core.fetch.storage import content_store, content_store_parsed
    from core.resolve import sources

    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    run = _store_run(tmp_path, "run-1")

    def store(text, by="user"):
        sources.store_text(run, dict(STORE_REF), "fulltext", "user", text, supplied_by=by,
                           supplied_via="user_manifest", file_format="txt",
                           library_ref=dict(STORE_REF))

    store(STORE_TEXT)
    supplied = _parsed_row(run)["created_at"]
    # A later store of the same text by the same supplier is not a new supply.
    monkeypatch.setattr(content_store_parsed, "_now", lambda: "2027-01-01T00:00:00+00:00")
    store(STORE_TEXT)
    row = _parsed_row(run)
    assert row["created_at"] == supplied
    assert row["last_verified_at"] == "2027-01-01T00:00:00+00:00"
    # Other content or another supplier restarts it.
    monkeypatch.setattr(content_store_parsed, "_now", lambda: "2027-02-01T00:00:00+00:00")
    store(STORE_TEXT + " Revised.")
    assert _parsed_row(run)["created_at"] == "2027-02-01T00:00:00+00:00"
    monkeypatch.setattr(content_store_parsed, "_now", lambda: "2027-03-01T00:00:00+00:00")
    store(STORE_TEXT + " Revised.", by="script")
    assert _parsed_row(run)["created_at"] == "2027-03-01T00:00:00+00:00"
    # The reuse lookup exposes it for user rows only.
    store(STORE_TEXT + " Revised.", by="user")
    row = _parsed_row(run)
    run2 = _store_run(tmp_path, "run-2")
    cached = content_store.find_reusable_parsed_text(run2, dict(STORE_REF), tiers=("fulltext",))
    assert cached["user_supplied_at"] == row["created_at"] == "2027-03-01T00:00:00+00:00"
    assert cached["last_verified_at"] == row["last_verified_at"]


def test_a_confirming_supply_of_the_same_text_restarts_the_supply_date(tmp_path, monkeypatch):
    from core.fetch.storage import content_store_parsed
    from core.resolve import sources

    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    run = _store_run(tmp_path, "run-1")

    def store(via):
        sources.store_text(run, dict(STORE_REF), "fulltext", "user", STORE_TEXT,
                           supplied_by="user", supplied_via=via, file_format="txt",
                           library_ref=dict(STORE_REF))

    monkeypatch.setattr(content_store_parsed, "_now", lambda: "2027-01-01T00:00:00+00:00")
    store("user_fulltext")
    assert _parsed_row(run)["created_at"] == "2027-01-01T00:00:00+00:00"
    # The same supplier, the same text, a different way of supplying it: a new act.
    monkeypatch.setattr(content_store_parsed, "_now", lambda: "2027-02-01T00:00:00+00:00")
    store("user_manifest")
    row = _parsed_row(run)
    assert row["supplied_via"] == "user_manifest"
    assert row["created_at"] == "2027-02-01T00:00:00+00:00"
    # Repeating that act keeps its date.
    monkeypatch.setattr(content_store_parsed, "_now", lambda: "2027-03-01T00:00:00+00:00")
    store("user_manifest")
    assert _parsed_row(run)["created_at"] == "2027-02-01T00:00:00+00:00"


def test_reuse_from_the_library_carries_the_user_supply_date_into_the_run(tmp_path, monkeypatch):
    from core.fetch.storage import content_store
    from core.infra.db import RunRepository
    from core.resolve import sources

    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    run1 = _store_run(tmp_path, "run-1")
    sources.store_text(run1, dict(STORE_REF), "fulltext", "user", STORE_TEXT,
                       supplied_by="user", supplied_via="user_manifest", file_format="txt",
                       library_ref=dict(STORE_REF))
    supplied = _parsed_row(run1)["created_at"]
    run2 = _store_run(tmp_path, "run-2")
    cached = content_store.find_reusable_parsed_text(
        run2, dict(STORE_REF), tiers=("fulltext",), for_materialization=True)
    sources.materialize_cached_text(run2, dict(STORE_REF), cached)
    repo = RunRepository.open(run2)
    try:
        assert repo.list_source_texts("ref-1")[0].library_user_supplied_at == supplied
        entry = repo.source_manifest_payload()["entries"][0]
    finally:
        repo.close()
    assert entry["library_reuse"] is True and entry["library_user_supplied_at"] == supplied
    resolve = {"ref-1": {"status": "unverified", "reference_status_tag": LOW, "tag_reason": "weak"}}
    out = apply_user_source_confirmation(resolve, [entry], {}, ())["ref-1"]
    assert out["reference_status_tag"] == CONFIRMED_TAG
    assert out["user_source_confirmation"]["reused_from_library"] is True
    # The first run's own fresh row carries no reuse fields and also confirms.
    repo = RunRepository.open(run1)
    try:
        fresh = repo.source_manifest_payload()["entries"][0]
    finally:
        repo.close()
    assert "library_reuse" not in fresh and "library_user_supplied_at" not in fresh
    out = apply_user_source_confirmation(resolve, [fresh], {}, ())["ref-1"]
    assert out["reference_status_tag"] == CONFIRMED_TAG
    assert "reused_from_library" not in out["user_source_confirmation"]


@pytest.mark.parametrize("cached_extra, stored", [
    ({"supplied_by": "user", "user_supplied_at": SUPPLIED_AT}, True),
    ({"supplied_by": "user"}, False),
    ({"supplied_by": "user", "user_supplied_at": None}, False),
    ({"supplied_by": "user", "user_supplied_at": "yesterday"}, False),
    ({"supplied_by": "user", "user_supplied_at": "2026-12-10T08:00:00"}, False),
    ({"supplied_by": "script", "user_supplied_at": SUPPLIED_AT}, False),
])
def test_only_a_usable_user_supply_date_is_stored_on_the_reused_row(tmp_path, cached_extra, stored):
    from tests.test_a8_library_reuse_report import RESOLVED, _build

    run = _build(str(tmp_path), RESOLVED, cached_text={
        "last_verified_at": "2026-12-19T08:00:00+00:00",
        "supplied_via": "user_manifest", **cached_extra,
    })
    repo = RunRepository.open(run)
    try:
        entry = repo.source_manifest_payload()["entries"][0]
    finally:
        repo.close()
    assert entry["library_reuse"] is True
    assert ("library_user_supplied_at" in entry) is stored


def _report_run(tmp_path, *, cached_text):
    from tests.test_a8_library_reuse_report import _build

    resolution = {"ref_id": "r1", "status": "unverified", "reference_status_tag": LOW,
                  "fabrication_risk": "low", "tag_reason": "weak index"}
    return _build(str(tmp_path), resolution, cached_text=cached_text)


def test_markdown_and_html_projection_report_fresh_and_reused_confirmations(tmp_path):
    import core.report as report
    from core.report.io import load_run_projection

    reused = _report_run(tmp_path / "reused", cached_text={
        "last_verified_at": "2026-12-19T08:00:00+00:00", "supplied_by": "user",
        "supplied_via": "user_manifest", "user_supplied_at": SUPPLIED_AT,
    })
    markdown = report.render(reused)[0]
    assert f"confirmed by user on {SUPPLIED_ON}, reused from Library" in markdown
    projection = build_human_report_projection(load_run_projection(reused)).as_dict()
    resolve = projection["sources"][0]["resolve"]
    assert resolve["reference_status_tag"] == CONFIRMED_TAG
    assert resolve["user_source_confirmation"]["user_supplied_on"] == SUPPLIED_ON

    undated = _report_run(tmp_path / "undated", cached_text={
        "last_verified_at": "2026-12-19T08:00:00+00:00", "supplied_by": "user",
        "supplied_via": "user_manifest",
    })
    markdown = report.render(undated)[0]
    assert "confirmed by user" not in markdown
    assert f"`{LOW}`" in markdown
    projection = build_human_report_projection(load_run_projection(undated)).as_dict()
    assert projection["sources"][0]["resolve"]["reference_status_tag"] == LOW


def _run_with_fresh_manifest_source(tmp_path):
    from core.resolve import sources
    from tests.test_a8_library_reuse_report import REF

    run = _report_run(tmp_path, cached_text={"last_verified_at": "2026-12-19T08:00:00+00:00"})
    # Replace the reused text by a text the user supplied in this run.
    sources.store_text(run, REF, "fulltext", "user", "The sky is blue.", supplied_by="user",
                       supplied_via="user_manifest", record_in_library=False)
    return run


def test_markdown_reports_a_fresh_user_manifest_row_as_confirmed_by_user(tmp_path):
    import core.report as report

    markdown = report.render(_run_with_fresh_manifest_source(tmp_path))[0]
    assert "confirmed by user: the user supplied the source document" in markdown
    assert "reused from Library" not in markdown


def _run_with_user_source(tmp_path, monkeypatch, *, keep_unverified):
    """A paused run whose r1 is low-indexability with a source the user supplied."""
    run, repo, _ = make_run(tmp_path, count=1)
    try:
        repo.create_task(
            task_id="fetch:r1", slot="fetch", ref_id="r1",
            task_payload=_current_fetch_task(repo),
        )
        answer_id = repo.submit_task_answer(
            task_id="fetch:r1", actor_type="user", raw_payload={"found": True, "text": "The text the user supplied."},
        )
        text = "Reference 1\nAuthor\nThe text the user supplied."
        sources = Path(run) / "sources"
        sources.mkdir(exist_ok=True)
        (sources / "src-1.txt").write_bytes(text.encode("utf-8"))
        repo.store_source_text(
            source_text_id="src-1", ref_id="r1", identity_key="fixture:r1",
            tier="fulltext", origin="fixture", stored_path="sources/src-1.txt",
            sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            char_count=len(text), source_ref="https://example.test/source",
            supplied_by="user", supplied_via=f"controlled_task_answer:{answer_id}",
            extraction_method="fixture",
        )
        repo.upsert_resolve_result("r1", {
            "status": "unverified", "reference_status_tag": LOW,
            "fabrication_risk": "low", "tag_reason": "weak index",
        })
        if keep_unverified:
            from core.verify import identity_gate

            repo.create_source_identity_attestation(
                task_id="identity-r1", ref_id="r1", source_text_id="src-1",
                slot="fetch", instructions="Review this exact source.",
            )
            task = repo.get_task("identity-r1")
            decision_answer = repo.submit_task_answer(
                task_id=task.task_id, actor_type="user", raw_payload={
                    "action": "keep_unverified",
                    "target_sha256": task.task_payload["target_sha256"],
                    "reason": "I do not accept this source.",
                },
            )
            repo.append_task_answer_provenance({
                "answer_id": decision_answer, "producer_class": "operator",
                "producer_identity": "local-operator-unattested",
                "authenticated_uid": 1000, "ingress_kind": "controlled_metadata",
                "admitted_at": "2026-09-06T12:00:00+00:00", "file_count": 0,
                "authority_id": "local-unattested",
            }, [])
            monkeypatch.setattr(
                identity_gate._sources, "document_identity_probe",
                lambda *_args: {"decision": "inconclusive"},
            )
            repo.apply_source_identity_attestation(task.task_id)
        repo.update_run_phase("fetch")
        repo.update_run_status("paused")
    finally:
        repo.close()
    return run


@pytest.mark.parametrize("keep_unverified, expected", [
    (False, CONFIRMED_TAG),
    (True, LOW),
])
def test_bibliography_export_and_guided_inventory_apply_the_same_derivation(
    tmp_path, monkeypatch, keep_unverified, expected,
):
    run = _run_with_user_source(tmp_path, monkeypatch, keep_unverified=keep_unverified)
    data = report_bibliography.read_snapshot(run)
    assert data["references"][0]["resolve"]["reference_status_tag"] == expected
    entry = build_source_inventory(run)["references"][0]
    assert entry["resolve"]["reference_status_tag"] == expected
    assert entry["fabrication_suspicion"]["reference_status_tag"] == expected



def test_a_manifest_rewrite_keeps_the_user_supply_date_of_a_reused_text(tmp_path, monkeypatch):
    # save_manifest rewrites source_texts with the Library state; the
    # user-supplied date of a reused text must survive that rewrite.
    from core.resolve import sources

    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    run = _store_run(tmp_path, "run-1")
    sources.store_text(run, dict(STORE_REF), "fulltext", "user", STORE_TEXT,
                       supplied_by="user", supplied_via="user_manifest", file_format="txt",
                       record_in_library=False, library_checked_at="2026-12-20T10:00:00+00:00",
                       library_user_supplied_at="2026-12-01T09:00:00+00:00")
    sources.save_manifest(run, sources.load_manifest(run))

    repo = RunRepository.open_readonly(run)
    try:
        (row,) = repo.list_source_texts()
    finally:
        repo.close()
    assert row.library_checked_at == "2026-12-20T10:00:00+00:00"
    assert row.library_user_supplied_at == "2026-12-01T09:00:00+00:00"
    (entry,) = sources.load_manifest(run)["entries"]
    assert entry["library_user_supplied_at"] == "2026-12-01T09:00:00+00:00"


if __name__ == "__main__":
    unittest.main()
