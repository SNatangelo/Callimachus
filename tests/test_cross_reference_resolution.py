#!/usr/bin/env python3
# tests/test_cross_reference_resolution.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Phases 2 & 3: cross-reference resolution inheritance and verify fallback.

Phase 1 (core/parse/footnotes.py::cross_reference_map) is tested separately in
tests/test_footnotes_cross_reference.py. This module tests the two phases that
CONSUME that map:

  Phase 2 (core/app/phases/resolve.py) -- a back-reference note ("Id. at 96.",
  "X, supra note 10, at 331.") must inherit its antecedent's resolve result
  instead of being sent to web resolution on its own, but ONLY after the
  antecedent itself has a persisted resolve result; otherwise it must fall
  back to the normal resolve pipeline rather than fabricate a resolution.

  Phase 3 (core/app/phases/verify.py) -- a cross-reference has no source_text
  of its own (Phase 2 never copies storage), so a claim citing it must fall
  back to the antecedent's stored source text at verify time.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403

from core.infra.db import RunRepository


def _make_repo(run_dir, *, references, claims=None, citations=None):
    repo = RunRepository.create(
        run_dir,
        run_id="run-xref-test",
        input_path="C:\\paper.pdf",
        input_sha256="abc123",
        accuracy="standard",
        style="vancouver",
        model_id=None,
        http_profile="default",
        challenge_mode="off",
        fixture_fingerprint="fixture-1",
    )
    repo.replace_parse_payload(
        manuscript_text="Complete manuscript text.",
        claims=claims or [],
        references=references,
        citations=citations or [],
    )
    return repo


def _resolved_discovered_trace():
    return [
        {"stage": "declared_present", "outcome": "absent", "detail": {
            "class_": "none", "is_strong": False, "scheme": "none", "value": "",
        }, "at": "stage_01"},
        {"stage": "strong_discovery", "outcome": "found", "detail": {
            "class_": "global", "is_strong": True, "scheme": "doi",
            "value": "10.1000/infrastructure",
        }, "at": "stage_02"},
        {"stage": "discovered_validation", "outcome": "matched", "detail": {
            "status": "resolved", "via": "crossref",
        }, "at": "stage_03"},
        {"stage": "strong_confirmed", "outcome": "confirmed", "detail": {
            "identity_state": "resolved_strong_discovered", "resolution_basis": "doi",
        }, "at": "stage_04"},
        {"stage": "retraction_check", "outcome": "unknown", "detail": {
            "checked_via": "none", "retracted": False, "registry_available": False, "registry_reinstated": False,
        }, "at": "stage_05"},
        {"stage": "final_resolution", "outcome": "resolved_strong_discovered", "detail": {
            "status": "resolved", "via": "crossref", "attempt_count": 1,
        }, "at": "stage_06"},
    ]


def _not_found_trace():
    return [
        {"stage": "declared_present", "outcome": "absent", "detail": {
            "class_": "none", "is_strong": False, "scheme": "none", "value": "",
        }, "at": "stage_01"},
        {"stage": "weak_aggregation", "outcome": "declared_identifier_failed", "detail": {
            "status": "not_found", "reference_status_tag": "unverified",
            "fabrication_risk": "low",
        }, "at": "stage_02"},
        {"stage": "retraction_check", "outcome": "unknown", "detail": {
            "checked_via": "none", "retracted": False, "registry_available": False, "registry_reinstated": False,
        }, "at": "stage_03"},
        {"stage": "final_resolution", "outcome": "declared_identifier_failed", "detail": {
            "status": "not_found", "via": "crossref", "attempt_count": 0,
        }, "at": "stage_04"},
    ]


# --------------------------------------------------------------------------- #
#  Phase 2 -- unit tests for the _inherit_cross_reference helper directly      #
# --------------------------------------------------------------------------- #

class TestInheritCrossReferenceHelper(unittest.TestCase):
    """Exercises core.app.phases.resolve._inherit_cross_reference in isolation,
    bypassing the resolver/fetch pipeline entirely."""

    REFERENCES = [
        {"id": "r1", "ref_number": 1,
         "raw_entry": "Frischmann, The Internet as Infrastructure, 39 Cardozo "
                       "L. Rev. 1621 (2018)."},
        {"id": "r2", "ref_number": 2, "raw_entry": "Id. at 96."},
    ]

    def test_inherits_fields_from_a_resolved_antecedent(self):
        from core.app.phases.resolve import _inherit_cross_reference

        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.abspath(tmp)
            repo = _make_repo(run, references=self.REFERENCES)
            repo.upsert_resolve_result("r1", {
                "ref_id": "r1",
                "status": "resolved",
                "via": "crossref",
                "matched_title": "The Internet as Infrastructure",
                "abstract": "An abstract about infrastructure.",
                "abstract_via": "crossref",
                "retracted": False,
                "fulltext_exists": True,
                "oa_status": "gold",
                "work_type": "journal-article",
                "resolution_basis": "doi",
                "existence_confidence": "high",
                "reason": "matched via crossref DOI lookup",
                "reference_status_tag": "verified",
                "fabrication_risk": "low",
                "fulltext_links": [{"url": "https://example.org/paper.pdf"}],
                "auxiliary_fulltext_links": [],
                "evidence_profile": {
                    "has_identifier": True,
                    "has_searchable_title": True,
                    "has_author": True,
                    "has_year": True,
                    "has_venue": True,
                    "source_kind": "article_like",
                    "source_type_confidence": "high",
                    "source_type_evidence": [],
                    "indexability": "high",
                    "checks_completed": ["crossref", "doi.org"],
                    "minimum_checks_completed": True,
                    "best_candidate": None,
                    "resolution_basis": "doi",
                    "existence_confidence": "high",
                    "title_overlap": 1.0,
                    "metadata_match": None,
                    "identifier_fallback": None,
                    "synthetic_reference_risk": {
                        "score": 0,
                        "band": "none",
                        "reason": "strong_identifier_corroborated",
                        "signals": ["strong_identifier_corroborated"],
                    },
                },
                "attempts": [{"via": "crossref", "status": "resolved"}],
            })
            repo.close()

            st = {"run_dir": run, "debug_mode": False}
            ref2 = self.REFERENCES[1]
            ok = _inherit_cross_reference(st, run, ref2, "r1", 1)
            self.assertTrue(ok)

            repo = RunRepository.open(run)
            try:
                rec2 = repo.get_resolve_result("r2")
                trace_state = repo._conn.execute(
                    "SELECT state FROM resolve_trace_state WHERE ref_id='r2'"
                ).fetchone()["state"]
            finally:
                repo.close()

        self.assertIsNotNone(rec2)
        self.assertEqual(rec2.resolution_basis, "cross_reference")
        self.assertEqual(rec2.via, "cross_reference:note_1")
        self.assertEqual(rec2.matched_title, "The Internet as Infrastructure")
        self.assertTrue(rec2.fulltext_exists)
        self.assertEqual(rec2.oa_status, "gold")
        self.assertEqual(rec2.status, "resolved")
        self.assertIsNone(rec2.trace)
        self.assertEqual(trace_state, "trace_not_produced")
        self.assertIn("back-reference to note 1", rec2.reason)
        self.assertEqual(
            rec2.fulltext_links,
            [{"url": "https://example.org/paper.pdf"}],
        )

    def test_returns_false_and_persists_nothing_when_antecedent_unresolved(self):
        from core.app.phases.resolve import _inherit_cross_reference

        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.abspath(tmp)
            repo = _make_repo(run, references=self.REFERENCES)
            repo.close()   # no resolve_results row for r1 at all

            st = {"run_dir": run, "debug_mode": False}
            ref2 = self.REFERENCES[1]
            ok = _inherit_cross_reference(st, run, ref2, "r1", 1)
            self.assertFalse(ok)

            repo = RunRepository.open(run)
            try:
                rec2 = repo.get_resolve_result("r2")
            finally:
                repo.close()

        self.assertIsNone(rec2, "must not fabricate a resolution for the cross-reference")


# --------------------------------------------------------------------------- #
#  Phase 2 -- end-to-end through phase_resolve (ordering + fallback wiring)    #
# --------------------------------------------------------------------------- #

class TestPhaseResolveCrossReferencePartitioning(unittest.TestCase):
    REFERENCES = [
        {"id": "r1", "ref_number": 1,
         "raw_entry": "Frischmann, The Internet as Infrastructure, 39 Cardozo "
                       "L. Rev. 1621 (2018)."},
        {"id": "r2", "ref_number": 2, "raw_entry": "Id. at 5."},
    ]

    def test_antecedent_resolves_first_and_cross_reference_inherits(self):
        """real_refs (r1) must resolve -- and persist -- before the serial
        cross-reference pass runs, and r2 must never reach the resolver."""
        from core.app import run as driver

        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.abspath(tmp)
            repo = _make_repo(run, references=self.REFERENCES)
            repo.close()

            st = {"run_dir": run}
            calls = []

            def fake_resolve(ref, *a, **k):
                calls.append(ref["id"])
                if ref["id"] == "r1":
                    # No "evidence_payload" key -> process_source short-circuits
                    # before ever reaching fetch, so no network call is made.
                    return {
                        "ref_id": "r1",
                        "status": "resolved",
                        "via": "crossref",
                        "matched_title": "The Internet as Infrastructure",
                        "retracted": False,
                        "fulltext_exists": True,
                        "oa_status": "gold",
                        "work_type": "journal-article",
                        "resolution_basis": "doi",
                        "existence_confidence": "high",
                        "reason": "matched via crossref DOI lookup",
                        "reference_status_tag": "verified",
                        "fabrication_risk": "low",
                        "attempts": [{"via": "crossref", "status": "resolved"}],
                        "trace": _resolved_discovered_trace(),
                    }
                raise AssertionError(
                    f"resolve() must not be called for a cross-reference (got {ref['id']!r})"
                )

            original_resolve = driver._resolve.resolve
            try:
                driver._resolve.resolve = fake_resolve
                nxt = driver.phase_resolve(st)
                self.assertEqual(nxt, "fetch")
            finally:
                driver._resolve.resolve = original_resolve

            repo = RunRepository.open(run)
            try:
                rec1 = repo.get_resolve_result("r1")
                rec2 = repo.get_resolve_result("r2")
            finally:
                repo.close()

        self.assertEqual(calls, ["r1"], "resolve() must be called exactly once, only for r1")
        self.assertIsNotNone(rec1)
        self.assertEqual(rec1.status, "resolved")
        self.assertIsNotNone(rec2)
        self.assertEqual(rec2.resolution_basis, "cross_reference")
        self.assertEqual(rec2.via, "cross_reference:note_1")
        self.assertEqual(rec2.matched_title, "The Internet as Infrastructure")
        self.assertTrue(rec2.fulltext_exists)

    def test_cross_reference_falls_back_when_antecedent_never_resolves(self):
        """When the antecedent's own resolve() call produces nothing
        persistable, the cross-reference must fall back to the normal
        pipeline -- never fabricate a cross_reference basis."""
        from core.app import run as driver

        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.abspath(tmp)
            repo = _make_repo(run, references=self.REFERENCES)
            repo.close()

            st = {"run_dir": run}
            calls = []

            def fake_resolve(ref, *a, **k):
                calls.append(ref["id"])
                if ref["id"] == "r1":
                    # Simulates a resolver that produced nothing usable: the
                    # pipeline's "if not res: return {}" early-out means
                    # nothing is ever persisted for r1.
                    return {}
                # r2 falling back to the normal pipeline -- status "not_found"
                # is in FETCH_SKIPPED_STATUSES so no fetch/repair is attempted.
                return {
                    "ref_id": "r2",
                    "status": "not_found",
                    "via": "crossref",
                    "matched_title": None,
                    "retracted": False,
                    "fulltext_exists": "unknown",
                    "oa_status": "unknown",
                    "resolution_basis": "none",
                    "existence_confidence": "unknown",
                    "reason": "no matching work found",
                    "reference_status_tag": "unverified",
                    "fabrication_risk": "low",
                    "attempts": [],
                    "trace": _not_found_trace(),
                }

            original_resolve = driver._resolve.resolve
            try:
                driver._resolve.resolve = fake_resolve
                nxt = driver.phase_resolve(st)
                self.assertEqual(nxt, "fetch")
            finally:
                driver._resolve.resolve = original_resolve

            repo = RunRepository.open(run)
            try:
                rec1 = repo.get_resolve_result("r1")
                rec2 = repo.get_resolve_result("r2")
            finally:
                repo.close()

        self.assertEqual(sorted(calls), ["r1", "r2"], "r2 must fall back to resolve() directly")
        self.assertIsNone(rec1)
        self.assertIsNotNone(rec2)
        self.assertNotEqual(rec2.resolution_basis, "cross_reference")
        self.assertEqual(rec2.via, "crossref")
        self.assertEqual(rec2.status, "not_found")


class TestPhaseResolveCountsEveryReference(unittest.TestCase):
    """The progress count is the only thing telling a watching user how far the
    phase has got, and the phase owes the whole bibliography.

    Two kinds of reference are settled without a lookup: a note pointing at one of
    the manuscript's own sections, recorded outright, and a back-reference, which
    inherits its antecedent's result. Counting only the references that go to the
    resolver made the phase stop counting short of the list -- on the law-review
    paper, at 386 of 418 -- so the run looked interrupted when it was complete.
    """

    REFERENCES = [
        {"id": "r1", "ref_number": 1,
         "raw_entry": "Frischmann, The Internet as Infrastructure, 39 Cardozo "
                       "L. Rev. 1621 (2018)."},
        {"id": "r2", "ref_number": 2, "raw_entry": "Id. at 5."},
        {"id": "r3", "ref_number": 3, "raw_entry": "See supra Section II.B.3.a."},
    ]

    def _run_phase(self):
        from core.app import run as driver
        from core.app.phases import resolve as phase

        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.abspath(tmp)
            repo = _make_repo(run, references=self.REFERENCES)
            repo.close()

            lines = []
            calls = []

            def fake_resolve(ref, *a, **k):
                calls.append(ref["id"])
                return {
                    "ref_id": ref["id"], "status": "resolved", "via": "crossref",
                    "matched_title": "The Internet as Infrastructure",
                    "retracted": False, "fulltext_exists": True, "oa_status": "gold",
                    "work_type": "journal-article", "resolution_basis": "doi",
                "existence_confidence": "high", "reason": "matched via crossref",
                "reference_status_tag": "verified", "fabrication_risk": "low",
                "attempts": [{"via": "crossref", "status": "resolved"}],
                "trace": _resolved_discovered_trace(),
            }

            original_resolve = driver._resolve.resolve
            original_progress = phase._progress
            try:
                driver._resolve.resolve = fake_resolve
                phase._progress = lines.append
                driver.phase_resolve({"run_dir": run})
            finally:
                driver._resolve.resolve = original_resolve
                phase._progress = original_progress

            repo = RunRepository.open(run)
            try:
                pointer = repo.get_resolve_result("r3")
            finally:
                repo.close()
        return lines, calls, pointer

    def test_the_count_reaches_the_whole_bibliography(self):
        lines, _calls, _pointer = self._run_phase()
        counted = [ln for ln in lines if ln.startswith("resolving reference ")]
        self.assertTrue(counted, f"no progress reported at all: {lines!r}")
        self.assertEqual(counted[-1], "resolving reference 3/3")

    def test_the_references_settled_without_a_lookup_are_still_not_looked_up(self):
        """Counting them must not resolve them: the count is a report, not work."""
        _lines, calls, pointer = self._run_phase()
        self.assertEqual(calls, ["r1"])
        self.assertEqual(pointer.reference_status_tag, "manuscript_pointer")
        self.assertEqual(pointer.status, "unverified")


# --------------------------------------------------------------------------- #
#  Phase 3 -- verify falls back to the antecedent's stored source text        #
# --------------------------------------------------------------------------- #

class TestVerifyPairsCrossReferenceFallback(unittest.TestCase):
    REFERENCES = [
        {"id": "r1", "ref_number": 1,
         "title": "The Internet as Infrastructure", "year": 2018,
         "raw_entry": "Frischmann, The Internet as Infrastructure, 39 Cardozo "
                       "L. Rev. 1621 (2018)."},
        {"id": "r2", "ref_number": 2, "raw_entry": "Id. at 5."},
    ]
    CLAIMS = [{
        "id": "c1",
        "sentence": "Infrastructure claim [2].",
        "context_window": "Infrastructure claim [2].",
        "marker_raw": "[2]",
    }]
    CITATIONS = [{"claim_id": "c1", "ref_id": "r2", "ref_number": 2}]
    SOURCE_TEXT = (
        "The Internet as Infrastructure\n"
        "Brett M. Frischmann\n"
        "2018\n"
        "Abstract\n"
        "Verbatim antecedent source text about infrastructure."
    )
    SOURCE_SHA256 = hashlib.sha256(SOURCE_TEXT.encode("utf-8")).hexdigest()

    def _build_run(self, tmp, *, claims=None, citations=None):
        run = os.path.abspath(tmp)
        os.makedirs(os.path.join(run, "sources", "parsed"), exist_ok=True)
        text_path = os.path.join(run, "sources", "parsed", "r1_fulltext.txt")
        with open(text_path, "wb") as fh:
            fh.write(self.SOURCE_TEXT.encode("utf-8"))

        repo = _make_repo(
            run, references=self.REFERENCES,
            claims=self.CLAIMS if claims is None else claims,
            citations=self.CITATIONS if citations is None else citations,
        )
        # r1 (antecedent): resolved, fulltext stored.
        repo.upsert_resolve_result("r1", {
            "ref_id": "r1", "status": "resolved", "via": "crossref",
            "matched_title": "The Internet as Infrastructure",
            "retracted": False, "fulltext_exists": True, "oa_status": "gold",
            "resolution_basis": "doi", "existence_confidence": "high",
            "reference_status_tag": "verified", "fabrication_risk": "low",
        })
        repo.store_source_text(
            source_text_id="src-r1-fulltext",
            ref_id="r1",
            identity_key="path:r1:fulltext:1",
            tier="fulltext",
            origin="openalex",
            stored_path="sources/parsed/r1_fulltext.txt",
            sha256=self.SOURCE_SHA256,
            char_count=len(self.SOURCE_TEXT),
            match_signal="title",
            match_score=1.0,
            identity_status="corroborated_bibliography",
        )
        # r2 (cross-reference): resolution inherited from r1 (as Phase 2 would
        # have persisted it), but NO source_text row of its own.
        repo.upsert_resolve_result("r2", {
            "ref_id": "r2", "status": "resolved", "via": "cross_reference:note_1",
            "matched_title": "The Internet as Infrastructure",
            "retracted": False, "fulltext_exists": True, "oa_status": "gold",
            "resolution_basis": "cross_reference", "existence_confidence": "high",
            "reference_status_tag": "verified", "fabrication_risk": "low",
            "reason": "back-reference to note 1; resolution inherited from it",
        })
        repo.close()
        return run, text_path

    def test_claim_citing_a_cross_reference_resolves_to_the_antecedents_source(self):
        from core.app.phases.verify import _verify_pairs

        with tempfile.TemporaryDirectory() as tmp:
            run, text_path = self._build_run(tmp)
            pairs = _verify_pairs(run)

        self.assertEqual(len(pairs), 1)
        claim, ref, scope, path, entry = pairs[0]
        self.assertEqual(claim["id"], "c1")
        # The pair's own ref must be the citing cross-reference, r2 -- not r1.
        self.assertEqual(ref["id"], "r2")
        self.assertEqual(scope, "fulltext_complete")
        self.assertEqual(os.path.normpath(path), os.path.normpath(text_path))
        self.assertEqual(entry["ref_id"], "r1")
        self.assertEqual(entry.get("cross_reference_pinpoint"), "5")

    def test_cross_reference_emits_the_final_exact_context_task(self):
        from core.app.phases.verify import _emit_verify_tasks

        with tempfile.TemporaryDirectory() as tmp:
            run, _text_path = self._build_run(tmp)
            st = {"run_dir": run, "model": "test-model"}
            info = _emit_verify_tasks(st)
            self.assertEqual(info["created"], 1)

            repo = RunRepository.open(run)
            try:
                task_id = "verify:c1:r2:fulltext_complete"
                task = repo.get_task(task_id)
            finally:
                repo.close()

        self.assertIsNotNone(task)
        payload = task.task_payload
        self.assertEqual(payload["kind"], "claim_evidence")
        self.assertEqual(payload["ref_id"], "r2")
        self.assertEqual(payload["source_text_id"], "src-r1-fulltext")
        self.assertEqual(
            payload["semantic_contract"], "verify-claim-evidence-v11"
        )
        self.assertEqual(
            payload["claim_evidence_payload"],
            {
                "claim": "Infrastructure claim [2].",
                "claim_context": "Infrastructure claim [2].",
                "citation_marker": "[2]",
            },
        )
        self.assertNotIn("instructions", payload)

    def test_two_citations_take_four_source_reads_and_reject_a_change_before_dispatch(self):
        from core.app.phases import verify as verify_phase

        second_sentence = "A second claim concerns infrastructure [1]."
        second_claim = {
            "id": "c2", "sentence": second_sentence,
            "context_window": second_sentence, "marker_raw": "[1]",
        }
        with tempfile.TemporaryDirectory() as tmp:
            run, source_path = self._build_run(
                tmp,
                claims=[*self.CLAIMS, second_claim],
                citations=[*self.CITATIONS, {"claim_id": "c2", "ref_id": "r1", "ref_number": 1}],
            )
            path = Path(source_path).resolve()
            original_read = Path.read_bytes
            reads = 0

            def count_source_reads(file):
                nonlocal reads
                if file == path:
                    reads += 1
                return original_read(file)

            with (
                mock.patch.object(Path, "read_bytes", count_source_reads),
                mock.patch.dict(os.environ, {
                    "CITATION_VERIFIER_VERIFY_CONTEXT_MODE": "full_text",
                    "CITATION_VERIFIER_CONTEXT_PROFILE": "large",
                    "CITATION_VERIFIER_MAX_SOURCE_CHARS": "12000",
                }),
            ):
                self.assertEqual(verify_phase._emit_verify_tasks({"run_dir": run})["created"], 2)
            self.assertEqual(reads, 4)
            repo = RunRepository.open(run)
            try:
                tasks = {task.claim_id: task.task_payload for task in repo.list_tasks(slot="verify")}
            finally:
                repo.close()
            self.assertEqual(set(tasks), {"c1", "c2"})
            for claim in tasks.values():
                self.assertEqual(claim["source_text_id"], "src-r1-fulltext")
                self.assertEqual(claim["effective_context"]["text"], self.SOURCE_TEXT)
                self.assertEqual(claim["effective_context"]["source_hash"], self.SOURCE_SHA256)

            path.write_bytes(b"changed before Verify dispatch")
            with mock.patch.object(verify_phase.ClaimEvidenceRuntime, "for_run") as jury:
                with self.assertRaisesRegex((ValueError, RuntimeError), "source .*hash mismatch"):
                    verify_phase._execute_claim_evidence_tasks({"run_dir": run})
                jury.assert_not_called()

    def test_cross_reference_source_mismatch_without_provenance_fails_closed(self):
        from core.infra.db.task_storage import _read_source_text, _source_asset

        with tempfile.TemporaryDirectory() as tmp:
            run, _text_path = self._build_run(tmp)
            repo = RunRepository.open(run)
            try:
                repo._conn.execute("DELETE FROM resolve_results WHERE ref_id = ?", ("r2",))
                repo._conn.commit()
                payload = {
                    "source_text_id": "src-r1-fulltext",
                    "source_text_sha256": self.SOURCE_SHA256,
                }
                with self.assertRaisesRegex(ValueError, "belongs to another reference"):
                    _source_asset(repo._conn, run, {"ref_id": "r2"}, payload)
                with self.assertRaisesRegex(RuntimeError, "belongs to another reference"):
                    _read_source_text(
                        repo._conn, run, payload["source_text_id"],
                        payload["source_text_sha256"], "r2",
                    )
            finally:
                repo.close()


if __name__ == "__main__":
    unittest.main()
