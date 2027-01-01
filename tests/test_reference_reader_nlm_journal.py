# tests/test_reference_reader_nlm_journal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Contract tests for the NLM/Vancouver journal reader."""

from __future__ import annotations

import pytest

from core.parse import reference_readers as readers
from core.parse.reference_readers import nlm_journal


def _parsed(raw: str) -> dict:
    parsed = nlm_journal.parse_fields(raw)
    assert parsed is not None and parsed["status"] == "parsed"
    assert readers.validate_parse(parsed, raw)
    for item in parsed["fields"].values():
        for span in item["spans"]:
            assert raw[span["start"]:span["end"]] == span["raw_value"]
    return parsed


def _values(raw: str) -> dict:
    return {name: item["value"] for name, item in _parsed(raw)["fields"].items()}


@pytest.mark.parametrize("raw, authors, title, journal, volume, issue, pages, year", [
    ("LeCun Y, Bengio Y, Hinton G. Deep learning. Nature. 2015;521(7553):436-44. "
     "doi:10.1038/nature16961",
     ["LeCun Y", "Bengio Y", "Hinton G"], "Deep learning", "Nature", "521", "7553",
     "436-44", 2015),
    ("Hanahan D, Weinberg RA. Hallmarks of cancer: the next generation. Cell. "
     "2011;144(5):646-74. doi:10.1056/NEJMoa1606774",
     ["Hanahan D", "Weinberg RA"], "Hallmarks of cancer: the next generation", "Cell",
     "144", "5", "646-74", 2011),
    ("Marchetti L, Thompson RK, Okafor N, et al. Sequential durvalumab after "
     "chemoradiotherapy in limited-stage small-cell lung cancer. N Engl J Med. "
     "2016;375(19):1823-33. doi:10.1056/NEJMoa1606774",
     ["Marchetti L", "Thompson RK", "Okafor N"],
     "Sequential durvalumab after chemoradiotherapy in limited-stage small-cell lung cancer",
     "N Engl J Med", "375", "19", "1823-33", 2016),
    ("Hochreiter S, Schmidhuber J. Long short-term memory networks for clinical time "
     "series. Neural Comput. 1997;9(8):1735-80.",
     ["Hochreiter S", "Schmidhuber J"],
     "Long short-term memory networks for clinical time series", "Neural Comput",
     "9", "8", "1735-80", 1997),
])
def test_journal_entries_expose_all_fields(raw, authors, title, journal, volume,
                                           issue, pages, year):
    values = _values(raw)

    assert values["authors"] == authors
    assert values["first_author"] == authors[0].rsplit(" ", 1)[0]
    assert values["title"] == title
    assert values["journal"] == journal
    assert (values["volume"], values["issue"], values["pages"], values["year"]) == (
        volume, issue, pages, year)


def test_year_and_month_form_and_epub_notes():
    raw = ("Smith J, Lee K. A clear title. Lancet. 2016 Oct 8;375(19):1823-33. "
           "doi: 10.1056/NEJMoa1606774. Epub 2016 Oct 8.")

    values = _values(raw)

    assert values["year"] == 2016
    assert values["volume"] == "375"
    assert values["pages"] == "1823-33"
    assert values["journal"] == "Lancet"


def test_registry_prefers_this_reader_over_generic_text():
    raw = ("LeCun Y, Bengio Y, Hinton G. Deep learning. Nature. 2015;521(7553):436-44. "
           "doi:10.1038/nature16961")

    record = readers.parse_entry(raw)

    assert record["reader"] == "nlm-journal"
    assert record["fields"]["authors"]["value"] == ["LeCun Y", "Bengio Y", "Hinton G"]


def test_dotted_journal_abbreviation_with_a_certain_title_is_read():
    # A5 R4: the only problem is the dotted journal abbreviation and the title is
    # certain ("J." is a lone word, never a complete title), so the reader claims it.
    raw = "Doe J. A clear title. J. Clin. Oncol. 2011;29(4):12-34."

    values = _values(raw)

    assert values["title"] == "A clear title"
    assert values["journal"] == "J. Clin. Oncol"
    assert values["year"] == 2011


def test_title_with_competing_cuts_gets_no_nlm_claim():
    raw = ("Doe J. A short title. Second Sentence. Journal of Tests. 2011;29(4):12-34.")

    assert nlm_journal.parse_fields(raw) is None


_DOTTED_TITLE_OR_JOURNAL = [
    ("Sackett DL, Haynes RB. Clinical epidemiology: a basic science for clinical medicine. "
     "Boston: Little, Brown. 1991;2:1-441.", "Boston: Little, Brown"),
]

_DOTTED_RESOLVED = [
    ("Aghanim N, Akrami Y. Planck 2018 results. VI. Cosmological parameters. "
     "Astron Astrophys. 2020;641:A6.", "Planck 2018 results. VI. Cosmological parameters",
     "Astron Astrophys"),
    ("Reck M, Hui R. Pembrolizumab vs. chemotherapy in lung cancer. "
     "Lancet Oncol. 2019;20(3):e123-30.", "Pembrolizumab vs. chemotherapy in lung cancer",
     "Lancet Oncol"),
    ("Mok TS, Wu YL. Osimertinib or platinum-pemetrexed in EGFR T790M-positive lung "
     "cancer. N. Engl. J. Med. 2017;376(7):629-40.",
     "Osimertinib or platinum-pemetrexed in EGFR T790M-positive lung cancer",
     "N. Engl. J. Med"),
]


@pytest.mark.parametrize("raw, title, journal", _DOTTED_RESOLVED)
def test_dotted_entries_with_a_unique_valid_cut_are_read_by_nlm_journal(raw, title, journal):
    values = _values(raw)

    assert values["title"] == title
    assert values["journal"] == journal


@pytest.mark.parametrize("raw, journal", _DOTTED_TITLE_OR_JOURNAL)
def test_dotted_entries_fall_back_to_a_reader_that_keeps_the_title(raw, journal):
    assert nlm_journal.parse_fields(raw) is None
    record = readers.parse_entry(raw)

    assert record["reader"] != "nlm-journal"
    title = record["fields"]["title"]["value"]
    assert title and journal not in title


@pytest.mark.parametrize("raw, journal", _DOTTED_TITLE_OR_JOURNAL)
def test_reference_builder_keeps_a_non_empty_title_for_dotted_entries(raw, journal):
    from core.parse.parsing_common import default_parse_references

    [reference] = default_parse_references(raw)

    assert reference["bibliographic_parse"]["reader"] != "nlm-journal"
    assert reference["title"] and journal not in reference["title"]


@pytest.mark.parametrize("raw", [
    # year must be the anchored `YEAR;volume` form, never a year inside the text
    "Doe J. Results in 2011; a note. Nature. Volume 5:12-34.",
    "Doe J. A clear title. Nature. 2011, 5(1):12-34.",
    "Doe J. A clear title. Nature. 2011;5(1) 12-34.",
    # not author-shaped
    "the study group. A clear title. Nature. 2011;5(1):12-34.",
    "Doe, J. A clear title. Nature. 2011;5(1):12-34.",
    "Doe J Smith. A clear title. Nature. 2011;5(1):12-34.",
    "Doe J (2011) A clear title. Nature 5(1):12-34.",
])
def test_non_nlm_shapes_are_not_read(raw):
    assert nlm_journal.parse_fields(raw) is None


def test_question_mark_title_ends_before_the_journal():
    raw = ("Clemens J, Gottlieb JD. Do physicians' financial incentives affect "
           "medical treatment and patient health? Am Econ Rev. 2014;104(4):1320–49.")

    values = _values(raw)

    assert values["title"] == (
        "Do physicians' financial incentives affect medical treatment and patient health?")
    assert values["journal"] == "Am Econ Rev"


def test_title_without_any_provable_boundary_abstains():
    assert nlm_journal.parse_fields(
        "Doe J. A clear title without a stop Nature. 2011;5(1):12-34.") is None


@pytest.mark.parametrize("authors, expected, first", [
    ("van den Driessche G, de la Fuente A, von Neumann K, Di Maio M",
     ["van den Driessche G", "de la Fuente A", "von Neumann K", "Di Maio M"],
     "van den Driessche"),
    ("King ML Jr, Smith J", ["King ML Jr", "Smith J"], "King"),
    ("Socinski MA, IMpower150 Study Group", ["Socinski MA", "IMpower150 Study Group"],
     "Socinski"),
])
def test_particles_suffix_and_group_authors(authors, expected, first):
    values = _values(f"{authors}. Lattice methods for solvers. Stat Med. 2015;34(2):220-235.")

    assert values["authors"] == expected
    assert values["first_author"] == first
    assert values["year"] == 2015


@pytest.mark.parametrize("notes", [
    " PMID: 22834131.", " doi: 10.1000/x.2012.1. PMID: 22834131; PMCID: PMC3412345.",
    " Russian. doi: 10.1000/x.2012.1. PMID: 22834131.", " English, Spanish.", " Lithuanian. No abstract available.",
    " doi: 10.1000/x.2012.1. Epub 2012 May 3. Russian. PMID: 22834131.",
    " doi: 10.1000/x.2012.1. eCollection 2012.",
])
def test_the_notes_pubmed_prints_after_the_pages_hide_no_field(notes):
    entry = "Petrov I, Smirnov O. Treatment of sepsis in adults. Klin Med (Mosk). 2012;90(5):31-6."
    plain = nlm_journal.parse_fields(entry)
    assert plain["fields"]["journal"]["value"] == "Klin Med (Mosk)"
    assert nlm_journal.parse_fields(entry + notes)["fields"] == plain["fields"]


def test_other_text_after_the_pages_is_still_refused():
    entry = "Petrov I, Smirnov O. Treatment of sepsis in adults. Klin Med. 2012;90(5):31-6."
    for tail in (" Moscow.", " Erratum in: Klin Med. 2013 Mar 1;91(1):5. PMID: 22834131.",
                 " doi: 10.1000/x.2012.1. Comment in: Lancet. 2013;379(9811):e90. German.",
                 " Erratum in: Klin Med. 2013;91(1):5.", " PMID: 22834131. See also Smirnov 2010.", " Russian translation."):
        assert nlm_journal.parse_fields(entry + tail) is None


@pytest.mark.parametrize("own", [
    "28(1):100-5", "28(Suppl 1):S5-9", "28 Suppl 1:S5-9", "28(1 Pt 2):100-5", "28(1):iii-iv", "28(1):CD001234",
])
@pytest.mark.parametrize("label", [
    "Erratum in", "Comment in", "Update in", "Retraction in", "Corrected and republished in",
    "Expression of concern in", "Summary for patients in", "Reprint in", "Dataset described in", "Erratum to",
])
def test_a_related_article_never_lends_its_coordinates(own, label):
    for place in (f"J Clin Oncol. 2010;{own}", f"J Clin Oncol 2010;{own}", "J Clin Oncol. 2010 Jan 5"):
        entry = (f"Smith J, Doe A. Sepsis in adults revisited. {place}. {label}: "
                 "J Clin Oncol. 2010 Mar 1;28(7):1300.")
        for tail in ("", " PMID: 19900000.", " German.", " doi: 10.1000/x.2010.1. PMID: 19900000."):
            assert nlm_journal.parse_fields(entry + tail) is None, entry + tail
            assert "volume" not in readers.parse_entry(entry + tail)["fields"]


@pytest.mark.parametrize("own", [
    "J Clin Oncol. 2010 Jan 5 [Epub ahead of print]", "J Clin Oncol. 2010 Jan 5 Online ahead of print",
    "J Clin Oncol. 2010 1st Quarter;28(Suppl 1):S5-9", "J Clin Oncol 2010 Jan 5. pii: S0735-1097(10)00001-1",
])
@pytest.mark.parametrize("label", ["Erratum in", "Reprint in", "Corrected and republished in"])
def test_a_related_article_after_an_altered_date_never_lends_its_coordinates(own, label):
    assert nlm_journal.parse_fields(
        f"Smith J, Doe A. Sepsis in adults revisited. {own}. {label}: Lancet. 2012 Mar 1;379(7):1300.") is None


@pytest.mark.parametrize("title", [
    "Comment on: Effect of sepsis on outcomes in adults", "Retraction of: Sepsis in adults",
    "Sepsis in 2010: a review", "Sepsis in adults; 2010 update", "Sepsis guidelines. 2010 ACC/AHA update",
    "Sepsis in adults. Comment on: the KEYNOTE-189 trial", "Sepsis in adults. Update of: the 2013 guideline",
    "Sepsis in 2010. 2010: a year in review",
    "Author's reply. Comment on: Surgery for stage III disease",
])
def test_a_title_naming_a_year_or_another_article_is_still_read(title):
    parsed = readers.parse_entry(f"Smith J, Doe A. {title}. J Clin Oncol. 2010 Jan 1;28(1):100-5. PMID: 19900000.")
    fields = parsed["fields"]
    assert tuple(fields[name]["value"] for name in ("title", "journal", "volume")) == (title, "J Clin Oncol", "28")
