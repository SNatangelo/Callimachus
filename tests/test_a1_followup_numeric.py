#!/usr/bin/env python3
# tests/test_a1_followup_numeric.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A1 follow-up regressions: numeric guards, inline DOI forms, preprocess scope,
coverage wording."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import time

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import parse_manuscript, preprocess, reference_coverage
from core.parse.citation_schemes import _numeric_guards, inline_doi, numeric


def _find(sentence):
    suppressed = []
    found = numeric.find_markers(sentence, suppressed)
    return [m.nums[0] if len(m.nums) == 1 else m.nums for m in found], suppressed


class TestStatisticRangeNeedsADashRange(unittest.TestCase):
    def test_comma_pair_after_median_is_citation_notation(self):
        nums, suppressed = _find("The median age was 13 years [12, 14].")
        self.assertEqual(nums, [[12, 14]])
        self.assertEqual(suppressed, [])

    def test_hyphenated_word_between_mean_and_number(self):
        nums, suppressed = _find("Mean follow-up was 5 years (3-7).")
        self.assertEqual(nums, [])
        self.assertEqual([s["reason"] for s in suppressed], ["statistic_range"])

    def test_dash_statistics_stay_suppressed(self):
        for sentence in (
            "The median age was 62 years (45-78).",
            "Patients received a median of 4 cycles (2-6).",
            "Survival was 14 months (95% CI [11, 18]).",
        ):
            with self.subTest(sentence=sentence):
                nums, suppressed = _find(sentence)
                self.assertEqual(nums, [])
                self.assertEqual([s["reason"] for s in suppressed], ["statistic_range"])

    def test_hazard_ratio_with_ci_dash_range_is_not_a_citation(self):
        nums, _ = _find("The effect was strong (HR 0.5 (95% CI 3-7)).")
        self.assertEqual(nums, [])


class TestEnumerationIsNotACitation(unittest.TestCase):
    def test_inclusion_criteria_enumeration(self):
        nums, suppressed = _find(
            "Inclusion criteria were (1) age over 18 years, (2) ECOG performance "
            "status 0-1, and (3) measurable disease.")
        self.assertEqual(nums, [])
        self.assertEqual([s["reason"] for s in suppressed], ["enumeration"] * 3)

    def test_two_item_enumeration_after_a_lead_in(self):
        nums, suppressed = _find(
            "Inclusion criteria were (1) age over 18 years and (2) measurable disease.")
        self.assertEqual(nums, [])
        self.assertEqual([s["reason"] for s in suppressed], ["enumeration"] * 2)

    def test_controls_real_parenthetical_citations(self):
        self.assertEqual(
            _find("Drug A reduced mortality (1), and drug B reduced relapse (2).")[0],
            [1, 2])
        self.assertEqual(_find("Lung cancer is the leading cause of death (1).")[0], [1])
        self.assertEqual(
            _find("Studies showed benefit (1) and harm (2) in older adults.")[0],
            [1, 2])


class TestScaleRangeIsNotACitation(unittest.TestCase):
    def test_likert_range_is_a_scale_but_the_citation_stays(self):
        nums, suppressed = _find("Scores ranged over [1-5] on the Likert scale [4].")
        self.assertEqual(nums, [4])
        self.assertEqual([s["reason"] for s in suppressed], ["scale_range"])
        self.assertEqual(suppressed[0]["marker_raw"], "[1-5]")

    def test_scale_of_range_before(self):
        nums, suppressed = _find("Pain was rated on a scale of [0-10] by nurses [3].")
        self.assertEqual(nums, [3])
        nums, suppressed = _find("Patients gave scores of [1-5] in the survey [3].")
        self.assertEqual(nums, [3])
        self.assertEqual([s["reason"] for s in suppressed], ["scale_range"])

    def test_control_plain_range_stays_citations(self):
        nums, suppressed = _find("Several trials reported benefit [1-5].")
        self.assertEqual(nums, [[1, 2, 3, 4, 5]])
        self.assertEqual(suppressed, [])
        nums, suppressed = _find("Benefit was shown [1-5] in large scale trials.")
        self.assertEqual(nums, [[1, 2, 3, 4, 5]])
        self.assertEqual(suppressed, [])
        nums, suppressed = _find("Pain was scored [1-5] on a visual analogue scale [6].")
        self.assertEqual(nums, [6])


class TestCompactResultLineIsAClaim(unittest.TestCase):
    """A result written as a sentence, its one marker closing it, is read."""

    def _table_rows(self, sentence):
        markers = numeric.find_markers(sentence, [])
        return (numeric._is_table_row(sentence, markers, "md"),
                numeric._stated_result_line(sentence, markers))

    def test_compact_result_sentence_is_stated(self):
        for sentence in ("ORR: 44.8% vs 27.8%; HR 0.56 (0.45-0.70) [3].",
                         "PFS: 10.3 vs 6.0 months; HR 0.50 (0.37-0.68) [4]."):
            with self.subTest(sentence=sentence[:12]):
                looks_like_row, stated = self._table_rows(sentence)
                self.assertTrue(looks_like_row)
                self.assertTrue(stated)

    def test_flattened_rows_stay_rows(self):
        for row in ("ResNet50 [16] 77.15 ViT-B [17] 80.12 DeiT [18] 81.80 Swin [19] 83.30",
                    "ORR 44.8 27.8 0.56 [3] 0.45 0.70",
                    "| ORR | 44.8% | 27.8% | 0.56 [3]. |",
                    "ORR: 44.8% [3]; PFS: 10.3 months [4]."):
            with self.subTest(row=row[:16]):
                self.assertFalse(numeric._stated_result_line(
                    row, numeric.find_markers(row, [])))

    def test_end_to_end_every_result_line_becomes_a_claim(self):
        text = ("# Test\n\n## Results\n\nLung cancer is the leading cause of cancer "
                "death [1]. Immunotherapy improved survival [2].\nORR: 44.8% vs 27.8%; "
                "HR 0.56 (0.45-0.70) [3]. PFS: 10.3 vs 6.0 months; HR 0.50 (0.37-0.68) "
                "[4]. Toxicity was manageable [5].\n\n## References\n\n"
                + "".join(f"{i}. Author{i} A. Title number {i}. J Test. 20{10 + i};"
                          f"{i}:1-9.\n" for i in range(1, 6)))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.md"
            path.write_text(text, encoding="utf-8")
            result, _ = parse_manuscript.parse(str(path), 1, "auto")
        cited = sorted(n for c in result["claims"] for n in c["marker_numbers"])
        self.assertEqual(cited, [1, 2, 3, 4, 5])
        reasons = [s.get("reason") for s in result["_debug"].get("suppressed_markers", [])]
        self.assertNotIn("table_row", reasons)


class TestInlineDoiForms(unittest.TestCase):
    def test_square_bracket_doi(self):
        found = inline_doi.find_inline_dois(
            "Pembrolizumab improved survival [10.1056/NEJMoa1606774].")
        self.assertEqual([c["canonical"] for c in found], ["10.1056/NEJMoa1606774"])
        self.assertEqual(found[0]["marker_raw"], "[10.1056/NEJMoa1606774]")

    def test_bare_doi_label_without_parentheses(self):
        sentence = "Durvalumab prolonged progression-free survival, doi:10.1056/NEJMoa1709937."
        found = inline_doi.find_inline_dois(sentence)
        self.assertEqual([c["canonical"] for c in found], ["10.1056/NEJMoa1709937"])
        lo, hi = found[0]["span"]
        self.assertEqual(sentence[lo:hi], "doi:10.1056/NEJMoa1709937")

    def test_bare_doi_keeps_balanced_parentheses(self):
        found = inline_doi.find_inline_dois(
            "Osimertinib was superior doi:10.1016/S0140-6736(17)30123-X.")
        self.assertEqual([c["canonical"] for c in found],
                         ["10.1016/S0140-6736(17)30123-X"])

    def test_forms_build_one_claim_each_in_text_order(self):
        sentences = [
            "Pembrolizumab improved survival [10.1056/NEJMoa1606774].",
            "Durvalumab prolonged progression-free survival, doi:10.1056/NEJMoa1709937.",
            "Osimertinib was superior (10.1056/NEJMoa1713137).",
        ]
        refs = inline_doi.synthesize_references(sentences, "m1")
        self.assertEqual(len(refs), 3)
        claims, citations, _rows, extra = inline_doi.build(sentences, refs, 1, "m1")
        self.assertEqual(len(claims), 3)
        self.assertEqual(len(citations), 3)
        self.assertEqual(extra["orphans"], [])

    def test_control_parenthesised_doi_not_duplicated(self):
        found = inline_doi.find_inline_dois("Osimertinib was superior (doi:10.1056/NEJMoa1713137).")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["marker_raw"], "(doi:10.1056/NEJMoa1713137)")


class TestFulltextTrimmedKeepsAnAbstractFundingLine(unittest.TestCase):
    LANCET = (
        "Pembrolizumab versus chemotherapy\n\nSummary\nBackground\nOptions are limited.\n"
        "Methods\nWe assigned 305 patients.\nFindings\nSurvival was longer.\n"
        "Funding\nMerck.\n\nIntroduction\nLung cancer is common.\n\n"
        "Results\nThe hazard ratio was 0.60.\n\nDiscussion\nBenefit was consistent.\n\n"
        "References\n1. Smith J. Example. 2019.\n")

    def test_abstract_funding_does_not_cut_the_body(self):
        out, prov = preprocess.preprocess(self.LANCET, "fulltext_trimmed", None, 0, 6)
        self.assertIn("Benefit was consistent.", out)
        self.assertIn("hazard ratio was 0.60", out)
        self.assertNotIn("Smith J. Example", out)
        self.assertEqual(prov["removed_sections"], ["References"])

    def test_control_normal_paper_still_trims_at_back_matter(self):
        text = ("Title\n\nIntroduction\nText.\n\nResults\nMore.\n\nDiscussion\nEnd.\n\n"
                "Funding\nA grant.\n\nReferences\n1. X.\n")
        out, prov = preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)
        self.assertTrue(out.rstrip().endswith("End."))
        self.assertEqual(prov["removed_sections"], ["Funding", "References"])


class TestScaleRangeKeepsRealCitations(unittest.TestCase):
    """F3: scale vocabulary near a range is not enough; a rating word must lead."""

    def test_citations_near_scale_words_are_kept(self):
        for sentence in (
            "The evidence [1-5] points to a clear benefit of early treatment.",
            "Three studies [1-3] used a Likert scale to rate fatigue.",
            "Trials were conducted [1-5] on a large scale in Europe.",
            "Several studies [2-4] using a validated scale found no effect.",
            "Benefit was reported in several trials (1-5) using the same scale.",
        ):
            with self.subTest(sentence=sentence[:24]):
                nums, suppressed = _find(sentence)
                self.assertEqual(len(nums), 1)
                self.assertNotIn("scale_range", [s["reason"] for s in suppressed])

    def test_controls_real_scales_stay_suppressed(self):
        for sentence, kept in (
            ("Scores ranged over [1-5] on the Likert scale [4].", [4]),
            ("Patients gave scores of [1-5] in the survey [3].", [3]),
            ("Pain was scored [1-5] on a visual analogue scale [6].", [6]),
        ):
            with self.subTest(sentence=sentence[:24]):
                nums, suppressed = _find(sentence)
                self.assertEqual(nums, kept)
                self.assertEqual([s["reason"] for s in suppressed], ["scale_range"])


class TestStatedResultNeedsAConnective(unittest.TestCase):
    """F18: a flattened row closed by a full stop is not a stated result."""

    def test_bilstm_row_stays_a_row(self):
        row = "BiLSTM 91.2 88.1 CNN 92.3 89.9 [3]."
        markers = numeric.find_markers(row, [])
        self.assertFalse(numeric._stated_result_line(row, markers))

    def test_control_orr_pfs_lines_are_still_stated(self):
        for sentence in ("ORR: 44.8% vs 27.8%; HR 0.56 (0.45-0.70) [3].",
                         "PFS: 10.3 vs 6.0 months; HR 0.50 (0.37-0.68) [4]."):
            markers = numeric.find_markers(sentence, [])
            self.assertTrue(numeric._stated_result_line(sentence, markers))


class TestNestedInlineDoiIsOneCitation(unittest.TestCase):
    def test_bracket_inside_parentheses_gives_one_cite_outer_span(self):
        sentence = "Mortality fell (see [10.1056/NEJMoa1606774])."
        found = inline_doi.find_inline_dois(sentence)
        self.assertEqual(len(found), 1)
        lo, hi = found[0]["span"]
        self.assertEqual(sentence[lo:hi], "(see [10.1056/NEJMoa1606774])")
        refs = inline_doi.synthesize_references([sentence], "m1")
        claims, citations, _r, _x = inline_doi.build([sentence], refs, 1, "m1")
        self.assertEqual((len(claims), len(citations)), (1, 1))

    def test_control_two_different_dois_stay_two(self):
        found = inline_doi.find_inline_dois(
            "Both fell (see [10.1056/NEJMoa1606774] and 10.1056/NEJMoa1709937).")
        self.assertEqual(sorted(c["canonical"] for c in found),
                         ["10.1056/NEJMoa1606774", "10.1056/NEJMoa1709937"])


class TestBibliographyAlwaysCuts(unittest.TestCase):
    def test_references_cut_even_when_a_body_heading_follows(self):
        text = ("Title\n\nIntroduction\nText.\n\nResults\nMore.\n\nDiscussion\nEnd.\n\n"
                "References\n1. Smith J. A study. 2019.\nMethods\nWe did.\n\n"
                "Data availability\nOn request.\n")
        out, prov = preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)
        self.assertTrue(out.rstrip().endswith("End."))
        self.assertEqual(prov["removed_sections"], ["References", "Data availability"])

    def test_wrapped_bibliography_line_does_not_disable_the_cut(self):
        text = ("Title\n\nIntroduction\nText.\n\nDiscussion\nEnd.\n\nFunding\nA grant.\n\n"
                "Works Cited\n1. Smith J. Long title of a study of the\nresults.\n")
        out, prov = preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)
        self.assertTrue(out.rstrip().endswith("End."))
        self.assertEqual(prov["removed_sections"], ["Funding", "Works Cited"])


class TestRound2ScaleRangeAndBibliography(unittest.TestCase):
    def test_i3_rating_scale_ranges_are_suppressed_again(self):
        for sentence in (
            "Responses were given [1-5] on a Likert scale.",
            "Participants answered each item [1-5] on a five-point Likert scale.",
            "Agreement was measured [1-7] using a Likert scale.",
            "Items were coded [1-5] on the Likert scale.",
            "The response options [1-5] on the Likert scale were anchored.",
            "Answers ranged from never to always [1-5] on the Likert scale.",
            "Each item was awarded [1-3] points.",
        ):
            with self.subTest(sentence=sentence[:30]):
                nums, suppressed = _find(sentence)
                self.assertEqual(nums, [])
                self.assertEqual([s["reason"] for s in suppressed], ["scale_range"])

    def test_i3_control_study_leads_and_points_verbs_stay_citations(self):
        for sentence in (
            "The evidence [1-5] points to a clear benefit of early treatment.",
            "Three studies [1-3] used a Likert scale to rate fatigue.",
            "Trials were conducted [1-5] on a large scale in Europe.",
            "Several studies [2-4] using a validated scale found no effect.",
            "Benefit was reported in several trials (1-5) using the same scale.",
            "Earlier reviews of [1-5] on the Likert scale disagree.",
            "Several reviews [1-3] points out the same trend.",
        ):
            with self.subTest(sentence=sentence[:30]):
                nums, suppressed = _find(sentence)
                self.assertEqual(len(nums), 1)
                self.assertNotIn("scale_range", [s["reason"] for s in suppressed])

    def test_i2_contents_list_references_line_does_not_cut_the_body(self):
        text = ("Title\nContents\nIntroduction\nMethods\nResults\nDiscussion\nReferences\n\n"
                "Introduction\nBody text one [1].\n\nMethods\nWe did.\n\nResults\nIt worked.\n\n"
                "Discussion\nEnd of body.\nReferences\n1. Smith J. A study. 2019.")
        out, prov = preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)
        self.assertTrue(out.rstrip().endswith("End of body."))
        self.assertEqual(prov["removed_sections"], ["References"])

    def test_i2_stray_bibliography_line_in_the_body_does_not_cut_the_body(self):
        text = ("Title\n\nIntroduction\nBody text one [1].\n\nBibliography\n\nMethods\nWe did.\n\n"
                "Discussion\nEnd of body.\n\nBibliography\n[1] Smith J. A study. 2019.")
        out, prov = preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)
        self.assertTrue(out.rstrip().endswith("End of body."))
        self.assertEqual(prov["removed_sections"], ["Bibliography"])

    def test_i2_control_a_lone_references_heading_still_cuts(self):
        text = "Title\n\nIntroduction\nText.\n\nDiscussion\nEnd.\n\nReferences\nSmith J. A study.\n"
        out, prov = preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)
        self.assertTrue(out.rstrip().endswith("End."))
        out, _ = preprocess.preprocess("Title\n\nIntroduction\nText.\n\nReferences\n\nMethods\nWe did.\n",
                                       "fulltext_trimmed", None, 0, 6)
        self.assertTrue(out.rstrip().endswith("Text."))


class TestRound3StrayBibliographyNeedsEntryShapedLines(unittest.TestCase):
    _BODY = ("Introduction\nCancer is common [1].\nMethods\nWe enrolled adults [2].\n"
             "References\n1. Smith J. A study. 2019.")

    def _trim(self, lead):
        text = f"Title\nContents\nIntroduction\nMethods\nReferences\n\n{lead}\n{self._BODY}"
        return preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)

    def test_a1_lone_year_bearing_prose_line_is_not_an_entry(self):
        for lead in ("Abstract\nIn 2019 we enrolled adults.", "Received 3 May 2020"):
            with self.subTest(lead=lead):
                out, prov = self._trim(lead)
                self.assertTrue(out.rstrip().endswith("We enrolled adults [2]."))
                self.assertEqual(prov["removed_sections"], ["References"])

    def test_a1_control_surname_initial_lines_without_a_year_are_entries(self):
        text = ("Title\nContents\nIntroduction\nReferences\nSmith J. A study. Nature, in press.\n"
                "Jones K. Other study. BMJ, forthcoming.\nMethods\nOnline methods text [2].\n"
                "References\nLee M. Late study. 2020.")
        out, prov = preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)
        self.assertTrue(out.rstrip().endswith("Contents\nIntroduction"))
        self.assertEqual(prov["removed_sections"], ["References", "References"])


_LIKERT_CITATIONS = (
    "Previous work [1-5] using a Likert scale found high agreement.",
    "Prior surveys [1-7] using the Likert scale reported similar results.",
    "As shown previously [1-5] on a five-point Likert scale, agreement was high.",
    "Several papers [2-4] using a Likert scale reported this.",
    "Studies have measured this [1-5] on a Likert scale.",
    "Validated questionnaires [1-5] using a Likert scale are common.",
    "Given that evidence [1-3] points to harm, we excluded these drugs.",
    "The evidence we received [1-3] points to a benefit.",
    "The feedback given by reviewers [1-3] points out the same flaw.",
    "This has been assessed repeatedly [1-5] on a national scale.",
    "The options described in earlier work [1-5] on a larger scale were dropped.",
    "Pain was assessed in prior trials [1-5] on a visual analogue scale.",
    "Satisfaction was measured in several earlier surveys [2-6] using a five-point scale.",
    "Outcomes were measured [1-5] on a large scale in Europe.",
)
_LIKERT_SCALES = (
    "Responses were given [1-5] on a Likert scale.",
    "Participants answered each item [1-5] on a five-point Likert scale.",
    "Agreement was measured [1-7] using a Likert scale.",
    "Items were coded [1-5] on the Likert scale.",
    "The response options [1-5] on the Likert scale were anchored.",
    "Answers ranged from never to always [1-5] on the Likert scale.",
    "Each item was awarded [1-3] points.",
    "Scores ranged over [1-5] on the Likert scale [4].",
    "Pain was rated on a scale of [0-10] by nurses [3].",
    "Patients gave scores of [1-5] in the survey [3].",
    "Pain was scored [1-5] on a visual analogue scale [6].",
    "Severity was graded [1-4] on the CTCAE scale.",
    "Dyspnoea was graded [1-4] on the NYHA scale.",
)


class TestRound3ScaleGuardNeedsARatingLeadAndNoStudyNoun(unittest.TestCase):
    def test_a2_a4_study_and_source_leads_keep_their_citation(self):
        for sentence in _LIKERT_CITATIONS:
            with self.subTest(sentence=sentence):
                nums, suppressed = _find(sentence)
                self.assertEqual(len(nums), 1, sentence)
                self.assertEqual(suppressed, [])

    def test_a2_a4_control_rating_scales_stay_suppressed(self):
        for sentence in _LIKERT_SCALES:
            with self.subTest(sentence=sentence):
                found = numeric.find_markers(sentence, [])
                self.assertFalse([m for m in found if len(m.nums) > 1], sentence)


_REAL_SCALES = (
    "Pain was rated [1-5] on a numerical rating scale.",
    "Pain was rated [1-5] on the Borg scale.",
    "Items were rated [1-5] on a pain scale.",
    "Agreement was rated [1-5] on an ordinal scale.",
    "Symptoms were scored [1-4] using a severity scale.",
    "Prior to surgery, pain was rated [1-5] on a visual analogue scale.",
    "A previously validated questionnaire was scored [1-5] on a Likert scale.",
    "Quality of evidence was graded [1-4] on the GRADE scale.",
    "Risk of bias in the included trials was scored [1-5] on the Jadad scale.",
    "Participants in both surveys rated satisfaction [1-5] on a five-point scale.",
    "In our earlier work, items were rated [1-7] on a Likert scale.",
    "The authors rated each abstract [1-5] on a five-point scale.",
    "Items were rated on a [1-5] Likert scale.",
    "The examiners awarded [1-5] points to each answer.",
    "Each domain was scored [1-3] points in the final tally.",
)
_MAGNITUDE_CITATIONS = (
    "Outcomes were measured [1-5] on a larger scale in Europe.",
    "Items were rated [1-5] on a national scale.",
    "Pain was assessed [1-5] on a much larger scale.",
    "Studies have measured this [1-5] on a Likert scale.",
    "The evidence we received [1-3] points to a benefit.",
    "Earlier reviews of [1-5] on the Likert scale disagree.",
)


class TestRound4ScaleGuardStudyNounMustBeAdjacent(unittest.TestCase):
    def test_f1_real_rating_scales_with_a_study_noun_elsewhere_are_suppressed(self):
        for sentence in _REAL_SCALES:
            with self.subTest(sentence=sentence):
                nums, suppressed = _find(sentence)
                self.assertEqual(nums, [], sentence)
                self.assertEqual([s["reason"] for s in suppressed], ["scale_range"], sentence)

    def test_f1_control_magnitude_adjectives_and_adjacent_study_nouns_stay_citations(self):
        for sentence in _MAGNITUDE_CITATIONS:
            with self.subTest(sentence=sentence):
                nums, suppressed = _find(sentence)
                self.assertEqual(len(nums), 1, sentence)
                self.assertNotIn("scale_range", [s["reason"] for s in suppressed])


class TestRound4StrayBibliographyLineNeedsADate(unittest.TestCase):
    _BODY = TestRound3StrayBibliographyNeedsEntryShapedLines._BODY

    def _trim(self, lead):
        text = f"Title\nContents\nIntroduction\nMethods\nReferences\n\n{lead}\n{self._BODY}"
        return preprocess.preprocess(text, "fulltext_trimmed", None, 0, 6)

    def test_f3_name_with_initials_but_no_date_is_not_an_entry(self):
        for lead in ("Appendix A. Questionnaire",
                     "Abstract\nVitamin D, calcium and bone health were studied.",
                     "John A. Smith and Mary K. Jones"):
            with self.subTest(lead=lead):
                out, prov = self._trim(lead)
                self.assertTrue(out.rstrip().endswith("We enrolled adults [2]."))
                self.assertEqual(prov["removed_sections"], ["References"])

    def test_f3_control_surname_initials_line_with_a_year_is_an_entry(self):
        out, prov = self._trim("Smith J. A study. 2019.")
        self.assertEqual(prov["removed_sections"], ["References", "References"])


class TestCoverageWarningNamesBothCauses(unittest.TestCase):
    def test_blind_format_warning_states_both_causes_and_stays_fatal(self):
        cov = reference_coverage.coverage_summary(
            1, 13, 1, 0, format_is_blind=True)
        self.assertTrue(cov["fatal"])
        self.assertIn("cannot represent a superscript", cov["warning"])
        self.assertIn("not recognised", cov["warning"])
        self.assertIn("1 of 13", cov["warning"])

    def test_non_blind_format_is_not_fatal_and_does_not_blame_the_format(self):
        cov = reference_coverage.coverage_summary(
            1, 13, 1, 0, format_is_blind=False)
        self.assertFalse(cov["fatal"])
        self.assertNotIn("cannot represent a superscript", cov["warning"])


class TestRound5ScaleGuardKeepsRealCitations(unittest.TestCase):
    def _assert_citation(self, sentence):
        nums, suppressed = _find(sentence)
        self.assertEqual(len(nums), 1, sentence)
        self.assertNotIn("scale_range", [s["reason"] for s in suppressed], sentence)

    def _assert_scale(self, sentence):
        nums, suppressed = _find(sentence)
        self.assertEqual(nums, [], sentence)
        self.assertEqual([s["reason"] for s in suppressed], ["scale_range"], sentence)

    def test_d1_study_subject_in_the_simple_past_or_a_relative_clause_is_a_citation(self):
        for sentence in ("Several studies measured this [1-5] on a Likert scale.",
                         "Earlier trials assessed adherence [1-4] using a visual analogue scale.",
                         "Studies that measured pain [1-5] on a Likert scale report a high burden.",
                         "Several studies have measured fatigue severity in patients [1-5] on a Likert scale."):
            with self.subTest(sentence=sentence):
                self._assert_citation(sentence)

    def test_d2_measured_or_assessed_on_a_magnitude_scale_is_a_citation(self):
        for sentence in ("Gene expression was measured [1-3] on a genome-wide scale.",
                         "Uptake was measured [1-4] on a nationwide scale.",
                         "Emissions were measured [1-3] on a city-wide scale.",
                         "The intervention has been assessed [1-5] on a massive scale.",
                         "This has been assessed [1-5] on an unprecedented scale.",
                         "Responses were measured in three cohorts [1-3] on a broad scale.",
                         "Screening has been assessed [1-3] on a community scale."):
            with self.subTest(sentence=sentence):
                self._assert_citation(sentence)

    def test_d2_a_named_instrument_that_is_not_an_acronym_stays_a_citation(self):
        # Judgment call: "the Hamilton scale" / "the Clinical Frailty Scale" may cite the
        # studies that used the instrument; only an acronym or rating vocabulary is clear.
        for sentence in ("Frailty was assessed [1-4] using the Clinical Frailty Scale.",
                         "Depression was measured [1-3] using the Hamilton scale."):
            with self.subTest(sentence=sentence):
                self._assert_citation(sentence)

    def test_d2_control_closed_vocabulary_after_measured_and_open_slot_after_rated(self):
        for sentence in ("Pain was measured [1-5] on a visual analogue scale.",
                         "Severity was measured [1-5] on the GRADE scale.",
                         "Agreement was assessed [1-5] on a five-point scale.",
                         "Items were rated [1-5] on a pain scale.",
                         "Participants in both surveys rated satisfaction [1-5] on a five-point scale."):
            with self.subTest(sentence=sentence):
                self._assert_scale(sentence)

    def test_d3_points_as_a_verb_is_a_citation(self):
        for sentence in ("The criticism this model has received [1-4] points at a deeper problem.",
                         "The support this view has received [1-3] points at a consensus.",
                         "The evidence given above [1-5] points in the same direction.",
                         "The attention this approach has received [1-5] points in the same direction."):
            with self.subTest(sentence=sentence):
                self._assert_citation(sentence)

    def test_d3_control_passive_scoring_before_points_in_is_a_tally(self):
        self._assert_scale("Each domain was scored [1-3] points in the final tally.")

    def test_d_minor_study_noun_that_is_the_object_of_a_rating_verb_is_a_scale(self):
        for sentence in ("Two reviewers scored the trials [1-5] on the Jadad scale.",
                         "Assessors graded the evidence [1-4] on the GRADE scale.",
                         "Students rated the papers [1-5] on a five-point scale."):
            with self.subTest(sentence=sentence):
                self._assert_scale(sentence)


class TestRound5WrappedBibliographyAfterAContentsReferences(unittest.TestCase):
    _TOC = "Title\nContents\nIntroduction\nMethods\nReferences\n\nIntroduction\nBody [1].\nMethods\nBody two [2].\n"

    def test_f_wrapped_entries_with_the_date_on_the_next_line_are_a_bibliography(self):
        text = (self._TOC + "References\nSmith J, Jones K, Lee M, Brown A. A long title of a study that wraps onto\n"
                "the next line of the page. Lancet 2019; 393: 1-9.\nLee M, Smith J. Another long title of a "
                "study that also wraps onto the\nnext line. BMJ 2020; 1: 2.\nMethods\nOnline methods text.")
        body, removed = preprocess.trim(text)
        self.assertEqual(removed, ["References"])
        self.assertTrue(body.endswith("Body two [2]."), body[-40:])

    def test_f_contents_line_with_a_bare_year_is_not_an_entry(self):
        text = ("Title\nContents\nIntroduction\nMethods\nReferences\nAppendix A. Survey wave 2019\n\n"
                "Introduction\nBody [1].\nMethods\nBody two [2].\nReferences\n1. Smith J. A study. 2019.\n"
                "Appendix A. Survey wave 2019\nItems.")
        body, removed = preprocess.trim(text)
        self.assertEqual(removed, ["References"])
        self.assertTrue(body.endswith("Body two [2]."), body[-40:])

    def test_f_control_one_line_entries_still_count(self):
        body, removed = preprocess.trim(
            self._TOC + "References\nSmith J, Jones K. A study. Lancet 2019; 393: 1-9.\nLee M. Other. "
            "BMJ 2020; 1: 2.\nMethods\nOnline methods text.")
        self.assertEqual(removed, ["References"])
        self.assertTrue(body.endswith("Body two [2]."), body[-40:])


class TestClosedScaleTailIsLinear(unittest.TestCase):
    """The capital slot word ("on a VAS-10 scale") read a long capital run in quadratic time;
    the scale tail is scanned for every numeric group of a sentence."""

    def test_a_long_capital_run_is_read_quickly(self):
        tail = " points on " + "A" * 200_000
        start = time.perf_counter()
        self.assertIsNone(_numeric_guards._CLOSED_SCALE_TAIL_RE.match(tail))
        self.assertLess(time.perf_counter() - start, 5.0)

    def test_capital_slot_words_still_read(self):
        for tail in (" points on a VAS scale.", " on the NRS-11 scale.", " on a VAS Likert scale."):
            with self.subTest(tail=tail):
                self.assertIsNotNone(_numeric_guards._CLOSED_SCALE_TAIL_RE.match(tail))
        self.assertIsNone(_numeric_guards._CLOSED_SCALE_TAIL_RE.match(" on a V scale."))


if __name__ == "__main__":
    unittest.main()
