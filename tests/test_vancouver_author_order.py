"""Vancouver/NLM "Family INITIALS" bylines compared with records that spell given names."""

import pytest

from core.resolve.biblio_author_names import _author_name_equivalent
from core.resolve.biblio_authors_status import _authors_status


@pytest.mark.parametrize(("cited", "observed", "expected"), [
    ("Topol EJ", {"given": "Eric J.", "family": "Topol"}, True),
    ("Smith J", {"given": "John", "family": "Smith"}, True),
    ("Jones AB", {"given": "Alice B.", "family": "Jones"}, True),
    ("van Dijk T", {"given": "Timothy", "family": "Dijk", "particle": "van"}, True),
    # Cited full given name against observed initials stays uncertain (existing asymmetry).
    ({"given": "Eric J.", "family": "Topol"}, "Topol EJ", None),
    ("Jones AC", {"given": "Alice B.", "family": "Jones"}, False),
    ("Topol KJ", {"given": "Eric J.", "family": "Topol"}, False),
    ("Jones J", {"given": "John", "family": "Smith"}, False),
    # Records with initials only keep the deliberate ffb8ed04 uncertainty.
    ("Smith J", {"given": "J.", "family": "Smith"}, None),
    # Full-name inversion stays uncertain, never a mismatch.
    ("Smith John", {"given": "John", "family": "Smith"}, None),
    # A dotted or comma form is not the undotted Vancouver block.
    ("Prashanth L. A.", {"given": "L. A.", "family": "Prashanth"}, None),
])
def test_vancouver_surname_initials_reading(cited, observed, expected):
    assert _author_name_equivalent(cited, observed) is expected


def test_vancouver_author_list_matches_spelled_record():
    observed = [{"given": "John", "family": "Smith"}, {"given": "Alice B.", "family": "Jones"}]
    assert _authors_status(["Smith J", "Jones AB"], observed)[0] == "match"


def test_vancouver_author_list_with_a_different_author_still_mismatches():
    observed = [{"given": "John", "family": "Smith"}, {"given": "Alice B.", "family": "Jones"}]
    assert _authors_status(["Smith J", "Brown AB"], observed) == ("mismatch", "authors_mismatch")


@pytest.mark.parametrize(("cited", "observed", "expected"), [
    # HALLMARK AAAI 2021: Crossref joins the compound given name.
    ("Mohammad Taghi Hajiaghayi", {"given": "MohammadTaghi", "family": "Hajiaghayi"}, True),
    ("MohammadTaghi Hajiaghayi", {"given": "Mohammad Taghi", "family": "Hajiaghayi"}, True),
    # Joining never applies to initials or to different names.
    ("M T Hajiaghayi", {"given": "MT", "family": "Hajiaghayi"}, None),
    ("Mohammad Ali Hajiaghayi", {"given": "MohammadTaghi", "family": "Hajiaghayi"}, False),
    ("Mohammad Taghi Smith", {"given": "MohammadTaghi", "family": "Hajiaghayi"}, False),
])
def test_compound_given_name_with_or_without_inner_space(cited, observed, expected):
    assert _author_name_equivalent(cited, observed) is expected


def test_hallmark_aaai_author_list_matches_joined_given_name():
    cited = ["Alireza Farhadi", "Mohammad Taghi Hajiaghayi", "Mohamad Latifian",
             "Masoud Seddighin", "Hadi Yami"]
    observed = [{"given": "Alireza", "family": "Farhadi"},
                {"given": "MohammadTaghi", "family": "Hajiaghayi"},
                {"given": "Mohamad", "family": "Latifian"},
                {"given": "Masoud", "family": "Seddighin"},
                {"given": "Hadi", "family": "Yami"}]
    assert _authors_status(cited, observed)[0] == "match"
