#!/usr/bin/env python3
# tests/test_parse_docx_superscript_runs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A superscript citation split over runs, or spaced, is still one citation.

Real-file report N1/N2 (2026-12-15).  Journal of Clinical Oncology writes a
superscript list as "2, 3": the space failed the digits-commas-dashes check and
the sentence lost its citation.  EndNote gives every number and separator its own
run ("2" "," "3", "4" "–" "6"): read run by run, that was three markers, the
sentence was claimed twice and the middle of a range (5) was never cited.  Both
without a warning.
"""

from __future__ import annotations

from pathlib import Path
import sys
import zipfile

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import parse_manuscript
from core.parse.extractors.docx import _docx_text

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/'
    'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/officeDocument" Target="word/document.xml"/></Relationships>')
# An EndNote field boundary: a run with no text between two superscript runs.
_FIELD_END = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'


def _run(text: str, sup: bool = False) -> str:
    rpr = '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>' if sup else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def _sup(*parts: str) -> str:
    return _FIELD_END.join(_run(p, sup=True) for p in parts)


def _docx(tmp_path: Path, paragraphs: list[str]) -> Path:
    path = tmp_path / "doc.docx"
    body = "".join(f"<w:p>{p}</w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/document.xml",
                   f'<?xml version="1.0" encoding="UTF-8"?><w:document {_W}>'
                   f"<w:body>{body}</w:body></w:document>")
    return path


def _text_of(tmp_path: Path, *runs: str) -> str:
    return _docx_text(str(_docx(tmp_path, ["".join(runs)])))


def test_a_spaced_superscript_list_is_one_marker(tmp_path):
    assert _text_of(tmp_path, _run("Survival improved."), _run("2, 3", sup=True)) \
        == "Survival improved.⟦SUP:2,3⟧"
    assert _text_of(tmp_path, _run("Survival improved."), _run("4 – 6", sup=True)) \
        == "Survival improved.⟦SUP:4–6⟧"


def test_numbers_and_separators_in_their_own_runs_are_one_marker(tmp_path):
    assert _text_of(tmp_path, _run("Survival improved."), _sup("2", ",", "3"), _run(" Next")) \
        == "Survival improved.⟦SUP:2,3⟧ Next"
    assert _text_of(tmp_path, _run("Survival improved."), _sup("4", "–", "6")) \
        == "Survival improved.⟦SUP:4–6⟧"
    assert _text_of(tmp_path, _run("Survival improved."), _sup("2", ", ", "3", "–", "5")) \
        == "Survival improved.⟦SUP:2,3–5⟧"


def test_runs_that_are_not_one_citation_keep_the_old_reading(tmp_path):
    # Two bare numbers glued digit to digit render as 12: one marker (A5 S34a).
    assert _text_of(tmp_path, _run("Rates fell."), _sup("1", "2")) == "Rates fell.⟦SUP:12⟧"
    # An ordinal or a trademark next to a citation stays text beside its marker.
    assert _text_of(tmp_path, _run("the 1"), _sup("st", "3")) == "the 1st⟦SUP:3⟧"
    assert _text_of(tmp_path, _run("Keytruda"), _sup("®", "4")) == "Keytruda®⟦SUP:4⟧"
    # A space with no separator is not a list.
    assert _text_of(tmp_path, _run("x"), _run("2 3", sup=True)) == "x2 3"
    # A trailing separator keeps the old run-by-run marker.
    assert _text_of(tmp_path, _run("x"), _sup("2", ","), _run(" and y")) == "x⟦SUP:2⟧⟦SUP:,⟧ and y"


def test_the_square_of_chi_is_no_citation(tmp_path):
    for word in ("The χ", "The chi", "A Chi"):
        assert _text_of(tmp_path, _run(word), _run("2", sup=True), _run(" test")) == f"{word}² test"
    for word in ("tomography", "tai chi", "Malachi"):
        assert _text_of(tmp_path, _run(word), _run("2", sup=True)) == f"{word}⟦SUP:2⟧"
    assert _text_of(tmp_path, _run("the χ"), _run("4", sup=True)) == "the χ⟦SUP:4⟧"


def test_every_cited_number_reaches_its_claim(tmp_path):
    refs = [
        "Siegel RL, Miller KD, Wagle NS, Jemal A. Cancer statistics, 2023. CA Cancer J Clin. "
        "2023;73(1):17-48. doi:10.3322/caac.21763",
        "Herbst RS, Morgensztern D, Boshoff C. The biology and management of non-small cell "
        "lung cancer. Nature. 2018;553(7689):446-454. doi:10.1038/nature25183",
        "Reck M, Rodriguez-Abreu D, Robinson AG, et al. Pembrolizumab versus chemotherapy for "
        "PD-L1-positive non-small-cell lung cancer. N Engl J Med. 2016;375(19):1823-1833. "
        "doi:10.1056/NEJMoa1606774",
        "Gandhi L, Rodriguez-Abreu D, Gadgeel S, et al. Pembrolizumab plus chemotherapy in "
        "metastatic non-small-cell lung cancer. N Engl J Med. 2018;378(22):2078-2092. "
        "doi:10.1056/NEJMoa1801005",
    ]
    paragraphs = [
        _run("Lung cancer remains the leading cause of cancer death worldwide.") + _sup("1", ", ", "2"),
        _run("Pembrolizumab prolonged overall survival in two randomised trials.") + _sup("3", "–", "4"),
        _run("References"),
        *(_run(f"{i}. {r}") for i, r in enumerate(refs, start=1)),
    ]
    result, _ = parse_manuscript.parse(str(_docx(tmp_path, paragraphs)), window=1)
    cited = sorted(
        (claim["sentence"][:20], sorted(int(n) for n in claim["marker_numbers"]))
        for claim in result["claims"])
    assert cited == [("Lung cancer remains ", [1, 2]), ("Pembrolizumab prolon", [3, 4])]
