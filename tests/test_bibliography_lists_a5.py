#!/usr/bin/env python3
# tests/test_bibliography_lists_a5.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reference lists: two lists of any size, lone markers, headings, zero-reference gate.

Cases: P4/PDF-13 (a second list of any size refuses),
L03 (a lone wrapped number is not a numbered list), P6a (headings Fonti, Literatur,
Literature, Sources, Zitierte Literatur), P6/zero references (a manuscript whose
citations found no list is refused), PDF-05 tail (a wrapped access date is not an
entry label).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import parse_manuscript
from core.parse.parse_manuscript import CitationMarkersLost
from core.parse.biblio.boundary import _closes_the_sentence_above, _find_biblio_end_index
from core.parse.parsing_common import default_parse_references
from tests.test_bibliography_heading_selection import (
    _AUTHORYEAR_ENTRIES, _NUMERIC_ENTRIES, _pdf_split,
)
from tests.test_numbered_labels_a5 import _entry, _loose_list, _numbers

BODY = (
    "Lung cancer remains the leading cause of cancer death worldwide [1]. "
    "Screening with low-dose computed tomography reduced mortality [2]. "
    "Immunotherapy changed first-line treatment of advanced disease [3].\n"
)
MAIN = (
    "1. Siegel RL, Miller KD, Wagle NS, Jemal A. Cancer statistics, 2023. "
    "CA Cancer J Clin. 2023;73(1):17-48.\n"
    "2. Aberle DR, Adams AM, Berg CD, et al. Reduced lung-cancer mortality with "
    "low-dose computed tomographic screening. N Engl J Med. 2011;365(5):395-409.\n"
    "3. Reck M, Rodriguez-Abreu D, Robinson AG, et al. Pembrolizumab versus chemotherapy "
    "for PD-L1-positive non-small-cell lung cancer. N Engl J Med. 2016;375(19):1823-1833.\n"
)
APP_ENTRIES = [
    "Travis WD, Brambilla E, Nicholson AG, et al. The 2015 World Health Organization "
    "classification of lung tumors. J Thorac Oncol. 2015;10(9):1243-1260.",
    "Goldstraw P, Chansky K, Crowley J, et al. The IASLC lung cancer staging project. "
    "J Thorac Oncol. 2016;11(1):39-51.",
]


def _parse(tmp_path: Path, text: str, name: str = "ms.txt"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return parse_manuscript.parse(str(path), window=1)[0]


def _appendix(heading: str, count: int, prose: str = "Appendix A\n\nStaging follows the IASLC [1].\n\n") -> str:
    entries = "".join(f"{i + 1}. {APP_ENTRIES[i]}\n" for i in range(count))
    return prose + f"{heading}\n\n" + entries


# -- P4 / PDF-13: a second list of any size ----------------------------------

@pytest.mark.parametrize("heading", [
    "References", "Supplementary References", "Appendix References",
    "References for the appendix"])
@pytest.mark.parametrize("count", [1, 2])
def test_a_small_second_numbered_list_refuses_the_manuscript(tmp_path, heading, count):
    text = BODY + "\nReferences\n\n" + MAIN + "\n" + _appendix(heading, count)
    with pytest.raises(ValueError, match="restart their numbering"):
        _parse(tmp_path, text)


def test_appendix_references_before_the_main_list_refuse_too(tmp_path):
    text = (BODY + "\n" + _appendix("Appendix References", 2) + "\nReferences\n\n" + MAIN)
    with pytest.raises(ValueError, match="restart their numbering"):
        _parse(tmp_path, text)


def test_a_second_list_that_continues_the_numbers_is_one_list(tmp_path):
    cont = "".join(f"{4 + i}. {APP_ENTRIES[i]}\n" for i in range(2))
    text = (BODY.replace("[3].", "[3]. Staging follows the IASLC [5].")
            + "\nReferences\n\n" + MAIN + "\nSupplementary References\n\n" + cont)
    result = _parse(tmp_path, text)
    assert len(result["references"]) == 5


AY_BODY = ("Cancer is common (Siegel et al., 2023). Screening works (Reck et al., 2016). "
           "Staging follows the scheme (Aberle et al., 2011).\n")
AY_MAIN = (
    "Reck, M., Rodriguez-Abreu, D., & Robinson, A. G. (2016). Pembrolizumab versus "
    "chemotherapy for lung cancer. New England Journal of Medicine, 375(19), 1823-1833.\n"
    "Siegel, R. L., Miller, K. D., & Jemal, A. (2023). Cancer statistics, 2023. "
    "CA: A Cancer Journal for Clinicians, 73(1), 17-48.\n"
    "Soria, J. C., Ohe, Y., & Vansteenkiste, J. (2018). Osimertinib in untreated "
    "EGFR-mutated lung cancer. New England Journal of Medicine, 378(2), 113-125.\n"
)
AY_APP = (
    "Aberle, D. R., Adams, A. M., & Berg, C. D. (2011). Reduced lung-cancer mortality "
    "with low-dose screening. New England Journal of Medicine, 365(5), 395-409.\n"
)


def test_an_author_year_appendix_list_that_restarts_refuses_the_manuscript(tmp_path):
    text = (AY_BODY + "\nReferences\n\n" + AY_MAIN
            + "\nAppendix\n\nScreening reduced mortality (Aberle et al., 2011).\n\nReferences\n\n" + AY_APP)
    with pytest.raises(ValueError, match="author-year reference lists"):
        _parse(tmp_path, text)


def test_a_repeated_author_year_heading_that_continues_alphabetically_is_not_a_second_list(tmp_path):
    text = (AY_BODY + "\nReferences\n\n" + AY_MAIN.split("Siegel")[0]
            + "\nReferences\n\nSiegel" + AY_MAIN.split("Siegel", 1)[1])
    assert len(_parse(tmp_path, text)["references"]) == 3


def test_two_chapter_lists_do_not_swallow_the_body_between_them(tmp_path):
    text = (
        "Intro prose.\n\nReferences\n\n"
        "Adams, J. (2019). First chapter source. Journal of Examples, 12(1), 1-10.\n\n"
        "Chapter 2\n\n"
        "The second chapter builds on earlier work (Baker, 2020). It also relies on a further "
        "finding (Clark, 2021).\n\n"
        "References\n\n"
        "Baker, K. (2020). Second chapter source. Journal of Examples, 13(2), 11-20.\n"
        "Clark, L. (2021). Another source for the second chapter. Journal of Examples, 14(3), 21-30.\n")
    parsed = _parse(tmp_path, text)
    assert len(parsed["references"]) == 2


def test_three_entry_chapter_lists_do_not_swallow_the_body_between_them(tmp_path):
    text = (
        "Intro prose.\n\nReferences\n\n"
        "Adams, J. (2019). First chapter source. Journal of Examples, 12(1), 1-10.\n"
        "Baker, K. (2020). Second chapter source. Journal of Examples, 13(2), 11-20.\n"
        "Clark, L. (2021). Third chapter source. Journal of Examples, 14(3), 21-30.\n\n"
        "Chapter 2\n\n"
        "The second chapter builds on earlier work (Davis, 2018). It also relies on a further "
        "finding (Evans, 2017).\n\n"
        "References\n\n"
        "Davis, M. (2018). Fourth source. Journal of Examples, 15(1), 31-40.\n"
        "Evans, N. (2017). Fifth source. Journal of Examples, 16(2), 41-50.\n")
    raw = [ref["raw_entry"] for ref in _parse(tmp_path, text)["references"]]
    assert len(raw) == 2
    assert not any("second chapter builds" in entry for entry in raw)


def test_a_second_list_after_supplementary_prose_is_not_merged_with_a_two_entry_list(tmp_path):
    text = (
        "Intro prose (Adams, 2019).\n\nReferences\n\n"
        "Adams, J. (2019). First source. Journal of Examples, 12(1), 1-10.\n"
        "Baker, K. (2020). Second source. Journal of Examples, 13(2), 11-20.\n\n"
        "Supplementary methods\n\n"
        "Samples were collected over three weeks and stored at low temperature until analysis was done.\n\n"
        "References\n\n"
        "Clark, L. (2021). Source of the supplement. Journal of Examples, 14(3), 21-30.\n")
    parsed = _parse(tmp_path, text)
    raw = [ref["raw_entry"] for ref in parsed["references"]]
    assert len(raw) == 1 and raw[0].startswith("Clark")
    assert not any("Samples were collected" in entry for entry in raw)


def test_supplementary_appendix_heading_ends_the_main_bibliography(tmp_path):
    text = (BODY + "\nReferences\n\n" + MAIN
            + "\nSupplementary Appendix\n\nA volume-based screening strategy confirmed "
            "the mortality benefit in a European population.\n")
    refs = _parse(tmp_path, text)["references"]
    assert len(refs) == 3
    assert "Supplementary Appendix" not in refs[2]["raw_entry"]
    assert "volume-based" not in refs[2]["raw_entry"]


# -- L03: a lone wrapped number is not a numbered list -----------------------

_AY_WRAPPED = (
    "Vaswani, A., Shazeer, N., Parmar, N., Uszkoreit, J., Jones, L., Gomez, A. N., Kaiser, L.,\n"
    "& Polosukhin, I. (2017). Attention is all you need. Advances in Neural Information Processing\n"
    "Systems,\n30.\n"
    "Woolf, V. (2019). A room of one's own and other essays on writing. London: Hogarth Press.\n"
    "Zhang, Y., & Lee, K. (2020). Learning representations of language models. Journal of\n"
    "Machine Learning Research, 21(4), 1-40.\n"
)


def test_a_lone_wrapped_number_above_twenty_does_not_make_a_numbered_list():
    refs = default_parse_references(_AY_WRAPPED)
    assert len(refs) == 3
    assert refs[0]["raw_entry"].startswith("Vaswani")


# -- P6a: bibliography headings ----------------------------------------------

@pytest.mark.parametrize("heading", [
    "Literatur", "Literature", "Sources", "Fonti", "Zitierte Literatur",
    "Fonti bibliografiche"])
def test_more_bibliography_headings_read_their_list(tmp_path, heading):
    result = _parse(tmp_path, BODY + f"\n{heading}\n\n" + MAIN)
    assert len(result["references"]) == 3


# -- zero references with citations: refused ---------------------------------

def test_citations_without_any_reference_list_are_refused(tmp_path):
    with pytest.raises(CitationMarkersLost, match="no reference list was read") as error:
        _parse(tmp_path, BODY)
    assert "bibliography heading" in str(error.value)


def test_the_override_lets_a_listless_manuscript_through(tmp_path, monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", "1")
    assert _parse(tmp_path, BODY)["references"] == []


def test_no_markers_and_no_references_is_unaffected(tmp_path):
    result = _parse(tmp_path, "A plain essay without any citation at all. It has two sentences.\n")
    assert result["references"] == []


# -- PDF-05 tail: a wrapped access date is not an entry label -----------------

_DATES = ["Accessed\n9 March 2024.", "(accessed\n12 March 2024).", "Accessed\n3 May 2024).",
          "Retrieved\n9 Mar 2024.", "cited\n9 March 2024."]


@pytest.mark.parametrize("tail", _DATES)
def test_a_wrapped_access_date_after_the_last_entry_stays_in_that_entry(tail):
    text = _loose_list("\t", "Reck M, Rodriguez-Abreu D.", at=8).rstrip("\n") + f" {tail}\n"
    text += "Further text of the entry continues here with a long wrapped line of words.\n"
    refs = default_parse_references(text)
    assert _numbers(refs) == list(range(1, 9))
    assert "March" in refs[7]["raw_entry"] or "May" in refs[7]["raw_entry"] or "Mar" in refs[7]["raw_entry"]


@pytest.mark.parametrize("tail", _DATES)
@pytest.mark.parametrize("sep", [" ", "\t"])
def test_a_wrapped_access_date_in_the_middle_stays_in_its_entry(tail, sep):
    text = "".join(
        f"{n}{sep}{_entry(n)}" + (f" {tail}\n" if n == 4 else "\n") for n in range(1, 9))
    refs = default_parse_references(text)
    assert _numbers(refs) == list(range(1, 9))
    assert [r["doi"] for r in refs] == [f"10.1000/jms.{n:04d}" for n in range(1, 9)]


def test_a_genuine_entry_opening_with_a_month_like_name_is_kept():
    text = _loose_list("\t", "Martin J, Rodriguez-Abreu D.", at=8)
    refs = default_parse_references(text)
    assert _numbers(refs) == list(range(1, 9))
    assert refs[7]["raw_entry"].startswith("Martin J")


def test_a_numbered_list_followed_by_an_author_year_appendix_list_refuses(tmp_path):
    text = (BODY + "\nReferences\n\n" + MAIN
            + "\nAppendix A\n\nResponse followed standard criteria [1].\n\nReferences\n\n" + AY_APP)
    with pytest.raises(ValueError, match="numbered and an author-year"):
        _parse(tmp_path, text)


def test_two_bare_label_lists_refuse_the_manuscript(tmp_path):
    def bare(entries):
        return "".join(f"{n} {e}\n" for n, e in enumerate(entries, 1))
    main = [_entry(n) for n in range(1, 9)]
    app = [_entry(n, f"Appendix{n} A, B.") for n in range(1, 4)]
    text = (BODY + "\nReferences\n\n" + bare(main)
            + "\nAppendix\n\nStaging follows the IASLC [1].\n\nReferences\n\n" + bare(app))
    with pytest.raises(ValueError, match="restart their numbering"):
        _parse(tmp_path, text)


# -- a repeated heading inside one list, and a two-entry first list ----------

_ZETA = "Zeta, Z. (2025). Sixth synthetic entry. Journal Zeta, 17(6), 61-70."
_CITING_BODY = ("Intro (Alpha, 2020) and (Beta, 2021), (Gamma, 2022), (Delta, 2023), "
                "(Epsilon, 2024), (Zeta, 2025).\n\n")


@pytest.mark.parametrize("above", [5, 3])
def test_an_author_year_list_continuing_under_a_repeated_heading_is_one_list(tmp_path, above):
    first = "\n".join(_AUTHORYEAR_ENTRIES.splitlines()[:above])
    cited = ", ".join(f"({n}, {y})" for n, y in
                      [("Alpha", 2020), ("Beta", 2021), ("Gamma", 2022), ("Delta", 2023),
                       ("Epsilon", 2024)][:above] + [("Zeta", 2025)])
    parsed = _parse(tmp_path, f"Intro {cited}.\n\nReferences\n" + first
                    + "\n\nReferences\n" + _ZETA)
    assert len(parsed["references"]) == above + 1
    assert parsed["_debug"].get("orphans", []) == []


def test_an_author_year_list_restarting_under_a_repeated_heading_still_refuses(tmp_path):
    with pytest.raises(ValueError, match="restart the alphabet"):
        _parse(tmp_path, _CITING_BODY + "References\n" + _AUTHORYEAR_ENTRIES
               + "\n\nReferences\nAbel, A. (2019). Earlier synthetic entry. Journal Abel, 9(1), 1-9.")


def test_a_two_entry_numbered_list_is_not_replaced_by_a_later_one_entry_list():
    text = ("Introduction text.\n\nREFERENCES CITED\n" + _NUMERIC_ENTRIES
            + "\n\nREFERENCES\n[1] Zeta, Z. (2025). Sixth synthetic entry. "
            "Journal Zeta, 17(6), 61-70. https://doi.org/10.5555/zeta.2025.6")
    with pytest.raises(ValueError, match="restart their numbering"):
        _pdf_split(text)


def test_a_two_line_contents_list_under_references_is_not_a_first_list():
    text = ("Introduction text.\n\nREFERENCES\n1 Introduction 3\n2 Methods 7\n\nREFERENCES\n"
            "[1] Zeta, Z. (2025). Sixth synthetic entry. Journal Zeta, 17(6), 61-70. "
            "https://doi.org/10.5555/zeta.2025.6")
    _body, _cut, bibliography = _pdf_split(text)
    assert "Sixth synthetic entry" in bibliography



@pytest.mark.parametrize("last_word", ["empirical", "post-2008", "(empirical)", "“new”"])
def test_a_wrapped_sentence_ending_in_literature_is_not_a_heading(tmp_path, last_word):
    text = (
        "Offenders and distance\n\nThe argument follows Alpha (2020), Beta (2021), Gamma (2022), Delta (2023) and Epsilon (2024).\n"
        "No assessment yet summarizes the available evidence in the "
        f"{last_word}\n"
        "literature.\n"
        "Canter, D., & Larkin, P. (1993) first described the pattern.\n"
        "Goodwill, A., & Alison, L. (2005) then added the direction.\n"
        "Hammond, L., & Youngs, D. (2011) then tested the decay function.\n\n"
        "References\n\n" + _AUTHORYEAR_ENTRIES + "\n"
    )
    parsed = _parse(tmp_path, text)
    assert len(parsed["references"]) == 5


def test_a_last_title_wrapped_onto_literature_does_not_end_the_list():
    lines = [*_AUTHORYEAR_ENTRIES.splitlines(),
             "Zeta, T. (2020). A survey of the empirical", "literature.",
             "Journal of Surveys, 4(1), 1-20."]
    assert _find_biblio_end_index(lines) is None


@pytest.mark.parametrize("heading", ["literature", "references", "References.", "Literature."])
def test_a_real_lone_heading_still_opens_the_list(tmp_path, heading):
    text = (
        "The argument follows Alpha (2020), Beta (2021), Gamma (2022), Delta (2023) and Epsilon (2024).\n\n"
        f"{heading}\n\n" + _AUTHORYEAR_ENTRIES + "\n"
    )
    assert len(_parse(tmp_path, text)["references"]) == 5


def test_a_heading_under_a_page_number_stays_a_heading():
    assert not _closes_the_sentence_above(["12", "references."], 1)
