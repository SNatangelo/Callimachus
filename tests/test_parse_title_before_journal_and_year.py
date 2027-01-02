# tests/test_parse_title_before_journal_and_year.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The title of an entry that gives its journal and year, with no volume or pages."""

import time

import pytest

from core.parse.journal_abbreviations import is_a_whole_journal_name, without_journal_before_year
from core.parse.reference_readers import parse_entry

AUTHORS = "Rossi A, Bianchi BC, Verdi-Neri D. "
TITLE = "Guidance for authors on the use of new tools"
DOI = "https://doi.org/10.1001/example.2026.12345."


def _title(entry):
    return (parse_entry(entry)["fields"].get("title") or {}).get("value")


@pytest.mark.parametrize("journal", [
    "JAMA", "Nature", "BMJ", "Lancet", "The Lancet", "N Engl J Med", "N. Engl. J. Med.", "Ann Intern Med",
    "JAMA Netw Open", "PLoS One", "Computational Linguistics", "Journal of Clinical Oncology",
])
@pytest.mark.parametrize("close", ["2026. " + DOI, "2026.", "2026", "2026. doi: 10.1001/example.2026.12345"])
def test_the_journal_before_a_year_is_not_in_the_title(journal, close):
    assert _title(f"{AUTHORS}{TITLE}. {journal} {close}") == TITLE


def test_a_question_keeps_its_mark():
    assert _title(f"{AUTHORS}Will new tools exceed physicians? JAMA 2026. {DOI}") == "Will new tools exceed physicians?"


@pytest.mark.parametrize("second", [
    "Italian guidelines", "A systematic review", "Results of the first survey", "The state of science",
    "Report of the working group", "Trends in Nature",
    "Journal policies compared", "Journal editors respond", "Transactions costs revisited", "Archives under threat",
    "Annals of a failure",
])
def test_a_second_sentence_that_names_no_journal_stays(second):
    title = f"{TITLE}. {second}"
    assert without_journal_before_year(title, " 2026. " + DOI) == title


@pytest.mark.parametrize("after", [
    " 2026;335:717-9.", " (2026).", ": a commentary. 2026.", " 2026 update. Geneva: Example Press.", "", ".",
])
def test_only_a_year_and_an_identifier_may_follow(after):
    title = f"{TITLE}. JAMA"
    assert without_journal_before_year(title, after) == title


@pytest.mark.parametrize("name, expected", [
    ("Clin Infect Dis", True), ("Lancet Oncol", True), ("J Clin Oncol", True), ("Science", True),
    ("Annals of Botany", True), ("Acta Oncologica", True), ("Archives of the Example Society", True),
    ("Med", False), ("Trans", False), ("Journal", False), ("A B", False), ("Bull Trans of", False), ("", False),
])
def test_whole_journal_names(name, expected):
    assert is_a_whole_journal_name(name) is expected


def test_a_long_entry_is_read_quickly():
    started = time.perf_counter()
    without_journal_before_year("A. " * 20_000 + "JAMA", " 2026. " + "https://doi.org/" * 20_000 + " x")
    without_journal_before_year("A. " * 20_000 + "JAMA", " 2026.")
    without_journal_before_year("Word here. " * 20_000 + "JAMA", " 2026.")
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize("title, journal", [
    ("Hypertension in the U. K.", "Br. Med. J."), ("Bacteremia in the U. S.", "Clin. Infect. Dis."),
    ("Hypertension in the U.S.", "JAMA"),
])
def test_initials_that_close_a_title_stay_whole(title, journal):
    assert _title(f"{AUTHORS}{title} {journal} 2020.") == title


@pytest.mark.parametrize("close", ["JAMA. 2026.", "JAMA 2026. " + DOI, "Am J Med. 2020."])
def test_a_reply_to_a_cut_author_list_is_a_title(close):
    fields = parse_entry(f"{AUTHORS}Reply to Smith et al. {close}")["fields"]
    assert fields["title"]["value"] == "Reply to Smith et al"
    assert fields["authors"]["value"] == ["Rossi A", "Bianchi BC", "Verdi-Neri D"]


def test_a_word_before_the_address_of_a_site_is_no_journal():
    entry = "Example Service, Example Office. Health A to Z. Stroke. 2024. "
    assert _title(entry + "https://www.example.org/conditions/stroke/") == "Health A to Z. Stroke"
    assert _title(entry + DOI) == "Health A to Z"


@pytest.mark.parametrize("title", [
    "Reply to: Smith et al", "Re: Smith et al", "Statins after stroke: a comment on Smith et al",
    "Cardiac surgery in adults: reply to Smith et al", "Response to the letter by van der Berg et al",
])
def test_an_answer_that_names_its_authors_last_is_a_title(title):
    fields = parse_entry(f"{AUTHORS}{title}. JAMA. 2026.")["fields"]
    assert fields["title"]["value"] == title
    assert fields["authors"]["value"] == ["Rossi A", "Bianchi BC", "Verdi-Neri D"]


@pytest.mark.parametrize("entry", [
    "Rossi A, Bianchi B, and Smith et al. JAMA. 2026.", "Rossi A, van der Berg et al. JAMA. 2026.",
    "van der Berg et al. JAMA. 2026.",
])
def test_an_author_list_before_a_journal_is_no_title(entry):
    assert _title(entry) is None


@pytest.mark.parametrize("title, journal", [
    ("Management of hepatitis C", "N. Engl. J. Med."), ("Activation of protein kinase C", "J. Biol. Chem."),
    ("Treatment of influenza A", "J. Infect. Dis."), ("Management of hepatitis B", "J. Hepatol."),
])
@pytest.mark.parametrize("close", ["2020.", "2020. " + DOI])
def test_the_initial_of_a_journal_is_not_in_the_title(title, journal, close):
    assert _title(f"{AUTHORS}{title}. {journal} {close}") == title


@pytest.mark.parametrize("journal", [
    "npj Digit. Med. 5, 12 (2022).", "npj Quantum Inf. 5, 12 (2022).", "Nucleic acids Res. 23, 334–340 (1995).",
    "Nature struct. Biol. 2, 334–340 (1995).", "Preprint at bioRxiv. 23, 334 (2020).",
])
def test_a_journal_with_a_small_letter_is_no_subtitle(journal):
    assert _title(f"Rossi, A., Bianchi, B. & Verdi, C. Who repairs DNA? {journal}") == "Who repairs DNA"


@pytest.mark.parametrize("locator", ["23, e1–e2 (2022).", "23, e1 (2022)."])
def test_a_subtitle_after_a_question_stays(locator):
    entry = f"Rossi, A., Bianchi, B. & Verdi, C. Why do trials fail? Lessons from oncology. Lancet Oncol. {locator}"
    assert _title(entry) == "Why do trials fail? Lessons from oncology"


@pytest.mark.parametrize("subtitle", [
    "a European perspective", "the UK experience", "an RCT in adults", "in Vitro evidence", "de Novo mutations in autism",
    "Outcomes after kidney transplant", "Kidney transplant", "Asbestos as an occupational hazard", "Time to invest",
    "How the two strains differ", "Lessons From Oncology", "The Role of Inflammation in Cancer",
    "A Systematic Review and Meta-Analysis", "A UK Biobank Study", "COVID-19 and HIV", "Yes",
])
@pytest.mark.parametrize("journal", ["Lancet Oncol. 23, e895–e896 (2022).", "Lancet 399, e12–e13 (2022).",
                                     "Am. J. Transplant. 22, e12–e13 (2022)."])
def test_a_subtitle_with_capitals_or_journal_words_stays(subtitle, journal):
    title = f"Is it safe? {subtitle}"
    assert _title(f"Rossi, A., Bianchi, B. & Verdi, C. {title}. {journal}") == title


@pytest.mark.parametrize("title", [
    "Reply to Smith, Jones, et al", "In reply to Drs Smith et al", "In reply to Dr. Smith et al",
    "Reply to J. Smith et al", "Reply to Smith JA et al",
])
def test_an_answer_to_several_authors_is_a_title(title):
    assert _title(f"{AUTHORS}{title}. JAMA. 2026.") == title


@pytest.mark.parametrize("close, title", [
    ("A randomized trial. Journal of Trials: An International Quarterly, 16, 405–419.",
     "Does it work? A randomized trial"),
    ("JAMA Netw. Open 5, e2212345 (2022).", "Does it work"), ("J. Am. Heart Assoc. 11, e023456 (2022).", "Does it work"),
    ("Nature rev. Genet. 2, 334–340 (2005).", "Does it work"), ("Nature rev. mol. cell Biol. 2, 334–340 (2005).", "Does it work"),
])
def test_a_plain_sentence_after_a_question_is_its_subtitle(close, title):
    assert _title(f"Rossi, A., Bianchi, B. & Verdi, C. Does it work? {close}") == title


@pytest.mark.parametrize("title, journal", [
    ("Zoonotic bacteria: the need for genomic epidemiology", "Lancet Microbe 3, e895–e896 (2022)."),
    ("Zoonotic bacteria go global", "Mbio. 14, e02520–e02523 (2023)."),
])
def test_online_pages_close_the_journal_after_one_plain_sentence(title, journal):
    entry = f"Rossi, A., Bianchi, B. & Verdi, C. {title}. {journal}"
    assert _title(entry) == title
    assert parse_entry(entry)["fields"]["authors"]["value"] == ["Rossi, A.", "Bianchi, B.", "Verdi, C."]


@pytest.mark.parametrize("entry, title", [
    ("Rossi, A., Bianchi, B. and Verdi, C. (2022) Are statins safe after stroke? Lancet, 399, e12–e13.",
     "Are statins safe after stroke?"),
    ("Rossi, A., Bianchi, B. & Verdi, C. The legacy of J. F. Kennedy. Lancet 399, e12–e13 (2022).",
     "The legacy of J. F. Kennedy"),
])
def test_online_pages_leave_an_uncertain_title_to_the_other_rules(entry, title):
    assert _title(entry) == title
