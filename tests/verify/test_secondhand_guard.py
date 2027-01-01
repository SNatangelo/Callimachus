# tests/verify/test_secondhand_guard.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What a page reported by the agent must pass before it is shown."""

from __future__ import annotations

import time

import pytest

from core.report.markdown.secondhand import render_secondhand
from core.verify.secondhand.guard import _with_whole_words, check_finding, names_source, shares_terms

REF = {
    "id": "r1", "title": "Sleep loss and glucose control", "first_author": "Rossi",
    "year": "2014", "doi": "10.1000/sleep.14", "raw_entry": "Rossi M. Sleep loss and glucose control. 2014.",
}
CLAIMS = [
    {"id": "c1", "sentence": "Sleep restriction impairs glucose tolerance in healthy adults."},
    {"id": "c2", "sentence": "Coffee consumption lowers mortality."},
]
QUOTE = "Rossi and colleagues found that restricting sleep impaired glucose tolerance"
PAGE = f"<html><body><p>A review.</p><p>{QUOTE} (Rossi, 2014).</p></body></html>"


def _response(body=PAGE, **changes):
    return {
        "status": 200, "body": body.encode("utf-8"), "content_type": "text/html; charset=utf-8",
        "challenge_markers": [], **changes,
    }


def _check(response, *, quote=QUOTE, url="https://example.org/review", ref=REF, claims=CLAIMS):
    return check_finding(
        {"claim_ids": [c["id"] for c in claims], "url": url, "stance": "supports", "quote": quote}, order=0, ref=ref, claims=claims,
        fetch_page=lambda _url: response,
    )


def test_a_checked_page_is_recorded_only_for_the_claim_it_concerns():
    rows = _check(_response())
    assert [(row["claim_id"], row["guard_result"]) for row in rows] == [("c1", "accepted")]
    assert len(rows[0]["page_sha256"]) == 64


@pytest.mark.parametrize("response", [
    None,
    {"status": None, "body": b"", "content_type": None, "url": None},
    _response(status=404),
    _response(challenge_markers=["captcha"]),
    _response(body="%PDF-1.7 binary", content_type="application/pdf"),
])
def test_a_page_the_program_cannot_read_is_never_taken_on_trust(response):
    rows = _check(response)
    assert [(row["claim_id"], row["guard_result"], row["page_sha256"]) for row in rows] == [
        (None, "page_unavailable", None),
    ]


def test_a_quote_that_is_not_on_the_page_is_refused():
    rows = _check(_response(), quote="Rossi proved that glucose tolerance always collapses")
    assert [(row["claim_id"], row["guard_result"]) for row in rows] == [(None, "quote_not_on_page")]


@pytest.mark.parametrize("printed, shown", [
    ("impaired glu- cose tolerance", "impaired glucose tolerance"),
    ("impaired Glu\u2010\n  cose toler- ance", "impaired Glucose tolerance"),
    ("impaired pre- and post- treatment glucose tolerance", None),
    ("impaired long- term glucose tolerance", None),  # the page also prints "long-term"
    ("impaired glucose tolerance in T- cell and Kaplan- Meier studies", None),
    ("impaired well- known, state-of-the- art glucose tolerance by 5- fold", None),
    ("impaired glucose x- \u00bdy tolerance", None),
])
def test_a_word_broken_at_the_end_of_a_line_is_shown_whole(printed, shown):
    page = (f"<html><body><p>A long\u2011term review of glucose tolerance, not longterm.</p>"
            f"<p>Rossi (2014) saw {printed}.</p></body></html>")
    rows = _check(_response(body=page), quote=printed)
    assert [(row["guard_result"], row["quote"]) for row in rows] == [("accepted", shown or printed)]


@pytest.mark.parametrize("reported, shown", [
    ("tolerance to glucose fell", "tolerance to glucose fell"),
    ("toler- ance to glu- cose fell", "toler- ance to glu- cose fell"),
])
def test_a_page_that_prints_a_word_only_broken_is_read_with_the_reported_passage(reported, shown):
    page = "<html><body><p>Rossi (2014): toler- ance to glu- cose fell.</p></body></html>"
    assert [(row["claim_id"], row["quote"]) for row in _check(_response(body=page), quote=reported)] == [("c1", shown)]


def test_a_long_passage_of_broken_words_is_read_quickly():
    page = "word " * 100_000 + "ab- cd " * 8_000
    started = time.perf_counter()
    assert _with_whole_words("ab- cd " * 8_000, page, "abcd") == "abcd " * 8_000
    assert time.perf_counter() - started < 20


def test_a_page_echoing_its_own_address_does_not_count_as_quoting():
    url = "https://search.example.org/?q=" + QUOTE.replace(" ", "+")
    assert _check(_response(), url=url)[0]["guard_result"] == "quote_not_on_page"


def test_a_page_that_does_not_name_the_source_is_refused():
    quote = "restricting sleep impaired glucose tolerance"
    page = f"<html><body><p>Someone else wrote in 1999 that {quote}.</p></body></html>"
    assert _check(_response(page), quote=quote)[0]["guard_result"] == "page_not_about_source"


def test_a_quote_about_something_else_is_refused():
    page = PAGE.replace("A review.", "The weather in Turin was mild that whole winter.")
    rows = _check(_response(page), quote="The weather in Turin was mild that whole winter")
    assert [(row["claim_id"], row["guard_result"]) for row in rows] == [
        (None, "quote_unrelated_to_claim"),
    ]


@pytest.mark.parametrize(("page", "expected"), [
    ("See https://doi.org/10.1000/SLEEP.14 for the paper", True),
    ("the paper Sleep Loss and Glucose\nControl was discussed", True),
    ("as Rossi (2014) reports", True),
    ("as Rossi reports", False),
    ("a study of 2014", False),
])
def test_a_page_names_the_source_by_doi_title_or_author_and_year(page, expected):
    assert names_source(page, REF) is expected


def test_a_short_title_needs_its_author():
    ref = {"title": "Attention", "first_author": "Posner", "raw_entry": "Posner. Attention."}
    assert names_source("Attention is discussed here", ref) is False
    assert names_source("Attention, by Posner, is discussed here", ref) is True


@pytest.mark.parametrize("author, page, expected", [
    ("He K", "In 2015 the coach said he would train longer.", False),
    ("Long J", "A long season, 2015 included.", False),
    ("He K", "Deeper networks were trained by He and colleagues (2015).", True),
    ("He K", "HE ET AL. 2015 TRAINED DEEPER NETWORKS", True),
    ("He K", "he et al. 2015 trained deeper networks", True),
    ("boyd d", "As danah boyd wrote in 2015, networks shape publics.", True),
])
def test_a_word_spelled_as_the_surname_does_not_name_the_source(author, page, expected):
    # As Parse leaves it: the surname in lower case, the word also in the title.
    title = f"Deep nets as {author.split()[0].lower()} sees them"
    ref = {"id": "r", "title": title, "year": "2015", "ay_surname": author.split()[0].lower(),
           "raw_entry": f"{author}. {title}. 2015."}
    assert names_source(page, ref) is expected


def test_terms_match_across_inflections_and_ignore_empty_words():
    assert shares_terms("restricted sleeping reduces tolerance to glucose", CLAIMS[0]["sentence"])
    assert not shares_terms("These results would suggest several studies", "Several studies suggest these results")


def test_the_report_claims_no_more_than_the_guard_checked():
    ref = {"title": "Dropout: a simple way to prevent neural networks from overfitting",
           "first_author": "Srivastava", "year": "2014"}
    page = "Srivastava and Salakhutdinov (2014), Multimodal learning with deep Boltzmann machines."
    assert names_source(page, ref)  # another work: first author and year are enough
    row = {"claim_id": None, "ref_id": "r1", "url": "https://example.org/a",
           "guard_result": "quote_not_on_page"}
    report = "\n".join(render_secondhand([row], [], {"r1": {"ref_number": 1}}))
    assert "the page names the cited work" not in report
    assert "another work by the same author may share" in report
