# tests/test_guided_user_source_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A user-supplied Guided Fetch source confirms identity, but not silently: a
file that names another work, or one that would replace a text the program
matched, is stored only when the user explicitly accepts the warning, and the
stored text records what was accepted (B4-01, B4-04, B4b-01, B4b-02, B4b-06,
B4b-07)."""
from __future__ import annotations

from tests._bootstrap import *  # noqa: F401,F403

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import tests.test_provided_fulltext as pf
from tests.test_parse_golden import _write_docx
from core.fetch.admission import identity_warnings, opening_identity, provided_fulltext
from core.fetch.storage import content_store
from core.infra.db import RunRepository
from core.resolve import sources, user_sources

ARTICLE_REF = pf.ARTICLE_REF
ARTICLE_DOI = pf.ARTICLE_DOI
OTHER_DOI = pf.OTHER_DOI
BODY = "The study describes deterministic measurements and reproducible analysis. " * 80
RIGHT_TEXT = f"{ARTICLE_REF['title']}\nJane Doe\n2024\ndoi:{ARTICLE_DOI}\n" + BODY
OTHER_WORK_TEXT = "Another Study of Gadgets\nRichard Roe\n2018\n" f"doi:{OTHER_DOI}\n" + BODY
FOREIGN = identity_warnings.FOREIGN_IDENTIFIER
REPLACES = identity_warnings.REPLACES_MATCHED_TEXT
FABRICATED = identity_warnings.SUSPECTED_FABRICATED
NO_IDENTITY_TEXT = "Working notes by Doe on measurement.\n" + BODY
# The cited work, identified by title, author and year; the only DOI names a source
# it cites, in a bibliography past the front matter.
BIBLIOGRAPHY_DOI_TEXT = (
    f"{ARTICLE_REF['title']}\nJane Doe\n2024\n" + BODY * 3
    + f"\nReferences\n1. Roe R. Another Study of Gadgets. 2018. doi:{OTHER_DOI}\n"
)


def _attested(run_dir, ref, resolve, **answer):
    return provided_fulltext.ingest_task_answer(
        run_dir, dict(ref), resolve, origin="webfetch", supplied_by="user",
        supplied_via="controlled_task_answer:guided", identity_attested=True, **answer,
    )


def _entries(run_dir):
    repo = RunRepository.open_readonly(run_dir)
    try:
        return repo.source_manifest_payload()["entries"]
    finally:
        repo.close()


def _note(*codes):
    return "text supplied by the user; " + "; ".join(
        f"{identity_warnings.WARNINGS[code]}, accepted by the user" for code in codes
    )


class _WarningAssertions:
    def assert_warns(self, result, *codes):
        self.assertEqual(result["outcome"], "identity_warning", result)
        self.assertEqual(result["warnings"], list(codes), result)
        for code in codes:
            self.assertIn(identity_warnings.WARNINGS[code], result["reason"])


class GuidedUserSourceIdentity(_WarningAssertions, unittest.TestCase):
    setUp = pf.TestProvidedFulltext.setUp
    tearDown = pf.TestProvidedFulltext.tearDown
    _make_run = pf.TestProvidedFulltext._make_run
    _resolve_for = staticmethod(pf.TestProvidedFulltext._resolve_for)

    def _run(self, name):
        run_dir, directory = self._make_run(name, [ARTICLE_REF])
        return run_dir, directory, self._resolve_for(ARTICLE_REF)

    # B4-01 / B4b-01: the printed identifier of another work is never waived
    # silently: the user must accept it, in every format.
    def _foreign_answer(self, kind, directory):
        if kind == "text":
            return {"text": OTHER_WORK_TEXT}, None
        if kind == "txt":
            path = Path(directory, "supplied.txt")
            path.write_text(OTHER_WORK_TEXT, encoding="utf-8")
            return {"file_path": str(path)}, None
        if kind == "docx":
            path = Path(directory, "supplied.docx")
            _write_docx(path, OTHER_WORK_TEXT.split("\n"))
            return {"file_path": str(path)}, None
        if kind == "html":
            path = Path(directory, "supplied.html")
            path.write_text(pf._article_html(OTHER_DOI), encoding="utf-8")
            return {"file_path": str(path)}, None
        path = Path(directory, "supplied.pdf")
        path.write_bytes(b"%PDF-1.4\nsupplied bytes\n%%EOF\n")
        return {"file_path": str(path)}, (
            mock.patch.object(
                provided_fulltext.parse_extract, "extract_text",
                return_value=(OTHER_WORK_TEXT, "pdf", {"pdf_method": "pymupdf"}),
            ),
            mock.patch.object(provided_fulltext.fetch_ocr, "pdf_page_count", return_value=1),
        )

    def _foreign(self, kind, **accepted):
        run_dir, directory, resolve = self._run(f"{kind}-other-doi-{bool(accepted)}")
        answer, patches = self._foreign_answer(kind, directory)
        if patches is None:
            return run_dir, _attested(run_dir, ARTICLE_REF, resolve, **answer, **accepted)
        with patches[0], patches[1]:
            return run_dir, _attested(run_dir, ARTICLE_REF, resolve, **answer, **accepted)

    def test_source_naming_another_work_needs_the_users_acceptance(self):
        for kind in ("text", "txt", "docx", "html", "pdf"):
            with self.subTest(kind=kind):
                run_dir, result = self._foreign(kind)
                self.assert_warns(result, FOREIGN)
                self.assertEqual(_entries(run_dir), [])

    def test_accepted_source_naming_another_work_is_stored_with_the_warning(self):
        for kind in ("text", "txt", "docx", "html", "pdf"):
            with self.subTest(kind=kind):
                run_dir, result = self._foreign(kind, accepted_identity_warnings=(FOREIGN,))
                self.assertEqual(result["outcome"], "accepted_fulltext", result)
                (entry,) = _entries(run_dir)
                self.assertEqual(entry["identity_status"], "operator_attested")
                self.assertEqual(entry["accepted_identity_warnings"], FOREIGN)
                self.assertEqual(entry["identity_note"], _note(FOREIGN))
                self.assertIn("differs from the cited one, accepted by the user",
                              entry["identity_note"])

    # A later run would reuse a Library text as the cited work, without the warning.
    def _reusable(self, run_dir, ref=ARTICLE_REF, tier="fulltext"):
        return content_store.find_reusable_parsed_text(
            run_dir, dict(ref), tiers=(tier,), resolve_result=self._resolve_for(ref),
            for_materialization=True,
        )

    def test_accepted_warned_text_stays_out_of_the_library(self):
        for kind in ("text", "pdf"):
            with self.subTest(kind=kind):
                run_dir, result = self._foreign(kind, accepted_identity_warnings=(FOREIGN,))
                self.assertEqual(result["outcome"], "accepted_fulltext", result)
                (entry,) = _entries(run_dir)
                self.assertEqual(entry["library_skip_reason"], "identity_warning_accepted")
                self.assertNotIn("library_item_id", entry)
                next_run, _d, _r = self._run(f"{kind}-next-run")
                self.assertFalse(self._reusable(next_run))

    def test_unwarned_user_text_still_enters_the_library(self):
        run_dir, _d, resolve = self._run("text-no-warning-library")
        result = _attested(run_dir, ARTICLE_REF, resolve, text=NO_IDENTITY_TEXT)
        self.assertEqual(result["outcome"], "accepted_fulltext", result)
        (entry,) = _entries(run_dir)
        self.assertIsNone(entry.get("library_skip_reason"))
        next_run, _d, _r = self._run("text-no-warning-next-run")
        self.assertTrue(self._reusable(next_run))

    def test_accepting_another_warning_does_not_cover_a_foreign_identifier(self):
        run_dir, result = self._foreign("text", accepted_identity_warnings=(REPLACES,))
        self.assert_warns(result, FOREIGN)
        self.assertEqual(_entries(run_dir), [])

    # The user's file still confirms identity when nothing contradicts it (B4b-06 wording).
    def test_unidentified_user_text_is_accepted_as_text_supplied_by_the_user(self):
        run_dir, _d, resolve = self._run("text-no-identity")
        result = _attested(run_dir, ARTICLE_REF, resolve, text=NO_IDENTITY_TEXT)
        self.assertEqual(result["outcome"], "accepted_fulltext")
        (entry,) = _entries(run_dir)
        self.assertEqual(entry["identity_status"], "operator_attested")
        self.assertEqual(entry["identity_note"], "text supplied by the user")
        self.assertIsNone(entry.get("accepted_identity_warnings"))

    # B4-04: a text the program matched is never replaced without a warning.
    def _program_text(self, run_dir, resolve, ref=ARTICLE_REF):
        stored = provided_fulltext.ingest_task_answer(
            run_dir, dict(ref), resolve, text=RIGHT_TEXT, origin="webfetch",
            supplied_by="operator:local-operator-unattested",
            supplied_via="controlled_task_answer:ordinary",
        )
        self.assertEqual(stored["outcome"], "accepted_fulltext")
        return _entries(run_dir)

    def test_user_text_does_not_silently_replace_a_program_matched_text(self):
        run_dir, _d, resolve = self._run("replace-unchecked")
        before = self._program_text(run_dir, resolve)
        result = _attested(run_dir, ARTICLE_REF, resolve, text=NO_IDENTITY_TEXT)
        self.assert_warns(result, REPLACES)
        self.assertEqual(_entries(run_dir), before)

    def test_user_file_does_not_silently_replace_a_program_matched_text(self):
        run_dir, directory, resolve = self._run("replace-unchecked-file")
        before = self._program_text(run_dir, resolve)
        path = Path(directory, "supplied.txt")
        path.write_text(NO_IDENTITY_TEXT, encoding="utf-8")
        result = _attested(run_dir, ARTICLE_REF, resolve, file_path=str(path))
        self.assert_warns(result, REPLACES)
        self.assertEqual(_entries(run_dir), before)

    def test_even_a_corroborated_user_text_asks_before_replacing(self):
        # The rule is "not without a warning", whatever the replacement holds.
        run_dir, _d, resolve = self._run("replace-corroborated")
        before = self._program_text(run_dir, resolve)
        better = RIGHT_TEXT + "Supplementary discussion of the deterministic analysis. " * 20
        result = _attested(run_dir, ARTICLE_REF, resolve, text=better)
        self.assert_warns(result, REPLACES)
        self.assertEqual(_entries(run_dir), before)

    def test_accepted_replacement_is_stored_and_reported_as_accepted(self):
        run_dir, _d, resolve = self._run("replace-accepted")
        self._program_text(run_dir, resolve)
        result = _attested(run_dir, ARTICLE_REF, resolve, text=NO_IDENTITY_TEXT,
                           accepted_identity_warnings=(REPLACES,))
        self.assertEqual(result["outcome"], "accepted_fulltext", result)
        (entry,) = [e for e in _entries(run_dir) if e["tier"] == "fulltext"]
        self.assertEqual(entry["identity_status"], "operator_attested")
        self.assertEqual(entry["accepted_identity_warnings"], REPLACES)
        self.assertEqual(entry["identity_note"], _note(REPLACES))

    def test_replacement_gets_no_user_certified_exemption_from_its_url(self):
        # The answer's URL is provenance: a cited arXiv route must not vouch for
        # an unidentified text that would replace the program's text.
        arxiv_url = "https://arxiv.org/abs/2401.01234"
        ref = dict(ARTICLE_REF, url=arxiv_url,
                   raw_entry=ARTICLE_REF.get("raw_entry", "") + " " + arxiv_url)
        run_dir, _d = self._make_run("replace-arxiv-route", [ref])
        resolve = self._resolve_for(ref)
        before = self._program_text(run_dir, resolve, ref)
        result = _attested(run_dir, ref, resolve, text=NO_IDENTITY_TEXT, source_ref=arxiv_url)
        self.assert_warns(result, REPLACES)
        self.assertEqual(_entries(run_dir), before)

    def test_replacement_is_not_identified_by_a_cited_route(self):
        # ACL Anthology and arXiv routes confirm identity from the URL; on a
        # replacement the URL is the user's claim, so it never decides identity.
        other = "Another Study of Gadgets\nRichard Roe\n2018\n" + BODY
        same_author = "Another Study of Gadgets\nJane Doe\n2018\n" + BODY
        title_in_body = (other + "\nWe extend the earlier work "
                         f"{ARTICLE_REF['title']} in several ways.\n" + BODY)
        dispersed = ("Identity of Gadgets: A Study\nWidget Benchmarks Under "
                     "Deterministic Load\nJane Doe\n2018\n" + BODY)
        cases = (("text", {"text": other}), ("blank", {"text": NO_IDENTITY_TEXT}),
                 ("file", {"file_path": "supplied.txt"}),
                 ("same-author", {"text": same_author}),
                 ("title-in-body", {"text": title_in_body}),
                 ("dispersed-title", {"text": dispersed}))
        routes = (("acl", "https://aclanthology.org/2020.acl-main.123/"),
                  ("arxiv", "https://arxiv.org/abs/2401.01234"))
        for (route, url), (case, answer) in ((r, c) for r in routes for c in cases):
            with self.subTest(route=route, case=case):
                ref = dict(ARTICLE_REF, url=url,
                           raw_entry=ARTICLE_REF.get("raw_entry", "") + " " + url)
                run_dir, directory = self._make_run(f"replace-{route}-{case}", [ref])
                resolve = self._resolve_for(ref)
                before = self._program_text(run_dir, resolve, ref)
                if "file_path" in answer:
                    path = Path(directory, answer["file_path"])
                    path.write_text(other, encoding="utf-8")
                    answer = {"file_path": str(path)}
                result = _attested(run_dir, ref, resolve, source_ref=url, **answer)
                # Without the author's name these also open as another work.
                unnamed = case in {"text", "file", "title-in-body"}
                self.assert_warns(result, *((FOREIGN, REPLACES) if unnamed else (REPLACES,)))
                self.assertEqual(_entries(run_dir), before)

    def test_a_doi_in_the_bibliography_is_not_a_foreign_identifier(self):
        run_dir, directory, resolve = self._run("replace-bibliography-doi")
        self._program_text(run_dir, resolve)
        path = Path(directory, "supplied.txt")
        path.write_text(BIBLIOGRAPHY_DOI_TEXT, encoding="utf-8")
        result = _attested(run_dir, ARTICLE_REF, resolve, file_path=str(path))
        self.assert_warns(result, REPLACES)

    def test_file_answer_rejection_keeps_the_store_reason(self):
        run_dir, directory, resolve = self._run("store-reason")
        path = Path(directory, "supplied.txt")
        path.write_text(NO_IDENTITY_TEXT, encoding="utf-8")
        relation = {"decision": "incompatible", "reason_code": "book_review_not_cited_work",
                    "reason": "retrieved text is a book-review section, not the cited work itself"}
        with mock.patch.object(provided_fulltext.fetch_store, "document_relation_probe",
                               return_value=relation):
            result = _attested(run_dir, ARTICLE_REF, resolve, file_path=str(path))
        self.assertEqual(result["outcome"], "identity_mismatch")
        self.assertEqual(result["reason"], relation["reason"])

    # B4b-07: an unrecognised file in the user folder is recorded, not a crash.
    def test_unresolved_user_files_round_trip_through_the_ingest_audit(self):
        first = dict(ARTICLE_REF, id="first", doi=None)
        second = dict(ARTICLE_REF, id="second", doi=None)
        run_dir, directory = self._make_run("audit-renamed", [first, second])
        Path(directory, "unrelated.txt").write_text("unrelated supplied document", encoding="utf-8")
        Path(directory, "tied.txt").write_text(
            "A Deterministic Study of Widget Identity Jane Doe 2024\n" + "widget analysis " * 70,
            encoding="utf-8",
        )
        resolve = {first["id"]: self._resolve_for(first), second["id"]: self._resolve_for(second)}
        results = provided_fulltext.ingest_directory(
            run_dir, {first["id"]: first, second["id"]: second}, resolve, directory,
        )
        self.assertTrue(all("renamed_from" in item for item in results))
        self.assertTrue(any(item.get("reason") == "top_score_tie" for item in results))
        self._assert_audit_round_trip(run_dir, results)

    def test_unrenamable_user_file_error_round_trips_through_the_ingest_audit(self):
        run_dir, directory = self._make_run("audit-rename-error", [ARTICLE_REF])
        Path(directory, "unrelated.txt").write_text("unrelated supplied document", encoding="utf-8")
        with mock.patch.object(Path, "rename", side_effect=PermissionError("locked")):
            results = provided_fulltext.ingest_directory(
                run_dir, {ARTICLE_REF["id"]: dict(ARTICLE_REF)},
                {ARTICLE_REF["id"]: self._resolve_for(ARTICLE_REF)}, directory,
            )
        self.assertIn("could not rename", results[0]["error"])
        self._assert_audit_round_trip(run_dir, results)

    def _assert_audit_round_trip(self, run_dir, results):
        audit = {"fulltext": results, "abstract": []}
        repo = RunRepository.open(run_dir)
        try:
            repo.set_run_setting("user_source_ingest", audit)
            self.assertEqual(repo.get_run_setting("user_source_ingest"), audit)
        finally:
            repo.close()


class GuidedUserAbstractIdentity(_WarningAssertions, unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.get("CITATION_VERIFIER_STATE_DIR")
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CITATION_VERIFIER_STATE_DIR"] = os.path.join(self.tmp.name, "state")
        self.run_dir = os.path.join(self.tmp.name, "run")
        self.ref = {
            "id": "r1", "ref_number": 1, "title": "A Safe Abstract Ingestion Study",
            "raw_entry": "Doe J. A Safe Abstract Ingestion Study. 2024. doi:10.1234/safe",
            "doi": "10.1234/safe", "pmid": None, "year": 2024, "ay_surname": "doe",
        }

    def tearDown(self):
        if self._saved is None:
            os.environ.pop("CITATION_VERIFIER_STATE_DIR", None)
        else:
            os.environ["CITATION_VERIFIER_STATE_DIR"] = self._saved
        self.tmp.cleanup()

    def _ingest(self, html, *, ref=None, name="abstract.html", accepted=(), resolve=None):
        path = Path(self.tmp.name, name)
        path.write_text(html, encoding="utf-8")
        return user_sources.ingest_file(
            self.run_dir, dict(ref or self.ref), str(path), tier="abstract", supplied_by="user",
            supplied_via="controlled_task_answer:abstract-1", identity_attested=True,
            accepted_identity_warnings=accepted, resolve_result=resolve,
        )

    _PAGE = "<meta name='citation_abstract' content='A manually confirmed abstract body.'>"
    _FABRICATED = {"status": "not_found", "reference_status_tag": "suspected_fabricated",
                   "fabrication_risk": "high"}

    # The same file again: a held copy without the acceptance a warning now
    # needs does not stand for it, so the user can accept with that file.
    def test_same_abstract_can_be_accepted_once_a_warning_is_raised(self):
        self.assertEqual(self._ingest(self._PAGE)["outcome"], "accepted_abstract")
        self.assert_warns(self._ingest(self._PAGE, resolve=self._FABRICATED), FABRICATED)
        result = self._ingest(self._PAGE, resolve=self._FABRICATED, accepted=(FABRICATED,))
        self.assertEqual(result["outcome"], "accepted_abstract", result)
        (entry,) = self._abstracts()
        self.assertEqual(entry["accepted_identity_warnings"], FABRICATED)
        again = self._ingest(self._PAGE, resolve=self._FABRICATED, accepted=(FABRICATED,))
        self.assertEqual(again["outcome"], "duplicate", again)

    def _abstracts(self):
        return [e for e in sources.load_manifest(self.run_dir).get("entries", [])
                if e.get("tier") == "abstract"]

    _FOREIGN_DOI_PAGE = (
        "<meta name='citation_doi' content='10.1234/other'>"
        "<meta name='citation_abstract' content='A manually confirmed abstract body.'>")

    def test_abstract_naming_another_work_needs_the_users_acceptance(self):
        result = self._ingest(self._FOREIGN_DOI_PAGE)
        self.assert_warns(result, FOREIGN)
        self.assertEqual(self._abstracts(), [])

    def test_accepted_abstract_naming_another_work_is_stored_with_the_warning(self):
        result = self._ingest(self._FOREIGN_DOI_PAGE, accepted=(FOREIGN,))
        self.assertEqual(result["outcome"], "accepted_abstract", result)
        (entry,) = self._abstracts()
        self.assertEqual(entry["identity_status"], "operator_attested")
        self.assertEqual(entry["accepted_identity_warnings"], FOREIGN)
        self.assertEqual(entry["identity_note"], _note(FOREIGN))
        self.assertEqual(entry["library_skip_reason"], "identity_warning_accepted")
        self.assertEqual(content_store.debug_snapshot(self.run_dir)["tables"]["parsed_texts"], [])

    def test_abstract_whose_pmid_names_another_work_needs_the_users_acceptance(self):
        ref = dict(self.ref, doi=None, pmid="22222222")
        result = self._ingest(
            "<meta name='citation_pmid' content='11111111'>"
            "<meta name='citation_title' content='Another Study of Gadgets'>"
            "<meta name='citation_abstract' content='An unrelated abstract body text.'>", ref=ref)
        self.assert_warns(result, FOREIGN)
        self.assertEqual(self._abstracts(), [])

    def test_txt_abstract_whose_pmid_names_another_work_needs_the_users_acceptance(self):
        ref = dict(self.ref, doi=None, pmid="22222222")
        result = self._ingest("PMID: 11111111\nAbstract\nAn unrelated abstract body text.\n",
                              ref=ref, name="abstract.txt")
        self.assert_warns(result, FOREIGN)
        self.assertEqual(self._abstracts(), [])

    def test_abstract_with_the_cited_doi_outweighs_a_mistyped_cited_pmid(self):
        ref = dict(self.ref, pmid="22222222")
        result = self._ingest(
            "<meta name='citation_doi' content='10.1234/safe'>"
            "<meta name='citation_pmid' content='11111111'>"
            "<meta name='citation_abstract' content='A manually confirmed abstract body.'>", ref=ref)
        self.assertEqual(result["outcome"], "accepted_abstract", result)

    def test_cited_doi_in_the_abstract_body_does_not_outweigh_another_pmid(self):
        # Only a DOI the page declares about itself outweighs a cited PMID.
        ref = dict(self.ref, pmid="22222222")
        result = self._ingest(
            "<meta name='citation_pmid' content='11111111'>"
            "<meta name='citation_abstract' content='Comment on the study doi:10.1234/safe.'>",
            ref=ref)
        self.assert_warns(result, FOREIGN)

    def test_copy_of_the_held_abstract_is_a_duplicate_not_a_refusal(self):
        held = "The provider abstract, without its title."
        sources.store_text(self.run_dir, self.ref, "abstract", "pubmed", held,
                           mapping="deterministic", signal="doi", score=1.0,
                           record_in_library=False)
        before = self._abstracts()
        result = self._ingest(f"<meta name='citation_abstract' content='{held}'>")
        self.assertEqual(result["outcome"], "duplicate", result)
        self.assertEqual(self._abstracts(), before)

    def _hold_provider_abstract(self):
        sources.store_text(self.run_dir, self.ref, "abstract", "pubmed",
                           "A Safe Abstract Ingestion Study. Doe 2024. The provider abstract.",
                           mapping="deterministic", signal="doi", score=1.0,
                           record_in_library=False)
        return self._abstracts()

    # B4b-02: a Guided Fetch abstract never silently replaces the right abstract.
    def test_user_abstract_does_not_silently_replace_the_abstract_the_run_holds(self):
        before = self._hold_provider_abstract()
        result = self._ingest(
            "<meta name='citation_abstract' content='Some unrelated abstract body text.'>")
        self.assert_warns(result, REPLACES)
        self.assertEqual(self._abstracts(), before)

    def test_accepted_abstract_replacement_records_the_warning(self):
        self._hold_provider_abstract()
        result = self._ingest(
            "<meta name='citation_abstract' content='Some unrelated abstract body text.'>",
            accepted=(REPLACES,))
        self.assertEqual(result["outcome"], "accepted_abstract", result)
        attested = [e for e in self._abstracts() if e.get("identity_status") == "operator_attested"]
        self.assertEqual([e["accepted_identity_warnings"] for e in attested], [REPLACES])
        self.assertEqual(result["identity_note"], _note(REPLACES))

    def test_unchecked_abstract_is_accepted_when_the_run_holds_none(self):
        result = self._ingest(
            "<meta name='citation_abstract' content='Some unidentified abstract body text.'>")
        self.assertEqual(result["outcome"], "accepted_abstract")
        self.assertEqual(result["identity_note"], "text supplied by the user")


UNRELATED_TEXT = "Unrelated Findings on Another Subject\nRichard Roe\n" + BODY


class GuidedUserOpeningIdentity(_WarningAssertions, unittest.TestCase):
    """B4-01: another work that prints no identifier of its own still warns."""

    setUp = pf.TestProvidedFulltext.setUp
    tearDown = pf.TestProvidedFulltext.tearDown
    _make_run = pf.TestProvidedFulltext._make_run
    _resolve_for = staticmethod(pf.TestProvidedFulltext._resolve_for)
    _run = GuidedUserSourceIdentity._run
    _reusable = GuidedUserSourceIdentity._reusable

    def test_other_work_without_identifier_warns_until_accepted(self):
        for kind in ("text", "path"):
            with self.subTest(kind=kind):
                run_dir, directory, resolve = self._run(f"other-{kind}")
                answer = {"text": UNRELATED_TEXT}
                if kind == "path":
                    path = Path(directory, "supplied.txt")
                    path.write_text(UNRELATED_TEXT, encoding="utf-8")
                    answer = {"file_path": str(path)}
                refused = _attested(run_dir, ARTICLE_REF, resolve, **answer)
                self.assert_warns(refused, FOREIGN)
                self.assertEqual(_entries(run_dir), [])
                accepted = _attested(run_dir, ARTICLE_REF, resolve,
                                     accepted_identity_warnings=(FOREIGN,), **answer)
                self.assertEqual(accepted["outcome"], "accepted_fulltext", accepted)
                (entry,) = _entries(run_dir)
                self.assertEqual(entry["library_skip_reason"], "identity_warning_accepted")
                again = _attested(run_dir, ARTICLE_REF, resolve,
                                  accepted_identity_warnings=(FOREIGN,), **answer)
                self.assertEqual(again["outcome"], "accepted_fulltext", again)
                self.assertEqual(len(_entries(run_dir)), 1)

    def test_cited_title_or_first_author_in_the_opening_is_enough(self):
        for name, opening in (("title", ARTICLE_REF["title"]), ("author", "Jane Doe")):
            with self.subTest(name=name):
                run_dir, _d, resolve = self._run(f"shown-{name}")
                result = _attested(run_dir, ARTICLE_REF, resolve, text=f"{opening}\n{BODY}")
                self.assertEqual(result["outcome"], "accepted_fulltext", result)

    def test_a_scanned_first_page_cannot_be_judged(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory, "scan.pdf"))
            pdf = pdfium.PdfDocument.new()
            pdf.new_page(612, 792).close()
            pdf.save(path)
            pdf.close()
            self.assertTrue(opening_identity.first_page_unreadable(path))

    def test_the_title_heading_a_line_anywhere_is_the_cited_work(self):
        judge = opening_identity.names_another_work
        front = "Unrelated Findings on Another Subject\nRichard Roe\n" + BODY * 20
        title = ARTICLE_REF["title"]
        main = {**ARTICLE_REF, "title": "Widget Identity Under Load: a Study"}
        for name, ref, line in (
            ("chapter heading", ARTICLE_REF, f"Chapter 7\n{title}"),
            ("contents line", ARTICLE_REF, f"7 {title}, Richard Roe 120"),
            ("dot leaders", ARTICLE_REF, f"{title} ........ 120"),
            ("wrapped", ARTICLE_REF, title.replace("Study of ", "Study of\n")),
            ("main part", main, "Widget Identity Under Load"),
            ("after a chapter's references", ARTICLE_REF, f"References\nRoe R. Other. 2001.\nChapter 8\n{title}"),
        ):
            with self.subTest(name=name):
                self.assertFalse(judge(ref, f"{front}\n{line}\n{BODY}"))
        for name, line in (
            ("running text", f"{title} is the work we extend here."),
            ("reference entry", f"References\n{title}.\nJournal of Widgets. 2024."),
        ):
            with self.subTest(name=name):
                self.assertTrue(judge(ARTICLE_REF, f"{front}\n{line}\n"))

    def test_the_first_author_is_found_in_any_spelling(self):
        judge = opening_identity.names_another_work
        for surname, printed in (
            ("muller", "Hans Mueller"), ("müller", "H. Muller"), ("jorgensen", "K. Jørgensen"),
            ("van der berg", "Berg, A. van der"), ("de la cruz", "Maria Delacruz"),
        ):
            with self.subTest(surname=surname, printed=printed):
                ref = {**ARTICLE_REF, "ay_surname": surname, "raw_entry": ""}
                self.assertFalse(judge(ref, f"Some Translated Heading\n{printed}\n{BODY}"))
        for name, authors in (("acronym", ["WHO"]), ("organisation", ["World Health Organization"])):
            with self.subTest(name=name):
                ref = {**ARTICLE_REF, "authors": authors, "ay_surname": "who", "raw_entry": ""}
                self.assertFalse(judge(ref, "Rapport mondial\n" + BODY))

    def test_an_html_page_title_is_a_declared_title(self):
        run_dir, directory, resolve = self._run("html-title-tag")
        path = Path(directory, "supplied.html")
        path.write_text(
            f"<html><head><title>{ARTICLE_REF['title']} | Journal</title></head><body><article>"
            f"<h1>Research article</h1><p>{BODY}</p><p>{BODY}</p></article></body></html>",
            encoding="utf-8",
        )
        result = _attested(run_dir, ARTICLE_REF, resolve, file_path=str(path))
        self.assertNotEqual(result["outcome"], "identity_warning", result)

    def test_only_the_opening_reaches_the_identity_probe(self):
        from core.resolve import sources_identity_probe as probes

        seen = []
        real = probes.document_identity_probe

        def spy(ref, text, *args, **kwargs):
            seen.append(len(text))
            return real(ref, text, *args, **kwargs)

        with mock.patch.object(probes, "document_identity_probe", spy):
            opening_identity.names_another_work(
                ARTICLE_REF, "Unrelated Findings\nRichard Roe\n" + BODY * 500,
                self._resolve_for(ARTICLE_REF))
        self.assertTrue(seen)
        self.assertLessEqual(max(seen), 6000)

    def test_what_no_acceptance_lifts_is_refused_without_asking(self):
        review = "Book reviews\n" + "A review of another book. " * 200
        for name, text, outcome in (
            ("review", review, "identity_mismatch"),
            ("unusable", "Unrelated Findings\nRichard Roe\nShort note.", "unreadable"),
        ):
            for kind in ("text", "path"):
                with self.subTest(name=name, kind=kind):
                    run_dir, directory, resolve = self._run(f"blocked-{name}-{kind}")
                    answer = {"text": text}
                    if kind == "path":
                        path = Path(directory, "supplied.txt")
                        path.write_text(text, encoding="utf-8")
                        answer = {"file_path": str(path)}
                    result = _attested(run_dir, ARTICLE_REF, resolve, **answer)
                    self.assertEqual(result["outcome"], outcome, result)
                    self.assertEqual(_entries(run_dir), [])

    def test_cannot_tell_is_not_another_work(self):
        judge = opening_identity.names_another_work
        self.assertTrue(judge(ARTICLE_REF, UNRELATED_TEXT))
        authorless = {"title": ARTICLE_REF["title"], "ay_surname": "a",
                      "raw_entry": ARTICLE_REF["title"] + ". 2024."}
        for name, ref, text in (
            ("empty", ARTICLE_REF, ""),
            ("short", ARTICLE_REF, "Page not found. Please go back."),
            ("glued", ARTICLE_REF, "unrelatedfindingsonanothersubject " * 80),
            ("letter spaced", ARTICLE_REF, "u n r e l a t e d " * 80),
            ("other script", ARTICLE_REF, "Исследование другой темы в небольшой группе людей. " * 20),
            ("no title", {**ARTICLE_REF, "title": ""}, UNRELATED_TEXT),
            ("no author", authorless, UNRELATED_TEXT),
            ("cited DOI printed", ARTICLE_REF, f"doi:{ARTICLE_REF['doi']}\n" + UNRELATED_TEXT),
        ):
            with self.subTest(name=name):
                self.assertFalse(judge(ref, text))


if __name__ == "__main__":
    unittest.main()


class PaddedHeadingLines(unittest.TestCase):
    def test_a_padded_line_is_read_in_linear_time(self):
        title, pad = ARTICLE_REF["title"], " " * 100000
        started = time.perf_counter()
        for line in (title + pad + "x", "chapter 1" + pad + "x", "references" + pad + "x"):
            self.assertFalse(opening_identity._title_heads_a_line(title, "a\n" + line + "\n"))
        self.assertLess(time.perf_counter() - started, 2)
        self.assertTrue(opening_identity._title_heads_a_line(title, pad + title + pad + "12\n"))


class OpeningIdentityWordLists(unittest.TestCase):
    """The written lists live in core/fetch/config/opening_identity.json."""

    def setUp(self):
        self.addCleanup(opening_identity._rules.cache_clear)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "opening_identity.json"

    def _use(self, content):
        self.path.write_text(content, encoding="utf-8")
        opening_identity._rules.cache_clear()
        return mock.patch.object(opening_identity, "_CONFIG_PATH", self.path)

    def test_a_new_word_is_a_line_of_data(self):
        lists = {"surname_particles": ["zur"], "organisation_words": ["guild", "collect*"],
                 "reference_headings_not_used": ["bibliography"]}
        with self._use(json.dumps(lists)):
            rules = opening_identity._rules()
            self.assertIn("zur", rules.particles)
            self.assertTrue(rules.organisation.search("Weavers Guild"))
            self.assertTrue(rules.organisation.search("Data Collective"))
            self.assertFalse(rules.organisation.search("Data Society"))
            self.assertTrue(rules.reference_heading.search("references"))
            self.assertFalse(rules.reference_heading.search("bibliography"))

    def test_a_broken_file_is_named(self):
        for content in ("{", "{}", '{"surname_particles": [1]}'):
            with self.subTest(content=content), self._use(content):
                with self.assertRaisesRegex(ValueError, "opening_identity.json"):
                    opening_identity._rules()


class UncheckedReplyToTheCitedWork(unittest.TestCase):
    """NB-B: a text the user does not attest is judged by the program, and the
    program does not take a reply to the cited work for the work itself."""

    setUp = GuidedUserSourceIdentity.setUp
    tearDown = GuidedUserSourceIdentity.tearDown
    _make_run = GuidedUserSourceIdentity._make_run
    _resolve_for = staticmethod(pf.TestProvidedFulltext._resolve_for)
    _run = GuidedUserSourceIdentity._run
    _program_text = GuidedUserSourceIdentity._program_text

    REPLY = ("Another Study of Gadgets\nRichard Roe\nA reply to: "
             + ARTICLE_REF["title"] + "\n" + BODY)

    def _unattested(self, run_dir, resolve):
        return provided_fulltext.ingest_task_answer(
            run_dir, dict(ARTICLE_REF), resolve, origin="webfetch", supplied_by="user",
            supplied_via="controlled_task_answer:guided", text=self.REPLY,
        )

    def test_reply_is_not_stored_as_the_cited_work(self):
        run_dir, _d, resolve = self._run("nbb-plain")
        result = self._unattested(run_dir, resolve)
        self.assertEqual(result["outcome"], "identity_mismatch", result)
        self.assertEqual(result["reason_code"], "expected_title_quoted_as_related_work")
        self.assertEqual(_entries(run_dir), [])

    def test_reply_does_not_replace_a_program_matched_text(self):
        run_dir, _d, resolve = self._run("nbb-replace")
        before = self._program_text(run_dir, resolve)
        result = self._unattested(run_dir, resolve)
        self.assertEqual(result["outcome"], "identity_mismatch", result)
        self.assertEqual(_entries(run_dir), before)
