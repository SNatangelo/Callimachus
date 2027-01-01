#!/usr/bin/env python3
# tests/test_docx_a5_reading.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DOCX reading faults found by the A5 external review (F8, S34a-d)."""

from __future__ import annotations

from pathlib import Path
import sys
import zipfile

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse.extractors.docx import _docx_text

_NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:v="urn:schemas-microsoft-com:vml"'
)
_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/></Types>')
_SUP = '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'


def _r(text: str, sup: bool = False) -> str:
    return f'<w:r>{_SUP if sup else ""}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _text(tmp_path: Path, body: str, parts: dict[str, str] | None = None) -> str:
    path = tmp_path / "doc.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8"?><w:document {_NS}>'
                   f"<w:body>{body}</w:body></w:document>")
        for name, xml in (parts or {}).items():
            z.writestr(name, f'<?xml version="1.0" encoding="UTF-8"?>{xml}')
    return _docx_text(str(path))


def test_move_from_text_is_not_read_move_to_is(tmp_path):
    body = ("<w:p>" + _r("Kept ") +
            '<w:moveFrom w:id="1"><w:r><w:t>[1] gone</w:t></w:r></w:moveFrom>'
            '<w:moveTo w:id="2"><w:r><w:t>moved here</w:t></w:r></w:moveTo></w:p>')
    assert _text(tmp_path, body) == "Kept moved here"


def test_text_box_is_read_once_as_its_own_paragraph(tmp_path):
    box = ('<w:txbxContent><w:p><w:r><w:t>Key message</w:t></w:r></w:p></w:txbxContent>')
    alt = ('<w:r><mc:AlternateContent><mc:Choice Requires="wps"><wps:txbx>' + box +
           '</wps:txbx></mc:Choice><mc:Fallback><w:pict><v:textbox>' + box +
           '</v:textbox></w:pict></mc:Fallback></mc:AlternateContent></w:r>')
    body = f"<w:p>{_r('Before ')}{alt}{_r('after.')}</w:p>"
    assert _text(tmp_path, body) == "Before after.\nKey message"


_NOTES_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _notes(tag: str, *texts: str) -> str:
    sep = (f'<w:{tag} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:{tag}>')
    real = "".join(f'<w:{tag} w:id="{i}"><w:p><w:r><w:t>{t}</w:t></w:r></w:p></w:{tag}>'
                   for i, t in enumerate(texts, 1))
    return f"<w:{tag}s {_NOTES_NS}>{sep}{real}</w:{tag}s>"


def test_notes_without_citation_evidence_are_left_unread(tmp_path):
    body = "<w:p>" + _r("Body.") + "</w:p>"
    for text in ("Corresponding author: Jane Doe, University of Oslo.",
                 "These authors contributed equally to this work.",
                 "Funded by the Norwegian Research Council, grant 12345."):
        assert _text(tmp_path, body, {"word/footnotes.xml": _notes("footnote", text)}) == "Body."
    assert _text(tmp_path, body, {"word/footnotes.xml": _notes("footnote")}) == "Body."


@pytest.mark.parametrize("part,tag,text", [
    ("word/footnotes.xml", "footnote",
     "Siegel RL, Miller KD. Cancer statistics, 2023. CA Cancer J Clin. 2023;73:17-48. "
     "doi:10.3322/caac.21763"),
    ("word/endnotes.xml", "endnote", "Ibid., 45."),
    ("word/endnotes.xml", "endnote", "See (Smith, 2020) for details."),
])
def test_notes_with_citation_evidence_fail_closed(tmp_path, part, tag, text):
    with pytest.raises(ValueError, match="footnotes/endnotes"):
        _text(tmp_path, "<w:p>" + _r("Body.") + "</w:p>", {part: _notes(tag, text)})


def test_line_breaks_read_as_a_space(tmp_path):
    body = ('<w:p><w:r><w:t>Jemal A.</w:t><w:br/><w:t>Cancer statistics.</w:t><w:cr/>'
            "<w:t>CA</w:t></w:r></w:p>")
    assert _text(tmp_path, body) == "Jemal A. Cancer statistics. CA"


def test_hyphens(tmp_path):
    body = ('<w:p><w:r><w:t>17</w:t><w:noBreakHyphen/><w:t>48 non</w:t><w:noBreakHyphen/>'
            '<w:t>small co</w:t><w:softHyphen/><w:t>ll</w:t></w:r></w:p>')
    assert _text(tmp_path, body) == "17-48 non-small coll"


def test_glued_superscript_runs_are_one_marker(tmp_path):
    body = "<w:p>" + _r("Rates fell.") + _r("1", True) + _r("2", True) + "</w:p>"
    assert _text(tmp_path, body) == "Rates fell.⟦SUP:12⟧"
    body = "<w:p>" + _r("Rates fell.") + _r("1", True) + _r("2", True) + _r(",", True) + _r("14", True) + "</w:p>"
    assert _text(tmp_path, body) == "Rates fell.⟦SUP:12,14⟧"


@pytest.mark.parametrize("before,sup,expected", [
    ("cells ×10", "9", "cells ×10⁹"),
    ("count 10", "6", "count 10⁶"),
    ("10", "−6", "10⁻⁶"),
    ("x10", "-6", "x10⁻⁶"),
    ("per mm", "3", "per mm³"),
    ("area 5 cm", "2", "area 5 cm²"),
    ("kg/m", "2", "kg/m²"),
])
def test_exponents_are_not_citation_markers(tmp_path, before, sup, expected):
    body = "<w:p>" + _r(before) + _r(sup, True) + "</w:p>"
    assert _text(tmp_path, body) == expected


@pytest.mark.parametrize("before,sup", [
    ("lung cancer", "6"),
    ("in 2019", "3"),
    ("Parkinson's", "5"),
    ("in 100", "3"),
])
def test_other_glued_superscripts_stay_citations(tmp_path, before, sup):
    body = "<w:p>" + _r(before) + _r(sup, True) + "</w:p>"
    assert _text(tmp_path, body) == f"{before}⟦SUP:{sup}⟧"


def _numbered_bibliography(label: str) -> tuple[str, dict[str, str]]:
    numbered = '<w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
    body = ("<w:p>" + _r("Lung cancer is common [1]. EGFR matters [2].") + "</w:p>"
            "<w:p>" + _r("References") + "</w:p>"
            f"<w:p>{numbered}" + _r("Siegel RL. Cancer statistics, 2023. CA Cancer J Clin. 2023;73:17-48.") + "</w:p>"
            f"<w:p>{numbered}" + _r("100,000 Genomes Project Pilot Investigators. Pilot. N Engl J Med. 2021;385:1868-80.") + "</w:p>")
    numbering = (
        '<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
        f'<w:numFmt w:val="decimal"/><w:lvlText w:val="{label}"/></w:lvl></w:abstractNum>'
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')
    return body, {"word/numbering.xml": numbering}


@pytest.mark.parametrize("label", ["%1.", "%1", "[%1]", "(%1)", "%1)"])
def test_automatic_decimal_labels_of_every_plain_shape_are_projected(tmp_path, label):
    # A5 S31: a bare "%1" list (BMJ/Lancet) was skipped, reached the parser
    # unnumbered and the author-year cut shifted every entry.
    body, parts = _numbered_bibliography(label)
    text = _text(tmp_path, body, parts)
    assert "\n1. Siegel RL." in text
    assert "\n2. 100,000 Genomes Project" in text


def test_automatic_decimal_label_of_another_shape_is_refused(tmp_path):
    body, parts = _numbered_bibliography("Ref. %1")
    with pytest.raises(ValueError, match="not a plain decimal label"):
        _text(tmp_path, body, parts)
