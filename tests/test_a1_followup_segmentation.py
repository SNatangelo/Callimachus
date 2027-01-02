#!/usr/bin/env python3
# tests/test_a1_followup_segmentation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A1 follow-up: sentence segmentation, layout isolation and fragment scoping.

* opener-word surnames, sentence-final abbreviations, lowercase/digit sentence
  starts after a marker;
* section headings and list items on their own lines;
* a real heading after an unterminated paragraph, wrapped lines that are not;
* the clause-closer guard of _fragment_texts has no capital-letter escape;
* a results sentence with an "-ed" verb is prose, not a table row.
"""

from __future__ import annotations

from pathlib import Path
import os
import sys
import tempfile
from unittest import mock

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import parse_manuscript
from core.parse.format_handlers import plain_text
from core.parse.manuscript_claims import _fragment_texts, MARKER_RE
from core.parse.sentence_segmentation import default_segment_sentences

_BIB = "\n\n".join(
    f"{i}. Author{i} A. Title of work number {i}. J Tests. 20{10 + i % 10};{i}:1-10."
    for i in range(1, 7))


def _claims(body: str, ext: str = "md") -> list[dict]:
    if ext == "md":
        text = f"# Test\n\n## Introduction\n\n{body}\n\n## References\n\n{_BIB}\n"
    else:
        text = f"Test\n\nIntroduction\n\n{body}\n\nReferences\n\n{_BIB}\n"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"m.{ext}"
        path.write_text(text, encoding="utf-8")
        with mock.patch.dict(os.environ, {"CITATION_VERIFIER_ALLOW_LOST_MARKERS": "1"}):
            result, _ = parse_manuscript.parse(str(path), 1, "auto")
    return result["claims"]


def _by_ref(claims):
    return {tuple(c["marker_numbers"]): c for c in claims}


class TestOpenerWordSurnames(unittest.TestCase):
    def test_opener_surname_before_et_al_or_marker_is_a_name(self):
        for text in (
            "This was shown by S. H. An et al. [3] in mice.",
            "Reported by J. In [4] and others.",
        ):
            with self.subTest(text=text[:20]):
                self.assertEqual(default_segment_sentences(text), [text])

    def test_controls_opener_after_a_non_name_still_splits(self):
        self.assertEqual(
            default_segment_sentences("Many patients are deficient in vitamin D. "
                                      "Studies [3, 4] have shown benefit."),
            ["Many patients are deficient in vitamin D.",
             "Studies [3, 4] have shown benefit."])
        self.assertEqual(
            default_segment_sentences("The drug was approved in the U.S. The trial "
                                      "enrolled 300 patients [1]."),
            ["The drug was approved in the U.S.", "The trial enrolled 300 patients [1]."])


class TestSentenceFinalAbbreviation(unittest.TestCase):
    def test_min_and_etc_before_an_opener_end_the_sentence(self):
        self.assertEqual(
            default_segment_sentences("Cells were incubated for 30 min. The "
                                      "supernatant was then removed as described [1]."),
            ["Cells were incubated for 30 min.",
             "The supernatant was then removed as described [1]."])
        self.assertEqual(
            default_segment_sentences("Adverse events included rash, fatigue, "
                                      "diarrhoea, etc. These events were reversible "
                                      "in most patients [2]."),
            ["Adverse events included rash, fatigue, diarrhoea, etc.",
             "These events were reversible in most patients [2]."])

    def test_end_to_end_claim_is_the_cited_sentence_only(self):
        claims = _by_ref(_claims(
            "Cells were incubated for 30 min. The supernatant was then removed as "
            "described [1].\nAdverse events included rash, fatigue, diarrhoea, etc. "
            "These events were reversible in most patients [2]."))
        self.assertNotIn("incubated", claims[(1,)]["sentence"])
        self.assertNotIn("diarrhoea", claims[(2,)]["sentence"])

    def test_controls_other_abbreviations_stay_protected(self):
        for text in (
            "The assay has approx. 90% sensitivity [1].",
            "As described in Ref. [3], the assay is accurate.",
            "Results are shown in Fig. 2 and were confirmed [1].",
            "Several markers (e.g. The Cancer Genome Atlas) were used [1].",
            "A dose of 5 min. 30 s was applied [1].",
        ):
            with self.subTest(text=text[:20]):
                self.assertEqual(default_segment_sentences(text), [text])

    def test_eq_parenthesis_is_not_a_citation(self):
        claims = _claims("The model is given in Eq. (3) and was validated in an "
                         "external cohort [2].")
        self.assertEqual([c["marker_numbers"] for c in claims], [[2]])


class TestLowercaseOrDigitAfterMarker(unittest.TestCase):
    def test_marker_full_stop_is_a_boundary(self):
        self.assertEqual(
            default_segment_sentences("Tumour mutational burden predicts response [1]. "
                                      "p53 mutations are frequent in smokers and were "
                                      "not predictive."),
            ["Tumour mutational burden predicts response [1].",
             "p53 mutations are frequent in smokers and were not predictive."])
        self.assertEqual(
            default_segment_sentences("Platinum doublets remain the backbone [2]. "
                                      "5-fluorouracil has no role in this setting."),
            ["Platinum doublets remain the backbone [2].",
             "5-fluorouracil has no role in this setting."])

    def test_end_to_end_claim_excludes_the_following_sentence(self):
        claims = _by_ref(_claims(
            "Tumour mutational burden predicts response [1]. p53 mutations are "
            "frequent in smokers and were not predictive."))
        self.assertNotIn("p53", claims[(1,)]["sentence"])

    def test_controls_comma_and_page_reference_do_not_split(self):
        for text in (
            "Tumour burden predicts response [1], p53 mutations were frequent.",
            "The method is described in Smith [3]. pp. 4-6 give the details.",
        ):
            with self.subTest(text=text[:20]):
                self.assertEqual(len(default_segment_sentences(text)), 1)


class TestHeadingsAndLists(unittest.TestCase):
    TXT = ("Background\nLung cancer is the leading cause of cancer death [1].\n"
           "Methods\nWe searched PubMed for randomised trials [2].")

    def test_section_heading_line_is_isolated(self):
        self.assertEqual(
            default_segment_sentences(self.TXT),
            ["Background", "Lung cancer is the leading cause of cancer death [1].",
             "Methods", "We searched PubMed for randomised trials [2]."])
        self.assertEqual(
            default_segment_sentences("Some prose here.\n2 Materials and Methods\n"
                                      "We enrolled adults [1].")[1],
            "2 Materials and Methods")

    def test_end_to_end_claims_exclude_the_headings(self):
        claims = _by_ref(_claims(self.TXT, ext="txt"))
        self.assertNotIn("Methods", claims[(1,)]["sentence"])
        self.assertNotIn("Background", claims[(1,)]["sentence"])

    def test_control_results_prose_line_is_not_a_heading(self):
        text = "Lung cancer is common [1].\nResults were mixed [3]."
        self.assertEqual(default_segment_sentences(text),
                         ["Lung cancer is common [1].", "Results were mixed [3]."])
        text = "The cohort grew in size\nResults were mixed across the study [3]."
        self.assertEqual(len(default_segment_sentences(text)), 1)

    def test_each_list_item_is_its_own_segment(self):
        text = ("Three findings stand out:\n\n"
                "- Pembrolizumab improved overall survival in PD-L1-high disease [1]\n"
                "- Nivolumab did not improve survival in the first-line setting [2]\n"
                "- Combination chemotherapy remains an option [3]")
        out = default_segment_sentences(text)
        self.assertEqual(len(out), 4, out)
        claims = _by_ref(_claims(text))
        for ref, word in ((1, "Pembrolizumab"), (2, "Nivolumab"), (3, "Combination")):
            self.assertIn(word, claims[(ref,)]["sentence"])
        self.assertNotIn("Nivolumab", claims[(1,)]["sentence"])
        self.assertNotIn("Combination", claims[(2,)]["sentence"])

    def test_wrapped_list_item_stays_in_one_segment(self):
        text = ("- Pembrolizumab improved overall survival\n  in PD-L1-high disease [1]\n"
                "* Nivolumab did not improve survival [2]")
        self.assertEqual(
            default_segment_sentences(text),
            ["- Pembrolizumab improved overall survival in PD-L1-high disease [1]",
             "* Nivolumab did not improve survival [2]"])


class TestHeadingAfterUnterminatedParagraph(unittest.TestCase):
    PARA = ("The registry results of the large multicentre cohort were summarised "
            "as shown in the overview below")

    def test_real_numbered_heading_is_isolated(self):
        out = default_segment_sentences(
            f"{self.PARA}\n2 Methods\nWe enrolled adults at three sites [1].")
        self.assertIn("2 Methods", out)
        self.assertEqual(out[-1], "We enrolled adults at three sites [1].")

    def test_wrapped_lines_stay_one_sentence(self):
        for first, second in (
            ("was confirmed in", "12 Italian centres between March and June [2]."),
            ("was reported without change in the discussion of",
             "Table 2 of the original publication and were not updated [2]."),
            ("was confirmed in", "12 Italian centres between\nMarch and June [2]."),
        ):
            with self.subTest(second=second[:12]):
                text = ("The registry results of the large multicentre cohort "
                        f"{first}\n{second}")
                self.assertEqual(len(default_segment_sentences(text)), 1)


class TestClauseCloserGuard(unittest.TestCase):
    SENT = ("The trial reported by Smith [1] Jones et al. found harm in the same "
            "older adults who were studied [2].")

    @staticmethod
    def _spans(sentence):
        return [m.span() for m in MARKER_RE.finditer(sentence)]

    def test_capitalised_word_after_a_marker_is_not_a_clause_closer(self):
        frags, applied = _fragment_texts(self.SENT, self._spans(self.SENT),
                                         exact_openers=True)
        self.assertFalse(applied)
        self.assertEqual(frags, [self.SENT, self.SENT])

    def test_control_dropped_full_stop_before_a_capital_still_closes(self):
        sentence = ("The primary source was formally introduced through a "
                    "methodological discussion [1] Internet routing is central to "
                    "the detailed comparative analysis [2].")
        frags, applied = _fragment_texts(sentence, self._spans(sentence),
                                         exact_openers=True)
        self.assertTrue(applied)
        self.assertEqual(len(frags), 2)

    def test_guard_applies_with_and_without_exact_openers(self):
        sentence = ("It has been reported [1] that the drug halves mortality in "
                    "adults, although this was not confirmed in children [2].")
        spans = self._spans(sentence)
        for exact in (False, True):
            with self.subTest(exact_openers=exact):
                self.assertEqual(
                    _fragment_texts(sentence, spans, exact_openers=exact),
                    ([sentence, sentence], False))

    def test_controls_clause_closing_markers_still_split(self):
        sentence = ("The drug lowered blood pressure in all of the older adults "
                    "studied [1], whereas it raised heart rate in all of the younger "
                    "adults studied [2].")
        frags, applied = _fragment_texts(sentence, self._spans(sentence),
                                         exact_openers=True)
        self.assertTrue(applied)
        self.assertEqual(len(frags), 2)


class TestPastTenseResultSentence(unittest.TestCase):
    SENT = ("Median PFS differed between KEYNOTE-189 [3], KEYNOTE-407 [4] and "
            "KEYNOTE-024 [5] and ranged from 6.4 to 8.8 months, with 0.56 and 0.64.")

    def test_ed_verb_makes_a_results_sentence_prose(self):
        markers = list(MARKER_RE.finditer(self.SENT))
        self.assertTrue(plain_text.reads_as_result_prose(self.SENT))
        self.assertFalse(plain_text.is_table_row(self.SENT, markers))

    def test_controls_header_participles_and_flattened_row_stay_rows(self):
        row = ("Method Dev scores Test scores BiLSTM [3] 91.2 92.1 ELMo [4] 95.7 "
               "96.0 BERT [5] 96.4 97.1")
        self.assertFalse(plain_text.reads_as_result_prose(row))
        self.assertTrue(plain_text.is_table_row(row, list(MARKER_RE.finditer(row))))
        header = ("Model adjusted pooled estimated weighted scores Smith [3] 91.2 "
                  "92.1 Jones [4] 95.7 96.0 Lee [5] 96.4 97.1 Kim [6] 90.1 91.1")
        self.assertFalse(plain_text.reads_as_result_prose(header))


class TestSegmentationFollowUpFixes(unittest.TestCase):
    PARA = ("The registry results of the large multicentre cohort were summarised "
            "including those of the national")

    def test_f4_hyphenated_modifiers_and_infrared_stay_table_rows(self):
        for row in (
            "attention-based model [3] 91.2 88.4 pre-trained model [4] 92.1 89.0 "
            "fine-tuned model [5] 93.0 90.2",
            "placebo-controlled trial [3] 91.2 88.4 double-blinded trial [4] 92.1 89.0 "
            "open-label trial [5] 93.0 90.2",
            "infrared camera [3] 91.2 88.4 infrared sensor [4] 92.1 89.0 "
            "infrared probe [5] 93.0 90.2",
        ):
            with self.subTest(row=row[:20]):
                self.assertFalse(plain_text.reads_as_result_prose(row))
                self.assertTrue(plain_text.is_table_row(row, list(MARKER_RE.finditer(row))))

    def test_f4_control_unhyphenated_ed_verb_is_still_prose(self):
        self.assertTrue(plain_text.reads_as_result_prose(
            "Median PFS differed between the two arms and ranged from 6.4 to 8.8 months."))

    def test_f16_reports_is_a_verb_and_scores_is_not(self):
        self.assertTrue(plain_text.reads_as_result_prose(
            "The pooled analysis reports 44.8% versus 27.8% for the two arms."))
        self.assertFalse(plain_text._PROSE_FINITE_VERB_RE.search("Dev scores Test scores"))

    def test_f5_single_initial_before_opener_and_bare_marker_splits(self):
        for first, second in (
            ("The model maps domain A to B.", "In [4], the authors extend it to video."),
            ("Patients received vitamins C and D.", "Studies [3, 4] have shown benefit."),
            ("Group A was compared with B.", "In [5], a similar design was used."),
            ("The effect was seen in hepatitis B and C.", "As [7] shows, it persists."),
        ):
            with self.subTest(first=first[:20]):
                self.assertEqual(default_segment_sentences(f"{first} {second}"),
                                 [first, second])

    def test_f5_controls_name_forms_stay_protected(self):
        for text in ("This was shown by S. H. An et al. [3] in mice.",
                     "This was shown by J. An et al. [3] in mice.",
                     "Reported by J. In [4] and others."):
            with self.subTest(text=text[:20]):
                self.assertEqual(default_segment_sentences(text), [text])

    def test_f8_sec_and_min_as_names_stay_protected(self):
        for text in ("The proof is in Sec. A [3] and holds generally.",
                     "It was filed by the Min. Interior [2] last year."):
            with self.subTest(text=text[:20]):
                self.assertEqual(default_segment_sentences(text), [text])

    def test_f8_controls_numbered_unit_and_etc_still_end_the_sentence(self):
        self.assertEqual(
            default_segment_sentences("It was cooled for 3 sec. The sample was then "
                                      "read at once [1]."),
            ["It was cooled for 3 sec.", "The sample was then read at once [1]."])

    def test_f6_wrapped_candidate_with_a_closing_next_line_is_one_sentence(self):
        text = f"{self.PARA}\n12 Italian centres belonging to the national\nGIMEMA network [4]."
        self.assertEqual(len(default_segment_sentences(text)), 1)

    def test_f6_control_heading_after_unterminated_paragraph_still_isolates(self):
        text = f"{self.PARA} overview below\n2 Methods\nWe enrolled adults [1]."
        self.assertIn("2 Methods", default_segment_sentences(text))

    def test_f14_one_word_wrapped_line_is_not_a_heading(self):
        out = default_segment_sentences(
            "Lung cancer rose in the first cohort [3].\nResults\nwere similar in the "
            "second cohort [4].")
        self.assertEqual(out, ["Lung cancer rose in the first cohort [3].",
                               "Results were similar in the second cohort [4]."])

    def test_f17_numbered_items_are_segments_and_keep_their_wrap(self):
        out = default_segment_sentences(
            "Three findings stand out:\n"
            "1. First item that wraps onto the\nnext line of the page [2].\n"
            "2. Second item is short [3].")
        self.assertEqual(out, ["Three findings stand out:",
                               "1. First item that wraps onto the next line of the page [2].",
                               "2. Second item is short [3]."])

    def test_f17_control_numbered_heading_stays_a_heading(self):
        out = default_segment_sentences(
            "Some prose here.\n2. Methods\nWe enrolled adults at three sites [1].")
        self.assertEqual(out, ["Some prose here.", "2. Methods",
                               "We enrolled adults at three sites [1]."])


class TestOneResultProsePredicate(unittest.TestCase):
    def test_author_year_uses_the_plain_text_predicate(self):
        from core.parse.citation_schemes import author_year as ay_scheme
        self.assertIs(ay_scheme._reads_as_result_prose, plain_text.reads_as_result_prose)

    def test_present_tense_verb_reads_as_prose_but_scores_header_does_not(self):
        self.assertTrue(plain_text.reads_as_result_prose(
            "The pooled analysis reports 44.8% versus 27.8% for the two arms "
            "(Reck et al., 2016)."))
        self.assertFalse(plain_text.reads_as_result_prose(
            "Model Dev scores Test scores with the base and the large variants "
            "91.2 92.1 95.7 96.0"))


class TestRound2SegmentationFixes(unittest.TestCase):
    """A wrapped number, a long numbered heading, list items and a
    paragraph below them, a heading above a gene token, surnames and abbreviations."""

    def test_i1_wrapped_number_ends_its_sentence(self):
        for text, first, second in (
            ("This was confirmed in a later trial [2] with a median age of\n"
             "14. The authors of [3] disagree.",
             "This was confirmed in a later trial [2] with a median age of 14.",
             "The authors of [3] disagree."),
            ("Tumour response in the whole population was assessed at week\n"
             "12. Response rates were higher with drug A [5].",
             "Tumour response in the whole population was assessed at week 12.",
             "Response rates were higher with drug A [5]."),
            ("The results of the primary analysis are shown in Table\n"
             "2. The hazard ratio favoured drug A [4].",
             "The results of the primary analysis are shown in Table 2.",
             "The hazard ratio favoured drug A [4]."),
            ("The design follows the one described in Section\n"
             "3. In [4], the authors used another design.",
             "The design follows the one described in Section 3.",
             "In [4], the authors used another design."),
            ("The primary analysis of the second randomised trial was\n"
             "65. The trial enrolled 300 patients [3].",
             "The primary analysis of the second randomised trial was 65.",
             "The trial enrolled 300 patients [3]."),
        ):
            with self.subTest(text=text[:30]):
                self.assertEqual(default_segment_sentences(text), [first, second])

    def test_i1_control_numbered_items_at_a_block_start_keep_their_number(self):
        self.assertEqual(
            default_segment_sentences("Intro text here [1].\n\n12. Response rates were "
                                      "higher with drug A [5].\n\n13. Another item [6]."),
            ["Intro text here [1].", "12. Response rates were higher with drug A [5].",
             "13. Another item [6]."])
        self.assertEqual(
            default_segment_sentences("Findings:\n1. Mortality fell [2].\n2. Morbidity fell [3]."),
            ["Findings:", "1. Mortality fell [2].", "2. Morbidity fell [3]."])

    def test_i4_long_or_marked_numbered_heading_stays_a_heading(self):
        for text, expected in (
            ("Some prose here.\n3. Results of the Primary Analysis\n"
             "The trial enrolled 300 patients [1].",
             ["Some prose here.", "3. Results of the Primary Analysis",
              "The trial enrolled 300 patients [1]."]),
            ("4. Comparison with the State of the Art\nWe compare our method with prior work [3].",
             ["4. Comparison with the State of the Art",
              "We compare our method with prior work [3]."]),
            ("Some prose here.\n2. Deep Learning for Citation Checking [3]\n"
             "We build on this work.",
             ["Some prose here.", "2. Deep Learning for Citation Checking [3]",
              "We build on this work."]),
        ):
            with self.subTest(text=text[:30]):
                self.assertEqual(default_segment_sentences(text), expected)

    def test_i4_control_wrapped_numbered_item_is_still_one_item(self):
        self.assertEqual(
            default_segment_sentences("Findings:\n1. First item is long enough to wrap onto "
                                      "the\nnext line [2]."),
            ["Findings:", "1. First item is long enough to wrap onto the next line [2]."])

    def test_i5_item_ends_where_the_paragraph_below_starts(self):
        tail = "The following paragraph says something else entirely [4]."
        for opener, items in (
            ("1.", ["1. First item is long enough [2]", "2. Second item here [3]"]),
            ("1)", ["1) first item [2]", "2) second item [3]"]),
            ("-", ["- First item [2]", "- Second item [3]"]),
        ):
            with self.subTest(opener=opener):
                self.assertEqual(
                    default_segment_sentences("Findings:\n" + "\n".join(items) + "\n" + tail),
                    ["Findings:"] + items + [tail])
        self.assertEqual(
            default_segment_sentences("Background text here [1].\n1. First item is long enough "
                                      "[2]\n2. Second item here [3]\n" + tail),
            ["Background text here [1].", "1. First item is long enough [2]",
             "2. Second item here [3]", tail])

    def test_i5_control_wrapped_item_continuation_stays_with_its_item(self):
        self.assertEqual(
            default_segment_sentences("Findings:\n- First item runs over the\nnext line [2]."),
            ["Findings:", "- First item runs over the next line [2]."])

    def test_m3_heading_before_a_gene_token_stays_separate(self):
        self.assertEqual(default_segment_sentences("Methods\np53 status was assessed by sequencing [1]."),
                         ["Methods", "p53 status was assessed by sequencing [1]."])
        self.assertEqual(
            default_segment_sentences("Mortality fell [1].\nResults\nmiR-21 expression rose [2]."),
            ["Mortality fell [1].", "Results", "miR-21 expression rose [2]."])

    def test_m3_control_lowercase_word_after_a_heading_is_a_continuation(self):
        self.assertEqual(
            default_segment_sentences("The registry results were summarised for the cohort [3].\n"
                                      "Results\nwere similar in the second cohort [4]."),
            ["The registry results were summarised for the cohort [3].",
             "Results were similar in the second cohort [4]."])

    def test_m2_an_before_a_marker_is_a_surname(self):
        for text in ("Following the approach of J. An [3], we trained the model.",
                     "S. An [3] showed a benefit."):
            with self.subTest(text=text[:20]):
                self.assertEqual(default_segment_sentences(text), [text])

    def test_m2_control_sentence_openers_still_split(self):
        self.assertEqual(default_segment_sentences("We compared A and B. In [4], the authors did the same."),
                         ["We compared A and B.", "In [4], the authors did the same."])
        self.assertEqual(default_segment_sentences("The dose was reduced by vitamin D. An [4] effect was seen."),
                         ["The dose was reduced by vitamin D.", "An [4] effect was seen."])

    def test_m6_min_and_etc_end_a_sentence_before_an_opener(self):
        self.assertEqual(
            default_segment_sentences("Cells were spun for several min. The supernatant was removed [2]."),
            ["Cells were spun for several min.", "The supernatant was removed [2]."])
        self.assertEqual(default_segment_sentences("We tested drugs, devices, Etc. The results improved [3]."),
                         ["We tested drugs, devices, Etc.", "The results improved [3]."])

    def test_m6_control_capitalised_abbreviations_stay_protected(self):
        for text in ("See Sec. A [3] for the proof of the bound.",
                     "The Min. Interior [2] reported the data in full."):
            with self.subTest(text=text[:20]):
                self.assertEqual(default_segment_sentences(text), [text])

    def test_f4_residual_computed_and_supervised_names_are_table_rows(self):
        row = ("Outcome hazard ratio events infrared imaging [3] 0.56 0.61 ultrasound imaging [4] "
               "0.64 0.70 computed tomography [5] 0.71 0.80")
        self.assertFalse(plain_text.reads_as_result_prose(row))
        self.assertTrue(plain_text.is_table_row(row, list(MARKER_RE.finditer(row))))
        for name in ("supervised", "blinded", "distilled", "unsupervised", "controlled"):
            with self.subTest(name=name):
                self.assertFalse(plain_text.reads_as_result_prose(
                    f"Model Dev Test {name} baseline [3] 71.2 70.4 other baseline [4] 82.1 81.0 "
                    "wider baseline [5] 83.0 82.2"))

    def test_f4_control_a_computed_clause_with_a_finite_verb_is_prose(self):
        self.assertTrue(plain_text.reads_as_result_prose(
            "The hazard ratio was computed for the larger cohort and reached 0.56 [3]."))
        self.assertTrue(plain_text.reads_as_result_prose(
            "Results from the distilled model improved on the larger test set [3] 0.71."))


class TestRound3WrappedListItems(unittest.TestCase):
    def test_a5a_title_case_line_before_a_lowercase_line_is_a_wrapped_item(self):
        self.assertEqual(
            default_segment_sentences(
                "Findings:\n1. The National Cancer Institute\nreported a fall in mortality [2].\n"
                "2. The World Health Organization\nreported the same [3]."),
            ["Findings:", "1. The National Cancer Institute reported a fall in mortality [2].",
             "2. The World Health Organization reported the same [3]."])
        self.assertEqual(
            default_segment_sentences(
                "Key points:\n1. Deep Learning Models\noutperform rules in most settings [2].\n"
                "2. Rules remain cheaper [3]."),
            ["Key points:", "1. Deep Learning Models outperform rules in most settings [2].",
             "2. Rules remain cheaper [3]."])

    def test_a5a_control_title_case_numbered_headings_stay_headings(self):
        for heading in ("3. Results of the Primary Analysis", "4. Comparison with the State of the Art",
                        "2. Deep Learning for Citation Checking [3]"):
            with self.subTest(heading=heading):
                out = default_segment_sentences(f"Some prose here.\n{heading}\nThe trial enrolled 300 patients [1].")
                self.assertIn(heading, out)

    def test_a5b_lowercase_start_covers_a_wrapped_article_punctuation_and_hyphens(self):
        for text, expected in (
                ("Findings:\n1. First item reports\na benefit in mortality [2].",
                 "1. First item reports a benefit in mortality [2]."),
                ("Findings:\n1. Mortality fell in the trial as reported\npreviously, and morbidity fell [2].",
                 "1. Mortality fell in the trial as reported previously, and morbidity fell [2]."),
                ("Findings:\n1. The effect was larger than reported\nwell-known trials suggest [2].",
                 "1. The effect was larger than reported well-known trials suggest [2].")):
            with self.subTest(text=text):
                self.assertEqual(default_segment_sentences(text), ["Findings:", expected])
        self.assertEqual(
            default_segment_sentences(
                "Mortality fell [1]. This is consistent with the\nResults\nsection, where the hazard ratio is given [2]."),
            ["Mortality fell [1].", "This is consistent with the Results section, where the hazard ratio is given [2]."])

    def test_a5b_gene_and_unit_tokens_are_not_lowercase_words(self):
        from core.parse.layout.labels import _starts_lowercase_word
        for token in ("p53 status", "miR-21 expression", "mRNA levels", "pH was", "cfDNA was", "let-7 family",
                      "eGFR fell", "a) first", "A trial"):
            with self.subTest(token=token):
                self.assertFalse(_starts_lowercase_word(token))
        for text in ("a benefit", "previously, and", "well-known trials", "were similar"):
            with self.subTest(text=text):
                self.assertTrue(_starts_lowercase_word(text))
        self.assertIn("Methods", default_segment_sentences("Prose here [1].\nMethods\np53 status was assessed [2]."))
        self.assertIn("Results", default_segment_sentences("Prose here [1].\nResults\nmiR-21 was higher [2]."))

    def test_a5c_bare_marker_before_a_name_is_a_wrapped_line_not_an_item_end(self):
        self.assertEqual(
            default_segment_sentences(
                "- Similar results were reported by Smith et al. [2]\nJones et al. [3] and Lee et al. [4].\n- Second item [5]"),
            ["- Similar results were reported by Smith et al. [2] Jones et al. [3] and Lee et al. [4].",
             "- Second item [5]"])
        self.assertEqual(
            default_segment_sentences(
                "- Similar results were reported in the trials of [2]\nSmith and Jones, who used drug A [3].\n- Second item [5]"),
            ["- Similar results were reported in the trials of [2] Smith and Jones, who used drug A [3].",
             "- Second item [5]"])

    def test_a5c_control_marker_before_a_sentence_opener_closes_the_item(self):
        out = default_segment_sentences("- Second item here [3]\nThe following paragraph explains it [4].")
        self.assertEqual(out[0], "- Second item here [3]")

    def test_a5d_five_word_numbered_line_before_a_closing_line_is_one_item(self):
        self.assertEqual(
            default_segment_sentences(
                "Findings:\n1. Mortality fell in the large trial\nSmith reported in JAMA [2].\n2. Second item reads fine [3]."),
            ["Findings:", "1. Mortality fell in the large trial Smith reported in JAMA [2].",
             "2. Second item reads fine [3]."])
        self.assertEqual(
            default_segment_sentences(
                "Findings:\n1. The effect was larger than reported\n(see the appendix) in two trials [2].\n"
                "2. Second item reads fine [3]."),
            ["Findings:", "1. The effect was larger than reported (see the appendix) in two trials [2].",
             "2. Second item reads fine [3]."])

    def test_a5d_accepted_fusion_of_a_lowercase_numbered_heading(self):
        # List context now decides (round 4): a lone numbered line, with no sibling n+-1 in
        # its block and no ":" lead-in, keeps its heading; the five-word relaxation applies
        # only inside a list.
        self.assertEqual(
            default_segment_sentences("Some prose here.\n3. Results of the primary analysis\nThe trial enrolled 300 patients [1]."),
            ["Some prose here.", "3. Results of the primary analysis", "The trial enrolled 300 patients [1]."])


class TestRound4ListContextAndMarkerClosedItems(unittest.TestCase):
    def test_f5a_last_item_does_not_swallow_the_next_paragraph(self):
        for text, expected in (
                ("- First item [2]\n- Second item here [3]\nPatients were then followed for a year [4].",
                 ["- First item [2]", "- Second item here [3]", "Patients were then followed for a year [4]."]),
                ("Aims:\n1. To estimate mortality [2]\n2. To compare arms [3]\nMortality was defined as death from any cause [4].",
                 ["Aims:", "1. To estimate mortality [2]", "2. To compare arms [3]",
                  "Mortality was defined as death from any cause [4]."]),
                ("Findings:\n1. First item reads fine [2]\n2. Second item reads fine [3]\nTable 2 shows the baseline data [4].",
                 ["Findings:", "1. First item reads fine [2]", "2. Second item reads fine [3]",
                  "Table 2 shows the baseline data [4]."])):
            with self.subTest(text=text):
                self.assertEqual(default_segment_sentences(text), expected)

    def test_f5a_control_name_continuations_after_a_marker_stay_joined(self):
        self.assertEqual(
            default_segment_sentences("- Similar results were reported by Smith et al. [2]\nJones et al. [3] and Lee et al. [4].\n- Second item [5]"),
            ["- Similar results were reported by Smith et al. [2] Jones et al. [3] and Lee et al. [4].", "- Second item [5]"])
        self.assertEqual(
            default_segment_sentences("- Similar results were reported in the trials of [2]\nSmith and Jones, who used drug A [3].\n- Second item [5]"),
            ["- Similar results were reported in the trials of [2] Smith and Jones, who used drug A [3].", "- Second item [5]"])

    def test_f5bc_lone_numbered_headings_stay_apart_from_the_paragraph_below(self):
        for heading, body in (
                ("2. Related Work", "van der Maaten and Hinton [5] introduced t-SNE."),
                ("3. Data Analysis", "scikit-learn was used for all models [5]."),
                ("3. Statistical Analysis", "data were analysed in R [4]."),
                ("4. Strengths and limitations of this study", "This study has several strengths [1]."),
                ("5. Implications for research and practice", "Future trials should be larger [3]."),
                ("6. Limitations of the present study and future work", "Our sample was small [3].")):
            with self.subTest(heading=heading):
                self.assertEqual(default_segment_sentences(f"Some prose here [1].\n{heading}\n{body}"),
                                 ["Some prose here [1].", heading, body])

    def test_f5bc_control_list_context_keeps_the_wrapped_item_joined(self):
        self.assertEqual(
            default_segment_sentences("Findings:\n1. The National Cancer Institute\nreported a fall in mortality [2].\n2. Second item [3]."),
            ["Findings:", "1. The National Cancer Institute reported a fall in mortality [2].", "2. Second item [3]."])
        self.assertEqual(
            default_segment_sentences("1. Mortality fell in the large trial\nSmith reported in JAMA [2].\n2. Second item reads fine [3]."),
            ["1. Mortality fell in the large trial Smith reported in JAMA [2].", "2. Second item reads fine [3]."])

    def test_f5d_bare_heading_before_a_hyphenated_lowercase_token_stays_a_heading(self):
        self.assertEqual(
            default_segment_sentences("Some prose here [1].\nResults\nbeta-blockers reduced mortality in two trials [2]."),
            ["Some prose here [1].", "Results", "beta-blockers reduced mortality in two trials [2]."])


class TestRound3HeaderParticipleAfterAMarker(unittest.TestCase):
    def test_b1_participle_right_after_a_marker_is_a_verb(self):
        sent = ("The first study [3] controlled 12.5 of 20.1 variables, the second [4] 14.2 of 20.1 "
                "and the third [5] 9.3 of 20.1.")
        self.assertTrue(plain_text.reads_as_result_prose(sent))
        self.assertFalse(plain_text.is_table_row(sent, list(MARKER_RE.finditer(sent))))

    def test_b1_control_unblinded_column_header_stays_a_table_row(self):
        row = "Study Design blinded trial [3] 0.56 unblinded trial [4] 0.64 open-label study [5] 0.71"
        self.assertFalse(plain_text.reads_as_result_prose(row))
        self.assertTrue(plain_text.is_table_row(row, list(MARKER_RE.finditer(row))))


class TestRound5ListContextNeedsAnItemShapedSibling(unittest.TestCase):
    def test_a_numbered_headings_next_to_each_other_are_not_a_list(self):
        cases = {
            "Some prose here [1].\n2. Methods\nPatients were enrolled at two centres [2].\n"
            "3. Statistical Analysis\ndata were analysed in R [4].":
                ["Some prose here [1].", "2. Methods", "Patients were enrolled at two centres [2].",
                 "3. Statistical Analysis", "data were analysed in R [4]."],
            "1. Introduction\nSome prose here [1].\n2. Background\nMore prose here [2].\n"
            "3. Results of the primary analysis\nThe trial enrolled 300 patients [1].":
                ["1. Introduction", "Some prose here [1].", "2. Background", "More prose here [2].",
                 "3. Results of the primary analysis", "The trial enrolled 300 patients [1]."],
            "1. Introduction\nSome prose here [1].\n2. Related Work\n"
            "van der Maaten and Hinton [5] introduced t-SNE.":
                ["1. Introduction", "Some prose here [1].", "2. Related Work",
                 "van der Maaten and Hinton [5] introduced t-SNE."],
            "Some prose here [1].\n4. Strengths and limitations of this study\n"
            "This study has several strengths [1].\n5. Conclusions\nThe drug works [2].":
                ["Some prose here [1].", "4. Strengths and limitations of this study",
                 "This study has several strengths [1].", "5. Conclusions", "The drug works [2]."],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(default_segment_sentences(text), expected)

    def test_a_sibling_far_away_in_the_block_is_no_list_context(self):
        text = ("1. Introduction\n" + "Some prose here [1].\n" * 40
                + "2. Statistical Analysis\ndata were analysed in R [4].")
        self.assertEqual(default_segment_sentences(text)[-2:],
                         ["2. Statistical Analysis", "data were analysed in R [4]."])

    def test_a_control_item_siblings_keep_the_wrapped_item_joined(self):
        self.assertEqual(
            default_segment_sentences("Findings:\n1. Mortality fell in the large trial\nSmith reported "
                                      "in JAMA [2].\n2. Readmissions fell [3]."),
            ["Findings:", "1. Mortality fell in the large trial Smith reported in JAMA [2].",
             "2. Readmissions fell [3]."])


class TestRound5ListContextAcrossOneBlankLine(unittest.TestCase):
    def test_g_blank_separated_items_keep_each_wrap_joined(self):
        self.assertEqual(
            default_segment_sentences(
                "Findings:\n\n1. Mortality fell in the large trial\nSmith reported in JAMA [2].\n\n"
                "2. Readmissions fell in the small trial\nJones reported in BMJ [3]."),
            ["Findings:", "1. Mortality fell in the large trial Smith reported in JAMA [2].",
             "2. Readmissions fell in the small trial Jones reported in BMJ [3]."])

    def test_g_lone_item_wrapped_before_punctuation_or_an_article_is_one_item(self):
        self.assertEqual(
            default_segment_sentences("We make one recommendation.\n1. Clinicians should monitor patients "
                                      "receiving statins\nclosely, at least monthly [2]."),
            ["We make one recommendation.",
             "1. Clinicians should monitor patients receiving statins closely, at least monthly [2]."])
        self.assertEqual(
            default_segment_sentences("We make one recommendation.\n1. Clinicians should offer\n"
                                      "a statin to all eligible patients [2]."),
            ["We make one recommendation.",
             "1. Clinicians should offer a statin to all eligible patients [2]."])

    def test_g_control_gene_hyphen_and_unit_tokens_after_a_bare_heading_stay_headings(self):
        for heading, token in (("Results", "beta-blockers reduced mortality in two trials [2]."),
                               ("Results", "mRNA levels fell in two cohorts [2]."),
                               ("Methods", "pH was measured in every sample [2].")):
            with self.subTest(token=token):
                self.assertEqual(
                    default_segment_sentences(f"Some prose here [1].\n{heading}\n{token}"),
                    ["Some prose here [1].", heading, token])


class TestRound5NameContinuationIsNotAHeadingOrASubject(unittest.TestCase):
    _AIMS = "Aims:\n1. To estimate mortality [2]\n2. To compare arms [3]\n"

    def test_f5_title_case_and_heading_after_a_marker_ended_item_is_not_fused(self):
        out = default_segment_sentences(self._AIMS + "Strengths and Limitations\nThe sample was large [4].")
        self.assertEqual(out[:3], ["Aims:", "1. To estimate mortality [2]", "2. To compare arms [3]"])
        self.assertTrue(out[3].startswith("Strengths and Limitations"), out)

    def test_f5_capitalised_subject_with_a_marker_and_an_auxiliary_is_not_fused(self):
        out = default_segment_sentences(self._AIMS + "Mortality [4] was defined as death from any cause.")
        self.assertEqual(out[:3], ["Aims:", "1. To estimate mortality [2]", "2. To compare arms [3]"])
        self.assertEqual(out[3], "Mortality [4] was defined as death from any cause.")

    def test_f5_control_real_name_continuations_still_join(self):
        from core.parse.layout import labels
        for line in ("Jones et al. [3] and Lee [4] reported", "Smith and Jones, who used",
                     "Smith and Jones [3] found", "Jones [3] found", "Jones [3]."):
            with self.subTest(line=line):
                self.assertTrue(labels._is_name_continuation(line), line)
        for line in ("Strengths and Limitations", "Mortality [4] was defined"):
            with self.subTest(line=line):
                self.assertFalse(labels._is_name_continuation(line), line)


if __name__ == "__main__":
    unittest.main()
