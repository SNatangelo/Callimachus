# tests/test_parse_title_year_reading.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Titles, collective authors and years that Parse read wrongly (review of 27 Dec)."""

import pytest

from core.parse.reference_builder import _make_reference


def _read(entry):
    return _make_reference(1, entry)


@pytest.mark.parametrize("statement", [
    "3a ed", "2ª ed", "2.ª edición", "4e éd", "3. Aufl", "2., überarb. Aufl", "3e druk",
    "2a edizione rivista e ampliata",
])
def test_an_edition_statement_is_not_the_title(statement):
    ref = _read(f"Rossi M, Bianchi G. Manuale di oncologia medica. {statement}. Milano: Masson; 2012.")
    assert ref["title"] == "Manuale di oncologia medica"


@pytest.mark.parametrize("entry, title", [
    ("Rossi M. Analisi dei dati clinici. Vol. 2. Ed. Franco Angeli; 2010.", "Analisi dei dati clinici"),
    ("Rossi M, Bianchi G. History of World War 2. Ed. Smith J. London: Penguin; 2001.",
     "History of World War 2"),
])
def test_a_number_that_is_no_edition_stays(entry, title):
    from core.parse.title_extraction_editions import without_edition_statement
    assert without_edition_statement(entry) == entry


def test_two_authors_joined_by_and_leave_the_whole_title():
    ref = _read("Black C and White D. Supply and demand in St. Petersburg. Econ J. 2001;111:1-20.")
    assert ref["title"] == "Supply and demand in St. Petersburg"
    assert ref["authors"] == ["Black C", "White D"]


@pytest.mark.parametrize("entry", [
    "John A and Mary B. Smith. Measuring things in rivers. J Test. 2001;1:1-2.",
    "Black C, Green E and White D. Effects of vitamin C. Food Chem. 2003;4:5-9.",
    "Vitamin A and Vitamin D. Their role in bone health. Nutr Rev. 2001;19:1-2.",
])
def test_a_stop_that_may_not_close_the_authors_is_left_alone(entry):
    from core.parse.title_extraction_base import _split_prose_entry_parts
    assert not _split_prose_entry_parts(entry)[0].endswith(("Mary B", "White D", "Vitamin D"))


@pytest.mark.parametrize("entry, title, year", [
    ("Mt. Sinai Health System. Annual report 2018. New York: Mt. Sinai; 2019.", "Annual report 2018", 2019),
    ("Dr. Foster Intelligence. Hospital guide 2012. London: Dr. Foster; 2012.", "Hospital guide 2012", 2012),
    ("Zhang Y, Li X. No. 7 gene expression in approx. 300 patients vs. controls. Cell. 2016;164:10-20."
     " doi:10.1016/j.cell.2015.12.001", "No. 7 gene expression in approx. 300 patients vs. controls", 2016),
])
def test_an_abbreviation_does_not_split_an_author_or_a_title(entry, title, year):
    ref = _read(entry)
    assert (ref["title"], ref["year"]) == (title, year)


def test_an_authorless_title_opening_with_a_place_is_not_replaced_by_the_journal():
    ref = _read("Mt. Etna eruptions. Science News. 2010;12:1-3.")
    assert ref["title"] != "Science News"


@pytest.mark.parametrize("title", [
    "The eruptions of Etna, 1900-2000", "Mt. Etna and its eruptions, 1900-2000",
    "Annual Review of History, 1990\u20132000",
])
def test_a_closing_range_of_years_stays_in_a_dated_authors_title(title):
    ref = _read(f"Brown, T., 2015. {title}. London: Routledge.")
    assert (ref["title"], ref["year"]) == (title, 2015)


def test_a_national_organisation_keeps_journal_volume_and_pages():
    ref = _read("Cancer Research UK. Cancer statistics for the UK. Br J Cancer. 2020;122(1):1-2.")
    assert (ref["journal"], ref["volume"], ref["pages"]) == ("Br J Cancer", "122", "1-2")
    # "UK" has the shape of a person's initials: no author is claimed.
    assert not ref.get("authors") and not ref.get("first_author")


@pytest.mark.parametrize("byline", ["Cancer Research UK, Jones AB", "Health Research UK, et al"])
def test_an_organisation_word_in_a_longer_list_is_still_not_a_surname(byline):
    ref = _read(f"{byline}. A study of things. J Test. 2020;1(1):1-2.")
    assert ref["bibliographic_parse"]["reader"] != "nlm-journal"


@pytest.mark.parametrize("tail, year", [
    ("J. Phys.: Conf. Ser. 2090 (2021) 012034.", 2021),
    ("Journal of Physics: Conference Series 2090, 012034 (2021).", 2021),
    ("AIP Conf. Proc. 2090, 020001 (2019)", 2019),
    # A lone year to come stays: another check reports it.
    ("Proc. SPIE 2034, 123-130.", 2034),
    ("Technical Report 2031, Department of Statistics, Stanford University.", 2031),
])
def test_a_volume_beside_the_printed_year_is_not_the_year(tail, year):
    assert _read(f"Zhang Y, Li X. Magnetic order in thin films. {tail}")["year"] == year


def test_a_year_to_come_in_parentheses_stays():
    ref = _read("Adhikari, R., & Sharma, K. (2081). Magnetic order in thin films. Nepal Journal, 4, 1-9.")
    assert ref["year"] == 2081


def test_the_end_of_a_page_range_is_not_a_volume():
    ref = _read("Hellmann, M. D. et al. Nivolumab in lung cancer. N. Engl. J. Med. 378, 2093\u20132104 (2018).")
    assert ref["year"] == 2018


@pytest.mark.parametrize("entry", [
    "Stat Med. Expected 2028.", "Oxford University Press. Scheduled for publication in March 2028.",
    "J Test. Expected publication 2028.", "Oxford University Press. Forthcoming 2028.",
])
def test_an_announced_date_marks_the_year_as_unpublished(entry):
    from core.parse.authoryear_lexicon import year_marked_unpublished
    assert year_marked_unpublished(entry, 2028)


@pytest.mark.parametrize("entry", [
    "Smith J. Expected 2028 emissions of ships. Report. 2028.",
    "Smith J. 2028. Expected utility under risk. Econ J 1:2.",
    "Smith J. Losses expected 2028. Report.",
])
def test_a_title_that_says_expected_does_not_mark_the_year(entry):
    from core.parse.authoryear_lexicon import year_marked_unpublished
    assert not year_marked_unpublished(entry, 2028)


@pytest.mark.parametrize("head", [
    "Vitamin C and Hepatitis B.", "Hepatitis B and Vitamin D.", "Group A and Cohort B.",
])
def test_two_lettered_things_joined_by_and_are_no_authors(head):
    ref = _read(f"{head} An overview for clinicians. Nutrients. 2019;11(1):1-9.")
    assert not ref.get("authors") and not ref.get("first_author")
    assert ref["title"] is None


@pytest.mark.parametrize("head, authors", [
    ("Case A and Deaton B.", ["Case A", "Deaton B"]),
    ("Smith A, Case JB and Jones C.", ["Smith A", "Case JB", "Jones C"]),
    ("Strain JJ and Model F.", ["Strain JJ", "Model F"]),
    ("Arm J and Hammer K.", ["Arm J", "Hammer K"]),
])
def test_a_surname_that_is_also_a_lettered_thing_stays_an_author(head, authors):
    ref = _read(f"{head} Supply and demand in the market. J Econ. 2019;11(1):1-9.")
    assert ref["authors"] == authors
    assert ref["title"] == "Supply and demand in the market"


@pytest.mark.parametrize("entry", [
    "Outlook for the sector. Expected emissions 2030. Brussels: EEA.",
    "Mortality in Europe. Expected deaths 2030. Geneva: WHO.",
    "Energy outlook (expected growth 2030). Paris: IEA.",
])
def test_a_subtitle_after_expected_is_no_announced_date(entry):
    from core.parse.authoryear_lexicon import year_marked_unpublished
    assert not year_marked_unpublished(entry, 2030)


@pytest.mark.parametrize("date", ["March 2030", "Sept. 2030", "in June 2030", "gennaio 2030", "März 2030", "abril 2030",
                                  "Spring 2030", "early 2030"])
def test_a_month_may_stand_between_expected_and_the_year(date):
    from core.parse.authoryear_lexicon import year_marked_unpublished
    assert year_marked_unpublished(f"Stat Med. Expected {date}.", 2030)
