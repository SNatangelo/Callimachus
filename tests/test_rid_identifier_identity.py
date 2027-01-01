# tests/test_rid_identifier_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""R-ID steps 5-7: PMID/ISBN declared-record identity, arXiv DOI existence, one ladder."""
from __future__ import annotations

import http.client
import io
import time
import unittest
import urllib.error
from unittest import mock

from core.infra.db.resolve_attempt_metadata_validation import _validate_metadata_match
from core.resolve import books
from core.resolve import service as resolve
from core.resolve.adjudication_declared_identifier import (
    AGREES, CONTRADICTED, LEGACY_MISMATCH, UNCORROBORATED, _catalog_author_rows,
    _cited_is_catalog_name, _isbn_byline_matches,
    declared_identifier_verdict, declared_pmid_within_one_edit,
)
from core.resolve.bibliographic_adjudication import (
    RULE_VERSION, adjudicate_bibliographic_evidence,
)
from core.resolve.matching.titles_scoring import title_overlap
from core.resolve.providers._arxiv.existence import arxiv_id_existence, arxiv_id_existence_check
from core.resolve.recovered_content import (
    _corrected_pmid, _correction_is_declared_record, _project_recovered_content,
)
from core.resolve.reference_status import _reference_status_tag
from core.shared.http_body_limits import HTTPBodyLimitError
from tests.test_discovered_doi_europepmc_corroboration import _ref

RECK_TITLE = "Pembrolizumab versus Chemotherapy for PD-L1-Positive Non-Small-Cell Lung Cancer."
RECK = (
    "Reck M, Rodriguez-Abreu D, Robinson AG, et al. Pembrolizumab versus chemotherapy for "
    "PD-L1-positive non-small-cell lung cancer. N Engl J Med. 2016;375(19):1823-1833."
)
HALLMARKS = (
    "Hanahan D, Weinberg RA. Hallmarks of cancer: the next generation. Cell. "
    "2011;144(5):646-674."
)


def _epmc_record(**over):
    record = {
        "status": "resolved", "via": "europepmc", "pmid": "27718847",
        "matched_title": RECK_TITLE, "matched_year": 2016,
        "matched_authors": ["Reck M", "Rodriguez-Abreu D", "Robinson AG"],
        "matched_author_records": [
            {"family": "Reck", "given": "Martin"},
            {"family": "Rodriguez-Abreu", "given": "Delvys"},
            {"family": "Robinson", "given": "Andrew G"},
        ],
        "_library_venue": "N Engl J Med", "matched_journal_abbrev": "N Engl J Med",
        "matched_volume": "375", "matched_issue": "19", "matched_page": "1823-1833",
        "work_type": "article",
    }
    record.update(over)
    return record


def _pmid_ref(raw: str, pmid: str = "27718847") -> dict:
    ref = _ref(raw)
    ref["pmid"] = pmid
    return ref


def _verdict(ref: dict, result: dict) -> str | None:
    overlap = title_overlap(result.get("matched_title"), ref.get("raw_entry"))
    return declared_identifier_verdict(ref, result, overlap)


class DeclaredPmidIdentityTests(unittest.TestCase):
    def test_correct_pmid_citations_agree(self):
        for raw, expected in (
            (RECK + " PMID: 27718847.", None),  # the legacy title rule already holds
            ("Reck M, et al. PMID: 27718847", AGREES),
            ("Reck M, et al. PMID 27718847.", AGREES),
            ("PMID: 27718847", AGREES),
            ("Reck M, Rodriguez-Abreu D, Robinson AG. 2016. PMID: 27718847.", AGREES),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_verdict(_pmid_ref(raw), _epmc_record()), expected)

    def test_pmid_of_another_work_is_contradicted(self):
        # A short cited title ("Hallmarks of cancer") is silence, not a contradiction;
        # authors the record does not list are one.
        for raw, expected in (
            (HALLMARKS + " PMID: 27718847.", CONTRADICTED),
            ("Hanahan D, Weinberg RA. Hallmarks of cancer. 2011. PMID: 27718847.", CONTRADICTED),
            ("Hallmarks of cancer. 2011. PMID: 27718847.", UNCORROBORATED),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_verdict(_pmid_ref(raw), _epmc_record()), expected)

    def test_same_authors_other_title_with_wrong_coordinates_is_contradicted(self):
        raw = (
            "Reck M, Rodriguez-Abreu D, Robinson AG, et al. Hallmarks of cancer progression "
            "in a mouse model. Cell. 2011;144(5):646-674. PMID: 27718847."
        )
        self.assertEqual(_verdict(_pmid_ref(raw), _epmc_record()), CONTRADICTED)

    def test_exact_title_yields_only_when_byline_and_coordinates_both_contradict(self):
        # The same rule as a declared DOI, whether or not the style's own reader
        # claims the entry: a trailing PMID label must not hide its authors.
        title = "Pembrolizumab versus chemotherapy for PD-L1-positive non-small-cell lung cancer"
        for raw, contradicted in (
            (f"Smith J, Jones K. {title}. Lancet. 2019;1(1):1-2.", True),
            (f"Smith J, Jones K. {title}. Lancet. 2019;1(1):1-2. PMID: 27718847.", True),
            (f"Smith J, Jones K. {title}. N Engl J Med. 2016;375(19):1823-1833. PMID: 27718847.", False),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_verdict(_pmid_ref(raw), _epmc_record()) == CONTRADICTED, contradicted)

    def test_deep_learning_own_pmid_is_not_accused(self):
        record = _epmc_record(
            pmid="26017442", matched_title="Deep learning.", matched_year=2015,
            matched_authors=["LeCun Y", "Bengio Y", "Hinton G"],
            matched_author_records=[
                {"family": "LeCun", "given": "Yann"}, {"family": "Bengio", "given": "Yoshua"},
                {"family": "Hinton", "given": "Geoffrey"},
            ],
            _library_venue="Nature", matched_journal_abbrev="Nature",
            matched_volume="521", matched_issue="7553", matched_page="436-444",
        )
        raw = "LeCun Y, Bengio Y, Hinton G. Deep learning. Nature. 2015;521(7553):436-444. PMID: 26017442."
        self.assertNotIn(_verdict(_pmid_ref(raw, "26017442"), record), {CONTRADICTED, UNCORROBORATED})

    def test_foreign_pmid_on_deep_learning_record_is_not_a_reck_citation(self):
        record = _epmc_record(
            pmid="26017442", matched_title="Deep learning.", matched_year=2015,
            matched_authors=["LeCun Y", "Bengio Y", "Hinton G"],
            matched_author_records=[
                {"family": "LeCun", "given": "Yann"}, {"family": "Bengio", "given": "Yoshua"},
                {"family": "Hinton", "given": "Geoffrey"},
            ],
            _library_venue="Nature", matched_journal_abbrev="Nature",
            matched_volume="521", matched_issue="7553", matched_page="436-444",
        )
        for raw in (RECK + " PMID: 26017442.",
                    "Sung H, Ferlay J, Siegel RL, et al. Global cancer statistics 2020: "
                    "GLOBOCAN estimates. CA Cancer J Clin. 2021;71(3):209-249. PMID: 26017442."):
            with self.subTest(raw=raw[:30]):
                self.assertEqual(_verdict(_pmid_ref(raw, "26017442"), record), CONTRADICTED)

    def test_pubmed_only_record_is_not_judged_by_the_predicate(self):
        record = {"status": "resolved", "via": "pubmed", "pmid": "27718847",
                  "matched_title": RECK_TITLE, "identifiers": {"pmid": "27718847"}}
        self.assertIsNone(_verdict(_pmid_ref(HALLMARKS + " PMID: 27718847."), record))

    def test_doi_bearing_reference_is_left_to_the_doi_rules(self):
        ref = _pmid_ref(HALLMARKS + " PMID: 27718847.")
        ref["doi"] = "10.1016/j.cell.2011.02.013"
        self.assertIsNone(_verdict(ref, _epmc_record()))


class PmidOneEditTests(unittest.TestCase):
    def test_one_digit_edits_are_within_one_edit(self):
        for declared, corrected in (
            ("27718847", "27718846"), ("27718847", "2771847"), ("27718847", "277188477"),
            ("27718847", "27718874"),
        ):
            with self.subTest(declared=declared, corrected=corrected):
                self.assertTrue(declared_pmid_within_one_edit(declared, corrected))

    def test_other_pmids_are_not_within_one_edit(self):
        for declared, corrected in (
            ("27718847", "27718847"), ("27718847", "27718866"), ("27718847", None),
            ("27718847", "29658856"), (None, "27718847"),
        ):
            with self.subTest(declared=declared, corrected=corrected):
                self.assertFalse(declared_pmid_within_one_edit(declared, corrected))


def _catalog_record(**over):
    record = {
        "status": "resolved", "via": "openlibrary", "work_type": "book",
        "matched_title": "Thinking, Fast and Slow", "matched_year": 2011,
        "matched_authors": ["Daniel Kahneman"],
        "matched_author_records": [{"name": "Daniel Kahneman", "literal": "Daniel Kahneman"}],
    }
    record.update(over)
    return record


def _isbn_ref(raw: str, isbn: str, authors: tuple[str, ...] = ()) -> dict:
    ref = _ref(raw)
    ref["isbn"] = isbn
    if authors:  # the test parser leaves a book citation without parsed authors
        ref["authors"] = list(authors)
        ref["first_author"] = authors[0]
    return ref


class DeclaredIsbnIdentityTests(unittest.TestCase):
    ESL = _catalog_record(
        matched_title="The Elements of Statistical Learning", matched_year=2009,
        matched_authors=["Trevor Hastie", "Robert Tibshirani", "Jerome Friedman"],
        matched_author_records=[{"name": n, "literal": n} for n in
                                ("Trevor Hastie", "Robert Tibshirani", "Jerome Friedman")],
    )

    def test_isbn_of_another_book_with_parsed_authors_is_contradicted(self):
        # N2: parsed authors the record does not register are a positive contradiction.
        for raw, authors in (
            ("Kahneman D. Thinking, Fast and Slow. New York: Farrar, Straus and Giroux; "
             "2011. ISBN 978-0-387-84857-0.", ("Kahneman D",)),
            ("Goodfellow I, Bengio Y, Courville A. Deep Learning. Cambridge: MIT Press; "
             "2016. ISBN 978-0-387-84857-0.", ("Goodfellow I", "Bengio Y", "Courville A")),
            ("DeVita VT, Hellman S, Rosenberg SA. Cancer: Principles and Practice of Oncology. "
             "Philadelphia: Lippincott; 2008. ISBN 978-0-387-84857-0.",
             ("DeVita VT", "Hellman S", "Rosenberg SA")),
        ):
            with self.subTest(raw=raw[:25]):
                self.assertEqual(
                    _verdict(_isbn_ref(raw, "9780387848570", authors), self.ESL), CONTRADICTED)

    def test_authorless_short_title_citation_is_uncorroborated(self):
        # Silence, not an accusation: no parsed byline and a record title too short to compare.
        raw = ("Thinking, Fast and Slow. New York: Farrar, Straus and Giroux; "
               "2011. ISBN 978-0-387-84857-0.")
        self.assertEqual(_verdict(_isbn_ref(raw, "9780387848570"), self.ESL), UNCORROBORATED)

    def test_correct_isbn_with_subtitle_and_edition_agrees(self):
        raw = (
            "Hastie T, Tibshirani R, Friedman J. The Elements of Statistical Learning: Data "
            "Mining, Inference, and Prediction. 2nd ed. New York: Springer; 2009. "
            "ISBN 978-0-387-84857-0."
        )
        self.assertIsNone(_verdict(_isbn_ref(raw, "9780387848570"), self.ESL))

    def test_bare_isbn_agrees(self):
        self.assertEqual(
            _verdict(_isbn_ref("ISBN 978-0-387-84857-0", "9780387848570"), self.ESL), AGREES)

    def test_chapter_with_its_books_isbn_agrees(self):
        record = self.ESL
        raw = (
            "Smith J. Kernel methods. In: Hastie T, Tibshirani R, Friedman J, editors. The "
            "Elements of Statistical Learning. New York: Springer; 2009. p. 100-120. "
            "ISBN 978-0-387-84857-0."
        )
        self.assertEqual(_verdict(_isbn_ref(raw, "9780387848570"), record), AGREES)


class ArxivExistenceTests(unittest.TestCase):
    DOI = "10.48550/arXiv.2612.01234"
    FEED = (
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"><title>query</title>'
        '{total}{entries}</feed>'
    )
    TOTAL0 = "<opensearch:totalResults>0</opensearch:totalResults>"
    TOTAL1 = "<opensearch:totalResults>1</opensearch:totalResults>"
    ENTRY = '<entry><id>http://arxiv.org/abs/2612.01234v1</id><title>T</title></entry>'

    def _state(self, response=None, error=None, doi=None):
        patched = mock.patch.object(resolve, "_get", side_effect=error) if error else \
            mock.patch.object(resolve, "_get", return_value=response)
        with patched:
            return arxiv_id_existence(doi or self.DOI)

    def _check(self, response=None, error=None):
        patched = mock.patch.object(resolve, "_get", side_effect=error) if error else \
            mock.patch.object(resolve, "_get", return_value=response)
        with patched:
            return arxiv_id_existence_check(self.DOI)

    def test_entry_is_exists_and_a_stated_zero_total_is_absent(self):
        self.assertEqual(self._state((200, self.FEED.format(total=self.TOTAL1, entries=self.ENTRY))), "exists")
        self.assertEqual(self._state((200, self.FEED.format(total=self.TOTAL0, entries=""))), "absent")

    def test_anything_inconclusive_is_unknown_never_absent(self):
        wrong_id = self.ENTRY.replace("2612.01234", "9999.99999")
        for label, response in (
            ("429", (429, "slow down")), ("503", (503, "")), ("html", (200, "<html>nope</html>")),
            ("not xml", (200, "not xml")), ("no body", (200, None)),
            ("other id", (200, self.FEED.format(total=self.TOTAL1, entries=wrong_id))),
            ("empty feed without a total", (200, self.FEED.format(total="", entries=""))),
            ("empty feed, nonzero total", (200, self.FEED.format(total=self.TOTAL1, entries=""))),
            ("empty feed, unreadable total", (200, self.FEED.format(
                total="<opensearch:totalResults>n/a</opensearch:totalResults>", entries=""))),
            ("bare empty atom feed", (200, '<feed xmlns="http://www.w3.org/2005/Atom" />')),
        ):
            with self.subTest(label):
                self.assertEqual(self._state(response), "unknown")
        for error in (urllib.error.URLError("down"), TimeoutError("slow"),
                      http.client.IncompleteRead(b"x"), ValueError("bad")):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(self._state(error=error), "unknown")

    def test_unexpected_exception_is_not_swallowed_as_absence_or_unknown(self):
        with self.assertRaises(RuntimeError):
            self._state(error=RuntimeError("boom"))

    def test_body_limit_error_is_unknown_never_absent_nor_escaping(self):
        self.assertEqual(self._state(error=HTTPBodyLimitError(1024, observed_bytes=2048)), "unknown")
        failed = self._check(error=HTTPBodyLimitError(1024, observed_bytes=2048))["attempt"]
        self.assertEqual((failed["status"], failed["error_type"]), ("unresolved", "HTTPBodyLimitError"))

    def test_cooldown_is_propagated(self):
        deferred = resolve._http.ProviderCooldownDeferred(not_before=1.0, provider="arxiv")
        with self.assertRaises(resolve._http.ProviderCooldownDeferred):
            self._state(error=deferred)
        exceeded = resolve._http._host_limiter.HostCooldownExceeded("export.arxiv.org", 5.0)
        with self.assertRaises(resolve._http._host_limiter.HostCooldownExceeded):
            self._state(error=exceeded)

    def test_attempt_records_url_outcome_and_exception_type(self):
        absent = self._check((200, self.FEED.format(total=self.TOTAL0, entries="")))["attempt"]
        self.assertEqual((absent["via"], absent["status"]), ("arxiv", "not_found"))
        self.assertIn("id_list=2612.01234", absent["record_id"])
        self.assertEqual(absent["http_status"], 200)
        failed = self._check(error=TimeoutError("slow"))["attempt"]
        self.assertEqual((failed["status"], failed["error_type"]), ("unresolved", "TimeoutError"))
        exists = self._check((200, self.FEED.format(total=self.TOTAL1, entries=self.ENTRY)))["attempt"]
        self.assertEqual((exists["status"], exists["enrichment_only"]), ("resolved", True))
        http_error = self._check(error=urllib.error.HTTPError(
            "u", 429, "slow", {}, io.BytesIO(b"")))["attempt"]
        self.assertEqual((http_error["status"], http_error["http_status"], http_error["error_type"]),
                         ("unresolved", 429, "HTTPError"))

    def test_host_limiter_attribute_path_exists(self):
        self.assertTrue(issubclass(resolve._http._host_limiter.HostCooldownExceeded, RuntimeError))

    def test_non_arxiv_doi_is_not_applicable(self):
        with mock.patch.object(resolve, "_get") as get:
            self.assertIsNone(arxiv_id_existence("10.1056/NEJMoa1606774"))
            self.assertIsNone(arxiv_id_existence(None))
        get.assert_not_called()


def _evidence(outcome, check_status="complete", refutations=(), fallback=None, **extra):
    return {
        "bibliographic_adjudication": {
            "outcome": outcome, "check_status": check_status, "identity_status": "not_identified",
            "refutations": list(refutations),
        },
        "minimum_checks_completed": check_status == "complete",
        **extra,
    }


def _tag(ref, status, evidence, **result):
    return _reference_status_tag(ref, status, evidence, result)[0]


class NonexistentIdentifierLadderTests(unittest.TestCase):
    NOT_FOUND = [{"kind": "identifier_not_found", "field": "doi"}]

    def test_found_and_admitted_work_is_verified_with_identifier_error(self):
        for field in ("doi", "pmid", "isbn"):
            ref = {field: "x", "raw_entry": "r"}
            evidence = _evidence("identified_with_errors")
            evidence["bibliographic_adjudication"]["identity_status"] = "identified_with_errors"
            with self.subTest(field=field):
                self.assertEqual(
                    _tag(ref, "not_found", evidence, identifier_fallback={"status": "resolved"}),
                    "verified_with_identifier_error")

    def test_complete_search_that_found_nothing_is_suspected_fabricated_for_every_scheme(self):
        for field, value in (("doi", "10.1056/NEJMoa9999999"), ("pmid", "99999999"),
                             ("isbn", "9780387848570"), ("doi", "10.48550/arXiv.2612.01234")):
            ref = {field: value, "raw_entry": "r"}
            with self.subTest(field=field):
                self.assertEqual(
                    _tag(ref, "not_found", _evidence("refuted", refutations=self.NOT_FOUND),
                         identifier_fallback={"status": "unverified"}),
                    "suspected_fabricated")

    def test_incomplete_search_is_unresolved_never_fabricated(self):
        for field, value in (("doi", "10.1056/NEJMoa9999999"), ("pmid", "99999999"),
                             ("isbn", "9780387848570")):
            ref = {field: value, "raw_entry": "r"}
            with self.subTest(field=field):
                self.assertEqual(
                    _tag(ref, "not_found",
                         _evidence("checks_incomplete", "incomplete", self.NOT_FOUND),
                         identifier_fallback={"status": "unverified"}),
                    "identifier_error_unresolved")

    def test_a_completed_search_is_not_reported_as_not_completed(self):
        ref = {"pmid": "99999999", "raw_entry": "r"}
        for check_status, not_completed in (("complete", False), ("incomplete", True)):
            with self.subTest(check_status=check_status):
                tag, _confidence, reason = _reference_status_tag(
                    ref, "not_found", _evidence("refuted", check_status, self.NOT_FOUND),
                    {"identifier_fallback": {"status": "ambiguous"}})
                self.assertEqual(tag, "identifier_error_unresolved")
                self.assertEqual("not completed" in reason, not_completed)

    def test_borderline_candidate_is_weak_metadata_for_a_doi_too(self):
        ref = {"doi": "10.1056/NEJMoa9999999", "raw_entry": "r"}
        self.assertEqual(
            _tag(ref, "not_found", _evidence("refuted", refutations=self.NOT_FOUND),
                 identifier_fallback={"status": "unverified", "metadata_match": {"score": 0.45}}),
            "identifier_error_weak_metadata")

    def test_oup_reference_work_doi_keeps_its_exemption(self):
        ref = {"doi": "10.1093/acref/9780199545568.001.0001", "raw_entry": "r"}
        self.assertEqual(
            _tag(ref, "not_found", _evidence("refuted", refutations=self.NOT_FOUND),
                 identifier_fallback={"status": "unverified"}),
            "unverified_low_indexability")

    def test_identifier_of_another_work_is_suspected_fabricated_unless_recovered(self):
        for field in ("doi", "pmid", "isbn"):
            ref = {field: "x", "raw_entry": "r"}
            other = [{"kind": "identifier_targets_other_work", "field": field}]
            with self.subTest(field=field):
                self.assertEqual(
                    _tag(ref, "identifier_mismatch", _evidence("refuted", refutations=other)),
                    "suspected_fabricated")
        ref = {"pmid": "27718847", "raw_entry": "r"}
        evidence = _evidence(
            "identified_with_errors",
            refutations=[{"kind": "identifier_targets_other_work", "field": "pmid"}])
        self.assertEqual(
            _tag(ref, "identifier_mismatch", evidence, identifier_error_recovered=True),
            "verified_with_identifier_error")


TRANSLATED = (
    "Reck M, Rodriguez-Abreu D, Robinson AG, et al. Pembrolizumab contro chemioterapia nel "
    "carcinoma polmonare non a piccole cellule PD-L1 positivo. N Engl J Med. 2016;375(19):1823-1833."
)


def _mismatch_adjudication(ref, result, attempts=()):
    adjudication = adjudicate_bibliographic_evidence(
        ref, status="identifier_mismatch", evidence={}, result=result, attempts=list(attempts))
    return adjudication, _reference_status_tag(
        ref, "identifier_mismatch", {"bibliographic_adjudication": adjudication}, result)[0]


class DeclaredRecordFoundByTheSearchTests(unittest.TestCase):
    """B1: a search that re-finds the declared record itself is not another work."""

    def setUp(self):
        # Hermetic registry: a fresh, empty in-memory set; nothing downloads.
        for name, value in (("_loaded_set", set()), ("_loaded_export", None), ("_loaded_at", time.time())):
            patcher = mock.patch.object(resolve._rw, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _downgraded(self, ref):
        record = dict(_epmc_record(identifiers={"pmid": "27718847", "doi": "10.1056/NEJMoa1606774"},
                                   doi="10.1056/NEJMoa1606774"),
                      declared_identifier_verdict=CONTRADICTED)
        return record

    def _correction(self, doi):
        return {"status": "resolved", "via": "crossref_metadata", "matched_title": RECK_TITLE,
                "matched_authors": ["Reck M"], "matched_year": 2016, "doi": doi,
                "identifiers": {"doi": doi}, "metadata_match": {"author_match": True}}

    def test_translated_title_with_correct_pmid_is_credited_not_accused(self):
        ref = _pmid_ref(TRANSLATED)
        result = self._downgraded(ref)
        correction = self._correction("10.1056/NEJMoa1606774")
        self.assertTrue(_correction_is_declared_record(ref, result, correction))
        out = _project_recovered_content(result, correction, ref, [])
        self.assertIs(out["identifier_error_recovered"], True)
        self.assertIs(out["declared_record_is_correction"], True)
        out["identifier_fallback"] = {"status": "resolved"}
        adjudication, tag = _mismatch_adjudication(ref, out)
        self.assertEqual(adjudication["refutations"], [])
        self.assertEqual(adjudication["outcome"], "identified_with_errors")
        self.assertEqual(tag, "verified_with_identifier_error")

    def test_same_pmid_on_the_correction_is_the_declared_record(self):
        ref = _pmid_ref(TRANSLATED)
        correction = {"status": "resolved", "via": "pubmed", "pmid": "27718847"}
        self.assertTrue(_correction_is_declared_record(ref, self._downgraded(ref), correction))

    def test_another_works_correction_is_still_gated_and_accused(self):
        ref = _pmid_ref(HALLMARKS + " PMID: 27718847.")
        result = self._downgraded(ref)
        correction = self._correction("10.1016/j.cell.2011.02.013")
        self.assertFalse(_correction_is_declared_record(ref, result, correction))
        # Europe PMC, asked about the declared PMID, has no record to add.
        no_record = (200, '{"hitCount": 0, "resultList": {"result": []}}')
        with mock.patch.object(resolve, "_get", return_value=no_record) as get:
            self.assertIs(_project_recovered_content(result, correction, ref, []), result)
            self.assertEqual(_mismatch_adjudication(ref, result)[1], "suspected_fabricated")
        self.assertEqual({call.args[0].split("?")[0] for call in get.call_args_list},
                         {"https://www.ebi.ac.uk/europepmc/webservices/rest/search"})


class DeclaredIdentifierVerdictCarriedTests(unittest.TestCase):
    """I1: only a contradicted record (or the legacy title flag) is another work."""

    def _result(self, verdict):
        return {"status": "resolved", "via": "europepmc", "matched_title": "Other work",
                "declared_identifier_verdict": verdict}

    def test_contradicted_and_legacy_mismatch_are_other_work(self):
        for verdict in (CONTRADICTED, LEGACY_MISMATCH):
            ref = {"pmid": "33538338", "raw_entry": "r", "doi": None}
            with self.subTest(verdict=verdict):
                self.assertEqual(_mismatch_adjudication(ref, self._result(verdict))[1],
                                 "suspected_fabricated")

    def test_uncorroborated_record_is_never_an_accusation(self):
        for field, value in (("pmid", "33538338"), ("isbn", "9780387848570")):
            ref = {field: value, "raw_entry": "GLOBOCAN 2020", "doi": None}
            with self.subTest(field=field):
                adjudication, tag = _mismatch_adjudication(ref, self._result(UNCORROBORATED))
                self.assertEqual(adjudication["refutations"], [])
                self.assertEqual(tag, "identifier_error_unresolved")

    def test_missing_verdict_is_not_an_accusation(self):
        ref = {"pmid": "33538338", "raw_entry": "r", "doi": None}
        result = {"status": "resolved", "via": "europepmc", "matched_title": "Other work"}
        self.assertEqual(_mismatch_adjudication(ref, result)[1], "identifier_error_unresolved")

    def test_uncorroborated_record_is_recovered_by_a_search_that_found_the_work(self):
        ref = _pmid_ref("GLOBOCAN 2020. PMID 33538338", "33538338")
        correction = {"status": "resolved", "via": "crossref_metadata", "matched_title": "Global cancer statistics 2020",
                      "doi": "10.3322/caac.21660", "identifiers": {"doi": "10.3322/caac.21660"},
                      "metadata_match": {"author_match": True}}
        result = dict(_epmc_record(pmid="33538338", identifiers={"pmid": "33538338", "doi": "10.9999/other"}),
                      declared_identifier_verdict=UNCORROBORATED)
        out = _project_recovered_content(result, correction, ref, [])
        self.assertIs(out["identifier_error_recovered"], True)
        self.assertIsNot(out.get("declared_record_is_correction"), True)
        out["identifier_fallback"] = {"status": "resolved"}
        self.assertEqual(_mismatch_adjudication(ref, out)[1], "verified_with_identifier_error")


class CorrectedPmidSourceTests(unittest.TestCase):
    """I5: a PMID is taken only from a PMID registry."""

    def test_only_pmid_registry_attempts_name_the_corrected_pmid(self):
        correction = {"identifiers": {"doi": "10.1056/NEJMoa1606774"}}
        row = {"status": "resolved", "identifiers": {"doi": "10.1056/NEJMoa1606774", "pmid": "27718847"}}
        for via, expected in (("europepmc", "27718847"), ("pubmed", "27718847"),
                              ("crossref_metadata", None), ("openalex", None), ("doi.org", None)):
            with self.subTest(via=via):
                self.assertEqual(_corrected_pmid(correction, [dict(row, via=via)]), expected)

    def test_correction_pmid_wins(self):
        self.assertEqual(_corrected_pmid({"pmid": "27718847"}, []), "27718847")

    def test_one_edit_pmid_correction_recovers_and_a_distant_one_does_not(self):
        ref = _pmid_ref(RECK + " PMID: 27718846.", "27718846")
        result = dict(_epmc_record(pmid="27718846", matched_title="Unrelated findings in another field",
                                   identifiers={"pmid": "27718846", "doi": "10.9999/other"}),
                      declared_identifier_verdict=CONTRADICTED)
        near = {"status": "resolved", "via": "pubmed", "pmid": "27718847", "matched_title": RECK_TITLE,
                "metadata_match": {"author_match": True}}
        far = dict(near, pmid="29658856")
        out = _project_recovered_content(result, near, ref, [])
        self.assertIs(out["identifier_error_recovered"], True)
        out["identifier_fallback"] = {"status": "resolved"}
        self.assertEqual(_mismatch_adjudication(ref, out)[1], "verified_with_identifier_error")
        self.assertIs(_project_recovered_content(result, far, ref, []), result)

    def test_doi_to_pmid_lookup_is_an_attempt_row_whether_it_answers_or_fails(self):
        ref = _pmid_ref(RECK + " PMID: 27718846.", "27718846")
        result = dict(_epmc_record(pmid="27718846", matched_title="Unrelated findings in another field",
                                   identifiers={"pmid": "27718846", "doi": "10.9999/other"}),
                      declared_identifier_verdict=CONTRADICTED)
        crossref = {"status": "resolved", "via": "crossref_metadata", "matched_title": RECK_TITLE,
                    "identifiers": {"doi": "10.1056/NEJMoa1606774"}, "metadata_match": {"author_match": True}}
        answered = {"status": "resolved", "via": "europepmc",
                    "identifiers": {"doi": "10.1056/NEJMoa1606774", "pmid": "27718847"}}
        failed = {"status": "unresolved", "via": "europepmc", "reason": "network: URLError"}
        for label, lookup, recovered in (("answered", answered, True), ("failed", failed, False)):
            attempts = []
            with mock.patch.object(resolve, "_europepmc", return_value=lookup) as europepmc:
                out = _project_recovered_content(result, crossref, ref, attempts)
            with self.subTest(label):
                europepmc.assert_called_once_with(None, "10.1056/NEJMoa1606774", None)
                row, = attempts
                self.assertEqual((row["via"], row["status"], row["enrichment_only"]),
                                 ("europepmc", lookup["status"], True))
                self.assertEqual(out is not result, recovered)

    def test_isbn_reference_makes_no_doi_to_pmid_lookup(self):
        ref = _isbn_ref("Hastie T. Elements. 2009. ISBN 978-0-387-84857-0.", "9780387848570")
        result = dict(_catalog_record(), declared_identifier_verdict=CONTRADICTED)
        crossref = {"status": "resolved", "via": "crossref_metadata", "matched_title": "T",
                    "identifiers": {"doi": "10.1056/NEJMoa1606774"}}
        attempts = []
        with mock.patch.object(resolve, "_europepmc") as europepmc:
            self.assertIs(_project_recovered_content(result, crossref, ref, attempts), result)
        europepmc.assert_not_called()
        self.assertEqual(attempts, [])


class CatalogAuthorRowTests(unittest.TestCase):
    """I3: no family name is invented from the last word of a catalog name."""

    def _rows(self, *names):
        return _catalog_author_rows({"matched_author_records": [{"name": n} for n in names]})

    def test_personal_name_stands_whole_and_a_group_name_carries_no_family(self):
        for name in ("Martin Luther King Jr.", "Liu Cixin"):
            with self.subTest(name=name):
                self.assertEqual(self._rows(name), [{"name": name, "family": name}])
        for name in ("Planck Collaboration", "American Psychiatric Association"):
            with self.subTest(name=name):
                self.assertEqual(self._rows(name), [{"name": name}])

    def test_family_first_catalog_name_keeps_its_family(self):
        self.assertEqual(self._rows("Hastie, Trevor"), [{"name": "Hastie, Trevor", "family": "hastie"}])

    def test_corporate_author_is_not_contradicted_by_its_acronym(self):
        record = _catalog_record(
            matched_title="Diagnostic and Statistical Manual of Mental Disorders", matched_year=2013,
            matched_authors=["American Psychiatric Association"],
            matched_author_records=[{"name": "American Psychiatric Association"}])
        raw = ("APA. Diagnostic and Statistical Manual of Mental Disorders. 5th ed. "
               "Arlington: APA Publishing; 2013. ISBN 978-0-89042-554-1.")
        ref = _isbn_ref(raw, "9780890425541", ("APA",))
        self.assertNotEqual(_verdict(ref, record), CONTRADICTED)

    def test_generational_suffix_and_family_first_names_are_not_contradicted(self):
        for name, citation_author, title in (
            ("Martin Luther King Jr.", "King ML", "Why We Can't Wait and Other Reflections"),
            ("Liu Cixin", "Liu C", "The Three-Body Problem and Other Stories"),
        ):
            record = _catalog_record(
                matched_title=title, matched_year=2014, matched_authors=[name],
                matched_author_records=[{"name": name}])
            raw = f"{citation_author}. {title}. New York: Publisher; 2014. ISBN 978-0-387-84857-0."
            with self.subTest(name=name):
                ref = _isbn_ref(raw, "9780387848570", (citation_author,))
                self.assertNotEqual(_verdict(ref, record), CONTRADICTED)


class IsbnBylineWholeWordTests(unittest.TestCase):
    """N1: a given name or a fragment of a word is never a cited family."""

    LONG = "A Comprehensive Treatment of Reinforcement Learning Methods and Their Applications"

    def _record(self, name, title, year):
        return _catalog_record(
            matched_title=title, matched_year=year, matched_authors=[name],
            matched_author_records=[{"name": name}])

    def test_short_family_against_a_given_name_is_never_agreed(self):
        for author, name, title, year in (
            ("Ma J", "Thomas Baldwin", self.LONG + " Volume Two", 2019),
            ("Ng A", "Irving Fisher", "The Purchasing Power of Money and Its Determination", 2018),
            ("Paul R", "Paul Graham", "Hackers and Painters: Big Ideas from the Computer Age", 2004),
            ("Li W", "Elizabeth Tyler", "Quantitative Methods for the Analysis of Social Networks", 2009),
        ):
            record = self._record(name, title, year)
            cited_title = self.LONG if author != "Paul R" else "Critical Thinking"
            raw = f"{author}. {cited_title}. New York: Publisher; {year}. ISBN 978-0-387-84857-0."
            ref = _isbn_ref(raw, "9780387848570", (author,))
            ref["title"], ref["year"] = cited_title, year
            with self.subTest(author=author):
                # None leaves the legacy title-overlap rule, which does not agree it either.
                self.assertIn(_verdict(ref, record), {None, CONTRADICTED, UNCORROBORATED})

    def test_authorless_head_with_a_foreign_initial_is_not_agreed(self):
        record = self._record(
            "Paul Graham", "Hackers and Painters: Big Ideas from the Computer Age", 2004)
        ref = _isbn_ref("Paul R. Critical Thinking. New York: Publisher; 2004. ISBN 978-0-387-84857-0.",
                        "9780387848570")
        ref["title"] = "Critical Thinking"
        self.assertNotEqual(_verdict(ref, record), AGREES)

    def test_whole_word_family_and_initial_still_agree(self):
        record = self._record(
            "Elizabeth Tyler", "Quantitative Methods for the Analysis of Social Networks", 2009)
        raw = ("Tyler E. Metodi quantitativi per l'analisi delle reti sociali. "
               "New York: Publisher; 2009. ISBN 978-0-387-84857-0.")
        ref = _isbn_ref(raw, "9780387848570", ("Tyler E",))
        ref["title"] = "Metodi quantitativi per l'analisi delle reti sociali"
        self.assertEqual(_verdict(ref, record), AGREES)


class IsbnOrganisationAndFamilyShapeTests(unittest.TestCase):
    """T1, T2, T4: organisations accuse no person; multi-word families match whole words."""

    def test_organisation_authors_carry_no_family_and_contradict_no_person(self):
        for organisation, title, cited_title, persons, year in (
            ("World Health Organization", "WHO classification of tumours of haematopoietic and lymphoid tissues",
             "WHO classification of tumours of haematopoietic and lymphoid tissues, revised 4th edition",
             ("Swerdlow SH", "Campo E", "Harris NL"), 2017),
            ("American Joint Committee on Cancer", "AJCC cancer staging manual",
             "AJCC cancer staging manual, eighth edition", ("Amin MB", "Edge SB", "Greene FL"), 2017),
            ("National Research Council", "How people learn",
             "How people learn: brain, mind, experience, and school", ("Bransford JD", "Brown AL"), 2000),
        ):
            record = _catalog_record(
                matched_title=title, matched_year=year, matched_authors=[organisation],
                matched_author_records=[{"name": organisation}])
            self.assertEqual(_catalog_author_rows(record), [{"name": organisation}])
            raw = f"{', '.join(persons)}. {cited_title}. City: Publisher; {year}. ISBN 978-0-387-84857-0."
            ref = _isbn_ref(raw, "9780387848570", persons)
            ref["title"] = cited_title
            with self.subTest(organisation=organisation):
                self.assertNotEqual(_verdict(ref, record), CONTRADICTED)

    def test_organisation_acronym_matches_only_an_organisation(self):
        rows = _catalog_author_rows({"matched_author_records": [
            {"name": "American Psychiatric Association"}, {"name": "World Health Organization"}]})
        for author, expected in (("APA", True), ("WHO", True), ("Kim J", False)):
            ref = {"authors": [author], "title": "T", "raw_entry": "x"}
            with self.subTest(author=author):
                self.assertEqual(_isbn_byline_matches(ref, rows), expected)
        person_rows = _catalog_author_rows({"matched_author_records": [{"name": "Karl Ian Marx"}]})
        self.assertFalse(_isbn_byline_matches(
            {"authors": ["Kim J"], "title": "T", "raw_entry": "x"}, person_rows))

    def test_multi_word_families_match_whole_words_with_particles_dropped(self):
        for cited, catalog in (
            ("van der Waals JD", "Johannes Diderik van der Waals"),
            ("Van Rossum G", "Guido van Rossum"),
            ("Van Rossum G", "Rossum, Guido van"),
            ("de Beauvoir S", "Simone de Beauvoir"),
            ("García Márquez G", "Gabriel García Márquez"),
            ("Rodriguez Abreu D", "Delvys Rodriguez-Abreu"),
            ("Liu C", "Liu Cixin"), ("Cixin L", "Liu Cixin"),
        ):
            with self.subTest(cited=cited, catalog=catalog):
                self.assertTrue(_cited_is_catalog_name(cited, catalog))

    def test_no_fragment_or_wrong_initial_matches(self):
        for cited, catalog in (
            ("Ma J", "Thomas Baldwin"), ("Ng A", "Irving Fisher"), ("Paul R", "Paul Graham"),
            ("Li W", "Elizabeth Tyler"), ("Kim J", "Karl Ian Marx"),
            ("Van Rossum H", "Guido van Rossum"), ("Waals K", "Johannes Diderik van der Waals"),
            ("Rossum G", "Gareth Rossumsen"), ("Garcia M", "Gabriel García Márquez"),
        ):
            with self.subTest(cited=cited, catalog=catalog):
                self.assertFalse(_cited_is_catalog_name(cited, catalog))

    def test_own_multi_word_author_agrees_with_a_translated_title(self):
        record = _catalog_record(
            matched_title="Pattern Recognition and Machine Learning", matched_year=2006,
            matched_authors=["Gabriel García Márquez"],
            matched_author_records=[{"name": "Gabriel García Márquez"}])
        title = "Riconoscimento di forme e apprendimento automatico"
        ref = _isbn_ref(f"García Márquez G. {title}. New York: Springer; 2006. ISBN 978-0-387-31073-2.",
                        "9780387310732", ("García Márquez G",))
        ref["title"] = title
        self.assertEqual(_verdict(ref, record), AGREES)


class IsbnTranslatedTitleGuardTests(unittest.TestCase):
    """I2: a catalog record has no volume or pages; own byline plus the year suffices."""

    PRML = _catalog_record(
        matched_title="Pattern Recognition and Machine Learning", matched_year=2006,
        matched_authors=["Christopher M. Bishop"],
        matched_author_records=[{"name": "Christopher M. Bishop"}],
    )
    TITLE = "Riconoscimento di forme e apprendimento automatico"
    TRANSLATED = ("Bishop C. Riconoscimento di forme e apprendimento automatico. "
                  "New York: Springer; 2006. ISBN 978-0-387-31073-2.")

    def _verdict(self, raw):
        ref = _isbn_ref(raw, "9780387310732")
        ref["title"] = self.TITLE  # the parser does not split a translated book title reliably
        return _verdict(ref, self.PRML)

    def test_own_byline_and_agreeing_year_agree(self):
        self.assertEqual(self._verdict(self.TRANSLATED), AGREES)

    def test_foreign_byline_or_wrong_year_does_not_agree(self):
        foreign = self.TRANSLATED.replace("Bishop C", "Kahneman D, Tversky A")
        wrong_year = self.TRANSLATED.replace("2006", "2015")
        for label, raw in (("foreign byline", foreign), ("wrong year", wrong_year)):
            with self.subTest(label):
                self.assertEqual(self._verdict(raw), CONTRADICTED)


class AdjudicationVersionTests(unittest.TestCase):
    def test_rule_version_is_bumped(self):
        self.assertEqual(RULE_VERSION, "bibliographic-adjudication/v12")

    def test_pmid_and_isbn_mismatch_become_other_work_refutations(self):
        for field, value in (("pmid", "27718847"), ("isbn", "9780387848570")):
            ref = {field: value, "raw_entry": "r", "doi": None}
            result = {"status": "resolved", "via": "europepmc", "matched_title": "Other work",
                      "declared_identifier_verdict": CONTRADICTED}
            verdict = adjudicate_bibliographic_evidence(
                ref, status="identifier_mismatch", evidence={}, result=result, attempts=[])
            with self.subTest(field=field):
                self.assertEqual(verdict["outcome"], "refuted")
                self.assertEqual(
                    [(r["kind"], r["field"]) for r in verdict["refutations"]],
                    [("identifier_targets_other_work", field)])


class BookSubtitleCandidateTests(unittest.TestCase):
    ROUTE = {"title": "The Elements of Statistical Learning: Data Mining, Inference",
             "first_author_surname": "Hastie"}
    SHORT = {"title": "The Elements of Statistical Learning", "first_author_surname": "Hastie"}

    def test_catalog_main_title_matches_a_subtitled_citation_under_the_cited_author(self):
        ref = {"year": 2009, "isbn": None}
        self.assertTrue(books._catalog_candidate_matches(
            self.ROUTE, ref, "The Elements of Statistical Learning",
            ["Trevor Hastie", "Robert Tibshirani"]))
        self.assertTrue(books._catalog_candidate_matches(
            self.SHORT, ref, "The Elements of Statistical Learning", ["Trevor Hastie"]))

    def test_other_title_or_other_first_author_is_still_rejected(self):
        ref = {"year": 2009, "isbn": None}
        self.assertFalse(books._catalog_candidate_matches(
            self.ROUTE, ref, "An Introduction to Statistical Learning", ["Trevor Hastie"]))
        self.assertFalse(books._catalog_candidate_matches(
            self.ROUTE, ref, "The Elements of Statistical Learning", ["Gareth James"]))
        self.assertFalse(books._catalog_candidate_matches(
            self.ROUTE, ref, "The Elements", ["Trevor Hastie"]))
        self.assertFalse(books._catalog_candidate_matches(
            self.ROUTE, ref, "The Elements of Statistical Learning", []))

    def test_title_route_result_carries_truthful_metadata_match(self):
        ref = {"year": 2009}
        match = books._title_route_metadata_match(
            self.ROUTE, ref, "The Elements of Statistical Learning", ["Trevor Hastie"], 2009)
        self.assertIs(match["author_match"], True)
        self.assertIs(match["year_match"], True)
        self.assertGreaterEqual(match["title_overlap"], 0.90)
        other_year = books._title_route_metadata_match(
            self.ROUTE, {"year": 2001}, "The Elements of Statistical Learning", ["T Hastie"], 2009)
        self.assertIsNot(other_year["year_match"], False)

    def test_title_route_match_reports_the_catalogs_own_first_author_and_computed_overlap(self):
        match = books._title_route_metadata_match(
            self.ROUTE, {"year": 2009}, "The Elements of Statistical Learning",
            ["Trevor  Hastie", "Robert Tibshirani"], 2009)
        self.assertEqual(match["matched_first_author"], "Trevor Hastie")
        self.assertEqual(match["cited_first_author"], "Hastie")
        self.assertIs(match["author_match"], True)
        # A catalog title that shares fewer words with the citation reports its real overlap.
        partial = books._title_route_metadata_match(
            {"title": "Statistical Learning Theory and Practice in Modern Research",
             "first_author_surname": "Hastie"},
            {"year": 2009}, "Statistical Learning Theory and Applications in Industry",
            ["Gareth James"], 2009)
        self.assertLess(partial["title_overlap"], 1.0)
        self.assertIs(partial["author_match"], False)
        self.assertEqual(partial["matched_first_author"], "Gareth James")

    def test_title_route_match_can_be_stored_in_the_run_database(self):
        # OpenLibrary gives the year as an integer, Google Books as a date string.
        for year, stored in ((2009, 2009), ("2009", 2009), ("2009-02-09", 2009), (None, None), ("n.d.", None)):
            with self.subTest(year=year):
                match = books._title_route_metadata_match(
                    self.ROUTE, {"year": 2009}, "The Elements of Statistical Learning", ["Trevor Hastie"], year)
                self.assertEqual(_validate_metadata_match(match), match)
                self.assertEqual(match["matched_year"], stored)
                self.assertIs(match["year_match"], True if stored else None)


if __name__ == "__main__":
    unittest.main()
