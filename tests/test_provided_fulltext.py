#!/usr/bin/env python3
# tests/test_provided_fulltext.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused contract tests for user-manifest full-text admission."""

from tests._bootstrap import *  # noqa: F401,F403

from pathlib import Path
from unittest import mock
import hashlib

from core.fetch.storage import content_store
from core.fetch.admission import provided_fulltext
from core.app.phases import verify as verify_phase
from core.infra.db import RunRepository
from core.resolve import user_sources


ARTICLE_DOI = "10.1234/widget.2024.7"
OTHER_DOI = "10.1234/other.2024.9"
ARTICLE_URL = "https://publisher.example/articles/widget-study"

ARTICLE_REF = {
    "id": "ref-article",
    "ref_number": 1,
    "raw_entry": (
        "Doe J. A Deterministic Study of Widget Identity. "
        "Journal of Widgets. 2024. doi:10.1234/widget.2024.7."
    ),
    "title": "A Deterministic Study of Widget Identity",
    "doi": ARTICLE_DOI,
    "pmid": None,
    "isbn": None,
    "url": ARTICLE_URL,
    "year": 2024,
    "ay_surname": "doe",
    "ay_year": 2024,
    "source_type": "article",
}

BOOK_REF = {
    "id": "ref-book",
    "ref_number": 2,
    "raw_entry": (
        "Smith A. Theoretical Physics of Widget Systems. Example Press. 1999. "
        "ISBN 0-306-40615-2."
    ),
    "title": "Theoretical Physics of Widget Systems",
    "doi": None,
    "pmid": None,
    "isbn": "0-306-40615-2",
    "url": None,
    "year": 1999,
    "ay_surname": "smith",
    "ay_year": 1999,
    "source_type": "book",
    "source_kind": "book_like",
}


def _article_html(doi: str = ARTICLE_DOI) -> str:
    body = " ".join(
        [
            "Widget identity is established through deterministic measurements and reproducible analysis."
        ]
        * 45
    )
    return f"""<!doctype html>
<html><head>
  <title>A Deterministic Study of Widget Identity</title>
  <link rel="canonical" href="{ARTICLE_URL}">
  <meta name="citation_title" content="A Deterministic Study of Widget Identity">
  <meta name="citation_author" content="Jane Doe">
  <meta name="citation_publication_date" content="2024">
  <meta name="citation_doi" content="{doi}">
</head><body><article>
  <h1>A Deterministic Study of Widget Identity</h1>
  <p>Jane Doe</p><p>{body}</p>
</article></body></html>"""


def _book_text() -> str:
    return "\n".join(
        [
            "Theoretical Physics of Widget Systems",
            "A. Smith",
            "Example Press, 1999",
            "ISBN 0-306-40615-2",
            "",
            "This book develops a deterministic account of widget systems. " * 55,
        ]
    )


class TestProvidedFulltext(unittest.TestCase):
    def test_guided_pdf_reuses_extraction_across_staging_and_admission_without_identity_reuse(self):
        from core.app.guided_fetch import _proceed_payload
        from core.gui.guided_fetch import _preflight_source_file

        other_ref = {**ARTICLE_REF, "id": "ref-other", "ref_number": 2, "doi": OTHER_DOI}
        run_dir, directory = self._make_run("pdf-reuse", [ARTICLE_REF, other_ref])
        captured = Path(self.tmp.name, "browser-capture.pdf")
        captured.write_bytes(b"%PDF-1.4\nexact captured bytes\n%%EOF\n")
        staged = Path(directory, "controlled-copy.pdf")
        text = (
            f"{ARTICLE_REF['title']}\nJane Doe\n2024\ndoi:{ARTICLE_DOI}\n"
            + "The study describes deterministic measurements and reproducible analysis. " * 80
        )
        with mock.patch.object(
            provided_fulltext.parse_extract, "extract_text",
            return_value=(text, "pdf", {"pdf_method": "pymupdf"}),
        ) as extract, mock.patch.object(
            provided_fulltext.fetch_ocr, "pdf_page_count", return_value=1,
        ):
            self.assertEqual(_preflight_source_file(str(captured), "fulltext", run_dir), "readable")
            staged.write_bytes(captured.read_bytes())
            payload, waived = _proceed_payload(
                ARTICLE_REF["id"], {"found": True, "file_path": str(staged)}, run_dir,
            )
            self.assertFalse(waived)
            self.assertEqual(payload["file_path"], str(staged))
            entry = provided_fulltext._ManifestEntry(
                1, staged, staged.name, "doi", ARTICLE_DOI,
            )
            admitted = provided_fulltext._ingest_entry(
                run_dir, dict(ARTICLE_REF), self._resolve_for(ARTICLE_REF), entry,
                park_controlled_pdf=True,
            )
            self.assertEqual(admitted["outcome"], "accepted_fulltext")
            wrong_entry = provided_fulltext._ManifestEntry(
                2, staged, staged.name, "doi", OTHER_DOI,
            )
            rejected = provided_fulltext._ingest_entry(
                run_dir, other_ref, self._resolve_for(other_ref), wrong_entry,
                park_controlled_pdf=True,
            )
            self.assertEqual(rejected["outcome"], "identity_mismatch")
            extract.assert_called_once()
            from core.shared.filesystem_paths import logical_path
            self.assertEqual(logical_path(extract.call_args.args[0]), logical_path(str(captured)))

    def setUp(self):
        self._saved_state_dir = os.environ.get("CITATION_VERIFIER_STATE_DIR")
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CITATION_VERIFIER_STATE_DIR"] = os.path.join(self.tmp.name, "state")

    def tearDown(self):
        if self._saved_state_dir is None:
            os.environ.pop("CITATION_VERIFIER_STATE_DIR", None)
        else:
            os.environ["CITATION_VERIFIER_STATE_DIR"] = self._saved_state_dir
        self.tmp.cleanup()

    def _make_run(
        self,
        name: str,
        refs: list[dict],
        *,
        claims: list[dict] | None = None,
        citations: list[dict] | None = None,
    ) -> tuple[str, str]:
        run_dir = os.path.join(self.tmp.name, "runs", name)
        repo = RunRepository.create(
            run_dir,
            run_id=name,
            input_path="manuscript.pdf",
            input_sha256="deadbeef",
            accuracy="standard",
            style=None,
            model_id=None,
            http_profile="default",
            challenge_mode="off",
            fixture_fingerprint=f"fixture-{name}",
        )
        repo.replace_parse_payload(
            claims=claims or [],
            references=[dict(ref) for ref in refs],
            citations=citations or [],
        )
        repo.close()
        directory = user_sources.ensure_user_source_dirs(run_dir)["fulltext"]
        return run_dir, directory

    @staticmethod
    def _resolve_for(ref: dict) -> dict:
        return {
            "status": "resolved",
            "via": "fixture",
            "matched_title": ref.get("title"),
            "doi": ref.get("doi"),
            # A resolved result carries the identifiers its provider observed;
            # the Library keeps only declared identifiers verified this way.
            "identifiers": {
                key: ref[key] for key in ("doi", "pmid", "isbn") if ref.get(key)
            },
            "work_type": "book" if ref.get("source_type") == "book" else "article",
            "fulltext_links": (
                [{"url": ref["url"], "content_type": "html"}]
                if ref.get("url")
                else []
            ),
        }

    def test_local_html_url_is_validated_without_network_and_catalogued(self):
        reference = dict(ARTICLE_REF, url=None)
        resolve_result = self._resolve_for(reference)
        resolve_result["fulltext_links"] = [
            {"url": ARTICLE_URL, "content_type": "html"}
        ]
        claim = {
            "id": "claim-article",
            "sentence": "Widget identity is established [1].",
            "context_window": "Widget identity is established [1].",
            "marker_raw": "[1]",
        }
        citation = {
            "claim_id": claim["id"],
            "ref_id": reference["id"],
            "ref_number": reference["ref_number"],
        }
        run_dir, directory = self._make_run(
            "url-html", [reference], claims=[claim], citations=[citation]
        )
        html_path = Path(directory, "saved-page.html")
        html_path.write_text(_article_html(), encoding="utf-8")
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"saved-page.html = url:{ARTICLE_URL}\n", encoding="utf-8"
        )

        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used")):
            results = provided_fulltext.ingest_directory(
                run_dir,
                {reference["id"]: reference},
                {reference["id"]: resolve_result},
                directory,
            )

        self.assertEqual([item["outcome"] for item in results], ["accepted_fulltext"])
        self.assertTrue(html_path.exists(), "the user's original must be copied, not moved")
        self.assertFalse(Path(directory, "[not found] saved-page.html").exists())

        repo = RunRepository.open(run_dir)
        try:
            manifest = repo.source_manifest_payload()
            repo.upsert_resolve_result(reference["id"], {
                key: value for key, value in resolve_result.items() if key != "doi"
            })
            repo.set_run_setting(
                "user_source_ingest", {"fulltext": results, "abstract": []}
            )
            self.assertEqual(
                repo.get_run_setting("user_source_ingest"),
                {"fulltext": results, "abstract": []},
            )
        finally:
            repo.close()
        self.assertEqual(len(manifest["entries"]), 1)
        self.assertEqual(manifest["entries"][0]["mapping"], "user_manifest")
        self.assertEqual(manifest["entries"][0]["origin"], "user")
        self.assertEqual(manifest["entries"][0]["supplied_by"], "user")
        self.assertEqual(manifest["entries"][0]["supplied_via"], "user_manifest")
        self.assertEqual(manifest["entries"][0]["file_format"], "html")
        self.assertEqual(manifest["entries"][0]["source_ref"], ARTICLE_URL)
        pairs = verify_phase._verify_pairs(run_dir)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0][4]["mapping"], "user_manifest")
        self.assertEqual(pairs[0][4]["origin"], "user")
        self.assertEqual(pairs[0][4]["supplied_by"], "user")
        self.assertEqual(pairs[0][4]["supplied_via"], "user_manifest")
        self.assertEqual(pairs[0][4]["file_format"], "html")
        emitted = verify_phase._emit_verify_tasks({"run_dir": run_dir, "model": "test-model"})
        self.assertEqual(emitted["created"], 1)
        repo = RunRepository.open(run_dir)
        try:
            self.assertIsNotNone(repo.get_task("verify:claim-article:ref-article:fulltext_complete"))
        finally:
            repo.close()

        snapshot = content_store.debug_snapshot(run_dir)
        parsed = snapshot["tables"]["parsed_texts"]
        library = snapshot["tables"]["library_items"]
        self.assertEqual(len(parsed), 1)
        self.assertEqual(len(library), 1)
        self.assertEqual(parsed[0]["mapping"], "user_manifest")
        self.assertEqual(parsed[0]["supplied_by"], "user")
        self.assertEqual(parsed[0]["supplied_via"], "user_manifest")
        self.assertEqual(parsed[0]["file_format"], "html")
        self.assertEqual(parsed[0]["work_id"], library[0]["work_id"])
        self.assertEqual(parsed[0]["library_item_id"], library[0]["library_item_id"])
        self.assertEqual(
            library[0]["sha256"], hashlib.sha256(html_path.read_bytes()).hexdigest(),
        )
        self.assertEqual(library[0]["supplied_by"], "user")

        cached = content_store.find_reusable_parsed_text(
            run_dir, dict(ARTICLE_REF), tiers=("fulltext",)
        )
        self.assertIsNotNone(cached)
        self.assertEqual(cached["mapping"], "user_manifest")

    def test_manifest_forced_pdf_is_accepted_and_marked_as_user_supplied(self):
        run_dir, directory = self._make_run("forced-pdf", [ARTICLE_REF])
        supplied = Path(directory, "article.pdf")
        fixture = (
            Path(__file__).parent
            / "fixtures"
            / "parse_golden"
            / "inputs"
            / "pdf_author_year_basic.pdf"
        )
        supplied.write_bytes(fixture.read_bytes())
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"article.pdf = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )
        extracted = "\n".join(
            [
                "A Deterministic Study of Widget Identity",
                "Jane Doe",
                "2024",
                f"doi:{ARTICLE_DOI}",
                "Widget identity was established by deterministic measurements. " * 80,
            ]
        )

        with mock.patch.object(
            provided_fulltext.parse_extract,
            "extract_text",
            return_value=(extracted, "pdf", {}),
        ):
            results = provided_fulltext.ingest_directory(
                run_dir,
                {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
                {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
                directory,
            )

        self.assertEqual(results[0]["outcome"], "accepted_fulltext")
        repo = RunRepository.open(run_dir)
        try:
            entry = repo.source_manifest_payload()["entries"][0]
        finally:
            repo.close()
        self.assertEqual(entry["origin"], "user")
        self.assertEqual(entry["mapping"], "user_manifest")
        self.assertEqual(entry["supplied_by"], "user")
        self.assertEqual(entry["supplied_via"], "user_manifest")
        self.assertEqual(entry["file_format"], "pdf")

    def test_conflicting_declared_doi_fails_closed_without_parsed_storage(self):
        run_dir, directory = self._make_run("doi-conflict", [ARTICLE_REF])
        Path(directory, "wrong.html").write_text(_article_html(OTHER_DOI), encoding="utf-8")
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"wrong.html = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )

        results = provided_fulltext.ingest_directory(
            run_dir,
            {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
            directory,
        )

        self.assertEqual(results[0]["outcome"], "identity_mismatch")
        self.assertEqual(len(results), 1)
        self.assertTrue(Path(directory, "wrong.html").exists())
        self.assertFalse(Path(directory, "[not found] wrong.html").exists())
        repo = RunRepository.open(run_dir)
        try:
            self.assertEqual(repo.source_manifest_payload()["entries"], [])
        finally:
            repo.close()
        snapshot = content_store.debug_snapshot(run_dir)
        self.assertEqual(snapshot["tables"]["parsed_texts"], [])
        self.assertEqual(snapshot["tables"]["library_items"], [])

    def test_isbn10_and_isbn13_map_same_whole_book_but_not_a_chapter(self):
        run_dir, directory = self._make_run("isbn-book", [BOOK_REF])
        Path(directory, "book.txt").write_text(_book_text(), encoding="utf-8")
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            "book.txt = isbn:9780306406157\n", encoding="utf-8"
        )
        results = provided_fulltext.ingest_directory(
            run_dir,
            {BOOK_REF["id"]: dict(BOOK_REF)},
            {BOOK_REF["id"]: self._resolve_for(BOOK_REF)},
            directory,
        )
        self.assertEqual(results[0]["outcome"], "accepted_fulltext")
        snapshot = content_store.debug_snapshot(run_dir)
        self.assertEqual(snapshot["tables"]["works"][0]["isbn"], "9780306406157")
        isbn_only = {
            "id": "same-edition",
            "isbn": "0-306-40615-2",
            "title": None,
            "raw_entry": None,
            "url": None,
            "doi": None,
            "pmid": None,
        }
        self.assertIsNotNone(
            content_store.find_reusable_parsed_text(
                run_dir, isbn_only, tiers=("fulltext",)
            )
        )

        chapter = dict(BOOK_REF, id="ref-chapter", source_kind="chapter_like")
        chapter_run, chapter_dir = self._make_run("isbn-chapter", [chapter])
        Path(chapter_dir, "chapter.txt").write_text(_book_text(), encoding="utf-8")
        Path(chapter_dir, provided_fulltext.INDEX_FILENAME).write_text(
            "chapter.txt = isbn:9780306406157\n", encoding="utf-8"
        )
        rejected = provided_fulltext.ingest_directory(
            chapter_run,
            {chapter["id"]: chapter},
            {chapter["id"]: self._resolve_for(chapter)},
            chapter_dir,
        )
        self.assertEqual(rejected[0]["outcome"], "needs_manual_confirmation")
        chapter_repo = RunRepository.open(chapter_run)
        try:
            self.assertEqual(chapter_repo.source_manifest_payload()["entries"], [])
        finally:
            chapter_repo.close()
        self.assertIsNone(
            content_store.find_reusable_parsed_text(
                chapter_run, chapter, tiers=("fulltext",)
            )
        )

    def test_supported_formats_come_from_registry_and_index_is_never_extracted(self):
        run_dir, directory = self._make_run("future-format", [ARTICLE_REF])
        future = Path(directory, "article.future")
        future.write_text("opaque fixture", encoding="utf-8")
        index = Path(directory, provided_fulltext.INDEX_FILENAME)
        index.write_text(f"article.future = doi:{ARTICLE_DOI}\n", encoding="utf-8")
        extracted = (
            "A Deterministic Study of Widget Identity\nJane Doe\n"
            f"doi:{ARTICLE_DOI}\n" + "Deterministic widget analysis. " * 70
        )

        with mock.patch.object(
            provided_fulltext.parse_extract,
            "supported_extensions",
            return_value=(".future", ".txt"),
        ), mock.patch.object(
            provided_fulltext.parse_extract,
            "probe_file",
            return_value={
                "declared_format": "future",
                "detected_format": "future",
            },
        ) as probe, mock.patch.object(
            provided_fulltext.parse_extract,
            "extract_text",
            return_value=(extracted, "future", {}),
        ) as extract:
            results = provided_fulltext.ingest_directory(
                run_dir,
                {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
                {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
                directory,
            )

        self.assertEqual(results[0]["outcome"], "accepted_fulltext")
        probe.assert_called_once_with(str(future))
        extract.assert_called_once()
        self.assertEqual(Path(extract.call_args.args[0]), future)
        self.assertNotEqual(Path(extract.call_args.args[0]), index)

    def test_renamed_html_is_rejected_before_text_extraction_or_storage(self):
        run_dir, directory = self._make_run("renamed-html", [ARTICLE_REF])
        disguised = Path(directory, "article.txt")
        disguised.write_text(_article_html(), encoding="utf-8")
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"article.txt = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )

        with mock.patch.object(
            provided_fulltext.parse_extract, "extract_text"
        ) as extract:
            results = provided_fulltext.ingest_directory(
                run_dir,
                {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
                {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
                directory,
            )

        extract.assert_not_called()
        self.assertEqual(results[0]["outcome"], "unreadable")
        self.assertIn("format mismatch", results[0]["error"])
        self.assertIn("content looks like html", results[0]["error"])
        repo = RunRepository.open(run_dir)
        try:
            self.assertEqual(repo.source_manifest_payload()["entries"], [])
        finally:
            repo.close()
        snapshot = content_store.debug_snapshot(run_dir)
        self.assertEqual(snapshot["tables"]["parsed_texts"], [])
        self.assertEqual(snapshot["tables"]["library_items"], [])

    def test_empty_and_corrupt_files_fail_closed_without_partial_storage(self):
        empty_run, empty_directory = self._make_run("empty-file", [ARTICLE_REF])
        Path(empty_directory, "empty.txt").write_bytes(b"")
        Path(empty_directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"empty.txt = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )
        empty = provided_fulltext.ingest_directory(
            empty_run,
            {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
            empty_directory,
        )
        self.assertEqual(empty[0]["outcome"], "unreadable")
        self.assertIn("file is empty", empty[0]["error"])

        corrupt_run, corrupt_directory = self._make_run("corrupt-file", [ARTICLE_REF])
        Path(corrupt_directory, "broken.pdf").write_bytes(
            b"%PDF-1.4\ncorrupt cross-reference table"
        )
        Path(corrupt_directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"broken.pdf = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )
        with mock.patch.object(
            provided_fulltext.parse_extract,
            "extract_text",
            side_effect=ValueError("broken cross-reference table"),
        ):
            corrupt = provided_fulltext.ingest_directory(
                corrupt_run,
                {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
                {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
                corrupt_directory,
            )
        self.assertEqual(corrupt[0]["outcome"], "unreadable")
        self.assertIn("corrupt or unreadable .pdf file", corrupt[0]["error"])

        for run_dir in (empty_run, corrupt_run):
            repo = RunRepository.open(run_dir)
            try:
                self.assertEqual(repo.source_manifest_payload()["entries"], [])
            finally:
                repo.close()
        snapshot = content_store.debug_snapshot(corrupt_run)
        self.assertEqual(snapshot["tables"]["parsed_texts"], [])
        self.assertEqual(snapshot["tables"]["library_items"], [])

    def test_exact_catalogue_hit_is_reused_without_processing_supplied_file(self):
        first_run, first_directory = self._make_run("catalogue-first", [ARTICLE_REF])
        first_text = (
            "A Deterministic Study of Widget Identity\nJane Doe\n2024\n"
            f"doi:{ARTICLE_DOI}\n" + "Deterministic widget analysis. " * 70
        )
        Path(first_directory, "first.txt").write_text(first_text, encoding="utf-8")
        Path(first_directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"first.txt = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )
        accepted = provided_fulltext.ingest_directory(
            first_run,
            {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
            first_directory,
        )
        self.assertEqual(accepted[0]["outcome"], "accepted_fulltext")
        before = content_store.debug_snapshot(first_run)

        second_run, second_directory = self._make_run("catalogue-second", [ARTICLE_REF])
        supplied = Path(second_directory, "unused.pdf")
        supplied.write_bytes(b"this is deliberately not a PDF")
        Path(second_directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"unused.pdf = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )
        with mock.patch.object(
            provided_fulltext.parse_extract, "probe_file"
        ) as probe, mock.patch.object(
            provided_fulltext.parse_extract, "extract_text"
        ) as extract:
            results = provided_fulltext.ingest_directory(
                second_run,
                {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
                {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
                second_directory,
            )

        probe.assert_not_called()
        extract.assert_not_called()
        self.assertEqual(results[0]["outcome"], "duplicate")
        self.assertEqual(results[0]["signal"], "catalogue")
        self.assertTrue(supplied.exists())

        repo = RunRepository.open(second_run)
        try:
            run_entries = repo.source_manifest_payload()["entries"]
            self.assertEqual(len(run_entries), 1)
            self.assertEqual(run_entries[0]["mapping"], "user_manifest")
            repo.set_run_setting(
                "user_source_ingest", {"fulltext": results, "abstract": []}
            )
            self.assertEqual(
                repo.get_run_setting("user_source_ingest"),
                {"fulltext": results, "abstract": []},
            )
        finally:
            repo.close()
        after = content_store.debug_snapshot(second_run)
        self.assertEqual(after, before)

    def test_manifest_entry_over_a_user_supplied_library_row_reads_confirmed_by_user(self):
        from core.report.user_source_confirmation import (
            CONFIRMED_TAG, apply_user_source_confirmation,
        )
        from core.resolve import sources

        low = {"status": "unverified", "reference_status_tag": "unverified_low_indexability",
               "tag_reason": "weak index"}
        ref_id = ARTICLE_REF["id"]

        def tagged(run):
            repo = RunRepository.open(run)
            try:
                entries = repo.source_manifest_payload()["entries"]
            finally:
                repo.close()
            return entries, apply_user_source_confirmation({ref_id: low}, entries, {}, ())[ref_id]

        text = (
            "A Deterministic Study of Widget Identity\nJane Doe\n2024\n"
            f"doi:{ARTICLE_DOI}\n" + "Deterministic widget analysis. " * 70
        )
        # An automatic fetch's Library row is never served to a manifest entry: the
        # lookup names the entry's identifier alone, so only the operator's own
        # file (attested for this reference) is reachable.
        auto_run, _ = self._make_run("auto-first", [ARTICLE_REF])
        sources.store_text(
            auto_run, dict(ARTICLE_REF), "fulltext", "webfetch", text,
            source_ref=ARTICLE_URL, mapping="cited_url", signal="url", score=1.0,
            identity_status="cited_url_reachable", library_ref=dict(ARTICLE_REF),
        )
        self.assertNotEqual(
            content_store.debug_snapshot(auto_run)["tables"]["parsed_texts"][0]["supplied_by"],
            "user",
        )
        self.assertIsNone(content_store.find_reusable_parsed_text(
            auto_run, {"doi": ARTICLE_DOI}, tiers=("fulltext",), for_materialization=True,
        ))

        # The user supplied the work in an earlier run; the Library holds their file.
        first_run, first_directory = self._make_run("user-first", [ARTICLE_REF])
        Path(first_directory, "first.txt").write_text(text, encoding="utf-8")
        Path(first_directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"first.txt = doi:{ARTICLE_DOI}\n", encoding="utf-8")
        provided_fulltext.ingest_directory(
            first_run, {ref_id: dict(ARTICLE_REF)},
            {ref_id: self._resolve_for(ARTICLE_REF)}, first_directory)
        library = content_store.debug_snapshot(first_run)

        # The user lists the same work in fulltext-index.txt in a later run.
        second_run, second_directory = self._make_run("user-second", [ARTICLE_REF])
        Path(second_directory, "mine.pdf").write_bytes(b"not read: the catalogue answers")
        Path(second_directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"mine.pdf = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )
        results = provided_fulltext.ingest_directory(
            second_run, {ref_id: dict(ARTICLE_REF)},
            {ref_id: self._resolve_for(ARTICLE_REF)}, second_directory,
        )
        self.assertEqual(results[0].get("signal"), "catalogue", results)
        entries, tag = tagged(second_run)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["supplied_by"], "user")
        self.assertEqual(entries[0]["supplied_via"], "user_manifest")
        self.assertNotIn("library_reuse", entries[0])
        self.assertNotIn("library_checked_at", entries[0])
        self.assertEqual(tag["reference_status_tag"], CONFIRMED_TAG)
        self.assertNotIn("reused", tag["tag_reason"])
        # The Library row is not relabelled by the run's confirmation.
        self.assertEqual(content_store.debug_snapshot(first_run), library)

    def test_reuse_of_a_row_the_user_supplied_reads_the_dated_reused_label(self):
        from core.report.user_source_confirmation import (
            CONFIRMED_TAG, apply_user_source_confirmation,
        )

        low = {"status": "unverified", "reference_status_tag": "unverified_low_indexability",
               "tag_reason": "weak index"}
        ref_id = ARTICLE_REF["id"]
        first_run, first_directory = self._make_run("user-first", [ARTICLE_REF])
        Path(first_directory, "first.txt").write_text(
            "A Deterministic Study of Widget Identity\nJane Doe\n2024\n"
            f"doi:{ARTICLE_DOI}\n" + "Deterministic widget analysis. " * 70, encoding="utf-8")
        Path(first_directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"first.txt = doi:{ARTICLE_DOI}\n", encoding="utf-8")
        provided_fulltext.ingest_directory(
            first_run, {ref_id: dict(ARTICLE_REF)},
            {ref_id: self._resolve_for(ARTICLE_REF)}, first_directory)
        third_run, _ = self._make_run("user-third", [ARTICLE_REF])
        from core.resolve import sources
        cached = content_store.find_reusable_parsed_text(
            third_run, dict(ARTICLE_REF), tiers=("fulltext",), for_materialization=True)
        sources.materialize_cached_text(third_run, dict(ARTICLE_REF), cached)
        repo = RunRepository.open(third_run)
        try:
            entries = repo.source_manifest_payload()["entries"]
        finally:
            repo.close()
        self.assertIs(entries[0]["library_reuse"], True)
        self.assertIn("library_user_supplied_at", entries[0])
        out = apply_user_source_confirmation({ref_id: low}, entries, {}, ())[ref_id]
        self.assertEqual(out["reference_status_tag"], CONFIRMED_TAG)
        self.assertIn("reused from Library", out["tag_reason"])

    def test_corrupt_catalogue_hit_falls_back_to_supplied_file(self):
        run, directory = self._make_run("catalogue-damaged", [ARTICLE_REF])
        cached = content_store.record_parsed_text(
            run, dict(ARTICLE_REF), "fulltext", "user", "Recognizable cached text.",
            supplied_by="user", supplied_via="user_library_review",
            source_ref="https://example.org/old", file_format="txt",
        )
        Path(cached["stored_path"]).write_bytes(b"\xff")
        supplied_text = (
            f"{ARTICLE_REF['title']}\nJane Doe\n2024\ndoi:{ARTICLE_DOI}\n"
            + "Deterministic widget analysis. " * 70
        )
        Path(directory, "fresh.txt").write_text(supplied_text, encoding="utf-8")
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"fresh.txt = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )
        result, = provided_fulltext.ingest_directory(
            run,
            {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
            directory,
        )
        self.assertEqual(result["outcome"], "accepted_fulltext")
        repo = RunRepository.open(run)
        try:
            entry, = repo.source_manifest_payload()["entries"]
        finally:
            repo.close()
        self.assertEqual(entry["supplied_via"], "user_manifest")
        self.assertEqual(Path(cached["stored_path"]).read_bytes(), b"\xff")

    def test_supplied_book_review_preserves_relation_rejection(self):
        run_dir, _directory = self._make_run("review-rejection", [BOOK_REF])
        result = provided_fulltext.ingest_task_answer(
            run_dir,
            dict(BOOK_REF),
            self._resolve_for(BOOK_REF),
            text="Book reviews\n" + "A review of the cited book. " * 200,
            origin="user",
            supplied_by="user",
            supplied_via="controlled_task_answer:review",
        )
        self.assertEqual(result["outcome"], "identity_mismatch")
        self.assertEqual(result["reason_code"], "book_review_not_cited_work")
        self.assertEqual(result["document_relation"]["decision"], "incompatible")

    def test_unindexed_file_uses_resolve_identity_and_is_catalogued(self):
        reference = dict(ARTICLE_REF, doi=None)
        resolve_result = self._resolve_for(ARTICLE_REF)
        run_dir, directory = self._make_run("unindexed-auto", [reference])
        path = Path(directory, "paper.txt")
        path.write_text(
            "A Deterministic Study of Widget Identity\nJane Doe\n"
            f"doi:{ARTICLE_DOI}\n" + "Deterministic widget analysis. " * 70,
            encoding="utf-8",
        )

        results = provided_fulltext.ingest_directory(
            run_dir, {reference["id"]: reference},
            {reference["id"]: resolve_result}, directory,
        )

        self.assertEqual(results[0]["outcome"], "accepted_fulltext")
        self.assertEqual(results[0]["signal"], "doi")
        parsed = content_store.debug_snapshot(run_dir)["tables"]["parsed_texts"]
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["mapping"], "deterministic")
        self.assertEqual(parsed[0]["supplied_via"], "user_fulltext")
        repo = RunRepository.open(run_dir)
        try:
            entry = repo.source_manifest_payload()["entries"][0]
            self.assertEqual(entry["mapping"], "deterministic")
            self.assertEqual(entry["supplied_by"], "user")
            self.assertEqual(entry["supplied_via"], "user_fulltext")
            self.assertEqual(entry["file_format"], "txt")
            self.assertNotEqual(entry["supplied_via"], "user_manifest")
        finally:
            repo.close()

    def test_unindexed_zero_match_is_renamed_without_storage(self):
        run_dir, directory = self._make_run("unindexed-zero", [ARTICLE_REF])
        path = Path(directory, "paper.txt")
        path.write_text("unrelated supplied document", encoding="utf-8")

        results = provided_fulltext.ingest_directory(
            run_dir, {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)}, directory,
        )

        self.assertEqual(results[0]["outcome"], "insufficient_identity")
        self.assertEqual(results[0]["renamed_from"], str(path))
        self.assertTrue(Path(directory, "[not found] paper.txt").exists())
        self.assertEqual(content_store.debug_snapshot(run_dir)["tables"]["parsed_texts"], [])

    def test_unindexed_top_score_tie_is_renamed_once(self):
        first = dict(ARTICLE_REF, id="first", doi=None)
        second = dict(ARTICLE_REF, id="second", doi=None)
        run_dir, directory = self._make_run("unindexed-tie", [first, second])
        path = Path(directory, "paper.txt")
        path.write_text(
            "A Deterministic Study of Widget Identity Jane Doe 2024\n"
            + "widget analysis " * 70,
            encoding="utf-8",
        )
        resolve = {
            first["id"]: self._resolve_for(first),
            second["id"]: self._resolve_for(second),
        }

        results = provided_fulltext.ingest_directory(
            run_dir, {first["id"]: first, second["id"]: second}, resolve, directory
        )
        self.assertEqual(results[0]["outcome"], "needs_manual_confirmation")
        self.assertEqual(results[0]["reason"], "top_score_tie")
        renamed = Path(directory, "[not found] paper.txt")
        self.assertTrue(renamed.exists())

        retry = provided_fulltext.ingest_directory(
            run_dir, {first["id"]: first, second["id"]: second}, resolve, directory
        )
        self.assertEqual(retry, [])
        self.assertFalse(Path(directory, "[not found] [not found] paper.txt").exists())

    def test_not_found_rename_does_not_overwrite_existing_file(self):
        run_dir, directory = self._make_run("unindexed-collision", [ARTICLE_REF])
        existing = Path(directory, "[not found] paper.txt")
        existing.write_text("existing", encoding="utf-8")
        path = Path(directory, "paper.txt")
        path.write_text("unrelated supplied document", encoding="utf-8")

        results = provided_fulltext.ingest_directory(
            run_dir, {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)}, directory,
        )

        self.assertTrue(Path(directory, "[not found] paper.txt").exists())
        self.assertTrue(Path(directory, "[not found] paper (2).txt").exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "existing")
        self.assertEqual(results[0]["file"], str(Path(directory, "[not found] paper (2).txt")))

    def test_not_found_file_is_skipped_until_user_renames_it(self):
        run_dir, directory = self._make_run("not-found-skip", [ARTICLE_REF])
        marked = Path(directory, "[not found] paper.txt")
        marked.write_text("unrelated supplied document", encoding="utf-8")

        skipped = provided_fulltext.ingest_directory(
            run_dir,
            {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
            directory,
        )

        self.assertEqual(skipped, [])
        guide = Path(directory, provided_fulltext.INDEX_FILENAME).read_text(
            encoding="utf-8"
        )
        self.assertIn("[not found] files are not retried automatically", guide)
        self.assertIn("Remove the prefix to retry", guide)
        renamed = marked.rename(Path(directory, "paper.txt"))

        retried = provided_fulltext.ingest_directory(
            run_dir,
            {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
            directory,
        )

        self.assertEqual(retried[0]["outcome"], "insufficient_identity")
        self.assertEqual(retried[0]["renamed_from"], str(renamed))

    def test_manifest_explicitly_processes_not_found_file(self):
        run_dir, directory = self._make_run("not-found-manifest", [ARTICLE_REF])
        marked = Path(directory, "[not found] paper.txt")
        marked.write_text(
            "A Deterministic Study of Widget Identity\nJane Doe\n"
            f"doi:{ARTICLE_DOI}\n"
            + "Deterministic widget analysis. " * 70,
            encoding="utf-8",
        )
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"{marked.name} = doi:{ARTICLE_DOI}\n",
            encoding="utf-8",
        )

        results = provided_fulltext.ingest_directory(
            run_dir,
            {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
            directory,
        )

        self.assertEqual(results[0]["outcome"], "accepted_fulltext")
        self.assertEqual(results[0]["signal"], "doi")
        self.assertTrue(marked.exists())

    def test_unindexed_format_mismatch_is_not_marked_not_found(self):
        run_dir, directory = self._make_run("unindexed-format-mismatch", [ARTICLE_REF])
        path = Path(directory, "paper.txt")
        path.write_text(_article_html(), encoding="utf-8")

        results = provided_fulltext.ingest_directory(
            run_dir, {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)}, directory,
        )

        self.assertEqual(results[0]["outcome"], "unreadable")
        self.assertTrue(path.exists())
        self.assertFalse(Path(directory, "[not found] paper.txt").exists())

    def test_unindexed_challenge_html_is_not_marked_not_found(self):
        run_dir, directory = self._make_run("unindexed-challenge", [ARTICLE_REF])
        path = Path(directory, "blocked.html")
        path.write_text(
            "<!doctype html><html><head><title>Just a moment</title></head>"
            "<body><p>Verifying your browser</p></body></html>",
            encoding="utf-8",
        )

        results = provided_fulltext.ingest_directory(
            run_dir, {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)}, directory,
        )

        self.assertEqual(results[0]["outcome"], "challenge_or_login_page")
        self.assertTrue(path.exists())
        self.assertFalse(Path(directory, "[not found] blocked.html").exists())

    def test_controlled_task_answer_is_gated_and_idempotent(self):
        run_dir, _directory = self._make_run("controlled-task", [ARTICLE_REF])
        resolve_result = self._resolve_for(ARTICLE_REF)
        text = "\n".join([
            "A Deterministic Study of Widget Identity",
            "Jane Doe",
            f"doi:{ARTICLE_DOI}",
            "Deterministic widget analysis establishes reproducible identity. " * 70,
        ])
        kwargs = {
            "text": text,
            "source_ref": "https://source.example/widget-copy",
            "origin": "webfetch",
            "supplied_by": "agent:codex",
            "supplied_via": "controlled_task_answer:answer-1",
        }

        first = provided_fulltext.ingest_task_answer(
            run_dir, dict(ARTICLE_REF), resolve_result, **kwargs,
        )
        second = provided_fulltext.ingest_task_answer(
            run_dir, dict(ARTICLE_REF), resolve_result, **kwargs,
        )

        self.assertEqual(first["status"], "stored")
        self.assertEqual(second["status"], "stored")
        self.assertEqual(second["outcome"], "duplicate")
        repo = RunRepository.open_readonly(run_dir)
        try:
            entries = repo.source_manifest_payload()["entries"]
        finally:
            repo.close()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["mapping"], "controlled_task_answer")
        self.assertEqual(entries[0]["supplied_by"], "agent:codex")

    def test_controlled_task_url_does_not_override_wrong_text_identity(self):
        run_dir, _directory = self._make_run("controlled-task-wrong", [ARTICLE_REF])
        wrong_text = (
            "An unrelated marine biology report about coastal ecosystems, species "
            "distribution, field sampling, and ocean chemistry. " * 20
        )

        result = provided_fulltext.ingest_task_answer(
            run_dir,
            dict(ARTICLE_REF),
            self._resolve_for(ARTICLE_REF),
            text=wrong_text,
            source_ref=ARTICLE_URL,
            origin="webfetch",
            supplied_by="agent:codex",
            supplied_via="controlled_task_answer:answer-2",
        )

        self.assertEqual(result["status"], "identity_mismatch")
        repo = RunRepository.open_readonly(run_dir)
        try:
            entries = repo.source_manifest_payload()["entries"]
        finally:
            repo.close()
        self.assertEqual(entries, [])

    def test_authenticated_guided_attestation_admits_without_identity_inference(self):
        run_dir, _directory = self._make_run("controlled-attested", [ARTICLE_REF])
        answer = dict(
            text=("An unrelated marine biology report about coastal ecosystems, species "
                  "distribution, field sampling, and ocean chemistry. " * 20),
            origin="webfetch", supplied_by="user",
            supplied_via="controlled_task_answer:answer-attested", identity_attested=True,
        )
        asked = provided_fulltext.ingest_task_answer(
            run_dir, dict(ARTICLE_REF), self._resolve_for(ARTICLE_REF), **answer)
        self.assertEqual(asked["outcome"], "identity_warning")
        result = provided_fulltext.ingest_task_answer(
            run_dir, dict(ARTICLE_REF), self._resolve_for(ARTICLE_REF),
            accepted_identity_warnings=("foreign_identifier",), **answer)
        self.assertEqual(result["outcome"], "accepted_fulltext")
        repo = RunRepository.open_readonly(run_dir)
        try:
            entry = repo.source_manifest_payload()["entries"][0]
        finally:
            repo.close()
        self.assertEqual(entry["mapping"], "operator_attested")
        self.assertEqual(entry["match_signal"], "operator_confirmation")
        self.assertEqual(entry["match_score"], 1.0)
        self.assertEqual(entry["identity_status"], "operator_attested")
        self.assertEqual(entry["supplied_by"], "user")
        self.assertEqual(entry["supplied_via"], "controlled_task_answer:answer-attested")

    def test_attestation_preserves_document_relation_and_provenance_guards(self):
        run_dir, _directory = self._make_run("attested-review", [BOOK_REF])
        result = provided_fulltext.ingest_task_answer(
            run_dir, dict(BOOK_REF), self._resolve_for(BOOK_REF),
            text="Book reviews\n" + "A review of the cited book. " * 200,
            origin="user", supplied_by="user", supplied_via="controlled_task_answer:review",
            identity_attested=True,
        )
        self.assertEqual(result["outcome"], "identity_mismatch")
        with self.assertRaises(ValueError):
            provided_fulltext.ingest_task_answer(
                run_dir, dict(BOOK_REF), self._resolve_for(BOOK_REF), text="x",
                origin="user", supplied_by="agent:codex",
                supplied_via="controlled_task_answer:no", identity_attested=True,
            )

    def test_controlled_task_rejects_weak_text_and_inline_challenge(self):
        run_dir, _directory = self._make_run("controlled-task-weak", [ARTICLE_REF])
        common = {
            "run_dir": run_dir,
            "ref": dict(ARTICLE_REF),
            "resolve_result": self._resolve_for(ARTICLE_REF),
            "origin": "webfetch",
            "supplied_by": "agent:codex",
            "supplied_via": "controlled_task_answer:answer-3",
        }

        weak = provided_fulltext.ingest_task_answer(
            **common,
            text=(
                "A Deterministic Study of Widget Identity\n"
                f"Jane Doe\ndoi:{ARTICLE_DOI}\nShort note."
            ),
        )
        challenge = provided_fulltext.ingest_task_answer(
            **common,
            text=(
                "<!doctype html><html><head><title>Just a moment</title></head>"
                "<body>Verify you are human to continue.</body></html>"
            ),
        )

        self.assertEqual(weak["status"], "quality_error")
        self.assertEqual(challenge["status"], "rejected")
        self.assertEqual(challenge["outcome"], "challenge_or_login_page")
        repo = RunRepository.open_readonly(run_dir)
        try:
            entries = repo.source_manifest_payload()["entries"]
        finally:
            repo.close()
        self.assertEqual(entries, [])

    def test_manifest_path_cannot_escape_fulltext_directory(self):
        run_dir, directory = self._make_run("path-escape", [ARTICLE_REF])
        outside = Path(directory).parent / "outside.txt"
        outside.write_text("outside", encoding="utf-8")
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            f"../outside.txt = doi:{ARTICLE_DOI}\n", encoding="utf-8"
        )

        results = provided_fulltext.ingest_directory(
            run_dir,
            {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
            {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
            directory,
        )

        self.assertEqual(results[0]["outcome"], "unreadable")
        self.assertIn("outside the full-text directory", results[0]["error"])
        self.assertEqual(content_store.debug_snapshot(run_dir)["tables"]["parsed_texts"], [])

    def test_duplicate_and_unknown_manifest_mappings_are_not_processed(self):
        run_dir, directory = self._make_run("invalid-index", [ARTICLE_REF])
        Path(directory, "one.txt").write_text("one", encoding="utf-8")
        Path(directory, "two.txt").write_text("two", encoding="utf-8")
        Path(directory, provided_fulltext.INDEX_FILENAME).write_text(
            "\n".join(
                [
                    f"one.txt = doi:{ARTICLE_DOI}",
                    f"two.txt = doi:{ARTICLE_DOI}",
                    "third.txt = issn:1234-5678",
                ]
            ),
            encoding="utf-8",
        )

        with mock.patch.object(provided_fulltext.parse_extract, "extract_text") as extract:
            results = provided_fulltext.ingest_directory(
                run_dir,
                {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
                {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)},
                directory,
            )

        extract.assert_not_called()
        self.assertTrue(all(item["outcome"] == "unreadable" for item in results))
        errors = " ".join(item["error"] for item in results)
        self.assertIn("duplicate identifier mapping", errors)
        self.assertIn("unsupported identifier scheme issn", errors)
        self.assertEqual(content_store.debug_snapshot(run_dir)["tables"]["parsed_texts"], [])

    def test_storage_provenance_cannot_override_identity_decisions(self):
        with self.assertRaisesRegex(ValueError, "identity_status"):
            provided_fulltext.fetch_store.try_store_fulltext(
                "unused-run",
                dict(ARTICLE_REF),
                self._resolve_for(ARTICLE_REF),
                "unused text",
                method="user",
                source_ref=f"doi:{ARTICLE_DOI}",
                storage_provenance={"identity_status": "forced"},
            )


if __name__ == "__main__":
    unittest.main()
