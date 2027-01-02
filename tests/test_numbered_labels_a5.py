#!/usr/bin/env python3
# tests/test_numbered_labels_a5.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Numbered-label sequence: hyphen-ended entries, wrapped numbers, unusual starts.

Cases: R3 and PDF-01, PDF-02, PDF-04, PDF-05.
"""

from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

import pytest

from core.parse.biblio.numbering import _loose_numbered_matches
from core.parse.parsing_common import default_parse_references

_SURNAMES = ["Siegel", "Herbst", "Reck", "Gandhi", "Soria", "Peters", "Antonia",
             "Forde", "Hellmann", "Skoulidis", "Planchard", "Aberle", "Goldstraw",
             "Travis", "Topalian", "Polack", "Baden", "Garassino", "Mok", "Wu"]


def _entry(n: int, start: str | None = None) -> str:
    first = start or f"{_SURNAMES[(n - 1) % len(_SURNAMES)]}{n} RL, Miller KD."
    return (f"{first} Title of paper {n} on lung cancer. J Med Sci. "
            f"2020;{n}(1):{n}-{n + 9}. doi:10.1000/jms.{n:04d}")


def _doi(n: int) -> str:
    return f"10.1000/jms.{n:04d}"


def _numbers(refs) -> list[int]:
    return [r["ref_number"] for r in refs]


# -- R3: hyphen-ended entries ------------------------------------------------

_WHO = ("World Health Organization. Global tuberculosis report. Geneva: WHO; 2020. "
        "Available from: https://www.who.int/teams/global-tuberculosis-programme/tb-reports/global-report-")


def test_hyphen_ended_entry_before_the_last_entry_keeps_it_with_its_doi():
    text = "".join(f"{n}. {_entry(n)}\n" for n in range(1, 5))
    text += f"5. {_WHO}\n6. {_entry(6)}\n"
    refs = default_parse_references(text)
    assert _numbers(refs) == [1, 2, 3, 4, 5, 6]
    assert refs[4]["doi"] is None
    assert refs[5]["doi"] == _doi(6)


def test_two_consecutive_hyphen_ended_entries_keep_every_label():
    text = "".join(f"{n}. {_entry(n)}\n" for n in range(1, 4))
    text += f"4. {_WHO}\n5. {_WHO}\n6. {_entry(6)}\n"
    refs = default_parse_references(text)
    assert _numbers(refs) == [1, 2, 3, 4, 5, 6]
    assert refs[5]["doi"] == _doi(6)


def test_hyphen_ended_entries_in_the_middle_keep_their_labels():
    text = "".join(f"{n}. {_entry(n)}\n" for n in range(1, 4))
    text += f"4. {_WHO}\n5. {_WHO}\n" + "".join(f"{n}. {_entry(n)}\n" for n in range(6, 9))
    refs = default_parse_references(text)
    assert _numbers(refs) == list(range(1, 9))


def test_wrapped_range_tail_in_the_last_entry_is_not_a_label():
    text = "".join(f"{n}. {_entry(n)}\n" for n in range(1, 22))
    text += ("22. Garassino MC, Whisenant JG. Outcomes in thoracic malignancies. "
             "Lancet Oncol. 2020;21(7):914-\n23. Epub 2020 Jun 12. doi:10.1016/S1470-2045(20)30314-4\n")
    refs = default_parse_references(text)
    assert _numbers(refs) == list(range(1, 23))
    assert "10.1016/S1470-2045(20)30314-4" in refs[21]["raw_entry"]


# -- PDF-01: a year wrapped into the last entry -----------------------------

def test_year_jump_after_the_last_entry_stays_in_that_entry():
    text = "".join(f"{n}. {_entry(n)}\n" for n in range(1, 6))
    text += ("6. Garassino MC, Whisenant JG, Huang LC, et al. COVID-19 in patients with "
             "thoracic malignancies. Lancet Oncol, 21(7):914-922,\n"
             "2020. doi: 10.1016/S1470-2045(20)30314-4\n")
    refs = default_parse_references(text)
    assert _numbers(refs) == [1, 2, 3, 4, 5, 6]
    assert refs[5]["doi"] == "10.1016/S1470-2045(20)30314-4"


# -- PDF-02: a day of month opens a line with a continuation word ------------

def _pubmed_list(next_start: str | None = None) -> str:
    parts = []
    for n in range(1, 13):
        body = _entry(n, next_start if (n == 10 and next_start) else None)
        if n == 8:
            body += " Epub 2020 Dec\n10. PMID: 30000000."
        parts.append(f"{n}. {body}\n")
    return "".join(parts)


@pytest.mark.parametrize("start", [None, "de Koning HJ, van der Aalst CM."])
def test_pubmed_day_of_month_before_pmid_is_not_a_label(start):
    refs = default_parse_references(_pubmed_list(start))
    assert _numbers(refs) == list(range(1, 13))
    assert "PMID: 30000000" in refs[7]["raw_entry"]
    assert refs[8]["doi"] == _doi(9)
    assert refs[9]["doi"] == _doi(10)


# -- PDF-05: a label whose entry opens unusually -----------------------------

_UNUSUAL = [
    "100,000 Genomes Project Pilot Investigators.",
    "d'Addario G, Dahabreh IJ.",
    "al-Hajj M, Wicha MS.",
    "le Chevalier T, Arriagada R.",
    "eBioMedicine Editorial Board.",
    "\u015awierniak A, Kowalski P.",
    "\u0141ukasiewicz J, Nowak T.",
]


def _loose_list(sep: str, start: str, total: int = 8, at: int = 3) -> str:
    return "".join(
        f"{n}{sep}{_entry(n, start if n == at else None)}\n" for n in range(1, total + 1))


@pytest.mark.parametrize("sep", [" ", "\t"])
@pytest.mark.parametrize("start", _UNUSUAL)
def test_bare_label_list_survives_an_unusual_entry_start(sep, start):
    refs = default_parse_references(_loose_list(sep, start))
    assert _numbers(refs) == list(range(1, 9))
    assert refs[2]["raw_entry"].startswith(start)
    assert [r["doi"] for r in refs] == [_doi(n) for n in range(1, 9)]


def test_wrong_number_wrapped_line_is_not_readmitted():
    text = _loose_list("\t", _UNUSUAL[0]).replace(
        "Title of paper 2 on", "Title of paper 2 on\n227 part 1 of the", 1)
    refs = default_parse_references(text)
    assert _numbers(refs) == list(range(1, 9))
    assert "227 part 1" in refs[1]["raw_entry"]
    assert refs[2]["raw_entry"].startswith(_UNUSUAL[0])


def test_two_candidates_for_the_missing_number_are_refused():
    text = _loose_list("\t", _UNUSUAL[0]).replace(
        "Title of paper 3 on", "Title of paper 3 on\n3 100 patients of the", 1)
    with pytest.raises(ValueError, match="cannot be split unambiguously"):
        default_parse_references(text)


def test_bare_labels_without_a_complete_series_are_refused_not_cut_by_author_year():
    text = "".join(f"{n}\t{_entry(n)}\n" for n in (1, 2, 4, 5, 6, 7, 8))
    with pytest.raises(ValueError, match="cannot be split unambiguously"):
        default_parse_references(text)


@pytest.mark.parametrize("sep", [" ", "\t"])
def test_plain_bare_label_list_is_unchanged(sep):
    refs = default_parse_references(_loose_list(sep, "Reck M, Rodriguez-Abreu D."))
    assert _numbers(refs) == list(range(1, 9))


# -- PDF-04: pdfminer puts one-digit labels alone, two-digit labels inline ----

def test_alone_and_inline_labels_together_make_the_series():
    parts = []
    for n in range(1, 15):
        entry = _entry(n)
        parts.append(f"{n}\n{entry}\n" if n < 10 else f"{n} {entry}\n")
    text = "".join(parts)
    series = _loose_numbered_matches(text)
    assert series is not None and [int(m.group(1)) for m in series] == list(range(1, 15))
    refs = default_parse_references(text)
    assert _numbers(refs) == list(range(1, 15))
    assert [r["doi"] for r in refs] == [_doi(n) for n in range(1, 15)]


# -- follow-ups: digit-start last entry, narrowed forward jump ---------------

def test_digit_start_last_entry_is_readmitted_at_the_tail():
    refs = default_parse_references(_loose_list("\t", _UNUSUAL[0], at=8))
    assert _numbers(refs) == list(range(1, 9))
    assert refs[7]["raw_entry"].startswith(_UNUSUAL[0])
    assert refs[7]["doi"] == _doi(8)


@pytest.mark.parametrize("tail", [
    "(accessed\n9 march 2024).",
    "Accessed\n9 march 2024.",
    "\n9",
])
def test_wrapped_date_or_page_number_after_the_last_entry_is_not_an_entry(tail):
    text = _loose_list("\t", "Reck M, Rodriguez-Abreu D.", at=8).rstrip("\n") + f" {tail}\n"
    text = text.replace(f" {tail}", f"\n{tail}") if tail.startswith("\n") else text
    refs = default_parse_references(text)
    assert _numbers(refs) == list(range(1, 9))


def test_two_tail_candidates_are_refused():
    extra = f"9\t{_entry(9, _UNUSUAL[0])}\n"
    with pytest.raises(ValueError, match="cannot be split unambiguously"):
        default_parse_references(_loose_list("\t", "Reck M, Rodriguez-Abreu D.") + extra + extra)


def test_year_style_jump_with_a_capital_entry_shape_is_kept_as_an_entry():
    text = "".join(f"{n}. {_entry(n)}\n" for n in range(1, 6))
    text += f"20. {_entry(20)}\n"
    refs = default_parse_references(text)
    assert _numbers(refs) == [1, 2, 3, 4, 5, 20]
    assert refs[5]["doi"] == _doi(20)
