# tests/test_resolve_cited_page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The page a citation links to can confirm it; it never counts against it."""

from __future__ import annotations

import urllib.error

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.resolve import resolve_finalize  # noqa: F401 - loads the resolver package
from core.resolve.providers import cited_page as page

TITLE = "Why Drones Work: The Case for Washington's Weapon of Choice"
URL = "https://www.brookings.edu/articles/why-drones-work/"
BYMAN = {
    "id": "r1", "raw_entry": f"Byman, D. (2013). {TITLE}. Retrieved from {URL}", "title": TITLE,
    "year": 2013, "authors": ["Byman, D."], "url": URL, "source_type": "webpage",
}


def _html(title="Brookings", body="", head=""):
    return f"<html><head><title>{title}</title>{head}</head><body>{body}</body></html>".encode()


def _discover(body, final=None, **change):
    def read(url):
        if isinstance(body, Exception):
            raise body
        return body, final or url

    return page.discover({**BYMAN, **change}, read_fn=read)


@pytest.mark.parametrize("body, basis", [
    (_html(f"{TITLE} | Brookings"), page.TITLED),
    (_html(f"{TITLE.upper()} | Brookings", "<p>By Daniel L. Byman</p>", '<meta name="author" content="Daniel Byman">'),
     page.TITLED_WITH_AUTHOR),
    (_html(body=f"<h1>{TITLE}</h1>"), page.TITLED),
    (_html(body=f"<p>We publish {TITLE} this week.</p>"), page.IN_TEXT),
    (_html(body=f"<p>{TITLE}</p><p>Daniel Byman</p>"), page.IN_TEXT_WITH_AUTHOR),
])
def test_the_cited_title_at_the_cited_address_confirms(body, basis):
    found = _discover(body)
    assert (found["status"], found["identity_basis"], found["matched_title"]) == ("resolved", basis, TITLE)


def test_a_page_that_only_links_to_the_work_points_at_it():
    body = _html(body=f'<h2><a href="/pdf/drones.pdf">{TITLE}</a></h2>')
    found = _discover(body)
    assert found["identity_basis"] == page.LISTED
    assert found["fulltext_links"][0]["url"] == "https://www.brookings.edu/pdf/drones.pdf"


@pytest.mark.parametrize("body, basis", [
    (_html("Something else"), page.OTHER_TITLE),
    (_html("Page not found | Brookings", f"<p>No results for {TITLE}</p>"), page.NOT_READ),
    (_html(body=f"<h1>Search results for {TITLE}</h1>"), page.NOT_READ),
    (_html("Just a moment..."), page.NOT_READ),
    (_html(TITLE, head='<meta name="citation_author" content="Ann Other">'), page.OTHER_RECORD),
    (_html(TITLE, head='<meta name="citation_publication_date" content="2009/01/01">'), page.OTHER_RECORD),
    (b"%PDF-1.4 damaged", page.NOT_READ),
    (urllib.error.HTTPError(URL, 404, "x", {}, None), page.NOT_READ),
    (TimeoutError(), page.NOT_READ),
])
def test_any_other_page_leaves_the_citation_as_it_was(body, basis):
    found = _discover(body)
    assert (found["status"], found["identity_basis"]) == ("unverified", basis)
    assert "matched_title" not in found


def test_a_redirect_to_the_home_page_does_not_confirm():
    assert _discover(_html(TITLE), final="https://www.brookings.edu/en/")["identity_basis"] == page.NOT_READ


@pytest.mark.parametrize("body, status", [
    (_html(body="<p>We help with sleep disorders.</p>"), "unverified"),
    (_html(body="<h1>Sleep Disorders</h1>"), "resolved"),
    (_html("Sleep Disorders - Sleep Foundation"), "resolved"),
])
def test_a_short_title_must_be_the_title_of_the_page(body, status):
    assert _discover(body, title="Sleep Disorders")["status"] == status


@pytest.mark.parametrize("entry, status", [
    (f"Retrieved June 3, 2021, from {URL}", "resolved"),
    (f"[12] {URL}", "resolved"),
    (f"Some unread work. {URL}", "unverified"),
])
def test_an_entry_that_is_only_a_link_reports_the_title_of_the_page(entry, status):
    found = _discover(_html("Drones at work"), title=None, authors=[], year=None, raw_entry=entry)
    assert found["status"] == status
    assert found.get("matched_title", found["reason"]) == "Drones at work"


@pytest.mark.parametrize("printed, basis", [
    (["Estimating global\ncivilian-held firearms numbers"], page.TITLED),
    (["Estimating global", "civilian-held firearms numbers"], page.TITLED),
    (["We review Estimating global\ncivilian-held firearms numbers here"], page.IN_TEXT),
])
def test_a_pdf_that_opens_with_the_title_is_the_work(printed, basis):
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    sheet = document.new_page()
    for at, piece in enumerate([*printed, "The numbers come from national registers."]):
        sheet.insert_text((72, 72 + 100 * at), piece)
    title = "Estimating global civilian-held firearms numbers"
    assert _discover(document.tobytes(), title=title)["identity_basis"] == basis


def test_a_later_page_that_names_the_work_is_not_another_edition():
    news = _html("News", f"<p>We publish {TITLE} this week.</p>").replace(
        b"<title>", b'<meta property="article:published_time" content="2026-01-05"><title>')
    assert _discover(news)["identity_basis"] == page.IN_TEXT


@pytest.mark.parametrize("change, supported", [
    ({}, True), ({"url": None}, False), ({"url": "https://doi.org/10.1/x"}, False),
    ({"url": "http://[www.example.org]/x"}, False), ({"doi": "10.1/x"}, False), ({"isbn": "9780000000000"}, False),
])
def test_only_a_plain_web_address_is_opened(change, supported):
    assert page.supports({**BYMAN, **change}) is supported


@pytest.mark.parametrize("body, level, code", [
    (_html(TITLE), 2, page.TITLED),
    (_html("Something else"), 0, page.OTHER_TITLE),
    (TimeoutError(), 0, page.NOT_READ),
])
def test_the_verdict_is_light_green_or_grey_with_a_note(monkeypatch, body, level, code):
    from core.resolve import optional_discovery, service as resolve
    from core.resolve.bibliographic_verdict import bibliographic_verdict

    def read(url):
        if isinstance(body, Exception):
            raise body
        return body, url

    monkeypatch.setattr(page, "_read", read)
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"cited_page": page})
    monkeypatch.setattr(resolve.resolver_policy, "canonical_companion_modules", lambda *a, **k: [])
    monkeypatch.setattr(optional_discovery, "_confirm_book", lambda _ref: None)
    monkeypatch.setattr(resolve, "_enrich_resolved_metadata", lambda _ref, result, _attempts, **_: result)
    row = resolve._complete_discovery_after_optional(dict(BYMAN), None, [], discovery_only=False)
    verdict = bibliographic_verdict(row, reference=BYMAN)
    assert verdict["level"] == level
    assert code in [finding["code"] for finding in verdict["findings"]]


def test_a_candidate_from_an_archive_rules_the_page_out(monkeypatch):
    from core.resolve import optional_discovery, service as resolve

    monkeypatch.setattr(page, "_read", lambda _url: pytest.fail("the page was opened"))
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"cited_page": page})
    prior = {"status": "unverified", "via": "crossref", "reason": "x", "matched_title": "Another"}
    assert optional_discovery._ask_web_last(dict(BYMAN), prior, []) is prior


def test_the_date_of_the_page_itself_counts_without_a_structured_record():
    head = '<meta name="author" content="Daniel Byman"><meta property="article:published_time" content="2012-03-14">'
    assert _discover(_html(TITLE, head=head))["matched_year"] == 2012


def _dated(year, title=TITLE):
    record = f'{{"@type": "Article", "headline": "{title}", "datePublished": "{year}-03-14", "author": {{"@type": "Person", "name": "Daniel Byman"}}}}'
    return _html(title, head=f'<script type="application/ld+json">{record}</script>')


@pytest.mark.parametrize("year, basis, matched_year", [
    (2013, page.TITLED_WITH_AUTHOR, None), (2012, page.TITLED_WITH_AUTHOR, 2012), (2026, page.OTHER_EDITION, None),
])
def test_the_date_of_the_page_is_compared_with_the_cited_year(year, basis, matched_year):
    found = _discover(_dated(year))
    assert (found["status"], found["identity_basis"], found.get("matched_year")) == ("resolved", basis, matched_year)


@pytest.mark.parametrize("printed, status, matched", [
    ("Electric Vehicle Outlook | BloombergNEF", "resolved", "Electric Vehicle Outlook"),
    ("Hydrogen Market | BloombergNEF", "unverified", None),
])
@pytest.mark.parametrize("title", ["BloombergNEF", None])
def test_the_author_read_as_the_title_does_not_confirm(title, printed, status, matched):
    found = _discover(_html(printed, "<h1>BloombergNEF</h1>"), title=title, authors=[],
                      raw_entry=f"BloombergNEF. (2013). Electric Vehicle Outlook 2013. {URL}")
    assert (found["status"], found.get("matched_title")) == (status, matched)


def test_the_cited_address_is_left_to_fetch():
    # Offered as a link too, Fetch would doubt it like any other link.
    found = _discover(_html(TITLE))
    assert "fulltext_links" not in found
    assert found["record_id"] == URL


MOVED = "https://www.brookings.edu/articles/moved-here"


@pytest.mark.parametrize("basis, opened, retrieved, source_type, stored", [
    (page.TITLED, MOVED, MOVED, "webpage", True),
    (page.TITLED, MOVED, MOVED, "report", True),
    (page.TITLED, MOVED, MOVED + "-again", "webpage", False),
    (page.IN_TEXT, MOVED, MOVED, "webpage", False),
    (page.LISTED, URL, URL, "webpage", False),
])
def test_fetch_keeps_the_page_that_resolve_recognised(tmp_path, basis, opened, retrieved, source_type, stored):
    from core.fetch.storage import fetch_store

    ref = {"id": "ref-1", "ref_number": 1, "doi": None, "url": URL, "title": TITLE, "source_type": source_type}
    confirmed = {
        "status": "resolved", "via": page.NAME, "matched_title": TITLE, "resolution_basis": "url",
        "attempts": [{"via": page.NAME, "status": "resolved", "identity_basis": basis, "record_id": opened}],
    }
    result = fetch_store.try_store_fulltext(
        str(tmp_path), ref, confirmed, "The strikes have killed leaders at little cost to the country. " * 60,
        method="reference_url", source_ref=retrieved, redirect_chain=[(302, retrieved)])
    assert (result["status"] == "stored") is stored


@pytest.mark.parametrize("retrieved, method", [
    *((address, method) for method in ("reference_url", "web_search") for address in (
        URL, URL.replace("https", "http"), f"https://web.archive.org/web/20260101000000id_/{URL}",
        f"{URL}?utm_source=newsletter")),
    # Whatever the cited address opens is the page Resolve read.
    (MOVED, "reference_url"), ("https://archive.ph/Ab1Cd", "reference_url"),
])
@pytest.mark.parametrize("basis", [page.LISTED, page.IN_TEXT, page.IN_TEXT_WITH_AUTHOR])
def test_the_text_of_a_page_that_only_names_the_work_is_never_kept(tmp_path, retrieved, method, basis):
    from core.fetch.storage import fetch_store

    ref = {"id": "ref-1", "ref_number": 1, "doi": None, "url": URL, "title": TITLE, "source_type": "webpage"}
    named = {
        "status": "resolved", "via": page.NAME, "matched_title": TITLE, "resolution_basis": "url",
        "attempts": [{"via": page.NAME, "status": "resolved", "identity_basis": basis, "record_id": URL}],
    }
    result = fetch_store.try_store_fulltext(
        str(tmp_path), ref, named, f"{TITLE}\n\n" + "Other papers of the same centre are listed on this page. " * 60,
        method=method, source_ref=retrieved)
    assert result["reason_code"] == "cited_page_only_names_work"


def _ask(ref: dict, title: str, text: str = "", final: str | None = None) -> dict:
    body = f"<html><head><title>{title}</title></head><body>{text}</body></html>".encode()
    return page.discover(ref, read_fn=lambda url: (body, final or url))


@pytest.mark.parametrize("ref, title", [
    ({"title": "Guidelines for imaginary compliance in retail banking", "url": "https://www.fca.org.uk/publications/",
      "raw_entry": "Guidelines for imaginary compliance in retail banking. (2023). Financial Conduct Authority. "
                   "https://www.fca.org.uk/publications/"}, "Financial Conduct Authority | FCA"),
    ({"title": None, "url": "https://example.org/reports/",
      "raw_entry": "Smith, J. (2020). Invented study of nothing. Climate Policy Institute. "
                   "https://example.org/reports/"}, "Climate Policy Institute"),
    ({"title": "European Central Bank", "url": "https://www.ecb.europa.eu/pub/",
      "raw_entry": "European Central Bank. (2022). Invented report on nothing. https://www.ecb.europa.eu/pub/"},
     "European Central Bank"),
])
def test_a_page_named_after_the_author_or_publisher_is_not_the_work(ref, title):
    assert _ask(ref, title)["identity_basis"] == page.OTHER_TITLE


@pytest.mark.parametrize("url", [
    "https://search.example.org/?q=Quantum+Effects+in+Invented+Physical+Systems",
    "https://example.org/search/Quantum%20Effects%20in%20Invented%20Physical%20Systems",
])
@pytest.mark.parametrize("title", ["Quantum Effects in Invented Physical Systems - Search", "Find"])
def test_a_page_that_repeats_what_the_address_asks_confirms_nothing(url, title):
    ref = {"title": "Quantum Effects in Invented Physical Systems", "url": url, "raw_entry": f"Doe, J. 2020. {url}"}
    found = _ask(ref, title, "You searched for Quantum Effects in Invented Physical Systems")
    assert found["identity_basis"] == page.OTHER_TITLE


@pytest.mark.parametrize("cited, text", [
    ("Background", "<h2>Background</h2>"),
    ("Health and Safety", "See our health and safety notice"),
    ("Annual safety report", "See our annual safety report"),
])
def test_a_short_title_must_be_the_title_of_the_page(cited, text):
    ref = {"title": cited, "url": URL, "raw_entry": f"Doe, J. (2020). {cited}. {URL}", "authors": ["Doe, J."]}
    assert _ask(ref, "Some other page", text)["identity_basis"] == page.OTHER_TITLE
    assert _ask(ref, cited, text)["status"] == "resolved"


@pytest.mark.parametrize("final, basis", [
    ("https://example.org/news/", page.OTHER_TITLE),
    ("https://example.org/archive/foo.pdf", page.EXISTS),
])
def test_a_bare_link_is_confirmed_only_where_it_points(final, basis):
    cited = "https://example.org/reports/2019/foo.pdf"
    found = _ask({"title": None, "url": cited, "raw_entry": f"[12] {cited}"}, "Latest news", final=final)
    assert found["identity_basis"] == basis


def test_a_bare_link_is_the_same_once_encoded():
    cited = "https://example.org/index.php?title=A|B"
    found = _ask({"title": None, "url": cited, "raw_entry": f"[12] {cited}"}, "A report",
                 final="https://example.org/index.php?title=A%7CB")
    assert found["identity_basis"] == page.EXISTS


def test_an_article_in_a_volume_is_left_to_the_archives():
    journal, volume = ({"kind": "container", "normalized_value": "Foreign Affairs"}, {"kind": "volume", "normalized_value": "92"})
    ref = {"title": TITLE, "url": URL}
    assert not page.supports({**ref, "cited_coordinates": [journal, volume]})
    assert page.supports({**ref, "cited_coordinates": [journal]})


def test_a_trial_is_left_to_its_registry():
    url = "https://clinicaltrials.gov/study/NCT00000102"
    assert not page.supports({"title": TITLE, "url": url, "raw_entry": f"{TITLE}. {url}"})


@pytest.mark.parametrize("venue", ["booktitle", "journal"])
@pytest.mark.parametrize("text, confirmed", [
    ("<p>Daniel Byman, 2013</p>", True),
    ("<p>Somebody Else, 2013</p>", False),
    ("<p>Daniel Byman, 2012</p>", False),
])
def test_a_paper_in_a_venue_needs_its_author_and_year_on_the_page(text, confirmed, venue):
    year = text[-8:-4]
    head = f'<meta property="article:published_time" content="{year}-07-01">'
    found = _discover(_html(TITLE, f"<h1>{TITLE}</h1>{text}", head), **{venue: "ICML"})
    assert (found["status"] == "resolved") is confirmed


def test_a_link_to_a_paper_in_proceedings_does_not_confirm_it():
    listing = f'<h1>Publications</h1><p>Daniel Byman, 2013: <a href="/papers/drones">{TITLE}</a></p>'
    assert _discover(_html("Publications", listing))["identity_basis"] == page.LISTED
    assert _discover(_html("Publications", listing), booktitle="ICML")["status"] == "unverified"


@pytest.mark.parametrize("printed, codes", [("2014", ["field_difference_innocuous"]), ("2013", ["field_unverified"])])
def test_a_page_one_year_apart_is_noted_and_tolerated(monkeypatch, tmp_path, printed, codes):
    from core.resolve import service as resolve
    from tests.test_resolve_web_fallback import _level

    monkeypatch.setattr(resolve, "_get", lambda *_a, **_k: (404, "{}"))
    head = f'<meta property="article:published_time" content="{printed}-07-01">'
    found = _discover(_html(TITLE, f"<h1>{TITLE}</h1><p>Daniel Byman</p>", head))
    level, year = _level(BYMAN, found, tmp_path)
    assert (level, [row["code"] for row in year]) == (2, codes)


LONGER = "Guidelines for the management of thymic epithelial tumours"


@pytest.mark.parametrize("heading, basis", [
    (f"{LONGER} in children - the 2023 update", page.OTHER_TITLE),
    (f"New {LONGER}", page.IN_TEXT),
    (f"{LONGER}, second edition | Example", page.IN_TEXT),
    (f"{LONGER} 2019", page.IN_TEXT),
    (f"{LONGER} Daniel Byman", page.IN_TEXT_WITH_AUTHOR),
    (f"Download {LONGER} PDF", page.IN_TEXT),
    (f"{LONGER} (2nd edition)", page.IN_TEXT),
    (f"{LONGER}: a consensus statement", page.IN_TEXT),
    (f"Our report ({LONGER})", page.IN_TEXT),
    (f"{LONGER} by Ann Roe", page.IN_TEXT),
])
def test_a_longer_title_is_another_work(heading, basis):
    found = _discover(_html(heading, f"<h1>{heading}</h1><p>By M. Neri</p>"), title=LONGER, raw_entry=f"Byman, D. {LONGER}. {URL}")
    assert found["identity_basis"] == basis


def test_a_longer_heading_on_the_page_of_the_work_hides_no_author():
    body = _html(f"{TITLE} | Brookings", f"<h2>How to cite {TITLE} in a paper</h2><p>Daniel Byman, 2013</p>")
    assert _discover(body)["identity_basis"] == page.TITLED_WITH_AUTHOR


@pytest.mark.parametrize("printed", [f"Book review \u2013 {TITLE} | Brookings", f"Comment on - {TITLE}", f"Recensione | {TITLE}"])
def test_a_page_about_the_work_only_names_it(printed):
    found = _discover(_html(printed, f"<h1>{TITLE}</h1>"))
    assert found["identity_basis"] == page.IN_TEXT
    url = "https://www.brookings.edu/book-review/comment-on/recensione/77"
    found = _discover(_html(printed, f"<h1>{TITLE}</h1>"), final=url, url=url, raw_entry=f"Byman, D. {TITLE}. {url}")
    assert found["identity_basis"] == page.IN_TEXT


NO_PAGE = [
    "Pagina non trovata", "Seite nicht gefunden", "Oops!", "Accedi | Area riservata", "Before you continue",
    "brookings.edu - This domain may be for sale", "Page n\u2019existe pas", "Nothing found for Why Drones Work",
]


@pytest.mark.parametrize("printed", NO_PAGE)
def test_a_page_that_says_it_is_not_there_confirms_nothing(printed):
    body = _html(printed, f"<p>No document matched: {TITLE}</p>")
    assert _discover(body)["identity_basis"] == page.NOT_READ
    assert _discover(body, title="", raw_entry=f"{URL} (accessed 3 March 2021)")["identity_basis"] == page.NOT_READ


@pytest.mark.parametrize("printed", [
    "Under construction - a history of the Brooklyn Bridge works", "Errata",
    "No results found: why null findings matter in ecology", "Book review: Why Drones Work"])
def test_a_work_titled_as_a_notice_is_still_the_work(printed):
    found = _discover(_html(f"{printed} | Yale University Press"), title=printed, raw_entry=f"Byman, D. {printed}. {URL}")
    assert found["identity_basis"] == page.TITLED


def test_an_address_that_spells_the_title_may_be_echoed_by_the_site():
    url = "https://www.brookings.edu/articles/why-drones-work-the-case-for-washingtons-weapon-of-choice/"
    echo = _html("Brookings", f"<p>We looked for {TITLE}.</p>")
    assert _discover(echo, final=url, url=url)["identity_basis"] == page.OTHER_TITLE
    assert _discover(_html(TITLE), final=url, url=url)["identity_basis"] == page.TITLED


@pytest.mark.parametrize("final, basis", [
    ("https://brookings.edu/archive/why-drones-work", page.EXISTS),
    ("https://loans.spam.example/landing/why-drones-work", page.OTHER_TITLE),
])
def test_a_link_alone_is_confirmed_only_on_its_own_site(final, basis):
    found = _discover(_html("Loans and more"), final=final, title="", raw_entry=f"{URL} (accessed 3 March 2021)")
    assert found["identity_basis"] == basis
