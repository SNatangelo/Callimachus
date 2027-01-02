# tests/test_parse_linked_raised_numbers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A link to the source settles whether a raised number is a citation.

Zotero, EndNote, Mendeley and Word keep it in a field around the number, a PDF in
a link to the reference list; the parser threw both away and judged by shape.
"""

import pytest

from tests._bootstrap import *  # noqa: F401,F403
from tests.test_parse_raised_number_after_digit import _REFS, _cites, _ONE_EACH
from tests.test_parse_typed_superscript import _docx, _pdf, _run

from core.parse import parse_manuscript

_ZOTERO = ' ADDIN ZOTERO_ITEM CSL_CITATION {"citationID":"x"} '


def _char(kind):
    return f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'


def _instr(text):
    return f'<w:r><w:instrText xml:space="preserve">{text}</w:instrText></w:r>'


def _field(number, instruction=_ZOTERO):
    return (_char("begin") + _instr(instruction) + _char("separate")
            + _run(str(number), sup=True) + _char("end"))


def _endnote(number):
    return (_char("begin") + _instr(" ADDIN EN.CITE ") + _char("begin")
            + _instr(" ADDIN EN.CITE.DATA ") + _char("end") + _char("separate")
            + _run(str(number), sup=True) + _char("end"))


def _mendeley(number):
    return ('<w:sdt><w:sdtPr><w:tag w:val="MENDELEY_CITATION_v3_abc"/></w:sdtPr>'
            f'<w:sdtContent>{_run(str(number), sup=True)}</w:sdtContent></w:sdt>')


_WRAPPERS = {
    "zotero": _field,
    "endnote": _endnote,
    "mendeley": _mendeley,
    "word": lambda n: f'<w:fldSimple w:instr=" CITATION Smi20 \\l 1040 ">{_run(str(n), sup=True)}</w:fldSimple>',
    "enref": lambda n: f'<w:hyperlink w:anchor="_ENREF_{n}">{_run(str(n), sup=True)}</w:hyperlink>',
}


def _linked(wrap, numbers=range(1, 8)):
    return [_run(sentence[:-1]) + wrap(n) + _run(".")
            for n, sentence in zip(numbers, _cites([""] * 7)[numbers[0] - 1:])]


def _word(tmp_path, body):
    path = tmp_path / "m.docx"
    _docx(path, [_run("Review"), *body, _run("References"), *map(_run, _REFS)])
    result = parse_manuscript.parse(str(path), 0)
    result = result[0] if isinstance(result, tuple) else result
    reasons = [row["reason"] for row in result["_debug"]["suppressed_markers"]
               if row["reason"].startswith("exponent_")]
    return [claim["marker_numbers"] for claim in result["claims"]], reasons


@pytest.mark.parametrize("wrap", _WRAPPERS)
def test_a_linked_number_is_a_citation_and_so_is_an_unlinked_one_after_a_digit(tmp_path, wrap):
    body = _linked(_WRAPPERS[wrap])
    # Formatted by hand in a linked document: a missing link proves nothing.
    for text, number in (("The dose was 40", 2), ("Adults were aged 65", 5),
                         ("Pressure was measured in week 12", 3)):
        body.append(_run(text) + _run(str(number), sup=True) + _run(" again."))

    cited, reasons = _word(tmp_path, body)

    assert cited == [*_ONE_EACH, [2], [5], [3]]
    assert reasons == []


def _bracketed():
    return [_run(sentence) for sentence in _cites([f" [{n}]" for n in range(1, 8)])]


@pytest.mark.parametrize("wrap", _WRAPPERS)
def test_a_linked_number_stays_a_citation_in_a_bracket_document(tmp_path, wrap):
    body = _bracketed()
    body.insert(3, _run("It was measured in week 12") + _WRAPPERS[wrap](2) + _run(" again."))

    cited, reasons = _word(tmp_path, body)

    assert cited == [*_ONE_EACH[:3], [2], *_ONE_EACH[3:]]
    assert reasons == []


def test_a_link_beats_the_reading_of_a_number_after_ten(tmp_path):
    body = _linked(_field)
    body.append(_run("The dose was 10") + _field(2) + _run(" and then stopped."))
    body.append(_run("About ") + _char("begin") + _instr(_ZOTERO) + _char("separate")
                + _run("10") + _run("6", sup=True) + _char("end") + _run(" cells grew."))

    cited, _ = _word(tmp_path, body)

    assert cited == [*_ONE_EACH, [2]]


def test_a_cross_reference_field_is_not_a_citation(tmp_path):
    body = _bracketed()
    body.insert(3, _run("It was measured in week 12")
                + _field(2, " REF _Ref123 \\r \\h ") + _run(" again."))

    cited, reasons = _word(tmp_path, body)

    assert cited == _ONE_EACH
    assert reasons == ["exponent_bracket_style"]


@pytest.mark.parametrize("group", [
    _char("begin") + _instr(_ZOTERO) + _char("separate") + _run("3", sup=True) + _char("end")
    + _run(",4", sup=True),
    _run("3,", sup=True) + _field(4),
])
def test_a_group_with_one_linked_number_is_a_citation_as_a_whole(tmp_path, group):
    body = _linked(_field)
    body.append(_run("The dose was 10") + group + _run(" and then stopped."))

    cited, reasons = _word(tmp_path, body)

    assert reasons == []
    assert cited == [*_ONE_EACH, [3, 4]]


@pytest.mark.parametrize("target, expected", [
    ("its digit", [[2]]), ("the digits before too", [[2]]), ("none", [])])
def test_a_pdf_link_keeps_the_number_even_over_the_digits_before(tmp_path, target, expected):
    pymupdf = pytest.importorskip("pymupdf")
    body = _cites([f" [{n}]" for n in range(1, 8)])
    body.insert(3, "It was measured in week 12² again.")
    path = tmp_path / "m.pdf"
    _pdf(path, ["Hypertension review", *body, "References", *_REFS])
    document = pymupdf.open(path)
    page = document[0]
    height = page.rect.height
    destinations = " ".join(
        f"/cite.r{n} [{page.xref} 0 R /XYZ 40 {height - (60 + 24 * (9 + n)) + 10} 0]"
        for n in range(1, 8))
    document.xref_set_key(document.pdf_catalog(), "Dests", f"<<{destinations}>>")
    box = page.search_for("12²")[0]
    if target != "none":
        left = box.x1 - 4 if target == "its digit" else box.x0
        link = document.get_new_xref()
        document.update_object(link, (
            f"<</Type/Annot/Subtype/Link/Rect[{left} {height - box.y1} {box.x1} {height - box.y0}]"
            "/Border[0 0 0]/A<</S/GoTo/D(cite.r2)>>>>"))
        document.xref_set_key(page.xref, "Annots", f"[{link} 0 R]")
    linked = tmp_path / "linked.pdf"
    document.save(linked)

    result = parse_manuscript.parse(str(linked), 0)
    result = result[0] if isinstance(result, tuple) else result

    assert [c["marker_numbers"] for c in result["claims"]] == [
        *_ONE_EACH[:3], *expected, *_ONE_EACH[3:]]
