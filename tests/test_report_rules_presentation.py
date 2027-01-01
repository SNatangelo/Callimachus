#!/usr/bin/env python3
# tests/test_report_rules_presentation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report presentation regressions from the 2026-12-15 report-rules review."""
from tests._bootstrap import *  # noqa: F401,F403


def _build_run(tmp, references, resolves, *, accuracy="standard", claims=None,
               citations=None):
    from core.infra.db import RunRepository

    claims = claims or [
        {"id": f"c{ref['ref_number']}", "manuscript_id": "m1",
         "sentence": f"Claim {ref['ref_number']} [{ref['ref_number']}].",
         "marker_numbers": [ref["ref_number"]], "marker_raw": f"[{ref['ref_number']}]"}
        for ref in references
    ]
    citations = citations or [
        {"claim_id": f"c{ref['ref_number']}", "ref_id": ref["id"],
         "ref_number": ref["ref_number"]}
        for ref in references
    ]
    repo = RunRepository.create(
        tmp, run_id="report-rules", input_path="paper.txt", input_sha256="sha",
        accuracy=accuracy, style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    )
    try:
        repo.replace_parse_payload(
            manuscript_text="Manuscript.", claims=claims,
            references=references, citations=citations,
        )
        for ref_id, resolution in resolves.items():
            repo.upsert_resolve_result(ref_id, {"ref_id": ref_id, **resolution})
    finally:
        repo.close()
    return tmp


def _ref(number):
    return {"id": f"r{number}", "manuscript_id": "m1", "ref_number": number,
            "raw_entry": f"Author {number}. Title {number}. 2020.",
            "source_type": "article"}


def _render(run):
    import core.report as report
    return report.render(run)


class TestCiPassWhenNothingWasRead(unittest.TestCase):
    def test_resolved_sources_without_any_semantic_verdict_do_not_pass_ci(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1), _ref(2)], {
                "r1": {"status": "resolved", "via": "crossref"},
                "r2": {"status": "resolved", "via": "crossref"},
            })
            md, summary = _render(run)
        self.assertEqual(summary["pairs_total"], 2)
        self.assertEqual(summary["claims_fail"], 0)
        self.assertFalse(summary["ci_pass"])
        self.assertIn("NOT ASSESSABLE", md)

    def test_one_judged_supporting_pair_still_passes(self):
        from tests.test_run_report import TestVerifyRunGate

        with tempfile.TemporaryDirectory() as tmp:
            run = TestVerifyRunGate()._build_claim_evidence_run(tmp, [{
                "claim_id": "c1", "ref_id": "r1",
                "source_text": "The sky appears blue because of Rayleigh scattering.",
                "outcome": "supports", "pair_status": "accepted",
                "terminal_outcome": "supports", "terminal_cause": "jury2_accepted",
                "terminal_resolution": "jury2_accepted", "terminal_assurance": "passed",
                "evidence": ["blue because of Rayleigh scattering"],
                "grounded": [{"span_id": "span-1",
                              "text": "blue because of Rayleigh scattering"}],
            }])
            _md, summary = _render(run)
        self.assertEqual(summary["pairs_positive"], 1)
        self.assertTrue(summary["ci_pass"])


class TestReferenceCounts(unittest.TestCase):
    def test_existence_buckets_sum_to_total_and_list_not_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1), _ref(2), _ref(3), _ref(4)], {
                "r1": {"status": "resolved", "via": "crossref",
                       "reference_status_tag": "verified"},
                "r2": {"status": "unverified", "via": "crossref_metadata"},
                "r3": {"status": "not_found", "via": "crossref_metadata"},
                "r4": {"status": "resolved", "via": "crossref",
                       "reference_status_tag": "verified"},
            })
            md, summary = _render(run)
        line = next(item for item in md.splitlines() if item.startswith("- References:"))
        self.assertIn("resolved **2**, not found **1**, unverified **1**", line)
        self.assertNotIn("unresolved", line)
        self.assertEqual(summary["references_unresolved"], 0)
        self.assertIn("- ❌ **Not found** (possible fabrication): [3]", md)

    def test_a_record_labelled_not_verified_is_counted_and_listed_as_such(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1), _ref(2), _ref(3)], {
                "r1": {"status": "resolved", "via": "crossref",
                       "reference_status_tag": "weak_metadata_match"},
                "r2": {"status": "resolved", "via": "crossref",
                       "reference_status_tag": "fetch_repaired"},
                "r3": {"status": "resolved", "via": "crossref",
                       "reference_status_tag": "weak_metadata_match", "retracted": True},
            })
            md, summary = _render(run)
        self.assertIn("- References: **3** — resolved **2**, not found **0**, unverified **1**", md)
        confirm = next(item for item in md.splitlines() if "**Existence to confirm**" in item)
        self.assertIn("**not** fabrication): [1] —", confirm)
        self.assertEqual((summary["references_resolved"], summary["references_unverified"],
                          summary["references_unverified_numbers"]), (2, 1, [1]))

    def test_a_record_another_line_accuses_is_not_listed_as_not_fabrication(self):
        rows = [("unverified", "suspected_fabricated"), ("resolved", "suspected_fabricated"),
                ("resolved", "high_risk_weak_metadata"), ("unverified", "unverified")]
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(n) for n in range(1, 5)], {
                f"r{n}": {"status": status, "via": "crossref", "reference_status_tag": tag}
                for n, (status, tag) in enumerate(rows, 1)})
            md, summary = _render(run)
        confirm = next(item for item in md.splitlines() if "**Existence to confirm**" in item)
        self.assertIn("**not** fabrication): [4] —", confirm)
        self.assertIn("unverified **4**", md)
        self.assertEqual(summary["references_unverified_numbers"], [1, 2, 3, 4])

    def test_a_graded_record_with_its_own_line_is_not_listed_as_not_fabrication(self):
        from unittest import mock

        from core.report.markdown import document

        load = document.load_run_projection
        contrary = {"bibliographic_adjudication": {
            "outcome": "refuted", "refutations": [{"kind": "title_contradicted"}]}}

        def with_evidence(run_dir):
            projection = load(run_dir)
            projection["resolve_map"]["r1"]["existence_corroboration"] = "searched_not_found"
            projection["resolve_map"]["r2"]["evidence_profile"] = contrary
            return projection

        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(n) for n in range(1, 4)], {
                f"r{n}": {"status": "unverified", "via": "crossref", "reference_status_tag": tag}
                for n, tag in ((1, "unverified"), (2, "unverified_low_indexability"),
                               (3, "unverified_low_indexability"))})
            with mock.patch.object(document, "load_run_projection", with_evidence):
                md, summary = _render(run)
        lines = md.splitlines()
        confirm = next(item for item in lines if "**Existence to confirm**" in item)
        self.assertIn("**not** fabrication): [3] —", confirm)
        # The two left out still stand on their own line.
        self.assertIn("[1]", next(item for item in lines if "**Books not corroborated**" in item))
        self.assertIn("[2]", next(item for item in lines if "**Low-indexability sources" in item))
        self.assertEqual(summary["references_unverified_numbers"], [1, 2, 3])

    def test_an_orange_record_with_no_line_is_listed_only_where_resolve_said_unverified(self):
        from unittest import mock

        from core.report.markdown import document

        load = document.load_run_projection
        contrary = {"bibliographic_adjudication": {
            "outcome": "refuted", "refutations": [{"kind": "title_contradicted"}]}}

        def with_evidence(run_dir):
            projection = load(run_dir)
            for row in projection["resolve_map"].values():
                row["evidence_profile"] = contrary
            return projection

        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1), _ref(2)], {
                "r1": {"status": "resolved", "via": "crossref",
                       "reference_status_tag": "weak_metadata_match"},
                "r2": {"status": "unverified", "via": "crossref", "reference_status_tag": "unverified"}})
            with mock.patch.object(document, "load_run_projection", with_evidence):
                md, summary = _render(run)
        confirm = next(item for item in md.splitlines() if "**Existence to confirm**" in item)
        self.assertIn("**not** fabrication): [2] —", confirm)
        self.assertEqual(summary["references_unverified_numbers"], [1, 2])

    def test_retraction_of_the_mismatched_work_is_not_attributed_to_the_citation(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1)], {
                "r1": {"status": "identifier_mismatch", "via": "crossref",
                       "retracted": True},
            })
            md, summary = _render(run)
        self.assertNotIn("exists but **RETRACTED**", md)
        self.assertNotIn("RETRACTED 1", md)
        self.assertIn("the work it resolves to is **RETRACTED**", md)
        self.assertEqual(summary["references_retracted"], 0)
        self.assertEqual(summary["references_identifier_mismatch"], 1)
        self.assertFalse(summary["ci_pass"])

    def test_retraction_carried_by_recovered_or_not_found_record_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1), _ref(2)], {
                "r1": {"status": "identifier_mismatch", "via": "crossref",
                       "retracted": True,
                       "reference_status_tag": "verified_with_identifier_error"},
                "r2": {"status": "not_found", "via": "crossref", "retracted": True},
            })
            md, summary = _render(run)
        self.assertEqual(summary["references_retracted"], 2)
        self.assertNotIn("the work it resolves to is **RETRACTED**", md)
        self.assertEqual(md.count("· cited work **RETRACTED**"), 2)
        self.assertIn("- ❌ **Retracted** cited works: [1], [2]", md)

    def test_retracted_cited_work_still_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1)], {
                "r1": {"status": "resolved", "via": "crossref", "retracted": True},
            })
            md, summary = _render(run)
        self.assertIn("exists but **RETRACTED**", md)
        self.assertEqual(summary["references_retracted"], 1)
        self.assertIn("- ❌ **Retracted** cited works: [1]", md)


    def test_summary_lists_hard_existence_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1), _ref(2), _ref(3), _ref(4)], {
                "r1": {"status": "not_found", "via": "crossref"},
                "r2": {"status": "identifier_mismatch", "via": "crossref"},
                "r3": {"status": "resolved", "via": "crossref", "retracted": True},
                "r4": {"status": "resolved", "via": "crossref"},
            })
            _md, summary = _render(run)
        self.assertEqual(summary["references_not_found_numbers"], [1])
        self.assertEqual(summary["references_identifier_mismatch_numbers"], [2])
        self.assertEqual(summary["references_retracted_numbers"], [3])

    def test_source_without_text_counts_as_not_assessable(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1)], {"r1": {"status": "resolved", "via": "crossref"}})
            _md, summary = _render(run)
        self.assertEqual(summary["pairs_not_assessable"], 1)

class TestSourceTextWording(unittest.TestCase):
    def test_selected_text_never_judged_is_not_called_used_and_shows_supplier(self):
        from core.infra.db import RunRepository
        from core.resolve import sources

        with tempfile.TemporaryDirectory() as tmp:
            ref = _ref(1)
            run = _build_run(tmp, [ref], {
                "r1": {"status": "unverified", "via": "crossref"},
            })
            sources.store_text(
                run, ref, "abstract", "user", "An abstract about the claim.",
                mapping="deterministic", supplied_by="agent:agent-unattested:test",
                library_ref=ref,
            )
            repo = RunRepository.open(run)
            try:
                repo.ensure_verification_pair(
                    claim_id="c1", ref_id="r1", scope="abstract_fallback",
                )
                repo.claim_verification_pair_terminal(
                    claim_id="c1", ref_id="r1", scope="abstract_fallback",
                    status="uncertain", outcome=None,
                    cause="bibliographic_identity_not_corroborated",
                )
            finally:
                repo.close()
            md, _summary = _render(run)
        text_line = next(item for item in md.splitlines() if item.startswith("- text: **abstract**"))
        self.assertNotIn("selected for verification", text_line)
        self.assertIn("selected, never judged", text_line)
        self.assertIn("supplied by `agent:agent-unattested:test`", text_line)
        self.assertNotIn("✓ — used", md)
        self.assertIn("✓ — available, not judged", md)
        # D2/D5: a guard-rejected source reads NOT ASSESSABLE, not uncertain.
        self.assertIn("source text rejected by a deterministic guard "
                      "(`bibliographic_identity_not_corroborated`)", md)
        self.assertIn("support NOT ASSESSABLE — source rejected "
                      "(bibliographic_identity_not_corroborated)", md)
        # A pair that ended is not a pair with a verdict: both are counted.
        self.assertIn("- Verification completeness: **complete** — **0/1** pairs with a verdict; "
                      "**1** without one (source text rejected: 1)", md)
        self.assertEqual(_summary["pairs_not_assessable"], 1)
        self.assertIn("(of which **1** rejected by a deterministic guard: "
                      "NOT ASSESSABLE, not a semantic uncertainty)", md)
        self.assertEqual(_summary["claims_warn"], 1)


    def test_used_marker_follows_the_tier_that_was_judged(self):
        from core.resolve import sources
        from tests.test_run_report import TestVerifyRunGate

        text = "The sky appears blue because of Rayleigh scattering."
        with tempfile.TemporaryDirectory() as tmp:
            run = TestVerifyRunGate()._build_claim_evidence_run(tmp, [{
                "claim_id": "c1", "ref_id": "r1", "scope": "abstract_only",
                "source_text": text,
                "outcome": "supports", "pair_status": "accepted",
                "terminal_outcome": "supports", "terminal_cause": "jury2_accepted",
                "terminal_resolution": "jury2_accepted", "terminal_assurance": "passed",
                "evidence": ["blue because of Rayleigh scattering"],
                "grounded": [{"span_id": "span-1",
                              "text": "blue because of Rayleigh scattering"}],
            }])
            stored_ref = {"id": "r1", "ref_number": 1}
            sources.store_text(run, stored_ref, "abstract", "user",
                               text, mapping="manual", library_ref=stored_ref)
            md, _summary = _render(run)
        line = next(item for item in md.splitlines() if "Tier progression" in item)
        self.assertIn("fulltext (user) ✓ — available, not judged", line)
        self.assertIn("abstract (user) ✓ — used", line)

    def test_externally_corroborated_text_support_is_capped_at_warning(self):
        from core.resolve import sources
        from tests.test_run_report import TestVerifyRunGate

        text = "The sky appears blue because of Rayleigh scattering."
        with tempfile.TemporaryDirectory() as tmp:
            run = TestVerifyRunGate()._build_claim_evidence_run(tmp, [{
                "claim_id": "c1", "ref_id": "r1", "source_text": text,
                "outcome": "supports", "pair_status": "accepted",
                "terminal_outcome": "supports", "terminal_cause": "jury2_accepted",
                "terminal_resolution": "jury2_accepted", "terminal_assurance": "passed",
                "evidence": ["blue because of Rayleigh scattering"],
                "grounded": [{"span_id": "span-1",
                              "text": "blue because of Rayleigh scattering"}],
            }])
            stored_ref = {"id": "r1", "ref_number": 1}
            sources.store_text(run, stored_ref, "fulltext", "user",
                               text, mapping="manual",
                               identity_status="externally_corroborated_text",
                               library_ref=stored_ref)
            md, summary = _render(run)
        self.assertEqual(summary["claims_warn"], 1)
        self.assertIn("support only from low-reliability text "
                      "(externally corroborated text)", md)

class TestEvidenceRegimeLine(unittest.TestCase):
    def test_runtime_line_shows_regime_and_does_not_contradict_it(self):
        from unittest.mock import patch
        import core.report.markdown.document as document

        original = document.load_run_projection

        def with_runtime(run_dir):
            projection = original(run_dir)
            projection["verify_runtime"] = {
                "backend": "local", "model": "m", "reasoning": "auto",
                "require_fulltext": False, "code_revision": "rev",
            }
            return projection

        with tempfile.TemporaryDirectory() as tmp:
            run = _build_run(tmp, [_ref(1)], {
                "r1": {"status": "resolved", "via": "crossref"},
            }, accuracy="maximum")
            with patch.object(document, "load_run_projection", with_runtime):
                md, _summary = _render(run)
        line = next(item for item in md.splitlines() if item.startswith("- Verify runtime:"))
        self.assertIn("evidence regime **maximum**", line)
        self.assertNotIn("full text required **no**", line)
        self.assertIn("full-text-only runtime switch **off**", line)


class TestRunNarrativeWording(unittest.TestCase):
    def test_narrative_does_not_claim_every_pair_was_assessed(self):
        from pathlib import Path

        locales = Path(__file__).resolve().parents[1] / "core/report/human/assets/locales"
        en = json.loads((locales / "en.json").read_text(encoding="utf-8"))
        it = json.loads((locales / "it.json").read_text(encoding="utf-8"))
        self.assertNotIn("assessed {pairs}", en["messages"]["summary.run_narrative"])
        self.assertNotIn("valutato {pairs}", it["messages"]["summary.run_narrative"])


if __name__ == "__main__":
    unittest.main()
