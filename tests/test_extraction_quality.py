# tests/test_extraction_quality.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
from pathlib import Path
from unittest import mock

from core.fetch.extraction import ancillary_documents, pdf


def _clean_text() -> str:
    return ("This is readable scholarly prose with methods, results, and discussion. " * 45)


def _garbled_text() -> str:
    header = "Convolutional Sequence to Sequence Learning"
    body = "the " + ("token" + (" " * 14) + "value ") * 65
    return "\n".join([header] * 6 + [body])


class ExtractionQualityTests(unittest.TestCase):
    @staticmethod
    def _repository_cover_sheet() -> str:
        return (
            "Example article\n"
            "Citation for published version (APA): Smith (2020). Example article.\n"
            "Document status and date: Published 2020.\n"
            "Please check the document version of this publication.\n"
            + "Repository access and copyright policy details. " * 60
            + "\nGeneral rights\nTake down policy\n"
            "Contact the repository if this document breaches copyright.\n"
            "Download date: 27 Aug. 2026\n"
        )

    def test_material_issue_detects_repository_cover_sheet_only(self):
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(self._repository_cover_sheet()),
            "repository_cover_sheet_only",
        )

    def test_material_issue_keeps_article_after_repository_cover_sheet(self):
        article = (
            "\nAbstract\nThis study reports methods, results, and discussion. "
            + "Substantive article body and experimental evidence. " * 100
        )
        self.assertIsNone(
            ancillary_documents.fulltext_material_issue(self._repository_cover_sheet() + article)
        )

    def test_material_issue_detects_review_of_uncited_book(self):
        text = "Book reviews\n223\n" + "This volume is discussed by the reviewer. " * 80
        ref = {
            "title": "The Story of the Human Body",
            "raw_entry": "Lieberman. The Story of the Human Body. 2013.",
        }
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text, ref),
            "book_review_not_cited_work",
        )

    def test_material_issue_keeps_explicitly_cited_book_review(self):
        text = "Book reviews\n223\n" + "This volume is discussed by the reviewer. " * 80
        ref = {
            "title": "Review of The Story of the Human Body",
            "raw_entry": "Jones. Book review of The Story of the Human Body. 2014.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_keeps_explicit_review_of_citation(self):
        text = "Book reviews\n223\n" + "This volume is discussed by the reviewer. " * 80
        ref = {
            "title": "Review of The Story of the Human Body",
            "raw_entry": "Jones. Review of The Story of the Human Body. 2014.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_detects_german_review_of_uncited_work(self):
        text = "Rezension über: The Story of the Human Body\n" + (
            "Der Rezensent bespricht dieses Buch eingehend. " * 80
        )
        ref = {
            "title": "The Story of the Human Body",
            "raw_entry": "Lieberman. The Story of the Human Body. 2013.",
        }
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text, ref),
            "book_review_not_cited_work",
        )

    def test_material_issue_keeps_explicitly_cited_german_review(self):
        text = "Rezension über: The Story of the Human Body\n" + (
            "Der Rezensent bespricht dieses Buch eingehend. " * 80
        )
        ref = {
            "title": "Rezension über The Story of the Human Body",
            "raw_entry": (
                "Jones. Rezension über The Story of the Human Body. 2014."
            ),
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_detects_german_review_with_byline_prefix(self):
        text = "Gotthard, Axel: Rezension über: Luca Scholz\n" + (
            "Der Rezensent bespricht dieses Buch eingehend. " * 80
        )
        ref = {
            "title": "Luca Scholz",
            "raw_entry": "Scholz. Luca Scholz. 2020.",
        }
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text, ref),
            "book_review_not_cited_work",
        )

    def test_material_issue_keeps_explicitly_cited_german_review_with_byline_prefix(self):
        text = "Gotthard, Axel: Rezension über: Luca Scholz\n" + (
            "Der Rezensent bespricht dieses Buch eingehend. " * 80
        )
        ref = {
            "title": "Rezension über Luca Scholz",
            "raw_entry": "Gotthard. Rezension über Luca Scholz. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_keeps_systematic_review(self):
        text = "Systematic review\n" + "This review reports its methods and results. " * 80
        ref = {
            "title": "A systematic review of treatment outcomes",
            "raw_entry": "Smith. A systematic review of treatment outcomes. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_detects_supplementary_information_for_uncited_article(self):
        text = (
            "SUPPLEMENTARY INFORMATION\n"
            "Supplementary Information for A controlled trial\n"
            + "Additional methods and tables are reported here. " * 80
        )
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text, ref),
            "supplementary_information_not_cited_work",
        )

    def test_material_issue_detects_split_supplementary_information_relation(self):
        text = (
            "SUPPLEMENTARY INFORMATION\n"
            "Supplementary Information for\n"
            "A controlled trial\n"
            + "Additional methods and tables are reported here. " * 80
        )
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text, ref),
            "supplementary_information_not_cited_work",
        )

    def test_material_issue_detects_supplementary_methods_heading(self):
        text = (
            "Supplementary methods\n"
            "A controlled trial\n"
            + "Additional methods and tables are reported here. " * 80
        )
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text, ref),
            "supplementary_information_not_cited_work",
        )

    def test_material_issue_detects_supplementary_material_heading(self):
        text = "Supplementary Material:\n" + (
            "Additional methods and tables are reported here. " * 80
        )
        ref = {
            "title": "BERT: Pre-training of Deep Bidirectional Transformers",
            "raw_entry": "Devlin. BERT: Pre-training of Deep Bidirectional Transformers. 2019.",
        }
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text, ref),
            "supplementary_information_not_cited_work",
        )

    def test_material_issue_detects_reviewed_by_with_isbn_book_signature(self):
        text = (
            "The Story of the Human Body\n"
            "United Nations Conference, Geneva and New York, 2020, 247 pp. ISBN: 978-0-1234-5678-9\n"
            "Reviewed by: Jane Reviewer\n"
            + "This volume is discussed by the reviewer. " * 80
        )
        ref = {
            "title": "The Story of the Human Body",
            "raw_entry": "Lieberman. The Story of the Human Body. 2013.",
        }
        self.assertEqual(ancillary_documents.fulltext_material_issue(text, ref), "book_review_not_cited_work")

    def test_material_issue_keeps_reviewed_by_without_book_signature(self):
        text = "Reviewed by: Jane Reviewer\n" + "This article reports methods and results. " * 80
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_detects_republished_review_signature(self):
        text = (
            "A history of medicine, 2006Reviewer: Stuart Hannabuss\n"
            + "The reviewer discusses this volume and its arguments. " * 80
            + "\nThis review was originally published in the journal.\n"
        )
        ref = {
            "title": "A history of medicine",
            "raw_entry": "Smith. A history of medicine. 2020.",
        }
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text, ref), "book_review_not_cited_work"
        )

    def test_material_issue_keeps_republished_review_when_cited(self):
        text = (
            "A history of medicine, 2006Reviewer: Stuart Hannabuss\n"
            + "The reviewer discusses this volume and its arguments. " * 80
            + "\nThis review was originally published in the journal.\n"
        )
        ref = {
            "title": "Review of A history of medicine",
            "raw_entry": "Jones. Review of A history of medicine. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_detects_access_verification_shell(self):
        text = (
            "Account and help information. " * 100
            + "Thank you for your patience while we verify access. "
            "If you are in Reader mode please exit and log into your Times account, "
            "or subscribe for all of The Times."
        )
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text),
            "access_verification_shell_not_cited_work",
        )

    def test_material_issue_keeps_article_with_isolated_access_marker(self):
        text = "Reader mode improves access to this article. " * 100
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text))

    def test_material_issue_detects_paginated_viewer_first_page(self):
        text = (
            "Previous 1 / 9 Next\nNormal view\n"
            + "This is the rendered first page of a report. " * 80
            + "\nSelect target paragraph3\nSave\n"
        )
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(text), "paginated_viewer_first_page_only"
        )

    def test_material_issue_keeps_viewer_marker_without_complete_signature(self):
        text = "Previous 1 / 9 Next\nNormal view\n" + "Article body. " * 100
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text))

    def test_material_issue_keeps_cisa_intro_inconclusive(self):
        text = (
            "Cybersecurity and Infrastructure Security Agency\n"
            "This page provides guidance and links to the CISA fact sheet.\n"
            + "CISA supports critical infrastructure partners. " * 80
        )
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text))

    def test_material_issue_keeps_explicitly_cited_supplementary_information(self):
        text = (
            "SUPPLEMENTARY INFORMATION\n"
            "Supplementary Information for A controlled trial\n"
            + "Additional methods and tables are reported here. " * 80
        )
        ref = {
            "title": "Supplementary Information for A controlled trial",
            "raw_entry": "Smith. Supplementary Information for A controlled trial. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_keeps_explicitly_cited_supplementary_material(self):
        text = "Supplementary Material:\n" + (
            "Additional methods and tables are reported here. " * 80
        )
        ref = {
            "title": "Supplementary Material for BERT",
            "raw_entry": "Devlin. Supplementary Material for BERT. 2019.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_keeps_article_that_mentions_supplement_later(self):
        text = (
            "A controlled trial\nAbstract\n"
            + "The supplementary information is available with this article. " * 80
        )
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_keeps_article_that_mentions_supplementary_material_later(self):
        text = (
            "BERT: Pre-training of Deep Bidirectional Transformers\nAbstract\n"
            + "The supplementary material is available with this article. " * 80
        )
        ref = {
            "title": "BERT: Pre-training of Deep Bidirectional Transformers",
            "raw_entry": "Devlin. BERT: Pre-training of Deep Bidirectional Transformers. 2019.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_keeps_supplementary_methods_after_long_collapsed_body_line(self):
        text = (
            "A controlled trial\n"
            + ("This article reports methods and results. " * 100)
            + "\nSupplementary methods\n"
            + "Further primary article discussion. " * 80
        )
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_keeps_supplementary_methods_after_abstract(self):
        text = (
            "A controlled trial\nAbstract\n"
            + "This article reports methods and results. " * 20
            + "\nSupplementary methods\n"
            + "Further primary article discussion. " * 80
        )
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(text, ref))

    def test_material_issue_does_not_accept_supplementary_methods_prefix(self):
        # Only the whole "Supplementary Methods" heading names a supplement;
        # a line that merely starts like it does not.
        body = (
            "Supplementary Methodsdology for A controlled trial\n"
            + "The article reports its methods and results. " * 80
        )
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(body, ref))
        # A document opening with the "Supplementary Information" heading is a
        # supplement on that heading alone (Nature covers carry no "for" line).
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(
                "SUPPLEMENTARY INFORMATION\n" + body, ref
            ),
            "supplementary_information_not_cited_work",
        )

    def test_material_issue_does_not_accept_singular_supplementary_method(self):
        # Only the whole "Supplementary Methods" heading names a supplement;
        # a line that merely starts like it does not.
        body = (
            "Supplementary Method for A controlled trial\n"
            + "The article reports its methods and results. " * 80
        )
        ref = {
            "title": "A controlled trial",
            "raw_entry": "Smith. A controlled trial. 2020.",
        }
        self.assertIsNone(ancillary_documents.fulltext_material_issue(body, ref))
        # A document opening with the "Supplementary Information" heading is a
        # supplement on that heading alone (Nature covers carry no "for" line).
        self.assertEqual(
            ancillary_documents.fulltext_material_issue(
                "SUPPLEMENTARY INFORMATION\n" + body, ref
            ),
            "supplementary_information_not_cited_work",
        )

    def test_structure_flags_garbled(self):
        flags = pdf.structure_flags(_garbled_text())
        self.assertIn("repeated_line", flags)
        self.assertIn("whitespace_bloat", flags)

    def test_structure_flags_clean(self):
        self.assertEqual(pdf.structure_flags(_clean_text()), [])

    def test_repeated_table_row_on_one_page_is_not_a_running_header(self):
        row = "WSJ only, discriminative training result"
        text = "\n".join([row] * 6 + [_clean_text()])
        self.assertNotIn("repeated_line", pdf.structure_flags(text + "\f" + _clean_text()))

    def test_repeated_line_on_distinct_pages_is_flagged(self):
        header = "Convolutional Sequence to Sequence Learning"
        text = "\f".join(f"{header}\n{_clean_text()}" for _ in range(6))
        self.assertIn("repeated_line", pdf.structure_flags(text))

    def test_structure_flags_fragmented_lines(self):
        text = "\n".join(["word"] * 300)
        self.assertIn("fragmented_lines", pdf.structure_flags(text))

    def test_repeated_line_ignores_cid_formula(self):
        text = "\n".join(["(t (cid:0) k (cid:0) 1)"] * 9)
        self.assertNotIn("repeated_line", pdf.structure_flags(text))

    def test_pdftotext_is_asked_for_utf8(self):
        # Xpdf, shipped with Git for Windows, writes Latin-1 unless told otherwise.
        text = "Muñoz J, Müller K. Étude núm. 4."

        def xpdf(command, **_kwargs):
            encoding = "utf-8" if command[command.index("-enc") + 1] == "UTF-8" else "latin-1"
            Path(command[-1]).write_bytes(text.encode(encoding))

        with (
            mock.patch.object(pdf.shutil, "which", return_value="pdftotext"),
            mock.patch.object(pdf.subprocess, "run", side_effect=xpdf),
        ):
            self.assertEqual(pdf._pdftotext_extract("unused.pdf"), text)

    def test_extract_with_quality_prefers_clean(self):
        with (
            mock.patch.object(pdf, "_pymupdf_extract", side_effect=ImportError("missing")),
            mock.patch.object(pdf, "_pdfminer_extract", return_value=_garbled_text()),
            mock.patch.object(pdf, "_pdftotext_extract", return_value=_clean_text()),
        ):
            text, method, flags = pdf.extract_with_quality("unused.pdf")
        self.assertEqual(text, _clean_text())
        self.assertEqual(method, "pdftotext")
        self.assertEqual(flags, [])

    def test_extract_with_quality_all_flagged(self):
        garbled = _garbled_text()
        with (
            mock.patch.object(pdf, "_pymupdf_extract", return_value=garbled),
            mock.patch.object(pdf, "_pdfminer_extract", return_value=garbled),
            mock.patch.object(pdf, "_pdftotext_extract", return_value=garbled),
        ):
            text, method, flags = pdf.extract_with_quality("unused.pdf")
        self.assertEqual(text, garbled)
        self.assertEqual(method, "pymupdf")
        self.assertTrue(flags)

    def test_extract_with_quality_audit_records_selection_without_text(self):
        clean = _clean_text()
        variants = [
            {
                "method": "pymupdf", "text": clean, "quality_ok": True,
                "quality_metrics": pdf._quality_metrics(clean),
                "structure_flags": [], "error": None,
            },
            {
                "method": "pdfminer", "text": clean + " other", "quality_ok": True,
                "quality_metrics": pdf._quality_metrics(clean + " other"),
                "structure_flags": [], "error": None,
            },
        ]
        with mock.patch.object(pdf, "extract_variants", return_value=variants):
            text, method, flags, audit = pdf.extract_with_quality_audit("unused.pdf")
        self.assertEqual(text, clean)
        self.assertEqual(method, "pymupdf")
        self.assertEqual(flags, [])
        self.assertEqual(audit["selected_method"], "pymupdf")
        self.assertNotIn("text", audit["candidates"][0])

    def test_manuscript_extractor_threads_variant_audit_metadata(self):
        from core.parse.extractors.pdf import _pdf_text

        audit = {
            "selected_method": "pymupdf",
            "selected_quality_ok": True,
            "selection_rule": "fewest_structure_flags_then_backend_order",
            "candidates": [],
        }
        with mock.patch.object(
            pdf,
            "extract_with_quality_audit",
            return_value=(_clean_text(), "pymupdf", [], audit),
        ):
            text, meta = _pdf_text("unused.pdf")
        self.assertEqual(text, _clean_text())
        self.assertEqual(meta["pdf_method"], "pymupdf")
        self.assertEqual(meta["pdf_variant_audit"], audit)

if __name__ == "__main__":
    unittest.main()
