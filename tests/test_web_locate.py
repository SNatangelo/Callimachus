# tests/test_web_locate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The standard_web document search: when it runs, what it admits, what it says.

Offline: the search service and the document hosts are fakes.
"""

import os
import time
import urllib.error
from unittest import mock

import fitz
import pytest

import core.fetch.service as fetch_mod
from core.app.runtime import credentials
from core.fetch import fetch_fulltext
from core.fetch.extraction import ocr
from core.fetch.fallbacks.web_locate import WebLocator, query_for
from core.fetch.storage.fetch_cache import FetchRunContext
from core.fetch.storage.fetch_web_locate_identity import web_located_identity
from core.infra.db.fetch_traces import validate_fetch_trace
from core.search import router

TITLE = "Dropout: A Simple Way to Prevent Neural Networks from Overfitting"
DOI = "10.5555/2627435.2670313"
PDF_URL = "https://people.example.edu/srivastava/dropout.pdf"
PAGE_URL = "https://blog.example.org/dropout"
PROSE = (
    "Deep networks with many parameters are powerful learning systems, but they adapt too "
    "closely to the training data. We describe a method that removes units at random while "
    "the network is trained, and we measure how it changes the error on held-out data. "
)
# The body of a whole paper: long, and dated by the works it cites.
PAPER = "".join(f"{PROSE}Earlier work agrees (Baldi, {1990 + index % 20}).\n" for index in range(60))
FRONT = f"{TITLE}\nNitish Srivastava, Geoffrey Hinton, Alex Krizhevsky\n"


def make_pdf(*pages):
    document = fitz.open()
    for text in pages:
        page = document.new_page()
        if text:
            page.insert_textbox(fitz.Rect(50, 50, 550, 790), text, fontsize=9)
    data = document.tobytes()
    document.close()
    return data


def paper(front):
    lines = PAPER.splitlines()
    pages = ["\n".join(lines[at:at + 10]) for at in range(0, len(lines), 10)]
    return make_pdf(f"{front}\nAbstract\n{PROSE}\n\n1 Introduction\n{pages[0]}", *pages[1:])


def located(ref, resolve_result, text, file_format, body=PAPER):
    """The verdict on a document that opens with *text* and goes on with *body*."""
    return web_located_identity(ref, resolve_result, text, file_format, text + body)


def reference(**changes):
    ref = {
        "id": "r1", "ref_number": 1, "doi": None, "pmid": None, "isbn": None, "url": None,
        "raw_entry": f"Srivastava N, Hinton G. {TITLE}. JMLR. 2014.",
        "title": TITLE, "ay_surname": "Srivastava", "year": "2014", "source_type": "article",
    }
    ref.update(changes)
    return ref


class Web:
    """Fake document hosts plus fake keyed search backends."""

    def __init__(self, monkeypatch):
        self.pages, self.requested, self.queries = {}, [], []
        self.answers = {"tavily": [], "mojeek": []}
        self.monkeypatch = monkeypatch
        monkeypatch.setenv("TAVILY_API_KEY", "test-value")
        monkeypatch.delenv("MOJEEK_API_KEY", raising=False)
        monkeypatch.delenv(router.ENV_BACKENDS, raising=False)
        monkeypatch.setattr(fetch_mod, "_fetch_url", self.fetch)
        for name in ("direct_text_items", "candidate_items"):
            monkeypatch.setattr(fetch_mod._provider_registry, name, lambda *a, **k: [])
        for name in ("_provider_direct_text_rows", "_provider_candidate_rows"):
            monkeypatch.setattr(fetch_mod, name, lambda *a, **k: [])
        for name in self.answers:
            monkeypatch.setitem(router._BACKENDS, name, self.backend(name))
        monkeypatch.setattr(ocr, "available_backends", lambda: [])

    def backend(self, name):
        def search(query, max_results=6, run_dir=None):
            self.queries.append((name, query))
            answer = self.answers[name]
            if isinstance(answer, int):
                error = urllib.error.HTTPError("https://search.example", answer, "", {}, None)
                router.transport._observe(answer, error)
                return None
            return None if answer is None else [{"url": url, "title": ""} for url in answer]
        return search

    def fetch(self, url, accept="*/*", timeout=12, **_kwargs):
        self.requested.append(url)
        body, content_type = self.pages.get(url, (b"", "text/html"))
        return {"status": 200 if body else 404, "body": body, "content_type": content_type, "url": url}

    def pdf(self, url, body):
        self.pages[url] = (body, "application/pdf")

    def html(self, url, body):
        self.pages[url] = (body.encode(), "text/html; charset=utf-8")


@pytest.fixture
def web(monkeypatch):
    return Web(monkeypatch)


def run_fetch(tmp_path, *, ref=None, resolution=None, locator=True, **kwargs):
    run = str(tmp_path)
    os.makedirs(os.path.join(run, "sources"), exist_ok=True)
    context = FetchRunContext()
    if locator:
        context.web_locator = locator if isinstance(locator, WebLocator) else WebLocator(None)
    return fetch_fulltext(
        ref or reference(), run,
        {"status": "resolved", "fulltext_exists": True, **(resolution or {})},
        fetch_context=context, **kwargs,
    )


def web_attempts(result):
    return [row for row in result["fetch_trace"]["execution"]["attempts"]
            if row["method"].startswith("websearch_locate")]


def stored_entry(tmp_path):
    from core.resolve import sources
    return next(row for row in sources.load_manifest(str(tmp_path))["entries"]
                if row["tier"] == "fulltext")


# --- what is admitted ------------------------------------------------------

def test_pdf_with_title_author_and_year_is_ordinary_full_text(web, tmp_path):
    web.answers["tavily"] = [PDF_URL]
    web.pdf(PDF_URL, paper(FRONT + "Journal of Machine Learning Research 15 (2014)\n"))
    result = run_fetch(tmp_path)
    assert result["status"] == "stored", result
    assert not result.get("identity_status")
    entry = stored_entry(tmp_path)
    assert entry["origin"] == "websearch_locate"
    assert not entry.get("identity_status")
    assert "found by web search" in entry["identity_note"]


def test_pdf_without_doi_or_year_is_capped(web, tmp_path):
    web.answers["tavily"] = [PDF_URL]
    web.pdf(PDF_URL, paper(FRONT))
    result = run_fetch(tmp_path)
    assert result["status"] == "stored", result
    entry = stored_entry(tmp_path)
    assert entry["identity_status"] == "externally_corroborated_text"
    assert "DOI or year" in entry["identity_note"]


def test_html_page_is_always_capped(web, tmp_path):
    web.answers["tavily"] = [PAGE_URL]
    paragraphs = "".join(f"<p>{PROSE * 3}</p>" for _ in range(14))
    web.html(PAGE_URL, (
        f"<html><head><title>{TITLE}</title><meta name='citation_title' content='{TITLE}'>"
        "<meta name='citation_author' content='Srivastava, Nitish'></head><body><article>"
        f"<h1>{TITLE}</h1><p>Nitish Srivastava, Geoffrey Hinton</p><p>2014</p>"
        f"<h2>Abstract</h2><p>{PROSE}</p><h2>1 Introduction</h2>{paragraphs}"
        f"<h2>2 Methods</h2>{paragraphs}<h2>References</h2><p>None.</p></article></body></html>"
    ))
    result = run_fetch(tmp_path)
    assert result["status"] == "stored", result
    assert stored_entry(tmp_path)["identity_status"] == "externally_corroborated_text"


@pytest.mark.parametrize("front", [
    "Batch Normalization: Accelerating Deep Network Training\nSergey Ioffe, Christian Szegedy\n2015\n",
    f"Batch Normalization: Accelerating Deep Network Training\nSergey Ioffe\n2015\n{PROSE}\n"
    f"Srivastava, N. (2014). {TITLE}. JMLR.\n",
    f"Comment on: {TITLE}\nJane Critic\n2014\n",
])
def test_another_work_is_not_stored(web, tmp_path, front):
    web.answers["tavily"] = [PDF_URL]
    web.pdf(PDF_URL, paper(front))
    result = run_fetch(tmp_path)
    assert result["status"] != "stored", result
    assert web_attempts(result)


def test_a_wrong_document_yields_to_the_next_result(web, tmp_path):
    wrong = "https://people.example.edu/a/wrong.pdf"
    web.answers["tavily"] = [wrong, PDF_URL]
    web.pdf(wrong, paper("Batch Normalization\nSergey Ioffe\n2015\n"))
    web.pdf(PDF_URL, paper(FRONT + "2014\n"))
    result = run_fetch(tmp_path)
    assert result["status"] == "stored"
    assert web.requested[-2:] == [wrong, PDF_URL]


def test_a_reading_list_is_rejected_and_a_missing_author_capped():
    ref = reference()
    listing = "Reading list\n" + "\n".join(
        f"Srivastava, N. ({year}). {title}." for year, title in
        ((2014, TITLE), (2015, "Another"), (2016, "Third"), (2017, "Fourth")))
    assert located(ref, {}, listing, "pdf")[0] == "rejected"
    decision, note = located(ref, {}, f"{TITLE}\nJane Other\n2014\n{PROSE}", "pdf")
    assert decision == "capped" and "first author" in note
    assert located(ref, {}, f"{FRONT}2014\nAbstract\n{PROSE}", "pdf")[0] == "admitted"
    assert located(
        reference(doi=DOI, year=None), {}, f"{FRONT}doi:{DOI}\n{PROSE}", "pdf")[0] == "admitted"


@pytest.mark.parametrize("front", [
    f"Reading group, week 7\n{TITLE}\nSrivastava, Hinton, Krizhevsky (JMLR 2014)\nPresented by Jane Student\n",
    f"{TITLE}\nby Nitish Srivastava et al., 2014\nA critical review by Jane Critic\n",
    f"{TITLE}: A Replication Study\nJane Critic\n2019\nWe replicate Srivastava et al. (2014).\n",
    f"{TITLE} in Recurrent Networks\nNitish Srivastava\n2014\n",
    f"{TITLE}\nin Recurrent Networks: A Replication Study\nNitish Srivastava\n2014\n",
    f"{TITLE}\nRevisited Ten Years Later\nJane Critic, Nitish Srivastava\n2014\n",
    f"{TITLE}\nJane Critic, Nitish Srivastava\n2014\n",
    f"{TITLE}\nA review of the paper by Srivastava et al.\nJane Critic\n2014\n",
    f"{TITLE}\nPresented by Jane Student\nPaper by Srivastava, Hinton, Krizhevsky\n2014\n",
    f"{TITLE}\nErratum\nNitish Srivastava, Geoffrey Hinton\nJMLR 2014\n",
    f"{TITLE}\nNitish Srivastava, Geoffrey Hinton\nErratum\nJMLR 2014\n",
    f"{TITLE}\nNitish Srivastava\nSecond edition\n2014\n",
    f"Supporting Information\n{TITLE}\nNitish Srivastava, Geoffrey Hinton\nJMLR 2014\n",
    f"Week 7 reading\n{TITLE}\nSrivastava, Hinton, Krizhevsky\nJMLR 2014\n",
    f"A Study of Regularisers\nJane Critic\n2019\n{PROSE}\n{TITLE}\nSrivastava et al. proposed it.\nIn 2014 it was published.\n",
    f"Review by Jane Critic\n{TITLE}\nNitish Srivastava, Geoffrey Hinton\nJMLR 2014\n",
    f"Journal club\n{TITLE}\nNitish Srivastava, Geoffrey Hinton\nJMLR 2014\n",
    f"Journal of Machine Learning Research reading club\n{TITLE}\nNitish Srivastava\nJMLR 2014\n",
    f"CS 229 Homework 3\n{TITLE}\nNitish Srivastava, Geoffrey Hinton\nJMLR 2014\n",
    f"{TITLE}\nNitish Srivastava, Geoffrey Hinton\nGuest talk, CS231n\n2014\n",
    f"{TITLE}\nNitish Srivastava, Geoffrey Hinton\nA summary by Jane Critic\n2014\n",
    f"{TITLE}\nSrivastava et al. explained\n2014\n",
    f"{TITLE}\nNitish Srivastava\nMIT Press, 2014. 499 pp.\nJane Critic\n",
    f"Volume 15, 2014\nTable of contents\nFollow the Leader If You Can\nSteven de Rooij\n1281\n{TITLE}\nNitish Srivastava\n1929\n",
])
def test_a_document_about_the_work_is_never_first_hand(front):
    decision, _note = located(reference(), {}, front + PROSE * 5, "pdf")
    assert decision != "admitted"


@pytest.mark.parametrize("front", [
    f"{FRONT}JMLR 2014\nPresenter: Jane Student\nAbstract\n",
    f"{FRONT}JMLR 2014\nPaper presentation, Jane Student\nAbstract\n",
    f"{FRONT}JMLR 2014\nCommentary\nJane Critic\nAbstract\n",
    f"{FRONT}JMLR 2014\nReading response - Jane Student\nAbstract\n",
    f"arXiv:1207.0580 journal club\n{FRONT}JMLR 2014\nAbstract\n",
    f"Paper review\n{FRONT}JMLR 2014\nAbstract\n",
    f"Review by Jane Critic\n{FRONT}JMLR 2014\nAbstract\n",
    f"{FRONT}JMLR 2014\nSummary and critique by Jane Critic\nAbstract\n",
    f"{FRONT}JMLR 2014\nReviewed for CS 598 by Jane Student\nAbstract\n",
    f"{FRONT}JMLR 2014\nCritical appraisal\nJane Critic\nAbstract\n",
    f"Journal of Machine Learning Research\nVolume 15, 2014\nContents\n{TITLE}\n"
    "Nitish Srivastava, Geoffrey Hinton\n1\nFollow the Leader If You Can\nSteven de Rooij\n31\n",
])
def test_a_page_about_the_work_is_capped_with_or_without_a_telling_word(front):
    assert located(reference(), {}, front + PROSE * 5, "pdf")[0] == "capped"


def test_the_cited_doi_admits_and_another_one_of_the_document_s_own_caps():
    ref = reference(doi=DOI)
    for front, expected in (
        (f"{FRONT}JMLR 2014\nhttps://doi.org/10.1000/other.1\n", "capped"),
        (f"{FRONT}JMLR 2014\nhttps://doi.org/{DOI}\n", "admitted"),
        (f"LETTER\ndoi: {DOI}\n{FRONT}", "admitted"),
        (f"{FRONT}2014\nwww.pnas.org/cgi/doi/{DOI}\n", "admitted"),
    ):
        assert located(ref, {}, front + PROSE * 5, "pdf")[0] == expected, front


@pytest.mark.parametrize("front,changes", [
    # No abstract heading; only the year.
    (f"{FRONT}University of Toronto\nJournal of Machine Learning Research 15 (2014)\n", {}),
    # The DOI inside a line, and no year to go by.
    (f"{FRONT}JMLR 15, doi:{DOI}, open access\n", {"doi": DOI, "year": None}),
    (f"Original: https://doi.org/{DOI}\n{FRONT}", {"doi": DOI, "year": None}),
    # Accepted cost of the rule: nothing tells this from the paper itself.
    (f"Paper report\n{FRONT}JMLR 2014\nJane Student\n", {}),
])
def test_a_copy_without_an_abstract_is_ordinary_full_text(front, changes):
    assert located(reference(**changes), {}, front + PROSE * 5, "pdf")[0] == "admitted"


@pytest.mark.parametrize("text,changes,expected", [
    # A review and a handout listing the work.
    (f"A review of {TITLE}\nJane Critic\n2014\n{PROSE}", {}, "capped"),
    (f"Handout\nSrivastava N. (2014). {TITLE}. JMLR.\n{PROSE}", {}, "rejected"),
    # Another edition, and another work of the author in the same year.
    (f"{TITLE}\nNitish Srivastava\nSecond edition\n2014\n{PROSE}", {}, "capped"),
    (f"Improving Networks by Preventing Co-adaptation\nNitish Srivastava\n2014\n{PROSE}", {}, "capped"),
    # Only a list of references, or the DOI only inside one.
    (f"References\n{TITLE}\nNitish Srivastava\n2014\n", {}, "capped"),
    (f"{FRONT}{PROSE}\nReferences\n[1] Srivastava N. {TITLE}. doi:{DOI}\n",
     {"doi": DOI, "year": None}, "capped"),
])
def test_a_wrong_work_is_still_refused_without_the_abstract_rule(text, changes, expected):
    assert located(reference(**changes), {}, text, "pdf")[0] == expected


def test_the_markdown_report_says_the_copy_comes_from_a_web_search():
    from core.report.markdown.tier_progression import tier_progression_line
    entry = {"tier": "fulltext", "origin": "websearch_locate", "stored_as": "a.txt"}
    line = tier_progression_line([entry], {}, judged_tiers=frozenset())
    assert "copy found by web search" in line


def test_a_review_of_an_edited_book_is_capped():
    ref = reference(raw_entry=f"Srivastava N, editor. {TITLE}. MIT Press; 2014.")
    front = f"{TITLE}\nEdited by Nitish Srivastava\nMIT Press, 2014\nReviewed by Jane Critic\nAbstract\n"
    assert located(ref, {}, front + PROSE * 5, "pdf")[0] == "capped"


@pytest.mark.parametrize("journal,front", [
    ("Classical and Quantum Gravity", f"Class. Quantum Grav. 31 (2014) 075008 (22pp)\n{FRONT}"),
    ("Review of Economic Studies", f"{FRONT}Review of Economic Studies (2014) 81, 1-34\n"),
    ("Journal of Machine Learning Research", f"COMMENTARY\n{FRONT}JMLR 2014\n"),
])
def test_the_paper_s_own_journal_and_kind_do_not_cap_it(journal, front):
    ref = reference(raw_entry=f"Srivastava N. {TITLE}. {journal}. 2014;31:1-34.")
    assert located(ref, {}, f"{front}Abstract\n{PROSE}", "pdf")[0] == "admitted"


def test_the_journal_name_does_not_excuse_a_review_of_the_article():
    ref = reference(raw_entry=f"Srivastava N. {TITLE}. American Economic Review. 2014;104(5):120-130.")
    for front, expected in (
        (f"{FRONT}2014\nReview: Jane Critic\nAbstract\n", "capped"),
        (f"{FRONT}American Economic Review 2014, 104(5): 120-130\nAbstract\n", "admitted"),
    ):
        assert located(ref, {}, front + PROSE, "pdf")[0] == expected


@pytest.mark.parametrize("front,expected", [
    (f"{FRONT}Received 3 May 2012; revised 11 June 2013\naccepted 2 January 2014\n"
     "Journal of Machine Learning Research 15 (2014), 1929-1958\n", "admitted"),
    (f"{FRONT}Received 3 May 2012\nRevised 11 June 2013\nAccepted 2 January 2014\n"
     "Published 9 June 2014\nJMLR 15 (2014)\n", "admitted"),
    (f"{FRONT}JMLR 2014\nAbstract\nAs in Hinton (2006),\nBengio (2007),\nLeCun (2010)\nand Ng (2011),\n",
     "admitted"),
    (f"arXiv:1207.0580v1 [cs.NE] 3 Jul 2012\n{FRONT}JMLR 2014\n", "admitted"),
    (f"Journal of Machine Learning Research 15 (2014) 1929-1958\n{FRONT}", "admitted"),
    (f"{FRONT}Published by Microtome\nJMLR vol. 15 pp. 1929-1958\n\u00a9 2014 by the authors\n", "admitted"),
    (f"{FRONT}Published: 2014-06-09\n", "admitted"),
    (f"{TITLE}\u2217\nNitish Srivastava1, Geoffrey Hinton2\nJMLR 2014\n", "admitted"),
    (f"Journal of Machine Learning Research 15 (2014) {TITLE}\nNitish Srivastava\n", "capped"),
    ("Publications\n" + "\n".join(
        f"{title}\nN. Srivastava, G. Hinton\nJMLR, {year}" for title, year in
        ((TITLE, 2014), ("Another", 2015), ("Third", 2016), ("Fourth", 2017))), "rejected"),
])
def test_title_block_dates_are_not_taken_for_a_list(front, expected):
    text = f"{front}Abstract\n{PROSE}"
    assert located(reference(), {}, text, "pdf")[0] == expected


@pytest.mark.parametrize("front", [
    f"{TITLE}\nNitish Srivastava\narXiv:2014.01234v1\n",
    f"{TITLE}\nNitish Srivastava\npp. 2014-2031\n",
    f"{TITLE}\nNitish Srivastava\n{PROSE}\n[3] J. Smith. Other thing.\narXiv preprint arXiv:1412.1234, 2014.\n",
    f"{TITLE}\nNitish Srivastava\n{PROSE} As argued by Baldi (2014), this holds.\n",
])
def test_a_number_that_is_not_the_document_date_does_not_confirm_the_year(front):
    decision, note = located(reference(), {}, f"{front}{PROSE}", "pdf")
    assert decision == "capped" and "DOI or year" in note


def test_a_cited_thesis_may_say_that_it_is_one():
    front = f"{TITLE}\nNitish Srivastava\nMSc thesis, University of Toronto, 2014\n"
    entry = f"Srivastava N. {TITLE} [MSc thesis]. University of Toronto; 2014."
    assert located(reference(), {}, f"{front}Abstract\n{PROSE}", "pdf")[0] == "capped"
    assert located(reference(raw_entry=entry), {}, f"{front}Abstract\n{PROSE}", "pdf")[0] == "admitted"


@pytest.mark.parametrize("front,expected", [
    (f"Journal of Machine Learning Research 15 (2014) 1929-1958\nSubmitted 11/13; Published 6/14\n{FRONT}",
     "admitted"),
    (f"arXiv:1207.0580v1 [cs.NE] 3 Jul 2014\n{FRONT}", "admitted"),
    (f"{FRONT}University of Toronto\nAbstract\n{PROSE}\n\u00a9 2014 The Authors.\n", "admitted"),
    (f"{FRONT}Abstract\n{PROSE}\nManuscript received May 3, 2012; revised January 2, 2014.\n", "admitted"),
    (f"{FRONT}Abstract\n{PROSE}\nCopyright: \u00a9 2014 Srivastava et al. This is an open access\n", "admitted"),
    (f"{FRONT}Abstract\n{PROSE}\narXiv:hep-th/9711200v3 22 Jan 2014\n", "admitted"),
    ("Neural Networks 55 (2014) 1-10\nContents lists available at ScienceDirect\nNeural Networks\n"
     f"journal homepage: www.elsevier.com/locate/neunet\n{FRONT}a b s t r a c t\n", "admitted"),
    (f"Proceedings of the 31st International Conference on Machine Learning, 2014\n{FRONT}", "admitted"),
    (f"Technical Report\n{FRONT}2014\n", "admitted"),
    (f"{FRONT}From the University.\nCopyright (c) 2014 by the Massachusetts Medical Society.\n", "admitted"),
    (f"{FRONT}Communicated by Yoshua Bengio, May 3, 2014\nKeywords: dropout, review\n", "admitted"),
    (f"Published: 9 June 2014\n{FRONT}Edited by:\nJane Editor\nReviewed by:\nJohn Referee\n", "admitted"),
    (f"Downloaded from jmlr.org on 9 June 2014\n{FRONT}", "capped"),
])
def test_front_matter_of_the_paper_itself(front, expected):
    text = f"{front}Abstract\n{PROSE}"
    assert located(reference(), {}, text, "pdf")[0] == expected


def test_a_title_alone_is_searched_when_no_provider_applies(web, monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_mod._provider_registry, "enabled_modules", lambda **_kwargs: [])
    web.answers["tavily"] = [PDF_URL]
    web.pdf(PDF_URL, paper(FRONT + "JMLR 2014\n"))
    assert run_fetch(tmp_path)["status"] == "stored"
    assert run_fetch(tmp_path / "other", locator=False)["status"] == "skipped"


def test_pdf_linked_from_a_located_page_keeps_the_rule(web, tmp_path):
    web.answers["tavily"] = [PAGE_URL]
    linked = "https://blog.example.org/files/dropout.pdf"
    web.html(PAGE_URL, (
        f"<html><head><meta name='citation_title' content='{TITLE}'>"
        f"<meta name='citation_pdf_url' content='{linked}'></head>"
        f"<body><h1>{TITLE}</h1><a href='{linked}'>Download PDF</a></body></html>"
    ))
    web.pdf(linked, paper(FRONT))
    result = run_fetch(tmp_path)
    assert linked in web.requested
    assert result["status"] == "stored", result
    entry = stored_entry(tmp_path)
    assert (entry["origin"], entry["identity_status"]) == (
        "websearch_locate", "externally_corroborated_text")


def test_unreadable_pdf_is_not_parked_and_no_abstract_is_kept(web, tmp_path):
    from core.resolve import sources
    web.answers["tavily"] = [PDF_URL, PAGE_URL]
    web.pdf(PDF_URL, make_pdf("", "", ""))
    web.html(PAGE_URL, (
        f"<html><head><meta name='citation_title' content='{TITLE}'>"
        "<meta name='citation_author' content='Srivastava, Nitish'>"
        f"<meta name='citation_abstract' content='{PROSE * 3}'></head>"
        f"<body><h1>{TITLE}</h1></body></html>"
    ))
    result = run_fetch(tmp_path)
    assert result["status"] != "stored"
    assert PAGE_URL in web.requested, "an unreadable PDF must not end the search"
    assert sources.load_manifest(str(tmp_path))["entries"] == []
    assert not [name for _root, _dirs, names in os.walk(tmp_path) for name in names
                if name.endswith(".pdf")]
    assert not any("OCR queue" in str(row.get("reason")) for row in web_attempts(result))


def test_text_read_by_ocr_keeps_the_rule(web, tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "available_backends", lambda: ["fake"])
    monkeypatch.setattr(
        ocr, "ocr_pdf", lambda *_a, **_k: (f"{FRONT}\nAbstract\n" + PAPER, "fake"))
    web.answers["tavily"] = [PDF_URL]
    web.pdf(PDF_URL, make_pdf("", "", ""))
    result = run_fetch(tmp_path)
    assert result["status"] == "stored", result
    entry = stored_entry(tmp_path)
    assert (entry["origin"], entry["identity_status"]) == (
        "websearch_locate", "externally_corroborated_text")


# --- when it runs ----------------------------------------------------------

def test_the_normal_chain_is_the_same_without_a_locator(web, tmp_path):
    cited = "https://jmlr.example.org/dropout"
    web.answers["tavily"] = [PDF_URL]
    ref = reference(url=cited)
    plain = run_fetch(tmp_path / "standard", ref=ref, locator=False)
    requests = list(web.requested)
    assert requests and web.queries == []
    assert "web_locate" not in str(plain["fetch_trace"])
    web.requested.clear()
    run_fetch(tmp_path / "standard_web", ref=ref)
    assert web.requested == [*requests, PDF_URL]


def test_suspected_fabrication_is_never_searched(web, tmp_path):
    run_fetch(tmp_path, resolution={"reference_status_tag": "suspected_fabricated"})
    assert web.queries == []


def test_a_source_already_obtained_is_not_searched(web, tmp_path):
    cited = "https://jmlr.example.org/dropout.pdf"
    web.pdf(cited, paper(FRONT + "2014\n"))
    assert run_fetch(tmp_path, ref=reference(url=cited))["status"] == "stored"
    assert web.queries == []


@pytest.mark.parametrize("accuracy", ["standard", "maximum", "maximum_fallback", "abstract", "standard_web"])
def test_only_standard_web_attaches_the_search(accuracy, monkeypatch, tmp_path):
    from core.app.phases import fetch as phase
    from core.infra.db import RunRepository
    RunRepository.create(
        str(tmp_path), run_id="web-locate", input_path="input.pdf", input_sha256="abc",
        accuracy=accuracy, style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    ).close()
    context = FetchRunContext()
    context.web_locator = "left over from another phase"
    phase._auto_fetch_fulltexts(
        {"run_dir": str(tmp_path), "accuracy": accuracy}, [], {}, resolve_fetch_context=context)
    assert isinstance(context.web_locator, WebLocator) is (accuracy == "standard_web")
    assert accuracy == "standard_web" or context.web_locator is None


# --- what it says when it cannot search ------------------------------------

def test_unavailable_search_leaves_a_visible_gap(web, tmp_path):
    web.answers["tavily"] = None
    row, = web_attempts(run_fetch(tmp_path))
    assert row["request"] == "none"
    assert row["reason"].startswith("web search not performed")
    assert row["reason_code"] == "web_search_unavailable"


def test_a_search_without_results_is_not_a_search_not_performed(web, tmp_path):
    row, = web_attempts(run_fetch(tmp_path))
    assert (row["outcome"], row["reason_code"]) == ("no_candidate", "web_search_no_result")


def test_refused_key_is_not_used_again_and_is_reported(web, tmp_path):
    web.monkeypatch.setenv("MOJEEK_API_KEY", "test-value")
    web.answers.update(tavily=432, mojeek=[])
    locator = WebLocator(None)
    result = run_fetch(tmp_path, locator=locator)
    diagnostic, = result["fetch_trace"]["candidate_generation"]["provider_candidates"]
    assert (diagnostic["provider"], diagnostic["error_type"], diagnostic["http_status"]) == (
        "tavily", "auth", 432)
    validate_fetch_trace(diagnostic)  # else recording the attempts fails the whole job
    locator.locate(reference(id="r2"))
    assert [name for name, _query in web.queries] == ["tavily", "mojeek", "mojeek"]


def test_no_search_once_every_key_is_refused(web):
    web.answers["tavily"] = 401
    locator = WebLocator(None)
    first, second = locator.locate(reference()), locator.locate(reference(id="r2"))
    assert first.rejected_keys == (("tavily", 401),) and second.rejected_keys == ()
    for located in (first, second):
        assert located.outcome == "not_performed"
        assert "key refused by tavily (HTTP 401)" in located.reason
    assert len(web.queries) == 1


def test_a_rate_limit_does_not_condemn_the_key(web):
    web.answers["tavily"] = 429
    locator = WebLocator(None)
    assert locator.locate(reference()).reason_code == "web_search_unavailable"
    locator.locate(reference(id="r2"))
    assert len(web.queries) == 2


@pytest.mark.parametrize("provider,status,named", [
    ("tavily", 432, True), ("mojeek", 402, True), ("tavily", 429, False), ("core", 432, False),
])
def test_phase_warning_names_an_exhausted_search_key(provider, status, named, monkeypatch):
    row = {"kind": "provider_diagnostic", "created_at": "2026-12-22T00:00:00Z", "trace": {
        "provider": provider, "error_type": "auth", "http_status": status}}
    repo = mock.MagicMock()
    repo._conn.execute.return_value = [{"ref_id": "r1"}]
    repo.list_fetch_attempts.return_value = [row]
    monkeypatch.setattr(credentials, "_repo_open", lambda _run: repo)
    rows = credentials._phase_credential_rejections("run", "fetch", environ={
        "TAVILY_API_KEY": "x", "MOJEEK_API_KEY": "x", "CORE_API_KEY": "x"})
    assert [item["provider"] for item in rows] == ([provider] if named else [])


# --- the query and the candidates ------------------------------------------

def test_query():
    assert query_for(reference()) == f"{TITLE} Srivastava 2014"
    assert query_for(reference(title=" ")) is None


def test_a_few_new_pages_are_tried_pdf_first(web, tmp_path):
    cited = "https://a.example.org/cited.pdf"
    pages = [f"https://a.example.org/page{n}" for n in range(3)]
    web.answers["tavily"] = ["ftp://a.example.org/x.pdf", *pages, cited, PDF_URL]
    run_fetch(tmp_path, ref=reference(url=cited))
    assert web.requested.count(cited) == 1
    after = web.requested[web.requested.index(PDF_URL):]
    assert len(after) == 3 and set(after[1:]) < set(pages), after


def test_an_order_naming_no_keyed_service_falls_back_to_them(web):
    web.monkeypatch.setenv(router.ENV_BACKENDS, "html")
    WebLocator(None).locate(reference())
    assert [name for name, _query in web.queries] == ["tavily"]


def test_a_located_document_retried_later_keeps_the_rule(web, tmp_path):
    from core.fetch.service import _fetch_frozen_candidate
    from core.infra.db.fetch_candidates import freeze_stage, read_candidate
    from tests.infra.test_fetch_candidate_storage import _candidate, _conn

    conn = _conn()
    frozen_id, = freeze_stage(conn, "r1", "web_locate", {}, [_candidate(
        method="websearch_locate", url=PDF_URL, kind="pdf", fallback_stage="web_locate")])
    web.pdf(PDF_URL, paper(FRONT))
    os.makedirs(tmp_path / "sources")
    result = _fetch_frozen_candidate(
        reference(), str(tmp_path), {"status": "resolved", "fulltext_exists": True},
        read_candidate(conn, frozen_id), frozen_id, stage="web_locate")
    assert result["status"] == "stored", result
    entry = stored_entry(tmp_path)
    assert (entry["origin"], entry["identity_status"]) == (
        "websearch_locate", "externally_corroborated_text")


# --- a normal source that is only postponed --------------------------------

CITED = "https://jmlr.example.org/dropout.pdf"


def phase_fetch(web, monkeypatch, tmp_path, answers, *, accuracy="standard_web", found=(PDF_URL,),
                located=()):
    """Run the real Fetch phase; ``answers`` are the cited host's replies in turn.

    ``located`` are the first replies of the host the search leads to.
    """
    from core.app.phases import fetch as phase
    from core.infra.db import RunRepository

    ref, resolution = reference(url=CITED), {
        "ref_id": "r1", "status": "resolved", "fulltext_exists": True}
    repo = RunRepository.create(
        str(tmp_path), run_id="web-locate", input_path="input.pdf", input_sha256="abc",
        accuracy=accuracy, style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture")
    repo.replace_parse_payload(claims=[], references=[ref], citations=[])
    repo.upsert_resolve_result("r1", resolution)
    repo.close()
    web.answers["tavily"] = found if isinstance(found, int) else list(found)
    web.pdf(PDF_URL, paper(FRONT))  # no year: a copy of lower reliability
    pending = {CITED: list(answers), PDF_URL: list(located)}
    plain = web.fetch

    def fetch(url, *args, **kwargs):
        if url != CITED and not pending.get(url):
            return plain(url, *args, **kwargs)
        web.requested.append(url)
        answer = pending[url].pop(0) if pending[url] else None
        if answer == "wait":
            return {"fetch_deferred": True, "deferred_host": url.split("/")[2],
                    "deferred_until": time.monotonic() + 0.2}
        return answer or {"status": 404, "body": b"", "content_type": "text/html", "url": url}

    monkeypatch.setattr(fetch_mod, "_fetch_url", fetch)
    result, = phase._auto_fetch_fulltexts(
        {"run_dir": str(tmp_path), "accuracy": accuracy},
        [{"ref_id": "r1"}], {"r1": ref})
    repo = RunRepository.open(str(tmp_path))
    try:
        return result, [row["trace"].get("reason_code") for row in repo.list_fetch_attempts("r1")
                        if row["method"] == "websearch_locate"]
    finally:
        repo.close()


def test_search_waits_for_the_retry_of_the_cited_copy(web, monkeypatch, tmp_path):
    good = {"status": 200, "body": paper(FRONT + "JMLR 2014\n"),
            "content_type": "application/pdf", "url": CITED}
    result, codes = phase_fetch(web, monkeypatch, tmp_path, ["wait", good])
    assert (result["status"], codes) == ("stored", ["web_search_postponed"]), result
    assert not web.queries
    assert stored_entry(tmp_path)["origin"] == "webfetch"


@pytest.mark.parametrize("answers", [["wait"], ["wait"] * 9])
def test_search_runs_once_when_the_retries_fail(web, monkeypatch, tmp_path, answers):
    result, _codes = phase_fetch(web, monkeypatch, tmp_path, answers)
    assert result["status"] == "stored", result
    assert len(web.queries) == 1
    assert stored_entry(tmp_path)["identity_status"] == "externally_corroborated_text"


def test_a_located_copy_that_must_wait_is_retried(web, monkeypatch, tmp_path):
    result, _codes = phase_fetch(web, monkeypatch, tmp_path, ["wait"], located=["wait"])
    assert result["status"] == "stored", result
    assert len(web.queries) == 1 and web.requested.count(PDF_URL) == 2


def test_a_located_copy_lost_after_waiting_keeps_the_conclusion(web, monkeypatch, tmp_path):
    gone = {"status": 403, "body": b"", "content_type": "text/html", "url": PDF_URL}
    without, _codes = phase_fetch(web, monkeypatch, tmp_path / "a", ["wait"], found=[])
    result, _codes = phase_fetch(web, monkeypatch, tmp_path / "b", ["wait"], located=["wait", gone])
    assert result["status"] != "stored"
    assert (result["status"], result.get("reason")) == (without["status"], without.get("reason"))


def test_fruitless_search_keeps_what_the_retries_concluded(web, monkeypatch, tmp_path):
    result, codes = phase_fetch(web, monkeypatch, tmp_path, ["wait"], found=[])
    assert result["status"] not in ("stored", "rate_limit_deferred")
    assert len(web.queries) == 1
    assert len(codes) == 2 and codes[0] == "web_search_postponed"


def test_retries_in_standard_never_search(web, monkeypatch, tmp_path):
    result, codes = phase_fetch(web, monkeypatch, tmp_path, ["wait"], accuracy="standard")
    assert result["status"] != "stored"
    assert (codes, web.queries) == ([], [])


def test_refused_key_is_recorded_without_failing_the_reference(web, monkeypatch, tmp_path):
    result, _codes = phase_fetch(web, monkeypatch, tmp_path, [], found=401)
    assert result["status"] != "stored"


def test_a_refused_key_stays_excluded_when_fetch_is_entered_again(monkeypatch, tmp_path):
    monkeypatch.setenv("TAVILY_API_KEY", "test-value")
    monkeypatch.delenv("MOJEEK_API_KEY", raising=False)
    monkeypatch.delenv(router.ENV_BACKENDS, raising=False)
    asked = []

    def refuse(query, **kwargs):
        asked.append(kwargs["backends"])
        return None, {"attempts": [{"backend": "tavily", "http_status": 401}]}

    monkeypatch.setattr(router, "search_with_provenance", refuse)
    run = str(tmp_path / "run")

    WebLocator(run).locate(reference())
    again = WebLocator(run).locate(reference(id="r2"))

    assert asked == [["tavily"]]
    assert again.reason == "web search not performed: key refused by tavily (HTTP 401)"
    # Another run asks again: the key may have been replaced.
    WebLocator(str(tmp_path / "other")).locate(reference())
    assert len(asked) == 2
