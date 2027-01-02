#!/usr/bin/env python3
# tests/test_a1_numeric_inline_doi.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A1 review regressions in the numeric and inline-DOI citation schemes.

* inline DOI whose suffix holds balanced parentheses (Lancet / Elsevier PII);
* ordinary citations glued to a capitalised word ("Europe[1]", "NSCLC^3^") in the
  first sentences are not an affiliation block;
* ranges / confidence intervals / "median N unit" statistics are not citations;
* a lone "[3]" after a short sentence re-attaches to it.
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import parse_manuscript
from core.parse.citation_schemes import inline_doi, numeric


def _refs(count):
    return [{"id": f"r{n}", "ref_number": n} for n in range(1, count + 1)]


class TestInlineDoiParenthesesInSuffix(unittest.TestCase):
    LANCET = "10.1016/S0140-6736(17)30123-X"
    ONCOL = "10.1016/S1470-2045(19)30151-2"

    def test_balanced_parentheses_in_suffix_are_part_of_the_doi(self):
        found = inline_doi.find_inline_dois(
            f"Osimertinib was superior in EGFR-mutated disease ({self.LANCET}).")
        self.assertEqual([c["canonical"] for c in found], [self.LANCET])
        self.assertEqual(found[0]["marker_raw"], f"({self.LANCET})")

    def test_url_form_with_parentheses(self):
        found = inline_doi.find_inline_dois(
            f"Screening reduced mortality (https://doi.org/{self.ONCOL}).")
        self.assertEqual([c["canonical"] for c in found], [self.ONCOL])

    def test_controls_keep_working(self):
        two = inline_doi.find_inline_dois(
            "Two trials agreed (10.1056/NEJMoa1606774; 10.1056/NEJMoa1709937).")
        self.assertEqual([c["canonical"] for c in two],
                         ["10.1056/NEJMoa1606774", "10.1056/NEJMoa1709937"])
        dotted = inline_doi.find_inline_dois(
            "A third was negative (doi: 10.1200/JCO.2017.74.3062.).")
        self.assertEqual([c["canonical"] for c in dotted],
                         ["10.1200/JCO.2017.74.3062"])

    def test_four_sentences_give_four_claims_and_references(self):
        sentences = [
            "Pembrolizumab improved survival (10.1056/NEJMoa1606774).",
            "Durvalumab prolonged progression-free survival (10.1056/NEJMoa1709937).",
            f"Osimertinib was superior ({self.LANCET}).",
            f"Screening reduced mortality (https://doi.org/{self.ONCOL}).",
        ]
        refs = inline_doi.synthesize_references(sentences, "m1")
        self.assertEqual(len(refs), 4)
        claims, citations, _rows, extra = inline_doi.build(sentences, refs, 1, "m1")
        self.assertEqual(len(claims), 4)
        self.assertEqual(len(citations), 4)
        self.assertEqual(extra["orphans"], [])


class TestAffiliationBlockIsNotProse(unittest.TestCase):
    PROSE = [
        "Lung cancer is the leading cause of cancer death in Europe[1] and in the "
        "United States[2].",
        "Most patients present with advanced NSCLC[3].",
        "Immunotherapy has changed the outlook of the disease.[4]",
        "Toxicity is manageable.[5]",
    ]

    def test_prose_citations_glued_to_capitalised_words_survive(self):
        claims, citations, _rows, extra = numeric.build(
            list(self.PROSE), _refs(5), 1, "m1", fmt="md")
        self.assertEqual(sorted(c["ref_number"] for c in citations), [1, 2, 3, 4, 5])
        self.assertNotIn("suppressed_markers", extra)

    def test_real_author_block_is_still_suppressed(self):
        sentences = [
            "Chao Chang⟦SUP:1⟧, Chih Lin⟦SUP:2⟧",
            "Department of Medicine, Example University",
            "This result was first shown by Vaswani⟦SUP:1⟧ in recent work.",
        ]
        _claims, _citations, _rows, extra = numeric.build(
            sentences, _refs(2), 1, "m1", fmt="pdf")
        self.assertEqual(
            [item["reason"] for item in extra["suppressed_markers"]],
            ["affiliation_marker", "affiliation_marker"])

    def test_letter_without_section_title_reaches_full_coverage(self):
        bib = "\n\n".join(
            f"{i}. Author{i} A. Title of work number {i}. J Tests. 20{10 + i % 10};{i}:1-10."
            for i in range(1, 7))
        body = (
            "Lung cancer is the leading cause of cancer death in Europe^1^ and in "
            "the United States^2^. Most patients present with advanced NSCLC^3^.\n"
            "Immunotherapy has changed the outlook of the disease.^4^ Toxicity is "
            "manageable.^5^ Combination regimens are now standard.^6^")
        text = ("# Immunotherapy in lung cancer: a letter\n\n" + body
                + "\n\n## References\n\n" + bib + "\n")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "letter.md"
            path.write_text(text, encoding="utf-8")
            result, _ = parse_manuscript.parse(str(path), 1, "auto")
        cited = {c.get("ref_number") for c in result["citations"]}
        self.assertEqual(cited, {1, 2, 3, 4, 5, 6})


class TestStatisticRangesAreNotCitations(unittest.TestCase):
    def _nums(self, sentence):
        suppressed = []
        found = numeric.find_markers(sentence, suppressed)
        return [m.nums[0] if len(m.nums) == 1 else m.nums for m in found], suppressed

    def test_age_range_after_number_and_unit(self):
        nums, suppressed = self._nums("The median age was 62 years (45-78).")
        self.assertEqual(nums, [])
        self.assertEqual([s["reason"] for s in suppressed], ["statistic_range"])
        self.assertEqual(suppressed[0]["marker_raw"], "(45-78)")

    def test_cycles_range(self):
        nums, suppressed = self._nums("Patients received a median of 4 cycles (2-6).")
        self.assertEqual(nums, [])
        self.assertEqual([s["reason"] for s in suppressed], ["statistic_range"])

    def test_confidence_interval_in_brackets(self):
        nums, suppressed = self._nums(
            "The median survival was 14 months (95% CI [11, 18]) in the group [3].")
        self.assertEqual(nums, [3])
        self.assertEqual([s["marker_raw"] for s in suppressed], ["[11, 18]"])
        self.assertEqual(suppressed[0]["reason"], "statistic_range")

    def test_controls_real_citations_survive(self):
        self.assertEqual(self._nums("Lung cancer is the leading cause of death (1).")[0], [1])
        self.assertEqual(
            self._nums("Many trials confirmed the benefit [3-20].")[0],
            [list(range(3, 21))])
        self.assertEqual(
            self._nums("Many trials confirmed the benefit (3-5).")[0], [[3, 4, 5]])
        # A single number after a number+unit is still a citation.
        self.assertEqual(
            self._nums("Median survival was 14 months (3).")[0], [3])
        # A year before the group is not a statistic.
        self.assertEqual(self._nums("As reported in 2019 (3-5).")[0], [[3, 4, 5]])
        # No statistic context: a range after "N patients" may be a real citation,
        # and a single number after "range" is one.
        self.assertEqual(
            self._nums("The effect was seen in 12 patients (3-5).")[0], [[3, 4, 5]])
        self.assertEqual(
            self._nums("Values stayed within the normal range (12).")[0], [12])

    def test_ordinary_sentences_with_real_citations_are_not_statistics(self):
        # Only CI/IQR/"confidence interval" labels, or "median N" with N between
        # the two endpoints, make a group a statistic.
        for sentence, expected in (
            ("Median overall survival was 22 months [12, 13].", [[12, 13]]),
            ("The assay had a sensitivity of 95% [4, 5].", [[4, 5]]),
            ("Morphology was examined by SEM [14, 15].", [[14, 15]]),
            ("Most patients achieved PR or SD [12, 13].", [[12, 13]]),
            ("Estimates vary over a wide range [3-5].", [[3, 4, 5]]),
        ):
            with self.subTest(sentence=sentence):
                nums, suppressed = self._nums(sentence)
                self.assertEqual(nums, expected)
                self.assertEqual(suppressed, [])

    def test_statistics_with_explicit_labels_stay_suppressed(self):
        for sentence in (
            "The median age was 62 years (45-78).",
            "A median of 4 cycles (2-6) was given.",
            "Survival was 14 months (95% CI [11, 18]).",
            "The IQR [3, 9] was wide.",
            "The confidence interval (4-9) excluded one.",
        ):
            with self.subTest(sentence=sentence):
                nums, suppressed = self._nums(sentence)
                self.assertEqual(nums, [])
                self.assertEqual([s["reason"] for s in suppressed], ["statistic_range"])

    def test_title_merged_with_byline_is_not_prose(self):
        # No terminal stop: the lowercase title words must not exempt the byline.
        self.assertFalse(numeric._reads_as_prose(
            "Immunotherapy for advanced lung cancer John Smith⟦SUP:1⟧ and "
            "Mary Jones⟦SUP:2⟧"))
        self.assertTrue(numeric._reads_as_prose(
            "Most patients present with advanced NSCLC[3]."))
        sentences = [
            "Immunotherapy for advanced lung cancer John Smith⟦SUP:1⟧ and "
            "Mary Jones⟦SUP:2⟧",
            "Department of Medicine, Example University",
            "Lung cancer is the leading cause of cancer death in Europe[1].",
        ]
        _c, citations, _r, extra = numeric.build(
            sentences, _refs(2), 1, "m1", fmt="pdf")
        self.assertEqual([c["ref_number"] for c in citations], [1])
        self.assertEqual(
            [item["reason"] for item in extra["suppressed_markers"]],
            ["affiliation_marker", "affiliation_marker"])

    def test_build_records_suppression_and_keeps_real_citation(self):
        sentences = [
            "The median age was 62 years (45-78).",
            "Toxicity was manageable (4).",
        ]
        claims, citations, _rows, extra = numeric.build(
            sentences, _refs(80), 1, "m1", fmt="md")
        self.assertEqual([c["ref_number"] for c in citations], [4])
        self.assertEqual(len(claims), 1)
        self.assertEqual(
            [(s["marker_raw"], s["reason"]) for s in extra["suppressed_markers"]],
            [("(45-78)", "statistic_range")])


class TestLoneMarkerAfterShortSentence(unittest.TestCase):
    def test_short_previous_sentence_gets_the_marker(self):
        self.assertEqual(
            numeric.repair_leading_marker_glue(["Toxicity was manageable.", "[3]"]),
            ["Toxicity was manageable. [3]"])

    def test_claim_text_carries_the_sentence(self):
        claims, citations, _rows, _extra = numeric.build(
            ["Toxicity was manageable.", "[3]"], _refs(5), 1, "m1", fmt="md")
        self.assertEqual(len(claims), 1)
        self.assertIn("Toxicity was manageable.", claims[0]["sentence"])
        self.assertEqual([c["ref_number"] for c in citations], [3])

    def test_leading_marker_with_prose_and_first_sentence_untouched(self):
        self.assertEqual(
            numeric.repair_leading_marker_glue(["[1] First instruction."]),
            ["[1] First instruction."])
        self.assertEqual(
            numeric.repair_leading_marker_glue(
                ["Earlier work established the method.",
                 "[5] Smith et al. reported improved outcomes."]),
            ["Earlier work established the method.",
             "[5] Smith et al. reported improved outcomes."])


if __name__ == "__main__":
    unittest.main()
