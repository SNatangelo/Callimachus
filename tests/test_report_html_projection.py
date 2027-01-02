# tests/test_report_html_projection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused contracts for the presentation-neutral human report projection."""

from __future__ import annotations

import json

from tests._bootstrap import *  # noqa: F401,F403

from core.infra.credential_catalog import credential_catalog
from core.invocation import project_venv_executable


_CREDENTIAL_COUNT_FIELDS = (
    "calls", "successful_http_responses", "http_401", "http_403",
    "http_429", "other_http_errors", "network_errors",
)


def _credential_metrics(*, core_counts=None):
    rows = []
    for item in credential_catalog():
        provider, env_name = item["provider"], item["env_name"]
        counts = {field: 0 for field in _CREDENTIAL_COUNT_FIELDS}
        if env_name == "CORE_API_KEY" and core_counts is not None:
            counts.update(core_counts)
        calls = counts["calls"]
        warning = (
            "credential_rejected_or_not_entitled"
            if calls and counts["http_401"] + counts["http_403"] == calls
            else None
        )
        rows.append({
            "provider": provider,
            "env_name": env_name,
            "present_at_start": env_name == "CORE_API_KEY",
            "used": calls > 0,
            **counts,
            "by_channel": {
                "resolve": dict(counts),
                "fetch": {field: 0 for field in _CREDENTIAL_COUNT_FIELDS},
                "search": {field: 0 for field in _CREDENTIAL_COUNT_FIELDS},
            },
            "warning_code": warning,
        })
    totals = {
        field: sum(row[field] for row in rows)
        for field in _CREDENTIAL_COUNT_FIELDS
    }
    totals.update({
        "keys_present_at_start": sum(row["present_at_start"] for row in rows),
        "keys_used": sum(row["used"] for row in rows),
    })
    return {
        "recorded": True,
        "recorded_at": "2026-09-06T00:00:00Z",
        "rows": rows,
        "totals": totals,
    }


def _core_row(metrics):
    return next(
        row for row in metrics["rows"] if row["env_name"] == "CORE_API_KEY"
    )


class TestHumanReportProjection(unittest.TestCase):
    def _run_projection(self):
        return {
            "parse_effective": {
                "manuscript": {
                    "id": "run-1", "filename": "paper.pdf", "sha256": "abc",
                    "title": "A Clear Report Title for Readers",
                },
                "claims": [
                    {"id": "c2", "sentence": "Second claim [2].", "marker_raw": "[2]"},
                    {"id": "c1", "sentence": "First claim [1].", "marker_raw": "[1]"},
                ],
                "references": [
                    {"id": "r2", "ref_number": 2, "title": "Second source", "cited_coordinates": [
                        {"kind": "container", "normalized_value": "Journal"},
                        {"kind": "volume", "normalized_value": "1"},
                    ]},
                    {"id": "r1", "ref_number": 1, "title": "First source"},
                ],
                "citations": [
                    {"claim_id": "c2", "ref_id": "r2", "ref_number": 2},
                    {"claim_id": "c1", "ref_id": "r1", "ref_number": 1},
                    {"claim_id": "c2", "ref_id": None, "marker_raw": "[missing]"},
                ],
                "table_only_citations": [
                    {"ref_id": "r1", "ref_number": 1, "marker_raw": "[1]"},
                ],
                "coverage": {"claim_count": 2},
            },
            "resolve_map": {
                "r1": {"status": "resolved", "reference_status_tag": "verified", "title": "First source"},
                "r2": {"status": "unverified", "title": "Second source"},
            },
            "manifest": {"entries": [
                {"ref_id": "r1", "source_text_id": "source-1", "tier": "fulltext"},
                {"ref_id": "r2", "source_text_id": "source-2", "tier": "abstract"},
            ]},
            "current_text_availability_by_ref": {"r1": "fulltext", "r2": "abstract"},
            "fetch_attempts_by_ref": {"r1": [{"attempt_id": "fetch-1", "attempt_order": 1}]},
            "verification_pair_states": [
                {"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "status": "accepted",
                 "terminal_at": "2026-01-01T00:00:00Z"},
                {"claim_id": "c2", "ref_id": "r2", "scope": "abstract_only", "status": "exhausted",
                 "terminal_at": "2026-01-01T00:00:00Z"},
            ],
            "verification_projection": [
                {"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
                 "semantic_outcome": "supports", "result_class": "positive",
                 "crediting": True, "operational_complete": True},
                {"claim_id": "c2", "ref_id": "r2", "scope": "abstract_only",
                 "semantic_outcome": None, "result_class": "unresolved",
                 "crediting": False, "operational_complete": True},
            ],
            "verification_raw": {
                "candidates": [], "candidate_events": [], "logical_requests": [],
                "jury1_rejections": [], "dispatch_attempts": [], "dispatch_events": [],
            },
            "verify_runtime": {"accuracy": "maximum"},
            "verify_policy": {"jury2_level": "medium", "context_mode": "full_text"},
            "execution": {"debug_mode": False, "debug_labels": []},
            "manuscript_text": (
                "A Clear Report Title for\nReaders\n"
                "Ada Lovelace\nGrace Hopper\nExample University\nAbstract\nBody"
            ),
            "llm_metrics": {"by_provider_model_role": [], "totals": {"attempts": 0}},
            "manual_parse_adjudication": [],
            "unreadable": {"entries": []},
        }

    def _single_claim_projection(self, rows, *, availability=None, manifest=None):
        projection = self._run_projection()
        projection["parse_effective"]["claims"] = [
            claim for claim in projection["parse_effective"]["claims"] if claim["id"] == "c1"
        ]
        projection["parse_effective"]["citations"] = [
            {"claim_id": "c1", "ref_id": "r1", "ref_number": 1},
            {"claim_id": "c1", "ref_id": "r2", "ref_number": 2},
        ]
        projection["verification_pair_states"] = []
        projection["verification_projection"] = rows
        if availability is not None:
            projection["current_text_availability_by_ref"] = availability
        if manifest is not None:
            projection["manifest"] = {"entries": manifest}
        return projection

    @staticmethod
    def _row(ref_id, outcome, scope="fulltext_complete", **extra):
        return {"claim_id": "c1", "ref_id": ref_id, "scope": scope,
                "semantic_outcome": outcome,
                "result_class": "positive" if outcome == "supports" else "negative",
                "crediting": outcome == "supports", "operational_complete": True,
                "resolution": "jury2_accepted", **extra}

    def test_a_verdict_jury2_did_not_settle_never_makes_the_overall_result_green_or_red(self):
        codes = {"jury2_technical": "pertinence_unchecked",
                 "jury2_provider_uncertain": "pertinence_uncertain"}
        for resolution, assurance in codes.items():
            with self.subTest(assurance=assurance):
                [other] = set(codes.values()) - {assurance}
                self._never_green_or_red(resolution, assurance, f"technical.claim.{other}")

    def _never_green_or_red(self, resolution, assurance, other_code):
        def assessment(*rows):
            return self._assessment(
                self._single_claim_projection(list(rows)))["overview"]["assessment"]

        def unchecked(ref_id, outcome):
            return {**self._row(ref_id, outcome), "crediting": False,
                    "assurance": assurance, "resolution": resolution}

        code = f"technical.claim.{assurance}"
        passed = {"assurance": "jury2_passed"}
        for outcome in ("supports", "partial", "contradicts"):
            with self.subTest(outcome=outcome):
                result = assessment(
                    self._row("r1", "supports", **passed), unchecked("r2", outcome))
                self.assertNotIn(result["state"], ("green", "red"))
                self.assertEqual(result["hard_findings"], 0)
                self.assertIn(code, result["reason_codes"])
                self.assertNotIn(other_code, result["reason_codes"])
                self.assertNotIn("technical.claim.contested_assurance", result["reason_codes"])
        contested = assessment(
            self._row("r1", "supports", **passed),
            {**self._row("r2", "contradicts"), "assurance": "contested"})
        self.assertNotIn(code, contested["reason_codes"])
        self.assertIn("technical.claim.contested_assurance", contested["reason_codes"])
        ordinary = assessment(
            self._row("r1", "supports", **passed), self._row("r2", "supports", **passed))
        self.assertNotIn(code, ordinary["reason_codes"])

    def test_sources_say_no_full_text_exists_only_when_it_is_a_fact(self):
        projection = self._run_projection()
        projection["resolve_map"] = {
            "r1": {"status": "resolved", "via": "courtlistener", "fulltext_exists": False,
                   "abstract": "An abstract."},
            "r2": {"status": "resolved", "via": "europepmc", "fulltext_exists": False,
                   "abstract": "An abstract."},
        }
        sources = {row["reference"]["id"]: row for row in self._assessment(projection)["sources"]}
        self.assertFalse(sources["r1"]["no_full_text_exists"])
        self.assertTrue(sources["r2"]["no_full_text_exists"])

    def test_a_held_full_text_overrides_a_record_saying_none_exists(self):
        projection = self._run_projection()
        projection["resolve_map"] = {
            ref_id: {"status": "resolved", "via": "europepmc", "fulltext_exists": False,
                     "abstract": "An abstract."}
            for ref_id in ("r1", "r2")
        }
        projection["manifest"] = {"entries": [
            {"ref_id": "r1", "tier": "fulltext", "origin": "user", "stored_as": "r1.txt"},
            {"ref_id": "r2", "tier": "fulltext", "origin": "user", "stored_as": "r2.txt"},
        ]}
        # r2's file is gone: like the Markdown report, the record speaks again.
        projection["current_text_availability_by_ref"] = {"r1": "fulltext", "r2": "abstract"}
        sources = {row["reference"]["id"]: row for row in self._assessment(projection)["sources"]}
        self.assertFalse(sources["r1"]["no_full_text_exists"])
        self.assertTrue(sources["r2"]["no_full_text_exists"])

    def test_a_pair_judged_on_the_opening_is_marked(self):
        projection = self._single_claim_projection(
            [self._row("r1", "supports"), self._row("r2", "supports")])
        projection["opening_judged_pairs"] = [["c1", "r2", "fulltext_complete"]]
        pairs = {row["ref_id"]: row for row in self._assessment(projection)["pairs"]}
        self.assertFalse(pairs["r1"]["judged_on_opening"])
        self.assertTrue(pairs["r2"]["judged_on_opening"])

    @staticmethod
    def _findings(result):
        """The colour and what it rests on, without what was left open."""
        return {
            key: value for key, value in result["overview"]["assessment"].items()
            if not key.startswith(("sources_", "claims_", "citations_"))
        }

    def _assessment(self, projection):
        from core.report.human.projection import build_human_report_projection

        return build_human_report_projection(projection).as_dict()

    def test_d1_d5_unavailable_source_is_left_open_and_has_its_own_reason(self):
        result = self._assessment(self._single_claim_projection(
            [self._row("r1", "supports")],
            availability={"r1": "fulltext", "r2": "absent"},
        ))
        assessment = result["overview"]["assessment"]
        # The claim was judged on its other source; what was not is said, not held against the paper.
        self.assertEqual(assessment["state"], "green")
        self.assertEqual((assessment["sources_not_judged"], assessment["sources_cited"]), (1, 2))
        self.assertIn("technical.claim.source_unavailable", assessment["reason_codes"])
        self.assertNotIn("technical.claim.incomplete_pair_coverage", assessment["reason_codes"])
        pair = next(item for item in result["pairs"] if item["ref_id"] == "r2")
        self.assertEqual(pair["support_assessability"], "source_unavailable")
        self.assertEqual(pair["operational_status"], "not_started")

    def test_d2_guard_rejected_source_is_not_assessable_not_unresolved(self):
        rejected = {"claim_id": "c1", "ref_id": "r2", "scope": "fulltext_complete",
                    "semantic_outcome": None, "result_class": "unresolved",
                    "crediting": False, "operational_complete": True,
                    "resolution": "retracted_source"}
        result = self._assessment(self._single_claim_projection(
            [self._row("r1", "supports"), rejected],
        ))
        codes = result["overview"]["assessment"]["reason_codes"]
        # The text exists: the report must not ask the reader to supply it.
        self.assertIn("technical.claim.source_rejected", codes)
        self.assertNotIn("technical.claim.source_unavailable", codes)
        actions = {item["action"] for item in result["remediation"]["guidance"]}
        self.assertIn("replace_retracted_source", actions)
        self.assertNotIn("provide_source_text", actions)
        self.assertNotIn("technical.claim.no_semantic_outcome", codes)
        self.assertEqual(result["overview"]["assessment"]["state"], "green")
        self.assertEqual(result["overview"]["assessment"]["sources_not_judged"], 1)
        pair = next(item for item in result["pairs"] if item["ref_id"] == "r2")
        self.assertEqual(pair["support_assessability"], "source_rejected")

    def test_contaminated_claim_is_not_reported_as_a_refused_or_missing_text(self):
        rows = [self._row("r1", "supports"), {
            **self._row("r2", None), "result_class": "unresolved", "crediting": False,
            "resolution": "structural_claim_contamination"}]
        assessment = self._assessment(self._single_claim_projection(rows))["overview"]["assessment"]
        codes = assessment["reason_codes"]
        self.assertNotIn("technical.claim.source_rejected", codes)
        self.assertNotIn("technical.claim.source_unavailable", codes)
        self.assertIn("technical.claim.no_semantic_outcome", codes)
        # The claim was judged on its other source; what was not is said, not held against the paper.
        self.assertEqual(assessment["state"], "green")
        self.assertEqual((assessment["sources_not_judged"], assessment["sources_cited"]), (1, 2))

    def test_d4_all_off_topic_is_hard_only_with_full_coverage(self):
        partial = self._assessment(self._single_claim_projection(
            [self._row("r1", "off_topic")],
            availability={"r1": "fulltext", "r2": "absent"},
        ))["overview"]["assessment"]
        self.assertNotIn("hard.claim.all_off_topic", partial["reason_codes"])
        self.assertIn("review.claim.off_topic", partial["reason_codes"])
        full = self._assessment(self._single_claim_projection(
            [self._row("r1", "off_topic"), self._row("r2", "off_topic")],
        ))["overview"]["assessment"]
        self.assertIn("hard.claim.all_off_topic", full["reason_codes"])

    def test_d9_negative_on_preview_snippet_is_review_not_hard(self):
        result = self._assessment(self._single_claim_projection([
            self._row("r1", "contradicts", scope="preview_snippet"),
            self._row("r2", "off_topic", scope="preview_snippet"),
        ]))
        codes = result["overview"]["assessment"]["reason_codes"]
        self.assertFalse([code for code in codes if code.startswith("hard.claim")])
        self.assertIn("review.claim.low_reliability_evidence", codes)
        self.assertEqual(result["overview"]["assessment"]["state"], "grey")

    def test_d7_support_only_from_externally_corroborated_text_is_review(self):
        manifest = [
            {"ref_id": "r1", "source_text_id": "source-1", "tier": "fulltext",
             "identity_status": "externally_corroborated_text"},
            {"ref_id": "r2", "source_text_id": "source-2", "tier": "fulltext",
             "identity_status": "externally_corroborated_text"},
        ]
        result = self._assessment(self._single_claim_projection(
            [self._row("r1", "supports"), self._row("r2", "supports")], manifest=manifest,
        ))
        assessment = result["overview"]["assessment"]
        self.assertIn("review.claim.low_reliability_evidence", assessment["reason_codes"])
        self.assertEqual(assessment["state"], "grey")
        pair = next(item for item in result["pairs"] if item["ref_id"] == "r1")
        self.assertEqual(pair["low_reliability_basis"], "externally corroborated text")

    def test_review_labels_are_informational_and_do_not_change_assessment_or_concerns(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        assessment_before = build_human_report_projection(
            projection
        ).as_dict()["overview"]["assessment"]
        projection["resolve_map"]["r2"].update({
            "attempts": [
                {"identity_search": {"resolver": "crossref", "completion": "complete", "outcome": "no_compatible_identity"}},
                {"identity_search": {"resolver": "openalex", "completion": "complete", "outcome": "candidate_incompatible"}},
            ],
            "evidence_profile": {
                "bibliographic_adjudication": {"outcome": "checks_incomplete", "identity_status": "not_identified", "check_status": "incomplete", "correction_status": "not_found"},
                "resolver_coverage": {"authority": {"record_id": "nlm:1", "snapshot_sha256": "a" * 64, "canonical_title": "Journal"}, "article_lookups": [{"resolver": "pubmed", "query_contract": "coordinates", "scope": "canonical journal/year/volume/first locator", "completion": "complete", "match_status": "no_compatible_article", "http_status": 200, "source_url": "https://example.invalid", "response_sha256": "b" * 64, "reason": "complete lookup"}]},
            },
        })

        result = build_human_report_projection(projection).as_dict()
        source = next(item for item in result["sources"] if item["reference"]["id"] == "r2")
        self.assertEqual(
            [item["code"] for item in source["bibliographic_review_labels"]],
            ["incomplete_bibliographic_source", "not_found_after_completed_searches", "no_compatible_article_at_cited_coordinates"],
        )
        self.assertIsNone(source["bibliographic_concern"])
        # Not-found evidence stays a grey verdict with informational notes, never an accusation.
        self.assertEqual(source["bibliographic_verdict"]["level"], 0)
        self.assertEqual(
            [item["code"] for item in source["bibliographic_verdict"]["findings"]],
            ["incomplete_bibliographic_source", "not_found_after_completed_searches", "no_compatible_article_at_cited_coordinates"],
        )
        self.assertEqual(result["overview"]["sources_completed_search_review"], 1)
        self.assertEqual(result["overview"]["sources_coordinate_lookup_review"], 1)
        self.assertEqual(result["overview"]["sources_incomplete_bibliographic_source"], 1)
        self.assertEqual(result["overview"]["sources_suspected_fabricated"], 0)
        self.assertEqual(result["overview"]["sources_elevated_bibliographic_suspicion"], 0)
        self.assertEqual(result["overview"]["assessment"], assessment_before)

    def test_native_identity_controls_confirmation_of_resolved_candidates(self):
        from core.report.human.projection import build_human_report_projection

        for identity_status, confirmed in (
            ("not_identified", 0), ("identified", 1), ("identified_with_errors", 1),
        ):
            with self.subTest(identity_status=identity_status):
                projection = self._run_projection()
                projection["resolve_map"]["r1"]["evidence_profile"] = {
                    "bibliographic_adjudication": {"identity_status": identity_status},
                }
                overview = build_human_report_projection(projection).as_dict()["overview"]
                self.assertEqual(overview["sources_identity_confirmed"], confirmed)
                self.assertEqual(overview["sources_identity_not_automatically_confirmed"], 2 - confirmed)
                self.assertFalse(any("identity_confirmed_automatically" in item for item in
                                     build_human_report_projection(projection).as_dict()["sources"]))
                # A record report.md calls not verified is never a confirmed source.
                projection["resolve_map"]["r1"]["reference_status_tag"] = "weak_metadata_match"
                result = build_human_report_projection(projection).as_dict()
                self.assertEqual(result["overview"]["sources_identity_confirmed"], 0)
                flagged = [item["reference"]["id"] for item in result["sources"]
                           if item.get("identity_confirmed_automatically") is False]
                self.assertEqual(flagged, ["r1"] if confirmed else [])

    def test_hard_identifier_error_labels_bind_refutations_to_the_original_identifier(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["references"].extend([
            {"id": "r3", "ref_number": 3, "title": "Unrecovered DOI source", "doi": "10.5555/unrecovered"},
            {"id": "r4", "ref_number": 4, "title": "Wrong ISBN target source", "isbn": "978-1-5555-0000-1"},
            {"id": "r5", "ref_number": 5, "title": "Technical source", "doi": "10.5555/technical"},
            {"id": "r6", "ref_number": 6, "title": "Search miss source", "doi": "10.5555/search-miss"},
            {"id": "r7", "ref_number": 7, "title": "No identifier source"},
            {"id": "r8", "ref_number": 8, "title": "Candidate DOI source", "doi": "10.5555/cited-original"},
            {"id": "r9", "ref_number": 9, "title": "Blank identifier source", "doi": "   "},
            {"id": "r10", "ref_number": 10, "title": "Recovery marker without admitted identity", "doi": "10.5555/unadmitted"},
        ])
        projection["parse_effective"]["references"][0]["doi"] = "10.5555/cited-original"
        projection["parse_effective"]["citations"].append(
            {"claim_id": "c1", "ref_id": "r2", "ref_number": 2}
        )

        def adjudication(outcome, identity_status, refutations=()):
            return {
                "outcome": outcome,
                "identity_status": identity_status,
                "check_status": "complete",
                "correction_status": "identified" if identity_status == "identified_with_errors" else "not_found",
                "refutations": list(refutations),
            }

        def refutation(kind, field, cited_value):
            return {
                "kind": kind, "field": field, "cited_value": cited_value,
                "observed_value": None, "source": "identifier_validation",
                "basis": "typed native identifier refutation",
            }

        recovered_adjudication = adjudication(
            "identified_with_errors", "identified_with_errors",
            [refutation("identifier_not_found", "doi", "10.5555/cited-original")],
        )
        projection["resolve_map"]["r2"].update({
            "status": "not_found",
            "identifier_error_recovered": True,
            "identity": {"scheme": "doi", "value": "10.5555/corrected"},
            "evidence_profile": {"bibliographic_adjudication": recovered_adjudication},
        })
        projection["resolve_map"].update({
            "r3": {
                "status": "unverified",
                "evidence_profile": {"bibliographic_adjudication": adjudication(
                    "refuted", "not_identified",
                    [refutation("identifier_not_found", "doi", "10.5555/unrecovered")],
                )},
            },
            "r4": {
                "status": "identifier_mismatch",
                "evidence_profile": {"bibliographic_adjudication": adjudication(
                    "refuted", "not_identified",
                    [refutation("identifier_targets_other_work", "isbn", "978-1-5555-0000-1")],
                )},
            },
            "r5": {
                "status": "unverified",
                "attempts": [
                    {"via": "crossref", "status": "http_error", "http_status": 400},
                    {"via": "openalex", "status": "rate_limited", "http_status": 429},
                ],
                "evidence_profile": {"bibliographic_adjudication": adjudication(
                    "checks_incomplete", "not_identified",
                )},
            },
            "r6": {
                "status": "unverified",
                "attempts": [{"identity_search": {
                    "resolver": "crossref", "completion": "complete",
                    "outcome": "no_compatible_identity",
                }}],
                "evidence_profile": {"bibliographic_adjudication": adjudication(
                    "checks_incomplete", "not_identified",
                )},
            },
            "r7": {
                "status": "not_found",
                "evidence_profile": {"bibliographic_adjudication": adjudication(
                    "refuted", "not_identified",
                )},
            },
            "r8": {
                "status": "not_found",
                "evidence_profile": {"bibliographic_adjudication": adjudication(
                    "refuted", "not_identified",
                    [refutation("identifier_not_found", "doi", "10.5555/candidate")],
                )},
            },
            "r9": {
                "status": "not_found",
                "evidence_profile": {"bibliographic_adjudication": adjudication(
                    "refuted", "not_identified",
                    [refutation("identifier_not_found", "doi", "   ")],
                )},
            },
            "r10": {
                "status": "not_found",
                "identifier_error_recovered": True,
                "evidence_profile": {"bibliographic_adjudication": adjudication(
                    "refuted", "not_identified",
                )},
            },
        })

        result = build_human_report_projection(projection).as_dict()
        sources = {item["reference"]["id"]: item for item in result["sources"]}

        self.assertEqual(
            [label["code"] for label in sources["r2"]["bibliographic_review_labels"]],
            ["hard_identifier_error"],
        )
        self.assertEqual(
            sources["r2"]["bibliographic_review_labels"][0]["identifier_findings"],
            [{
                "kind": "identifier_not_found",
                "field": "doi",
                "cited_value": "10.5555/cited-original",
                "observed_value": None,
                "source": "identifier_validation",
                "basis": "typed native identifier refutation",
            }],
        )
        self.assertEqual(sources["r2"]["resolve"]["identity"]["value"], "10.5555/corrected")
        self.assertTrue(sources["r2"]["resolve"]["identifier_error_recovered"])
        self.assertEqual(
            sources["r2"]["resolve"]["evidence_profile"]["bibliographic_adjudication"],
            recovered_adjudication,
        )
        self.assertEqual(sources["r2"]["resolve"]["status"], "not_found")
        self.assertEqual(sources["r10"]["resolve"]["status"], "not_found")
        self.assertTrue(sources["r10"]["resolve"]["identifier_error_recovered"])
        self.assertEqual(
            sources["r10"]["resolve"]["evidence_profile"]["bibliographic_adjudication"]["identity_status"],
            "not_identified",
        )
        self.assertEqual(result["overview"]["source_identity_counts"], {
            "identifier_mismatch": 1,
            "not_found": 5,
            "resolved": 1,
            "unverified": 3,
        })
        self.assertEqual(result["overview"]["sources_identity_confirmed"], 2)
        self.assertEqual(result["overview"]["sources_identity_not_automatically_confirmed"], 8)
        self.assertEqual(len(sources["r2"]["claim_ids"]), 2)
        self.assertEqual(sources["r3"]["bibliographic_review_labels"][0]["code"], "hard_identifier_error")
        self.assertEqual(sources["r4"]["bibliographic_review_labels"][0]["code"], "hard_identifier_error")
        for ref_id in ("r1", "r5", "r6", "r7", "r8", "r9"):
            self.assertNotIn(
                "hard_identifier_error",
                [label["code"] for label in sources[ref_id]["bibliographic_review_labels"]],
                ref_id,
            )
        self.assertEqual(result["overview"]["sources_hard_identifier_error"], 3)

    def test_authors_printed_but_unread_keep_the_source_below_green(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        reference = next(item for item in projection["parse_effective"]["references"] if item["id"] == "r1")
        reference["raw_entry"] = "Ada North. First source. 2021."
        projection["resolve_map"]["r1"] = {
            "status": "resolved", "title": "First source", "reference_status_tag": "verified",
            "bibliographic_integrity": {"fields": {"title": {"status": "match"}, "year": {"status": "match"}}},
        }
        source = next(
            item for item in build_human_report_projection(projection).as_dict()["sources"] if item["reference"]["id"] == "r1")
        self.assertEqual(source["bibliographic_verdict"], {
            "level": 2, "code": "verified_fields_unchecked",
            "findings": [{"code": "field_not_assessed", "params": {"field": "authors"}}],
        })

    def test_author_list_discrepancy_requires_review_without_refuting_identity(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = projection["parse_effective"]["citations"][:2]
        projection["parse_effective"]["references"][0].update({
            "doi": "10.1001/jama.2017.3091",
            "year": 2017,
            "raw_entry": (
                "Tringale KR, Hattangadi-Gluth JA, Tannenbaum SL, et al. "
                "Types and distribution. JAMA. 2017."
            ),
        })
        projection["resolve_map"]["r2"].update({
            "status": "resolved",
            "attempts": [{
                "status": "resolved", "via": "crossref",
                "matched_authors": ["Tringale", "Marshall", "Hattangadi-Gluth"],
            }],
            "evidence_profile": {
                "bibliographic_adjudication": {
                    "outcome": "identified", "identity_status": "identified",
                },
            },
        })
        projection["verification_projection"][1].update({
            "semantic_outcome": "supports", "result_class": "positive", "crediting": True,
        })

        result = build_human_report_projection(projection).as_dict()
        source = next(item for item in result["sources"] if item["reference"]["id"] == "r2")

        self.assertEqual(source["resolve"]["status"], "resolved")
        self.assertIsNone(source["bibliographic_concern"])
        self.assertEqual(source["bibliographic_review_labels"][0]["code"], "author_list_discrepancy")
        self.assertEqual(self._findings(result), {
            "state": "yellow",
            "hard_findings": 0,
            "review_findings": 1,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": ["review.source.author_list_discrepancy"],
        })

    def _support_mix_projection(self, *, partials: int, total: int = 10):
        projection = self._run_projection()
        projection["parse_effective"]["claims"] = [
            {"id": f"c{index}", "sentence": f"Claim {index} [1].", "marker_raw": "[1]"}
            for index in range(1, total + 1)
        ]
        projection["parse_effective"]["citations"] = [
            {"claim_id": f"c{index}", "ref_id": "r1", "ref_number": 1}
            for index in range(1, total + 1)
        ]
        projection["parse_effective"]["table_only_citations"] = []
        projection["verification_pair_states"] = []
        projection["verification_projection"] = [
            {
                "claim_id": f"c{index}", "ref_id": "r1",
                "scope": "fulltext_complete",
                "semantic_outcome": "partial" if index <= partials else "supports",
                "result_class": "incomplete" if index <= partials else "positive",
                "crediting": index > partials,
                "operational_complete": True,
            }
            for index in range(1, total + 1)
        ]
        return projection

    def test_projection_is_deterministic_json_and_cross_linked(self):
        from core.report.human.projection import build_human_report_projection

        first = build_human_report_projection(self._run_projection()).as_dict()
        second = build_human_report_projection(self._run_projection()).as_dict()

        self.assertEqual(first, second)
        self.assertEqual(json.loads(json.dumps(first, sort_keys=True)), first)
        self.assertEqual(first["overview"], {
            "claims_total": 2,
            "references_total": 2,
            "references_cited": 2,
            "citations_total": 3,
            "orphan_citations": 1,
            "source_correction_unresolved": 0,
            "pairs_total": 2,
            "pairs_completed": 2,
            "pairs_by_semantic_outcome": {"no_outcome": 1, "supports": 1},
            "pairs_by_result_class": {"positive": 1, "unresolved": 1},
            "claims_with_crediting_support": 1,
            "source_identity_counts": {"resolved": 1, "unverified": 1},
            "sources_identity_confirmed": 1,
            "sources_identity_not_automatically_confirmed": 1,
            "sources_suspected_fabricated": 0,
            "sources_elevated_bibliographic_suspicion": 0,
            "sources_completed_search_review": 0,
            "sources_coordinate_lookup_review": 0,
            "sources_incomplete_bibliographic_source": 0,
            "sources_hard_identifier_error": 0,
            "sources_retracted": 0,
            "sources_retraction_unchecked": 0,
            "sources_retraction_registry_unavailable": 0,
            "table_only_citations": 1,
            "assessment": {
                "state": "yellow",
                "sources_not_verified": 1,
                "sources_not_judged": 1,
                "sources_cited": 2,
                "claims_not_judged": 1,
                "claims_citing": 2,
                "sources_uncited": 0,
                "citations_without_source": 1,
                "citations_total": 3,
                "hard_findings": 0,
                "review_findings": 2,
                "minor_findings": 0,
                "technical_findings": 1,
                "reason_codes": [
                    "review.claim.orphan_citation",
                    "review.manuscript.sources_not_identified",
                    "technical.claim.no_semantic_outcome",
                ],
            },
        })
        self.assertEqual(first["execution"], {
            "debug_mode": False, "debug_labels": [],
        })
        self.assertEqual(first["manuscript"]["display_title"], "A Clear Report Title for Readers")
        self.assertEqual([source["reference"]["id"] for source in first["sources"]], ["r1", "r2"])
        self.assertEqual([source["display_id"] for source in first["sources"]], ["[1]", "[2]"])
        self.assertEqual(first["sources"][0]["claim_ids"], ["c1"])
        self.assertEqual(first["sources"][0]["claim_display_ids"], ["C2"])
        self.assertEqual([claim["claim"]["id"] for claim in first["claims"]], ["c2", "c1"])
        self.assertEqual([claim["display_id"] for claim in first["claims"]], ["C1", "C2"])
        self.assertEqual([claim["focus_text"] for claim in first["claims"]], [
            "Second claim.", "First claim.",
        ])
        self.assertEqual(first["claims"][1]["pair_ids"], [{
            "claim_id": "c1", "claim_display_id": "C2",
            "ref_id": "r1", "scope": "fulltext_complete",
            "source_display_id": "[1]",
        }])
        self.assertEqual(first["sources"][0]["current_text_availability"], "fulltext")
        self.assertEqual(first["pairs"][0]["current_text_availability"], "abstract")
        self.assertEqual(first["pairs"][0]["operational_status"], "exhausted")
        self.assertEqual([pair["claim_id"] for pair in first["pairs"]], ["c2", "c1"])
        self.assertEqual(
            [(pair["claim_display_id"], pair["source_display_id"]) for pair in first["pairs"]],
            [("C1", "[2]"), ("C2", "[1]")],
        )
        self.assertEqual(first["configuration"]["verify_policy"]["jury2_level"], "medium")
        self.assertEqual(first["table_only_citations"], [{
            "marker_raw": "[1]", "ref_id": "r1", "ref_number": 1,
            "source_display_citation": "First source", "source_display_id": "[1]",
        }])
        self.assertEqual(first["attention"], [
            {"entity": "citation", "claim_id": "c2", "claim_display_id": "C1", "reason": "orphan",
             "citation": {"claim_id": "c2", "marker_raw": "[missing]", "ref_id": None}},
            {"entity": "pair", "claim_id": "c2", "claim_display_id": "C1",
             "ref_id": "r2", "source_display_id": "[2]", "source_display_citation": "Second source",
             "scope": "abstract_only", "result_class": "unresolved",
             "semantic_outcome": None, "resolution": None},
            {"entity": "source", "ref_id": "r2", "source_display_id": "[2]",
             "source_display_citation": "Second source", "identity_status": "unverified"},
        ])

    def test_claim_report_retains_each_scope_and_separates_current_text_from_used_basis(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["current_text_availability_by_ref"]["r1"] = "absent"
        projection["verification_pair_states"].append({
            "claim_id": "c1", "ref_id": "r1", "scope": "abstract_only",
            "status": "uncertain", "terminal_at": "2026-01-02T00:00:00Z",
        })
        projection["verification_projection"].append({
            "claim_id": "c1", "ref_id": "r1", "scope": "abstract_only",
            "semantic_outcome": "partial", "result_class": "incomplete",
            "crediting": False, "operational_complete": True,
        })

        result = build_human_report_projection(projection).as_dict()
        pair_rows = [
            pair for pair in result["pairs"]
            if pair["claim_id"] == "c1" and pair["ref_id"] == "r1"
        ]
        claim = next(item for item in result["claims"] if item["claim"]["id"] == "c1")

        self.assertEqual(
            {pair["scope"]: pair["verification"]["semantic_outcome"] for pair in pair_rows},
            {"fulltext_complete": "supports", "abstract_only": "partial"},
        )
        self.assertEqual(
            {pair["scope"]: pair["operational_status"] for pair in pair_rows},
            {"fulltext_complete": "accepted", "abstract_only": "uncertain"},
        )
        self.assertEqual({pair["current_text_availability"] for pair in pair_rows}, {"absent"})
        self.assertEqual(
            {item["scope"] for item in claim["pair_ids"] if item["ref_id"] == "r1"},
            {"fulltext_complete", "abstract_only"},
        )
        self.assertNotIn("semantic_outcome", claim)

    def test_claimless_link_silent_marker_is_coverage_not_a_report_pair(self):
        from core.report.human.projection import build_human_report_projection
        from core.report.human.render import render_human_report

        projection = self._run_projection()
        # c2 would be left with no citation at all, which is an orphan claim.
        projection["parse_effective"]["claims"] = [
            claim for claim in projection["parse_effective"]["claims"] if claim["id"] == "c1"
        ]
        projection["parse_effective"]["citations"] = [
            {"claim_id": "c1", "ref_id": "r1", "ref_number": 1},
            {
                "claim_id": None,
                "ref_id": "r2",
                "ref_number": 2,
                "provenance": "link_silent_resolved",
                "marker_raw": "2020",
            },
        ]
        projection["verification_pair_states"] = [
            projection["verification_pair_states"][0]
        ]
        projection["verification_projection"] = [
            projection["verification_projection"][0]
        ]

        value = build_human_report_projection(projection).as_dict()
        rendered = render_human_report(build_human_report_projection(projection))

        self.assertEqual(value["overview"]["citations_total"], 2)
        self.assertEqual(value["overview"]["references_cited"], 1)
        self.assertEqual(value["overview"]["pairs_total"], 1)
        self.assertEqual([(pair["claim_id"], pair["ref_id"]) for pair in value["pairs"]], [("c1", "r1")])
        source = next(item for item in value["sources"] if item["reference"]["id"] == "r2")
        self.assertEqual(source["claim_ids"], [])
        self.assertIn("<!doctype html>", rendered.body)

    def test_remediation_guidance_dedupes_terminal_causes_and_rejects_private_fields(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["verification_pair_states"][1]["terminal_cause"] = "protocol_invalid"
        projection["remediation"] = {
            "interventions": [
                {
                    "kind": "operator_fetch", "effect": "operator_supplied_evidence",
                    "task_id": "task-1", "answer_id": "answer-1", "claim_id": None,
                    "ref_id": "r1", "source_id": "source-1", "action": "submitted",
                    "applied_at": "2026-01-01T00:00:00Z",
                    "admission_classification": "authority_authenticated_operator",
                },
                {
                    "kind": "source_identity_attestation",
                    "effect": "operator_identity_attestation",
                    "task_id": "task-2", "answer_id": "answer-2", "claim_id": None,
                    "ref_id": "r2", "source_id": "source-2",
                    "action": "attest_identity", "applied_at": "2026-01-02T00:00:00Z",
                    "admission_classification": "local_operator_unattested",
                },
            ],
            "child_run": {
                "run_origin": "remediated_from_completed", "parent_run_id": "parent-1",
                "provenance": {
                    "parent_run_id": "parent-1", "parent_input_sha256": "a" * 64,
                    "parent_report_sha256": "b" * 64, "parent_journal_sha256": "c" * 64,
                    "source_inventory_sha256": "d" * 64, "created_at": "2026-01-01T00:00:00Z",
                },
            },
            "footnote_split_required": [{"note_number": 7}],
        }
        value = build_human_report_projection(projection).as_dict()["remediation"]
        assert any(item["finding_kind"] == "terminal_cause" and item["code"] == "protocol_invalid" for item in value["guidance"])
        attribution = next(item for item in value["guidance"] if item["code"] == "review.claim.orphan_citation")
        assert attribution["child_run_command"] is None
        assert attribution["child_run_routes"][0]["child_start_command"].endswith("--manual-review")
        footnote = next(item for item in value["guidance"] if item["code"] == "footnote_source_review")
        assert footnote["child_run_routes"][0]["child_start_command"].endswith("--manual-review")
        assert value["interventions"][0]["answer_id"] == "answer-1"
        assert value["interventions"][1]["effect"] == "operator_identity_attestation"
        assert "authority_id" not in json.dumps(value)
        projection["remediation"]["interventions"][0]["raw_payload"] = {"url": "https://secret.test"}
        with self.assertRaisesRegex(ValueError, "unsupported fields"):
            build_human_report_projection(projection)

    def test_incomplete_coverage_uses_generic_completed_child_command(self):
        from core.report.human.projection import _remediation_projection

        value = _remediation_projection(
            {"reason_codes": ["technical.claim.incomplete_pair_coverage"]}, [],
            {"remediation": {"interventions": [], "child_run": None}},
        )
        assert value["guidance"][0]["child_run_routes"] == []
        assert value["guidance"][0]["child_run_command"] == (
            f"{project_venv_executable()} run.py --remediate-completed "
            "{PARENT_RUN} --run {CHILD_RUN}"
        )

    def test_an_uncertain_jury2_asks_to_compare_the_passages_and_a_failed_one_to_retry(self):
        from core.report.human.projection import _remediation_projection

        for resolution, assurance, expected in (
            ("jury2_provider_uncertain", "pertinence_uncertain",
             ("compare_passages_with_claim", "manual_check")),
            ("jury2_technical", "pertinence_unchecked", ("retry_verification", "retry")),
        ):
            with self.subTest(resolution=resolution):
                value = _remediation_projection(
                    {"reason_codes": [f"technical.claim.{assurance}"]},
                    [{"claim_id": "c1", "ref_id": "r1", "verification": {
                        "resolution": resolution, "semantic_outcome": "supports"}}],
                    {"remediation": {"interventions": [], "child_run": None}},
                )
                self.assertEqual(
                    [(row["finding_kind"], row["action"], row["mechanism"])
                     for row in value["guidance"]],
                    [("assessment_reason", *expected), ("terminal_resolution", *expected)],
                )

    def test_current_projection_never_guesses_title_from_manuscript_prose(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["manuscript"].pop("title")
        projection["manuscript_text"] = (
            "Provided proper attribution is provided, Google hereby grants permission "
            "to reproduce the tables and figures in this paper.\n"
            "Attention Is All You Need\nAshish Vaswani∗\nAbstract\nBody"
        )

        result = build_human_report_projection(projection).as_dict()

        self.assertIsNone(result["manuscript"]["display_title"])

    def test_assessment_is_green_for_clean_table_only_and_unverified_sources(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = projection["parse_effective"]["citations"][:2]
        projection["verification_projection"][1].update({
            "semantic_outcome": "supports",
            "result_class": "positive",
            "crediting": True,
        })

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "green",
            "hard_findings": 0,
            "review_findings": 0,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": [],
        })

    def test_assessment_requires_review_for_parser_low_reference_coverage(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = projection["parse_effective"]["citations"][:2]
        projection["parse_effective"]["coverage"] = {
            "cited": 1,
            "total": 15,
            "pct": 6.7,
            "in_prose": 1,
            "in_tables": 0,
            "uncited": list(range(2, 16)),
            "warning": "only 1 of 15 references are ever cited",
            "fatal": False,
        }
        projection["verification_projection"][1].update({
            "semantic_outcome": "supports",
            "result_class": "positive",
            "crediting": True,
        })

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "yellow",
            "hard_findings": 0,
            "review_findings": 1,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": ["review.manuscript.low_reference_coverage"],
        })

    def test_assessment_requires_review_for_missing_latex_input(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["coverage"] = {
            "warning": None, "fatal": False, "missing_latex_inputs": ["intro"],
        }
        projection["verification_projection"][1].update({
            "semantic_outcome": "supports",
            "result_class": "positive",
            "crediting": True,
        })

        result = build_human_report_projection(projection).as_dict()

        self.assertIn("review.manuscript.missing_latex_input",
                      result["overview"]["assessment"]["reason_codes"])

    def test_a_possible_citation_left_out_is_listed_without_changing_the_state(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["verification_projection"][1].update({
            "semantic_outcome": "supports",
            "result_class": "positive",
            "crediting": True,
        })
        before = build_human_report_projection(projection).as_dict()["overview"]
        projection["parse_effective"].setdefault("_debug", {})["extract"] = {
            "possible_citations": ["The score fell to 10²."]}
        after = build_human_report_projection(projection).as_dict()["overview"]

        self.assertNotIn("possible_citations", before)
        self.assertEqual(after["possible_citations"], ["The score fell to 10²."])
        self.assertEqual(after["assessment"], before["assessment"])

    def test_an_unread_reference_list_is_told_without_changing_the_state(self):
        from core.report.human.projection import build_human_report_projection

        notice = {"kind": "not_linked", "count": 2, "lists": "Chapter 1"}
        projection = self._run_projection()
        before = build_human_report_projection(projection).as_dict()["overview"]
        projection["parse_effective"].setdefault("_debug", {})["extract"] = {
            "reference_list_notices": [notice]}
        after = build_human_report_projection(projection).as_dict()["overview"]

        self.assertNotIn("reference_list_notices", before)
        self.assertEqual(after.pop("reference_list_notices"), [notice])
        self.assertEqual(after, before)

    def test_assessment_is_grey_when_half_of_the_claims_are_not_judged(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["verification_projection"][0].update({
            "semantic_outcome": "partial",
            "result_class": "incomplete",
        })

        projection["resolve_map"]["r2"]["reference_status_tag"] = "verified"

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "grey",
            "hard_findings": 0,
            "review_findings": 2,
            "minor_findings": 0,
            "technical_findings": 1,
            "reason_codes": [
                "review.claim.orphan_citation",
                "review.claim.partial_support",
                "technical.claim.no_semantic_outcome",
            ],
        })

    def test_assessment_treats_ambiguous_citation_as_technical_not_orphan(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = [
            {"claim_id": "c1", "ref_id": "r1", "ref_number": 1},
            {
                "claim_id": "c2",
                "ref_id": None,
                "marker_raw": "[1 or 2]",
                "candidate_ref_ids": ["r1", "r2"],
            },
        ]
        projection["verification_projection"] = [
            projection["verification_projection"][0]
        ]

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "green",
            "hard_findings": 0,
            "review_findings": 0,
            "minor_findings": 0,
            "technical_findings": 1,
            "reason_codes": [
                "technical.claim.ambiguous_citation",
                "technical.claim.no_semantic_outcome",
            ],
        })

    def test_assessment_is_green_for_a_minor_share_of_partial_support(self):
        from core.report.human.projection import build_human_report_projection

        result = build_human_report_projection(
            self._support_mix_projection(partials=2)
        ).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "green",
            "hard_findings": 0,
            "review_findings": 0,
            "minor_findings": 2,
            "technical_findings": 0,
            "reason_codes": ["minor.claim.partial_support"],
        })

    def test_assessment_is_yellow_when_partial_support_exceeds_a_quarter(self):
        from core.report.human.projection import build_human_report_projection

        result = build_human_report_projection(
            self._support_mix_projection(partials=3)
        ).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "yellow",
            "hard_findings": 0,
            "review_findings": 3,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": ["review.claim.partial_support"],
        })

    def test_assessment_is_red_for_two_distinct_contradicted_claims(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = projection["parse_effective"]["citations"][:2]
        for row in projection["verification_projection"]:
            row.update({"semantic_outcome": "contradicts", "result_class": "negative"})

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "red",
            "hard_findings": 2,
            "review_findings": 0,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": ["hard.claim.uncontested_contradiction"],
        })

    def test_assessment_deduplicates_a_bad_source_used_by_many_claims(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = [
            {"claim_id": "c1", "ref_id": "r1", "ref_number": 1},
            {"claim_id": "c2", "ref_id": "r1", "ref_number": 1},
        ]
        projection["verification_projection"] = [{
            "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
            "semantic_outcome": "supports", "result_class": "positive",
            "crediting": True, "operational_complete": True,
        }, {
            "claim_id": "c2", "ref_id": "r1", "scope": "fulltext_complete",
            "semantic_outcome": "supports", "result_class": "positive",
            "crediting": True, "operational_complete": True,
        }]
        projection["resolve_map"]["r1"]["status"] = "suspected_fabricated"

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "red",
            "hard_findings": 1,
            "review_findings": 0,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": [
                "hard.source.high_fabrication_suspicion",
                "hard.source.suspected_fabricated",
            ],
        })

    def test_report_ignores_retired_coverage_and_keeps_elevated_review_only(self):
        # Decision 4: the retired coverage "high" level and coverage-era
        # conclusions project nothing; a complete year-inventory absence is a
        # review-only elevated flag that never counts as fabricated.
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = (
            projection["parse_effective"]["citations"][:2]
        )
        for row in projection["verification_projection"]:
            row.update({
                "semantic_outcome": "supports", "result_class": "positive",
                "crediting": True,
            })
        projection["resolve_map"]["r1"] = {
            "status": "unverified",
            "evidence_profile": {
                "resolver_coverage": {
                    "suspicion_level": "high",
                    "conclusion": "fresh_covered_same_resolver_complete_article_miss",
                    "authority": {
                        "canonical_title": "Journal of Tests", "issns": ["1234-5678"],
                    },
                },
                "bibliographic_suspicion": {
                    "suspicion_level": "elevated",
                    "conclusion": "unconfirmed_or_unrecognized_journal_with_completed_bibliographic_misses",
                    "providers": ["crossref", "openalex"],
                },
            },
        }
        projection["resolve_map"]["r2"] = {
            "status": "unverified",
            "evidence_profile": {"bibliographic_suspicion": {
                "suspicion_level": "elevated",
                "conclusion": "complete_year_inventory_absence_with_completed_identity_misses",
                "providers": ["crossref", "openalex"],
            }},
        }

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(result["overview"]["sources_suspected_fabricated"], 0)
        self.assertEqual(
            result["overview"]["sources_elevated_bibliographic_suspicion"], 1,
        )
        self.assertEqual(self._findings(result), {
            "state": "yellow",
            "hard_findings": 0,
            "review_findings": 1,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": ["review.source.elevated_bibliographic_suspicion"],
        })
        concerns = {
            item["reference"]["id"]: item["bibliographic_concern"]
            for item in result["sources"]
        }
        self.assertIsNone(concerns["r1"])
        self.assertEqual(
            concerns["r2"]["level"], "elevated_bibliographic_suspicion",
        )
        self.assertEqual(concerns["r2"]["basis"], "complete_year_inventory_absence")
        self.assertEqual(concerns["r2"]["resolver"], "crossref")
        self.assertEqual(concerns["r2"]["providers"], ["crossref", "openalex"])

    def test_report_distinguishes_positive_refutation_from_search_absence(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["resolve_map"]["r1"] = {
            "status": "unverified", "reference_status_tag": "suspected_fabricated",
            "evidence_profile": {"bibliographic_adjudication": {
                "outcome": "refuted",
                "refutations": [{
                    "kind": "coordinate_occupied_by_other_work",
                    "source": "pubmed_coordinate_occupancy",
                    "cited_value": "Journal, 23, 261",
                    "observed_value": "A different article",
                }],
            }},
        }

        result = build_human_report_projection(projection).as_dict()
        concern = next(
            item["bibliographic_concern"] for item in result["sources"]
            if item["reference"]["id"] == "r1"
        )

        self.assertEqual(concern["level"], "reference_refuted")
        self.assertEqual(concern["basis"], "positive_refutation")
        self.assertEqual(concern["observed_work"], "A different article")
        self.assertEqual(result["overview"]["assessment"]["state"], "red")

    def test_report_preserves_complete_issue_absence_without_inventing_an_observed_work(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["resolve_map"]["r1"] = {
            "status": "unverified", "reference_status_tag": "suspected_fabricated",
            "evidence_profile": {"bibliographic_adjudication": {
                "outcome": "refuted",
                "refutations": [{
                    "kind": "absent_from_complete_issue",
                    "source": "pmc_complete_issue",
                    "cited_value": "Journal, volume 23, issue 4",
                    "observed_value": None,
                    "basis": "complete issue inventory does not contain the cited work",
                }],
            }},
        }

        result = build_human_report_projection(projection).as_dict()
        concern = next(
            item["bibliographic_concern"] for item in result["sources"]
            if item["reference"]["id"] == "r1"
        )

        self.assertEqual(concern["level"], "reference_refuted")
        self.assertEqual(concern["basis"], "documented_refutation")
        self.assertEqual(concern["refutation_kind"], "absent_from_complete_issue")
        self.assertIsNone(concern["observed_work"])

    def test_report_summarizes_issue_rosters_without_changing_the_run_records(self):
        projection = self._run_projection()
        members = [{"record_id": f"m{n}", "title": f"Work {n}"} for n in range(3)]
        sources = [{"role": "issue", "url": "https://dblp.org/db/conf/x/x2021", "response_sha256": "aa"}]
        attestation = {
            "provider": "dblp_venue_edition", "status": "complete", "target_status": "present",
            "target_member_order": 1, "members": members, "sources": sources,
        }
        absent = {**attestation, "provider": "other", "target_status": "absent", "target_member_order": None}
        projection["resolve_map"]["r1"]["evidence_profile"] = {"issue_attestations": [attestation, absent]}
        from core.report.human.projection import build_human_report_projection

        report = build_human_report_projection(projection).as_dict()
        source = next(item for item in report["sources"] if item["reference"]["id"] == "r1")
        present, missing = source["resolve"]["evidence_profile"]["issue_attestations"]
        self.assertNotIn("members", present)
        self.assertEqual((present["members_count"], present["target_member"]), (3, members[1]))
        self.assertEqual((present["status"], present["sources"]), ("complete", sources))
        self.assertEqual((missing["members_count"], missing["target_member"]), (3, None))
        self.assertEqual(attestation["members"], members)

    def test_elevated_issue_absence_keeps_incomplete_identity_provenance(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["resolve_map"]["r1"] = {
            "status": "unverified",
            "evidence_profile": {
                "bibliographic_adjudication": {
                    "outcome": "checks_incomplete",
                    "refutations": [{
                        "kind": "absent_from_complete_issue",
                        "source": "springer_complete_issue",
                        "cited_value": "Journal of Tests, volume 23, issue 4, page 261",
                        "observed_value": None,
                        "basis": "complete official issue inventory excludes the cited work",
                    }],
                },
                "bibliographic_suspicion": {
                    "suspicion_level": "elevated",
                    "conclusion": "complete_issue_absence_with_incomplete_identity_checks",
                    "providers": ["crossref", "openalex"],
                },
            },
        }

        result = build_human_report_projection(projection).as_dict()
        concern = next(
            item["bibliographic_concern"] for item in result["sources"]
            if item["reference"]["id"] == "r1"
        )

        self.assertEqual(concern["level"], "elevated_bibliographic_suspicion")
        self.assertEqual(
            concern["basis"],
            "complete_issue_absence_with_incomplete_identity_checks",
        )
        self.assertEqual(concern["refutation_kind"], "absent_from_complete_issue")
        self.assertEqual(concern["resolver"], "springer_complete_issue")
        self.assertEqual(
            concern["cited_coordinates"],
            "Journal of Tests, volume 23, issue 4, page 261",
        )
        self.assertEqual(result["overview"]["sources_suspected_fabricated"], 0)
        self.assertEqual(
            result["overview"]["sources_elevated_bibliographic_suspicion"], 1,
        )

    def test_assessment_is_red_for_a_contradiction_and_retracted_source(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = projection["parse_effective"]["citations"][:2]
        projection["verification_projection"][0].update({
            "semantic_outcome": "contradicts", "result_class": "negative",
        })
        projection["verification_projection"][1].update({
            "semantic_outcome": "supports", "result_class": "positive", "crediting": True,
        })
        projection["resolve_map"]["r2"]["retracted"] = True

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(self._findings(result), {
            "state": "red",
            "hard_findings": 2,
            "review_findings": 0,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": [
                "hard.claim.uncontested_contradiction",
                "hard.source.retracted",
            ],
        })

    def test_retracted_resolved_source_is_counted_and_changes_overall_assessment(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = projection["parse_effective"]["citations"][:2]
        for row in projection["verification_projection"][:2]:
            row.update({
                "semantic_outcome": "supports",
                "result_class": "positive",
                "crediting": True,
            })
        projection["resolve_map"]["r2"].update({"status": "resolved", "retracted": True})

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(result["overview"]["sources_retracted"], 1)
        self.assertEqual(self._findings(result), {
            "state": "yellow",
            "hard_findings": 1,
            "review_findings": 0,
            "minor_findings": 0,
            "technical_findings": 0,
            "reason_codes": ["hard.source.retracted"],
        })
        self.assertIn(
            "r2",
            [
                item["ref_id"]
                for item in result["attention"]
                if item["entity"] == "source"
            ],
        )

    def test_foreign_record_retraction_is_not_the_cited_source_retraction(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"] = projection["parse_effective"]["citations"][:2]
        for row in projection["verification_projection"][:2]:
            row.update({"semantic_outcome": "supports", "result_class": "positive",
                        "crediting": True})
        projection["resolve_map"]["r2"].update(
            {"status": "identifier_mismatch", "retracted": True}
        )

        result = build_human_report_projection(projection).as_dict()
        source = next(item for item in result["sources"] if item["reference"]["id"] == "r2")

        self.assertEqual(result["overview"]["sources_retracted"], 0)
        self.assertFalse(source["cited_work_retracted"])
        self.assertTrue(source["foreign_record_retracted"])
        codes = result["overview"]["assessment"]["reason_codes"]
        self.assertNotIn("hard.source.retracted", codes)
        self.assertIn("hard.source.identifier_mismatch", codes)
        self.assertIn("review.source.foreign_record_retracted", codes)
        self.assertIn("r2", [item["ref_id"] for item in result["attention"]
                             if item["entity"] == "source"])

    def test_recovered_identifier_error_retraction_is_the_cited_work(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["resolve_map"]["r2"].update({
            "status": "identifier_mismatch", "retracted": True,
            "reference_status_tag": "verified_with_identifier_error",
        })

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(result["overview"]["sources_retracted"], 1)
        self.assertNotIn(
            "review.source.foreign_record_retracted",
            result["overview"]["assessment"]["reason_codes"],
        )

    def _retraction_check_projection(self, outcome, *, doi="10.1000/x"):
        projection = self._run_projection()
        projection["parse_effective"]["citations"] = projection["parse_effective"]["citations"][:2]
        for row in projection["verification_projection"][:2]:
            row.update({"semantic_outcome": "supports", "result_class": "positive",
                        "crediting": True})
        if doi:
            projection["parse_effective"]["references"][0]["doi"] = doi
        projection["resolve_map"]["r2"].update({
            "status": "resolved", "retracted": False,
            "retraction_checks": [{
                "stage": "retraction_check", "outcome": outcome,
                "detail": {"checked_via": "none", "retracted": False}, "at": "stage_09",
            }],
        })
        projection["resolve_map"]["r1"].update({
            "status": "resolved", "retracted": False,
            "retraction_checks": [{
                "stage": "retraction_check", "outcome": "not_retracted",
                "detail": {"checked_via": "crossref", "retracted": False}, "at": "stage_09",
            }],
        })
        projection["parse_effective"]["references"][1]["doi"] = "10.1000/y"
        return projection

    def test_unchecked_retraction_gets_review_reason_and_count(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._retraction_check_projection("unknown")
        result = build_human_report_projection(projection).as_dict()
        sources = {item["reference"]["id"]: item for item in result["sources"]}

        self.assertEqual(result["overview"]["sources_retraction_unchecked"], 1)
        self.assertTrue(sources["r2"]["retraction_check_missing"])
        self.assertTrue(sources["r2"]["retraction_check_expected"])
        self.assertFalse(sources["r1"]["retraction_check_missing"])
        self.assertFalse(sources["r1"]["retraction_check_expected"])
        assessment = result["overview"]["assessment"]
        self.assertEqual(assessment["state"], "green")
        self.assertEqual(assessment["review_findings"], 1)
        self.assertEqual(assessment["reason_codes"], ["review.source.retraction_not_checked"])
        self.assertEqual(
            [item["ref_id"] for item in result["attention"] if item["entity"] == "source"],
            ["r2"],
        )

    def test_checked_retraction_adds_no_reason_or_count(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._retraction_check_projection("not_retracted")
        projection["resolve_map"]["r2"]["retraction_checks"][0]["outcome"] = "not_retracted"
        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(result["overview"]["sources_retraction_unchecked"], 0)
        self.assertEqual(result["overview"]["assessment"]["reason_codes"], [])
        self.assertEqual(result["attention"], [])

    def test_unchecked_retraction_without_doi_or_pmid_is_counted_but_not_a_reason(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._retraction_check_projection("unknown", doi=None)
        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(result["overview"]["sources_retraction_unchecked"], 1)
        self.assertNotIn(
            "review.source.retraction_not_checked",
            result["overview"]["assessment"]["reason_codes"],
        )

    def test_projection_rejects_citation_to_unknown_source(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["parse_effective"]["citations"][0]["ref_id"] = "missing"

        with self.assertRaisesRegex(ValueError, "unknown source"):
            build_human_report_projection(projection)

    def test_projection_preserves_and_validates_debug_execution_metadata(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["execution"] = {
            "debug_mode": True,
            "debug_labels": ["fork:frozen_fetch_verify"],
        }

        result = build_human_report_projection(projection).as_dict()

        self.assertEqual(result["execution"], projection["execution"])

        projection["execution"]["debug_mode"] = "true"
        with self.assertRaisesRegex(ValueError, "debug_mode must be boolean"):
            build_human_report_projection(projection)

        projection["execution"] = {"debug_mode": True, "debug_labels": [""]}
        with self.assertRaisesRegex(ValueError, "debug_labels must be nonempty text"):
            build_human_report_projection(projection)

    def test_projection_keeps_guarded_requests_and_pacing_events(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["verification_raw"].update({
            "logical_requests": [{
                "logical_request_id": "request-1", "claim_id": "c2", "ref_id": "r2",
                "scope": "abstract_only", "candidate_cycle": 1, "stage": "support_gate",
                "created_at": "2026-01-01T00:00:00Z",
            }],
            "jury1_rejections": [{
                "event_id": "rejection-1", "logical_request_id": "request-1",
                "created_at": "2026-01-01T00:00:02Z", "cause": "schema_invalid",
            }],
            "dispatch_attempts": [{
                "dispatch_attempt_id": "attempt-1", "logical_request_id": "request-1",
                "created_at": "2026-01-01T00:00:01Z", "provider_id": "provider-a",
                "model_id": "model-a",
            }],
            "dispatch_events": [{
                "event_id": "pacing-1", "logical_request_id": "request-1",
                "dispatch_attempt_id": None, "event_type": "pacing_wait",
                "created_at": "2026-01-01T00:00:00Z", "payload": {},
            }],
        })

        result = build_human_report_projection(projection).as_dict()
        pair = next(item for item in result["pairs"] if item["claim_id"] == "c2")

        self.assertEqual([row["logical_request_id"] for row in pair["logical_requests"]], ["request-1"])
        self.assertEqual([row["event_id"] for row in pair["jury1_rejections"]], ["rejection-1"])
        self.assertEqual([row["event_id"] for row in pair["dispatch_events"]], ["pacing-1"])
        self.assertEqual(pair["verdict_provenance"], {
            "proposal": None,
            "jury2_reviews": [],
            "finalizer": {
                "status": "exhausted",
                "terminal_outcome": None,
                "terminal_cause": None,
                "winner_call_id": None,
            },
        })

    def test_projection_exposes_guard_rejected_jury1_outcome_as_unaccepted(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["verification_raw"].update({
            "logical_requests": [{
                "logical_request_id": "request-guarded", "claim_id": "c2", "ref_id": "r2",
                "scope": "abstract_only", "candidate_cycle": 3,
                "stage": "explanation_evidence",
                "payload": {"determined_outcome": "supports"},
            }],
            "jury1_rejections": [{
                "event_id": "rejection-guarded", "logical_request_id": "request-guarded",
                "created_at": "2026-01-01T00:00:02Z",
                "cause": "grounding/decision_or_context_invalid",
                "state_cause": "grounding_invalid",
            }],
        })

        result = build_human_report_projection(projection).as_dict()
        pair = next(item for item in result["pairs"] if item["claim_id"] == "c2")

        self.assertEqual(pair["rejected_jury1_attempts"], [{
            "logical_request_id": "request-guarded",
            "candidate_cycle": 3,
            "stage": "explanation_evidence",
            "cause": "grounding/decision_or_context_invalid",
            "state_cause": "grounding_invalid",
        }])

    def test_projection_attributes_only_the_winning_proposal_and_jury2_review(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["verification_pair_states"][0].update({
            "terminal_outcome": "supports",
            "terminal_cause": "jury2_accepted",
            "winner_call_id": "candidate-b",
        })
        projection["verification_raw"].update({
            "candidates": [{
                "candidate_id": "candidate-b", "claim_id": "c1", "ref_id": "r1",
                "scope": "fulltext_complete",
                "origin_logical_request_id": "proposal-b", "candidate_cycle": 2,
                "outcome": "supports", "explanation": "The source supports the claim.",
                "outcome_fields": {"supported_part": "The central proposition."},
                "explanation_fields": {"unsupported_content": None, "narrative_reason": "A measured qualification.", "citation_role": "finding"},
                "evidence": ["Supporting passage."],
            }],
            "candidate_events": [{
                "event_id": "jury2-c-yes", "candidate_id": "candidate-b",
                "event_type": "jury2_yes", "created_at": "2026-01-01T00:00:05Z",
                "payload": {"logical_request_id": "jury2-c", "answer": True, "passages": [{"id": "p1", "fits_claim": True, "reason": "Fits.", "provider_confidence": None}]},
            }],
            "logical_requests": [
                {"logical_request_id": "gate-a", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "support_gate", "candidate_cycle": 1},
                {"logical_request_id": "proposal-b", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "explanation_evidence", "candidate_cycle": 2, "payload": {"cited_source_mode": "full_text"}},
                {"logical_request_id": "jury2-c", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "jury2", "candidate_id": "candidate-b", "candidate_cycle": 2},
            ],
            "dispatch_attempts": [
                {"dispatch_attempt_id": "attempt-a", "logical_request_id": "gate-a", "provider_id": "provider-a", "model_id": "model-a"},
                {"dispatch_attempt_id": "attempt-b", "logical_request_id": "proposal-b", "provider_id": "provider-b", "model_id": "model-b"},
                {"dispatch_attempt_id": "attempt-c", "logical_request_id": "jury2-c", "provider_id": "provider-c", "model_id": "model-c"},
            ],
            "dispatch_events": [
                {"event_id": "completed-a", "logical_request_id": "gate-a", "dispatch_attempt_id": "attempt-a", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
                {"event_id": "completed-b", "logical_request_id": "proposal-b", "dispatch_attempt_id": "attempt-b", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
                {"event_id": "completed-c", "logical_request_id": "jury2-c", "dispatch_attempt_id": "attempt-c", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
            ],
        })

        result = build_human_report_projection(projection).as_dict()
        pair = next(item for item in result["pairs"] if item["claim_id"] == "c1")

        self.assertEqual(pair["verdict_provenance"], {
            "proposal": {"logical_request_id": "proposal-b", "provider_id": "provider-b", "model_id": "model-b"},
            "jury2_reviews": [{"event_type": "jury2_yes", "logical_request_id": "jury2-c", "provider_id": "provider-c", "model_id": "model-c", "passages": [{"id": "p1", "fits_claim": True}]}],
            "finalizer": {
                "status": "accepted",
                "terminal_outcome": "supports",
                "terminal_cause": "jury2_accepted",
                "winner_call_id": "candidate-b",
            },
        })
        self.assertEqual(pair["decision"], {
            "candidate_cycle": 2,
            "outcome": "supports",
            "explanation": "The source supports the claim.",
            "supported_content": "The central proposition.",
            "unsupported_content": None,
            "incompatible_proposition": None,
            "narrative_reason": "A measured qualification.",
            "citation_role": "finding",
            "discrepancies": [],
            "diagnostics_status": None,
            "overclaim": False,
            "non_decidable_reason": None,
            "verification_basis": "full_text",
            "evidence": ["Supporting passage."],
        })
        self.assertNotIn("model-a", pair["verdict_provenance"].__repr__())

    def test_nonbinding_terminal_flags_each_non_fitting_jury2_passage_without_its_reason(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["verification_pair_states"][0].update({
            "terminal_outcome": "supports",
            "terminal_cause": "jury2_rejected_nonbinding",
            "winner_call_id": "candidate-b",
        })
        projection["verification_raw"].update({
            "candidates": [{
                "candidate_id": "candidate-b", "claim_id": "c1", "ref_id": "r1",
                "scope": "fulltext_complete",
                "origin_logical_request_id": "proposal-b", "candidate_cycle": 2,
                "outcome": "supports", "explanation": "The source supports the claim.",
                "outcome_fields": {"supported_part": "The central proposition."},
                "explanation_fields": {"unsupported_content": None, "narrative_reason": "A measured qualification.", "citation_role": "finding"},
                "evidence": ["Supporting passage."],
            }],
            "candidate_events": [{
                "event_id": "jury2-c-no", "candidate_id": "candidate-b",
                "event_type": "jury2_no", "created_at": "2026-01-01T00:00:05Z",
                "payload": {"logical_request_id": "jury2-c", "answer": False, "passages": [{"id": "p1", "fits_claim": True, "reason": "Fits.", "provider_confidence": None}, {"id": "p2", "fits_claim": False, "reason": "Unrelated.", "provider_confidence": None}]},
            }],
            "logical_requests": [
                {"logical_request_id": "gate-a", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "support_gate", "candidate_cycle": 1},
                {"logical_request_id": "proposal-b", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "explanation_evidence", "candidate_cycle": 2, "payload": {"cited_source_mode": "full_text"}},
                {"logical_request_id": "jury2-c", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "jury2", "candidate_id": "candidate-b", "candidate_cycle": 2},
            ],
            "dispatch_attempts": [
                {"dispatch_attempt_id": "attempt-a", "logical_request_id": "gate-a", "provider_id": "provider-a", "model_id": "model-a"},
                {"dispatch_attempt_id": "attempt-b", "logical_request_id": "proposal-b", "provider_id": "provider-b", "model_id": "model-b"},
                {"dispatch_attempt_id": "attempt-c", "logical_request_id": "jury2-c", "provider_id": "provider-c", "model_id": "model-c"},
            ],
            "dispatch_events": [
                {"event_id": "completed-a", "logical_request_id": "gate-a", "dispatch_attempt_id": "attempt-a", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
                {"event_id": "completed-b", "logical_request_id": "proposal-b", "dispatch_attempt_id": "attempt-b", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
                {"event_id": "completed-c", "logical_request_id": "jury2-c", "dispatch_attempt_id": "attempt-c", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
            ],
        })

        result = build_human_report_projection(projection).as_dict()
        pair = next(item for item in result["pairs"] if item["claim_id"] == "c1")

        review = pair["verdict_provenance"]["jury2_reviews"][0]
        self.assertEqual(review["event_type"], "jury2_no")
        self.assertEqual(
            review["passages"],
            [{"id": "p1", "fits_claim": True}, {"id": "p2", "fits_claim": False}],
        )
        self.assertNotIn("Unrelated.", repr(pair["verdict_provenance"]))


    def test_projection_links_rejected_jury2_cycle_to_its_jury1_verdict(self):
        from core.report.human.projection import build_human_report_projection

        projection = self._run_projection()
        projection["verification_pair_states"][0].update({
            "terminal_outcome": "supports",
            "terminal_cause": "jury2_accepted",
            "winner_call_id": "candidate-b",
        })
        projection["verification_raw"].update({
            "candidates": [
                {
                    "candidate_id": "candidate-a", "claim_id": "c1", "ref_id": "r1",
                    "scope": "fulltext_complete",
                    "origin_logical_request_id": "proposal-a", "candidate_cycle": 1,
                    "outcome": "partial", "explanation": "Only part was supported.",
                    "outcome_fields": {}, "evidence": ["First passage."],
                },
                {
                    "candidate_id": "candidate-b", "claim_id": "c1", "ref_id": "r1",
                    "scope": "fulltext_complete",
                    "origin_logical_request_id": "proposal-b", "candidate_cycle": 2,
                    "outcome": "supports", "explanation": "The source supports the claim.",
                    "outcome_fields": {}, "evidence": ["Second passage."],
                },
            ],
            "candidate_events": [
                {
                    "event_id": "jury2-a-no", "candidate_id": "candidate-a",
                    "event_type": "jury2_no", "created_at": "2026-01-01T00:00:03Z",
                    "payload": {
                        "logical_request_id": "jury2-a", "answer": False,
                        "passages": [
                            {"id": "p1", "fits_claim": True, "reason": "Fits.", "provider_confidence": None},
                            {
                                "id": "p2", "fits_claim": False,
                                "reason": "The selected passage did not establish the comparison.",
                                "provider_confidence": None,
                            },
                        ],
                    },
                },
                {
                    "event_id": "jury2-b-yes", "candidate_id": "candidate-b",
                    "event_type": "jury2_yes", "created_at": "2026-01-01T00:00:06Z",
                    "payload": {"logical_request_id": "jury2-b", "answer": True, "passages": [{"id": "p1", "fits_claim": True, "reason": "Fits.", "provider_confidence": None}]},
                },
            ],
            "logical_requests": [
                {"logical_request_id": "proposal-a", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "explanation_evidence", "candidate_cycle": 1},
                {"logical_request_id": "jury2-a", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "jury2", "candidate_id": "candidate-a", "candidate_cycle": 1},
                {"logical_request_id": "proposal-b", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "explanation_evidence", "candidate_cycle": 2},
                {"logical_request_id": "jury2-b", "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete", "stage": "jury2", "candidate_id": "candidate-b", "candidate_cycle": 2},
            ],
            "dispatch_attempts": [
                {"dispatch_attempt_id": "attempt-proposal-a", "logical_request_id": "proposal-a", "provider_id": "provider-a", "model_id": "jury1-a"},
                {"dispatch_attempt_id": "attempt-jury2-a", "logical_request_id": "jury2-a", "provider_id": "provider-b", "model_id": "jury2-a"},
                {"dispatch_attempt_id": "attempt-proposal-b", "logical_request_id": "proposal-b", "provider_id": "provider-c", "model_id": "jury1-b"},
                {"dispatch_attempt_id": "attempt-jury2-b", "logical_request_id": "jury2-b", "provider_id": "provider-d", "model_id": "jury2-b"},
            ],
            "dispatch_events": [
                {"event_id": "completed-proposal-a", "logical_request_id": "proposal-a", "dispatch_attempt_id": "attempt-proposal-a", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
                {"event_id": "completed-jury2-a", "logical_request_id": "jury2-a", "dispatch_attempt_id": "attempt-jury2-a", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
                {"event_id": "completed-proposal-b", "logical_request_id": "proposal-b", "dispatch_attempt_id": "attempt-proposal-b", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
                {"event_id": "completed-jury2-b", "logical_request_id": "jury2-b", "dispatch_attempt_id": "attempt-jury2-b", "event_type": "completed", "payload": {"technical_result": "answer_received"}},
            ],
        })

        result = build_human_report_projection(projection).as_dict()
        pair = next(item for item in result["pairs"] if item["claim_id"] == "c1")

        self.assertEqual(pair["rejected_jury2_attempts"], [{
            "candidate_id": "candidate-a",
            "candidate_cycle": 1,
            "jury1_outcome": "partial",
            "proposal": {
                "logical_request_id": "proposal-a",
                "provider_id": "provider-a",
                "model_id": "jury1-a",
            },
            "jury2_review": {
                "event_type": "jury2_no",
                "logical_request_id": "jury2-a",
                "provider_id": "provider-b",
                "model_id": "jury2-a",
                "reason": "p2: The selected passage did not establish the comparison.",
                "passages": [
                    {"id": "p1", "fits_claim": True, "reason": "Fits."},
                    {
                        "id": "p2", "fits_claim": False,
                        "reason": "The selected passage did not establish the comparison.",
                    },
                ],
            },
        }])

    def test_projection_loads_the_real_run_repository_shape(self):
        from core.report.human.projection import build_human_report_projection
        from core.report.io import load_run_projection
        from tests.test_run_report import TestVerifyRunGate

        with tempfile.TemporaryDirectory() as temporary:
            run = TestVerifyRunGate()._build_claim_evidence_run(temporary, [{
                "claim_id": "c1",
                "ref_id": "r1",
                "source_text": "The sky appears blue because of Rayleigh scattering.",
                "outcome": "supports",
                "pair_status": "accepted",
                "terminal_outcome": "supports",
                "terminal_cause": "jury2_accepted",
                "terminal_resolution": "jury2_accepted",
                "terminal_assurance": "passed",
                "evidence": ["blue because of Rayleigh scattering"],
                "grounded": [{
                    "span_id": "span-1",
                    "text": "blue because of Rayleigh scattering",
                }],
            }])

            loaded = load_run_projection(run)
            result = build_human_report_projection(loaded).as_dict()

        self.assertEqual(result["overview"]["pairs_total"], 1)
        self.assertIn("manuscript_text", loaded)
        self.assertIn("verify_policy", loaded)
        self.assertEqual(result["pairs"][0]["verification"]["semantic_outcome"], "supports")
        self.assertEqual(result["pairs"][0]["candidates"][0]["candidate_id"], "candidate-1")
        self.assertEqual(result["pairs"][0]["logical_requests"][0]["stage"], "explanation_evidence")
        self.assertEqual(result["pairs"][0]["dispatch_attempts"][0]["model_id"], "model-a")
        self.assertEqual(result["models"]["totals"]["attempts"], 1)

    def test_real_repository_remediation_projection_and_render_are_redacted(self):
        from core.infra.db import RunRepository
        from core.report.human.projection import build_human_report_projection
        from core.report.human.render import render_human_report
        from core.report.io import load_run_projection

        with tempfile.TemporaryDirectory() as temporary:
            run_dir = os.path.join(temporary, "child")
            repo = RunRepository.create(
                run_dir, run_id="child", input_path="/private/child-manuscript.pdf",
                input_sha256="a" * 64, accuracy="standard", style="vancouver",
                model_id=None, http_profile="plain", challenge_mode="off",
                fixture_fingerprint="fixture", parent_run_id="parent-run",
                run_origin="remediated_from_completed",
            )
            repo.replace_parse_payload(
                manuscript_text="Claim [1]. Orphan [99].",
                claims=[{"id": "c1", "sentence": "Claim [1].", "marker_raw": "[1]"}],
                references=[{"id": "r1", "ref_number": 1, "raw_entry": "Reference one."}],
                citations=[
                    {"claim_id": "c1", "ref_id": "r1", "ref_number": 1},
                    {"claim_id": "c1", "ref_id": None, "ref_number": 99, "marker_raw": "[99]"},
                ],
            )
            repo.create_manual_parse_review(
                task_id="identity-review", review_kind="reference_identity_review",
                target_id="r1", instructions="Correct identity.",
            )
            target_sha = repo.get_task("identity-review").task_payload["target_sha256"]
            repo.submit_task_answer(
                task_id="identity-review", actor_type="user", answer_id="answer-1",
                raw_payload={
                    "action": "correct_identity", "target_sha256": target_sha,
                    "reason": "SENTINEL_ANSWER /private/answer.txt", "title": "Canonical title",
                    "doi": "10.1234/example",
                },
            )
            repo.append_task_answer_provenance({
                "answer_id": "answer-1", "producer_class": "operator",
                "producer_identity": "local-unattested", "authenticated_uid": 0,
                "ingress_kind": "controlled_metadata", "admitted_at": "2026-01-01T00:00:00Z",
                "file_count": 0, "authority_id": "local-unattested",
            }, [])
            repo.apply_manual_parse_review("identity-review")
            repo.update_run_phase("done")
            repo.update_run_status("completed")
            repo.write_completed_remediation_provenance({
                "parent_run_id": "parent-run", "parent_input_sha256": "b" * 64,
                "parent_report_sha256": "c" * 64, "parent_journal_sha256": "d" * 64,
                "source_inventory_sha256": "e" * 64, "created_at": "2026-01-01T00:00:00Z",
            })
            repo.close()

            loaded = load_run_projection(run_dir)
            projected = build_human_report_projection(loaded).as_dict()
            rendered = render_human_report(build_human_report_projection(loaded))
            remediation = projected["remediation"]
            intervention = remediation["interventions"][0]
            lineage = remediation["child_run"]
            body = rendered.body

        self.assertEqual(intervention["kind"], "manual_parse_override")
        self.assertEqual(intervention["effect"], "override")
        self.assertEqual(intervention["action"], "correct_identity")
        self.assertEqual(intervention["admission_classification"], "local_operator_unattested")
        self.assertEqual(lineage["run_origin"], "remediated_from_completed")
        self.assertEqual(lineage["parent_run_id"], "parent-run")
        self.assertEqual(lineage["provenance"]["parent_input_sha256"], "b" * 64)
        self.assertEqual(lineage["provenance"]["parent_report_sha256"], "c" * 64)
        self.assertEqual(lineage["provenance"]["parent_journal_sha256"], "d" * 64)
        self.assertEqual(lineage["provenance"]["source_inventory_sha256"], "e" * 64)
        overview = projected["overview"]
        self.assertIn("review.claim.orphan_citation", overview["assessment"]["reason_codes"])
        orphan = next(item for item in remediation["guidance"] if item["code"] == "review.claim.orphan_citation")
        self.assertTrue(orphan["preserve_automatic_finding"])
        serialized = json.dumps(projected, sort_keys=True)
        for sentinel in ("SENTINEL_ANSWER", "/private/answer.txt"):
            self.assertNotIn(sentinel, serialized)
            self.assertNotIn(sentinel, body)
        self.assertNotIn("/private/child-manuscript.pdf", serialized)
        self.assertNotIn("/private/child-manuscript.pdf", body)
        self.assertNotIn("local-unattested", serialized)
        self.assertNotIn("local-unattested", body)
        self.assertIn("local_operator_unattested", serialized)

    def test_projection_omits_all_local_path_values_without_mutating_run_data(self):
        from core.report.human import render_human_report
        from core.report.human.privacy import sanitize_local_paths
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        manuscript = source["parse_effective"]["manuscript"]
        manuscript["input_path"] = "/private/input.pdf"
        source["manifest"]["entries"][0]["stored_as"] = "sources/r1.txt"
        source["manifest"]["entries"][1]["source_ref"] = r"C:\private\source.txt"
        source["unreadable"] = {"entries": [{"kept_as": r"\\host\share\raw.pdf"}]}
        source["resolve_map"]["r1"]["diagnostic"] = "resolver saw `/private/resolve.json`"
        source["resolve_map"]["r1"]["evidence_profile"] = {
            "resolver_coverage": {"observations": [
                {"query_contract": "GET /journals/{issn}"},
                {"query_contract": "GET /private/resolver-state"},
            ]},
        }
        source["fetch_attempts_by_ref"]["r1"][0]["debug"] = "file:///private/fetch.txt"
        source["verify_runtime"]["debug"] = "C:/private/config.json"
        source["verify_runtime"]["mixed"] = (
            "https://example.test/public /private/secret.txt"
        )
        source["execution"]["debug_labels"] = ["debug /private/label.txt"]
        source["manual_parse_adjudication"] = [{
            "subject_type": "reference", "subject_id": "r1", "status": "applied",
            "original_title": "/private/manual.txt",
        }]
        source["legacy"] = {"diagnostic": "legacy /private/record.json"}

        projected = build_human_report_projection(source).as_dict()
        serialized = json.dumps(projected, sort_keys=True)
        body = render_human_report(
            build_human_report_projection(source)
        ).body

        for path in (
            "/private/input.pdf", r"C:\private\source.txt", r"\\host\share\raw.pdf",
            "/private/resolve.json", "file:///private/fetch.txt", "C:/private/config.json",
            "/private/label.txt", "/private/manual.txt", "/private/record.json",
            "/private/secret.txt",
        ):
            self.assertNotIn(path, serialized)
            self.assertNotIn(path, body)
        self.assertNotIn("input_path", projected["manuscript"])
        self.assertIn("sources/r1.txt", serialized)
        self.assertIn("Crossref journal lookup by ISSN", serialized)
        self.assertNotIn("GET /journals/{issn}", serialized)
        self.assertNotIn("GET /private/resolver-state", serialized)
        self.assertEqual(sanitize_local_paths(projected), projected)
        self.assertEqual(manuscript["input_path"], "/private/input.pdf")
        self.assertEqual(source["resolve_map"]["r1"]["diagnostic"], "resolver saw `/private/resolve.json`")

    def test_projection_keeps_manuscript_sentences_with_slash_prose(self):
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        sentence = "Dosing was 5 mg /kg and the signal /noise ratio was stable and/or improved [1]."
        source["parse_effective"]["claims"][1]["sentence"] = sentence
        projected = build_human_report_projection(source).as_dict()
        claim = next(item for item in projected["claims"] if item["claim"]["id"] == "c1")
        self.assertEqual(claim["claim"]["sentence"], sentence)
        self.assertNotIn("[local path omitted]", claim["focus_text"])

    def test_projection_omits_backticked_posix_paths_without_redacting_safe_text(self):
        from core.report.human.privacy import sanitize_local_paths

        self.assertEqual(
            sanitize_local_paths("Missing file `/private/input.pdf`"),
            "Missing file `[local path omitted]`",
        )
        for value in (
            "https://example.test/public/path",
            "sources/r1.txt",
            "privacy and/or trade",
        ):
            with self.subTest(value=value):
                self.assertEqual(sanitize_local_paths(value), value)

    def test_projection_preserves_public_urls_relative_paths_hashes_and_commands(self):
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        safe_values = {
            "url": "https://example.test/a/path?source=public",
            "url_in_text": "See https://example.test/a/path and continue",
            "relative": "sources/r1.txt",
            "hash": "a" * 64,
            "doi": "10.1000/example",
            "command": "python run.py --run {RUN_DIR}",
            "text": "and/or <section>public</section>",
            "profile": "profile: standard",
        }
        source["verify_runtime"] = safe_values

        projected = build_human_report_projection(source).as_dict()

        self.assertEqual(projected["configuration"]["verify_runtime"], safe_values)

    def test_projection_rejects_local_path_object_keys(self):
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        source["verify_runtime"] = {"/private/key": "value"}

        with self.assertRaisesRegex(ValueError, "local path object key"):
            build_human_report_projection(source)

    def test_projection_validates_credential_metrics_fail_closed(self):
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        source["credential_metrics"] = {
            "recorded": False,
            "rows": [],
            "totals": {
                **{field: 0 for field in _CREDENTIAL_COUNT_FIELDS},
                "keys_present_at_start": 0,
                "keys_used": 0,
            },
            "secret": "sentinel",
        }
        with self.assertRaisesRegex(ValueError, "invalid credential metrics"):
            build_human_report_projection(source)

        metrics = _credential_metrics()
        metrics["rows"][0]["env_name"] = "actual-secret-sentinel"
        source["credential_metrics"] = metrics
        with self.assertRaisesRegex(ValueError, "invalid credential metric row"):
            build_human_report_projection(source)

    def test_projection_aggregates_and_validates_credentials(self):
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        source["credential_metrics"] = _credential_metrics(core_counts={
            "calls": 3,
            "successful_http_responses": 1,
            "http_429": 1,
            "network_errors": 1,
        })
        credentials = build_human_report_projection(source).as_dict()[
            "configuration"
        ]["credentials"]
        self.assertEqual(credentials["totals"]["calls"], 3)
        core = _core_row(credentials)
        self.assertEqual(core["env_name"], "CORE_API_KEY")
        self.assertEqual(
            core["by_channel"]["resolve"]["http_429"],
            1,
        )

        _core_row(source["credential_metrics"])["calls"] = 2
        with self.assertRaisesRegex(ValueError, "invalid credential metric row"):
            build_human_report_projection(source)

    def test_projection_rejects_inconsistent_credential_channel_metrics(self):
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        source["credential_metrics"] = _credential_metrics(core_counts={
            "calls": 1,
            "successful_http_responses": 1,
        })
        core = _core_row(source["credential_metrics"])
        core["by_channel"]["fetch"] = {
            **core["by_channel"]["fetch"],
            "calls": 1,
            "successful_http_responses": 1,
        }

        with self.assertRaisesRegex(
            ValueError, "credential channel metrics do not match row"
        ):
            build_human_report_projection(source)

    def test_projection_requires_the_derived_credential_warning(self):
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        source["credential_metrics"] = _credential_metrics(core_counts={
            "calls": 2,
            "http_401": 1,
            "http_403": 1,
        })
        credentials = build_human_report_projection(source).as_dict()[
            "configuration"
        ]["credentials"]
        self.assertEqual(
            _core_row(credentials)["warning_code"],
            "credential_rejected_or_not_entitled",
        )

        _core_row(source["credential_metrics"])["warning_code"] = None
        with self.assertRaisesRegex(ValueError, "invalid credential metric row"):
            build_human_report_projection(source)

    def test_projection_distinguishes_initial_presence_from_later_use(self):
        from core.report.human.projection import build_human_report_projection

        source = self._run_projection()
        metrics = _credential_metrics(core_counts={
            "calls": 1,
            "successful_http_responses": 1,
        })
        _core_row(metrics)["present_at_start"] = False
        metrics["totals"]["keys_present_at_start"] = 0
        source["credential_metrics"] = metrics

        credentials = build_human_report_projection(source).as_dict()[
            "configuration"
        ]["credentials"]
        self.assertFalse(_core_row(credentials)["present_at_start"])
        self.assertTrue(_core_row(credentials)["used"])


def test_decision_carries_the_overclaim_name_only_when_recorded():
    from core.report.human.projection_verdicts import _candidate_decision

    state = {"winner_call_id": "w", "claim_id": "c1", "ref_id": "r1", "scope": ""}
    for explained, expected in (({"overclaim": True}, True), ({}, False), (None, False)):
        candidate = {"claim_id": "c1", "ref_id": "r1", "scope": "", "outcome": "partial",
                     "explanation_fields": explained}
        decision = _candidate_decision(state, {"w": candidate}, requests_by_id={})
        assert (decision["outcome"], decision["overclaim"]) == ("partial", expected)
