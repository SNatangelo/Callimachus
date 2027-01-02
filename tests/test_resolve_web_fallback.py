# tests/test_resolve_web_fallback.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Last-resort web search: off by default, confirms only on the cited body's site."""

from __future__ import annotations

import urllib.error

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.resolve import resolve_finalize  # noqa: F401 - loads the resolver package
from core.resolve.providers import web_fallback as web

TITLE = "Why Drones Work: The Case for Washington's Weapon of Choice"
PAGE = "https://www.brookings.edu/articles/why-drones-work/"
BYMAN = {
    "raw_entry": f"Byman, D. (2013). {TITLE}. Brookings Institution.",
    "title": TITLE, "year": 2013, "authors": ["Byman, D."],
}
WHO_TITLE = "Preventing suicide: A global imperative"
WHO = {
    "raw_entry": f"World Health Organization (WHO). (n.d.). {WHO_TITLE}. Retrieved from https://www.who.int/x/",
    "title": WHO_TITLE, "url": "https://www.who.int/x/",
}


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    monkeypatch.delenv("CITATION_VERIFIER_SEARCH_BACKENDS", raising=False)
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setenv(web.ENV_ENABLED, "1")


def _html(title=TITLE, byline="Daniel L. Byman", date="June 17, 2013", head="", site="Brookings"):
    return (f"<html><head><title>{title} | {site}</title>{head}</head>"
            f"<body><h1>{title}</h1><p>{byline}</p><p>{date}</p><p>Text.</p></body></html>")


def _discover(ref, body, url=PAGE, title=None, final=None):
    def search(_query, max_results=10):
        return [{"url": url, "title": title or ref["title"]}], {
            "outcome": "answered", "selected_backend": "tavily",
            "attempts": [{"backend": "tavily", "outcome": "answered"}],
        }

    def read(asked):
        if isinstance(body, Exception):
            raise body
        return body, final or asked

    return web.discover(dict(ref), search_fn=search, read_fn=read)


def test_off_by_default_and_without_a_service(monkeypatch):
    assert web.supports(dict(BYMAN))
    for value in ("", "0", "off"):
        monkeypatch.setenv(web.ENV_ENABLED, value)
        assert not web.supports(dict(BYMAN))
    monkeypatch.delenv(web.ENV_ENABLED)
    assert not web.supports(dict(BYMAN))
    monkeypatch.setenv(web.ENV_ENABLED, "1")
    monkeypatch.delenv("TAVILY_API_KEY")
    assert not web.supports(dict(BYMAN))
    monkeypatch.setenv("SEARXNG_URL", "http://localhost:8888")
    assert web.supports(dict(BYMAN))


@pytest.mark.parametrize("change", [
    {"doi": "10.1/x"}, {"pmid": "1"}, {"isbn": "9780306406157"},
    {"title": "Drones"}, {"title": "Another title altogether here"},
    {"raw_entry": f"Byman, D. (2013). {TITLE}. Foreign Affairs, 92(4), 32-43."},
    {"raw_entry": f"Byman, D. (2013). {TITLE}. In J. Doe (Ed.), The Book. Brookings."},
    {"raw_entry": f"{TITLE}. Brookings Institution, 2013."},
])
def test_citations_left_to_the_archives(change):
    assert not web.supports({**BYMAN, **change})


def test_matching_official_page_confirms_with_capped_confidence():
    found = _discover(BYMAN, _html())
    assert found["status"] == "resolved"
    assert found["resolution_basis"] == "institutional_web"
    assert found["existence_confidence"] == "medium"
    assert found["fulltext_links"] == [{"url": PAGE, "content_type": "html"}]


@pytest.mark.parametrize("page", [
    _html(byline="Jane Doe"),
    _html(byline="Robert Byman"),
    _html(byline=""),
    _html(title="Why Drones Fail: The Case Against Washington's Weapon of Choice"),
    _html(date="June 17, 2012"),
    _html(date=""),
    # Another person on the page, near or far, is not its declared author.
    _html(byline="Moderated by David Byman", head='<meta name="author" content="Jane Doe">'),
    _html(byline="Jane Doe " + "word " * 40 + "David Byman"),
    # Without declared authors only the "By ..." line names them.
    _html(byline="By Jane Doe. Moderated by David Byman"),
    _html(byline="By Jane Doe. Thanks to David Byman"),
    _html(byline="Moderated by David Byman"),
    _html(byline="Experts: David Byman"),
    _html(byline="Jane Doe. Translation by David Byman"),
    _html(date="In June 2013 the policy changed"),
    _html(date="word " * 40 + "June 17, 2013"),
    # A year in the text is not the page's date.
    _html(date="In 2013 the market 2013 changed"),
    # Another item's date is not this page's, nor is the footer's.
    _html(date="", head='<meta name="article:published_time" content="2012-06-17">'
                        '<script>{"datePublished": "2013-01-01"}</script>'),
    _html(date="Copyright \u00a9 2013 The Brookings Institution"),
    # The year closest to the title is the page's own.
    _html(date="June 17, 2012. See also our 2013 series"),
    # A later declared date may only be an update of the page.
    _html(head='<meta name="citation_publication_date" content="2015/06/17">'),
    # The structured record of this very page names somebody else.
    _html(head='<script type="application/ld+json">{"headline": "%s", "creator": ["Jane Doe"]}</script>' % TITLE),
    # That of another item on the page names nobody for this one.
    _html(byline="", head='<script type="application/ld+json">'
                          '{"headline": "Another article", "creator": ["Daniel L. Byman"]}</script>'),
])
def test_any_difference_leaves_the_citation_unresolved(page):
    assert _discover(BYMAN, page)["status"] == "unverified"


RECORD = '<script type="application/ld+json">{"headline": "%s", "datePublished": "%s-06-17", "creator": ["Daniel L. Byman"]}</script>'


def _level(ref, found, tmp_path):
    from core.resolve import service as resolve
    from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata
    from core.resolve.bibliographic_verdict import bibliographic_verdict

    from core.infra.db.repository import RunRepository

    ref = dict(ref, id="r1", ref_number=1)
    final = resolve._finalize_resolution(ref, found, [found])
    repo = RunRepository.create(
        str(tmp_path), run_id="web-search", input_path="input.pdf",
        input_sha256="input-sha", accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture")
    try:
        repo.replace_parse_payload(
            claims=[], references=[{"id": "r1", "ref_number": 1, "raw_entry": ref["raw_entry"]}], citations=[])
        repo.upsert_resolve_result("r1", final)
        assert repo.resolve_payload_map()["r1"]["status"] == final["status"]
    finally:
        repo.close()
    integrity = reconcile_bibliographic_metadata(ref, final, run_year=2026)
    verdict = bibliographic_verdict({**final, "bibliographic_integrity": integrity}, reference=ref)
    return verdict["level"], [row for row in verdict["findings"] if row["params"].get("field") == "year"]


def test_an_earlier_declared_year_is_a_wrong_year(monkeypatch, tmp_path):
    from core.resolve import service as resolve

    monkeypatch.setattr(resolve, "_get", lambda *_a, **_k: (404, "{}"))
    # The author stands after a subtitle: only the page's own record names him.
    page = _html(byline="Subtitle of the page. Daniel L. Byman", date="", head=RECORD % (TITLE, 2011))
    found = _discover(BYMAN, page)
    assert (found["status"], found["matched_year"]) == ("resolved", 2011)
    level, year = _level(BYMAN, found, tmp_path)
    assert (level, {row["code"] for row in year}) == (3, {"field_mismatch", "year_mismatch"})
    assert (year[0]["params"]["cited"], year[0]["params"]["registered"]) == ("2013", "2011")
    # One year apart, on either side, is tolerated and noted.
    for other in (2012, 2014):
        found = _discover(BYMAN, _html(byline="", date="", head=RECORD % (TITLE, other)))
        assert found["matched_year"] == other
        level, year = _level(BYMAN, found, tmp_path / str(other))
        assert (level, [row["code"] for row in year]) == (2, ["field_difference_innocuous"])
    # With the cited year the same page confirms, and nothing is reported.
    found = _discover(BYMAN, _html(byline="", date="", head=RECORD % (TITLE, 2013)))
    assert "matched_year" not in found
    assert _level(BYMAN, found, tmp_path / "same_year")[0] < 3


def test_another_year_of_an_organisation_is_another_edition():
    who = dict(WHO, year=2016, raw_entry=WHO["raw_entry"].replace("n.d.", "2016"))
    page = _html(title=WHO_TITLE, byline="World Health Organization", date="", head=RECORD % (WHO_TITLE, 2014))
    assert _discover(who, page, url="https://www.who.int/y/")["status"] == "unverified"


EARLIER = _html(date="", head=RECORD % (TITLE, 2011))


def _discover_all(pages):
    """``pages`` maps each address to its page, or to the HTTP status it answers."""
    def read(url):
        if isinstance(pages[url], int):
            raise urllib.error.HTTPError(url, pages[url], "refused", {}, None)
        return pages[url], url

    search = lambda _q, max_results=10: ([{"url": url, "title": TITLE} for url in pages], {  # noqa: E731
        "outcome": "answered", "selected_backend": "tavily", "attempts": [{"backend": "tavily", "outcome": "answered"}]})
    return web.discover(dict(BYMAN), search_fn=search, read_fn=read)


def test_the_cited_year_on_a_later_page_wins():
    found = _discover_all({PAGE: EARLIER, PAGE + "2": _html()})
    assert found["status"] == "resolved" and "matched_year" not in found


@pytest.mark.parametrize("others", [
    {PAGE + "2": 403}, {PAGE + "2": 404}, {PAGE + "final.pdf": ""},
    {PAGE + "2": EARLIER, PAGE + "3": EARLIER, PAGE + "4": _html()},
    {PAGE + "2": _html(date="", head=RECORD % (TITLE, 2010))},
    {PAGE + "2": "<html><title>Just a moment</title></html>"},
])
def test_another_page_that_could_be_the_cited_edition_leaves_the_year_open(others):
    assert _discover_all({PAGE: EARLIER})["matched_year"] == 2011
    assert _discover_all({PAGE: EARLIER, **others})["status"] == "unverified"


@pytest.mark.parametrize("page", [
    # The cited year is printed beside the title.
    _html(head=RECORD % (TITLE, 2011)),
    _html(date="17.06.2013", head=RECORD % (TITLE, 2011)),
    _html(date="Published: 2013", head=RECORD % (TITLE, 2011)),
    _html(date="Policy Paper 2013", head=RECORD % (TITLE, 2011)),
    # The only declared date belongs to another item, or to no item.
    _html(date="", head=RECORD % ("Another article", 2012)),
    _html(date="", head='<meta name="date" content="2012-06-17">'),
])
def test_only_the_record_of_the_work_gives_another_year(page):
    assert _discover(BYMAN, page)["status"] == "unverified"


def test_a_review_of_the_work_is_not_the_work():
    ref = dict(BYMAN, authors=["Smith, J."], raw_entry=BYMAN["raw_entry"].replace("Byman, D.", "Smith, J."))
    assert _discover(ref, _html(byline="John Smith"))["status"] == "resolved"
    assert _discover(ref, _html(title="Book Review - " + TITLE, byline="John Smith"))["status"] == "unverified"


def test_years_further_from_the_title_do_not_matter():
    assert _discover(BYMAN, _html(date="June 17, 2013. Strikes since 2004"))["status"] == "resolved"


def test_a_byline_introduced_by_by_names_the_author():
    assert _discover(BYMAN, _html(byline="June 17, 2013 By Daniel L. Byman"))["status"] == "resolved"


def test_every_cited_coauthor_must_be_named():
    ref = {**BYMAN, "raw_entry": f"Byman, D., & Roe, J. (2013). {TITLE}. Brookings Institution."}
    assert _discover(ref, _html())["status"] == "unverified"
    assert _discover(ref, _html(byline="Daniel L. Byman. Photo by Jane Roe"))["status"] == "unverified"
    assert _discover(ref, _html(byline="Daniel L. Byman. Thanks to Jane Roe"))["status"] == "unverified"
    assert _discover(ref, _html(byline="Daniel L. Byman and Jane Roe"))["status"] == "resolved"


@pytest.mark.parametrize("url", [
    "https://www.csis.org/why-drones-work/",
    "https://brookings.wordpress.com/why-drones-work/",
    "https://brookings.edu.example.com/why-drones-work/",
    "https://www.brookings.edu/why-drones-work.pdf",
])
def test_pages_elsewhere_are_not_read(url):
    assert _discover(BYMAN, AssertionError("must not be read"), url=url)["status"] == "unverified"


def test_redirect_to_another_site_does_not_confirm():
    assert _discover(BYMAN, _html(), final="https://www.csis.org/x")["status"] == "unverified"


def test_organisation_must_own_the_site():
    page = _html(title=WHO_TITLE, byline="", date="", site="World Health Organization")
    assert _discover(WHO, page, url="https://www.who.int/y")["status"] == "resolved"
    assert _discover(WHO, page, url="https://www.paho.org/y")["status"] == "unverified"


def test_organisation_sharing_only_initials_does_not_confirm():
    page = _html(title=WHO_TITLE, byline="", date="", site="Women Helping Others")
    assert _discover(WHO, page, url="https://www.who.int/y")["status"] == "unverified"


@pytest.mark.parametrize("body, host", [
    ("Institute for Invented Studies", "institute.org"), ("Shell Foundation", "shell.com"),
    ("United Nations Development Programme", "united.com"), ("Apple Research Institute", "apple.com"),
])
def test_one_word_of_an_organisation_does_not_own_the_site(body, host):
    title = "Global Annual Impact Report 2022"
    ref = {"raw_entry": f"{body}. (2022). {title}.", "title": title, "year": 2022, "authors": [body]}
    assert not web._on_cited_site(ref, f"https://www.{host}/r", f"{body}. (2022). ", ".", True)


@pytest.mark.parametrize("host, name", [
    ("linkedin.com", "LinkedIn"), ("researchgate.net", "ResearchGate"), ("medium.com", "Medium"),
    ("sites.google.com", "Google")])
def test_a_site_where_anybody_publishes_is_no_cited_body(host, name):
    assert not web._on_cited_site(BYMAN, f"https://{host}/x", "Byman, D. ", f". {name}.", False)


@pytest.mark.parametrize("cited, url, same", [
    ("https://medium.com/@a/post-1", "https://medium.com/@b/post-2", False),
    ("https://medium.com/@a/post-1", "https://www.medium.com/@a/post-1/", True),
    ("https://github.com/org/repo", "https://github.com/org/repo/blob/main/README.md", True),
    ("https://github.com/org/repo", "https://github.com/org/repo-2", False),
    ("https://roe.wordpress.com/2021/post", "https://roe.wordpress.com/2021/post", True),
    ("https://www.linkedin.com/", "https://www.linkedin.com/pulse/post-b", False),
    ("https://www.linkedin.com/pulse", "https://www.linkedin.com/pulse/post-b", False),
    ("https://www.youtube.com/watch?v=A", "https://www.youtube.com/watch?v=B", False),
    ("https://www.youtube.com/watch?v=A", "https://www.youtube.com/watch?v=A", True),
    ("https://www.reddit.com/r/science", "https://www.reddit.com/r/science/comments/1/x", False),
    ("https://sites.google.com/view/a", "https://sites.google.com/view/a/papers", True),
    ("https://github.com/roe", "https://github.com/roe/other", False),
    ("https://x.com/a/status/1", "https://x.com/b/status/2", False),
    ("https://sites.google.com/view/a", "https://sites.google.com/view/b", False),
    ("https://web.archive.org/web/2020/http://a.org", "https://web.archive.org/web/2021/http://b.org", False),
    ("https://wordpress.com", "https://roe.wordpress.com/2021/post", False),
    ("https://example.org/a", "https://example.org/b", True),  # the body's own site
])
def test_a_link_to_a_shared_site_vouches_only_for_the_cited_page(cited, url, same):
    assert web._on_cited_site({**BYMAN, "url": cited}, url, "Byman, D. ", "", False) is same


def test_personal_author_site_needs_the_whole_publisher_name():
    after = ". New York: Free Press."
    for host in ("york.ac.uk", "press.com", "new.com"):
        assert not web._on_cited_site(BYMAN, f"https://{host}/x", "Byman, D. ", after, False)
    place = ". Cambridge, MA: MIT Press."
    assert not web._on_cited_site(BYMAN, "https://www.cambridge.org/x", "Byman, D. ", place, False)
    assert web._on_cited_site(BYMAN, "https://mitpress.org/x", "Byman, D. ", place, False)


def test_no_usable_search_service_is_not_a_miss(monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_SEARCH_BACKENDS", "nothing-known")
    assert _discover(BYMAN, _html())["status"] == "unresolved"


def test_page_without_a_year_only_counts_at_the_cited_address():
    ref = {**BYMAN, "url": PAGE}
    assert _discover(ref, _html(date=""))["status"] == "resolved"
    assert _discover(ref, _html(date=""), url=PAGE + "other/")["status"] == "unverified"


@pytest.mark.parametrize("failure, status", [
    (TimeoutError(), "unresolved"),
    (urllib.error.HTTPError(PAGE, 503, "x", None, None), "unresolved"),
    (urllib.error.HTTPError(PAGE, 403, "x", None, None), "unverified"),
])
def test_unreadable_page_never_confirms(failure, status):
    assert _discover(BYMAN, failure)["status"] == status


def test_silent_search_is_retryable():
    silent = lambda _q, max_results=10: (None, {"outcome": "no_answer", "selected_backend": None, "attempts": []})  # noqa: E731
    assert web.discover(dict(BYMAN), search_fn=silent)["status"] == "unresolved"


@pytest.mark.parametrize("prior, web_status, asked, status", [
    (None, "resolved", True, "resolved"),
    (None, "unverified", True, "unverified"),
    (None, "unresolved", True, "unverified"),
    # An archive that knows of nothing is not a finding.
    ({"status": "unverified", "via": "crossref", "reason": "no match"}, "resolved", True, "resolved"),
    # What another route found, or refuted, stands.
    ({"status": "unverified", "via": "crossref", "reason": "x", "matched_title": TITLE}, "resolved", False, "unverified"),
    ({"status": "not_found", "via": "doi.org", "reason": "x", "_hard_identifier_error": True}, "resolved", False, "not_found"),
])
def test_resolve_asks_the_web_only_when_nothing_else_answered(monkeypatch, prior, web_status, asked, status):
    from core.resolve import optional_discovery, service as resolve

    calls = []

    class Web:
        NAME = "web_fallback_search"

        def supports(self, _ref):
            return True

        def discover(self, _ref):
            calls.append("web")
            return {
                "status": web_status, "via": self.NAME, "reason": "r", "matched_title": TITLE,
                "resolution_basis": "institutional_web", "existence_confidence": "medium",
            }

    monkeypatch.setattr(resolve, "_call_registry_resolver", lambda module, ref: module.discover(ref))
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"web_fallback_search": Web()})
    monkeypatch.setattr(resolve.resolver_policy, "canonical_companion_modules", lambda *a, **k: [])
    monkeypatch.setattr(optional_discovery, "_confirm_book", lambda _ref: None)
    outcome = resolve._complete_discovery_after_optional(
        dict(BYMAN, id="r1", source_type="report"), prior, [], discovery_only=True)["result"]
    assert calls == (["web"] if asked else [])
    assert outcome["status"] == status


@pytest.mark.parametrize("answer", ["silent", "gives up", "candidate"])
def test_web_is_asked_only_after_a_paused_archive_has_answered(monkeypatch, answer):
    from core.resolve import http, optional_discovery, resolve_entry
    calls = []

    class Archive:
        NAME = "openalex_search"

        def discover(self, _ref):
            calls.append("archive")
            if answer == "candidate":
                return {"status": "unverified", "via": self.NAME, "reason": "r", "matched_title": "Other"}

    class Web:
        NAME = "web_fallback_search"

        def supports(self, _ref):
            return True

        def discover(self, _ref):
            calls.append("web")
            return {"status": "resolved", "via": self.NAME, "reason": "r", "matched_title": TITLE,
                    "resolution_basis": "institutional_web", "existence_confidence": "medium"}

    monkeypatch.setattr(resolve, "_call_registry_resolver", lambda module, ref: module.discover(ref))
    monkeypatch.setattr(resolve, "_resolver_registry", lambda: {"web_fallback_search": Web()})
    monkeypatch.setattr(resolve.resolver_policy, "canonical_companion_modules", lambda *a, **k: [])
    monkeypatch.setattr(optional_discovery, "_confirm_book", lambda _ref: None)
    ref = dict(BYMAN, id="r1", source_type="report")
    tail = resolve._complete_discovery_after_optional(
        ref, None, [], discovery_only=True, providers_pending=True)
    assert calls == [] and tail["result"]["status"] != "resolved"

    paused = resolve_entry.ProviderDeferredWork(
        kind="discovery_provider",
        tasks=[(http.ProviderCooldownDeferred(provider="openalex", not_before=1.0), Archive())],
        state={"ref": ref, "result": tail["result"], "attempts": tail["attempts"],
               "discovery_only": True, "tail_complete": True})
    if answer == "candidate":
        outcome = resolve_entry.resume_semantic_scholar_cooldown(paused, "openalex")
        assert calls == ["archive"] and outcome["result"]["status"] != "resolved"
        return
    if answer == "silent":
        outcome = resolve_entry.resume_semantic_scholar_cooldown(paused, "openalex")
        assert calls == ["archive", "web"]
    else:
        outcome = optional_discovery.exhaust_provider_cooldown(paused, "openalex", reason="limit")
        assert calls == ["web"]
    assert outcome["result"]["via"] == "web_fallback_search"
