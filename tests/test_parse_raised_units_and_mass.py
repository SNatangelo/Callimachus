#!/usr/bin/env python3
# tests/test_parse_raised_units_and_mass.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Raised numbers in a manuscript: a note after a quantity, a mass number, a formula.

Review of 2026-12-27 (N2-01..04, R1-04, R1-06).  "600 mg" + raised 3 lost its citation
without a word, "¹⁸F-FDG" cited entry 18, "kg/m" + "2,24" lost citation 24, and a formula
earlier in the sentence took the citation at its end.

These readings are fallbacks: they apply only where the document cites by raised
numbers and no link ties those numbers to the reference list.
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import parse_manuscript, raised_style
from tests.test_parse_docx_superscript_runs import _docx, _run

_TITLE = "Imaging with ^{68}Ga-PSMA after 600 mg^{3} and 30 kg/m^{2,24}"


def _paragraph(text: str) -> str:
    """"^{18}" is a raised run."""
    parts = re.split(r"\^\{([^}]*)\}", text)
    return "".join(_run(part, sup=bool(i % 2)) for i, part in enumerate(parts) if part)


def _parse(tmp_path: Path, *sentences: str, entries: int = 30):
    references = [f"{i}. Rossi A. {_TITLE if i == 1 else f'Finding number {i}'}. J Clin Oncol. "
                  f"{1990 + i % 30};{i}(1):1-9." for i in range(1, entries + 1)]
    paragraphs = ["Introduction", *sentences, "References", *references]
    path = _docx(tmp_path, [_paragraph(p) for p in paragraphs])
    result, _debug = parse_manuscript.parse(str(path), 1, "auto")
    return result


def _cited(result) -> list[list[int]]:
    return [claim["marker_numbers"] for claim in result["claims"]]


# Two ordinary raised citations: the document shows its style.
_RAISED = "Care is standard.^{1} It was repeated.^{2}"


@pytest.mark.parametrize("sentence, numbers", [
    ("The loading dose was 600 mg^{3} daily.", [3]),
    ("Infusion lasted 30 s^{3}.", [3]),
    ("Mean weight was 70 kg^{3} at baseline.", [3]),
    ("BMI was above 30 kg/m^{2,24} in half of the cohort.", [24]),
    ("The model fit was good (R^{2} = 0.91) in the validation set^{4}.", [4]),
    ("Clearance was 90 mL min^{-1} in the control arm^{12}.", [12]),
])
def test_the_citation_is_read(tmp_path, sentence, numbers):
    assert _cited(_parse(tmp_path, _RAISED, sentence)) == [[1], [2], numbers]


@pytest.mark.parametrize("first, cited", [
    ("Care is standard [1]. It was repeated [2].", [[1], [2], [4, 5]]),
    (_RAISED, [[1], [2]]),
])
def test_a_bracket_list_after_an_interval_cites_only_outside_the_raised_style(tmp_path, first, cited):
    assert _cited(_parse(tmp_path, first, "Earlier work gave 1.2 to 1.9 95% CI [4, 5].")) == cited


@pytest.mark.parametrize("sentence", [
    "The area was 25 mm^{2} at baseline.",
    "Symptoms resolved within 24 h^{2} in most patients.",
    "Each patient received 500 mL^{2} of saline.",
    "BMI was above 30 kg/m^{2}.",
    "Acceleration was 9.8 m/s^{2}.",
    "The product was above 55 mg^{2}/dL^{2} overall.",
    "Spectral power was 850 ms^{2} in controls.",
    "The variance was 4 kg^{2} in the control group.",
    "The state is y = head^{1} + bias in the model.",
    "The energy is E = total mass^{2} here.",
    "Patients underwent ^{18}F-FDG PET that day.",
    "Uptake of ^{68}Ga-DOTATATE and (^{131}I) was recorded.",
    "The median survival was long (95% CI [11, 18]).",
    "Survival was long, 95% CI [11, 18].",
    "The reduction was significant with a 95% CI [2, 9].",
    "The hazard ratio had a wide 95% CI [3, 21].",
    "The mean squared error was 0.25 s^{2} in the test set.",
    "Residual error was small, with \u03c3\u00b2 = 16 mg^{2}.",
    "The squared deviation was 9 kg^{2}.",
    "The sum of squares was 36 h^{2} for the sleep data.",
    "The power spectral density was 0.04 g^{2} per Hz at the seat.",
    "BMI = weight divided by height^{2}.",
    "The area is A = \u03c0 times the radius^{2}.",
    "The force is F = k times the distance^{2} between charges.",
])
def test_a_power_a_mass_number_or_a_statistic_stays_one(tmp_path, sentence):
    assert _cited(_parse(tmp_path, _RAISED, sentence, entries=140)) == [[1], [2]]


def test_a_note_glued_to_a_word_is_still_a_note(tmp_path):
    result = _parse(tmp_path, "Outcomes were reported.^{13}Further work is needed.",
                    "This was known.^{12}In patients with disease it holds.")
    assert _cited(result) == [[13], [12]]


def test_reference_entries_keep_their_characters(tmp_path):
    title = _parse(tmp_path, "Survival improved^{1}.")["references"][0]["title"]
    assert title == "Imaging with ⟦SUP:68⟧Ga-PSMA after 600 mg³ and 30 kg/m⟦SUP:2,24⟧"


@pytest.mark.parametrize("first", [_RAISED, "Care is standard [1]. It was repeated [2]."])
def test_metres_are_never_a_notice(tmp_path, first):
    result = _parse(tmp_path, first, "The margin was 2 m^{3}.", "The tank held 85 m^{2} and was old.",
                    "It took 4 ms^{2}.")

    assert not result["_debug"]["extract"].get("possible_citations")
    assert _cited(result) == [[1], [2]]


def test_a_bracket_document_keeps_its_powers(tmp_path):
    result = _parse(tmp_path, "Response was durable [2]. Toxicity was low [3].",
                    "Stay was 24 h^{2} [6].", entries=8)
    assert _cited(result) == [[2], [3], [6]]


def test_affiliation_lines_under_the_byline_are_not_claims():
    from core.parse.citation_schemes import numeric

    sentences = [
        "John Smith⟦SUP:1⟧, Mary Jones⟦SUP:2⟧ and Peter Brown⟦SUP:1,3⟧",
        "⟦SUP:1⟧Department of Oncology, University of Milan, Milan, Italy. ⟦SUP:2⟧",
        "Institute of Cancer Research, London, UK. ⟦SUP:3⟧",
        "Hospital Clinic, Barcelona, Spain.",
        "Lung cancer is the leading cause of cancer death in Europe⟦SUP:1⟧ and elsewhere⟦SUP:2⟧.",
    ]
    references = [{"id": f"r{n}", "ref_number": n} for n in (1, 2, 3)]
    claims = numeric.build(sentences, references, 1, "m")[0]
    assert [claim["marker_numbers"] for claim in claims if "Europe" in claim["sentence"]]
    assert all("Europe" in claim["sentence"] for claim in claims)



@pytest.mark.parametrize("before", [
    (_RAISED,),
    (_RAISED + " It was confirmed.^{26}",),
    ("Anna Rossi^{1}, Bruno Neri^{2}", "^{1} Department of Statistics, University of Milan, Italy",
     _RAISED),
])
@pytest.mark.parametrize("value", ["2 g", "24 h", "500 mL", "0.25 s", "4 mg", "70 kg"])
def test_a_raised_two_after_a_unit_stays_a_power_whatever_was_cited(tmp_path, before, value):
    result = _parse(tmp_path, *before, f"The result was {value}^{{2}} in the test set.")

    assert not any(f"{value}[2]" in claim["sentence"] for claim in result["claims"])


@pytest.mark.parametrize("fmt", ["md", "html"])
def test_markup_superscripts_after_units_read_as_in_word(tmp_path, fmt):
    body = ["Care is standard.<sup>1</sup>", "It was repeated.<sup>2</sup>",
            "The loading dose was 600 mg<sup>3</sup> daily.",
            "BMI was above 30 kg/m<sup>2,24</sup> in half of the cohort.",
            "The wound was 12 cm<sup>2</sup> wide."]
    body += ["The trial enrolled adults across several centres and followed them for a year."] * 12
    entries = [f"Rossi A. Finding number {i}. J Clin Oncol. {1990 + i};{i}(1):1-9." for i in range(1, 25)]
    if fmt == "md":
        text = "## Introduction\n\n" + "\n\n".join(body) + "\n\n## References\n\n" + "\n".join(
            f"{i}. {e}" for i, e in enumerate(entries, 1)) + "\n"
    else:
        text = ("<html><head><meta charset='utf-8'></head><body><article><h2>Introduction</h2>"
                + "".join(f"<p>{x}</p>" for x in body) + "<h2>References</h2><ol>"
                + "".join(f"<li>{e}</li>" for e in entries) + "</ol></article></body></html>")
    path = tmp_path / f"m.{fmt}"
    path.write_text(text, encoding="utf-8")
    result, _debug = parse_manuscript.parse(str(path), 1, "auto")
    assert _cited(result) == [[1], [2], [3], [24]]


def test_pdf_reads_the_text_after_a_raised_number(monkeypatch):
    from core.parse.extractors import pdf_superscript

    monkeypatch.setattr(pdf_superscript, "_oracle_confirms_superscript", lambda oracle, line, start, norm: "⟦" not in line[:start])

    def reads(line: str, group: str, linked=()) -> bool:
        return pdf_superscript._glyphs_raise_a_citation(
            object(), line, line.rindex(group), group, linked)

    assert not reads("The dose was 600 mg3 daily.", "3")
    assert reads("The dose was 600 mg3 daily.", "3", ("dosewas600mg3"[-12:],))
    token = raised_style.STATE.set("new")
    try:
        _reads_the_text_after(reads, pdf_superscript)
    finally:
        raised_style.STATE.reset(token)


def _reads_the_text_after(reads, pdf_superscript):
    assert reads("The dose was 600 mg3 daily.", "3")
    assert not reads("The product was 55 mg3/dL overall.", "3")
    assert not reads("The wound was 12 cm2 wide.", "2")
    assert not reads("The dose was 2 g2 twice daily.", "2")
    assert "kg/m²⟦SUP:24⟧" in pdf_superscript._convert_pdf_superscripts(
        "BMI was above 30 kg/m2,24 in half of them.", oracle=object())


def test_lines_of_the_body_are_not_taken_for_affiliations():
    from core.parse.citation_schemes import numeric

    sentences = [
        "Anna Rossi⟦SUP:1⟧, Bruno Neri⟦SUP:2⟧, Carla Verdi⟦SUP:1⟧*",
        "⟦SUP:1⟧Department of Oncology, University of Milan, Milan, Italy. ⟦SUP:2⟧",
        "Institute of Cancer Research, London, UK.",
        "Chronic Obstructive Pulmonary Disease (COPD) and Type 2 Diabetes Mellitus often coexist.⟦SUP:1⟧",
        "Smoking kills.⟦SUP:1⟧",
    ]
    references = [{"id": f"r{n}", "ref_number": n} for n in (1, 2)]
    claims = numeric.build(sentences, references, 1, "m")[0]
    assert [c["sentence"].split()[0] for c in claims] == ["Chronic", "Smoking"]


def test_a_note_lost_with_a_power_is_told(tmp_path):
    result = _parse(tmp_path, _RAISED, "Irradiance was 100 W/m^{2,24} at noon.")
    assert any("W/m" in place for place in result["_debug"]["extract"]["possible_citations"])


def test_an_author_year_paper_keeps_its_squares_and_cubes(tmp_path):
    result = _parse(tmp_path, "Care is standard for these patients (Davis, 2004).^{1}",
                    "It rose to 4 s^{2} overall (Davis, 2004).",
                    "The same held after 24 h^{3} of rest.")

    assert [n for numbers in _cited(result) for n in numbers] == []
    assert any("4 s² overall" in claim["sentence"] for claim in result["claims"])


_SAME = ["The loading dose was 600 mg³ daily.", "The area was 30 kg/m²,⁴ in adults.",
         "Irradiance was 100 W/m²,²⁴ at noon."]
_NOTES = ["Care is standard.<sup>1</sup>", "It was repeated.<sup>2</sup>"]
_AUTHOR_YEAR = ["Care is standard (Davis, 2004).", "It was repeated (Rossi, 2001).",
                "One trial disagreed (Neri, 2010)."]
_BRACKETS = ["Care is standard [1].", "It was repeated [2]."]


def _markdown(tmp_path: Path, body: list[str]):
    entries = [f"{i}. Rossi A. Finding number {i}. J Clin Oncol. {1990 + i};{i}(1):1-9."
               for i in range(1, 31)]
    path = tmp_path / "m.md"
    path.write_text("## Introduction\n\n" + "\n\n".join(body) + "\n\n## References\n\n"
                    + "\n".join(entries) + "\n", encoding="utf-8")
    return parse_manuscript.parse(str(path), 1, "auto")[0]


@pytest.mark.parametrize("cites, new", [
    (_NOTES, True),
    (_NOTES + ["One trial disagreed [5]."], True),
    (_NOTES[:1], False),
    (_BRACKETS, False),
    (_BRACKETS + ["One trial disagreed.<sup>5</sup>"], False),
    (["Care is standard (1).", "It was repeated (2)."], False),
    (["Care is standard (Davis, 2004).", "It was repeated (Rossi, 2001)."], False),
    (_NOTES * 3 + ["Rossi et al. (2001) found the same.<sup>7</sup>"] * 2, True),
    (_NOTES * 5 + _AUTHOR_YEAR, False),
    (_NOTES * 3 + _BRACKETS, False),
], ids=["raised", "raised-one-bracket", "one-raised", "brackets", "brackets-one-raised",
        "parentheses", "author-year", "raised-naming-two-authors", "author-year-many-footnotes",
        "two-brackets-many-footnotes"])
def test_the_same_sentences_are_read_by_the_style_of_the_paper(tmp_path, monkeypatch, cites, new):
    monkeypatch.setenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", "1")
    result = _markdown(tmp_path, cites + _SAME)
    read = [c["marker_numbers"] for c in result["claims"]
            if re.search(r"mg|kg/m|W/m", c["sentence"])]

    assert read == ([[3], [4]] if new else [])
    assert bool(result["_debug"]["extract"].get("possible_citations")) is new


def test_a_title_block_glued_to_the_body_is_read_as_printed(tmp_path):
    filler = "<p>The trial enrolled adults across several centres and followed them for a year.</p>" * 12
    body = ["<h1>Rivers and lakes in a small trial</h1>",
            "<p>Anna Rossi<sup>1</sup>, Bruno Neri<sup>2</sup></p>",
            "<p><sup>1</sup>Department of Medicine, University of Milan, Milan, Italy</p>",
            "<p><sup>2</sup>Institute of Lung Research, Rome, Italy</p>",
            "<p>Patients received 600 mg<sup>2</sup> then 30 mg<sup>3</sup> in our earlier report."
            " Rivers shape the land.<sup>1</sup> Lakes are deep.<sup>2</sup></p>"]
    path = tmp_path / "m.html"
    path.write_text("<html><body><article>" + "".join(body) + filler + "<h2>References</h2><ol>" + "".join(
        f"<li>Rossi A. Finding number {i}. J Clin Oncol. {1990 + i};{i}(1):1-9.</li>"
        for i in range(1, 6)) + "</ol></article></body></html>", encoding="utf-8")
    result = parse_manuscript.parse(str(path), 1, "auto")[0]

    assert not any(3 in c["marker_numbers"] for c in result["claims"])


def _linked_word(tmp_path, linked):
    from tests.test_parse_linked_raised_numbers import _field

    def note(number, link):
        return _field(number) if link else _run(str(number), sup=True)

    body = [_run(f"Care is standard for the {word} group") + note(n, n <= linked) + _run(".")
            for n, word in enumerate(("adult", "young", "older", "frail"), 1)]
    body += [_run("The dose was 600 mg") + note(5, True) + _run(" daily."),
             _run("Each sample held 5 mL") + note(3, False) + _run(" of buffer.")]
    entries = [_run(f"{i}. Rossi A. Finding number {i}. J Clin Oncol. {1990 + i};{i}(1):1-9.")
               for i in range(1, 9)]
    return _docx(tmp_path, [_run("Introduction"), *body, _run("References"), *entries])


def _linked_html(tmp_path, linked):
    def note(number, link):
        return f'<sup><a href="#ref-{number}">{number}</a></sup>' if link else f"<sup>{number}</sup>"

    body = "".join(f"<p>Care is standard for the {word} group{note(n, n <= linked)}.</p>"
                   for n, word in enumerate(("adult", "young", "older", "frail"), 1))
    body += (f"<p>The dose was 600 mg{note(5, True)} daily.</p>"
             f"<p>Each sample held 5 mL{note(3, False)} of buffer.</p>")
    body += "<p>The trial enrolled adults across several centres and followed them for a year.</p>" * 12
    refs = "".join(f'<li id="ref-{i}">Rossi A. Finding number {i}. J Clin Oncol. {1990 + i};{i}(1):1-9.</li>'
                   for i in range(1, 9))
    path = tmp_path / "m.html"
    path.write_text(f"<html><body><article><h2>Introduction</h2>{body}<h2>References</h2><ol>{refs}"
                    "</ol></article></body></html>", encoding="utf-8")
    return path


def _linked_pdf(tmp_path, linked):
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    page = document.new_page()
    boxes, y = [], 60

    def line(text, number=None, link=False, after=""):
        nonlocal y
        page.insert_text((40, y), text, fontsize=10)
        x = 40 + pymupdf.get_text_length(text, fontsize=10)
        if number:
            page.insert_text((x, y - 4), str(number), fontsize=6)
            right = x + pymupdf.get_text_length(str(number), fontsize=6)
            if link:
                boxes.append((x, y - 10, right, y - 2, number))
            x = right
        page.insert_text((x, y), after, fontsize=10)
        y += 24

    line("Review of the matter in adults.")
    for number, word in enumerate(("adult", "young", "older", "frail"), 1):
        line(f"Care is standard for the {word} group", number, number <= linked, ".")
    line("The dose was 600 mg", 5, True, " daily.")
    line("Each sample held 5 mL", 3, False, " of buffer.")
    line("References")
    first = y
    for i in range(1, 9):
        line(f"{i}. Rossi A. Finding number {i}. J Clin Oncol. {1990 + i};{i}(1):1-9.")
    height = page.rect.height
    document.xref_set_key(document.pdf_catalog(), "Dests", "<<" + " ".join(
        f"/cite.r{i} [{page.xref} 0 R /XYZ 40 {height - (first + 24 * (i - 1)) + 10} 0]"
        for i in range(1, 9)) + ">>")
    annotations = []
    for left, top, right, bottom, number in boxes:
        xref = document.get_new_xref()
        document.update_object(xref, (
            f"<</Type/Annot/Subtype/Link/Rect[{left} {height - bottom} {right} {height - top}]"
            f"/Border[0 0 0]/A<</S/GoTo/D(cite.r{number})>>>>"))
        annotations.append(f"{xref} 0 R")
    document.xref_set_key(page.xref, "Annots", f"[{' '.join(annotations)}]")
    path = tmp_path / "m.pdf"
    document.save(path)
    return path


@pytest.mark.parametrize("build", [_linked_word, _linked_html, _linked_pdf], ids=["word", "html", "pdf"])
@pytest.mark.parametrize("linked", [4, 2], ids=["all-linked", "mostly-linked"])
def test_where_raised_numbers_are_linked_the_links_decide(tmp_path, build, linked):
    result = parse_manuscript.parse(str(build(tmp_path, linked)), 1, "auto")[0]

    assert _cited(result) == [[1], [2], [3], [4], [5]]


@pytest.mark.parametrize("build", [_linked_word, _linked_html, _linked_pdf], ids=["word", "html", "pdf"])
def test_where_few_raised_numbers_are_linked_the_fallback_applies(tmp_path, build):
    result = parse_manuscript.parse(str(build(tmp_path, 0)), 1, "auto")[0]

    assert _cited(result) == [[1], [2], [3], [4], [5], [3]]



_NAMED = ["Lakes are deep (Neri & Conti, 2002).<sup>1</sup>",
          "Floods are rare (Verdi & Gallo, 2003).<sup>2</sup>",
          "Droughts are common (Bianchi & Costa, 2004).<sup>3</sup>"]
_MORE_NOTES = ["It was confirmed.<sup>4</sup>", "It was doubted.<sup>5</sup>", "It was settled.<sup>6</sup>"]


@pytest.mark.parametrize("cites, new", [
    (_NAMED, False),
    (_NAMED + ["Storms were few (Ferrari & Moretti, 2006)."], False),
    (_NAMED + _MORE_NOTES + ["Smith (2019) found the same in the north."], False),
    (_MORE_NOTES + ["Smith (2019) found the same in the north."], True),
], ids=["a-name-in-each", "names-more-often", "names-and-more-notes", "one-name"])
def test_a_paper_that_cites_by_author_and_year_keeps_the_base_reading(tmp_path, cites, new):
    result = _markdown(tmp_path, cites + ["Patients received 600 mg³ daily."])

    assert any("mg" in c["sentence"] for c in result["claims"]) is new


@pytest.mark.parametrize("cites", [_NOTES, _BRACKETS], ids=["raised", "brackets"])
@pytest.mark.parametrize("element", ["⁷In", "<sup>7</sup>In", "^7^In"])
def test_what_was_an_isotope_never_becomes_a_citation(tmp_path, monkeypatch, cites, element):
    monkeypatch.setenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", "1")
    result = _markdown(tmp_path, cites + [f"The tracer was given twice. {element} was not measured here [9]."])

    assert not any(7 in c["marker_numbers"] for c in result["claims"])


@pytest.mark.parametrize("cites", [_BRACKETS, ["Care is standard (Davis, 2004)."]],
                         ids=["brackets", "author-year"])
def test_other_styles_are_cut_into_sentences_as_before(tmp_path, monkeypatch, cites):
    monkeypatch.setenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", "1")
    result = _markdown(tmp_path, cites + ["(Table 2 shows the details.) Toxicity was low [3]."])

    assert any(c["sentence"].startswith("(Table 2") for c in result["claims"])


@pytest.mark.parametrize("interval, readings", [(False, 1), (True, 2)], ids=["plain", "interval"])
def test_a_linked_paper_is_read_again_only_over_an_interval(tmp_path, monkeypatch, interval, readings):
    calls = []
    extract = parse_manuscript.extract_text
    monkeypatch.setattr(parse_manuscript, "extract_text",
                        lambda *a, **k: calls.append(1) or extract(*a, **k))
    path = _linked_html(tmp_path, 4)
    if interval:
        path.write_text(path.read_text(encoding="utf-8").replace(
            "<h2>References</h2>", "<p>Earlier work gave 1.2 to 1.9 95% CI [6, 7].</p><h2>References</h2>"),
            encoding="utf-8")
    result = parse_manuscript.parse(str(path), 1, "auto")[0]

    assert result["_debug"]["raised_reading"] == "linked"
    assert len(calls) == readings
    assert not any(6 in c["marker_numbers"] for c in result["claims"])


@pytest.mark.parametrize("cites", [_BRACKETS, _NOTES[:1]], ids=["brackets", "one-raised"])
def test_the_record_names_no_style_where_there_is_none(tmp_path, monkeypatch, cites):
    monkeypatch.setenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", "1")
    assert "raised_reading" not in _markdown(tmp_path, cites)["_debug"]
