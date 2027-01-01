# tests/test_doi_tail_and_volume.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Where a printed DOI ends, and when "10." is a volume number instead."""

import pytest

from core.parse.reference_builder import _make_reference


def _doi(tail):
    return _make_reference(1, f"Smith J. A title here. J Test. 2020;5:1-3. {tail}")["doi"]


@pytest.mark.parametrize("doi", [
    "10.1000/journal-ISSN.12",
    "10.3969/j.ISSN.1000-1234.2019.05.002",
    "10.1000/ISSN.2020.5",
    "10.1000/abc-ISBN-123",
])
def test_issn_or_isbn_inside_a_doi_does_not_cut_it(doi):
    assert _doi(f"doi:{doi}") == doi
    assert _doi(f"https://doi.org/{doi}.") == doi


@pytest.mark.parametrize("label", [
    " ISSN 1234-5678", ".ISSN 1234-5678", ".ISSN:1234-5678", ".ISSN.1234-5678.",
    "-ISSN-1234-567X", ".ISBN", ".ISBN-13:978-3-16-148410-0", ".ISBN.978-3-16-148410-0",
    ".ISBN-10:3-16-148410-0", ".ISBN.0-306-40615-2", ".ISBN.3161484100", ".ISSN-L:1234-5678",
    ".ISSN.1234-5678.PMID:123", ".ISSN.1234-5678.ISBN.978-3-16-148410-0", ".PMID:123456", ". Epub 2020 Jan 3",
])
def test_a_label_after_a_doi_still_ends_it(label):
    assert _doi(f"doi:10.1000/abc{label}") == "10.1000/abc"


@pytest.mark.parametrize("entry", [
    "Smith J. A title here. Annals of Things, vol. 10. 2008/2009.",
    "Smith J, Rossi A. A title here. Annals of Things no. 10. 1998/99.",
    "Smith J. A title here. J Test. Vol 10. 1234/abc5. 2020.",
    "Smith J. A title here. Annals of Things 10. 2008/2009.",
])
def test_a_volume_ten_is_not_the_start_of_a_doi(entry):
    assert _make_reference(1, entry)["doi"] is None


def test_a_doi_wrapped_after_its_prefix_is_still_joined():
    assert _doi("10. 1016/j.cell.2020.01.001") == "10.1016/j.cell.2020.01.001"
    assert _doi("doi:10. 1000/99") == "10.1000/99"
    for suffix in ("1186/1471-2105-9-40", "1038/35057062", "1097/00000542-200107000-00003"):
        assert _doi(f"10. {suffix}.") == f"10.{suffix}"


@pytest.mark.parametrize("entry", [
    "Ministry of Health. Report 10. 2020/12345. Rome; 2020.",
    "European Commission. Directive 10. 2019/1-2-3. Brussels.",
    "Office for Statistics. Bulletin 10. 1998/123456. London.",
])
def test_a_year_and_a_number_after_ten_is_not_a_doi(entry):
    assert _make_reference(1, entry)["doi"] is None


def test_a_doi_label_or_address_vouches_for_a_year_like_prefix():
    for before in ("doi:", "DOI ", "https://doi.org/"):
        assert _doi(f"{before}10. 2020/12345") == "10.2020/12345"
