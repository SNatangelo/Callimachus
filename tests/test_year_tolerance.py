"""A cited year is judged against every record date; the conference allowance reads
the record, never the citation (A4 findings 5 and 8)."""

import pytest

from core.resolve.matching.profiles import _metadata_match_profile
from core.resolve.matching.year_tolerance import (
    record_is_conference_item,
    record_publication_years,
    year_mismatch_is_plausible,
)

_TITLE = "Quantile regression for bounded clinical outcomes"


def _journal_record(**extra):
    record = {
        "DOI": "10.5555/y27", "title": [_TITLE], "author": [{"family": "Ferrari", "given": "Anna"}],
        "published-online": {"date-parts": [[2019, 5]]}, "published-print": {"date-parts": [[2020, 2]]},
        "issued": {"date-parts": [[2019, 5]]}, "type": "journal-article",
        "container-title": ["Statistics in Medicine"],
    }
    record.update(extra)
    return record


def _ref(year, *, first_author="ferrari", title=_TITLE, raw_title=_TITLE):
    return {
        "title": title, "year": year, "first_author": first_author,
        "raw_entry": f"Ferrari, A. ({year}). {raw_title}. Statistics in Medicine, 39(4), 1-20.",
    }


def test_a_year_one_away_from_every_record_date_is_a_conflict():  # y27
    profile = _metadata_match_profile(_ref(2021), _journal_record(), _TITLE)
    assert profile["matched_year"] == 2020 and profile["year_match"] is False
    assert profile.get("year_mismatch_plausible") is not True


def test_a_conference_word_in_the_citation_does_not_make_a_journal_record_a_conference():
    ref = _ref(2021, raw_title=f"{_TITLE} (Workshop on Statistics)")
    assert _metadata_match_profile(ref, _journal_record(), _TITLE).get("year_mismatch_plausible") is not True


@pytest.mark.parametrize("first_author", ["ferrari", None, "berg"])
def test_the_online_date_cited_is_never_a_conflict_whatever_parse_read(first_author):  # finding 5
    profile = _metadata_match_profile(_ref(2019, first_author=first_author), _journal_record(), _TITLE)
    assert profile["matched_year"] == 2020
    assert profile["year_mismatch_plausible"] is True


def test_the_issued_date_cited_against_a_later_print_date_is_not_a_conflict():
    record = _journal_record()
    del record["published-online"]
    record["issued"] = {"date-parts": [[2018]]}
    record["published-print"] = {"date-parts": [[2019]]}
    assert _metadata_match_profile(_ref(2018), record, _TITLE)["year_mismatch_plausible"] is True


def _conference_record():
    return {
        "DOI": "10.5555/conf", "title": [_TITLE], "author": [{"family": "Ferrari", "given": "Anna"}],
        "issued": {"date-parts": [[2020]]}, "published-print": {"date-parts": [[2020]]},
        "type": "proceedings-article", "container-title": ["Proceedings of the Example Conference"],
    }


def test_a_conference_record_keeps_its_one_year_allowance_with_author_and_title():
    assert _metadata_match_profile(_ref(2019), _conference_record(), _TITLE)["year_mismatch_plausible"] is True


def test_the_conference_allowance_needs_the_author():
    profile = _metadata_match_profile(_ref(2019, first_author="rossi"), _conference_record(), _TITLE)
    assert profile.get("year_mismatch_plausible") is not True


def test_the_conference_allowance_is_one_year_only():
    assert _metadata_match_profile(_ref(2018), _conference_record(), _TITLE).get("year_mismatch_plausible") is not True


def test_record_dates_exclude_the_deposit_date():
    record = {"published-print": {"date-parts": [[2020]]}, "created": {"date-parts": [[2017]]}}
    assert record_publication_years(record) == {2020}
    assert year_mismatch_is_plausible(2017, 2020, record, author_match=True, title_score=1.0) is False


def test_conference_marker_reads_type_and_container_only():
    assert record_is_conference_item({"type": "proceedings-article"})
    assert record_is_conference_item({"container-title": ["Workshop on X"]})
    assert not record_is_conference_item({"type": "journal-article", "container-title": ["Statistics in Medicine"]})


@pytest.mark.parametrize("container", [
    "Proceedings of the National Academy of Sciences",
    "Mayo Clinic Proceedings",
    "Annual Meeting Abstracts of the Example Society",
])
def test_a_journal_article_is_never_a_conference_item_whatever_its_container(container):
    record = {"type": "journal-article", "container-title": [container],
              "published-print": {"date-parts": [[2020]]}}
    assert record_is_conference_item(record) is False
    assert year_mismatch_is_plausible(2019, 2020, record, author_match=True, title_score=1.0) is False


def test_a_real_proceedings_article_keeps_the_conference_allowance():
    record = {"type": "proceedings-article", "container-title": ["Proceedings of the National Academy of Sciences"],
              "published-print": {"date-parts": [[2020]]}}
    assert record_is_conference_item(record) is True
    assert year_mismatch_is_plausible(2019, 2020, record, author_match=True, title_score=1.0) is True


def test_the_conference_allowance_never_reads_a_deposit_year():
    record = {"type": "proceedings-article", "created": {"date-parts": [[2020]]}}
    assert record_publication_years(record) == frozenset()
    assert year_mismatch_is_plausible(2019, 2020, record, author_match=True, title_score=1.0) is False


def _preprint(year):
    return {"type": "posted-content", "published": {"date-parts": [[year]]}}


def test_a_preprint_cited_by_its_later_published_year_is_plausible():
    assert year_mismatch_is_plausible(2022, 2021, _preprint(2021), author_match=True, title_score=0.95)


@pytest.mark.parametrize("cited", [2020, 2023])
def test_a_preprint_cited_earlier_or_two_years_later_is_not_plausible(cited):
    assert not year_mismatch_is_plausible(cited, 2021, _preprint(2021), author_match=True, title_score=0.95)


def test_a_preprint_gap_still_needs_author_and_title():
    assert not year_mismatch_is_plausible(2022, 2021, _preprint(2021), author_match=False, title_score=0.95)
    assert not year_mismatch_is_plausible(2022, 2021, _preprint(2021), author_match=True, title_score=0.5)


def test_an_untyped_record_gets_no_preprint_allowance():
    assert not year_mismatch_is_plausible(
        2022, 2021, {"published": {"date-parts": [[2021]]}}, author_match=True, title_score=0.95,
    )


def test_a_preprint_in_a_conference_named_container_keeps_only_the_preprint_rule():
    record = {**_preprint(2021), "container-title": ["Conference on Learning Representations"]}
    assert not record_is_conference_item(record)
    assert not year_mismatch_is_plausible(2020, 2021, record, author_match=True, title_score=0.95)


@pytest.mark.parametrize("parts", [{"0": [2020]}, 2020, "2020", [], [[]], [None], [["x"]]])
def test_malformed_date_parts_give_no_year_and_never_raise(parts):
    assert record_publication_years({"published": {"date-parts": parts}}) == frozenset()
