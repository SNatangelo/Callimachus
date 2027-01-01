# tests/test_parse_typed_superscript.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Citations typed as raised characters ("¹²³") are read from every manuscript.

Word and PDF carry them as ordinary characters, and only .txt and .md read them:
the same manuscript gave no claims as .docx or .pdf, or joined a sentence with the
next one and checked it against the next one's source.
"""

from pathlib import Path
import time
from xml.sax.saxutils import escape
import zipfile

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import parse_manuscript
from core.parse.extractors import superscript

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_PARTS = {
    "[Content_Types].xml": (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'),
    "_rels/.rels": (
        '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'),
}
_REFS = [
    "1. Alfaro JM, Benson K. Screening for hypertension in rural adults. J Hum Hypertens. 2015;29(3):180-186.",
    "2. Bertoli R, Conti M. Uptake of ¹⁸F-FDG and H² in m² of tissue. Eur Heart J. 2016;37(4):310-318.",
    "3. Castro L, Diaz P. Statins in primary prevention. Lancet. 2017;389(2):120-129.",
    "4. Dunn E, Evans F. Surgery for obesity in adults. BMJ. 2018;360:k101.",
]
_BODY = [
    "Hypertension is common in rural adults.¹",
    "Salt raises blood pressure, as shown², while the weight was 24 kg/m² in both groups.",
    "Statins prevent events in healthy adults.³ The χ² test and the R² value were high.",
    "Surgery lowers weight for ten years.⁴",
]


def _run(text: str, sup: bool = False) -> str:
    rpr = '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>' if sup else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _docx(path: Path, paragraphs: list[str]) -> None:
    body = "".join(f"<w:p>{p if p.startswith('<w:') else _run(p)}</w:p>" for p in paragraphs)
    with zipfile.ZipFile(path, "w") as z:
        for name, xml in _PARTS.items():
            z.writestr(name, xml)
        z.writestr("word/document.xml", f"<w:document {_W}><w:body>{body}</w:body></w:document>")


def _pdf(path: Path, paragraphs: list[str]) -> None:
    import pymupdf

    font = Path("C:/Windows/Fonts/arial.ttf")
    if not font.exists():
        pytest.skip("needs a font that holds the raised digits")
    document = pymupdf.open()
    page = document.new_page()
    page.insert_font(fontname="ar", fontfile=str(font))
    for index, line in enumerate(paragraphs):
        page.insert_text((40, 60 + 24 * index), line, fontsize=9, fontname="ar")
    document.save(path)


def _manuscript(tmp_path: Path, suffix: str, body: list[str], refs: list[str] = _REFS) -> Path:
    path = tmp_path / f"m{suffix}"
    paragraphs = ["Hypertension review", *body, "References", *refs]
    if suffix == ".docx":
        _docx(path, paragraphs)
    elif suffix == ".pdf":
        _pdf(path, paragraphs)
    else:
        path.write_text("\n\n".join(paragraphs), encoding="utf-8")
    return path


def _cited(result: dict) -> list[list[int]]:
    return [claim["marker_numbers"] for claim in result["claims"]]


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx", ".pdf"])
def test_typed_raised_digits_cite_their_references_in_every_format(tmp_path, suffix):
    result = parse_manuscript.parse(str(_manuscript(tmp_path, suffix, _BODY)), 0)
    result = result[0] if isinstance(result, tuple) else result

    assert _cited(result) == [[1], [2], [3], [4]]
    text = " ".join(claim["sentence"] for claim in result["claims"])
    assert "kg/m²" in text or "kg/m²" in result["manuscript"]["full_text"]
    if suffix in (".docx", ".pdf"):
        entry = result["references"][1]["raw_entry"]
        assert "¹⁸F" in entry and "H² in m²" in entry and "SUP" not in entry


@pytest.mark.parametrize("text, marked", [
    ("It was shown¹, while others disagree.", "shown⟦SUP:1⟧, while"),
    ("Trials agree¹⁻³.", "agree⟦SUP:1-3⟧."),
    ("Trials agree.¹–³", ".⟦SUP:1–3⟧"),
    ("Trials agree.¹,²", ".⟦SUP:1,2⟧"),
    ("Smith¹, Rossi² and others", "Smith⟦SUP:1⟧, Rossi⟦SUP:2⟧ and"),
    ("Trials agree¹⟦SUP:,2⟧.", "agree⟦SUP:1,2⟧."),
    ("Trials agree⟦SUP:1⟧,².", "agree⟦SUP:1,2⟧."),
    ("The signal of TNF-α¹² rose.", "TNF-α⟦SUP:12⟧ rose"),
])
def test_typed_runs_are_read_whole(text, marked):
    if "SUP" not in text:
        text = superscript.convert(text)[0]  # as .txt and .md arrive
    assert marked in superscript.read_typed(text)


@pytest.mark.parametrize("text", [
    "A weight of 24 kg/m² and 3 cm³ in all.",
    "About 10⁶ cells, 10⁶⁻⁸ in some, cleared at 2 s⁻¹.",
    "The R² value, I² of 40%, x² and χ² and η² were computed.",
    "Uptake of ¹⁸F-FDG and of ¹⁷⁷Lu-PSMA (⁹⁹ᵐTc too) rose.",
    "Uptake\u00a0of\u00a0¹⁸F-FDG rose.",
    "Levels of CO₂, Ca²⁺ and SO₄²⁻ ions for the 1ˢᵗ Brand™ visit.",
])
def test_units_powers_nuclides_and_charges_stay_text(text):
    assert superscript.read_typed(superscript.convert(text)[0]) == text


def test_a_formatted_exponent_and_its_note_survive_the_second_reading(tmp_path):
    body = [
        "Hypertension is common in rural adults.¹",
        "Salt raises blood pressure.²",
        _run("The benefit was seen at 10") + _run("3", sup=True) + _run(" in most trials."),
        "Statins prevent events.³",
    ]
    result = parse_manuscript.parse(str(_manuscript(tmp_path, ".docx", body)), 0)
    result = result[0] if isinstance(result, tuple) else result

    assert _cited(result) == [[1], [2], [3]]
    assert len(result["_debug"]["extract"]["possible_citations"]) == 1


@pytest.mark.parametrize("suffix", [".txt", ".pdf"])
def test_a_typed_number_after_ten_is_noted(tmp_path, suffix):
    body = [*_BODY, "The benefit was seen at 10³ in most trials."]
    result = parse_manuscript.parse(str(_manuscript(tmp_path, suffix, body)), 0)
    result = result[0] if isinstance(result, tuple) else result

    assert len(result["_debug"]["extract"]["possible_citations"]) == 1


@pytest.mark.parametrize("power, raised", [("τ²", "3"), ("900 ft²", "3"), ("χ²", ",3")])
def test_a_typed_power_never_joins_the_formatted_citation_after_it(tmp_path, power, raised):
    body = [
        "Hypertension is common in rural adults.¹",
        "Salt raises blood pressure.²",
        _run(f"Heterogeneity was summarised by {power}") + _run(raised, sup=True) + _run(" overall."),
        "Surgery lowers weight.⁴",
    ]
    result = parse_manuscript.parse(str(_manuscript(tmp_path, ".docx", body)), 0)
    result = result[0] if isinstance(result, tuple) else result

    assert _cited(result) == [[1], [2], [3], [4]]


@pytest.mark.parametrize("suffix", [".docx", ".pdf"])
@pytest.mark.parametrize("title", ["Anna Rossi¹", "Background¹", "Vitamin B12² and outcomes",
                                   "Methods and area in m²"])
def test_a_heading_or_a_lone_author_line_is_not_a_claim(tmp_path, suffix, title):
    body = [title, *_BODY]
    result = parse_manuscript.parse(str(_manuscript(tmp_path, suffix, body)), 0)
    result = result[0] if isinstance(result, tuple) else result

    assert _cited(result) == [[1], [2], [3], [4]]
    if title[-1] == "¹":
        # Left as text, but not without a trace: it may have been a citation.
        assert [(row["marker_raw"], row["context"].replace("\xa0", " "))
                for row in result["_debug"]["suppressed_markers"]
                if row["reason"] == "raised_on_title_line"] == [("¹", title)]


@pytest.mark.parametrize("text, marked", [
    ("Levels of interferon γ² were raised.", "γ⟦SUP:2⟧ were"),
    ("TGF β³ signalling was lost.", "β⟦SUP:3⟧ signalling"),
    ("The trial ¹showed benefit.", "⟦SUP:1⟧showed"),
    ("A word <sup>1</sup>Next one followed.", "⟦SUP:1⟧Next"),
])
def test_a_citation_after_a_greek_name_or_before_a_word_is_read(text, marked):
    assert marked in superscript.read_typed(superscript.convert(text)[0])


def test_a_very_long_line_is_read_in_linear_time():
    line = "Salt raises pressure¹² by 5² units at 10⁶ cells of 24 kg/m² as shown.⁴⁻⁶ " * 3000

    started = time.perf_counter()
    read = superscript.read_typed(line)

    assert time.perf_counter() - started < 15  # quadratic took minutes
    assert read.count("⟦SUP:4-6⟧") == 3000


_POWERS = [
    "Energy scales as mc² in this model [1].",
    "The index is weight divided by height² in metres [2, 3].",
    "Volume grows as radius³ [4].",
]


def _parsed(tmp_path, suffix, body):
    result = parse_manuscript.parse(str(_manuscript(tmp_path, suffix, body)), 0)
    return result[0] if isinstance(result, tuple) else result


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx", ".pdf"])
def test_a_raised_square_in_a_bracket_document_is_a_power(tmp_path, suffix):
    result = _parsed(tmp_path, suffix, _POWERS)

    assert _cited(result) == [[1], [2, 3], [4]]
    text = " ".join(claim["sentence"] for claim in result["claims"])
    assert "mc²" in text and "height²" in text and "radius³" in text


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx"])
@pytest.mark.parametrize("extra, numbers", [
    ("Salt raises pressure.⁵", [5]),
    ("Salt raises pressure.¹", [1]),
    ("Salt raises pressure.²,³", [2, 3]),
])
def test_another_raised_citation_keeps_the_squares_cited(tmp_path, suffix, extra, numbers):
    refs = [*_REFS, "5. Fox G, Gale H. Salt and pressure. BMJ. 2019;364:k201."]
    body = ["Salt matters [1].", "The signal fell, as shown², in adults.", extra]
    result = parse_manuscript.parse(str(_manuscript(tmp_path, suffix, body, refs)), 0)[0]

    assert [2] in _cited(result) and numbers in _cited(result)


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx"])
@pytest.mark.parametrize("bracket", ["", " [95% CI 0.2-0.9]", " [2019]", " in [0, 1]"])
def test_without_bracket_citations_the_squares_stay_citations(tmp_path, suffix, bracket):
    body = [f"The signal fell, as shown², in adults{bracket}.", "Trials agree.³"]

    assert _cited(_parsed(tmp_path, suffix, body)) == [[2], [3]]


def test_bracket_labels_of_the_reference_list_are_not_bracket_citations(tmp_path):
    refs = [f"[{n}] {entry[3:]}" for n, entry in enumerate(_REFS, 1)]
    body = ["The signal fell, as shown², in adults.", "Trials agree.³"]
    result = parse_manuscript.parse(str(_manuscript(tmp_path, ".txt", body, refs)), 0)[0]

    assert _cited(result) == [[2], [3]]


def test_a_square_raised_by_formatting_stays_a_citation(tmp_path):
    body = ["Salt matters [1].",
            _run("The signal fell, as shown") + _run("2", sup=True) + _run(" in adults.")]

    assert [2] in _cited(_parsed(tmp_path, ".docx", body))


def test_brackets_are_looked_for_in_linear_time():
    line = "[1] x\n" + " " * 100_000 + "height² " * 3000 + "[" * 100_000

    started = time.perf_counter()
    superscript.read_typed(superscript.convert(line, manuscript=True)[0])

    assert time.perf_counter() - started < 15


_AY_REFS = [
    "Alfaro, J. M. (2015). Screening for hypertension. Journal of Hypertension, 29, 180-186.",
    "Castro, L. (2017). Statins in primary prevention. Lancet, 389, 120-129.",
]


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx"])
@pytest.mark.parametrize("body", [
    ["Energy scales as mc² in this model (Alfaro, 2015).",
     "Weight divided by height² in metres (Castro, 2017)."],
    ["Energy scales as mc² in this model (Alfaro, 2015).",
     "Statins prevent events (Castro, 2017)."],
    ["Alfaro (2015) scaled energy as mc² in this model.",
     "Castro (2017) divided weight by height³ in metres."],
])
def test_a_typed_square_keeps_an_author_year_document_author_year(tmp_path, suffix, body):
    result = parse_manuscript.parse(str(_manuscript(tmp_path, suffix, body, _AY_REFS)), 0)[0]

    assert result["manuscript"]["citation_mode"] == "author-year"
    assert len(result["claims"]) == 2
    text = " ".join(claim["sentence"] for claim in result["claims"])
    assert "mc²" in text and "SUP" not in text and "[2]" not in text


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx"])
@pytest.mark.parametrize("body, numbers", [
    # A year on its own is not an author-year citation.
    (["The law was revised (2015).", "In adults (2017) it fell, as shown².", "Trials agree.³"],
     [[2], [3]]),
    # A raised-number document may name a work in its prose.
    (["The score of (Alfaro, 2015) is high in adults.¹", "The signal fell, as shown².",
      "Trials agree.³"], [[1], [2], [3]]),
    (["The score of (Alfaro, 2015) is high in adults.", "The signal fell, as shown².",
      "Trials agree.³"], [[2], [3]]),
])
def test_a_raised_number_document_keeps_its_citations_beside_a_year(tmp_path, suffix, body, numbers):
    assert _cited(_parsed(tmp_path, suffix, body)) == numbers


def test_another_raised_citation_in_an_author_year_body_changes_nothing():
    text = "Energy as mc² (Alfaro, 2015) and (Castro, 2017) agree.⁵"

    assert superscript.read_typed(text).count("⟦SUP:") == 2


def test_author_year_citations_are_looked_for_in_linear_time():
    line = "Alfaro (2015) gave mc² and (Castro, 2017) gave height³ here. " * 3000

    started = time.perf_counter()
    read = superscript.read_typed(superscript.convert(line, manuscript=True)[0])

    assert time.perf_counter() - started < 15
    assert read == line


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx"])
@pytest.mark.parametrize("first", [
    # One bracket in the prose of a raised-number document is not its citation style.
    "Scores lay in the interval [1, 5] throughout.",
    "Sleep is known to matter (see panel [2] of the figure).",
])
def test_fewer_brackets_than_squares_keep_the_squares_cited(tmp_path, suffix, first):
    body = [first, "Diet matters².", "Exercise helps³."]
    cited = _cited(_parsed(tmp_path, suffix, body))

    assert cited[-2:] == [[2], [3]]


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx"])
@pytest.mark.parametrize("mark", [".²", ",²", ";²"])
def test_a_square_after_punctuation_is_still_a_citation(tmp_path, suffix, mark):
    body = ["Sleep improves memory [1].", f"The fit was good{mark}", "Diet matters [2].",
            "Exercise helps [3]."]

    assert _cited(_parsed(tmp_path, suffix, body)) == [[1], [2], [2], [3]]


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx"])
def test_a_square_after_a_digit_is_read_as_before_beside_a_power(tmp_path, suffix):
    body = ["Sleep improves memory [1].", "Tumours expressing HER2² responded.",
            "Energy scales as mc² here.", "Diet matters [2].", "Exercise helps [3]."]
    result = _parsed(tmp_path, suffix, body)

    assert _cited(result) == [[1], [2], [2], [3]]


@pytest.mark.parametrize("text, kept", [
    ("Energy as (mc)² holds [1].", True),
    ("Energy as mc² and height² and radius³ holds [1-3].", False),  # one citation, not three
    ("Energy as mc² holds (Alfaro, 2015).", True),
    ("Energy as mc² and height² holds (Alfaro, 2015).", False),
    ("The fit was good.² It holds [1] and [2].", False),
])
def test_squares_stay_powers_only_with_as_many_citations_of_another_style(text, kept):
    assert ("⟦SUP:" not in superscript.read_typed(text)) == kept
