#!/usr/bin/env python3
# tests/test_parse_one_citation_style.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A paper that cites with brackets does not cite with raised numbers too."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from tests._bootstrap import *  # noqa: F401,F403
from tests.test_parse_linked_raised_numbers import _field
from tests.test_parse_typed_superscript import _docx, _pdf, _run

from core.infra.db.parse import manuscript_extraction
from core.parse import parse_manuscript
from core.parse.citation_schemes import numeric

_SUPS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_WORDS = ("cough fever pain sleep weight stress memory vision hearing balance mood appetite "
          "breathing walking speech skin bone heart liver kidney").split()


def _up(number):
    return "".join(_SUPS[int(d)] for d in str(number))


def _refs(count):
    return [f"{n}. Author{chr(65 + n % 26)}{chr(97 + n // 26)} JM, Benson K. Study number {n} of "
            f"health in adults. J Test. {1980 + n};29(3):180-186." for n in range(1, count + 1)]


def _cites(numbers, mark="[{}]"):
    return [f"The {_WORDS[i % len(_WORDS)]} score improved in the adults we followed "
            f"{mark.format(n)}." if mark else
            f"The {_WORDS[i % len(_WORDS)]} score improved in the adults we followed.{_up(n)}"
            for i, n in enumerate(numbers)]


_NOTES = ["The effect was larger in the treated group.¹",
          "We registered the protocol with the Trial Registry² before enrolment."]


def _parse(tmp_path, body, refs=10, suffix=".txt"):
    paragraphs = ["A review of health", "Introduction", *body, "References",
                  *(_refs(refs) if isinstance(refs, int) else refs)]
    path = tmp_path / f"m{suffix}"
    if suffix == ".docx":
        _docx(path, paragraphs)
    elif suffix == ".pdf":
        _pdf(path, paragraphs)
    elif suffix == ".html":
        at = paragraphs.index("References")
        rows = "".join(f"<li>{row.split('. ', 1)[1]}</li>" for row in paragraphs[at + 1:])
        text = "".join(f"<p>{p}</p>" for p in paragraphs[2:at])
        for n, raised in enumerate(_SUPS):
            text = text.replace(raised, f"<sup>{n}</sup>")
        path.write_text(
            f"<html><head><meta charset='utf-8'></head><body><article><h1>A review of health</h1>"
            f"<h2>Introduction</h2>{text}<h2>References</h2><ol>{rows}</ol></article></body></html>",
            encoding="utf-8")
    else:
        path.write_text("\n\n".join(paragraphs), encoding="utf-8")
    result = parse_manuscript.parse(str(path), 0)
    result = result[0] if isinstance(result, tuple) else result
    cited = [claim["marker_numbers"] for claim in result["claims"]]
    unread = result["_debug"]["extract"].get("raised_not_read", [])
    return cited, unread, result


@pytest.mark.parametrize("suffix", [".txt", ".md", ".docx", ".pdf", ".html"])
@pytest.mark.parametrize("mark", ["[{}]", "({})"])
def test_the_footnotes_of_a_bracket_paper_are_not_citations(tmp_path, suffix, mark):
    cited, unread, result = _parse(
        tmp_path, _cites(range(1, 11), mark) + _NOTES, suffix=suffix)

    assert cited == [[n] for n in range(1, 11)]
    assert len(unread) == 2 and unread[0].endswith("group.¹") and "Registry²" in unread[1]
    records = [r for r in result["_debug"]["suppressed_markers"]
               if r["reason"] == "raised_in_bracket_style"]
    assert [r["marker_raw"] for r in records] == ["¹", "²"]


def test_the_other_citations_of_the_sentence_stay(tmp_path):
    body = _cites(range(1, 11)) + ["We used the Trial Registry¹ for every enrolment [3]."]

    cited, unread, result = _parse(tmp_path, body)

    assert cited == [[n] for n in range(1, 11)] + [[3]]
    assert result["claims"][-1]["sentence"] == "We used the Trial Registry¹ for every enrolment [3]."
    assert len(unread) == 1


def test_a_source_cited_only_by_a_raised_number_stays(tmp_path):
    body = _cites([*range(1, 9), 10, 11, 12]) + ["The registry was open to every adult.⁹"] + _NOTES[:1]

    cited, unread, _ = _parse(tmp_path, body, refs=12)

    assert [9] in cited and [1] in cited[:1] and len(unread) == 1


def test_a_few_raised_numbers_in_thirty_brackets_are_notes(tmp_path):
    body = _cites(range(1, 31)) + _cites(range(1, 9), "")

    cited, unread, _ = _parse(tmp_path, body, refs=30)

    assert cited == [[n] for n in range(1, 31)] and len(unread) == 8


@pytest.mark.parametrize("body,refs", [
    # half and half
    (_cites(range(1, 9)) + _cites(range(1, 9), ""), 10),
    # raised style, with bracketed equation numbers, years, doses and "(n)" lists
    (_cites(range(1, 21), "")
     + [f"The model of equation [{n}] was fitted to the data." for n in range(1, 4)]
     + ["The trial ran in [2011] with a dose of 5 mg (2) per day.",
        "We measured (1) age, (2) weight, and (3) height."], 20),
    # raised style, few references, many "(n)" equations
    (_cites(range(1, 9), "")
     + [f"The balance of the system follows from relation ({n}) as shown." for n in range(1, 31)],
     8),
    # a list too short to tell citations from steps and counts
    (_cites(range(1, 10)) + _NOTES[:1], 9),
    # raised style, the brackets cite as widely as it does
    (_cites(range(1, 9), "") + _cites([1, 2] * 12), 8),
    # raised style, few citations: the parentheses count things
    (_cites([1, 2, 3], "") + ["Grades were I (5), II (7), III (9), IV (11) and V (2).",
                              "Sites were Rome (10), Milan (6), Turin (4), Bari (8) and Pisa (1)."], 12),
    # raised style, few citations: the brackets number the steps
    (_cites([1, 2], "") + ["The work was split into [1] screening, [2] consent, [3] treatment, "
                           "[4] visits, [5] follow-up and [6] analysis."], 20),
    # the same steps, all over a short list
    (_cites([1, 2], "") + ["The work was split into [1] screening, [2] consent, [3] treatment, "
                           "[4] visits, [5] follow-up and [6] analysis."], 6),
    # a few brackets cite, and the equations in parentheses cover the list
    (_cites([7, 2, 11, 1] * 3) + [f"The balance of the system follows from relation ({n}) as shown."
                                  for n in range(1, 13)]
     + ["Only one study looked at sleep.⁵"], 12),
])
def test_in_doubt_the_raised_numbers_stay_citations(tmp_path, body, refs):
    _, unread, result = _parse(tmp_path, body, refs=refs)

    assert unread == []
    assert not [r for r in result["_debug"]["suppressed_markers"]
                if r["reason"] == "raised_in_bracket_style"]


@pytest.mark.parametrize("raised,numbers", [("¹⁻³", [1, 2, 3]), ("¹,²", [1, 2])])
def test_a_range_or_a_list_of_raised_numbers_stays_a_citation(tmp_path, raised, numbers):
    body = _cites(range(1, 11)) + [f"The effect was larger in the treated group.{raised}"]

    cited, unread, _ = _parse(tmp_path, body)

    assert cited == [[n] for n in range(1, 11)] + [numbers] and unread == []


def test_two_raised_ranges_outlast_twenty_parenthesised_numbers(tmp_path):
    body = (["Many trials agree on this point.¹⁻³", "Later work confirmed it in adults.⁴⁻⁶"]
            + _cites(range(1, 21), "({})"))

    cited, unread, _ = _parse(tmp_path, body, refs=40)

    assert cited[:2] == [[1, 2, 3], [4, 5, 6]] and unread == []


def test_a_list_that_is_mostly_uncited_is_still_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("CITATION_VERIFIER_ALLOW_LOST_MARKERS", raising=False)

    with pytest.raises(ValueError, match="CITATION_VERIFIER_ALLOW_LOST_MARKERS"):
        _parse(tmp_path, _cites([1]), refs=40)


@pytest.mark.parametrize("sentence", ["Mutations of HER2² are common in these adults.",
                                      "Adults of 65⁷-year cohorts were enrolled."])
def test_a_raised_number_after_a_digit_has_its_own_rule(tmp_path, sentence):
    _, unread, result = _parse(tmp_path, _cites(range(1, 11)) + [sentence])

    assert unread == []
    assert not [r for r in result["_debug"]["suppressed_markers"]
                if r["reason"] == "raised_in_bracket_style"]


@pytest.mark.parametrize("state", ["new", "linked"])
def test_a_reading_of_a_raised_number_paper_is_never_touched(state):
    from core.parse import raised_style

    sentences = [s.replace("¹", "⟦SUP:1⟧") for s in _cites(range(1, 11)) + _NOTES[:1]]
    references = [{"id": f"r{n}", "ref_number": n} for n in range(1, 11)]
    token = raised_style.STATE.set(state)
    try:
        extra = numeric.build(sentences, references, 0, "m")[3]
    finally:
        raised_style.STATE.reset(token)

    assert "extract" not in extra
    assert numeric.build(sentences, references, 0, "m")[3]["extract"]["raised_not_read"]


def test_a_linked_raised_number_of_a_bracket_paper_stays(tmp_path):
    linked = _run("The effect was larger in the treated group.") + _field(1)

    cited, unread, _ = _parse(tmp_path, _cites(range(1, 11)) + [linked], suffix=".docx")

    assert cited == [[n] for n in range(1, 11)] + [[1]] and unread == []


def test_author_affiliations_are_no_citations_either_way(tmp_path):
    body = ["John Smith¹, Mary Jones² and Anna Rossi¹"] + _cites(range(1, 11))

    cited, unread, _ = _parse(tmp_path, body)

    assert cited == [[n] for n in range(1, 11)] and len(unread) == 3


def test_an_author_year_paper_is_left_alone(tmp_path):
    body = [f"The score improved in adults (Autor{c}, 2001)." for c in "abcdefg"] + _NOTES
    refs = [f"Autor{c}, J. (2001). A study of health. Journal of Tests, 1(1), 1-2." for c in "abcdefg"]

    _, unread, result = _parse(tmp_path, body, refs=refs)

    assert result["manuscript"]["citation_mode"] == "author-year" and unread == []


def test_each_chapter_is_judged_on_its_own_list():
    sentences = _cites([*range(1, 11)] * 2) + _NOTES[:1] + _cites([1, 2], "") + _NOTES
    scopes = ["one"] * 21 + ["two"] * 2 + [None] * 2
    for n, raised in enumerate(_SUPS):  # as the extractors mark them
        sentences = [s.replace(raised, f"⟦SUP:{n}⟧") for s in sentences]
    rows = {n: {"ref_id": f"r{n}", "ref_number": n} for n in range(1, 11)}
    references = [{"id": f"r{n}", "ref_number": n} for n in range(1, 11)]

    _, _, _, extra = numeric.build(
        sentences, references, 0, "m", scoped_context={
            "sentence_scopes": scopes, "references_by_scope": {"one": rows, "two": rows}})

    # Chapter one's note goes; chapter two cites only by raised numbers, and a
    # sentence whose chapter is unknown is left as it was.
    assert [r["sentence_index"] for r in extra["suppressed_markers"]
            if r["reason"] == "raised_in_bracket_style"] == [21]


def test_the_quote_prints_the_other_raised_numbers_of_the_sentence(tmp_path):
    _, unread, _ = _parse(
        tmp_path, _cites(range(1, 11)) + ["The adults of the registry¹ and the ward² were alike."])

    assert len(unread) == 2 and all("[" not in quote for quote in unread)
    assert "registry¹ and the ward²" in unread[0]


def test_the_reader_is_told_and_the_quotes_are_stored(tmp_path):
    from core.gui.analysis import activity_text
    from core.parse.citation_schemes._one_style import warning_text

    text = warning_text(["a¹", "b²", "c³", "d⁴"])
    assert text.startswith("raised numbers not read as citations: 4.") and '"c³"' in text
    assert "d⁴" not in text and "1 more" in text
    shown = []
    activity_text._announce_credential_rejected(
        "[Parse] WARNING: " + text, {"parse_raised_not_read": "{count} raised"},
        lambda message, _ms: shown.append(message))
    assert shown == ["4 raised"]
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE manuscript_extraction(singleton, format, citation_mode, "
                 "parser_version, ocr, ocr_method, pdf_structure_flags_json)")
    manuscript_extraction.replace_manuscript_extraction(
        conn, {"format": "txt", "citation_mode": "numeric", "parser_version": "1", "ocr": False,
               "ocr_method": None},
        {"raised_not_read": ["group.¹"]})
    stored = manuscript_extraction.read_manuscript_extraction(conn)
    assert stored["raised_not_read"] == ["group.¹"] and stored["pdf_structure_flags"] == []
    for folder, key in (("core/gui", "parse_raised_not_read"),
                        ("core/report/human", "summary.raised_not_read")):
        for language in ("en", "it"):
            locale = json.loads((Path(ROOT) / folder / "assets/locales" / f"{language}.json")
                                .read_text(encoding="utf-8"))
            assert key in json.dumps(locale)
