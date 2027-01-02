"""A DOI or PMID corroborates source text only as a whole identifier.

Regression for the external acquisition review (A9, case a/a09): a plain
substring test found 10.1186/1471-2407-10-1 inside ...-10-125, the Cochrane
base DOI inside its ``.pub3`` revision, and a PMID inside a grant number.
"""
import unittest

from core.resolve import sources


REFERENCE_LIST = (
    "References\n12. Other A. Another trial. BMC Cancer 2010;10:125. "
    "doi:10.1186/1471-2407-10-125 PMID: 20350322\n"
    "Grant R01-203503 supported this work."
)
COCHRANE_BASE = "10.1002/14651858.CD019999"


def _signal(ref, text, resolve_result=None):
    return sources.corroborate(dict({"id": "r1", "title": "x"}, **ref), text, resolve_result)[0]


class IdentifierBoundaryTests(unittest.TestCase):
    def test_doi_prefix_of_another_doi_is_not_found(self):
        for doi in ("10.1186/1471-2407-10-1", "10.1186/1471-2407-10-12"):
            with self.subTest(doi=doi):
                self.assertNotEqual(_signal({"doi": doi}, REFERENCE_LIST), "doi")

    def test_whole_doi_is_found_even_before_sentence_punctuation(self):
        self.assertEqual(_signal({"doi": "10.1186/1471-2407-10-125"}, REFERENCE_LIST), "doi")
        for text in (
            "doi:10.1186/1471-2407-10-125.",
            "(https://doi.org/10.1186/1471-2407-10-125)",
            "doi: 10.1186/1471-2407-10-125; published",
        ):
            with self.subTest(text=text):
                self.assertEqual(_signal({"doi": "10.1186/1471-2407-10-125"}, text), "doi")

    def test_doi_followed_by_a_file_extension_or_landing_path_is_found(self):
        doi = "10.1007/s00134-020-06033-2"
        for text in (
            f"Available at https://link.example.org/content/pdf/{doi}.pdf",
            f"https://onlinelibrary.example.org/doi/{doi}/full",
            f"doi:{doi}.Copyright 2020 the authors.",
        ):
            with self.subTest(text=text):
                self.assertEqual(_signal({"doi": doi}, text), "doi")

    def test_a_count_after_a_complete_doi_does_not_make_it_a_cut_one(self):
        for doi, text in (
            ("10.1000/xyz123", "doi:10.1000/xyz123 (18) 32409 patients were enrolled"),
            ("10.1007/s00432-019-02950-1", "https://doi.org/10.1007/s00432-019-02950-1(19)12345"),
            ("10.1056/NEJMoa1801005", "DOI: 10.1056/NEJMoa1801005 (12) 34567 890 Copyright"),
        ):
            with self.subTest(text=text):
                self.assertEqual(_signal({"doi": doi}, text), "doi")

    def test_a_pii_cut_before_its_year_is_still_not_found(self):
        for doi, text in (
            ("10.1016/S0140-6736", "doi:10.1016/S0140-6736(18)32409-7"),
            ("10.1016/S0140-6736", "doi:10.1016/S0140-6736 (18) 32409 patients"),
            ("10.1016/0092-8674", "DOI 10.1016/0092-8674(93)90529-Y"),
            ("10.1016/S0140-6736 ", "doi:10.1016/S0140-6736 (18)32409-7"),
        ):
            with self.subTest(text=text):
                self.assertNotEqual(_signal({"doi": doi}, text), "doi")

    def test_cochrane_base_doi_is_not_found_inside_a_later_revision(self):
        text = f"Cochrane Database Syst Rev. 2021. doi:{COCHRANE_BASE}.pub3\n"
        self.assertNotEqual(_signal({"doi": COCHRANE_BASE}, text), "doi")
        self.assertNotEqual(_signal({"doi": COCHRANE_BASE + ".pub2"}, text), "doi")
        self.assertEqual(_signal({"doi": COCHRANE_BASE + ".pub3"}, text), "doi")

    def test_resolver_doi_uses_the_same_boundary(self):
        rr = {"status": "resolved", "doi": "10.1186/1471-2407-10-1", "matched_title": "irrelevant"}
        self.assertNotEqual(_signal({}, REFERENCE_LIST, rr), "doi")
        rr = dict(rr, doi="10.1186/1471-2407-10-125")
        self.assertEqual(_signal({}, REFERENCE_LIST, rr), "doi")

    def test_pmid_inside_a_grant_number_or_longer_number_is_not_found(self):
        self.assertNotEqual(_signal({"pmid": "203503"}, REFERENCE_LIST), "pmid")
        self.assertNotEqual(_signal({"pmid": "2035032"}, REFERENCE_LIST), "pmid")
        self.assertEqual(_signal({"pmid": "20350322"}, REFERENCE_LIST), "pmid")


if __name__ == "__main__":
    unittest.main()
