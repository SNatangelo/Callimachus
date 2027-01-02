#!/usr/bin/env python3
# tests/test_claim_rollup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic claim rollup under the graded outcome taxonomy.

off_topic (extraneous) is a hard fail only when EVERY source is off-topic; a 'related'
(on-topic but unsupportive) source is a soft warning, never a fabrication-grade fail.
"""
from tests._bootstrap import *  # noqa: F401,F403

from core.report import claim_badge
from core.report.rollup import (
    terminal_attempt_causes_by_pair,
    terminal_failure_dimension,
    terminal_health_dimensions,
    terminal_pair_counts,
)


def _verdict(outcome, passage_verified=True):
    return {"outcome": outcome, "scope": "fulltext_complete", "reliability": "high",
            "passage_verified": passage_verified}


def _resolve(rids):
    return {rid: {"status": "resolved", "retracted": False, "fulltext_exists": True}
            for rid in rids}


class TestTerminalFailureDimensions(unittest.TestCase):
    def test_generic_technical_terminal_inherits_unanimous_attempt_cause(self):
        self.assertEqual(
            terminal_failure_dimension(
                "jury1_technical", ("protocol_invalid", "protocol_invalid")
            ),
            "mechanical",
        )
        self.assertEqual(
            terminal_failure_dimension("jury2_technical", ("timeout", "transport")),
            "infrastructure",
        )

    def test_context_window_exceeded_is_infrastructure(self):
        self.assertEqual(
            terminal_failure_dimension(
                "jury1_technical",
                ("context_window_exceeded", "context_window_exceeded"),
            ),
            "infrastructure",
        )
        self.assertEqual(
            terminal_failure_dimension(
                "jury2_technical", ("context_window_exceeded", "timeout")
            ),
            "infrastructure",
        )

    def test_mixed_or_unknown_attempt_causes_remain_unclassified(self):
        self.assertEqual(
            terminal_failure_dimension(
                "jury1_technical", ("protocol_invalid", "timeout")
            ),
            "unclassified",
        )
        self.assertEqual(
            terminal_failure_dimension(
                "jury1_technical", ("protocol_invalid", "future_failure")
            ),
            "unclassified",
        )

    def test_majority_fallback_is_semantic_uncertainty(self):
        pair = ("c1", "r1")
        health = terminal_health_dimensions(
            {
                "accepted": set(),
                "uncertain": {pair},
                "exhausted": set(),
                "unaccounted": set(),
            },
            {pair: "majority_fallback"},
            {pair},
        )
        self.assertEqual(health["semantic_pairs"], {pair})
        self.assertEqual(health["unclassified_pairs"], set())

    def test_dispatch_failure_projection_is_pair_scoped_and_ignores_successes(self):
        raw = {
            "logical_requests": [
                {"logical_request_id": "q1", "claim_id": "c1", "ref_id": "r1"},
                {"logical_request_id": "q2", "claim_id": "c1", "ref_id": "r1"},
                {"logical_request_id": "q3", "claim_id": "c2", "ref_id": "r2"},
                {"logical_request_id": "q4", "claim_id": "c2", "ref_id": "r2"},
            ],
            "dispatch_events": [
                {
                    "logical_request_id": "q1",
                    "dispatch_attempt_id": "a1",
                    "event_type": "failed",
                    "payload": {"technical_result": "protocol_invalid"},
                },
                {
                    "logical_request_id": "q2",
                    "dispatch_attempt_id": "a2",
                    "event_type": "failed",
                    "payload": {"technical_result": "protocol_invalid"},
                },
                {
                    "logical_request_id": "q3",
                    "dispatch_attempt_id": "a3",
                    "event_type": "completed",
                    "payload": {"technical_result": "answer_received"},
                },
                {
                    "logical_request_id": "q4",
                    "dispatch_attempt_id": "a4",
                    "event_type": "failed",
                    "payload": {"technical_result": "protocol_invalid"},
                },
                {
                    "logical_request_id": "q4",
                    "dispatch_attempt_id": "a5",
                    "event_type": "completed",
                    "payload": {"technical_result": "answer_received"},
                },
            ],
        }
        self.assertEqual(
            terminal_attempt_causes_by_pair(raw),
            {("c1", "r1"): ("protocol_invalid", "protocol_invalid")},
        )

    def test_terminal_health_threads_attempt_causes_without_changing_denominator(self):
        pair = ("c1", "r1")
        health = terminal_health_dimensions(
            {
                "accepted": set(),
                "uncertain": set(),
                "exhausted": {pair},
                "unaccounted": set(),
            },
            {pair: "jury1_technical"},
            {pair},
            {pair: ("protocol_invalid", "protocol_invalid")},
        )
        self.assertEqual(health["eligible_pairs"], {pair})
        self.assertEqual(health["mechanical_pairs"], {pair})
        self.assertEqual(health["unclassified_pairs"], set())

    def test_known_guards_have_a_distinct_fail_closed_dimension(self):
        self.assertEqual(
            terminal_failure_dimension("bibliographic_identity_not_corroborated"),
            "deterministic_guard",
        )
        self.assertEqual(
            terminal_failure_dimension("structural_claim_contamination"),
            "deterministic_guard",
        )
        for cause in (
            "source_integrity_unavailable",
            "source_identity_target_unavailable",
            "source_identity_check_unavailable",
        ):
            with self.subTest(cause=cause):
                self.assertEqual(
                    terminal_failure_dimension(cause),
                    "deterministic_guard",
                )
        self.assertEqual(
            terminal_failure_dimension("unknown_future_terminal_cause"),
            "unclassified",
        )


class TestClaimRollupTaxonomy(unittest.TestCase):
    def test_latest_terminal_causes_prefers_deterministic_tied_state(self):
        from core.report.rollup import latest_terminal_causes

        rows = [
            {"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
             "status": "uncertain", "terminal_at": "2026-01-01T00:00:00Z",
             "terminal_cause": "citation_attribution_contested"},
            {"claim_id": "c1", "ref_id": "r1", "scope": "web_secondhand",
             "status": "uncertain", "terminal_at": "2026-01-01T00:00:00Z",
             "terminal_cause": "contested_negative"},
        ]
        expected = {("c1", "r1"): "citation_attribution_contested"}
        self.assertEqual(latest_terminal_causes(rows), expected)
        self.assertEqual(latest_terminal_causes(list(reversed(rows))), expected)

    def test_latest_terminal_states_is_order_independent_for_tied_timestamps(self):
        from core.report.rollup import latest_terminal_states, terminal_pair_counts

        pair = ("c1", "r1")
        rows = [
            {"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
             "status": "exhausted", "terminal_at": "2026-01-01"},
            {"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
             "status": "uncertain", "terminal_cause": "contested_negative",
             "terminal_at": "2026-01-01"},
        ]
        for states in (rows, list(reversed(rows))):
            latest = latest_terminal_states(states)
            self.assertEqual(latest[pair]["terminal_cause"], "contested_negative")
            result = terminal_pair_counts(
                {pair},
                states,
                {pair: latest[pair]["terminal_cause"]},
                usable_text_refs={"r1"},
            )
            self.assertEqual(result["uncertain"], {pair})
            self.assertEqual(result["contested_negative"], {pair})

    def test_latest_terminal_states_tied_same_scope_uses_stable_terminal_fields(self):
        from core.report.rollup import latest_terminal_states

        pair = ("c1", "r1")
        rows = [
            {"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
             "status": "accepted", "terminal_outcome": "supports",
             "terminal_cause": "jury2_accepted", "winner_call_id": "winner-a",
             "terminal_at": "2026-01-01"},
            {"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
             "status": "uncertain", "terminal_outcome": "contradicts",
             "terminal_cause": "jury2_rejected_nonbinding", "winner_call_id": "winner-b",
             "terminal_at": "2026-01-01"},
        ]
        selected = [latest_terminal_states(states)[pair] for states in (rows, list(reversed(rows)))]
        self.assertEqual(selected[0], selected[1])
        self.assertEqual(selected[0]["status"], "uncertain")

    def test_terminal_pair_counts_use_lifecycle_statuses(self):
        all_pairs = {
            ("c1", "r1"), ("c2", "r2"), ("c3", "r3"),
            ("c4", "r4"), ("c5", "r5"),
        }
        states = [
            {"claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
             "status": "accepted", "terminal_at": "2026-01-01"},
            {"claim_id": "c2", "ref_id": "r2", "scope": "fulltext_complete",
             "status": "uncertain", "terminal_cause": "contested_negative",
             "terminal_at": "2026-01-02"},
            {"claim_id": "c3", "ref_id": "r3", "scope": "fulltext_complete",
             "status": "uncertain", "terminal_cause": "citation_attribution_contested",
             "terminal_at": "2026-01-03"},
            {"claim_id": "c4", "ref_id": "r4", "scope": "fulltext_complete",
             "status": "exhausted", "terminal_cause": "jury_exhausted",
             "terminal_at": "2026-01-04"},
        ]
        result = terminal_pair_counts(
            all_pairs, states, {
                ("c2", "r2"): "contested_negative",
                ("c3", "r3"): "citation_attribution_contested",
                ("c4", "r4"): "jury_exhausted",
            },
            usable_text_refs={"r1", "r2", "r3", "r4"},
        )
        self.assertEqual(result["accepted"], {("c1", "r1")})
        self.assertEqual(result["uncertain"], {("c2", "r2"), ("c3", "r3")})
        self.assertEqual(result["uncertain_by_cause"], {
            "citation_attribution_contested": 1, "contested_negative": 1,
        })
        self.assertEqual(result["contested_negative"], {("c2", "r2")})
        self.assertEqual(result["exhausted"], {("c4", "r4")})
        self.assertEqual(result["no_usable_text"], {("c5", "r5")})
        self.assertFalse(result["unaccounted"])

    def test_usable_text_without_terminal_is_unaccounted(self):
        result = terminal_pair_counts(
            {("c1", "r1"), ("c2", "r2")},
            (), {}, usable_text_refs={"r1", "r2"})
        self.assertEqual(result["unaccounted"], {("c1", "r1"), ("c2", "r2")})
        self.assertEqual(result["no_usable_text"], set())

    def test_uncertain_terminal_is_not_accepted(self):
        result = terminal_pair_counts(
            {("c1", "r1")},
            [{
                "claim_id": "c1",
                "ref_id": "r1",
                "scope": "fulltext_complete",
                "status": "uncertain",
                "terminal_cause": "contested_negative",
                "terminal_at": "2026-01-05",
            }],
            {("c1", "r1"): "contested_negative"},
            usable_text_refs={"r1"},
        )
        self.assertFalse(result["accepted"])
        self.assertEqual(result["uncertain"], {("c1", "r1")})

    def _badge(self, pairs):
        claim = {"id": "c1"}
        cites = [{"ref_id": rid} for rid, _ in pairs]
        acc = {("c1", rid): _verdict(o) for rid, o in pairs}
        rids = [rid for rid, _ in pairs]
        return claim_badge(claim, cites, acc, _resolve(rids),
                           {rid: {} for rid in rids},
                           {("c1", rid) for rid in rids}, frozenset())

    def test_all_off_topic_is_hard_fail(self):
        status, why = self._badge([("r1", "off_topic"), ("r2", "off_topic")])
        self.assertEqual(status, "fail")
        self.assertIn("off-topic", why)

    def test_related_only_is_warn_not_fail(self):
        status, why = self._badge([("r1", "related")])
        self.assertEqual(status, "warn")
        self.assertIn("on-topic", why)

    def test_related_plus_off_topic_is_warn(self):
        status, _why = self._badge([("r1", "related"), ("r2", "off_topic")])
        self.assertEqual(status, "warn")

    def test_supports_is_ok(self):
        status, _why = self._badge([("r1", "supports")])
        self.assertEqual(status, "ok")

    def test_non_decidable_with_support_is_warn_not_unstable(self):
        status, why = self._badge([("r1", "supports"), ("r2", "non_decidable")])
        self.assertEqual(status, "warn")
        self.assertIn("non_decidable", why)

    def test_non_decidable_only_is_unstable(self):
        status, why = self._badge([("r1", "non_decidable")])
        self.assertEqual(status, "unstable")
        self.assertIn("non_decidable", why)

    def test_a_support_accepted_despite_a_refusal_is_green_with_its_note(self):
        note = "outcome accepted although Jury2 refused its passages"

        def badge(*rows):
            verdicts = {("c1", rid): {**_verdict(outcome), "scope": "claim_evidence", "assurance": assurance}
                        for rid, outcome, assurance in rows}
            refs = [row[0] for row in rows]
            return claim_badge({"id": "c1"}, [{"ref_id": rid} for rid in refs], verdicts,
                               _resolve(refs), {rid: {} for rid in refs}, set(verdicts))

        refused, passed = ("r1", "supports", "contested"), ("r2", "supports", "jury2_passed")
        self.assertEqual(badge(passed), ("ok", "supported"))
        self.assertEqual(badge(refused), ("ok", f"supported; {note}"))
        self.assertEqual(badge(refused, passed), ("ok", f"supported; {note}"))
        self.assertEqual(badge(("r1", "partial", "contested")), ("warn", f"partial support; {note}"))
        # The refused support does not hide what another source says.
        self.assertEqual(badge(refused, ("r2", "contradicts", "jury2_passed"))[0], "fail")
        self.assertEqual(badge(refused, ("r2", "supports", "pertinence_unchecked"))[0], "warn")

    def test_a_verdict_set_aside_as_inconclusive_is_not_also_called_accepted(self):
        resolved = {"r1": {**_resolve(["r1"])["r1"], "fulltext_exists": True}}
        for assurance, note in (
            ("contested", ""),
            ("pertinence_unchecked", "pertinence not checked (Jury2 technical failure); "),
        ):
            verdict = {**_verdict("partial"), "scope": "abstract_only", "assurance": assurance}
            self.assertEqual(
                claim_badge({"id": "c1"}, [{"ref_id": "r1"}], {("c1", "r1"): verdict},
                            resolved, {"r1": {}}, {("c1", "r1")}),
                ("warn", f"{note}inconclusive: only the abstract was read "
                         "(the full text was not retrieved)"))

    def test_contested_contradiction_is_not_a_hard_fail(self):
        verdict = _verdict("contradicts")
        verdict.update({"scope": "claim_evidence", "assurance": "contested"})
        status, why = claim_badge(
            {"id": "c1"},
            [{"ref_id": "r1"}],
            {("c1", "r1"): verdict},
            _resolve(["r1"]),
            {"r1": {}},
            {("c1", "r1")},
        )
        self.assertEqual(status, "warn")
        self.assertIn("may contradict", why)
        self.assertIn("contested by Jury2", why)

    def test_a_verdict_kept_without_its_check_stays_a_warning_that_says_why(self):
        for assurance, note in (
            ("pertinence_unchecked", "pertinence not checked (Jury2 technical failure)"),
            ("pertinence_uncertain", "pertinence uncertain (Jury2 not sure enough)"),
        ):
            with self.subTest(assurance=assurance):
                self._warns_and_says_why(assurance, note)

    def _warns_and_says_why(self, kept, note):
        def badge(*rows):
            verdicts = {
                ("c1", rid): {**_verdict(outcome), "scope": "claim_evidence",
                              "assurance": assurance}
                for rid, outcome, assurance in rows
            }
            refs = [rid for rid, _outcome, _assurance in rows]
            return claim_badge(
                {"id": "c1"}, [{"ref_id": rid} for rid in refs], verdicts,
                _resolve(refs), {rid: {} for rid in refs}, set(verdicts),
            )

        passed = ("r2", "supports", "jury2_passed")
        self.assertEqual(badge(passed)[0], "ok")
        for outcome in ("supports", "partial"):
            for others in ((), (passed,)):
                status, why = badge(("r1", outcome, kept), *others)
                self.assertEqual(status, "warn")
                self.assertIn(note, why)
                self.assertNotIn("contested", why)
        self.assertEqual(
            badge(("r1", "contradicts", kept)),
            ("warn", f"a source may contradict the claim; {note}"),
        )
        # The contested wording is what it was, alone or beside such a pair.
        contested = ("r2", "contradicts", "contested")
        self.assertEqual(badge(contested), (
            "warn", "a source may contradict the claim; semantic outcome contested by Jury2"))
        self.assertEqual(badge(("r1", "supports", kept), contested), (
            "warn", "a source may contradict the claim; semantic outcome contested by Jury2; "
            + note))
        # A contradiction Jury2 did check is still a failure.
        self.assertEqual(badge(
            ("r1", "contradicts", kept),
            ("r2", "contradicts", "jury2_passed"))[0], "fail")

    def test_crediting_result_with_unverified_identity_is_not_missing_text(self):
        claim = {"id": "c1"}
        cites = [{"ref_id": "r1"}]
        acc = {("c1", "r1"): _verdict("supports")}
        resolve = {"r1": {"status": "unverified", "retracted": False,
                           "fulltext_exists": True}}
        status, why = claim_badge(
            claim, cites, acc, resolve, {"r1": {}}, {("c1", "r1")}, frozenset()
        )
        self.assertEqual(status, "warn")
        self.assertIn("bibliographic identity", why)
        self.assertNotIn("support NOT ASSESSABLE (source text unavailable)", why)

    def test_contradicts_still_hard_fails(self):
        status, why = self._badge([("r1", "supports"), ("r2", "contradicts")])
        self.assertEqual(status, "fail")
        self.assertIn("contradict", why)

    def test_uncertain_terminal_causes_stay_distinct_in_claim_badge(self):
        causes = [
            "citation_attribution_contested",
            "citation_no_proposition",
            "soft_outcome_disagreement",
            "cross_judge_outcome_conflict",
            "contested_negative",
            "verdict_on_unevaluable_focus",
            "identity_corroborated_off_topic",
            "future_terminal_cause",
        ]
        for cause in causes:
            status, why = claim_badge(
                {"id": "c1"}, [{"ref_id": "r1"}], {}, _resolve(["r1"]),
                {"r1": {}}, {("c1", "r1")}, frozenset(), frozenset(),
                frozenset(), {("c1", "r1"): cause},
            )
            self.assertEqual(status, "unstable", cause)
            self.assertIn(cause, why)
            self.assertNotIn("retries exhausted", why)
            self.assertNotIn("Judge2", why)


class TestReportRulesTriage(unittest.TestCase):
    """Triage regressions from the 2026-12-15 report-rules review."""

    def test_every_hard_reason_is_listed(self):
        claim = {"id": "c1"}
        cites = [{"ref_id": "r1"}, {"ref_id": "r2"}]
        resolve = {
            "r1": {"status": "not_found", "retracted": False},
            "r2": {"status": "resolved", "retracted": True},
        }
        status, why = claim_badge(
            claim, cites, {}, resolve, {"r1": {}, "r2": {}}, set(), frozenset(),
        )
        self.assertEqual(status, "fail")
        self.assertIn("source unresolved (possible fabrication)", why)
        self.assertIn("RETRACTED source", why)

    def test_retraction_is_attributed_by_whose_record_carries_it(self):
        from core.report.rollup import cited_work_retracted, foreign_record_retracted

        foreign = {"status": "identifier_mismatch", "retracted": True}
        recovered = {"status": "identifier_mismatch", "retracted": True,
                     "reference_status_tag": "verified_with_identifier_error"}
        not_found = {"status": "not_found", "retracted": True}
        self.assertTrue(foreign_record_retracted(foreign))
        self.assertFalse(cited_work_retracted(foreign))
        self.assertTrue(cited_work_retracted(recovered))
        self.assertFalse(foreign_record_retracted(recovered))
        self.assertTrue(cited_work_retracted(not_found))
        claim = {"id": "c1"}
        _status, why = claim_badge(
            claim, [{"ref_id": "r1"}], {}, {"r1": recovered}, {"r1": {}}, set(), frozenset(),
        )
        self.assertIn("RETRACTED source", why)
        _status, why = claim_badge(
            claim, [{"ref_id": "r1"}], {}, {"r1": foreign}, {"r1": {}}, set(), frozenset(),
        )
        self.assertNotIn("RETRACTED", why)

    def test_source_without_text_reads_not_assessable(self):
        claim = {"id": "c1"}
        resolve = {"r1": {"status": "resolved", "retracted": False}}
        status, why = claim_badge(
            claim, [{"ref_id": "r1"}], {}, resolve, {"r1": {}}, set(), frozenset(),
        )
        self.assertEqual(status, "warn")
        self.assertIn("NOT ASSESSABLE", why)
        self.assertIn("source text unavailable", why)


class TestApprovedVerdictDecisions(unittest.TestCase):
    """User-approved verdict semantics D2, D3, D4, D7, D9 (2026-12-15)."""

    def _one(self, outcome, **extra):
        return {"outcome": outcome, "scope": "fulltext_complete", "reliability": "medium",
                "passage_verified": True, **extra}

    def test_d2_guard_rejected_source_is_not_assessable_warning(self):
        claim = {"id": "c1"}
        status, why = claim_badge(
            claim, [{"ref_id": "r1"}], {}, _resolve(["r1"]), {"r1": {}},
            {("c1", "r1")}, frozenset(),
            terminal_causes_by_pair={("c1", "r1"): "source_integrity_unavailable"},
        )
        self.assertEqual(status, "warn")
        self.assertIn("support NOT ASSESSABLE — source rejected "
                      "(source_integrity_unavailable)", why)
        self.assertNotIn("uncertain verification", why)

    def test_d3_new_guard_causes_are_not_assessable_too(self):
        for cause in ("retracted_source", "identity_conflict_blocked"):
            status, why = claim_badge(
                {"id": "c1"}, [{"ref_id": "r1"}], {}, _resolve(["r1"]), {"r1": {}},
                {("c1", "r1")}, frozenset(),
                terminal_causes_by_pair={("c1", "r1"): cause},
            )
            self.assertEqual(status, "warn")
            self.assertIn(f"source rejected ({cause})", why)

    def test_d4_all_off_topic_fails_only_when_every_source_was_judged(self):
        claim = {"id": "c1"}
        cites = [{"ref_id": "r1"}, {"ref_id": "r2"}]
        verdicts = {("c1", "r1"): self._one("off_topic")}
        status, why = claim_badge(
            claim, cites, verdicts, _resolve(["r1", "r2"]), {"r1": {}, "r2": {}},
            {("c1", "r1")}, frozenset(),
        )
        self.assertEqual(status, "warn")
        self.assertIn("judged sources off-topic; 1 not assessable", why)
        verdicts[("c1", "r2")] = self._one("off_topic")
        status, why = claim_badge(
            claim, cites, verdicts, _resolve(["r1", "r2"]), {"r1": {}, "r2": {}},
            {("c1", "r1"), ("c1", "r2")}, frozenset(),
        )
        self.assertEqual(status, "fail")
        self.assertIn("sources are off-topic", why)

    def test_d9_negative_on_preview_snippet_is_inconclusive(self):
        for outcome in ("off_topic", "contradicts"):
            status, why = claim_badge(
                {"id": "c1"}, [{"ref_id": "r1"}],
                {("c1", "r1"): self._one(outcome, scope="preview_snippet", reliability="low",
                                         low_reliability_basis="preview snippet")},
                _resolve(["r1"]), {"r1": {}}, {("c1", "r1")}, frozenset(),
            )
            self.assertEqual(status, "warn", outcome)
            self.assertIn("inconclusive (preview snippet, low reliability)", why)

    def test_d7_externally_corroborated_text_is_never_green_or_red(self):
        basis = {"reliability": "low",
                 "low_reliability_basis": "externally corroborated text"}
        status, why = claim_badge(
            {"id": "c1"}, [{"ref_id": "r1"}], {("c1", "r1"): self._one("supports", **basis)},
            _resolve(["r1"]), {"r1": {}}, {("c1", "r1")}, frozenset(),
        )
        self.assertEqual(status, "warn")
        self.assertIn("support only from low-reliability text "
                      "(externally corroborated text)", why)
        status, why = claim_badge(
            {"id": "c1"}, [{"ref_id": "r1"}], {("c1", "r1"): self._one("contradicts", **basis)},
            _resolve(["r1"]), {"r1": {}}, {("c1", "r1")}, frozenset(),
        )
        self.assertEqual(status, "warn")
        self.assertIn("inconclusive (externally corroborated text, low reliability)", why)

    def test_low_basis_contested_row_does_not_veto_a_conclusive_contradiction(self):
        verdicts = {
            ("c1", "r1"): self._one("contradicts", scope="preview_snippet", reliability="low",
                                    low_reliability_basis="preview snippet",
                                    assurance="contested"),
            ("c1", "r2"): self._one("contradicts"),
        }
        status, why = claim_badge(
            {"id": "c1"}, [{"ref_id": "r1"}, {"ref_id": "r2"}], verdicts,
            _resolve(["r1", "r2"]), {"r1": {}, "r2": {}},
            {("c1", "r1"), ("c1", "r2")}, frozenset(),
        )
        self.assertEqual(status, "fail", why)

    def test_unmapped_scope_fails_closed_to_low_reliability(self):
        from core.report.verification_projection import low_reliability_basis

        self.assertEqual(low_reliability_basis({"scope": "web_secondhand"}),
                         "unclassified text basis")

    def test_low_reliability_basis_marks_preview_and_external_text(self):
        from core.report.verification_projection import (
            low_reliability_basis,
            verification_reliability,
        )

        external = [{"tier": "fulltext", "identity_status": "externally_corroborated_text"}]
        self.assertEqual(low_reliability_basis({"scope": "preview_snippet"}), "preview snippet")
        self.assertEqual(
            low_reliability_basis({"scope": "fulltext_complete"}, external),
            "externally corroborated text",
        )
        self.assertIsNone(low_reliability_basis({"scope": "abstract_only"}, external))
        self.assertEqual(
            verification_reliability({"scope": "fulltext_complete",
                                      "assurance": "jury2_passed"}, external),
            "low",
        )

    def test_d3_gate_reasons_map_to_named_causes_and_routes(self):
        from core.report.remediation import (
            TERMINAL_CAUSE_REMEDIATIONS,
            TERMINAL_RESOLUTION_REMEDIATIONS,
        )
        from core.verify.identity_gate import attestation_block_terminal_cause

        self.assertEqual(attestation_block_terminal_cause("retracted_source"), "retracted_source")
        for reason in ("identifier_or_fabrication_conflict", "fabrication_risk",
                       "identity_conflict", "identity_context_conflict",
                       "identifier_conflict", "document_identity_conflict"):
            self.assertEqual(attestation_block_terminal_cause(reason),
                             "identity_conflict_blocked")
        self.assertEqual(attestation_block_terminal_cause("missing_resolve_identity"),
                         "bibliographic_identity_not_corroborated")
        for catalog in (TERMINAL_CAUSE_REMEDIATIONS, TERMINAL_RESOLUTION_REMEDIATIONS):
            retracted = catalog["retracted_source"]
            conflict = catalog["identity_conflict_blocked"]
            self.assertEqual(retracted.action_id, "replace_retracted_source")
            for policy in (retracted, conflict):
                self.assertNotIn("source_identity_attestation", policy.child_run_task_routes)
                self.assertNotIn("source_identity_attestation", policy.active_task_routes)


if __name__ == "__main__":
    unittest.main()
