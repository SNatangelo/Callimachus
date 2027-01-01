# tests/verify/test_secondhand_third_party.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A reported page must be by others, and its passage must report something."""

from __future__ import annotations

import pytest

from core.verify.secondhand.guard import check_finding, check_findings
from core.verify.secondhand.third_party import is_the_work

TITLE = "Sleep loss and glucose control"
REF = {
    "id": "r1", "title": TITLE, "ay_surname": "Rossi", "year": "2014",
    "raw_entry": f"Rossi MA, Bianchi L. {TITLE}. J Clin Endocrinol. 2014;99(2):45-57.",
}
SENTENCE = "Among shift workers, sleep restriction impairs glucose tolerance within a single week [3]."
CLAIMS = [{"id": "c1", "sentence": SENTENCE}]
FINDING = "restricting sleep impaired glucose tolerance in eleven young men"
REPORT = f"Rossi (2014) showed that {FINDING}."


def _check(html, quote=FINDING, *, ref=REF, claims=CLAIMS, url="https://example.org/page"):
    response = {"status": 200, "body": html.encode(), "content_type": "text/html; charset=utf-8"}
    rows = check_finding(
        {"claim_ids": [c["id"] for c in claims], "url": url, "stance": "supports", "quote": quote}, order=0, ref=ref, claims=claims,
        fetch_page=lambda _url: response,
    )
    return [row["guard_result"] for row in rows]


def _page(title="", heading="", head="", body=REPORT):
    return (
        f"<html><head><title>{title}</title>{head}</head><body><h1>{heading}</h1>"
        f"<p>Rossi, 2014. {TITLE}.</p><p>{body}</p></body></html>"
    )


@pytest.mark.parametrize("html", [
    _page(title=f"{TITLE} - PubMed"),
    _page(title=f"Rossi - 2014 - {TITLE} - Journal of Sleep - Wiley Online Library"),
    _page(title=f"(PDF) {TITLE} | Mario Rossi"),
    _page(title=f"{TITLE}. - Abstract - Europe PMC"),
    _page(title=f"{TITLE} | Annual Review of Psychology"),
    _page(title="Repository", heading=TITLE),
    *(f"<title>{title}</title><h1>{TITLE}</h1><p>{REPORT}</p>" for title in (
        f"Full text: {TITLE}", f"Original article: {TITLE} | The Journal", f"{TITLE} - Full text",
    )),
    _page(title="Repository", heading=f"Sleep loss &amp; glucose control"),
    # The citation leaves the subtitle out: the authors under the title tell.
    f"<h1><span>{TITLE}</span>: a randomised trial in adults</h1><p>Rossi MA, Bianchi L</p><p>{REPORT}</p>",
    _page(head=f'<meta name="citation_title" content="{TITLE}: a randomised trial in adults">'),
    _page(title=f"{TITLE} - Rivista italiana del sonno", heading=TITLE,
          head='<meta property="og:site_name" content="Rivista italiana del sonno">'),
    f"<title>{TITLE} - what we found</title><h1>{TITLE}</h1><p>Mario Rossi, Luca Bianchi</p><p>{REPORT}</p>",
    _page(head=f'<meta name="citation_title" content="{TITLE.upper()}">'),
    _page(head=f'<meta property="og:title" content="{TITLE}">'),
    # The manuscript misspells the title.
    _page(head='<meta name="citation_title" content="Sleep loss and glucose controls">'),
    # A copy without metadata: title, byline, abstract.
    f"<html><body><p>{TITLE}</p><p>M. A. Rossi, L. Bianchi</p><p>Abstract</p><p>{REPORT}</p></body></html>",
])
def test_the_works_own_page_is_not_a_page_by_others(html):
    assert _check(html) == ["page_not_about_source"]


@pytest.mark.parametrize(("ref", "head", "url"), [
    ({"doi": "10.1000/sleep.14"}, '<meta name="citation_doi" content="doi:10.1000/SLEEP.14">', None),
    ({"doi": "10.1000/sleep.14"}, '<meta name="dc.identifier" content="https://doi.org/10.1000/sleep.14">', None),
    ({"doi": "10.1000/sleep.14"}, '<link rel="canonical" href="https://j.example/doi/10.1000/sleep.14">', None),
    ({"doi": "10.1000/sleep.14"}, "", "https://j.example/doi/10.1000/sleep.14"),
    ({"pmid": "24000000"}, '<meta name="citation_pmid" content="24000000">', None),
    ({"pmid": "24000000"}, "", "https://pubmed.ncbi.nlm.nih.gov/24000000/"),
    ({"url": "https://j.example/sleep"}, "", "https://j.example/sleep/"),
])
def test_a_page_with_the_works_identifier_as_its_own_is_the_work(ref, head, url):
    html = _page(title="Another wording of the title", head=head)
    assert _check(html, ref={**REF, **ref}, url=url or "https://example.org/page") == ["page_not_about_source"]


@pytest.mark.parametrize("html", [
    _page(title=f"Review of “{TITLE}” - Sleep Weekly", heading=f"Review of “{TITLE}”"),
    _page(title=f"Book review: {TITLE} | The Reader"),
    _page(title=f"{TITLE}: a commentary | The Reader"),
    _page(title=f"Comment on: {TITLE}"),
    _page(title=f"What “{TITLE}” got wrong"),
    _page(title=f"{TITLE} revisited"),
    # The title with something added, by nobody the page says is the author.
    _page(title=f"New study: {TITLE} | Science Daily", heading="Lack of sleep raises diabetes risk"),
    _page(title=f"{TITLE} - what the new study means"),
    _page(title=f"{TITLE} – What It Means for You"),
    _page(title=f"{TITLE}: a summary for patients"),
    _page(title=f"{TITLE} | A Summary for Patients"),
    _page(title=f"{TITLE} - A Plain Language Summary"),
    *(f"<title>{title}</title><h1>{TITLE}</h1><p>{REPORT}</p>" for title in (
        f"{TITLE} - Wikipedia", f"Summary: {TITLE}", f"{TITLE} - what the new study means",
    )),
    _page(title=f"{TITLE} | Summary"),
    _page(title=f"Rossi 2014: {TITLE} - my notes"),
    _page(title=f"Letter to the editor: {TITLE}"),
    _page(title="Too little sleep raises blood sugar - Daily News", heading="Too little sleep raises blood sugar"),
    # A paper that cites the work, with identifiers of its own.
    _page(title="Shift work and diabetes",
          head='<meta name="citation_title" content="Shift work and diabetes">'
               '<meta name="citation_doi" content="10.1000/other.9">'
               '<meta name="citation_reference" content="citation_doi=10.1000/sleep.14">'),
])
def test_a_page_about_the_work_still_passes(html):
    assert _check(html, ref={**REF, "doi": "10.1000/sleep.14"}) == ["accepted"]


@pytest.mark.parametrize("quote", [
    SENTENCE,
    "Among shift workers, sleep restriction impairs glucose tolerance within a single week",
    f"As is known, {SENTENCE} More on this below.",
    "sleep restriction impairs glucose tolerance within a single week",
    "Among shift workers, sleep restriction worsens glucose tolerance within a single week",
])
def test_the_manuscripts_own_words_are_not_a_report_by_others(quote):
    html = f"<html><body><p>Rossi, 2014. {TITLE}.</p><p>{quote}</p></body></html>"
    assert _check(html, quote) != ["accepted"]


@pytest.mark.parametrize("copy", [
    SENTENCE, SENTENCE.replace(" [3]", "<sup>3</sup>"), SENTENCE.replace("Among shift", "AMONG\n shift"),
])
def test_a_page_that_prints_the_citing_sentence_is_a_copy_of_the_manuscript(copy):
    assert _check(_page(title="A preprint", body=f"{copy} {REPORT}")) == ["page_not_about_source"]


def test_every_sentence_citing_the_work_counts():
    """Also those not asked about, because Verify already settled them."""
    other = "Shift work disrupts the circadian clock of most hospital nurses (Rossi, 2014)."
    html = _page(title="A preprint", body=f"{other} {REPORT}")
    response = {"status": 200, "body": html.encode(), "content_type": "text/html"}
    rows = check_findings(
        [{"claim_ids": ["c1"], "url": "https://example.org/page", "stance": "supports", "quote": FINDING}],
        ref=REF, claims=CLAIMS, citing=[SENTENCE, other], fetch_page=lambda _url: response,
    )
    assert [row["guard_result"] for row in rows] == ["page_not_about_source"]


@pytest.mark.parametrize("sentence", [
    "Diabetes (Rossi 2014).", "Glucose tolerance [3].", "Sleep impairs glucose tolerance [3].",
    # Long, but said of anything.
    "This has also been shown in a large number of previous studies [3].",
])
def test_a_sentence_found_on_any_page_does_not_make_it_a_copy(sentence):
    html = _page(title="A review", body=(
        f"Diabetes aside, sleep impairs glucose tolerance slightly less in these volunteers. {sentence} {REPORT}"
    ))
    response = {"status": 200, "body": html.encode(), "content_type": "text/html"}
    quotes = [FINDING, "Diabetes aside, sleep impairs glucose tolerance slightly less in these volunteers"]
    rows = check_findings(
        [{"claim_ids": ["c1"], "url": "https://example.org/page", "stance": "supports", "quote": quote}
         for quote in quotes],
        ref=REF, claims=CLAIMS, citing=[sentence], fetch_page=lambda _url: response,
    )
    assert [row["guard_result"] for row in rows] == ["accepted", "accepted"]


def test_a_copy_in_a_script_without_spaces_is_still_a_copy():
    sentence = "睡眠制限は健康な成人の耐糖能を一週間以内に著しく低下させることが示されている。"
    html = _page(title="A preprint", body=f"{sentence} {REPORT}")
    claims = [*CLAIMS, {"id": "c2", "sentence": sentence}]
    assert _check(html, claims=claims) == ["page_not_about_source"]


@pytest.mark.parametrize("quote", [
    f"Rossi MA, Bianchi L. {TITLE}. J Clin Endocrinol. 2014;99(2):45-57.",
    f"Rossi, Maria A., and Luca Bianchi. “{TITLE}.” Journal of Clinical Endocrinology 99 (2014): 45–57.",
    f"3. Rossi MA. {TITLE}. Journal of clinical endocrinology 2014 [PubMed] [Google Scholar]",
    f"Rossi, M. (2014). {TITLE}. Available at https://doi.org/10.1000/sleep.14 (accessed 3 March 2020)",
    TITLE,
    f"{TITLE} (Rossi, 2014) is cited here",
])
def test_an_entry_of_a_reference_list_is_not_a_passage(quote):
    claims = [{"id": "c1", "sentence": "Sleep restriction impairs glucose tolerance."}]
    html = f"<html><body><p>Gardening.</p><p>{quote}</p></body></html>"
    assert _check(html, quote, claims=claims) == ["quote_unrelated_to_claim"]


@pytest.mark.parametrize("quote", [
    f"In “{TITLE}”, Rossi (2014) found that short nights impair tolerance",
    "Sleep loss impairs glucose control (Rossi, 2014)",
    "SLEEP LOSS IMPAIRS GLUCOSE CONTROL, ROSSI SAID IN 2014",
    "Restricting Sleep Impairs Glucose Tolerance, Rossi Finds in 2014",
    f"Rossi MA, Bianchi L. {TITLE}. 2014. This trial showed worse insulin sensitivity after five short nights",
])
def test_a_sentence_that_names_the_work_and_says_what_it_found_passes(quote):
    claims = [{"id": "c1", "sentence": "Sleep restriction impairs glucose tolerance."}]
    html = f"<html><body><p>Gardening.</p><p>{quote}.</p></body></html>"
    assert _check(html, quote, claims=claims) == ["accepted"]


@pytest.mark.parametrize(("quote", "result"), [
    ("stricting sleep impaired glucose toler", "quote_not_on_page"),
    ("restricting sleep impaired glucose toler", "quote_not_on_page"),
    ("stricting sleep impaired glucose tolerance", "quote_not_on_page"),
    ("restricting sleep impaired glucose tolerance", "accepted"),
    ("(2014) showed that restricting sleep impaired glucose tolerance", "accepted"),
])
def test_a_quote_starts_and_ends_with_whole_words(quote, result):
    assert _check(_page(title="A blog"), quote) == [result]


def test_a_script_without_spaces_has_no_word_boundaries_to_check():
    from core.verify.secondhand.guard import _quoted_on

    assert _quoted_on("研究は睡眠不足が耐糖能を低下させると示した", "睡眠不足が耐糖能を低下させる", "https://example.org/")


SUBTITLED = {
    "id": "r1", "title": "Sleep loss and glucose control: a randomized trial", "year": 2014,
    "ay_surname": "rossi",
    "raw_entry": "Rossi M. Sleep loss and glucose control: a randomized trial. J Sleep Res. 2014.",
}


@pytest.mark.parametrize("heading, own", [
    ("Sleep loss and glucose control - PubMed", True),
    ("Sleep loss and glucose control: a randomised controlled trial | Site", True),
    ("Sleep loss and glucose control: a randomized trial - Commentary", False),
    ("Sleep loss and glucose control: a commentary", False),
    ("Sleep loss and glucose control: a meta-analysis of cohort studies", False),
])
def test_another_subtitle_is_another_work(heading, own):
    html = f"<html><head><title>{heading}</title></head><body><p>Text.</p></body></html>"
    assert is_the_work("https://example.org/a", SUBTITLED, html, "Text.") is own


def test_an_accent_written_as_two_characters_is_the_same_letter():
    from core.verify.secondhand.guard import _quoted_on

    page = "Le sommeil alte\u0300re la tole\u0301rance au glucose."
    assert _quoted_on(page, "alt\u00e8re la tol\u00e9rance", "https://example.org/")
