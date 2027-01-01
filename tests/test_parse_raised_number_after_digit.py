# tests/test_parse_raised_number_after_digit.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A number raised after a digit that cannot be a citation is read as an exponent.

"A grid of 5² points" in a manuscript that cites with brackets became a claim
checked against reference 2.
"""

import re

import pytest

from tests._bootstrap import *  # noqa: F401,F403
from tests.test_parse_typed_superscript import _docx, _manuscript, _run

from core.parse import parse_manuscript

_REFS = [
    f"{n}. Author{chr(64 + n)} JM, Benson K. Study number {chr(64 + n)} of blood pressure in adults. "
    f"J Hum Hypertens. {2010 + n};29(3):180-186."
    for n in range(1, 8)
]
_TOPICS = ["Hypertension is common", "Salt raises pressure", "Statins prevent events",
           "Surgery lowers weight", "Exercise helps sleep", "Smoking harms lungs",
           "Alcohol harms the liver"]


def _cites(marks):
    return [f"{topic} in adults{mark}." for topic, mark in zip(_TOPICS, marks)]


def _parse(tmp_path, suffix, body):
    result = parse_manuscript.parse(str(_manuscript(tmp_path, suffix, body, _REFS)), 0)
    result = result[0] if isinstance(result, tuple) else result
    cited = [claim["marker_numbers"] for claim in result["claims"]]
    reasons = [row["reason"] for row in result["_debug"]["suppressed_markers"]
               if row["reason"].startswith("exponent_")]
    text = " ".join(claim["sentence"] for claim in result["claims"])
    return cited, reasons, text


_SUPS = ["¹", "²", "³", "⁴", "⁵", "⁶", "⁷"]
_ONE_EACH = [[n] for n in range(1, 8)]


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx", ".pdf"])
def test_a_document_that_cites_with_brackets_has_exponents_after_digits(tmp_path, suffix):
    body = _cites([f" [{n}]" for n in range(1, 8)])
    body.insert(3, "The model used a grid of 5² points for every adult.")

    cited, reasons, _ = _parse(tmp_path, suffix, body)

    assert cited == _ONE_EACH
    assert reasons == ["exponent_bracket_style"]


_LONG = [
    f"{n}. Author{chr(65 + n // 26)}{chr(65 + n % 26)} JM, Benson K. Study {n} of blood "
    f"pressure in adults. J Hum Hypertens. {1960 + n};29(3):180-186."
    for n in range(1, 56)
]
_CITED = list(range(1, 56))
_PLAIN = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def _with_brackets(tmp_path, sentence, suffix=".docx"):
    """The numbers cited, and the reasons, with *sentence* in a bracket document.

    In Word the number is formatted as superscript, which is read as a marker
    wherever it stands; a typed "²" is left as text in many of these places."""
    body = [f"Topic {n} was studied in adults [{n}]." for n in range(1, 9)]
    # Short lines: the PDF of the test does not wrap them.
    body += [f"Also seen [{', '.join(map(str, range(n, min(n + 8, 56))))}]."
             for n in range(9, 56, 8)]
    body.insert(3, sentence)
    if suffix == ".docx":
        runs = ["".join(
            _run(part.translate(_PLAIN), sup=i % 2 == 1)
            for i, part in enumerate(re.split("([⁰¹²³⁴⁵⁶⁷⁸⁹]+)", line)) if part)
            for line in body]
        path = tmp_path / "m.docx"
        _docx(path, [_run("Review"), *runs, _run("References"), *map(_run, _LONG)])
    else:
        path = _manuscript(tmp_path, suffix, body, _LONG)
    result = parse_manuscript.parse(str(path), 0)
    result = result[0] if isinstance(result, tuple) else result
    reasons = [row["reason"] for row in result["_debug"]["suppressed_markers"]
               if row["reason"].startswith("exponent_")]
    return [n for claim in result["claims"] for n in claim["marker_numbers"]], reasons


@pytest.mark.parametrize("sentence", [
    "The images were resized to 512² pixels.",
    "A batch of 32 × 224² inputs was used.",
    "The noise was drawn from N(0, 3²) for every adult.",
    "Each pixel takes 2⁸ = 256 values.",
    "The cost grows as O(10¹⁴) operations.",
    "The space holds 5⁵⁰ = 8.8 × 10³⁴ states.",
    "The sum 6⁵ − 1 was used.",
    "A volume of 3 × 6⁵ voxels was used.",
    "The cost is O(n 6⁵) operations.",
    # A limit: an odd number cubed reads as a cube, note or not.
    "Adults in the study were aged 65³ and over.",
])
def test_a_plausible_power_is_an_exponent_in_a_bracket_document(tmp_path, sentence):
    numbers, reasons = _with_brackets(tmp_path, sentence)

    assert reasons == ["exponent_bracket_style"]
    assert numbers == _CITED


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx", ".pdf"])
def test_an_implausible_power_stays_a_citation_in_a_bracket_document(tmp_path, suffix):
    numbers, reasons = _with_brackets(tmp_path, "Adults were aged 65⁷ and over.", suffix)

    assert reasons == []
    assert numbers == [1, 2, 3, 7, *_CITED[3:]]


@pytest.mark.parametrize("sentence", [
    "Adults of 65⁷-year cohorts were enrolled.",
    "The dose was 40⁷/day for these adults.",
    "The hazard ratio was 1·5⁷ in these adults.",
    "The sample was n = 65⁷ in that survey.",
])
def test_a_sign_of_ordinary_prose_makes_no_power(tmp_path, sentence):
    numbers, reasons = _with_brackets(tmp_path, sentence)

    assert reasons == []
    assert numbers.count(7) == 2


@pytest.mark.parametrize("suffix", [".txt", ".docx", ".pdf"])
@pytest.mark.parametrize("sentence, number", [
    ("Adults were aged 65⁷ and over.", 7),
    ("A grid of 5² points was used for these adults.", 2),
])
def test_without_brackets_a_number_after_a_digit_stays_a_citation(
        tmp_path, suffix, sentence, number):
    body = [sentence, *_cites(_SUPS)]

    cited, reasons, _ = _parse(tmp_path, suffix, body)

    assert reasons == []
    assert cited == [[number], *_ONE_EACH]


@pytest.mark.parametrize("sentence", [
    # The end of a name or of an identifier, a year, and a range.
    "Mutations of HER2² are common in these adults.",
    "The guideline was revised in 2019² for these adults.",
    "Many adults were admitted with COVID-19² in spring.",
    "Figure 1. Expression of PD-L1² in tumour samples of adults.",
    "Many adults were admitted in week 12²⁻³ of spring.",
    # The only citation of its reference.
    "Pressure was measured in week 12².",
])
def test_in_a_bracket_document_doubt_keeps_the_citation(tmp_path, sentence):
    cites = _cites([f" [{n}]" for n in range(1, 8)])
    if sentence.endswith("12²."):
        del cites[1]

    cited, reasons, _ = _parse(tmp_path, ".txt", [sentence, *cites])

    assert reasons == []
    assert 2 in cited[0]


_MANY = _LONG[:12]


def _typed(*numbers):
    return [f"Topic {chr(64 + n)} was studied in adults{_raised(n)}." for n in numbers]


def _raised(number):
    return str(number).translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹"))


def _rest(tmp_path, suffix, body, nrefs=12):
    result = parse_manuscript.parse(str(_manuscript(tmp_path, suffix, body, _MANY[:nrefs])), 0)
    result = result[0] if isinstance(result, tuple) else result
    reasons = [row["reason"] for row in result["_debug"]["suppressed_markers"]
               if row["reason"].startswith("exponent_")]
    return [n for claim in result["claims"] for n in claim["marker_numbers"]], reasons


@pytest.mark.parametrize("brackets", [
    [f"The value follows from equation [{n}] for every adult." for n in range(1, 7)],
    [f"Item [{n}] of the questionnaire asked about sleep." for n in range(1, 7)],
    [f"The survey of [{2010 + n}] covered every adult." for n in range(1, 7)],
])
def test_brackets_that_cite_nothing_do_not_make_a_bracket_style(tmp_path, brackets):
    body = [*brackets, *_typed(1, 2), "A grid of 5² points was used for these adults."]

    _, reasons = _rest(tmp_path, ".txt", body, 6)

    assert "exponent_bracket_style" not in reasons
