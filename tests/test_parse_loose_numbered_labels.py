#!/usr/bin/env python3
# tests/test_parse_loose_numbered_labels.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A list labelled "1 Siegel", "1.Siegel", "1: Siegel" or "1 - Siegel" is numbered.

Reviewer defect P1 (plain-text trigger, 2026-12-14).  The strict entry marker
takes only "[1]", "(1)", "1. " and "1) ".  Any other label left the list
unnumbered; the author-year splitter then cut every entry before its journal,
and entry n carried its own DOI with the authors and title of entry n+1, at
100% coverage and without a warning.
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

import pytest

from core.parse import parse_manuscript
from core.parse.biblio.numbering import (
    _loose_numbered_matches, _loose_spine_trusted, with_plain_written_labels)
from core.parse.biblio.two_lists import TwoNumberedLists
from core.parse.parsing_common import default_parse_references

_FIXTURE = (_PROJECT_ROOT / "tests" / "fixtures" / "parse_reviewer_cases"
            / "num_bare.txt")
_DOIS = [
    "10.3322/caac.21763", "10.1038/nature25183", "10.1056/NEJMoa1606774",
    "10.1056/NEJMoa1801005", "10.1056/NEJMoa1713137", "10.1056/NEJMoa1704795",
]
_FIRST_AUTHORS = ["Siegel RL", "Herbst RS", "Reck M", "Gandhi L", "Soria JC", "Peters S"]


def _parsed(path, text):
    path.write_text(text, encoding="utf-8")
    return parse_manuscript.parse(str(path), window=1)[0]["references"]


def _assert_whole(refs):
    assert [r["ref_number"] for r in refs] == [1, 2, 3, 4, 5, 6]
    assert [r["doi"] for r in refs] == _DOIS
    assert [r["raw_entry"].split(",")[0] for r in refs] == _FIRST_AUTHORS


@pytest.mark.parametrize("suffix", [".txt", ".md"])
@pytest.mark.parametrize("label", [
    r"\1 ", "\\1\t", r"\1.", r"\1: ", r"\1 - ", r"\1 – ",
    # The number alone on its line, as LibreOffice's PDF of a BMJ list reads.
    "\\1 \n", "\\1\n",
    # Raised, as Pandoc and HTML write it.
    r"^\1^ ", r"<sup>\1</sup> ", r"<sup>\1</sup>",
])
def test_loose_label_keeps_each_reference_whole(tmp_path, label, suffix):
    text = re.sub(r"(?m)^(\d) (?=[A-Z])", label, _FIXTURE.read_text(encoding="utf-8"))
    _assert_whole(_parsed(tmp_path / ("doc" + suffix), text))


@pytest.mark.parametrize("text", [
    # A wrapped locator that opens a line breaks the 1..N run: no guess.
    "1 Siegel RL. A.\n2 Herbst RS. B.\n12 Suppl 4:iv192.\n3 Reck M. C.\n",
    # A gap or a list that does not start at 1.
    "1 Siegel RL. A.\n3 Herbst RS. B.\n4 Reck M. C.\n",
    "2 Siegel RL. A.\n3 Herbst RS. B.\n4 Reck M. C.\n",
    # Fewer than three labels.
    "1 Siegel RL. A.\n2 Herbst RS. B.\n",
    # A bare space before a lower-case word is not a label.
    "1 siegel RL. A.\n2 herbst RS. B.\n3 reck M. C.\n",
])
def test_anything_but_an_exact_run_is_not_a_loose_spine(text):
    assert _loose_numbered_matches(text) is None


def test_a_name_particle_may_follow_a_bare_label():
    text = "1 Siegel RL. A.\n2 de Koning HJ. B.\n3 van der Berg K. C.\n"
    matches = _loose_numbered_matches(text)
    assert [m.group(1) for m in matches] == ["1", "2", "3"]
    assert text[matches[1].end():].startswith("de Koning")


_BRACKETED = (
    "[1] Siegel RL, Miller KD. Cancer statistics, 2023. CA Cancer J Clin. 2023;73(1):17-48.\n"
    "[2] Herbst RS, Morgensztern D. The biology of lung cancer. Nature. 2018;553:446-454.\n"
    "[3] Reck M. Pembrolizumab versus chemotherapy. N Engl J Med. 2016;375:1823-1833.\n"
)
_LEGENDS = (
    "\nFigure legends\n1 Kaplan-Meier estimates of overall survival\n"
    "2 Forest plot of hazard ratios\n3 Progression-free survival by subgroup\n"
    "4 Waterfall plot of best response\n"
)


def test_numbered_legends_after_a_real_list_do_not_replace_it():
    # Branch review: four "n Caption" lines outnumbered the three [n] labels
    # and every citation was mapped onto a figure legend.
    refs = default_parse_references(_BRACKETED + _LEGENDS)
    assert [(r["ref_number"], r["raw_entry"][:6]) for r in refs] == [
        (1, "Siegel"), (2, "Herbst"), (3, "Reck M")]


def test_a_loose_run_must_open_the_list():
    apa = (
        "Siegel, R. L., & Jemal, A. (2023). Cancer statistics. CA, 73(1), 17-48.\n"
        "Herbst, R. S., & Boshoff, C. (2018). Lung cancer biology. Nature, 553, 446-454.\n"
        "Reck, M., & Robinson, A. G. (2016). Pembrolizumab. NEJM, 375, 1823-1833.\n"
        "\nNotes\n1 Male participants only\n2 Female participants only\n3 All participants\n"
    )
    loose = _loose_numbered_matches(apa)
    assert loose is not None and not _loose_spine_trusted(apa, loose, [])
    assert default_parse_references(apa)[0]["raw_entry"].startswith("Siegel")


def test_pdf_with_each_number_on_its_own_line_keeps_every_entry():
    # Second review: LibreOffice's PDF of a BMJ/Lancet list puts "1 " on one
    # line and "Siegel RL, ..." on the next.  Read unnumbered, entry n carried
    # the title of n and the authors of n+1, with no warning.
    pdf = _FIXTURE.parent / "p1_number_own_line_bmj.pdf"
    result, _ = parse_manuscript.parse(str(pdf), window=1)
    refs = result["references"]
    assert [r["ref_number"] for r in refs] == list(range(1, 19))
    assert [r["raw_entry"][:6] for r in refs[:3]] == ["Siegel", "Herbst", "Antoni"]
    assert refs[0]["doi"] == "10.3322/caac.21763"


_LOOSE_ROWS = [
    "1 Siegel RL, Miller KD. Cancer statistics, 2023. CA Cancer J Clin 2023;73:17-48. doi:10.3322/caac.21763",
    "2 Herbst RS, Morgensztern D. The biology and management of lung cancer. Nature 2018;553:446-54. doi:10.1038/nature25183",
    "3 Antonia SJ, Villegas A. Durvalumab after chemoradiotherapy in stage III lung cancer. N Engl J Med 2017;377:1919-29. doi:10.1056/NEJMoa1709937",
    "4 Reck M, Rodriguez-Abreu D. Pembrolizumab versus chemotherapy for lung cancer. N Engl J Med 2016;375:1823-33. doi:10.1056/NEJMoa1606774",
    "5 Gandhi L, Rodriguez-Abreu D. Pembrolizumab plus chemotherapy in metastatic lung cancer. N Engl J Med 2018;378:2078-92. doi:10.1056/NEJMoa1801005",
    "6 Soria JC, Ohe Y. Osimertinib in untreated EGFR-mutated advanced lung cancer. N Engl J Med 2018;378:113-25. doi:10.1056/NEJMoa1713137",
]


@pytest.mark.parametrize("interloper", ["12\nJournal of Thoracic Research", "553\nSuppl 2:446"])
def test_a_lone_number_among_inline_labels_is_not_a_label(interloper):
    # A page number or a wrapped volume alone on its line broke the
    # exact 1..N run, and the list fell to the author-year splitter, which
    # gave entry n the authors and title of n+1.
    rows = [*_LOOSE_ROWS[:3], interloper, *_LOOSE_ROWS[3:]]
    refs = default_parse_references("\n".join(rows))
    assert [r["ref_number"] for r in refs] == [1, 2, 3, 4, 5, 6]
    assert [r["raw_entry"][:5] for r in refs] == ["Siege", "Herbs", "Anton", "Reck ", "Gandh", "Soria"]


def test_page_numbers_above_an_author_year_list_are_not_labels():
    rows = []
    for page, pair in enumerate([("Adams J, Brown K (2020) A study. Journal of Things 12:1-10.",
                                  "Clark P, Dunn Q (2019) Another study. Journal of Stuff 7:11-20."),
                                 ("Evans R, Ford S (2018) Third study. Journal of Items 3:21-30.",
                                  "Grant T, Hill U (2017) Fourth study. Journal of Objects 9:31-40."),
                                 ("Irwin V, Jones W (2016) Fifth study. Journal of Matter 5:41-50.",
                                  "King X, Lee Y (2015) Sixth study. Journal of Bits 2:51-60.")], 1):
        rows += [str(page), *pair]
    assert _loose_numbered_matches("\n".join(rows)) is None
    refs = default_parse_references("\n".join(rows))
    assert len(refs) == 6 and refs[1]["raw_entry"].startswith("Clark P")


def test_lone_number_labels_with_wrapped_author_lists_keep_every_entry():
    # A Vancouver author list wrapped after "Hui R," put a line that
    # looks like an author-year start under the label; read as a second entry,
    # it sent the whole list back to the author-year splitter.
    text = "\n".join([
        "1", "Siegel RL, Miller KD, Wagle NS, Jemal A. Cancer statistics, 2023. CA",
        "Cancer J Clin 2023;73:17-48. doi:10.3322/caac.21763",
        "2", "Herbst RS, Morgensztern D, Boshoff C. The biology and management of",
        "non-small cell lung cancer. Nature 2018;553:446-54. doi:10.1038/nature25183",
        "3", "Antonia SJ, Villegas A, Daniel D, Vicente D, Murakami S, Hui R,",
        "Yokoi T, Chiappori A, Lee KH, et al. Durvalumab after chemoradiotherapy in stage III",
        "non-small-cell lung cancer. N Engl J Med 2017;377:1919-29. doi:10.1056/NEJMoa1709937",
        "4", "Reck M, Rodriguez-Abreu D, Robinson AG, Hui R, Csoszi T, Fulop A,",
        "Gottfried M, Peled N, Tafreshi A, et al. Pembrolizumab versus chemotherapy for",
        "PD-L1-positive non-small-cell lung cancer. N Engl J Med 2016;375:1823-33. doi:10.1056/NEJMoa1606774",
    ])
    refs = default_parse_references(text)
    assert [r["ref_number"] for r in refs] == [1, 2, 3, 4]
    assert [r["raw_entry"][:5] for r in refs] == ["Siege", "Herbs", "Anton", "Reck "]


def _list_of_fixture(label):
    """The fixture's text above its list, and its entries labelled by *label*."""
    head, tail = _FIXTURE.read_text(encoding="utf-8").split("\n1 Siegel", 1)
    entries = re.split(r"\n+(?=\d [A-Z])", "1 Siegel" + tail.rstrip())
    return head, [label(int(entry[0])) + entry[2:] for entry in entries]


@pytest.mark.parametrize("suffix", [".txt", ".md"])
def test_unicode_raised_labels_are_numbers(tmp_path, suffix):
    head, entries = _list_of_fixture(lambda n: "⁰¹²³⁴⁵⁶"[n])
    _assert_whole(_parsed(tmp_path / ("doc" + suffix), head + "\n" + "\n".join(entries)))


def test_word_raised_labels_are_numbers():
    """The Word reader marks a raised "1" as ⟦SUP:1⟧, in the list too."""
    _head, entries = _list_of_fixture(lambda n: f"⟦SUP:{n}⟧ ")
    _assert_whole(default_parse_references("\n".join(entries)))


def test_a_raised_mass_number_inside_the_list_is_not_a_label():
    rows = [f"{'⁰¹²³⁴⁵⁶'[n]} {row[2:]}" for n, row in enumerate(_LOOSE_ROWS, 1)]
    rows.insert(1, "¹⁸F uptake in tumours.")
    refs = default_parse_references("\n".join(rows))
    _assert_numbers_and_authors(refs)
    assert "¹⁸F uptake" in refs[0]["raw_entry"]


_RAISED_NOTES = ["¹ Adjusted for age and sex.", "² Data missing for three patients.",
                 "³ Significant at the five percent level."]


def test_raised_notes_below_the_list_are_not_its_labels():
    _assert_numbers_and_authors(default_parse_references("\n".join(
        [*_LOOSE_ROWS, "", "Notes", "", *_RAISED_NOTES])))


def test_raised_notes_above_a_dotted_list_are_not_another_list():
    dotted = [row.replace(" ", ". ", 1) for row in _LOOSE_ROWS]
    _assert_numbers_and_authors(default_parse_references("\n".join(
        ["¹ Data available at https://example.org/a.", "² Code available at https://example.org/b.",
         "³ Protocol available at https://example.org/c.", "", *dotted])))


@pytest.mark.parametrize("bullet", ["", "- "])
def test_numbered_rows_below_a_markdown_list_without_numbers(tmp_path, bullet):
    """A gap in their numbers stopped the analysis of a list that has no numbers."""
    entries = "\n\n".join(
        f"{bullet}{name}, A. ({2001 + n}). Sleep and memory in adults. Lancet, {300 + n}(2), 100-110."
        for n, name in enumerate(["Brown", "Chen", "Garcia", "Rossi", "Smith"]))
    rows = "\n".join(f"{n} Adjusted for age and sex." for n in (1, 2, 3, 5, 6))
    refs = _parsed(tmp_path / "doc.md",
                   f"Sleep matters (Brown, 2001; Chen, 2002; Garcia, 2003).\n\n## References\n\n{entries}\n\n## Notes\n\n{rows}\n")
    assert [r["raw_entry"].split(",")[0] for r in refs[:4]] == ["Brown", "Chen", "Garcia", "Rossi"]


def test_a_raised_mass_number_is_not_a_label():
    text = "\n".join([_LOOSE_ROWS[0][2:], "¹⁸F uptake in tumours.", _LOOSE_ROWS[1][2:]])
    assert "¹⁸F uptake" in default_parse_references(text)[0]["raw_entry"]


@pytest.mark.parametrize("line", [
    "The works cited in this article are listed below in order of appearance.",
    "Le opere citate in questo articolo, in ordine di comparsa:",
])
def test_a_sentence_may_introduce_the_list(line):
    _assert_numbers_and_authors(default_parse_references("\n".join([line, *_LOOSE_ROWS])))


@pytest.mark.parametrize("first", [
    "Smith J, Brown A. Sleep and memory in adults. Lancet, in press for the next volume.",
    "World Health Organization. Global tuberculosis report: sources and methods. Geneva: WHO.",
    "Smith J, Brown A. Works on sleep in adults: a review of cited sources. Lancet, in press.",
])
def test_an_entry_without_a_number_is_not_the_introduction(first):
    text = "\n".join([first, *_LOOSE_ROWS])
    assert not _loose_spine_trusted(text, _loose_numbered_matches(text, strict_reading_ok=False), [])


def _assert_numbers_and_authors(refs):
    assert [(r["ref_number"], r["raw_entry"][:4]) for r in refs] == [
        (n, row[2:6]) for n, row in enumerate(_LOOSE_ROWS, 1)]


@pytest.mark.parametrize("suffix", [".txt", ".md"])
@pytest.mark.parametrize("digits", ["123", "¹²³"])
def test_two_lists_with_bare_labels_are_refused(tmp_path, suffix, digits):
    """The second list replaced the first: citation [1] led to the supplement."""
    rows = "\n".join(digit + row[1:] for digit, row in zip(digits, _LOOSE_ROWS))
    other = "\n".join(digit + row[1:] for digit, row in zip(digits, _LOOSE_ROWS[3:]))
    text = (f"Lung cancer is common [1-3].\n\nReferences\n\n{rows}\n\n"
            f"Supplementary References\n\n{other}\n")
    with pytest.raises(TwoNumberedLists):
        _parsed(tmp_path / ("doc" + suffix), text)


@pytest.mark.parametrize("suffix", [".txt", ".md"])
def test_numbered_steps_below_a_bare_list_do_not_take_its_place(tmp_path, suffix):
    text = "\n".join(["Lung cancer is common [1-3].", "", "References", "", *_LOOSE_ROWS, "",
                      "Protocol", "", "1. Wash the plate twice.", "2. Add the buffer.",
                      "3. Dry the plate."])
    with pytest.raises(TwoNumberedLists, match="Siegel.*Wash the plate"):
        _parsed(tmp_path / ("doc" + suffix), text)


def test_a_raised_label_glued_to_any_name_is_read(tmp_path):
    names = ["WHO Collaborative Group", "O'Brien K", "IARC Working Group", "R. L. Siegel"]
    rows = "\n\n".join(f"<sup>{n}</sup>{name}. Sleep and memory in adults. Lancet 2005;30{n}:100-110."
                       for n, name in enumerate(names, 1))
    refs = _parsed(tmp_path / "doc.md", f"Sleep matters [1-4].\n\n## References\n\n{rows}\n")
    assert [(r["ref_number"], r["raw_entry"][:9]) for r in refs] == [
        (n, name[:9]) for n, name in enumerate(names, 1)]


_RAISED_ROWS = [digit + row[1:] for digit, row in zip("¹²³", _LOOSE_ROWS)]


def test_a_raised_mass_number_equal_to_the_next_label_is_not_that_label():
    rows = [_RAISED_ROWS[0], "²H-labelled tracers.", *_RAISED_ROWS[1:]]
    refs = default_parse_references("\n".join(rows))
    assert [r["ref_number"] for r in refs][:3] == [1, 2, 3]
    assert "²H-labelled" in refs[0]["raw_entry"] and refs[1]["raw_entry"][:4] == _LOOSE_ROWS[1][2:6]


@pytest.mark.parametrize("glue", [" ", ""])
def test_a_raised_label_typed_twice_is_refused(glue):
    """The second entry 2 became part of the first, without notice."""
    twice = f"²{glue}J. Soria. Osimertinib in lung cancer. N Engl J Med 2018;378:113-25."
    more = [f"{digit} Peters S. Alectinib in lung cancer. N Engl J Med 201{n};377:829-38."
            for n, digit in enumerate("⁴⁵", 4)]
    with pytest.raises(ValueError, match="cannot be split unambiguously"):
        default_parse_references("\n".join([*_RAISED_ROWS[:2], twice, _RAISED_ROWS[2], *more]))


def _assert_own_entries(refs):
    assert [r["ref_number"] for r in refs] == [1, 2, 3, 4, 5, 6]
    assert [r["raw_entry"] for r in refs] == [re.sub(r"^\d+\s+", "", row) for row in _LOOSE_ROWS]


@pytest.mark.parametrize("suffix", [".txt", ".md"])
@pytest.mark.parametrize("label", [
    "[{}]: ", "[{}]. ", "[{}]", "{}.) ", "Ref. {}. ", "Ref {}. ",
])
def test_a_label_with_other_punctuation_labels_its_entry(tmp_path, suffix, label):
    """Unread, the list was cut before each journal and every entry lent its head to the one above."""
    rows = [label.format(n) + re.sub(r"^\d+\s+", "", row) for n, row in enumerate(_LOOSE_ROWS, 1)]
    text = "A study\n\nOne [1], two [2], three [3], four [4], five [5], six [6].\n\nReferences\n\n"
    if suffix == ".md":
        text = "# " + text.replace("References", "## References")
    _assert_own_entries(_parsed(tmp_path / f"paper{suffix}", text + "\n".join(rows) + "\n"))


def test_those_labels_are_read_by_the_default_reader_that_word_files_use():
    rows = [f"[{n}]: " + re.sub(r"^\d+\s+", "", row) for n, row in enumerate(_LOOSE_ROWS, 1)]
    _assert_own_entries(default_parse_references("\n".join(rows)))


_CIRCLED = "①②③④⑤⑥"
_LABEL_KINDS = {
    "circled": lambda n: _CIRCLED[n - 1] + " ",
    "wide": lambda n: f"［{n}］ ",
    "wide_digits": lambda n: f"［{'１２３４５６'[n - 1]}］",
    "lettered": lambda n: f"[R{n}] ",
    "braced": lambda n: f"{{{n}}} ",
    "hashed": lambda n: f"#{n} ",
}


def _paper(path, suffix, rows):
    text = "A study\n\nOne [1], two [2], three [3], four [4], five [5], six [6].\n\nReferences\n\n"
    if suffix == ".md":
        text = "# " + text.replace("References", "## References")
    return _parsed(path / f"paper{suffix}", text + "\n".join(rows) + "\n")


@pytest.mark.parametrize("kind, suffix", [
    (kind, suffix) for kind in _LABEL_KINDS for suffix in (".txt", ".md")
    if (kind, suffix) != ("lettered", ".txt")])  # read by its keys: see below
def test_other_kinds_of_label_label_their_entries(tmp_path, kind, suffix):
    rows = [_LABEL_KINDS[kind](n) + re.sub(r"^\d+\s+", "", row) for n, row in enumerate(_LOOSE_ROWS, 1)]
    _assert_own_entries(_paper(tmp_path, suffix, rows))


@pytest.mark.parametrize("suffix", [".txt", ".md"])
@pytest.mark.parametrize("first, then, switch", [("[{}]: ", "{}.) ", 4), ("{}.) ", "Ref. {}. ", 3)])
def test_one_list_may_go_on_with_another_typed_label(tmp_path, suffix, first, then, switch):
    rows = [(first if n < switch else then).format(n) + re.sub(r"^\d+\s+", "", row)
            for n, row in enumerate(_LOOSE_ROWS, 1)]
    _assert_own_entries(_paper(tmp_path, suffix, rows))


def test_a_text_list_read_by_its_keys_keeps_them(tmp_path, monkeypatch):
    """"[R1]" in a .txt list was already split by its keys: nothing in it is retyped."""
    monkeypatch.setenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", "1")
    rows = [f"[R{n}] " + re.sub(r"^\d+\s+", "", row) for n, row in enumerate(_LOOSE_ROWS, 1)]
    assert [r["raw_entry"] for r in _paper(tmp_path, ".txt", rows)] == rows


_ODD_OPENINGS = ["3D printing in surgery. Lancet. 2020;395:10-12.",
                 "2020 guideline for sleep in adults. BMJ. 2020;370:m1.",
                 "*Smith J, Brown A. Sleep and memory. Lancet. 2019;393:1-9.",
                 "_Rossi M_, Chen L. Memory in adults. Nature. 2018;553:446-54.",
                 "Garcia P. Naps. Sleep. 2017;40:1-8.",
                 "5-year survival after surgery. JAMA. 2016;315:100-9."]


@pytest.mark.parametrize("suffix", [".txt", ".md"])
@pytest.mark.parametrize("label", [
    "[{}]: ", "[{}]. ", "{}.) ", "Ref. {}. ", "［{}］ ", "[R{}]: ", "{{{}}} ", "#{} ", _CIRCLED,
])
def test_an_entry_may_open_with_a_digit_or_an_emphasis_mark(tmp_path, suffix, label):
    rows = [(label[n - 1] + " " if label == _CIRCLED else label.format(n)) + row
            for n, row in enumerate(_ODD_OPENINGS, 1)]
    refs = _paper(tmp_path, suffix, rows)
    assert [r["ref_number"] for r in refs] == [1, 2, 3, 4, 5, 6]
    assert [r["raw_entry"] for r in refs] == _ODD_OPENINGS


@pytest.mark.parametrize("wrapped", ["[12]. 2019;4:1-9.", "[1]: 45-50.", "[3]: 45-50."])
def test_a_wrapped_line_with_a_digit_is_not_a_label(wrapped):
    rows = [f"[{n}]: " + re.sub(r"^\d+\s+", "", row) for n, row in enumerate(_LOOSE_ROWS, 1)]
    rows.insert(2, wrapped)  # inside entry 2
    assert with_plain_written_labels("\n".join(rows)).split("\n")[2] == wrapped


@pytest.mark.parametrize("text", [
    # Not the next number, not the same kind of label, not at the top of the list.
    "#1 priority is sleep.\n#3 is memory.",
    "{1} is a set.\n#2 is a tag.",
    "① Wash it.\n[R2] Dry it.",
    "Smith J. Sleep. Lancet. 2019.\n{1} x\n{2} y",
    "#1stday of the trial.\n#2ndday of it.",
    "# 1 Methods\n# 2 Results",
    "{1, 2} are the sets.\n{2, 3} too.",
    "[1]: 2019;4:1-9.\n[1]: 2020;5:1-9.",
    # Formulas, years and page numbers.
    "{1} + x = y\n{2} - x = z",
    "2019.) Sleep.\n2020.) Memory.",
    "Ref. 45. Sleep.\nRef. 46. Memory.",
    "#1:1 ratio\n#2:1 ratio",
])
def test_anything_else_is_not_a_written_label(text):
    assert with_plain_written_labels(text) == text
