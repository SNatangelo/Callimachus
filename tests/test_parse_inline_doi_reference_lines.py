#!/usr/bin/env python3
# tests/test_parse_inline_doi_reference_lines.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Footnotes that carry "doi:" are not claims: the run refuses instead of verifying
bibliographic lines, while a sentence that cites a DOI is read as before."""
import tempfile
import time
import unittest
from pathlib import Path

from core.parse import parse_manuscript
from core.parse.citation_schemes import inline_doi

NOTES = (
    "Siegel RL, Miller KD. Cancer statistics, 2023. CA Cancer J Clin. "
    "2023;73(1):17-48. doi:10.3322/caac.21763",
    "Herbst RS, Boshoff C. The biology of lung cancer. Nature. "
    "2018;553(7689):446-454. doi:10.1038/nature25183",
)
MARKDOWN = ("# Review\n\nLung cancer remains a leading cause of death.[^1]\n\n"
            "Its biology is well understood.[^2]\n\n"
            f"[^1]: {NOTES[0]}\n\n[^2]: {NOTES[1]}\n")
LATEX = ("\\documentclass{article}\n\\begin{document}\n"
         f"Lung cancer remains a leading cause of death.\\footnote{{{NOTES[0]}}}\n"
         f"Its biology is well understood.\\footnote{{{NOTES[1]}}}\n\\end{{document}}\n")

ENTRY = "Herbst R, Boshoff C. The biology. Nature. 2018;553:446. doi:10.1000/e"


def _parse(name, text):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_text(text, encoding="utf-8")
        return parse_manuscript.parse(str(path), 1)[0]


class TestReferenceLinesAreRefused(unittest.TestCase):
    def test_footnotes_with_doi_refuse_the_manuscript(self):
        for name, text in (("m.md", MARKDOWN), ("m.tex", LATEX)):
            with self.subTest(name=name):
                with self.assertRaises(parse_manuscript.CitationMarkersLost) as caught:
                    _parse(name, text)
                self.assertIn("footnotes", str(caught.exception))

    def test_entry_openings_are_reference_lines(self):
        for line in (
            "Smith, J. (2018). The biology. Nature, 553, 446-454. doi:10.1000/x1",
            "Siegel, R. L., & Miller, K. D. (2023). Statistics. CA, 73, 17-48. doi:10.1000/x1",
            'Smith, John. "The Biology." Nature, vol. 553, 2018, pp. 446-54, doi:10.1000/x1.',
            'J. Smith, "The biology," IEEE Trans., vol. 12, pp. 45-67, Jan. 2020, doi: 10.1000/x1.',
            'J.-P. Smith, K. Lee, and M. Roy, "The biology," IEEE Trans., 2020, doi:10.1000/x1.',
            "Smith J. The biology. Cell. 2019;177(3):587-596.e9. doi:10.1000/x1",
            "Smith J. The biology. JAMA. Published online March 5, 2020. doi:10.1000/x1",
            "Smith J. The biology of cancer. Oxford University Press, 2019. doi:10.1000/x1",
            "Smith J. The biology. Nature (2018). doi:10.1000/x1",
            "Smith J. The biology. Nature. 2018;553:446-454. (doi:10.1000/x1)",
            "Smith J. The biology. bioRxiv 2020.01.01.123456; doi:10.1000/x1",
            "Smith J. The biology. PLoS One 13(4): e0195123. doi:10.1000/x1",
            "3. Smith J, Jones K, et al. The biology. Nat Med 24, 1-9 (2018). doi:10.1000/x1",
            "van der Berg H, De la Cruz M. Rivers. J Tests. 2003;3:5-9. doi:10.1000/x1",
            ", ".join(["Li Xu J"] * 30) + ". Rivers. J Tests. 2003;3:5-9. doi:10.1000/x1",
        ):
            with self.subTest(line=line):
                with self.assertRaises(inline_doi.ReferenceLinesAsClaims):
                    inline_doi.synthesize_references([ENTRY, line], "m")

    def test_sentences_that_cite_a_doi_are_kept(self):
        for sentence in (
            "Durvalumab prolonged survival, doi:10.1056/NEJMoa1709937.",
            "Mortality fell by half in 2018, doi:10.1000/x1.",
            "Pembrolizumab helped (N Engl J Med. 2016;375:1823. doi:10.1000/x1).",
            "Deaths rose from 800 (2018) to 1,234 (2020), doi:10.1000/x1.",
            "The cohort grew to 12,450 (2019) doi:10.1000/x1.",
            "Pembrolizumab improved survival in KEYNOTE-024, N Engl J Med 2016;375:1823-33, "
            "doi:10.1000/x1.",
            "The dataset was deposited on Zenodo; 2023, doi:10.5281/zenodo.1.",
            "Response was seen in 12 (30), 14 doi:10.1000/x1.",
            "- 2019, doi:10.1000/x1: the first trial showed a benefit.",
            "Approval came in 2019; 2020. doi:10.1000/x1",
            "Smith J. et al. (2020) showed that survival improved. doi:10.1000/x1",
            "Smith, Jones and Brown (2020) reported a benefit. doi:10.1000/x1",
            "Smith, J. (2020) showed a benefit. doi:10.1000/x1",
            "Citation: Smith J. A paper. J Tests. 2024;12(3):45-60. doi:10.1000/own",
            "How to cite: Smith J. A paper. J Tests. 2024;12(3):45-60. doi:10.1000/own",
            "Published as: Smith J. A paper. J Tests. 2024;12(3):45-60. doi:10.1000/own",
            "This is a preprint of Smith J. A paper. J Tests. 2024;12:4. doi:10.1000/own",
            "World Health Organization (2020). The report. doi:10.1000/x1",
            "Smith et al. 2019 reported a benefit. doi:10.1000/x1",
            "Smith J et al. 2019 showed a rate of 12. doi:10.1000/x1",
            "Hepatitis B. Vaccination fell in 2019. doi:10.1000/x1",
            "Vitamin D. Supplements failed in 2019; doi:10.1000/x1",
            "Table A. Results of the 2019 cohort. doi:10.1000/x1",
            "The WHO. Its 2019 report agrees. (doi:10.1000/x1)",
            "We used Vitamin D. Levels in 2019 were below 30. doi:10.1000/x1",
            "All were Stage IV. Median survival in 2019 was 11 months (95% CI 9-13). doi:10.1000/x1",
            "Panel A. Survival in the 2019 cohort (n = 300). doi:10.1000/x1",
            "Smith et al. RCT data from 2019 showed a hazard ratio of 0.6. doi:10.1000/x1",
        ):
            with self.subTest(sentence=sentence):
                self.assertEqual(
                    len(inline_doi.synthesize_references([ENTRY, sentence], "m")), 2)

    def test_prose_and_timelines_parse(self):
        for text in ("- 2019, doi:10.1000/x1: the first trial showed a benefit.\n"
                     "- 2020, doi:10.1000/x2: the second confirmed it.\n",
                     "Citation: Smith J. A paper. J Tests. 2024;12:4. doi:10.1000/own\n\n"
                     "Mortality fell in 2019 (doi:10.1000/x1).\n",
                     "Cite this article:\n\nSmith J. A paper. J Tests. 2024;12:4. "
                     "doi:10.1000/own\n\nMortality fell in 2019 (doi:10.1000/x1).\n"):
            with self.subTest(text=text):
                self.assertEqual(
                    _parse("m.md", "# Draft\n\n" + text)["manuscript"]["citation_mode"],
                    "inline-doi")

    def test_notes_in_apa_and_mla_style_are_refused(self):
        for note in (
            "Herbst, R. S., & Boshoff, C. (2018). The biology. Nature, 553, 446. doi:10.1000/x1",
            'Herbst, Roy. "The Biology of Lung Cancer." Nature, vol. 553, 2018, doi:10.1000/x1.',
        ):
            with self.subTest(note=note):
                with self.assertRaises(parse_manuscript.CitationMarkersLost):
                    _parse("m.md", f"# R\n\nBiology is understood.[^1][^2]\n\n[^1]: {note}\n\n"
                                    f"[^2]: {NOTES[0]}\n")

    def test_a_cite_as_label_covers_its_own_line_only(self):
        entry = "Smith J. A paper. J Tests. 2024;12(3):45-60. doi:10.1000/own"
        cited = "Mortality fell in 2019 (doi:10.1000/x1)."
        self.assertEqual(
            len(inline_doi.synthesize_references(
                ["Cite this article:", entry, cited, ENTRY], "m")), 3)
        for own in ("Cite as: https://doi.org/10.1000/own", "Cite as: the authors wish."):
            with self.subTest(own=own):
                with self.assertRaises(inline_doi.ReferenceLinesAsClaims):
                    inline_doi.synthesize_references([own, entry, ENTRY], "m")

    def test_the_rule_is_linear_on_long_lines(self):
        k = 2000
        lines = ["Smith J, " * 4000, "Smith, J. (2018)" + " " * 20000, "J. " * 6000,
                 "van " * 6000, "2020 " * 6000, "J. Smith, " * k + "x",
                 "J. Smith, " * k + "and K. Jones reported a response of 45% in 2019 (Table 2).",
                 "Smith J, " * k, "Smith, J., " * k, "Smith JA; " * k, "Li Xu J, " * k,
                 "Li Xu, J., " * k, "J. Li Xu, " * k]
        for line in lines:
            for tail in ("", " doi:10.1000/x1"):
                with self.subTest(line=line[:30], tail=tail):
                    start = time.perf_counter()
                    inline_doi.synthesize_references([line + tail], "m")
                    self.assertLess(time.perf_counter() - start, 2.0)

    def test_one_line_alone_is_read_as_prose(self):
        cited = "Durvalumab helped, doi:10.1000/a.\n\nMortality fell (doi:10.1000/b).\n\n"
        for line in (
            "We used Vitamin D. Levels in 2019 were below 30. doi:10.1000/x1",
            "All were Stage IV. Median survival in 2019 was 11 months (95% CI 9-13). "
            "doi:10.1000/x1",
            "Panel A. Survival in the 2019 cohort (n = 300). doi:10.1000/x1",
            "Smith et al. RCT data from 2019 showed a hazard ratio of 0.6. doi:10.1000/x1",
            NOTES[0],
        ):
            with self.subTest(line=line):
                result = _parse("m.md", "# Draft\n\n" + cited + line + "\n")
                self.assertEqual(result["manuscript"]["citation_mode"], "inline-doi")

    def test_two_lines_refuse_and_the_first_is_named(self):
        with self.assertRaises(inline_doi.ReferenceLinesAsClaims) as caught:
            inline_doi.synthesize_references([NOTES[1], NOTES[0]], "m")
        self.assertIn("Herbst RS", str(caught.exception))
        with self.assertRaises(inline_doi.ReferenceLinesAsClaims):
            inline_doi.synthesize_references(["- " + NOTES[0] + " - " + NOTES[1]], "m")

    def test_the_same_entry_printed_twice_is_one(self):
        self.assertEqual(
            len(inline_doi.synthesize_references([NOTES[0], "Rates fell.", NOTES[0]], "m")), 1)

    def test_prose_manuscript_still_parses(self):
        result = _parse("m.md", "# Draft\n\nMortality fell in 2019, doi:10.1000/x1.\n")
        self.assertEqual(result["manuscript"]["citation_mode"], "inline-doi")
        self.assertEqual(len(result["claims"]), 1)


if __name__ == "__main__":
    unittest.main()
