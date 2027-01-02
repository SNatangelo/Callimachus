# tests/test_pdf_identity_ensemble.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import contextlib
import io
import os
import shutil
import tempfile
import unittest

import pytest


class TestTriStateIdentity(unittest.TestCase):
    def test_dispersed_title_is_inconclusive_not_rejected(self):
        from core.resolve import sources

        ref = {
            "title": "Alpha Beta Gamma Delta Epsilon Zeta",
            "raw_entry": "Alice Smith. Alpha Beta Gamma Delta Epsilon Zeta. 2020.",
        }
        text = "Alice Smith\n" + (" filler " * 40).join(
            ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"]
        )
        probe = sources.document_identity_probe(ref, text)
        self.assertEqual(probe["decision"], "inconclusive")
        self.assertEqual(probe["reason_code"], "title_tokens_dispersed")
        self.assertFalse(probe["ok"])

    def test_title_only_in_bibliography_is_rejected(self):
        from core.resolve import sources

        ref = {"title": "Exact Expected Paper Title"}
        text = ("A different readable article. " * 300) + (
            "\nReferences\nExact Expected Paper Title"
        )
        probe = sources.document_identity_probe(ref, text)
        self.assertEqual(probe["decision"], "rejected")
        self.assertEqual(probe["reason_code"], "expected_title_only_in_bibliography")

    def test_inline_references_phrase_is_inconclusive(self):
        from core.resolve import sources

        ref = {"title": "Exact Expected Paper Title"}
        text = ("A different readable article. " * 300) + (
            " References Exact Expected Paper Title"
        )
        probe = sources.document_identity_probe(ref, text)
        self.assertEqual(probe["decision"], "inconclusive")
        self.assertFalse(probe["ok"])


class TestPDFVariants(unittest.TestCase):
    def test_pdf_fallback_warning_is_emitted_once_per_process(self):
        from core.fetch.extraction import pdf

        originals = (
            pdf._pymupdf_extract,
            pdf._pdfminer_extract,
            pdf._pdftotext_extract,
            pdf._stdlib_extract,
            pdf.check_deps,
            pdf._FALLBACK_WARNING_EMITTED,
        )
        try:
            pdf._pymupdf_extract = lambda path: "too short"
            pdf._pdfminer_extract = lambda path: "too short"
            pdf._pdftotext_extract = lambda path: None
            pdf._stdlib_extract = lambda path: "fallback"
            pdf.check_deps = lambda: {"ok": False, "pymupdf": False, "pdfminer": False, "pdftotext": False}
            pdf._FALLBACK_WARNING_EMITTED = False
            with contextlib.redirect_stderr(io.StringIO()) as captured:
                pdf.extract("unused.pdf")
                pdf.extract("unused.pdf")
            self.assertEqual(captured.getvalue().count("WARNING:"), 1)
            self.assertIn("'unused.pdf'", captured.getvalue())
        finally:
            (
                pdf._pymupdf_extract,
                pdf._pdfminer_extract,
                pdf._pdftotext_extract,
                pdf._stdlib_extract,
                pdf.check_deps,
                pdf._FALLBACK_WARNING_EMITTED,
            ) = originals

    def test_pdf_fallback_warning_does_not_imply_ocr_is_missing(self):
        from core.fetch.extraction import pdf

        originals = (
            pdf._pymupdf_extract,
            pdf._pdfminer_extract,
            pdf._pdftotext_extract,
            pdf._stdlib_extract,
            pdf.check_deps,
            pdf._FALLBACK_WARNING_EMITTED,
        )
        try:
            pdf._pymupdf_extract = lambda path: "too short"
            pdf._pdfminer_extract = lambda path: "too short"
            pdf._pdftotext_extract = lambda path: None
            pdf._stdlib_extract = lambda path: "fallback"
            pdf.check_deps = lambda: {
                "ok": True,
                "pymupdf": True,
                "pdfminer": True,
                "pdftotext": False,
            }
            pdf._FALLBACK_WARNING_EMITTED = False

            with contextlib.redirect_stderr(io.StringIO()) as captured:
                pdf.extract("sources/ocr_queue/ref7.unreadable.pdf")

            warning = captured.getvalue()
            self.assertIn("'sources/ocr_queue/ref7.unreadable.pdf'", warning)
            self.assertIn("does not indicate that OCR is missing", warning)
            self.assertIn("eligible OCR is handled separately", warning)
            self.assertNotIn("OCR may be required", warning)
        finally:
            (
                pdf._pymupdf_extract,
                pdf._pdfminer_extract,
                pdf._pdftotext_extract,
                pdf._stdlib_extract,
                pdf.check_deps,
                pdf._FALLBACK_WARNING_EMITTED,
            ) = originals

    def test_candidate_provider_controls_stored_origin(self):
        from core.fetch.storage.fetch_store import origin_for_method

        self.assertEqual(
            origin_for_method(
                "metadata",
                {"via": "crossref_metadata"},
                {"provider": "neurips_search"},
            ),
            "neurips",
        )

    def test_parser_rejection_is_not_definitive_when_another_parser_is_inconclusive(self):
        from core.fetch.queue import _aggregate_parser_identity

        initial = {
            "status": "identity_mismatch",
            "reason": "front matter identified another document",
        }
        aggregated = _aggregate_parser_identity(initial, [{
            "method": "pdfminer",
            "quality_ok": True,
            "identity_status": "identity_inconclusive",
        }])
        self.assertEqual(aggregated["status"], "identity_inconclusive")
        self.assertEqual(aggregated["reason_code"], "parser_identity_inconclusive")

    def test_extract_variants_keeps_low_quality_and_confirmable_parser(self):
        from core.fetch.extraction import pdf

        originals = (
            pdf._pymupdf_extract,
            pdf._pdfminer_extract,
            pdf._pdftotext_extract,
        )
        try:
            pdf._pymupdf_extract = lambda path: "header noise"
            pdf._pdfminer_extract = lambda path: (
                "Exact Expected Paper Title\nAlice Smith\n"
                + ("This is readable scholarly body text with methods and results. " * 30)
            )
            pdf._pdftotext_extract = lambda path: None
            variants = pdf.extract_variants("unused.pdf")
        finally:
            (
                pdf._pymupdf_extract,
                pdf._pdfminer_extract,
                pdf._pdftotext_extract,
            ) = originals
        self.assertEqual([row["method"] for row in variants[:3]], [
            "pymupdf", "pdfminer", "pdftotext"
        ])
        self.assertFalse(variants[0]["quality_ok"])
        self.assertTrue(variants[1]["quality_ok"])
        self.assertGreater(variants[1]["quality_metrics"]["word_tokens"], 50)

    def test_pymupdf_native_errors_are_silenced(self):
        from core.fetch.extraction import pymupdf_layout

        calls = []
        fake_fitz = type("FakeFitz", (), {
            "TOOLS": type("Tools", (), {
                "mupdf_display_errors": staticmethod(calls.append),
            })(),
        })()

        pymupdf_layout._silence_pymupdf_native_errors(fake_fitz)

        self.assertEqual(calls, [False])

    @pytest.mark.usefixtures("unknown_work")
    def test_fetch_retries_alternate_parser_after_inconclusive_identity(self):
        import core.fetch.service as fetch
        import core.fetch.extraction.pdf as pdf

        ref = {
            "id": "ref-ensemble", "ref_number": 1,
            "doi": "10.1234/ensemble",
            "title": "Alpha Beta Gamma Delta Epsilon Zeta",
            "raw_entry": "Alice Smith. Alpha Beta Gamma Delta Epsilon Zeta. 2020.",
            "source_type": "article",
        }
        resolved = {
            "status": "resolved", "oa_status": "open", "fulltext_exists": True,
            "matched_title": "Alpha Beta Gamma Delta Epsilon Zeta",
        }
        run = tempfile.mkdtemp(prefix="cv-pdf-ensemble-")
        old = (
            fetch._provider_registry.candidate_items,
            fetch._fetch_url,
            pdf.extract,
            pdf.extract_variants,
        )
        try:
            fetch._provider_registry.candidate_items = lambda *args, **kwargs: [{
                "method": "fixture", "url": "https://example.org/paper.pdf", "kind": "pdf"
            }]
            fetch._fetch_url = lambda url, **kwargs: {
                "status": 200, "body": b"%PDF fixture", "content_type": "application/pdf", "url": url
            }
            dispersed = "Alice Smith\n" + (" filler " * 40).join(
                ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta"]
            ) + (" readable methods and results body text " * 50)
            confirmed = (
                "Alpha Beta Gamma Delta Epsilon Zeta\nAlice Smith\n"
                + ("This readable paper reports methods and results. " * 60)
            )
            pdf.extract = lambda path: (dispersed, "pymupdf")
            pdf.extract_variants = lambda path: [
                {"method": "pymupdf", "text": dispersed, "quality_ok": True,
                 "quality_metrics": {"chars": len(dispersed)}, "error": None},
                {"method": "pdfminer", "text": confirmed, "quality_ok": True,
                 "quality_metrics": {"chars": len(confirmed)}, "error": None},
            ]
            result = fetch.fetch_fulltext(ref, run, resolved)
            self.assertEqual(result["status"], "stored")
            self.assertEqual(result["extract_method"], "pdfminer")
            self.assertTrue(result["parser_disagreement"])
        finally:
            (
                fetch._provider_registry.candidate_items,
                fetch._fetch_url,
                pdf.extract,
                pdf.extract_variants,
            ) = old
            shutil.rmtree(run, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
