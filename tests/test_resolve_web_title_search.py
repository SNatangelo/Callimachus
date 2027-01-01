# tests/test_resolve_web_title_search.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A title missing from the archives stays grey; one missing from the web too turns orange."""

from __future__ import annotations

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.resolve import optional_discovery, resolve_finalize, service  # noqa: F401 - loads the package
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.providers import _found_page as found_page, cited_page, web_title_search as search

TITLE = "The influence of social pressure and nationality on public officials: Evidence from soccer"
REF = {
    "raw_entry": f"Dawson, P. (2012). {TITLE}. Journal of Sports Economics, 13(4), 345-370.",
    "title": TITLE, "year": 2012, "first_author": "Dawson", "source_kind": "article_like",
}
ALEX = {"via": "openalex_search", "status": "unverified", "reason": "no match"}
MISS = {"via": "crossref_metadata", "status": "unverified", "reason": "no match"}
OTHER = {"via": "dblp_search", "status": "unverified", "reason": "r",
         "matched_title": "Red cards and referee home bias", "matched_authors": ["Dawson, Peter"]}
SILENT = {"via": "crossref_metadata", "status": "unresolved", "reason": "HTTP 503 (transient)"}


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    for name in ("SEARXNG_URL", "CITATION_VERIFIER_SEARCH_BACKENDS", "MOJEEK_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv("CITATION_VERIFIER_RESOLVE_WEB_SEARCH", "1")
    monkeypatch.setattr(cited_page, "_read", _refused)


REAL_READ = cited_page._read


def _refused(url):
    raise OSError("the site refuses")


def _site(title, *, head="", body=""):
    """A reader that opens every address on one page."""
    page = f"<html><head><title>{title}</title>{head}</head><body><h1>{title}</h1>{body}</body></html>"
    return lambda url: (page.encode(), url)


def _meta(**fields):
    return "".join(f'<meta name="citation_{name}" content="{value}">' for name, value in fields.items())


def _page(title="Another page", content="A passage of the page."):
    return {"url": "https://example.org/x", "title": title, "content": content}


def _ask(answers, asked=None):
    def fake(query, max_results=10, backends=None, **_kwargs):
        name = backends[0] if backends else "tavily"
        if asked is not None:
            asked.append((name, query))
        rows = answers[name] if isinstance(answers, dict) else answers
        return rows, {"outcome": "refused" if rows is None else "answered",
                      "selected_backend": None if rows is None else name, "attempts": []}
    return fake


def _verdict(attempts, tag="unverified"):
    return bibliographic_verdict({"reference_status_tag": tag, "status": "unverified", "attempts": attempts})


@pytest.mark.parametrize("rows, basis", [
    ([_page()] * 3, search.TITLE_NOT_ON_WEB),
    # One page, about something else, is no search.
    ([_page()], None),
    ([_page(content="Officials and social pressure in soccer")] * 3, search.TITLE_NOT_ON_WEB),
    ([_page(title=TITLE)], search.TITLE_ON_WEB),
    # Looks like the work, and its site refuses: cut by the engine, changed in a word or two, or
    # resembling it beside the same first author.
    ([_page(title="The influence of social pressure and nationality on public officials: Evidence ...")] * 3, None),
    ([_page(title="Social pressure and nationality of officials in soccer", content="Peter Dawson")] * 3, None),
    ([_page(title="Social pressure and nationality of officials in soccer", content="Jane Roe")] * 3, search.TITLE_NOT_ON_WEB),
    # The same words in American spelling, or without the hyphen.
    ([_page(title="The influence of social-pressure and nationality on publick officials: Evidence from soccer")] * 3, None),
    # The web prints the main title without the subtitle, or cuts the title short.
    ([_page(title="The influence of social pressure and nationality on public officials - ScienceDirect", content="Abstract")] * 3, None),
    ([_page(title="The influence of social pressure ... - Europe PMC", content="Abstract")] * 3, None),
    ([_page(title="The influence ... - Europe PMC", content="Abstract")] * 3, search.TITLE_NOT_ON_WEB),
    ([_page(title="The influence of social ... - Europe PMC", content="Abstract")] * 3, search.TITLE_NOT_ON_WEB),
    ([_page(title="Influence of social pressure and ... - Europe PMC", content="Abstract")] * 3, search.TITLE_NOT_ON_WEB),
    ([], None),
    ([{"url": "https://example.org/x", "title": "Another page"}], None),
    (None, None),
])
def test_what_the_web_says_of_the_title_when_no_page_opens(rows, basis):
    found = search.discover(dict(REF), search_fn=_ask(rows))
    assert found.get("identity_basis") == basis
    assert found["status"] == ("unresolved" if rows is None else "unverified")


def test_a_page_that_prints_the_title_and_was_not_read_denies_nothing(monkeypatch):
    # The PDF of the work itself, listed with its file name.
    own = _page("dawson_2012_final.pdf", f"Working paper of the department, 2012. {TITLE}. Peter Dawson")
    read = _site("Red cards and referees", body=f"<p>{TITLE}</p>")
    rows = [{**CITING, "url": f"https://example.org/{at}"} for at in range(3)]
    ask = lambda rows, read_fn: search.discover(dict(REF), search_fn=_ask(rows), read_fn=read_fn).get("identity_basis")
    assert ask([own] * 3, _refused) is None
    assert ask(rows, read) == search.TITLE_NOT_ON_WEB
    assert ask([*rows, {**own, "url": "https://example.org/3"}], read) is None  # one page too many
    monkeypatch.setattr(search, "_OPENING_SECONDS", 0)
    assert ask(rows, read) is None


CITING = _page("Red cards and referees", f"[12] P. Dawson. {TITLE}. J. Sports Econ. 2012")
CUT = _page("The influence of social pressure and nationality on public officials: Evidence ...")
LOOSE = _page("Social pressure and nationality of officials in soccer", "Peter Dawson")


@pytest.mark.parametrize("row, site, basis", [
    # A paper, or a list of invented citations, that prints the entry.
    (CITING, _site("Red cards and referees", head=_meta(title="Red cards and referees", author="Roe, Jane"),
                   body=f"<p>[12] P. Dawson. {TITLE}. J. Sports Econ. 2012</p>"), search.TITLE_NOT_ON_WEB),
    (_page("Invented citations found in papers", f"{TITLE}. Peter Dawson. 2012"),
     _site("Invented citations found in papers", body=f"<p>{TITLE}</p><p>Peter Dawson</p>"), search.TITLE_NOT_ON_WEB),
    # The page of the work, whatever the search shows of it.
    (CITING, _site(TITLE), search.TITLE_ON_WEB),
    (CUT, _site(TITLE), search.TITLE_ON_WEB),
    (CUT, _site(TITLE.split(":")[0]), search.TITLE_ON_WEB),
    # A word or two changed needs the author; a title that only resembles it, one more field.
    (CUT, _site(TITLE.replace("public", "sport"), head=_meta(author="Dawson, Peter")), search.TITLE_ON_WEB),
    (CUT, _site(TITLE.replace("public", "sport"), head=_meta(author="Roe, Jane")), search.TITLE_NOT_ON_WEB),
    (LOOSE, _site(LOOSE["title"], head=_meta(author="Dawson, Peter", publication_date="2013/01/05")), search.TITLE_ON_WEB),
    (LOOSE, _site(LOOSE["title"], head=_meta(author="Dawson, Peter", publication_date="1999")), search.TITLE_NOT_ON_WEB),
    # The author of an entry further down is not the page's author.
    (LOOSE, _site(LOOSE["title"], body="<p>" + "word " * 400 + "Dawson 2012</p>"), search.TITLE_NOT_ON_WEB),
    # A consent form or a refusal says nothing of the page the search listed.
    (CUT, _site("Access to this page has been denied"), None),
    (_page(TITLE), _site("Access to this page has been denied"), search.TITLE_ON_WEB),
])
def test_an_opened_page_must_be_the_work(row, site, basis):
    found = search.discover(dict(REF), search_fn=_ask([row] * 3), read_fn=site)
    assert found.get("identity_basis") == basis


@pytest.mark.parametrize("cited, printed", [("Müller", "Mueller"), ("Mueller", "Müller"), ("Müller", "Muller"), ("Müller", "Müller")])
def test_a_surname_may_be_printed_without_its_umlaut(cited, printed):
    ref = dict(REF, authors=[f"{cited}, H."], first_author=cited)
    site = _site(TITLE.replace("public", "sport"), head=_meta(author=f"{printed}, Hans"))
    assert search.discover(ref, search_fn=_ask([CUT] * 3), read_fn=site)["identity_basis"] == search.TITLE_ON_WEB


def test_an_address_with_accents_is_sent_encoded(monkeypatch):
    from core.resolve import service
    sent = []
    monkeypatch.setattr(service, "_get_bytes_with_final_url", lambda url, **_: sent.append(url) or (200, b"", url))
    REAL_READ("https://example.org/società/a%20b?q=è&x=1#y")
    REAL_READ("https://müller.example/x")  # the host has an encoding of its own
    assert sent == ["https://example.org/societ%C3%A0/a%20b?q=%C3%A8&x=1#y", "https://müller.example/x"]


@pytest.mark.parametrize("entry", ["", f"{TITLE}. (2012). Journal of Sports Economics, 13(4), 345-370."])
def test_a_page_is_judged_for_an_entry_without_a_readable_author(entry):
    ref = dict(REF, authors=None, first_author=None, raw_entry=entry)
    page, final_url = found_page.read("https://example.org/x", _site(TITLE))
    assert "author" not in found_page.the_work(ref, TITLE, page, final_url).agrees_on
    page, final_url = found_page.read("https://example.org/x", _site("Red cards and referees"))
    assert found_page.the_work(ref, TITLE, page, final_url) is None


def _pdf(*blocks, title=None):
    import pymupdf
    with pymupdf.open() as document:
        page = document.new_page()
        for at, block in enumerate(blocks):
            page.insert_textbox((50, 50 + 90 * at, 500, 130 + 90 * at), block)
        if title:
            document.set_metadata({"title": title})
        return document.tobytes()


@pytest.mark.parametrize("body, basis", [
    (_pdf(TITLE, "Peter Dawson", "Abstract"), search.TITLE_ON_WEB),
    (_pdf("Working paper 7", "Peter Dawson", title=TITLE), search.TITLE_ON_WEB),
    (_pdf("Red cards and referees", "Jane Roe", f"[12] P. Dawson. {TITLE}. 2012"), search.TITLE_NOT_ON_WEB),
])
def test_a_pdf_is_titled_by_its_metadata_or_its_first_page(body, basis):
    found = search.discover(dict(REF), search_fn=_ask([CITING] * 3), read_fn=lambda url: (body, url))
    assert found.get("identity_basis") == basis


def test_few_pages_are_opened_and_none_twice(monkeypatch):
    from core.search import router
    monkeypatch.setenv("SEARXNG_URL", "http://127.0.0.1:8888")
    rows = [{**CUT, "url": f"https://example.org/{at}"} for at in range(6)]
    monkeypatch.setattr(router, "search_with_provenance", _ask({"searxng": rows[:2], "tavily": rows}))
    opened = []

    def site(url):
        opened.append(url)
        return _site(TITLE.replace("public", "sport"), head=_meta(author="Roe, Jane"))(url)

    # Three pages for each search; the one never opened keeps the search from denying the title.
    assert "identity_basis" not in search.discover(dict(REF), read_fn=site)
    assert opened == [row["url"] for row in rows[:5]]


DOI = "10.1177/1527002510000001"


@pytest.mark.parametrize("head, url, doi", [
    (_meta(doi=f"https://doi.org/{DOI}"), "https://example.org/x", DOI),
    ('<meta name="DC.Identifier" content="' + DOI + '">', "https://example.org/x", DOI),
    ("", f"https://example.org/doi/abs/{DOI}?journal=a", DOI),
    ("", f"https://example.org/content/pdf/{DOI}.pdf", DOI),
    ("", f"https://example.org/doi/{DOI}/full?journal=a", DOI),
    ("", f"https://example.org/content/{DOI}.full.pdf", DOI),
    ("", f"https://example.org/article/{DOI}/meta", DOI),
    ("", "https://example.org/x", None),
])
def test_the_page_hands_over_its_doi_and_its_text(head, url, doi):
    head += _meta(pdf_url="/x.pdf")
    found = search.discover(dict(REF), search_fn=_ask([{**_page(TITLE), "url": url}]),
                            read_fn=_site(TITLE, head=head, body="<p>doi:10.1/of.another.work</p>"))
    assert found.get("candidate_identifiers") == ({"doi": doi} if doi else None)
    assert found["fulltext_links"] == [
        {"url": "https://example.org/x.pdf", "content_type": "pdf"}, {"url": url, "content_type": "html"}]


REGISTERED = {
    "DOI": DOI, "title": [TITLE], "type": "journal-article", "container-title": ["Journal of Sports Economics"],
    "volume": "13", "issue": "4", "page": "345-370", "issued": {"date-parts": [[2012, 8]]},
    "author": [{"family": "Dawson", "given": "Peter", "sequence": "first"}],
}
ROSSI = [{"family": "Rossi", "given": "Anna", "sequence": "first"}]


@pytest.mark.parametrize("record, level, confirmed", [
    ({}, 2, True),
    ({"container-title": ["Journal of Botany"]}, 3, True),
    ({"author": ROSSI}, 0, False),
    ({"issued": {"date-parts": [[2005, 8]]}}, 0, False),
    ({"volume": "2", "page": "1-9"}, 0, False),
    ({"title": ["Red cards and referees in European football"]}, 0, False),
    (None, 0, False),
])
def test_the_doi_of_the_page_passes_the_usual_checks(monkeypatch, record, level, confirmed):
    import json
    import urllib.error

    from core.parse.parsing_common import default_parse_references
    from core.resolve.providers import crossref_metadata

    def get(url, *_args, **_kwargs):
        if "doi.org/doiRA/" in url:
            return 200, json.dumps([{"DOI": DOI, "RA": "Crossref"}])
        if "doi.org/api/handles/" in url:
            return 200, json.dumps({"responseCode": 1, "handle": DOI, "values": [
                {"type": "URL", "data": {"format": "string", "value": "https://example.org/x"}}]})
        assert "api.crossref.org/works/" in url
        if record is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        return 200, json.dumps({"message": REGISTERED | record})

    monkeypatch.setattr(service, "_get", get)
    monkeypatch.setattr(service, "_enrich_resolved_metadata", lambda ref, result, attempts, **_kwargs: result)
    monkeypatch.setattr(service, "_resolver_registry",
                        lambda: {"web_title_search": search, "crossref_metadata": crossref_metadata})
    monkeypatch.setattr(service, "_call_registry_resolver", lambda module, ref: module.discover(
        ref, search_fn=_ask([_page(TITLE)]), read_fn=_site(TITLE, head=_meta(doi=DOI))))
    ref = default_parse_references(REF["raw_entry"])[0]
    attempts = [MISS, ALEX]
    row = {"status": "unverified", "via": "openalex_search", "reason": "no match"}
    result = service._finalize_resolution(ref, optional_discovery._ask_web_last(ref, row, attempts), attempts)
    assert bibliographic_verdict(result, reference=ref)["level"] == level
    assert (result.get("resolved_identifier") or {}).get("value") == (DOI if confirmed else None)
    # A confirmed citation hands the page to Fetch; the others hand it nothing.
    assert ("https://example.org/x" in [link["url"] for link in result.get("fulltext_links") or ()]) is confirmed


def test_searxng_may_show_the_title_but_not_deny_it(monkeypatch):
    from core.search import router
    monkeypatch.setenv("SEARXNG_URL", "http://127.0.0.1:8888")
    asked = []
    monkeypatch.setattr(router, "search_with_provenance", _ask({"searxng": [_page(TITLE)], "tavily": [_page()]}, asked))
    assert search.discover(dict(REF))["identity_basis"] == search.TITLE_ON_WEB
    assert asked == [("searxng", f'"{TITLE}"')]
    asked.clear()
    monkeypatch.setattr(router, "search_with_provenance", _ask({"searxng": [_page()], "tavily": None}, asked))
    assert "identity_basis" not in search.discover(dict(REF))
    assert [name for name, _query in asked] == ["searxng", "tavily"]
    monkeypatch.delenv("TAVILY_API_KEY")
    monkeypatch.setenv("MOJEEK_API_KEY", "k")
    assert not search.supports(dict(REF))


@pytest.mark.parametrize("change", [
    {"doi": "10.1/x"}, {"year": None}, {"year": 1931}, {"year": 2999}, {"first_author": None},
    {"source_kind": "webpage_like"}, {"source_kind": "report_like"},
    {"year": 1978},
    {"title": "Social pressure on officials", "raw_entry": "Dawson, P. (2012). Social pressure on officials. J. 1(2), 3-4."},
    *({"raw_entry": f"Dawson, P. (2012). {TITLE}{end}"} for end in (
        ". University of Bath, Tech. Rep. 12", " (Doctoral dissertation)", " [in Russian]", ". Manuscript submitted for publication",
        ". In J. Smith (Ed.), Sports economics (pp. 1-20). Wiley", ". Poster presented at the annual meeting",
        ". US Patent 1,234,567", ". Keynote at the Sports Forum", ". The Local Gazette, 4 March 2012",
        ". The Local Gazette, March 4, 2012", " [Computer software]",
        ". J. Sports Econ. 13(4), 345-370. Italian.", ". [Article in Italian] J. Sports Econ. 13(4)",
        ". J. Sports Econ. 13(4) (in Italian, with English summary)")),
    {"raw_entry": f"Dawson P. [{TITLE}]. J Sports Econ. 2012;13(4):345-70."},
])
def test_works_often_missing_from_the_web_are_not_asked_about(change):
    assert search.supports(dict(REF))
    assert not search.supports(REF | change)


def test_switch_off_asks_nothing(monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_RESOLVE_WEB_SEARCH", "0")
    assert not search.supports(dict(REF))


@pytest.mark.parametrize("attempts, asked", [
    ([MISS, ALEX], True),
    ([MISS, OTHER], True),
    ([MISS, ALEX, {"via": "scholar_archive_search", "status": "unresolved", "reason": "anti-bot circuit open"}], True),
    ([], False),
    ([MISS], False),
    ([MISS, MISS | {"via": "crossref_search"}], False),
    ([SILENT, ALEX], False),
    ([MISS, ALEX, {"via": "dblp_search", "status": "unresolved", "reason": "TimeoutError"}], False),
    ([MISS, ALEX, {"via": "semantic_scholar", "status": "unresolved", "reason": "rate_limit_deferred"}], False),
    ([MISS, ALEX, {"via": "resolver_exception", "status": "unresolved", "reason": "bug"}], False),
    ([MISS, {**OTHER, "matched_title": TITLE.replace("public ", "")}], False),
    ([MISS, {**OTHER, "matched_title": "Social pressure and nationality of officials in soccer"}], False),
])
def test_resolve_asks_only_when_the_archives_answered_and_know_nothing(monkeypatch, attempts, asked):
    monkeypatch.setattr(service, "_resolver_registry", lambda: {"web_title_search": search})
    monkeypatch.setattr(service, "_call_registry_resolver",
                        lambda module, ref: module.discover(ref, search_fn=_ask([_page()] * 3)))
    row = {"status": "unverified", "via": "x", "reason": "r",
           "matched_title": attempts[-1].get("matched_title") if attempts else None}
    kept = list(attempts)
    assert optional_discovery._ask_web_last(dict(REF), row, kept) is row
    verdict = _verdict(kept)
    assert (len(kept) > len(attempts)) is asked
    assert (verdict["level"], verdict["code"]) == ((4, "title_never_found") if asked else (0, "not_verified"))


@pytest.mark.parametrize("basis, asked", [
    (None, False), ("cited_page_not_read", False), ("cited_page_title_in_text", False), ("cited_page_other_title", True)])
def test_a_cited_address_must_have_been_read_and_show_another_title(basis, asked):
    page = {"via": "cited_page", "status": "unverified", "identity_basis": basis, "reason": "HTTP 403"}
    attempts = [MISS, ALEX, *([page] if basis else [])]
    assert search.archives_know_nothing(REF | {"url": "https://example.org/a"}, attempts) is asked
    printed = {"raw_entry": REF["raw_entry"] + " https://example.org/a"}  # an address Parse left in the entry
    assert search.archives_know_nothing(REF | printed, attempts) is asked
    if asked:
        verdict = _verdict([*attempts, {"via": search.NAME, "status": "unverified", "identity_basis": search.TITLE_NOT_ON_WEB}])
        assert [finding["code"] for finding in verdict["findings"]] == [search.TITLE_NOT_ON_WEB, basis]


@pytest.mark.parametrize("via, name", [
    ("semantic_scholar_search", "Semantic Scholar"), ("dblp_search", "DBLP"), ("arxiv_search", "arXiv"),
    ("openalex_search", "OpenAlex"), ("core_search", "CORE"), ("datacite_search", "DataCite"), ("lens_search", "Lens")])
def test_a_grey_row_names_the_secondary_archives_that_never_answered(via, name):
    silent = {"via": via, "status": "unresolved", "reason": "rate_limit_deferred (no request sent)"}
    note = {"code": "search_incomplete", "params": {"searches": [name]}}
    assert _verdict([MISS, silent]) == {"level": 0, "code": "not_verified", "findings": [note]}
    assert _verdict([SILENT, silent])["findings"][0]["params"]["searches"] == sorted(["Crossref", name])
    # Answered at the second request, or the work was found anyway: nothing to tell.
    assert _verdict([silent, MISS | {"via": via}])["findings"] == []
    assert note not in _verdict([MISS, silent], tag="verified")["findings"]


def test_two_kinds_of_not_found():
    missing = {"via": search.NAME, "status": "unverified", "identity_basis": search.TITLE_NOT_ON_WEB}
    seen = missing | {"identity_basis": search.TITLE_ON_WEB}
    assert _verdict([MISS])["findings"] == []
    assert _verdict([MISS, seen]) == {
        "level": 0, "code": "not_verified", "findings": [{"code": search.TITLE_ON_WEB, "params": {}}]}
    assert _verdict([MISS, ALEX, missing]) == {
        "level": 4, "code": "title_never_found", "findings": [{"code": search.TITLE_NOT_ON_WEB, "params": {}}]}
    # An archive that never answered, or a work of a kind archives seldom know, is no accusation.
    assert _verdict([SILENT, ALEX, missing])["code"] == "not_verified"
    crashed = {"via": "resolver_exception", "status": "unresolved", "reason": "bug"}
    assert _verdict([MISS, ALEX, crashed, missing]) == {
        "level": 0, "code": "not_verified", "findings": [{"code": "internal_error", "params": {}}]}
    assert _verdict([MISS, ALEX, missing], tag="unverified_low_indexability")["code"] == "not_verified"
    assert _verdict([MISS, ALEX, missing], tag="verified")["code"] != "title_never_found"


@pytest.mark.parametrize(("raw_author", "authors"), [
    ("Dawson, R.", ["Dawson, R."]),
    ("Anh Tuan Nguyen, and Chao Qin.", ["Anh Tuan Nguyen", "Chao Qin"]),
])
def test_the_head_of_the_author_list_is_the_first_author(monkeypatch, raw_author, authors):
    monkeypatch.setenv("CITATION_VERIFIER_RESOLVE_WEB_SEARCH", "1")
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    entry = REF | {"first_author": None, "raw_entry": f"{raw_author} {TITLE}. 2012."}
    assert search.supports(entry | {"authors": authors})
    assert not search.supports(entry | {"authors": None})
    assert not search.supports(entry | {"authors": ["Somebody Else"]})


INDEXED = {**REF, "cited_coordinates": [
    {"kind": "container", "raw_value": "Journal of Sports Economics"},
    {"kind": "volume", "raw_value": "13", "normalized_value": "13"}]}
CLOSE = TITLE.replace("public", "sport")


@pytest.mark.parametrize("row, site, basis", [
    # The words a site writes before the title are not part of it.
    (_page(f"View of {TITLE}"), _site(f"View of {TITLE}"), search.TITLE_ON_WEB),
    (CUT, _site(f"(PDF) {CLOSE}", head=_meta(author="Dawson, Peter")), search.TITLE_ON_WEB),
    # The title stands below the name of the journal, and nobody is named.
    (CITING, _site("Journal of Sports Economics", body=f"<h2>{CLOSE}</h2>"), None),
    (CITING, _site("Journal of Sports Economics", body="<h2>Red cards</h2>" * 3 + f"<h2>{CLOSE}</h2>"),
     search.TITLE_NOT_ON_WEB),
    # Nearly the title, beside an author who is another person.
    (_page("Journal of Sports Economics", CITING["content"]),
     _site("Journal of Sports Economics", head=_meta(author="Roe, Jane"), body=f"<h2>{CLOSE}</h2>"),
     search.TITLE_NOT_ON_WEB),
    # The site calls its own staff the author; the byline names the cited one.
    (CUT, _site(CLOSE, head='<meta name="author" content="admin">', body="<p>Peter Dawson</p>"), search.TITLE_ON_WEB),
    # Chosen by its passage, and the page only asks for consent.
    (CITING, _site("We value your privacy", body="<p>Accept all cookies</p>"), None),
    # The index of the cited volume prints the title; that of another volume, or journal, is any page.
    (CITING, _site("Vol. 13 No. 4 (2012) | Journal of Sports Economics", body=f"<p>{TITLE}</p>"), None),
    (_page("Vol. 12 No. 4 (2011) | Journal of Sports Economics", CITING["content"]),
     _site("Vol. 12 No. 4 (2011) | Journal of Sports Economics", body=f"<p>{TITLE}</p>"),
     search.TITLE_NOT_ON_WEB),
    (CITING, _site("Vol. 13 No. 4 (2012) | Journal of Red Cards", body=f"<p>{TITLE}</p>"), search.TITLE_NOT_ON_WEB),
])
def test_a_page_that_may_be_the_work_denies_nothing(row, site, basis):
    found = search.discover(dict(INDEXED), search_fn=_ask([row] * 3), read_fn=site)
    assert found.get("identity_basis") == basis


def test_a_word_broken_at_the_end_of_a_line_is_one_word():
    broken = TITLE.replace("pressure", "pres- sure").replace("nationality", "nation- ality").replace("officials", "offi- cials")
    assert found_page.title_share(TITLE, broken) == 1
    for title in ("Short- and long-term effects of statins", "Pre- and postoperative care in children"):
        assert found_page.title_share(title, title) == 1


@pytest.mark.parametrize("page", [
    "Internal Server Error", "Welcome to nginx!", "Sito in manutenzione", "Accesso con SPID", "Something went wrong"])
def test_a_page_that_shows_no_work_denies_nothing(page):
    found = search.discover(dict(REF), search_fn=_ask([CUT] * 3), read_fn=_site(page))
    assert found.get("identity_basis") is None


def _after(ending):
    return {**REF, "raw_entry": f"Dawson, P. (2012). {TITLE}. {ending}"}


@pytest.mark.parametrize("ending, asked", [
    ("In Handbook of decentralised diagnostics (pp. 45-60). Minerva.", False),
    ("In: Sport and its public, 2nd ed. (Vol. 2, pp. 45-60). Minerva.", False),
    ("Atti del XXI Congresso Nazionale SIN, Bologna.", False),
    ("In Proceedings of the 12th Conference on Sport (pp. 45-60).", True),
    ("In ECCV 2020 (pp. 45-60).", True),
    ("In Advances in Neural Information Processing Systems (pp. 45-60).", True),
    ("Rivista di sport, 13(4), 345-370. Italiano.", False),
    ("Z Sport. 2012;13(4):345-70. Ger.", False),
    ("Journal of Sports Economics, 13(4), 345-370.", True),
])
def test_chapters_and_talks_are_seldom_on_a_page_of_their_own(ending, asked):
    assert search.supports(_after(ending)) is asked
