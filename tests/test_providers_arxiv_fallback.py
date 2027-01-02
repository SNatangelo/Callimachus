# tests/test_providers_arxiv_fallback.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Offline regression tests for incremental arXiv fallback behaviour."""

from __future__ import annotations

import unittest
import urllib.error
import urllib.parse
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403
from core.resolve.providers import arxiv


def _atom(title="Attention Is All You Need", author="Ashish Vaswani", year=2017, published=None):
    if published is None:
        published = f"{year}-06-12T00:00:00Z"
    return f'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
    <id>http://arxiv.org/abs/1706.03762v5</id><title>{title}</title>
    <published>{published}</published><summary>Abstract.</summary>
    <author><name>{author}</name></author></entry></feed>'''.encode()


def _atom_entry(
    *, arxiv_id="1706.03762v5", entry_url=None,
    title="Attention Is All You Need", author_xml="",
):
    if entry_url is None:
        entry_url = f"http://arxiv.org/abs/{arxiv_id}"
    return f'''<entry>
    <id>{entry_url}</id><title>{title}</title>
    <published>2017-06-12T00:00:00Z</published><summary>Abstract.</summary>
    {author_xml}</entry>'''


def _atom_feed(*entries):
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        + "".join(entries)
        + "</feed>"
    ).encode()


_BIBTEX_REF = {
    "title": "Attention Is All You Need",
    "raw_entry": (
        "@inproceedings{hm-7f9a, author={Ashish Vaswani and Noam Shazeer}, "
        "title={Attention Is All You Need}, booktitle={NeurIPS}, year={2017}}"
    ),
    "authors": ["Ashish Vaswani", "Noam Shazeer"],
    "first_author": "Vaswani",
    "year": 2017,
    "source_type": "article",
}


def _ref_for_year(year):
    ref = dict(_BIBTEX_REF)
    if year is None:
        ref.pop("year")
        ref["raw_entry"] = ref["raw_entry"].replace(", year={2017}", "")
    else:
        ref["year"] = year
        ref["raw_entry"] = ref["raw_entry"].replace("year={2017}", f"year={year}")
    return ref


class TestArxivFallback(unittest.TestCase):
    def _discover_with_atom_year(self, ref, atom_year):
        from core.resolve import service as resolve

        with mock.patch.object(resolve, "_get", return_value=(200, _atom(year=atom_year))):
            return arxiv.discover(ref)

    def _adjudicate_arxiv_result(self, ref, result):
        from core.resolve.bibliographic_adjudication import (
            adjudicate_bibliographic_evidence,
        )

        evidence = {
            "minimum_checks_completed": True,
            "has_searchable_title": bool(ref.get("title")),
            "has_year": ref.get("year") is not None,
            "metadata_match": result.get("metadata_match"),
            "existence_confidence": result.get("existence_confidence"),
        }
        return adjudicate_bibliographic_evidence(
            ref,
            status=result["status"],
            evidence=evidence,
            result=result,
            attempts=[result],
        )

    def test_complete_selected_atom_byline_builds_pinned_arxiv_receipt(self):
        from core.selected_metadata_receipt import selected_metadata_receipt_matches
        from core.resolve import service as resolve

        ref = dict(_BIBTEX_REF)
        atom = _atom_feed(_atom_entry(author_xml=(
            "<author><name>Ashish Vaswani</name></author>"
            "<author><name>Noam Shazeer</name></author>"
        )))
        with mock.patch.object(resolve, "_get", return_value=(200, atom)):
            result = arxiv.discover(ref)

        receipt = result["selected_metadata_receipt"]
        self.assertEqual(receipt["provider"], "arxiv")
        self.assertEqual(
            receipt["record_identity"],
            {"scheme": "arxiv_id", "value": "1706.03762"},
        )
        self.assertEqual(receipt["selected_identifiers"], [
            {"scheme": "arxiv_id", "value": "1706.03762"},
            {"scheme": "url", "value": "http://arxiv.org/abs/1706.03762v5"},
        ])
        projection = receipt["author_projection"]
        self.assertEqual(projection["source_field"], "atom:author")
        self.assertEqual(projection["source_item_count"], 2)
        self.assertEqual(projection["retained_source_indexes"], [0, 1])
        self.assertTrue(projection["projection_lossless"])
        self.assertTrue(projection["order_preserved"])
        self.assertEqual(projection["records"], [
            {"name": "Ashish Vaswani"}, {"name": "Noam Shazeer"},
        ])
        self.assertEqual(result["matched_author_records"], projection["records"])

        resolution = dict(result, identity={
            "is_strong": True,
            "scheme": "arxiv_id",
            "value": "1706.03762",
        })
        self.assertEqual(selected_metadata_receipt_matches(resolution), receipt)

    def test_selected_atom_receipt_rejects_incomplete_or_ambiguous_byline(self):
        from core.resolve import service as resolve

        ref = dict(_BIBTEX_REF)
        cases = {
            "missing author name": _atom_feed(_atom_entry(
                author_xml=(
                    "<author><name>Ashish Vaswani</name></author>"
                    "<author><email>noam@example.test</email></author>"
                ),
            )),
            "duplicate author names": _atom_feed(_atom_entry(
                author_xml=(
                    "<author><name>Ashish Vaswani</name>"
                    "<name>Ashish V.</name></author>"
                ),
            )),
            "truncated et al author": _atom_feed(_atom_entry(author_xml=(
                "<author><name>Ashish Vaswani</name></author>"
                "<author><name>Noam Shazeer et al.</name></author>"
            ))),
            "anonymous author": _atom_feed(_atom_entry(author_xml=(
                "<author><name>Ashish Vaswani</name></author>"
                "<author><name>Anonymous Authors</name></author>"
            ))),
            "ellipsis author": _atom_feed(_atom_entry(author_xml=(
                "<author><name>Ashish Vaswani</name></author>"
                "<author><name>Noam Shazeer…</name></author>"
            ))),
            "unversioned Atom ID": _atom_feed(_atom_entry(
                arxiv_id="1706.03762",
                author_xml="<author><name>Ashish Vaswani</name></author>",
            )),
            "multiple versions": _atom_feed(
                _atom_entry(
                    arxiv_id="1706.03762v4",
                    author_xml="<author><name>Ashish Vaswani</name></author>",
                ),
                _atom_entry(
                    arxiv_id="1706.03762v5",
                    author_xml="<author><name>Ashish Vaswani</name></author>",
                ),
            ),
            "same title with a distinct arXiv ID": _atom_feed(
                _atom_entry(author_xml=(
                    "<author><name>Ashish Vaswani</name></author>"
                    "<author><name>Noam Shazeer</name></author>"
                )),
                _atom_entry(
                    arxiv_id="2301.01234v1",
                    author_xml=(
                        "<author><name>Ashish Vaswani</name></author>"
                        "<author><name>Another Author</name></author>"
                    ),
                ),
            ),
            "case-only title collision": _atom_feed(
                _atom_entry(author_xml=(
                    "<author><name>Ashish Vaswani</name></author>"
                    "<author><name>Noam Shazeer</name></author>"
                )),
                _atom_entry(
                    arxiv_id="2301.01234v1",
                    title="ATTENTION IS ALL YOU NEED",
                    author_xml=(
                        "<author><name>Ashish Vaswani</name></author>"
                        "<author><name>Another Author</name></author>"
                    ),
                ),
            ),
            "punctuation-only title collision": _atom_feed(
                _atom_entry(author_xml=(
                    "<author><name>Ashish Vaswani</name></author>"
                    "<author><name>Noam Shazeer</name></author>"
                )),
                _atom_entry(
                    arxiv_id="2301.01234v1",
                    title="Attention Is All You Need.",
                    author_xml=(
                        "<author><name>Ashish Vaswani</name></author>"
                        "<author><name>Another Author</name></author>"
                    ),
                ),
            ),
        }
        for label, atom in cases.items():
            with self.subTest(case=label):
                with mock.patch.object(resolve, "_get", return_value=(200, atom)):
                    result = arxiv.discover(ref)

                self.assertEqual(result["status"], "resolved")
                self.assertNotIn("selected_metadata_receipt", result)
                self.assertNotIn("matched_author_records", result)

        truncated_ref = dict(
            _BIBTEX_REF,
            authors=["Ashish Vaswani", "Noam Shazeer et al."],
        )
        complete_atom = _atom_feed(_atom_entry(author_xml=(
            "<author><name>Ashish Vaswani</name></author>"
            "<author><name>Noam Shazeer</name></author>"
        )))
        with mock.patch.object(resolve, "_get", return_value=(200, complete_atom)):
            result = arxiv.discover(truncated_ref)
        self.assertEqual(result["status"], "resolved")
        self.assertNotIn("selected_metadata_receipt", result)
        self.assertNotIn("matched_author_records", result)

    def test_optional_receipt_does_not_reject_atom_ids_with_ports_or_userinfo(self):
        from core.resolve import service as resolve
        from xml.etree import ElementTree as ET

        ref = dict(_BIBTEX_REF)
        author_xml = (
            "<author><name>Ashish Vaswani</name></author>"
            "<author><name>Noam Shazeer</name></author>"
        )
        for atom_url in (
            "https://arxiv.org:443/abs/1706.03762v5",
            "https://reader@arxiv.org/abs/1706.03762v5",
        ):
            with self.subTest(atom_url=atom_url):
                atom = _atom_feed(_atom_entry(
                    entry_url=atom_url,
                    author_xml=author_xml,
                ))
                with mock.patch.object(resolve, "_get", return_value=(200, atom)):
                    result = arxiv.discover(ref)

                self.assertEqual(result["status"], "resolved")
                self.assertNotIn("selected_metadata_receipt", result)
                self.assertNotIn("matched_author_records", result)

                root = ET.fromstring(atom)
                entry = root.find("{http://www.w3.org/2005/Atom}entry")
                ns = {"atom": "http://www.w3.org/2005/Atom"}
                self.assertIsNotNone(entry)
                self.assertIsNone(arxiv._complete_selected_atom_byline(
                    entry, [entry], ns, "1706.03762", "Attention Is All You Need",
                ))

    def test_doi_present_references_keep_their_existing_provider_dto(self):
        from core.resolve import service as resolve

        ref = dict(_BIBTEX_REF, doi="10.1234/published-work")
        atom = _atom_feed(_atom_entry(author_xml=(
            "<author><name>Ashish Vaswani</name></author>"
            "<author><name>Noam Shazeer</name></author>"
        )))
        with mock.patch.object(resolve, "_get", return_value=(200, atom)):
            result = arxiv.discover(ref)

        self.assertEqual(result["status"], "resolved")
        self.assertNotIn("matched_author_records", result)
        self.assertNotIn("selected_metadata_receipt", result)
        self.assertIn("_arxiv_selected_publication_context", result)

    def test_unicode_equivalent_competing_title_withholds_optional_receipt(self):
        from core.resolve import service as resolve

        ref = {
            "title": "Café Research Systems",
            "raw_entry": "@inproceedings{x, author={Ashish Vaswani and Noam Shazeer}, title={Café Research Systems}}",
            "authors": ["Ashish Vaswani", "Noam Shazeer"],
            "first_author": "Vaswani",
            "source_type": "article",
        }
        atom = _atom_feed(
            _atom_entry(
                title="Café Research Systems",
                author_xml=(
                    "<author><name>Ashish Vaswani</name></author>"
                    "<author><name>Noam Shazeer</name></author>"
                ),
            ),
            _atom_entry(
                arxiv_id="2301.01234v1",
                title="Cafe\u0301 Research Systems",
                author_xml=(
                    "<author><name>Ashish Vaswani</name></author>"
                    "<author><name>Another Author</name></author>"
                ),
            ),
        )
        with mock.patch.object(resolve, "_get", return_value=(200, atom)):
            result = arxiv.discover(ref)

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["matched_title"], "Café Research Systems")
        self.assertNotIn("matched_author_records", result)
        self.assertNotIn("selected_metadata_receipt", result)

    def test_arxiv_submission_year_does_not_refute_unbound_conference_year(self):
        from core.resolve import service as resolve
        from core.resolve.bibliographic_adjudication import (
            adjudicate_bibliographic_evidence,
        )

        ref = dict(_BIBTEX_REF, year=2034)
        ref["raw_entry"] = ref["raw_entry"].replace("year={2017}", "year={2034}")
        with mock.patch.object(resolve, "_get", return_value=(200, _atom(year=2021))):
            result = arxiv.discover(ref)

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["via"], "arxiv_search")
        self.assertEqual(result["metadata_match"].get("matched_year"), 2021)
        evidence = {
            "minimum_checks_completed": True,
            "has_searchable_title": True,
            "has_year": True,
            "metadata_match": result["metadata_match"],
            "existence_confidence": result.get("existence_confidence"),
        }
        verdict = adjudicate_bibliographic_evidence(
            ref,
            status=result["status"],
            evidence=evidence,
            result=result,
            attempts=[result],
        )

        self.assertNotIn(
            "year_mismatch",
            [item["kind"] for item in verdict["refutations"]],
        )
        self.assertIs(result["metadata_match"].get("year_match"), False)

    def test_matching_arxiv_source_year_has_no_refutation(self):
        ref = _ref_for_year(2021)
        result = self._discover_with_atom_year(ref, 2021)

        self.assertEqual(result["metadata_match"].get("matched_year"), 2021)
        self.assertIs(result["metadata_match"].get("year_match"), True)
        self.assertNotIn("year_mismatch_plausible", result["metadata_match"])
        verdict = self._adjudicate_arxiv_result(ref, result)
        self.assertEqual(verdict["refutations"], [])

    def test_missing_cited_year_preserves_unknown_profile(self):
        ref = _ref_for_year(None)
        result = self._discover_with_atom_year(ref, 2021)

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["metadata_match"].get("matched_year"), 2021)
        self.assertNotIn("year_match", result["metadata_match"])
        verdict = self._adjudicate_arxiv_result(ref, result)
        self.assertEqual(verdict["refutations"], [])

    def test_malformed_atom_published_year_preserves_unknown_profile(self):
        from core.resolve import service as resolve

        ref = _ref_for_year(2034)
        for malformed_published in (
            "2021-not-a-datetime",
            "2021-13-40T00:00:00Z",
            "2021-06-12",
            "2021-06-12T00",
            "2021-06-12T00:00:00",
            "2021-06-12T00:00Z",
            "2021-W01-1T00:00:00Z",
            "20210612T000000Z",
            "2021-06-12T00:00:00+25:00",
        ):
            with self.subTest(published=malformed_published):
                malformed_atom = _atom(published=malformed_published)
                with mock.patch.object(resolve, "_get", return_value=(200, malformed_atom)):
                    result = arxiv.discover(ref)

                self.assertEqual(result["status"], "resolved")
                self.assertIsNone(result["metadata_match"].get("matched_year"))
                self.assertNotIn("year_match", result["metadata_match"])
                verdict = self._adjudicate_arxiv_result(ref, result)
                self.assertEqual(verdict["refutations"], [])

    def test_valid_atom_published_rfc3339_timestamps_supply_source_year(self):
        from core.resolve import service as resolve

        ref = _ref_for_year(2021)
        for published in (
            "2021-06-12T00:00:00Z",
            "2021-06-12T00:00:00+02:00",
            "2021-06-12T00:00:00.123456Z",
            "2021-06-12T00:00:00.123456-05:30",
        ):
            with self.subTest(published=published):
                with mock.patch.object(
                    resolve, "_get", return_value=(200, _atom(published=published)),
                ):
                    result = arxiv.discover(ref)

                self.assertEqual(result["status"], "resolved")
                self.assertEqual(result["metadata_match"].get("matched_year"), 2021)
                self.assertIs(result["metadata_match"].get("year_match"), True)
                verdict = self._adjudicate_arxiv_result(ref, result)
                self.assertEqual(verdict["refutations"], [])

    def test_one_year_conference_preprint_gap_is_plausible(self):
        ref = _ref_for_year(2022)
        result = self._discover_with_atom_year(ref, 2021)

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["metadata_match"].get("matched_year"), 2021)
        self.assertIs(result["metadata_match"].get("year_match"), False)
        self.assertIs(result["metadata_match"].get("year_mismatch_plausible"), True)
        verdict = self._adjudicate_arxiv_result(ref, result)
        self.assertEqual(verdict["refutations"], [])

    def test_exact_arxiv_doi_without_cited_year_preserves_identifier_path(self):
        from core.resolve import service as resolve

        ref = _ref_for_year(None)
        ref["doi"] = "10.48550/arXiv.1706.03762"
        calls = []

        def get(url, **_kwargs):
            calls.append(url)
            params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            self.assertEqual(params, {"id_list": ["1706.03762"]})
            return 200, _atom(year=2021)

        with mock.patch.object(resolve, "_get", side_effect=get):
            result = arxiv.discover(ref)

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["metadata_match"].get("matched_year"), 2021)
        self.assertNotIn("year_match", result["metadata_match"])
        verdict = self._adjudicate_arxiv_result(ref, result)
        self.assertEqual(verdict["refutations"], [])

    def test_explicit_arxiv_doi_uses_exact_id_metadata_before_title_search(self):
        from core.resolve import service as resolve

        ref = dict(_BIBTEX_REF, doi="10.48550/arXiv.1706.03762")
        original_doi = ref["doi"]
        calls = []

        def get(url, **_kwargs):
            calls.append(url)
            params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            self.assertEqual(params, {"id_list": ["1706.03762"]})
            return 200, _atom()

        with mock.patch.object(resolve, "_get", side_effect=get):
            result = arxiv.discover(ref)

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["via"], "arxiv_search")
        self.assertEqual(result["matched_title"], _BIBTEX_REF["title"])
        self.assertIn("arXiv DOI identifier lookup", result["reason"])
        self.assertNotIn("resolved_identifier", result)
        self.assertNotIn("arxiv_published_relation_certificate", result.get("metadata_match", {}))
        self.assertEqual(ref["doi"], original_doi)

    def test_exact_arxiv_doi_corroborates_a_complete_first_name_and_surname(self):
        from core.infra.db.resolve_attempt_storage import validate_resolve_attempts
        from core.resolve import service as resolve

        title = "A Geometric Method for Sparse Spectral Graph Embeddings"
        ref = {
            "title": title,
            "raw_entry": f"Roberto Balestri. {title}. 2017. doi:10.48550/arXiv.1706.03762v5.",
            "ay_surname": "roberto",
            "year": 2017,
            "doi": "10.48550/arXiv.1706.03762v5",
            "source_type": "article",
        }
        correct_author = "<author><name>Roberto Balestri</name></author>"
        wrong_author = "<author><name>Andrea Balestri</name></author>"
        exact = _atom_feed(_atom_entry(title=title, author_xml=correct_author))
        joined_names = b"Roberto Balestri and Andrea Costa"
        multiple = dict(ref, raw_entry=ref["raw_entry"].replace(
            "Roberto Balestri", joined_names.decode(),
        ))
        cases = (
            ("full-name match", ref, exact, "resolved"),
            ("same surname only", ref, exact.replace(
                correct_author.encode(), wrong_author.encode(),
            ), "unverified"),
            ("match only as coauthor", ref, exact.replace(
                correct_author.encode(), (wrong_author + correct_author).encode(),
            ), "unverified"),
            ("inexact title", ref, exact.replace(b"</title>", b" and Applications</title>"), "unverified"),
            ("duplicate title", ref, exact.replace(
                b"</title>", b"</title><title>Unrelated Article</title>",
            ), "unverified"),
            ("nested title", ref, exact.replace(b"</title>", b"<b>Part II</b></title>"), "unverified"),
            ("nested identifier", ref, exact.replace(b"</id>", b"<b>v2</b></id>"), "unverified"),
            ("ambiguous first name", ref, exact.replace(
                b"</name>", b"</name><name>Andrea Balestri</name>",
            ), "unverified"),
            ("non-Atom feed", ref, exact.replace(b"feed", b"other"), "unverified"),
            ("byline is an author list", multiple, exact.replace(
                b"Roberto Balestri", joined_names,
            ), "unverified"),
        )
        for name, reference, body, status in cases:
            with self.subTest(case=name):
                with mock.patch.object(resolve, "_get", return_value=(200, body)):
                    result = arxiv.discover(reference)
                self.assertEqual(result["status"], status)
                if status == "resolved":
                    self.assertIs(result["metadata_match"]["author_match"], True)
                    self.assertEqual(result["metadata_match"]["cited_first_author"], "Roberto Balestri")
                    self.assertEqual(result["metadata_match"]["matched_first_author"], "Roberto Balestri")
                    validate_resolve_attempts([resolve._provider_attempt_view(result)])
                self.assertEqual(reference["ay_surname"], "roberto")

    def test_a_single_author_read_from_the_byline_or_printed_without_accents_is_corroborated(self):
        from core.infra.db.resolve_attempt_storage import validate_resolve_attempts
        from core.resolve import service as resolve

        for raw, key, authors, registered, status in (
            ("Alex Graves", "alex", ["Alex Graves"], "Alex Graves", "resolved"),
            ("Francois Chollet", "francois", None, "Fran\u00e7ois Chollet", "resolved"),
            ("Francois Chollet", "francois", ["Francois Chollet"], "Fran\u00e7ois Chollet", "resolved"),
            ("Fran\u00e7ois Chollet", "francois", ["Fran\u00e7ois Chollet"], "Fran\u00e7ois Chollet", "resolved"),
            ("Francois Chollet", "francois", ["Francois Chollet"], "Fran\u00e7oise Chollet", "unverified"),
            ("Alex Graves", "alex", ["Alex Graves"], "Alan Graves", "unverified"),
            ("Alex Graves", "alex", ["Alex Graves", "Ilya Sutskever"], "Alex Graves", "unverified"),
        ):
            with self.subTest(cited=raw, authors=authors, registered=registered):
                title = "A Geometric Method for Sparse Spectral Graph Embeddings"
                ref = {
                    "title": title, "year": 2017, "doi": "10.48550/arXiv.1706.03762",
                    "ay_surname": key, "source_type": "article",
                    "raw_entry": f"{raw}. {title}. arXiv preprint arXiv:1706.03762, 2017.",
                }
                if authors:
                    ref["authors"] = authors
                atom = _atom_feed(_atom_entry(
                    title=title, author_xml=f"<author><name>{registered}</name></author>",
                ))
                with mock.patch.object(resolve, "_get", return_value=(200, atom)):
                    result = arxiv.discover(ref)
                self.assertEqual(result["status"], status)
                if status == "resolved":
                    self.assertIs(result["metadata_match"]["author_match"], True)
                    validate_resolve_attempts([resolve._provider_attempt_view(result)])

    def test_arxiv_full_name_spacing_preserves_conference_year_assessment(self):
        from core.resolve import service as resolve

        title = "A Geometric Method for Sparse Spectral Graph Embeddings"
        doi = "10.48550/arXiv.1706.03762v1"
        ref = {
            "title": title, "year": 2018, "doi": doi, "ay_surname": "roberto",
            "raw_entry": f"Roberto Balestri. {title}. Conference. 2018. doi:{doi}.",
            "source_type": "article",
        }
        for name in ("Roberto Balestri", "Roberto   Balestri"):
            with self.subTest(author=name):
                atom = _atom_feed(_atom_entry(
                    arxiv_id="1706.03762v1", title=title, author_xml=f"<author><name>{name}</name></author>",
                ))
                with mock.patch.object(resolve, "_get", return_value=(200, atom)):
                    result = arxiv.discover(ref)
                profile = result["metadata_match"]
                self.assertEqual(profile["matched_first_author"], name)
                self.assertIs(profile["year_mismatch_plausible"], True)
                self.assertEqual(self._adjudicate_arxiv_result(ref, result)["identity_status"], "identified")

    def test_explicit_legacy_arxiv_doi_uses_versioned_category_id(self):
        from core.resolve import service as resolve

        doi = "10.48550/arXiv.solv-int/9901001v3"
        ref = dict(_BIBTEX_REF, doi=doi)
        legacy_atom = _atom().replace(
            b"1706.03762v5", b"solv-int/9901001v3",
        )
        calls = []

        def get(url, **_kwargs):
            calls.append(url)
            params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            self.assertEqual(params, {"id_list": ["solv-int/9901001v3"]})
            return 200, legacy_atom

        with mock.patch.object(resolve, "_get", side_effect=get):
            result = arxiv.discover(ref)

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(
            result["fulltext_links"][0]["identity_context"]["identifiers"]["arxiv_id"],
            "solv-int/9901001v3",
        )
        self.assertEqual(
            [item["url"] for item in result["fulltext_links"]],
            [
                "https://arxiv.org/pdf/solv-int/9901001v3.pdf",
                "https://arxiv.org/html/solv-int/9901001v3",
            ],
        )

    def test_explicit_arxiv_doi_conflicts_stop_misleading_title_fallback(self):
        from core.resolve import service as resolve

        citation = {
            "title": "A Geometric Method for Sparse Spectral Graph Embeddings",
            "raw_entry": (
                "A. Vaswani. A Geometric Method for Sparse Spectral Graph Embeddings. 2017."
            ),
            "first_author": "Vaswani",
            "year": 2017,
            "source_type": "article",
        }
        cases = [
            (
                "wrong-title",
                "10.48550/arXiv.1706.03762",
                _atom(
                    title="A Quantitative Study of Solar Battery Inverters in Ocean Environments",
                    author="Ashish Vaswani",
                ),
            ),
            (
                "wrong-author",
                "10.48550/arXiv.1706.03762",
                _atom(title=citation["title"], author="Different Person"),
            ),
            (
                "wrong-id",
                "10.48550/arXiv.1706.03762",
                _atom(title=citation["title"]).replace(
                    b"1706.03762v5", b"9999.99999v5",
                ),
            ),
            (
                "wrong-version",
                "10.48550/arXiv.1706.03762v3",
                _atom(title=citation["title"]),
            ),
            (
                "wrong-legacy-version",
                "10.48550/arXiv.solv-int/9901001v3",
                _atom(title=citation["title"]).replace(
                    b"1706.03762v5", b"solv-int/9901001v2",
                ),
            ),
            (
                "wrong-legacy-host",
                "10.48550/arXiv.solv-int/9901001v3",
                _atom(title=citation["title"]).replace(
                    b"1706.03762v5", b"solv-int/9901001v3",
                ).replace(b"arxiv.org/abs", b"evil.arxiv.org/abs"),
            ),
            (
                "missing-atom-id",
                "10.48550/arXiv.1706.03762",
                _atom(title=citation["title"]).replace(
                    b"<id>http://arxiv.org/abs/1706.03762v5</id>", b"",
                ),
            ),
            (
                "duplicate-atom-id",
                "10.48550/arXiv.1706.03762",
                _atom(title=citation["title"]).replace(
                    b"</id>",
                    b"</id><id>http://arxiv.org/abs/1706.03762v5</id>",
                ),
            ),
        ]
        misleading = _atom(title=citation["title"], author="Ada Vaswani").replace(
            b"1706.03762v5", b"2501.01234v1",
        )

        for name, doi, exact_body in cases:
            with self.subTest(conflict=name):
                ref = dict(citation, doi=doi)
                calls = []

                def get(url, **_kwargs):
                    calls.append(url)
                    params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                    if "id_list" in params:
                        return 200, exact_body
                    return 200, misleading

                with mock.patch.object(resolve, "_get", side_effect=get):
                    result = arxiv.discover(ref)

                self.assertEqual(result["status"], "unverified")
                self.assertEqual(result["via"], "arxiv_search")
                self.assertEqual(len(calls), 1)
                self.assertIn("id_list", urllib.parse.urlsplit(calls[0]).query)
                self.assertEqual(ref["doi"], doi)
                self.assertNotIn("resolved_identifier", result)

    def test_absent_exact_doi_record_falls_back_to_existing_title_search(self):
        from core.resolve import service as resolve

        legacy_atom = _atom().replace(
            b"1706.03762v5", b"solv-int/9901001v3",
        )
        cases = (
            ("empty-feed", "10.48550/arXiv.1706.03762", _atom()),
            ("http-404", "10.48550/arXiv.1706.03762", _atom()),
            ("legacy-empty-feed", "10.48550/arXiv.solv-int/9901001v3", legacy_atom),
        )
        for absence, doi, fuzzy_atom in cases:
            with self.subTest(absence=absence):
                ref = dict(_BIBTEX_REF, doi=doi)
                calls = []

                def get(url, **_kwargs):
                    calls.append(url)
                    params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                    if "id_list" in params:
                        if absence != "http-404":
                            return 200, b'<feed xmlns="http://www.w3.org/2005/Atom" />'
                        raise urllib.error.HTTPError(
                            url, 404, "not found", None, None,
                        )
                    return 200, fuzzy_atom

                with mock.patch.object(resolve, "_get", side_effect=get):
                    result = arxiv.discover(ref)

                self.assertEqual(result["status"], "resolved")
                self.assertIn("arXiv title search match", result["reason"])
                self.assertEqual(len(calls), 2)
                self.assertIn("id_list", urllib.parse.urlsplit(calls[0]).query)
                self.assertIn("search_query", urllib.parse.urlsplit(calls[1]).query)
                if absence == "legacy-empty-feed":
                    self.assertEqual(
                        [item["url"] for item in result["fulltext_links"]],
                        [
                            "https://arxiv.org/pdf/solv-int/9901001v3.pdf",
                            "https://arxiv.org/html/solv-int/9901001v3",
                        ],
                    )

    def test_doi_lookup_miss_cannot_admit_another_id_during_finalization(self):
        from core.resolve import service as resolve

        wrong_work = _atom(title=_BIBTEX_REF["title"], author="Ashish Vaswani").replace(
            b"1706.03762v5", b"2501.01234v1",
        )
        ambiguous_work = _atom(
            title=_BIBTEX_REF["title"], author="Ashish Vaswani",
        ).replace(
            b"</id>",
            b"</id><id>http://arxiv.org/abs/2501.01234v1</id>",
        )
        cases = (
            ("empty-feed", wrong_work),
            ("http-404", wrong_work),
            ("ambiguous-id", ambiguous_work),
        )
        for absence, fuzzy_work in cases:
            with self.subTest(absence=absence):
                ref = {
                    "id": f"r-arxiv-{absence}",
                    "ref_number": 1,
                    "doi": "10.48550/arXiv.1706.03762",
                    "pmid": None,
                    "title": _BIBTEX_REF["title"],
                    "raw_entry": _BIBTEX_REF["raw_entry"],
                    "authors": _BIBTEX_REF["authors"],
                    "first_author": _BIBTEX_REF["first_author"],
                    "year": 2017,
                    "source_type": "article",
                }
                calls = []

                def get(url, **_kwargs):
                    calls.append(url)
                    params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                    if "export.arxiv.org/api/query" in url:
                        if "id_list" in params:
                            if absence != "http-404":
                                return 200, b'<feed xmlns="http://www.w3.org/2005/Atom" />'
                            raise urllib.error.HTTPError(
                                url, 404, "not found", None, None,
                            )
                        if "search_query" in params:
                            return 200, fuzzy_work
                    raise urllib.error.HTTPError(
                        url, 404, "not found", None, None,
                    )

                with mock.patch.object(resolve, "_get", side_effect=get):
                    candidate = arxiv.discover(ref)
                    result = resolve._finalize_discovery(ref, {
                        "result": candidate,
                        "attempts": [candidate],
                    })

                self.assertIn(
                    result["status"], {"unverified", "not_found", "identifier_mismatch"},
                )
                self.assertFalse(any(
                    "2501.01234" in str(item.get("url") or "")
                    or "2501.01234" in str(
                        ((item.get("identity_context") or {}).get("identifiers") or {}).get("arxiv_id")
                        or ""
                    )
                    for item in result.get("fulltext_links") or ()
                    if isinstance(item, dict)
                ))
                self.assertNotEqual(
                    (result.get("metadata_match") or {}).get("matched_arxiv_id"),
                    "2501.01234",
                )
                self.assertIn("2501.01234", candidate["reason"])
                self.assertIn("2501.01234", result["reason"])
                if absence == "ambiguous-id":
                    self.assertIn("ambiguous", candidate["reason"].casefold())
                self.assertTrue(any("id_list" in urllib.parse.urlsplit(url).query for url in calls))
                self.assertTrue(any("search_query" in urllib.parse.urlsplit(url).query for url in calls))

    def test_exact_doi_lookup_preserves_rate_limit_and_provider_cooldown(self):
        from core.fetch.transport.host_limiter import HostCooldownExceeded
        from core.resolve import service as resolve

        ref = dict(_BIBTEX_REF, doi="10.48550/arXiv.1706.03762")
        deferred_errors = (
            resolve._http.ProviderCooldownDeferred(
                not_before=5, provider="arxiv_search",
            ),
            HostCooldownExceeded("export.arxiv.org", 5),
        )
        for error in deferred_errors:
            with self.subTest(error=type(error).__name__):
                calls = []

                def get(url, **_kwargs):
                    calls.append(url)
                    raise error

                with mock.patch.object(resolve, "_get", side_effect=get):
                    with self.assertRaises(type(error)):
                        arxiv.discover(ref)

                self.assertEqual(len(calls), 1)
                self.assertIn("id_list", urllib.parse.urlsplit(calls[0]).query)

        calls = []
        rate_limit = urllib.error.HTTPError(
            "https://export.arxiv.org/api/query", 429,
            "rate limited", None, None,
        )

        def raise_rate_limit(url, **_kwargs):
            calls.append(url)
            raise rate_limit

        with mock.patch.object(resolve, "_get", side_effect=raise_rate_limit):
            result = arxiv.discover(ref)

        self.assertEqual(result["status"], "unresolved")
        self.assertIn("rate_limited", result["reason"])
        self.assertEqual(len(calls), 1)
        self.assertIn("id_list", urllib.parse.urlsplit(calls[0]).query)

    def test_nfkc_is_used_for_fuzzy_queries_without_forcing_admission(self):
        from core.resolve import service as resolve

        original_title = "𝒩-based ＂Improved Math Models＂ ｛in｝ Practice"
        ref = {"title": original_title, "first_author": "Vaswani", "source_type": "article"}
        expected_query = 'ti:"N-based Improved Math Models in Practice"'

        for author, expected_status in (
            ("Ashish Vaswani", "resolved"),
            ("Different Person", "unverified"),
        ):
            with self.subTest(author=author):
                calls = []
                with mock.patch.object(
                    resolve,
                    "_get",
                    side_effect=lambda url, **_kwargs: (
                        calls.append(url) or (200, _atom(
                            title="N-based Improved Math Models in Practice", author=author,
                        ))
                    ),
                ):
                    result = arxiv.discover(ref)

                params = urllib.parse.parse_qs(urllib.parse.urlsplit(calls[0]).query)
                self.assertEqual(params["search_query"], [expected_query])
                self.assertEqual(result["status"], expected_status)
                self.assertEqual(ref["title"], original_title)

    def test_legacy_title_only_search_still_resolves_and_marks_preprint(self):
        from core.resolve import service as resolve

        ref = {"title": "Attention Is All You Need", "source_type": "article"}
        complete_atom = _atom_feed(_atom_entry(author_xml=(
            "<author><name>Ashish Vaswani</name></author>"
            "<author><name>Noam Shazeer</name></author>"
        )))
        calls = []
        with mock.patch.object(
            resolve,
            "_get",
            side_effect=lambda url, **_kwargs: (calls.append(url) or (200, complete_atom)),
        ):
            result = arxiv.discover(ref)

        self.assertEqual(len(calls), 1)
        self.assertIn("search_query=ti%3A", calls[0])
        self.assertEqual(result["status"], "resolved")
        self.assertNotIn("matched_author_records", result)
        self.assertNotIn("selected_metadata_receipt", result)
        self.assertEqual(
            [item["url"] for item in result["fulltext_links"]],
            ["https://arxiv.org/pdf/1706.03762.pdf", "https://arxiv.org/html/1706.03762"],
        )
        self.assertTrue(all(item["content_version"] == "preprint" for item in result["fulltext_links"]))
        self.assertEqual(result["fulltext_links"][0]["identity_context"]["identifiers"]["arxiv_id"], "1706.03762")
        from core.infra.db.repository import _validate_resolve_fulltext_payload
        from core.infra.db.resolve_attempt_storage import validate_resolve_attempts

        validate_resolve_attempts([result])
        _validate_resolve_fulltext_payload(result)
        self.assertTrue(
            arxiv.candidate_items({"doi": "10.48550/arXiv.1706.03762"})[1]["official_arxiv_html"]
        )

    def test_author_is_checked_when_both_citation_and_atom_supply_it(self):
        from core.resolve import service as resolve

        ref = {"title": "Attention Is All You Need", "ay_surname": "Vaswani", "source_type": "article"}
        with mock.patch.object(resolve, "_get", return_value=(200, _atom(author="Different Author"))):
            result = arxiv.discover(ref)
        self.assertEqual(result["status"], "unverified")

    def test_parse_projected_first_author_matches_bibtex_citation(self):
        from core.resolve import service as resolve

        with mock.patch.object(resolve, "_get", return_value=(200, _atom())):
            result = arxiv.discover(dict(_BIBTEX_REF))

        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["matched_title"], _BIBTEX_REF["title"])

    def test_parse_projected_first_author_still_rejects_wrong_resolve_author(self):
        from core.resolve import service as resolve

        with mock.patch.object(
            resolve, "_get", return_value=(200, _atom(author="Different Person")),
        ):
            result = arxiv.discover(dict(_BIBTEX_REF))

        self.assertEqual(result["status"], "unverified")

    def test_legacy_surname_alias_precedes_parse_projected_first_author(self):
        from core.resolve import service as resolve

        ref = dict(_BIBTEX_REF, ay_surname="Other", first_author="Vaswani")
        with mock.patch.object(resolve, "_get", return_value=(200, _atom())):
            result = arxiv.discover(ref)

        self.assertEqual(result["status"], "unverified")

    def test_selfattention_equivalence_is_identity_only_fallback(self):
        from core.resolve import service as resolve

        ref = {"title": "Selfattention Networks", "source_type": "article"}
        with mock.patch.object(resolve, "_get", return_value=(200, _atom(title="Self-Attention Networks"))):
            result = arxiv.discover(ref)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(arxiv._identity_title("Self-Attention Networks"), arxiv._identity_title("Selfattention Networks"))
        self.assertNotEqual(arxiv._identity_title("state-of-the-art"), arxiv._identity_title("stateoftheart"))

    def test_doi_candidate_is_explicitly_a_preprint(self):
        items = arxiv.candidate_items({"doi": "10.48550/arXiv.1706.03762"})
        self.assertEqual([item["url"] for item in items], [
            "https://arxiv.org/pdf/1706.03762.pdf",
            "https://arxiv.org/html/1706.03762",
        ])
        self.assertTrue(items[1]["official_arxiv_html"])
        self.assertTrue(all(item["content_version"] == "preprint" for item in items))
        self.assertEqual(items[0]["identity_context"]["identifiers"]["arxiv_id"], "1706.03762")

    def test_legacy_doi_preserves_category_and_version_in_candidates(self):
        items = arxiv.candidate_items({"doi": "10.48550/arXiv.hep-th/9901001v3"})
        self.assertEqual([item["url"] for item in items], [
            "https://arxiv.org/pdf/hep-th/9901001v3.pdf",
            "https://arxiv.org/html/hep-th/9901001v3",
        ])

    def test_fetch_provider_lazy_search_handles_selfattention_variant(self):
        atom = _atom(
            title="On the Relationship between Self-Attention and Convolutional Layers",
            author="Jean-Baptiste Cordonnier",
            year=2019,
        ).replace(b"1706.03762v5", b"1911.03584v2")
        ref = {
            "title": "On the relationship between selfattention and convolutional layers",
            "raw_entry": (
                "Jean-Baptiste Cordonnier, Andreas Loukas, and Martin Jaggi. "
                "On the relationship between selfattention and convolutional layers. ICLR, 2020."
            ),
            "year": 2020,
        }
        calls = []
        items = arxiv.candidate_items(
            ref,
            get_fn=lambda url, **_kwargs: (calls.append(url) or (200, atom)),
        )
        self.assertEqual(len(calls), 1)
        self.assertIn("self-attention", urllib.parse.unquote(calls[0]))
        self.assertEqual([item["url"] for item in items], [
            "https://arxiv.org/pdf/1911.03584.pdf",
            "https://arxiv.org/html/1911.03584",
        ])
        self.assertTrue(all(item["content_version"] == "preprint" for item in items))
        self.assertEqual(items[0]["identity_context"]["identifiers"]["arxiv_id"], "1911.03584")

    def test_official_arxiv_pdf_precedes_html_candidate(self):
        from core.fetch.candidates import _finalize_specs

        arxiv_items = arxiv.candidate_items({"doi": "10.48550/arXiv.1706.03762"})
        self.assertEqual(
            [item["url"] for item in _finalize_specs(list(reversed(arxiv_items)))],
            ["https://arxiv.org/pdf/1706.03762.pdf", "https://arxiv.org/html/1706.03762"],
        )
        ordinary = _finalize_specs([
            {"method": "provider", "url": "https://example.org/article", "kind": "html"},
            {"method": "provider", "url": "https://example.org/article.pdf", "kind": "pdf"},
        ])
        self.assertEqual(ordinary[0]["kind"], "pdf")

    def test_html_priority_rejects_spoofed_arxiv_candidate_metadata(self):
        from core.fetch.candidates import _finalize_specs

        pdf = {"method": "arxiv", "url": "https://arxiv.org/pdf/1706.03762.pdf", "kind": "pdf",
               "identity_context": {"canonical_host": True, "identifiers": {"arxiv_id": "1706.03762"}}}
        spoofed = [
            {"method": "other", "url": "https://arxiv.org/html/1706.03762", "kind": "html", "official_arxiv_html": True,
             "identity_context": {"canonical_host": True, "identifiers": {"arxiv_id": "1706.03762"}}},
            {"method": "arxiv", "url": "https://arxiv.org/html/1706.03762", "kind": "html", "official_arxiv_html": True,
             "identity_context": {"canonical_host": True, "identifiers": {"arxiv_id": "9999.99999"}}},
        ]
        spoofed.extend([
            {"method": "arxiv", "url": "http://arxiv.org/html/1706.03762", "kind": "html", "official_arxiv_html": True,
             "identity_context": {"canonical_host": True, "identifiers": {"arxiv_id": "1706.03762"}}},
            {"method": "arxiv", "url": "https://arxiv.org/html/1706.03762?download=1", "kind": "html", "official_arxiv_html": True,
             "identity_context": {"canonical_host": True, "identifiers": {"arxiv_id": "1706.03762"}}},
            {"method": "arxiv", "url": "https://arxiv.org/html/1706.03762#x", "kind": "html", "official_arxiv_html": True,
             "identity_context": {"canonical_host": True, "identifiers": {"arxiv_id": "1706.03762"}}},
            {"method": "arxiv", "url": "https://arxiv.org/html/1706.03762", "kind": "pdf", "official_arxiv_html": True,
             "identity_context": {"canonical_host": True, "identifiers": {"arxiv_id": "1706.03762"}}},
        ])
        for item in spoofed:
            self.assertEqual(_finalize_specs([item, pdf])[0]["kind"], "pdf")

    def test_discover_links_and_provider_rows_keep_pdf_first(self):
        from core.fetch.candidates import _candidate_specs, _finalize_specs

        context = {"canonical_host": True, "identifiers": {"arxiv_id": "1706.03762"}}
        links = [
            {"method": "arxiv", "url": "https://arxiv.org/html/1706.03762", "kind": "html",
             "content_type": "text/html", "official_arxiv_html": True, "identity_context": context},
            {"method": "arxiv", "url": "https://arxiv.org/pdf/1706.03762.pdf", "kind": "pdf",
             "content_type": "application/pdf", "identity_context": context},
        ]
        specs = _candidate_specs(
            {"doi": "10.48550/arXiv.1706.03762"},
            {"doi": "10.48550/arXiv.1706.03762", "fulltext_links": links},
            None,
            provider_rows=[{"provider": "arxiv", "items": links}],
        )
        ordered = _finalize_specs(specs)
        self.assertEqual(
            [item["url"] for item in ordered[:2]],
            [links[1]["url"], links[0]["url"]],
        )
        self.assertEqual(ordered[0]["method"], "metadata")
        self.assertEqual(ordered[1]["kind"], "html")


if __name__ == "__main__":
    unittest.main()
