# tests/test_reference_list_notices.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A numbered reference list that was not read, or not matched, is told to the reader.

The references, the links and the refusals stay as they were: only the notices are new."""

import json
import re
import textwrap
import time
import zipfile
from xml.sax.saxutils import escape

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.infra.db.parse.manuscript_extraction import read_manuscript_extraction
from core.parse import parse_manuscript
from core.parse import reference_list_notices as notices
from core.parse.biblio.two_lists import TwoNumberedLists
from tests.test_parse_docx_superscript_runs import _docx, _run

A = "1. Alfaro JM, Benson K. Screening for hypertension in rural adults. Lancet. 2015;385(2):101-110."
B = "2. Bertoli R, Conti M. Outcomes of early hip surgery in older people. BMJ. 2016;352(1):20-29."
X = "1. Xander L, Ortiz F. Imputation of missing blood pressure readings. Stat Med. 2011;30(4):377-399."
Y = ("2. Yardley P, Quinn S. Sensitivity analysis for unmeasured confounding. Epidemiology. "
     "2012;23(2):150-160.")
S1 = "Screening found many untreated adults [1]."
S2 = "Missing readings were imputed five times [1]."
OTHERS = [
    f"{n}. Author{chr(96 + n)} K, Second L. A study of outcome number {n} in adults. "
    f"J Clin Res. 20{n:02d};{40 + n}(2):{n}10-{n}19." for n in range(1, 9)]

CASES = {
    "appendix list": [S1, "References", A, B, "Appendix A", S2, "References for Appendix A", X, Y],
    "appendix list, name first": [S1, "References", A, B, "Appendix A", S2, "Appendix A references", X, Y],
    "appendix list, in brackets": [S1, "References", A, B, "Appendix A", S2, "References (Appendix A)", X, Y],
    "chapter lists": ["Chapter 1", S1, "Chapter 1 references", A, B, "Chapter 2", S2, "References", X, Y],
    "main list": [S1, "References", A, B, "Appendix A", S2, "References for Appendix A", X, "Appendix B",
                  S2, "References for Appendix B", X, Y],
    "no heading": [S1, "References for Chapter 1", A, B, "Appendix A", S2, "References for Appendix A", X, Y],
    "text in list": ["Chapter 1", S1, "References for Chapter 1", A, B, "Results", S2,
                     "References for Chapter 2", X, Y],
}
FILLER = "The survey went on for three years in the same towns and with the same teams. " * 12
WITHOUT = "a further reference list was not read"


def _pdf(tmp_path, paragraphs):
    fitz = pytest.importorskip("fitz")
    document, y = fitz.open(), 800
    for paragraph in paragraphs:
        for line in textwrap.wrap(paragraph, 88):
            if y > 760:
                page, y = document.new_page(), 60
            page.insert_text((60, y), line, fontsize=10)
            y += 14
        y += 8
    document.save(tmp_path / "doc.pdf")
    return tmp_path / "doc.pdf"


def _write(tmp_path, paragraphs, kind="txt"):
    if kind == "docx":
        return _docx(tmp_path, [_run(escape(p)) for p in paragraphs])
    if kind == "pdf":
        return _pdf(tmp_path, paragraphs)
    path = tmp_path / f"doc.{'txt' if kind in ('tight', 'broken') else kind}"
    if kind == "html":
        body = "\n".join(f"<p>{escape(p)}</p>" for p in [FILLER, *paragraphs])
        path.write_text(f"<html><body><article>{body}</article></body></html>", encoding="utf-8")
        return path
    if kind == "tight":  # one paragraph per line, no empty line between them
        path.write_text("\n".join(paragraphs) + "\n", encoding="utf-8")
        return path
    if kind == "broken":  # lines of 72 characters
        paragraphs = [textwrap.fill(p, 72) for p in paragraphs]
    if kind == "tex":  # lists typed by hand; "#" before a heading
        lines = [rf"\section*{{{p[1:]}}}" if p[0] == "#" else p for p in paragraphs]
        paragraphs = [r"\documentclass{article}\begin{document}", *lines, r"\end{document}"]
    path.write_text("\n\n".join(paragraphs) + "\n", encoding="utf-8")
    return path


def _parse(tmp_path, paragraphs, kind="txt"):
    return parse_manuscript.parse(str(_write(tmp_path, paragraphs, kind)), 1)


def _notices(result):
    return result["_debug"]["extract"].get(notices.KEY, [])


def _links(result):
    entries = {r["id"]: re.sub(r"^\s*\d+\.\s*", "", r["raw_entry"])[:6] for r in result["references"]}
    return [entries[c["ref_id"]] for c in result["citations"]]


@pytest.mark.parametrize("kind", ["txt", "docx", "md"])
@pytest.mark.parametrize("case, heading, opening, after, links", [
    ("appendix list", "References for Appendix A", "Xander L, Ortiz F.", S2, ["Alfaro", "Alfaro"]),
    ("appendix list, name first", "Appendix A references", "Xander L, Ortiz F.", S2, ["Alfaro", "Alfaro"]),
    ("appendix list, in brackets", "References (Appendix A)", "Xander L, Ortiz F.", S2, ["Alfaro", "Alfaro"]),
    ("chapter lists", "Chapter 1 references", "Alfaro JM, Benson K.", S1, ["Xander", "Xander"]),
    ("main list", "References", "Alfaro JM, Benson K.", S1, ["Xander", "Xander"]),
])
def test_a_list_left_in_the_body_is_named(tmp_path, kind, case, heading, opening, after, links):
    result, debug = _parse(tmp_path, CASES[case], kind)
    found = [n for n in _notices(result) if n["kind"] == "not_read"]
    assert [(n["heading"], n["after"]) for n in found] == [(heading, after)]
    assert found[0]["opening"].startswith(opening)
    assert _links(result) == links  # as before: told, not repaired
    assert WITHOUT in debug and opening in debug


@pytest.mark.parametrize("kind", ["txt", "docx", "md"])
def test_citations_without_a_matching_heading_are_counted(tmp_path, kind):
    result, debug = _parse(tmp_path, CASES["no heading"], kind)
    assert _notices(result) == [
        {"kind": "not_linked", "count": 1, "lists": "Chapter 1, Appendix A"}]
    assert len(result["_debug"]["orphans"]) == 1 and _links(result) == ["Xander"]
    assert ("1 citation(s) in the text could not be linked to any of the lists that were read "
            "(Chapter 1, Appendix A)") in debug


@pytest.mark.parametrize("kind", ["txt", "docx", "md"])
def test_every_citation_without_an_entry_is_counted(tmp_path, kind):
    # The main list was not read, and no list that was read has a 3 or a 4.
    case = [S1, "Surgery was early [2]. Falls were rare in both groups [3,4].", "References", *OTHERS[:4],
            *CASES["main list"][4:]]
    result, _debug = _parse(tmp_path, case, kind)
    linked = [n for n in _notices(result) if n["kind"] == "not_linked"]
    assert linked == [{"kind": "not_linked", "count": 4, "lists": "Appendix A, Appendix B"}]
    assert len(result["_debug"]["orphans"]) == 4


def test_a_heading_joined_with_the_text_is_not_said_to_be_missing(tmp_path):
    # Without empty lines Word gives the title, "Chapter 1" and the text as one sentence.
    case = ["A Thesis on Adults", "Chapter 1", S1, "References for Chapter 1", A, B,
            "Chapter 2", S2, "References for Chapter 2", X, Y]
    result, debug = _parse(tmp_path, case, "docx")
    assert _notices(result) == [
        {"kind": "not_linked", "count": 1, "lists": "Chapter 1, Chapter 2"}]
    assert "could not be linked" in debug and "no heading" not in debug.lower()
    apart = [line for p in case for line in (p, "")]  # what the refusal asks to check
    result, _debug = _parse(tmp_path, apart, "docx")
    assert _notices(result) == [] and _links(result) == ["Alfaro", "Xander"]


@pytest.mark.parametrize("kind", ["txt", "docx"])
def test_the_list_of_the_whole_document_is_named_with_the_others(tmp_path, kind):
    case = ["Falls were rare in both groups [1].", "Chapter 1", S1, "References for Chapter 1", A, B,
            "Appendix A", S2, "The analysis was repeated without them [2].", "References for Appendix A", X, Y,
            "Conclusion", "Bibliography:", OTHERS[0]]
    result, _debug = _parse(tmp_path, case, kind)
    assert len(result["references"]) == 5
    assert _notices(result) == [
        {"kind": "not_linked", "count": 1, "lists": "Chapter 1, Appendix A, Bibliography"}]


@pytest.mark.parametrize("kind", ["txt", "docx"])
def test_text_read_as_part_of_the_last_entry_is_told(tmp_path, kind):
    result, _debug = _parse(tmp_path, CASES["text in list"], kind)
    assert _notices(result) == [
        {"kind": "text_in_list", "list": "Chapter 1", "opening": S2}]
    assert len(result["claims"]) == 1


def test_no_number_is_given_for_the_citations_inside_a_list(tmp_path):
    # Right after an entry a short sentence can be the entry's own words: not told apart.
    case = list(CASES["text in list"])
    case[6:7] = ["Falls were rare [1].", "Missing readings were imputed five times [2]."]
    result, debug = _parse(tmp_path, case)
    assert [n["kind"] for n in _notices(result)] == ["text_in_list"]
    assert "text with citations was read as part of the last entry" in debug


def test_a_number_that_no_list_has_is_an_ordinary_orphan(tmp_path):
    case = list(CASES["no heading"])
    case[0] = "Screening found many untreated adults [7]."
    assert _notices(_parse(tmp_path, case)[0]) == []


def _numbered_docx(tmp_path, paragraphs):
    """A Word document whose list numbers are printed by Word: (list id, text) or text."""
    path = _docx(tmp_path, [
        p if isinstance(p, str) and p.startswith("<") else _run(escape(p)) if isinstance(p, str)
        else f'<w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="{p[0]}"/></w:numPr></w:pPr>'
             + _run(escape(p[1])) for p in paragraphs])
    ids = sorted({p[0] for p in paragraphs if isinstance(p, tuple)})
    level = ('<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
             '<w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>')
    nums = "".join(f'<w:num w:numId="{i}"><w:abstractNumId w:val="0"/></w:num>' for i in ids)
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(
            "word/numbering.xml",
            '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"{level}{nums}</w:numbering>")
    return path


def test_numbers_printed_by_word_are_seen(tmp_path):
    heading = "Chapter 1 references"
    path = _numbered_docx(tmp_path, [
        "Chapter 1", S1, heading, (1, A[3:]), (1, B[3:]), "Chapter 2", S2, "References",
        (2, X[3:]), (2, Y[3:])])
    result, _debug = parse_manuscript.parse(str(path), 1)
    (found,) = _notices(result)
    assert (found["kind"], found["heading"]) == ("not_read", heading)
    assert found["opening"].startswith("Alfaro JM")
    assert "word_list_numbers" not in result["_debug"]["extract"]


MAIN = [S1, "Surgery was early [2].", "References", A, B]
BEFORE = {
    "methods steps": ["Methods", "1. We searched PubMed (2010-2019), volumes 12(3) to 14(2).",
                      "2. We screened the titles in 2020; 150:160 were kept.", "3. We extracted the data."],
    "questionnaire": ["Questionnaire", "1. In which year were you born (1950-2005)?",
                      "2. How many references do you read each month?", "3. Which sources do you use?"],
    "table rows": ["Table 1. Studies and references", "1. Alfaro 2015 385(2) 101-110 [1] 240 adults",
                   "2. Bertoli 2016 352(1) 20-29 [2] 310 adults"],
    "author affiliations": ["1. Department of Medicine, University of Turin, Turin, Italy.",
                            "2. School of Public Health, University Press Road 12, Milan, Italy."],
}
AFTER = {
    "footnotes": ["Notes", "1. See also Xander L. Stat Med. 2011;30(4):377-399.",
                  "2. The register opened in 2012; see its site https://example.org/register."],
    "excluded studies": ["Appendix", "References to excluded studies", X, Y],
    "appendix steps": ["Appendix A", "1. Open the register (version 2012; 23:150).",
                       "2. Choose the year 2015 and vol 3."],
    "table column": ["Appendix A", "References", "1. Alfaro 2015 [1] 240 adults, 12 centres",
                     "2. Bertoli 2016 [2] 310 adults, 9 centres"],
    "the word in a sentence": ["Appendix A", "The following references were screened by hand:", X, Y],
}


@pytest.mark.parametrize("kind", ["txt", "docx", "md"])
@pytest.mark.parametrize("name", [*BEFORE, *(f"after: {name}" for name in AFTER)])
def test_other_numbered_lists_are_not_called_unread(tmp_path, kind, name):
    case = MAIN + AFTER[name[7:]] if name.startswith("after: ") else BEFORE[name] + MAIN
    result, _debug = _parse(tmp_path, case, kind)
    assert _notices(result) == []
    assert _links(result)


@pytest.mark.parametrize("kind", ["txt", "docx"])
def test_the_same_list_in_another_language_is_not_called_unread(tmp_path, kind):
    # Under two plain headings Parse already asks (two_lists.py); these are told apart by a word.
    translated = [
        "Bibliografia (italiano)",
        "1. Alfaro JM, Benson K. Lo screening dell'ipertensione negli adulti. Lancet. 2015;385(2):101-110.",
        "2. Bertoli R, Conti M. Esiti della chirurgia precoce dell'anca. BMJ. 2016;352(1):20-29."]
    for case in ([S1, "Surgery was early [2].", *translated, "References", A, B],
                 [*MAIN, "Appendix A", *translated]):
        result, _debug = _parse(tmp_path, case, kind)
        assert _notices(result) == []


# Lines that look like a references heading, or numbered texts that look like references, in a
# document whose only list was read: nothing was lost, so nothing may be said.
STEPS = ["1. MEDLINE, 1966 to 2015; 12(3) records were screened.", "2. Embase, 1974 to 2015; 4(2) duplicates.",
         "3. In 2016, 5 (12%) adults were lost; 40 (30%) refused."]
NOTHING_LOST = {
    "data sources": ["Data sources", *STEPS],
    "searched": ["We searched the following sources:",
                 "1. MEDLINE via PubMed (https://pubmed.ncbi.nlm.nih.gov), from 1990 to 2020.",
                 "2. Embase (https://www.embase.com), from 1990 to 2020."],
    "review of the literature": [
        "Review of the literature", "1. Background: In 2015, hypertension affected 5 (12%) of adults, as reported.",
        "2. Methods: In 2016, we enrolled 40 (30%) adults, as planned."],
    "primary sources": ["Primary sources", "1. Regulation (EU) 2016/679, OJ L 119, 4.5.2016, pp. 1-88.",
                        "2. Directive 95/46/EC, OJ L 281, 23.11.1995, pp. 31-50."],
    "archives": ["Fonti", "1. Archivio di Stato di Milano, Fondo Sanità, 1850; 12(3), pp. 4-9.",
                 "2. Archivio Storico Civico, Fondo Ospedali, 1861; 4(1), pp. 2-7."],
    "interviews": ["Sources", "1. Interview with A. Rossi, Milan, 2015, pp. 3-4."],
    "archives de": ["Quellen", "1. Stadtarchiv München, Bestand Gesundheit, 1850, S. 4-9."],
    "archives fr": ["Sources", "1. Archives nationales, Fonds Santé, 1850, pp. 4-9.",
                    "2. Archives de Paris, Fonds Hôpitaux, 1861, pp. 2-7."],
    "archives es": ["Fuentes", "1. Archivo General de Indias, Fondo Sanidad, 1850, pp. 4-9."],
    "search it": ["Strategia di ricerca della letteratura", *STEPS],
    "search de": ["Suche in der Literatur", *STEPS],
    "search fr": ["Recherche de la littérature", *STEPS],
    "search es": ["Búsqueda de referencias", *STEPS],
    "literature de": ["Literatur", "1. Suche: Im Jahr 2015 wurden 12(3) Treffer geprüft.",
                      "2. Auswahl: 2016 wurden 40 (30%) ausgeschlossen.", "3. Bewertung: 2017 durch zwei Personen."],
    "guidelines": ["Guidelines", "1. European Society of Cardiology. Hypertension guideline. Eur Heart J. 2018;39(33):3021-104.",
                   "2. American Heart Association. Blood pressure guideline. Hypertension. 2017;71(6):13-115."],
    "guidelines it": ["Linee guida di riferimento", "1. Società Italiana di Cardiologia. Linea guida. 2018;39(33):21-104."],
    "laws": ["Legal references", "1. Data Protection Act 2018, c. 12, pp. 1-300.", "2. Health Act 2006, c. 28, pp. 1-90."],
    "laws it": ["Riferimenti normativi", "1. Decreto Legislativo 81, 2008; 101(108):1-300.",
                "2. Legge Regionale 23, 2015; 33(4):2-40."],
    "laws es": ["Referencias legales", "1. Ley Orgánica 3/2018, BOE 294, 2018, pp. 1-60."],
    "findings": ["Main findings and references", *STEPS],
    "findings under references": ["References", *STEPS],
    "findings under a named list": ["References for Appendix A", *STEPS],
    "methods under a named list": ["Riferimenti bibliografici dell'Appendice A", "1. Open the register (2012; 23:150).",
                                   "2. Choose the year 2015 and vol. 3.", "3. Save it."],
    "table notes": ["Table 2. Sources", "1. Data from 2015; 12(3) centres.", "2. Data from 2016; 4(2) centres."],
    "questionnaire": ["References", "1. In which year (1950-2005) were you born?", "2. Which journals do you read?",
                      "3. How many pages, 1-10 or 10-20, in 2015?"],
    "questionnaire fr": ["Références", "1. En quelle année (1950-2005) êtes-vous né ?", "2. Quelles revues lisez-vous ?"],
    "contents": ["Contents", "1. Introduction", "2. Methods", "References", "1. Introduction",
                 "In 2015 the WHO reported that 5 (12%) of adults were untreated.", "2. Methods", "We enrolled in 2016."],
    "quoted": ["The reviewer wrote that the following references were missing:", X, Y],
}


@pytest.mark.parametrize("kind", ["txt", "docx", "md"])
@pytest.mark.parametrize("name", NOTHING_LOST)
def test_nothing_is_told_when_nothing_was_lost(tmp_path, kind, name):
    block = NOTHING_LOST[name]
    if kind == "md":
        block = ["## " + block[0], *block[1:]]
    end = ["## References" if kind == "md" else "References", A, B]
    result, _debug = _parse(tmp_path, [S1, *block, "Discussion", "Surgery was early [2].", *end], kind)
    assert _notices(result) == []


@pytest.mark.parametrize("kind", ["txt", "docx", "md"])
@pytest.mark.parametrize("name, between", [
    ("References", []), ("References and notes", ["Discussion", "Surgery was early [2]."])])
def test_a_list_of_one_reference_does_not_vanish(tmp_path, kind, name, between):
    # The list that is read starts from 1 again, or goes on from 2 under a heading of its own.
    for cited, read in (("Surgery was early [2].", [A, B]), (S1, [B])):
        case = [cited, name, X, *between, "Supplementary References", *read]
        (found,) = _notices(_parse(tmp_path, case, kind)[0])
        assert (found["kind"], found["heading"], found["after"]) == ("not_read", name, cited)
        assert found["opening"].startswith("Xander L, Ortiz F.")
    # The sentence above the single reference cites 1: it would be linked to the longer list.
    with pytest.raises(TwoNumberedLists, match="Xander L, Ortiz F.*Alfaro JM, Benson K"):
        _parse(tmp_path, [S1, name, X, *between, "Supplementary References", A, B], kind)


@pytest.mark.parametrize("kind", ["txt", "docx", "md"])
@pytest.mark.parametrize("above, entry", [
    # Two names and a year, without the place of the work.
    (S1, "1. Xander L, Ortiz F. Readings taken at home in 2011."),
    # The same work as the first entry of the list that is read, in another style.
    (S1, "1. J.M. Alfaro, K. Benson, Screening for hypertension in rural adults, Lancet (2015)."),
    # Nothing is cited above the single reference.
    ("This is an open access article.", X),
])
def test_a_single_reference_does_not_stop_the_run_without_strong_evidence(tmp_path, kind, above, entry):
    case = [above, "References", entry, "Introduction", S1, S2, "References", A, B]
    result, _debug = _parse(tmp_path, case, kind)
    assert [r["raw_entry"][:6] for r in result["references"]] == ["Alfaro", "Bertol"]


ALL_KINDS = ["txt", "docx", "md", "html", "pdf", "tight", "broken"]
REPLY = ["Reply to the letter", "The reply answers the first point of the letter [1].",
         "The reply answers the second point of the letter [2].", "References", A, B]


@pytest.mark.parametrize("kind", ALL_KINDS)
@pytest.mark.parametrize("heading", ["References", "Reference", "Reference:"])
def test_a_letter_with_one_reference_stops_the_run_in_every_format(tmp_path, kind, heading):
    with pytest.raises(TwoNumberedLists, match="Xander L, Ortiz F.*Alfaro JM, Benson K"):
        _parse(tmp_path, ["Letter to the editor", S1, heading, X, *REPLY], kind)


@pytest.mark.parametrize("kind", ALL_KINDS)
@pytest.mark.parametrize("above", [[], ["Lucia Xander, University Hospital"]])
def test_a_number_cited_right_below_an_entry_without_a_full_stop_is_not_above_it(tmp_path, kind, above):
    # Signature, heading, entry and reply become one sentence.
    entry = "[1] Xander L, Ortiz F (2011) Imputation of missing readings, Stat Med 30(4):377-399"
    case = ["Letter to the editor", S1, *above, "References", entry, "Reply", REPLY[2], REPLY[1], *REPLY[3:]]
    with pytest.raises(TwoNumberedLists, match="Xander L, Ortiz F.*Alfaro JM, Benson K"):
        _parse(tmp_path, case, kind)


@pytest.mark.parametrize("kind", ALL_KINDS)
@pytest.mark.parametrize("heading", ["References", "Reference"])
@pytest.mark.parametrize("above", [
    ["Screening found many untreated adults [1].", "Surgery was early in most of the patients [2]."],
    ["Surgery was early in most of the patients [2].", "Screening found many untreated adults [1]."],
    ["Early treatment was better in both of the trials [1, 2]."],
    ["Early treatment was better in both of the trials [1-2]."],
    ["Screening found many untreated adults [1].", "See [2]."],  # too short to be looked for
    # Rows of a table: without a full stop their sentence runs on into the heading.
    ["Screening found many untreated adults [1].", "Trial A 240 adults [2]", "Trial B 310 adults [2]"],
])
def test_a_text_that_also_cites_higher_numbers_goes_on(tmp_path, kind, heading, above):
    # One reference cannot serve them: the text above cites the list that was read.
    case = ["Introduction to the work", *above, heading, X, "Methods of the work",
            "Readings were taken again after a year [1].", "References", A, B]
    result, _debug = _parse(tmp_path, case, kind)
    assert [re.sub(r"^\W*\d*\W*", "", r["raw_entry"])[:6] for r in result["references"]] == ["Alfaro", "Bertol"]
    assert [n["opening"][:8] for n in _notices(result)] == (["Xander L"] if heading == "References" else [])


WEAK = "1. Xander L, Ortiz F. Imputation of missing readings during 2011 in rural towns."
PLACES = "The reply follows on p. 12 of this issue, Vol. 3 of the journal, and was sent to the Press."
ALIKE = "Screening for hypertension of rural adults was described by the Lancet in 2015, on pages 101 to 110."


@pytest.mark.parametrize("kind", ALL_KINDS)
@pytest.mark.parametrize("entry, below, stops", [
    (WEAK, PLACES, False),
    (WEAK.rstrip("."), PLACES, False),
    # In a PDF its line is as long as the text is wide.
    ("1. Xander L, Ortiz F. Imputation of missing readings after heart failure admission, 2011.", PLACES, False),
    (X, ALIKE, True),  # the text below looks like entry 1 of the list that was read
    (X.rstrip("."), ALIKE, True),
])
def test_the_text_below_a_single_reference_is_not_judged_with_it(tmp_path, kind, entry, below, stops):
    case = ["Letter to the editor", S1, "References", entry, below, *REPLY]
    if stops:
        with pytest.raises(TwoNumberedLists):
            _parse(tmp_path, case, kind)
    else:
        (found,) = _notices(_parse(tmp_path, case, kind)[0])
        assert found["opening"].startswith("Xander L, Ortiz F.")


def test_reference_alone_does_not_head_a_list(tmp_path):
    # It is the title of many table columns: with weaker evidence nothing changes and nothing is told.
    for entry in (WEAK, "1", "1. Alfaro 2015"):
        result, _debug = _parse(tmp_path, [S1, "Reference", entry, *REPLY])
        assert len(result["references"]) == 2 and _notices(result) == []
    assert notices.lists_not_read("\n".join([S1, "Reference", X, Y]), {}) == []


LONG = ["References", *OTHERS[:6]]
CITING = [f"Screening found many untreated adults [{n}]." for n in range(1, 7)]
BELOW = {  # what stands right below a list of six entries: is it told?
    "a sentence before the list": (["The supplementary sources follow here.", X, Y], X),
    "a single reference": ([X], X),
    "names and a year only": (["1. Xander L, Ortiz F. Readings taken at home in 2011.",
                               "2. Yardley P, Quinn S. Interviews held in 2012."], "1. Xander L, Ortiz F."),
    "two references and a note": ([X, Y, "3. Personal communication from the trial office."], X),
    "two references and three notes": ([X, Y, "3. Letter from the office.", "4. Notes of the first meeting.",
                                        "5. Notes of the second meeting."], X),
    "a source with one word for its author": (
        [X, "2. Eurostat. European health interview survey 2014. Luxembourg: Publications Office; 2016."], X),
    "a second reference in the text below it": (
        [X, "2. Yardley P, Quinn S. Interviews held in 2012.", PLACES], X),
    "one reference and a note": ([X, "2. Personal communication from the trial office."], None),
    "a single line with names and a year": (["1. Xander L, Ortiz F. Readings taken at home in 2011."], None),
    "the first entries again": (OTHERS[:3], None),
    "acknowledgements": (["1. We thank Xander L, Ortiz F and Quinn S for their help in 2011.",
                          "2. The Medical Research Council (grant 12:345) paid for the study in 2012."], None),
    "contributions": (["1. Xander L and Ortiz F planned the study.", "2. Yardley P wrote the text."], None),
    "figure legends": (["1. Readings by year, 2011 (n = 30) to 2012 (n = 44).",
                        "2. Weights by age, 20-44 and 45-90 years."], None),
    "notes": (["1. See also the register of 2011, vol. 30(4):377-399, for the readings.",
               "2. See the site of the register, https://example.org/register."], None),
    "questions": (["1. In which year were you born (1950-2005)?", "2. Do you smoke?"], None),
    "table rows": (["1. Alfaro 2015 385(2) 101-110 240 adults", "2. Bertoli 2016 352(1) 20-29 310 adults"], None),
}


@pytest.mark.parametrize("kind", ["txt", "md"])
@pytest.mark.parametrize("name", BELOW)
def test_a_numbered_list_right_below_the_one_read(tmp_path, kind, name):
    below, opening = BELOW[name]
    result, _debug = _parse(tmp_path, [*CITING, *LONG, *below], kind)
    assert len(result["references"]) == 6 and len(result["citations"]) == 6
    assert "heading" not in result["_debug"]["bibliography_cut"]
    found = _notices(result)
    assert len(found) == (opening is not None)
    for notice in found:
        assert (notice["kind"], notice["heading"]) == ("not_read", "References")
        assert notice["opening"][:18] == opening[3:21]
        assert notice["after"][:20] == (below[0] if name.startswith("a sentence") else OTHERS[5][3:])[:20]


@pytest.mark.parametrize("kind", ["txt", "md"])
@pytest.mark.parametrize("below", [[X, Y], ["12", X, Y], [X, Y, "Acknowledgements", "We thank everybody."]])
def test_a_second_list_right_below_the_one_read_stops_the_run(tmp_path, kind, below):
    with pytest.raises(TwoNumberedLists, match='"Authora K, Second L.*and "Xander L, Ortiz F'):
        _parse(tmp_path, [*CITING, *LONG, *below], kind)


@pytest.mark.parametrize("lines", [
    ["Our findings are consistent with the literature",
     "[1] and with national data: in 2015 a total of 5 (12%) adults", "were untreated, and surgery was early [2]."],
    ["Screening found many adults [1]. We used several sources",
     "1 year apart, in 2015 and 2016: 5 (12%) adults were lost [2]."],
    ["Screening found many adults [1]. Each chapter has its own references.",
     "[1] reports the same for 2015: 250 (25%) adults. Surgery was early [2]."],
    ["Data were drawn from three sources:",
     "(1) the national registry for 2015 (https://registry.example.org), (2) hospital",
     "records, and (3) a postal survey [1]. Surgery was early [2]."],
    ["I risultati sono coerenti con la bibliografia", "[1] e con i dati del 2015: 5 (12%) adulti [2]."],
    ["Die Ergebnisse stimmen mit der Literatur", "1 bis 3 von 2015 überein: 5 (12%) Personen [1] und [2]."],
    # The running head and the page number of every page.
    *([line for page in (1, 2, 3) for line in (
        head, str(page), f"Screening in 201{page} found many adults [1]; https://doi.org/10.1000/x.",
        "Alfaro JM and Benson K agree: 2015;385(2):101-110 [2].", "")]
      for head in ("Journal of Comparative Literature", "References", "Bibliografia", "Appendix A references")),
])
def test_wrapped_lines_and_running_heads_are_not_lists(tmp_path, lines):
    path = tmp_path / "doc.txt"
    path.write_text("\n".join([*lines, "", "References", "", A, "", B, ""]), encoding="utf-8")
    assert _notices(parse_manuscript.parse(str(path), 1)[0]) == []
    assert notices.lists_not_read("\n".join(lines), {}) == []


@pytest.mark.parametrize("heading", [
    "References", "REFERENCES", "8.1 References", "References.", "References for Chapter 2", "References to Appendix B",
    "Chapter 2 references", "Chapter 2: References", "References – Appendix B", "Bibliography (Part II)",
    "Supplementary references", "Supplement references", "References for the supplementary material",
    "Bibliografia", "Bibliografia del Capitolo 2", "Riferimenti bibliografici dell'Appendice A",
    "Riferimenti bibliografici dell’Allegato 1", "Riferimenti bibliografici della Parte II",
    "Riferimenti bibliografici dello Supplemento", "Riferimenti degli Appendice", "Bibliografia delle Parte 3",
    "Fonti dell'Appendice A", "Literaturverzeichnis", "Literaturverzeichnis zu Kapitel 3", "Literatur zu Kapitel 3",
    "Kapitel 3: Literatur", "Références", "Références du chapitre 2", "Références bibliographiques de l'annexe A",
    "Bibliografía del capítulo 2", "Referencias bibliográficas (Anexo B)", "Sources for Chapter 2"])
def test_a_references_heading_is_the_whole_line(heading):
    text = "\n\n".join([S1, heading, X, Y, OTHERS[2]])
    (found,) = notices.lists_not_read(text, {})
    assert found["heading"] == heading


@pytest.mark.parametrize("heading", [
    "Sources", "Literature", "Literatur", "Fonti", "Sources:", "references", "Further reading", "Key references",
    "References to included studies", "References (continued)", "The references", "References are listed below",
    "Reference values", "Cross-references", "Legal references", "Review of the literature", "References, tables",
    "Journal of References", "References for " + "very " * 30 + "long"])
def test_other_lines_do_not_head_a_list(heading):
    assert notices.lists_not_read("\n\n".join([S1, heading, X, Y, OTHERS[2]]), {}) == []


def test_how_many_entries_make_a_list():
    def told(heading, *entries):
        return len(notices.lists_not_read("\n\n".join([heading, *entries]), {}))

    three, not_one = OTHERS[2], "3. In 2016, 5 (12%) adults were lost."
    assert told("References", X, Y, three) == told("References", X, Y) == told("Appendix A references", X) == 1
    assert told("References", X) == 1  # a list of one is lost as easily as a longer one
    assert told("References", "1. In 2016, 5 (12%) adults were lost.") == 0
    assert told("References", X, Y, not_one) == told("References", X, three) == 0
    assert told("References", Y, three) == 0  # does not start from 1
    assert told("References", X, "2", Y, "3", three) == 1  # page numbers between the entries


@pytest.mark.parametrize("entry", [
    "Alfaro JM. Falls. Lancet. 2015;385:101-10.", "Alfaro, J. M. (2015). Falls. Lancet, 385(2), 101–110.",
    "J. M. Alfaro and K. Benson, Falls, in ICML, 2015.", "van der Berg J, O'Neil K. Falls. BMJ 2015;350:h12.",
    "Müller-Weiß K. Stürze. Berlin: Springer; 2015.", "World Health Organization. Falls. Geneva: WHO; 2015.",
    "Istituto Superiore di Sanità. Cadute. 2015. https://www.iss.it/cadute", "Ashish Vaswani, Noam Shazeer. Falls. 2017.",
    "ALFARO J., Le cadute, Milano, Editore, 2015, p. 12.", "Alfaro J. et al. Phys. Rev. Lett. 2015, 8, 18.",
    "Alfaro J, Lancet 385, 101 (2015)."])
def test_the_shape_of_a_reference(entry):
    assert notices._is_reference(entry)


TYPED_TEX = [r"Screening found many untreated adults \cite{a}. Surgery was early \cite{b}.", "#References", A, B]


def test_a_second_typed_list_of_a_tex_file_is_told(tmp_path):
    # It goes back to the body, and does not take the numbers of the first.
    result, debug = _parse(tmp_path, [*TYPED_TEX, "#Appendix A", "#References for Appendix A", X, Y], "tex")
    assert _links(result) == ["Alfaro", "Bertol"] and len(result["references"]) == 2
    found, by_order = _notices(result)
    assert (found["kind"], found["heading"], found["after"]) == (
        "not_read", "References for Appendix A", "Appendix A")
    assert by_order["kind"] == "by_order"  # \\cite{a} names no entry
    assert found["opening"].startswith("Xander L, Ortiz F.") and WITHOUT in debug


def test_two_typed_lists_of_a_tex_file_read_as_one_are_told(tmp_path):
    # A heading above the first entry: read to the end, and the second 1 replaces the first.
    case = [TYPED_TEX[0], "#References", "#Articles", A, B, "#Appendix A", "#References for Appendix A", X, Y]
    result, debug = _parse(tmp_path, case, "tex")
    assert [r["ref_number"] for r in result["references"]] == [1, 2, 1, 2]
    assert _links(result) == ["Xander", "Yardle"]  # as before: told, not repaired
    found, _by_order = _notices(result)
    assert (found["kind"], found["heading"], found["after"]) == (
        "read_together", "References for Appendix A", "Appendix A")
    assert found["opening"].startswith("Xander L, Ortiz F.") and "two reference lists were read as one" in debug
    assert [notice["kind"] for notice in _notices(_parse(
        tmp_path, [*TYPED_TEX, "#Bibliografia (italiano)", A, B], "tex")[0])] == ["by_order"]


def test_lists_that_were_all_read_give_no_notice(tmp_path):
    case = ["Chapter 1", S1, "References for Chapter 1", A, B, "Chapter 2", S2,
            "References for Chapter 2", X, Y]
    result, debug = _parse(tmp_path, case)
    assert _notices(result) == [] and _links(result) == ["Alfaro", "Xander"]
    assert "reference lists to check" not in debug


def test_brackets_and_powers_inside_an_entry_are_not_citations():
    block = {"scope": "chapter:1", "kind": "chapter", "label": "1", "text": "\n".join([
        A, "2. Bertoli R. Synthesis of a molecular knot from the [2]catenane and",
        "the body mass in kg/m⟦SUP:2⟧ of older people [Internet]. BMJ. 2016;352",
        "[1]: 20-29. Ann Surg 2017;12 [3]: 4-9."])}
    assert notices.text_in_lists([block]) == []
    block["text"] = "\n".join([A, "2. Bertoli R. Outcomes. BMJ 2016", "Suppl [2], S20-S29."])
    assert notices.text_in_lists([block]) == []


def test_a_list_that_goes_on_from_a_higher_number_is_not_called_unread():
    body = "\n".join([S1, "References for Appendix A", X.replace("1.", "7.", 1), Y.replace("2.", "8.", 1)])
    assert notices.lists_not_read(body, {}) == []
    assert len(notices.lists_not_read(body.replace("7. X", "1. X").replace("8. Y", "2. Y"), {})) == 1


def test_a_document_that_cites_by_author_has_no_notice(tmp_path):
    entries = [
        "Alfaro, J. (2015). Screening for hypertension. Lancet, 385(2), 101-110.",
        "Bertoli, R. (2016). Outcomes of early hip surgery. BMJ, 352(1), 20-29."]
    result, _debug = _parse(tmp_path, [
        "References (Appendix A)", X, Y, "Screening found untreated adults (Alfaro, 2015).",
        "Surgery was early (Bertoli, 2016).", "References", *entries])
    assert result["manuscript"]["citation_mode"] != "numeric"
    assert _notices(result) == []


REFUSED = [f"{s} [{n}]." for n, s in enumerate(
    ["Screening found adults", "Surgery was early", "Falls were rare", "Care was slow"], 1)] + [
    "References for Chapter 1", *OTHERS[:4], "Appendix A", S2, "References for Appendix A", *OTHERS[4:8]]
REFUSED = [p.replace("5. ", "1. ", 1).replace("6. ", "2. ", 1).replace("7. ", "3. ", 1).replace(
    "8. ", "4. ", 1) if p in OTHERS[4:] else p for p in REFUSED]


def test_the_refusal_of_a_text_file_gives_the_reason(tmp_path):
    with pytest.raises(parse_manuscript.CitationMarkersLost) as refused:
        _parse(tmp_path, REFUSED)
    message = str(refused.value)
    assert message.startswith(
        "only 1 of 8 references are ever cited (12%): 4 citation(s) in the text could not be linked")
    assert "Chapter 1, Appendix A" in message and "superscript" not in message
    assert "Make sure that" in message and "stands on a line of its own" in message
    assert "because" not in message and "no heading" not in message


def test_the_advice_of_the_refusal_works(tmp_path):
    result, _debug = _parse(tmp_path, ["Chapter 1", *REFUSED])
    assert _notices(result) == [] and len(result["citations"]) == 5


def test_a_refusal_the_lists_do_not_explain_keeps_its_reason(tmp_path):
    lost = [S1, "Nothing else is cited here.", "References for Chapter 1", *OTHERS[:8],
            "Appendix A", "Nothing is cited here.", "References for Appendix A", X, Y]
    with pytest.raises(parse_manuscript.CitationMarkersLost) as refused:
        _parse(tmp_path, lost)
    assert "superscript" in str(refused.value) and "Also: 1 citation(s) in the text" in str(refused.value)
    plain = [S1, "References", *OTHERS]
    with pytest.raises(parse_manuscript.CitationMarkersLost) as refused:
        _parse(tmp_path, plain)
    assert type(refused.value) is parse_manuscript.CitationMarkersLost
    assert "superscript" in str(refused.value) and "Also" not in str(refused.value)


@pytest.mark.parametrize("bad", [
    {"kind": "other"}, {"kind": "not_linked", "count": 0, "lists": "x"}, "text", None,
    {"kind": "not_read", "heading": "", "opening": "x", "after": ""},
    {"kind": "not_read", "heading": "x", "opening": "x"},
    {"kind": ["not_read"]}, {"kind": {}}, {"kind": None}, ["not_read"],
    {"kind": "text_in_list", "list": "x\nWARNING: y", "opening": "x"},
    {"kind": "by_order", "count": 0, "cite": "x", "opening": "x"}, {"kind": "by_order", "count": 1, "cite": "x"},
    {"kind": "joined", "count": 1, "number": 0, "opening": "x"}, {"kind": "joined", "count": 1, "number": 4},
    {"kind": "text_in_list", "list": "x", "opening": "x\u2028y"}])
def test_only_well_formed_notices_are_stored(bad):
    with pytest.raises(ValueError):
        notices.checked([bad])


def test_many_lists_are_one_line():
    line = notices.warning_text([
        {"kind": "not_read", "heading": f"List {n}", "opening": "x", "after": ""} for n in range(12)])
    assert "to check: 12. " in line and "List 2" in line and "List 3" not in line
    assert "and 9 more (all of them in parse_debug.md)" in line and len(line.splitlines()) == 1


@pytest.mark.parametrize("entry", [5, None, ["x"], {}, notices.KEY, "reference_list_notice: {oops",
                                   'reference_list_notice: {"kind": ["not_read"]}',
                                   'reference_list_notice: {"kind": {}}'])
def test_a_damaged_stored_entry_is_refused(entry):
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE manuscript_extraction (singleton, format, citation_mode, "
                 "parser_version, ocr, ocr_method, pdf_structure_flags_json)")
    conn.execute("INSERT INTO manuscript_extraction VALUES (1,'txt','numeric','3',0,NULL,?)",
                 (json.dumps([entry]),))
    with pytest.raises(RuntimeError, match="stored .* are invalid"):
        read_manuscript_extraction(conn)


def test_a_long_document_is_read_in_linear_time():
    # Quadratic work takes minutes at this size, linear work a few seconds.
    started = time.monotonic()
    chapter = "\n".join([S1, "References", A, B, "", "Chapter 2"])
    assert len(notices.lists_not_read("\n".join([chapter] * 20000), {1: X, 2: Y})) == 20000
    assert notices.lists_not_read("references " * 200000 + "\n" + "1. x [1]\n" * 200000, {}) == []
    text = "\n".join([A, B] + [S2] * 60000)
    blocks = [{"scope": "chapter:1", "kind": "chapter", "label": "1", "text": text}]
    assert notices.text_in_lists(blocks)[0]["opening"] == S2
    assert notices._list_below([X] + [S2] * 60000, {1: A}, "References", {}, "txt")[0]["opening"].startswith("Xander L")
    above = "\n".join([S1, "References", X, "Introduction"] * 5000).split("\n")
    claims = [{"sentence": f"Sentence {n} is not there [1].", "marker_numbers": [1, 2][:1 + n % 2],
               "parser_sentence_index": n} for n in range(200)]
    notices._refuse_a_lone_reference(above, len(above), {1: A, 2: B}, claims, {}, "txt")
    assert time.monotonic() - started < 40


@pytest.mark.parametrize("unit", [
    "\ue000", "\ue000table", "⟦SUP:", "⟦SUP:1", "⟦SUP:1⟧", "1(1 ", "1 (", "(", "[1,", "[ ", "1,", "; ", ": A",
    "A: B", "A. ", "A ", "Aa ", "Aa, ", "van ", "and ", "10.1000/", "http", "2015 ", " ", "\t", "#", "*", "-", ".",
    "References ", "References for ", "Appendix A ", "for the ", "word ", "\x1b", "\u202e", "é", "1", "9;1:"])
def test_one_line_of_any_length_is_read_in_linear_time(unit):
    line = unit * (240_000 // len(unit))
    opening = "Alfaro JM, Benson K. In 2015 "
    text = "\n".join([line, "References", line, "References for Appendix A", "1. " + opening + line,
                      "2. " + line, "3. x", line])
    block = {"scope": "chapter:1", "kind": "chapter", "label": "1", "text": A + " " + line + "\n" + line}
    started = time.monotonic()
    notices.lists_not_read(text, {1: line}, {line: 1})
    notices.text_in_lists([block, {**block, "scope": None}])
    notices._list_name({"scope": None, "heading": line})
    notices._quoted(line)
    notices._is_reference(opening + line)
    notices._is_surely_a_reference(opening + line)
    notices._may_be_same_work(opening + line, line)
    notices._list_below([line, "1. " + opening + line, line], {1: line, 2: line}, line, {line: 1}, "txt")
    notices._is_nearly_a_reference(line)
    notices._is_broken([line, line], line, 1)
    assert time.monotonic() - started < 3  # a quadratic expression takes 20 s or more


def test_only_the_manuscript_is_searched(tmp_path, monkeypatch):
    from core.parse import extract

    path = _numbered_docx(tmp_path, [S1, "References", (1, A[3:]), (1, B[3:])])
    monkeypatch.setattr(notices, "keep_notices", lambda *_a, **_k: pytest.fail("a source was searched"))
    assert "word_list_numbers" in extract.extract_text(str(path), manuscript_ocr=True)[2]
    assert "word_list_numbers" not in extract.extract_text(str(path))[2]
    parse_manuscript._parse_references("\n".join([A, B]))
