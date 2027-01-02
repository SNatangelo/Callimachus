#!/usr/bin/env python3
# tests/test_style.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Citation-style and style-detection tests."""
from tests._bootstrap import *  # noqa: F401,F403

class TestStyleVancouver(unittest.TestCase):
    """Heuristic checks for the Vancouver (ICMJE/AMA) style module."""

    def _run(self, entry, source_type="article"):
        from core.style.check import run_one
        return run_one("vancouver", source_type, entry)

    def test_conforming_article(self):
        r = self._run(
            "Smith AB, Jones CD. Treatment effects. J Clin Med. 2018;12(3):200-210."
            " doi:10.1000/abcd.1234"
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_authors_dotted_flagged(self):
        # APA-style dotted initials must be flagged in Vancouver
        r = self._run(
            "Smith, A. B., Jones, C. D. Treatment effects. J Clin Med. 2018;12(3):200-210."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("authors_dotted", codes)
        self.assertFalse(r["conforms"])

    def test_no_pages_is_warning_and_non_conforming(self):
        # Page range absent â†’ warning; warnings still make conforms=False
        r = self._run(
            "Smith AB. Treatment effects. J Clin Med. 2018;12(3). doi:10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_pages", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "no_pages")
        self.assertEqual(sev, "warning")
        self.assertFalse(r["conforms"])

    def test_doi_without_prefix_is_error(self):
        # Bare DOI (no "doi:" or "doi.org") must be flagged
        r = self._run(
            "Smith AB. Treatment. J Clin Med. 2018;12(3):1-5. 10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("doi_prefix", codes)

    def test_conforming_book(self):
        # Year present is sufficient to satisfy the Vancouver book heuristic
        r = self._run("Smith AB. A Good Book. Oxford University Press. 2018.", "book")
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_webpage_missing_url_is_error(self):
        r = self._run("Smith AB. A web page. Accessed 2020 Jan 1.", "webpage")
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_url", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "no_url")
        self.assertEqual(sev, "error")

    def test_conforming_webpage(self):
        r = self._run(
            "Smith AB. My Web Page. 2020. Available from: https://example.com."
            " Accessed 2020 Jan 15.",
            "webpage",
        )
        self.assertTrue(r["conforms"])

class TestStyleApa7(unittest.TestCase):
    """Heuristic checks for the APA 7th edition style module."""

    def _run(self, entry, source_type="article"):
        from core.style.check import run_one
        return run_one("apa7", source_type, entry)

    def test_conforming_article(self):
        r = self._run(
            "Smith, A. B., & Jones, C. D. (2018). Treatment effects."
            " J Clin Med, 12(3), 200-210. https://doi.org/10.1000/abcd.1234"
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_year_not_in_parens_is_error(self):
        r = self._run(
            "Smith, A. B. 2018. Treatment effects."
            " J Clin Med, 12(3), 200-210. https://doi.org/10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("year_parens", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "year_parens")
        self.assertEqual(sev, "error")
        self.assertFalse(r["conforms"])

    def test_doi_as_plain_not_url_gives_warning(self):
        # DOI present but as "doi:..." rather than "https://doi.org/..." â†’ doi_as_url warning
        r = self._run(
            "Smith, A. B. (2018). Treatment. J Clin Med, 12(3), 1-5."
            " doi:10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("doi_as_url", codes)
        self.assertFalse(r["conforms"])

    def test_missing_vol_issue_gives_warning(self):
        r = self._run(
            "Smith, A. B. (2018). Treatment effects."
            " J Clin Med, 200-210. https://doi.org/10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("vol_issue", codes)
        self.assertFalse(r["conforms"])

    def test_conforming_book(self):
        # Year in parens + dotted initials + publisher sentence at end
        r = self._run(
            "Smith, A. B. (2018). A Great Book. Academic Publisher.",
            "book",
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

class TestStyleChicago(unittest.TestCase):
    """Heuristic checks for the Chicago (author-date) style module."""

    def _run(self, entry, source_type="article"):
        from core.style.check import run_one
        return run_one("chicago", source_type, entry)

    def test_conforming_article(self):
        r = self._run(
            'Smith, John, and Carl Davis. 2018. "Treatment effects."'
            " J Clin Med 12 (3): 200-210."
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_missing_title_quotes_flagged(self):
        r = self._run(
            "Smith, John. 2018. Treatment effects. J Clin Med 12 (3): 200-210."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("title_quotes", codes)
        self.assertFalse(r["conforms"])

    def test_book_conforms_with_italics_note(self):
        # italics_unverifiable is a "note" (not verifiable from plain text) — conforms=True
        r = self._run("Smith, John. 2018. A Great Book. Chicago University Press.", "book")
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("italics_unverifiable", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "italics_unverifiable")
        self.assertEqual(sev, "note")
        self.assertTrue(r["conforms"])

    def test_conforming_webpage(self):
        r = self._run(
            "Smith, John. 2018. My Page. https://example.com."
            " Accessed January 1, 2020.",
            "webpage",
        )
        self.assertTrue(r["conforms"])

    def test_webpage_missing_accessed_flagged(self):
        r = self._run(
            "Smith, John. 2018. My Page. https://example.com.", "webpage"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_accessed", codes)
        self.assertFalse(r["conforms"])

class TestStyleMla9(unittest.TestCase):
    """Heuristic checks for the MLA 9th edition style module."""

    def _run(self, entry, source_type="article"):
        from core.style.check import run_one
        return run_one("mla9", source_type, entry)

    def test_conforming_article(self):
        r = self._run(
            'Smith, John. "Treatment effects." J Clin Med,'
            " vol. 12, no. 3, 2018, pp. 200-210."
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_missing_vol_label_is_warning(self):
        r = self._run(
            'Smith, John. "Treatment effects." J Clin Med, no. 3, 2018, pp. 1-5.'
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("vol_label", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "vol_label")
        self.assertEqual(sev, "warning")
        self.assertFalse(r["conforms"])

    def test_missing_no_label_is_warning(self):
        r = self._run(
            'Smith, John. "Treatment effects." J Clin Med, vol. 12, 2018, pp. 1-5.'
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_label", codes)
        self.assertFalse(r["conforms"])

    def test_missing_title_quotes_flagged(self):
        r = self._run(
            "Smith, John. Treatment effects. J Clin Med, vol. 12, no. 3, 2018, pp. 1-5."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("title_quotes", codes)

    def test_authors_not_at_start_flagged(self):
        # Title-first layout violates MLA "Surname, Name." opener
        r = self._run(
            '"Treatment effects." Smith, John. J Clin Med, vol. 12, no. 3, 2018.'
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("authors_format", codes)

    def test_conforming_book(self):
        r = self._run(
            "Smith, John. A Great Book. Academic Publisher, 2018.", "book"
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])


class TestStyleAma(unittest.TestCase):
    """Heuristic checks for the AMA (American Medical Association) style module."""

    def _run(self, entry, source_type="article"):
        from core.style.check import run_one
        return run_one("ama", source_type, entry)

    def test_conforming_article(self):
        r = self._run(
            "Smith AB, Jones CD. Treatment effects in clinical trials. "
            "J Clin Med. 2020;12(3):200-210. doi:10.1000/abcd.1234"
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_missing_year(self):
        r = self._run(
            "Smith AB. Treatment effects. J Clin Med. 12(3):200-210."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_year", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "no_year")
        self.assertEqual(sev, "error")
        self.assertFalse(r["conforms"])

    def test_wrong_authors_format(self):
        r = self._run(
            "Smith, A. B., Jones, C. D. Treatment effects. "
            "J Clin Med. 2020;12(3):200-210. doi:10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("authors_format", codes)
        self.assertFalse(r["conforms"])

    def test_vol_issue_pages_absent(self):
        r = self._run(
            "Smith AB. Treatment effects. J Clin Med. 2020. doi:10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("vol_issue_pages", codes)
        self.assertFalse(r["conforms"])

    def test_doi_without_doi_prefix_flagged(self):
        r = self._run(
            "Smith AB. Treatment. J Clin Med. 2020;12(3):1-5. 10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("doi_prefix", codes)
        self.assertFalse(r["conforms"])

    def test_conforming_book(self):
        r = self._run("Smith AB. A Good Book. Oxford University Press. 2018.", "book")
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_conforming_webpage(self):
        r = self._run(
            "Smith AB. My Web Page. 2020. Available from: https://example.com. "
            "Accessed 2020 Jan 15.",
            "webpage",
        )
        self.assertTrue(r["conforms"])

    def test_webpage_missing_url_is_error(self):
        r = self._run("Smith AB. A web page. Accessed 2020 Jan 1.", "webpage")
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_url", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "no_url")
        self.assertEqual(sev, "error")


class TestStyleIeee(unittest.TestCase):
    """Heuristic checks for the IEEE style module."""

    def _run(self, entry, source_type="article"):
        from core.style.check import run_one
        return run_one("ieee", source_type, entry)

    def test_conforming_article(self):
        r = self._run(
            '[1] F. Surname and G. Surname, "Article title,"'
            " J. Clin. Med., vol. 12, no. 3, pp. 200-210, Mar. 2020,"
            " doi: 10.1000/abcd.1234."
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_conforming_article_multi_initials(self):
        """IEEE authors with multiple initials (e.g. J. F. Surname) must pass."""
        r = self._run(
            '[1] J. F. Kennedy and A. B. Smith, "Title of paper,"'
            " J. Eng., vol. 5, no. 2, pp. 50-60, Jan. 2021."
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_missing_year(self):
        r = self._run(
            '[1] F. Surname, "Article title,"'
            " J. Clin. Med., vol. 12, no. 3, pp. 200-210."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_year", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "no_year")
        self.assertEqual(sev, "error")
        self.assertFalse(r["conforms"])

    def test_wrong_authors_format(self):
        r = self._run(
            '[1] Surname F, "Article title,"'
            " J. Clin. Med., vol. 12, no. 3, pp. 200-210, 2020."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("authors_format", codes)
        self.assertFalse(r["conforms"])

    def test_title_quotes_required(self):
        r = self._run(
            '[1] F. Surname, Article title,'
            " J. Clin. Med., vol. 12, no. 3, pp. 200-210, 2020."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("title_quotes", codes)
        self.assertFalse(r["conforms"])

    def test_missing_vol_label(self):
        r = self._run(
            '[1] F. Surname, "Article title,"'
            " J. Clin. Med., no. 3, pp. 200-210, 2020."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("vol_label", codes)
        self.assertFalse(r["conforms"])

    def test_missing_no_label(self):
        r = self._run(
            '[1] F. Surname, "Article title,"'
            " J. Clin. Med., vol. 12, pp. 200-210, 2020."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_label", codes)
        self.assertFalse(r["conforms"])

    def test_missing_pp_label(self):
        r = self._run(
            '[1] F. Surname, "Article title,"'
            " J. Clin. Med., vol. 12, no. 3, 2020."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("pp_label", codes)
        self.assertFalse(r["conforms"])

    def test_doi_without_prefix_flagged(self):
        r = self._run(
            '[1] F. Surname, "Article title,"'
            " J. Clin. Med., vol. 12, no. 3, pp. 200-210, 2020."
            " 10.1000/abcd.1234"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("doi_prefix", codes)
        self.assertFalse(r["conforms"])

    def test_conforming_book(self):
        r = self._run(
            "[1] A. Author, A Great Book. Academic Publisher, 2018.", "book"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("italics_unverifiable", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "italics_unverifiable")
        self.assertEqual(sev, "note")
        self.assertTrue(r["conforms"])

    def test_conforming_webpage(self):
        r = self._run(
            '[1] A. Author. "My Page." Website. Accessed Jan. 1, 2020. https://example.com.',
            "webpage",
        )
        self.assertTrue(r["conforms"])

    def test_webpage_missing_url_is_error(self):
        r = self._run(
            '[1] A. Author. "My Page." Accessed Jan. 1, 2020.', "webpage"
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_url", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "no_url")
        self.assertEqual(sev, "error")


# â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€
# Tests: pdf.py  (no real PDF needed â€" we test the quality gate and stdlib path)
# â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€

class TestStyleChicagoNb(unittest.TestCase):
    """Heuristic checks for the Chicago NB (Notes & Bibliography) style module."""

    def _run(self, entry, source_type="article"):
        from core.style.check import run_one
        return run_one("chicago_nb", source_type, entry)

    def test_conforming_article(self):
        r = self._run(
            'Arthur, W. Brian. "Competing Technologies, Increasing Returns, '
            'and Lock-In by Historical Events." The Economic Journal 99, '
            'no. 394 (1989): 116-131. https://doi.org/10.2307/2234208.'
        )
        self.assertTrue(r["conforms"])
        self.assertEqual(r["deviations"], [])

    def test_missing_title_quotes_flagged(self):
        r = self._run(
            "Arthur, W. Brian. Competing technologies. "
            "The Economic Journal 99, no. 394 (1989): 116-131."
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("title_quotes", codes)
        self.assertFalse(r["conforms"])

    def test_authors_format_flagged(self):
        r = self._run(
            'Arthur WB. "Title." Journal 99, no. 394 (1989): 116-131.'
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("authors_format", codes)

    def test_missing_vol_issue_gives_warning(self):
        r = self._run(
            'Arthur, W. Brian. "Title." The Economic Journal (1989): 116-131.'
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("vol_issue", codes)
        self.assertFalse(r["conforms"])

    def test_conforming_book(self):
        r = self._run(
            "Axelrod, Robert M. The Evolution of Cooperation. New York: Basic Books, 1984.",
            "book",
        )
        # italics_unverifiable is a "note" — conforms=True for a well-formatted book
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("italics_unverifiable", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "italics_unverifiable")
        self.assertEqual(sev, "note")
        self.assertTrue(r["conforms"])

    def test_conforming_webpage(self):
        r = self._run(
            'European Research Council. "Grants, Funding & Innovation in Research." '
            'Accessed January 21, 2026. https://erc.europa.eu/homepage.',
            "webpage",
        )
        self.assertTrue(r["conforms"])

    def test_webpage_missing_url_error(self):
        r = self._run(
            'European Research Council. "Grants." Accessed January 21, 2026.',
            "webpage",
        )
        codes = [d["code"] for d in r["deviations"]]
        self.assertIn("no_url", codes)
        sev = next(d["severity"] for d in r["deviations"] if d["code"] == "no_url")
        self.assertEqual(sev, "error")


class TestStyleDispatcher(unittest.TestCase):
    """Tests for the run_one dispatcher in core.style.check."""

    def test_unknown_style_raises_systemexit(self):
        from core.style.check import run_one
        with self.assertRaises(SystemExit):
            run_one("apa99", "article", "any entry")

    def test_result_includes_style_and_source_type(self):
        from core.style.check import run_one
        r = run_one(
            "vancouver", "article",
            "Smith AB. Treatment. J Clin Med. 2018;12(3):1-5. doi:10.1000/x",
        )
        self.assertEqual(r["style"], "vancouver")
        self.assertEqual(r["source_type"], "article")
        self.assertIn("conforms", r)
        self.assertIn("deviations", r)

    def test_all_styles_return_valid_shape(self):
        from core.style.check import run_one
        entry = "Smith AB. Test. J. 2020."
        for style in ("vancouver", "apa7", "chicago", "chicago_nb", "mla9", "ama", "ieee"):
            with self.subTest(style=style):
                r = run_one(style, "article", entry)
                self.assertIn("conforms", r)
                self.assertIsInstance(r["deviations"], list)
                self.assertEqual(r["style"], style)


# â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€
# Tests: ocr.py  (no OCR backend assumed â€" test detection and honest failure)
# â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€

class TestStyleDetect(unittest.TestCase):
    """Phase 0 helper: auto-detect the style, ask only when the guess is weak."""

    def _refs(self, entries):
        return [{"id": f"r{i}", "ref_number": i, "source_type": "article",
                 "raw_entry": e} for i, e in enumerate(entries, 1)]

    def test_numeric_entries_detected_as_vancouver(self):
        from core.style import detect
        refs = self._refs([
            "Smith AB, Jones CD. Effect of X on Y. Lancet. 2019;12(3):100-110. doi:10.1000/abc",
            "Doe EF, Roe GH. Trial of Z. N Engl J Med. 2020;8(2):44-50.",
        ])
        r = detect.detect(refs, "numeric")
        self.assertEqual(r["suggested"], "vancouver")
        self.assertEqual(r["confidence"], "high")
        self.assertEqual(r["decision"], "use")

    def test_authoryear_parens_detected_as_apa(self):
        from core.style import detect
        refs = self._refs([
            "Smith, A. B., & Jones, C. D. (2019). Effect of X. Lancet, 12(3), 100-110. https://doi.org/10.1000/abc",
            "Doe, E. F. (2020). Trial of Z. J Med, 8(2), 44-50. https://doi.org/10.1000/xyz",
        ])
        r = detect.detect(refs, "author-year")
        self.assertEqual(r["suggested"], "apa7")
        self.assertEqual(r["decision"], "use")

    def test_available_styles_read_live_from_modules(self):
        from core.style import detect
        from core.style.check import STYLES
        r = detect.detect(self._refs(["x"]), None)
        self.assertEqual(set(r["available_styles"]), STYLES)

    def test_no_references_asks(self):
        from core.style import detect
        r = detect.detect([], None)
        self.assertEqual(r["decision"], "ask")
        self.assertIsNone(r["suggested"])

    def test_chicago_nb_detected_when_numeric_with_chicago_refs(self):
        from core.style import detect
        refs = self._refs([
            'Arthur, W. Brian. "Competing Technologies, Increasing Returns, '
            'and Lock-In by Historical Events." The Economic Journal 99, '
            'no. 394 (1989): 116-131. https://doi.org/10.2307/2234208.',
            'Axelrod, Robert M. "The Evolution of Cooperation." '
            'Journal of Theoretical Politics 8, no. 2 (1996): 127-143.',
        ])
        r = detect.detect(refs, "numeric")
        # Chicago NB should be the top suggestion for Chicago-formatted
        # references when citations are numeric
        self.assertEqual(r["suggested"], "chicago_nb")

    def test_a_numbered_bibtex_plain_list_is_not_taken_for_chicago_nb(self):
        # Full names and "9(8):1735-1780", but no quoted title: LaTeX "plain",
        # which is none of the available styles. The user must be asked.
        from core.style import detect
        r = detect.detect([
            {"raw_entry": "Jacob Devlin, Ming-Wei Chang, Kenton Lee, and Kristina Toutanova. "
                          "BERT: Pre-training of deep bidirectional transformers for language "
                          "understanding. In NAACL-HLT, pages 4171-4186, 2019."},
            {"raw_entry": "Sepp Hochreiter and Juergen Schmidhuber. Long short-term memory. "
                          "Neural Computation, 9(8):1735-1780, 1997."},
        ], "numeric")
        self.assertEqual(r["decision"], "ask")

    def test_quoted_titles_alone_do_not_choose_chicago_nb(self):
        # Numbered IEEE web entries: nothing but the quotes looks like Chicago.
        from core.style import detect
        r = detect.detect(self._refs([
            '"Python documentation," python.org. [Online]. Available: https://python.org',
            '"The Rust book," rust-lang.org. Accessed: Jan. 1, 2020.',
        ]), "numeric")
        self.assertEqual(r["decision"], "ask")

    def test_a_middle_initial_is_not_a_vancouver_initial(self):
        from core.style import detect
        r = detect.detect(self._refs([
            "Diederik P. Kingma and Jimmy Ba. 2015. Adam: A method for stochastic optimization. In ICLR.",
            "Ian J. Goodfellow, Yoshua Bengio, and Aaron Courville. 2016. Deep Learning. MIT Press.",
        ]), "numeric")
        self.assertEqual(r["decision"], "ask")
        r = detect.detect(self._refs([
            "Rossi M, Bianchi G. Outcome of surgery. Lancet. 2020;395:10-9.",
            "Smith J. A history of surgery. Lancet. 2019;393:1-9.",
        ]), "numeric")
        self.assertEqual((r["suggested"], r["decision"]), ("vancouver", "use"))

    def test_chicago_nb_not_with_author_year(self):
        from core.style import detect
        refs = self._refs([
            'Arthur, W. Brian. "Competing Technologies, Increasing Returns, '
            'and Lock-In by Historical Events." The Economic Journal 99, '
            'no. 394 (1989): 116-131. https://doi.org/10.2307/2234208.',
        ])
        # When citation_mode is author-year, Chicago NB should NOT be suggested
        # (it uses numeric citations)
        r = detect.detect(refs, "author-year")
        self.assertNotEqual(r["suggested"], "chicago_nb")
