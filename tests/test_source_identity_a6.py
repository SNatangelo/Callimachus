# tests/test_source_identity_a6.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source-identity regressions: arXiv route is not identity, surnames match whole words,
and a printed DOI followed by bracket/semicolon artefacts is still found."""

from __future__ import annotations

import tempfile
import unittest

from core.fetch.storage import fetch_exact_identity, fetch_store
from core.resolve import sources
from core.resolve.sources_identity_probe import _contains_doi

_BODY = (
    "The paper presents a method and evaluates it on established research benchmarks. "
    "The experiments compare multiple settings and report quantitative results with a "
    "detailed analysis of errors. These sections provide continuous prose. "
) * 6

_RIGHT_TEXT = (
    "Attention Is All You Need\nAshish Vaswani, Noam Shazeer, Niki Parmar\n"
    "Google Brain\n\nAbstract\n" + _BODY
)
_OTHER_TEXT = (
    "Stochastic Gradient Methods for Sparse Portfolio Selection\n"
    "Maria Keller, Jonas Petersen\nUniversity of Examples\n\nAbstract\n" + _BODY
)


def _vaswani_ref(arxiv_id: str) -> dict:
    return {
        "id": "ref-1",
        "title": "Attention is all you need",
        "first_author": "vaswani",
        "doi": f"10.48550/arXiv.{arxiv_id}",
        "raw_entry": f"Vaswani A, et al. Attention is all you need. arXiv:{arxiv_id}",
    }


class TestArxivRouteIsNotIdentity(unittest.TestCase):
    def _store(self, ref, resolve_result, text, source_ref):
        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run, ref, resolve_result, text, method="arxiv",
                source_ref=source_ref, content_version="preprint",
            )
            entries = sources.load_manifest(run).get("entries")
        return result, entries

    def test_a1_right_id_on_arxiv_with_matching_text_is_stored(self):
        result, entries = self._store(
            _vaswani_ref("1706.03762"), {}, _RIGHT_TEXT,
            "https://arxiv.org/pdf/1706.03762",
        )
        self.assertEqual(result["status"], "stored")
        self.assertEqual(result["identity_status"], "exact_arxiv_id_confirmed")
        self.assertEqual(len(entries), 1)

    def test_b_typo_id_resolving_to_another_paper_is_not_stored(self):
        ref = _vaswani_ref("1706.03726")
        resolves = {
            "b1_no_resolve_answer": {},
            "b2_resolved_by_title": {
                "status": "resolved", "resolution_basis": "title",
                "matched_title": "Attention is all you need",
            },
            "b3_resolved_on_published_doi": {
                "status": "resolved", "resolution_basis": "doi",
                "doi": "10.5555/3295222.3295349",
                "matched_title": "Attention is all you need",
            },
        }
        for name, resolve_result in resolves.items():
            with self.subTest(name):
                result, entries = self._store(
                    ref, resolve_result, _OTHER_TEXT,
                    "https://arxiv.org/pdf/1706.03726",
                )
                self.assertNotEqual(result["status"], "stored")
                self.assertIn(
                    result["status"], {"identity_mismatch", "identity_inconclusive"}
                )
                self.assertEqual(entries, [])

    def test_c_non_arxiv_host_with_arxiv_looking_path_is_not_stored(self):
        for name, source_ref, text, arxiv_id in (
            ("c1_alphaxiv", "https://alphaxiv.org/abs/1706.03762", _RIGHT_TEXT, "1706.03762"),
            (
                "c2_other_host",
                "https://papers.example.com/pdf/1706.03762.pdf",
                _OTHER_TEXT,
                "1706.03762",
            ),
        ):
            with self.subTest(name):
                self.assertIsNone(
                    fetch_exact_identity._exact_arxiv_source_identity(
                        _vaswani_ref(arxiv_id), {}, None, source_ref,
                    )
                )
        result, entries = self._store(
            _vaswani_ref("1706.03762"), {}, _OTHER_TEXT,
            "https://papers.example.com/pdf/1706.03762.pdf",
        )
        self.assertNotEqual(result["status"], "stored")
        self.assertEqual(entries, [])

    def test_arxiv_subdomains_keep_route_identity_and_author_contradiction_blocks(self):
        ref = _vaswani_ref("1706.03762")
        for host in ("arxiv.org", "export.arxiv.org", "www.arxiv.org", "browse.arxiv.org"):
            with self.subTest(host):
                self.assertEqual(
                    fetch_exact_identity._exact_arxiv_source_identity(
                        ref, {}, None, f"https://{host}/abs/1706.03762",
                    ),
                    "1706.03762",
                )
        for host in ("notarxiv.org", "arxiv.org.evil.example"):
            with self.subTest(host):
                self.assertIsNone(
                    fetch_exact_identity._exact_arxiv_source_identity(
                        ref, {}, None, f"https://{host}/abs/1706.03762",
                    )
                )
        url = "https://arxiv.org/pdf/1706.03762"
        self.assertIsNone(fetch_exact_identity._exact_arxiv_source_identity(
            ref, {}, None, url, {"author_ok": False},
        ))
        self.assertEqual(fetch_exact_identity._exact_arxiv_source_identity(
            ref, {}, None, url, {"author_ok": True},
        ), "1706.03762")


class TestArxivRouteWithCommonSurname(unittest.TestCase):
    """A typo arXiv ID that lands on an unrelated paper by a same-surname author."""

    _WANG_OTHER = (
        "Stochastic Gradient Methods for Sparse Portfolio Selection\n"
        "Lei Wang, Jonas Petersen\nUniversity of Examples\n\nAbstract\n" + _BODY
    )
    _WANG_RIGHT = (
        "Attention Is All You Need\nLei Wang, Noam Shazeer\nGoogle Brain\n\n"
        "Abstract\n" + _BODY
    )
    URL = "https://arxiv.org/pdf/1706.03726"

    @staticmethod
    def _wang_ref() -> dict:
        return {
            "id": "ref-1", "title": "Attention is all you need", "first_author": "wang",
            "raw_entry": "Wang L, et al. Attention is all you need. arXiv:1706.03726",
        }

    def _store(self, text):
        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run, self._wang_ref(), {}, text, method="arxiv",
                source_ref=self.URL, content_version="preprint",
            )
            entries = sources.load_manifest(run).get("entries")
        return result, entries

    def test_probe_finds_no_title_evidence_but_the_author(self):
        probe = sources.document_identity_probe(self._wang_ref(), self._WANG_OTHER, {}, None)
        self.assertEqual(probe["decision"], "inconclusive")
        self.assertEqual(probe["reason_code"], "front_matter_unreadable")
        self.assertIs(probe["author_ok"], True)

    def test_unrelated_paper_by_same_surname_is_not_confirmed_by_the_route(self):
        probe = sources.document_identity_probe(self._wang_ref(), self._WANG_OTHER, {}, None)
        self.assertIsNone(fetch_exact_identity._exact_arxiv_source_identity(
            self._wang_ref(), {}, None, self.URL, probe,
        ))
        result, entries = self._store(self._WANG_OTHER)
        self.assertNotEqual(result["status"], "stored")
        self.assertIn(result["status"], {"identity_mismatch", "identity_inconclusive"})
        self.assertNotEqual(result.get("identity_status"), "exact_arxiv_id_confirmed")
        self.assertEqual(entries, [])

    def test_text_with_the_cited_title_is_still_confirmed(self):
        result, entries = self._store(self._WANG_RIGHT)
        self.assertEqual(result["status"], "stored")
        self.assertEqual(result["identity_status"], "exact_arxiv_id_confirmed")
        self.assertEqual(len(entries), 1)

    def test_other_inconclusive_codes_keep_the_exact_route(self):
        for code in (
            "title_tokens_dispersed", "short_title_not_isolated",
            "front_matter_author_unreadable", "no_expected_title_for_front_matter_probe",
        ):
            with self.subTest(code):
                self.assertEqual(
                    fetch_exact_identity._exact_arxiv_source_identity(
                        self._wang_ref(), {}, None, self.URL,
                        {"decision": "inconclusive", "reason_code": code, "author_ok": True},
                    ),
                    "1706.03726",
                )
        self.assertIsNone(fetch_exact_identity._exact_arxiv_source_identity(
            self._wang_ref(), {}, None, self.URL,
            {"decision": "inconclusive", "reason_code": "front_matter_unreadable",
             "author_ok": None},
        ))


class TestSurnameWholeWord(unittest.TestCase):
    def _probe(self, first_author, title, text):
        ref = {"title": title, "first_author": first_author, "raw_entry": f"{title}."}
        return sources.document_identity_probe(ref, text, None, None)

    def test_gandhi_with_affiliation_digits_is_author_ok(self):
        probe = self._probe(
            "gandhi", "Deep learning for protein folding in cells",
            "Deep learning for protein folding in cells\nLeena Gandhi1,2, Peter Roe*\n"
            "Abstract\n" + _BODY,
        )
        self.assertIs(probe["author_ok"], True)
        probe = self._probe(
            "gandhi", "Deep learning for protein folding in cells",
            "Deep learning for protein folding in cells\nL. Gandhi*, P. Roe\n"
            "Abstract\n" + _BODY,
        )
        self.assertIs(probe["author_ok"], True)

    def test_multiword_surname_still_matches(self):
        probe = self._probe(
            "van der maaten", "Visualizing data using stochastic neighbor embedding",
            "Visualizing data using stochastic neighbor embedding\n"
            "Laurens van der Maaten, Geoffrey Hinton\nAbstract\n" + _BODY,
        )
        self.assertIs(probe["author_ok"], True)

    def test_short_surname_inside_other_words_is_not_found(self):
        seminar = (
            "Seminar on Applications\nKeller and Petersen\nDeep learning\n\n"
            "Abstract\n" + _BODY
        )
        for surname in ("ng", "li", "le"):
            with self.subTest(surname):
                probe = self._probe(surname, "Deep learning", seminar)
                self.assertIs(probe["author_ok"], False)
                self.assertNotEqual(probe["decision"], "confirmed")
                self.assertEqual(probe["reason_code"], "short_title_not_isolated")

    def test_short_surname_as_real_author_is_found(self):
        probe = self._probe(
            "li", "Deep learning",
            "Deep learning\nWei Li, Anna Roe\nAbstract\n" + _BODY,
        )
        self.assertIs(probe["author_ok"], True)


class TestSurnameAffiliationLetter(unittest.TestCase):
    """Extraction can glue superscript affiliation letters onto a surname."""

    def _author_ok(self, surname, names):
        ref = {
            "title": "Deep learning for protein folding in cells",
            "first_author": surname, "raw_entry": "Deep learning for protein folding in cells.",
        }
        text = "Deep learning for protein folding in cells\n" + names + "\nAbstract\n" + _BODY
        return sources.document_identity_probe(ref, text, None, None)["author_ok"]

    def test_one_glued_letter_before_an_affiliation_mark_matches(self):
        for names in (
            "Leena Gandhia,b,*, Peter Roec",
            "Leena Gandhia,*, Peter Roe",
            "Leena Gandhic,1, Peter Roe",
            "Leena Gandhi1,2, Peter Roe",
            "Leena Gandhi*, Peter Roe",
        ):
            with self.subTest(names):
                self.assertIs(self._author_ok("gandhi", names), True)
        self.assertIs(self._author_ok("keller", "Leena Gandhi, Peter Kellera,b"), True)

    def test_other_continuations_and_short_surnames_stay_strict(self):
        for surname, names in (
            ("gandhi", "Leena Gandhian, Peter Roe"),
            ("gandhi", "Leena Gandhinagar, Peter Roe"),
            ("gandhi", "Leena Gandhiab, Peter Roe"),
            ("li", "Wei Lin, Peter Roe"),
            ("li", "Wei Lia,b, Peter Roe"),
            ("roe", "Leena Gandhi, Peter Roec"),
            # A lone mark or line end after the extra letter is how other names end.
            ("chen", "Xin Cheng, Wei Liu"),
            ("chen", "Xin Cheng1,2, Wei Liu"),
            ("chen", "Xin Cheng*, Wei Liu"),
            ("chen", "Wei Liu, Xin Cheng"),
            ("smit", "John Smith, Wei Liu"),
            ("mode", "Peter Roe, Wei Liu\nA model\n"),
            ("gandhi", "Leena Gandhib*, Peter Roe"),
            ("gandhi", "Peter Roe, Leena Gandhia"),
            ("gandhi", "Leena Gandhia,bc, Peter Roe"),
        ):
            with self.subTest(surname=surname, names=names):
                self.assertIs(self._author_ok(surname, names), False)

    def test_author_copy_head_check_uses_the_same_boundary(self):
        copy = TestAuthorCopyOwnership()._copy
        url = "https://gandhilab.org/papers/graph.pdf"
        self.assertTrue(copy("gandhi", url, "Leena Gandhia,b,*, Peter Roec"))
        self.assertTrue(copy("gandhi", url, "Leena Gandhi1,2, Peter Roe"))
        self.assertFalse(copy("gandhi", url, "Leena Gandhian, Peter Roe"))


class TestAuthorCopyOwnership(unittest.TestCase):
    DOI = "10.1234/example.2020.01"
    TITLE = "Robust graph partitioning under noisy edge measurements"

    def _copy(self, first_author, source_ref, head_names):
        ref = {
            "title": self.TITLE, "first_author": first_author,
            "doi": self.DOI, "raw_entry": f"{self.TITLE}.",
        }
        context = {"identifiers": {"doi": self.DOI}, "title": self.TITLE}
        text = f"{self.TITLE}\n{head_names}\nAbstract\n" + _BODY
        return fetch_exact_identity._exact_author_copy_identity(
            ref, {}, context, source_ref, text,
        )

    def test_short_surname_in_unrelated_host_and_head_words_is_not_ownership(self):
        for surname in ("li", "he"):
            with self.subTest(surname):
                self.assertFalse(self._copy(
                    surname,
                    "https://publications.chem.example.edu/annual/report.pdf",
                    "Department annual report of the faculty",
                ))

    def test_surname_as_whole_token_owns_url_and_is_found_in_head(self):
        self.assertTrue(self._copy(
            "li", "https://li.example.edu/papers/graph.pdf", "Wei Li, Anna Roe",
        ))
        self.assertTrue(self._copy(
            "li", "https://www.example.edu/~li/graph.pdf", "Wei Li1, Anna Roe",
        ))

    def test_long_surname_inside_host_token_owns_url(self):
        self.assertTrue(self._copy(
            "gandhi", "https://gandhilab.org/papers/graph.pdf",
            "Leena Gandhi1,2, Anna Roe",
        ))
        self.assertTrue(self._copy(
            "lecun", "https://example.edu/~lecun/graph.pdf", "Yann LeCun*, Anna Roe",
        ))

    def test_head_surname_must_have_letter_boundaries(self):
        self.assertFalse(self._copy(
            "gandhi", "https://gandhilab.org/papers/graph.pdf",
            "Leena Gandhinagar, Anna Roe",
        ))


class TestContainsDoi(unittest.TestCase):
    DOI = "10.1007/s00134-020-06294-x"

    def test_bracket_semicolon_and_footnote_artefacts_end_the_doi(self):
        for tail in (
            "(0123456789().,-volv)", ";35:1123", ")12", ") 12", ".", ", 2020",
        ):
            with self.subTest(tail):
                self.assertTrue(_contains_doi(f"see doi: {self.DOI}{tail}", self.DOI))
        self.assertTrue(_contains_doi(f"(doi:{self.DOI})12", self.DOI))

    def test_ambiguous_continuations_are_still_not_found(self):
        for tail in (".2020", "/1123", "-15", "_2", "5", ".pub3"):
            with self.subTest(tail):
                self.assertFalse(_contains_doi(f"see {self.DOI}{tail}", self.DOI))
        self.assertFalse(_contains_doi(
            "doi 10.1186/s12885-015-0698-15", "10.1186/s12885-015-0698"
        ))


if __name__ == "__main__":
    unittest.main()
