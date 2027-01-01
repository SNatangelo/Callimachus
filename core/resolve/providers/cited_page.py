# core/resolve/providers/cited_page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Open the web page a citation links to, when no archive knows the work.

Grey literature often gives nothing but an address. The page confirms the
citation when it opens at that address and

  1. is titled as the citation says, or prints that title as its main heading;
  2. or prints the whole cited title in its text, when the title is long enough
     not to occur there by chance: the work exists, but the page may only name it;
  3. or links to the work under that title: the work exists, but the page is not it;
  4. or, for an entry that is only a link, has a title of its own to report.

The page may only confirm. A page that has moved, does not open, asks to sign in
or carries another title leaves the citation as it was, with a note that says
what is there: pages change, so none of this is evidence against the citation.
A page whose own bibliographic record names other authors or another year does
not confirm it either.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.parse

from core.resolve.book_catalog_confirmation import _contains, _words
from core.resolve.matching.profiles import _journal_issue_eligible
from core.resolve.sources_identity_titles import _first_author_surname

from . import clinical_trials as _clinical_trials
from . import pmlr_landing as _pmlr_landing
from . import tmlr as _tmlr
from . import web_fallback as _web
from ..word_lists import word_list

NAME = "cited_page"
RESOLVE_NAME = "cited_page"
MANIFEST = {"origin": "webfetch"}
# Invoked only through its dedicated gate, after every archive.
OPTIONAL_STAGE = False

# ``identity_basis`` of the attempt: what was found at the cited address.
TITLED = "cited_page_titled"
TITLED_WITH_AUTHOR = "cited_page_titled_with_author"
LISTED = "cited_page_links_to_work"
IN_TEXT = "cited_page_title_in_text"
IN_TEXT_WITH_AUTHOR = "cited_page_title_in_text_with_author"
OTHER_EDITION = "cited_page_other_edition"
EXISTS = "cited_page_exists"
OTHER_TITLE = "cited_page_other_title"
OTHER_RECORD = "cited_page_other_record"
NOT_READ = "cited_page_not_read"
FINDINGS = frozenset({
    TITLED, TITLED_WITH_AUTHOR, LISTED, IN_TEXT, IN_TEXT_WITH_AUTHOR, OTHER_EDITION, EXISTS, OTHER_TITLE,
    OTHER_RECORD, NOT_READ})
# The page is the cited work, not a page that only names it.
IS_THE_WORK = frozenset({TITLED, TITLED_WITH_AUTHOR, EXISTS})
# The page may be about the work, as a news item is: its text is not the work's.
ONLY_NAMES_THE_WORK = frozenset({LISTED, IN_TEXT, IN_TEXT_WITH_AUTHOR})

_ACCEPT = "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.5"
_PDF_PAGES = 2
# Words a title needs to be recognised in the text when the author is not beside it.
_LONG_ALONE = 5
_CHARSET_RE = re.compile(rb"<meta[^>]{0,200}?charset=[\"']?\s*([\w-]+)", re.IGNORECASE)
# A page that is there only to say that something else is not.
_NO_PAGE_RE = re.compile(
    r"(?:error\W*)?(?:40[134]|410|50[0234])(?:\W*(?:error|not found|forbidden|gone|page)\b.*)?"
    r"|(?:.*\b(?:page|file|document|article|content|resource)\b.*)?\b(?:not found|cannot be found"
    r"|can(?:'|\u2019)t be found|no longer (?:available|exists?)|(?:is )?unavailable|does ?n[o'\u2019]t exist)\b.*"
    r"|access denied|forbidden|(?:site )?(?:under )?maintenance"
    r"|(?:please )?(?:sign|log) ?in(?: to .*)?|search results?(?: for\b.*)?",
    re.IGNORECASE,
)
# The same in other languages, on parked addresses and on pages that only ask for something.
_NO_PAGE_PHRASES = [_words(phrase) for phrase in word_list("web_pages", "no_page_phrases")]
_NO_PAGE_TITLES = [_words(title) for title in word_list("web_pages", "no_page_titles")]
# "Book review - <title>" is titled after the work it speaks of.
_PAGES_ABOUT_A_WORK = [_words(label) for label in word_list("web_pages", "pages_about_a_work")]
_BEFORE_AN_AUTHOR = [_words(word) for word in word_list("web_pages", "words_before_an_author")]
_SEARCH_PATH_RE = re.compile(r"/(?:search|find|results?)(?:[/.]|$)", re.IGNORECASE)
_HOME_PATH_RE = re.compile(r"/?(?:[a-z]{2}(?:[-_][a-z]{2})?/?)?(?:(?:home|index|default)(?:\.\w+)?/?)?", re.IGNORECASE)
# What an entry that is only a link may print beside it.
_LINK_WORDS = {
    *word_list("web_pages", "words_beside_an_address"), *_web._MONTHS,
}


def supports(ref: dict) -> bool:
    if any(str(ref.get(key) or "").strip() for key in ("doi", "pmid", "pmcid", "isbn", "arxiv_id")):
        return False
    # The archives settle an article in a volume: they may show it is not there.
    if _journal_issue_eligible(ref):
        return False
    try:
        cited = urllib.parse.urlsplit(str(ref.get("url") or ""))
        host = cited.hostname or ""
    except ValueError:
        return False
    if cited.scheme not in {"http", "https"} or "." not in host or host.removeprefix("dx.") == "doi.org":
        return False
    # These answer for the address itself, and know what its page may not say: that no
    # registry has the trial, that the page is another paper, that the journal refused it.
    return not any(archive.supports(ref) for archive in (_clinical_trials, _pmlr_landing, _tmlr))


class _CitedPage(_web._Page):
    """A page with its headings and its own bibliographic record."""

    _HEADINGS = {"h1", "h2", "h3"}

    def __init__(self) -> None:
        super().__init__()
        self.headings: list[str] = []
        self.main_headings: list[str] = []
        # The pieces of text a PDF prints on its first page.
        self.first_page: list[str] = []
        # Where the page links to, with the text of each link.
        self.links: list[tuple[str, str]] = []
        self.record_authors: list[str] = []
        self.record_dates: list[str] = []
        # What the page declares of its own work for reference managers, by tag.
        self.record: dict[str, list[str]] = {}
        self._in_heading = False
        self._link: str | None = None
        self._link_text = ""

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag in self._HEADINGS:
            self._in_heading = True
            self.headings.append("")
        elif tag == "a":
            self._link, self._link_text = dict(attrs).get("href") or "", ""
        elif tag == "meta":
            row = {key.lower(): value or "" for key, value in attrs}
            name = (row.get("name") or "").strip().lower()
            if name == "citation_author":
                self.record_authors.append(row.get("content", ""))
            elif name in {"citation_date", "citation_publication_date", "citation_year"}:
                self.record_dates.append(row.get("content", ""))
            if name.startswith("citation_") or name in {"dc.identifier", "prism.doi"}:
                self.record.setdefault(name, []).append(row.get("content", ""))

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag in self._HEADINGS:
            self._in_heading = False
            if tag == "h1" and self.headings:
                self.main_headings.append(self.headings[-1])
        elif tag == "a" and self._link is not None:
            self.links.append((self._link, self._link_text))
            self._link = None

    def handle_data(self, data):
        super().handle_data(data)
        if self._in_heading and self._open is None:
            self.headings[-1] += data
        if self._link is not None and self._open is None:
            self._link_text += data


def _parse(body: bytes) -> _CitedPage | None:
    """The page as titles, headings and words; None when it cannot be read."""
    page = _CitedPage()
    if body.lstrip()[:5] == b"%PDF-":
        try:
            import pymupdf

            with pymupdf.open(stream=body, filetype="pdf") as document:
                if document.needs_pass:
                    return None
                page.titles.append((document.metadata or {}).get("title") or "")
                page.text.extend(document[at].get_text() for at in range(min(_PDF_PAGES, len(document))))
                page.first_page.extend(block[4] for block in document[0].get_text("blocks"))
        except Exception:  # pymupdf raises its own errors on a damaged file
            return None
        return page
    declared = _CHARSET_RE.search(body[:4096])
    try:
        text = body.decode(declared[1].decode("ascii") if declared else "utf-8", errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    from core.fetch.extraction.fetch_html import is_challenge_html

    if is_challenge_html(text):
        return None
    try:
        page.feed(text)
        page.close()
    except (AssertionError, ValueError):
        return None
    return page


def _own_title(page: _CitedPage) -> str:
    return next((" ".join(text.split()) for text in [*page.titles, *page.headings] if text.strip()), "")


def _says_no_page(ref: dict, page: _CitedPage) -> bool:
    # A work may be titled "Under construction: a history of the bridge".
    entry = _words(_web._URL_RE.sub(" ", str(ref.get("raw_entry") or "")))
    return any(
        _NO_PAGE_RE.fullmatch(" ".join(piece.split()))
        or _words(piece) in _NO_PAGE_TITLES and not _contains(entry, _words(piece))
        or any(_contains(_words(piece), phrase) and not _contains(entry, phrase) for phrase in _NO_PAGE_PHRASES)
        for printed in [*page.titles, *page.main_headings[:1]]
        for piece in _web._SITE_SEPARATOR_RE.split(printed) if piece.strip()
    )


def _is_home(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    return not parsed.query and _HOME_PATH_RE.fullmatch(parsed.path) is not None


def _same_place(cited: str, final: str) -> bool:
    """Whether a redirect only moved the page: its own name is still in the address."""
    def name(url: str) -> str:
        return urllib.parse.unquote(urllib.parse.urlsplit(url).path).rstrip("/").rsplit("/", 1)[-1].lower()

    return _web._same_page(cited, final) or (
        name(cited) == name(final) and not _HOME_PATH_RE.fullmatch(name(cited)))


def _same_site(cited: str, final: str) -> bool:
    return _web._site_label(_web._host(cited)) == _web._site_label(_web._host(final))


def _echoes(url: str, title: list[str]) -> bool:
    """Whether the address itself hands the title to the page, as a search does."""
    parsed = urllib.parse.urlsplit(url)
    asked = parsed.query + " " + parsed.fragment
    if _SEARCH_PATH_RE.search(parsed.path):
        asked += " " + parsed.path
    return _contains(_words(urllib.parse.unquote_plus(asked)), title)


def _is_only_a_link(ref: dict) -> bool:
    entry = _web._URL_RE.sub(" ", str(ref.get("raw_entry") or ""))
    return not ref.get("title") and not {
        word for word in _words(entry) if not word.isdigit()} - _LINK_WORDS


def _record_differs(ref: dict, page: _CitedPage) -> bool:
    """Whether the page's own record credits others, or gives another year."""
    surname = _words(_first_author_surname(ref))
    credited = {word for name in page.record_authors for word in _words(name)}
    if surname and credited and not set(surname) <= credited:
        return True
    cited_year = str(ref.get("year") or "").strip()
    years = {int(year) for date in page.record_dates for year in _web._YEAR_RE.findall(date)}
    return bool(cited_year.isdigit() and years and min(abs(int(cited_year) - year) for year in years) > 1)


def _names_author(ref: dict, page: _CitedPage, cited: list[str], near: list[list[str]]) -> bool:
    surname = _words(_first_author_surname(ref))
    credited = page.authors + [
        name for headline, _date, names in page.records if _words(headline) == cited for name in names]
    return bool(surname) and any(
        words[at:at + len(surname)] == surname
        for words in [*(_words(name) for name in credited), *near]
        for at in range(len(words) - len(surname) + 1)
    )


def _linked_work(url: str, page: _CitedPage, cited: list[str]) -> str | None:
    """The address the page gives for the work, when it only lists it."""
    for href, text in page.links:
        try:
            target = urllib.parse.urljoin(url, href)
        except ValueError:
            continue
        if _words(text) == cited and target.startswith("http") and not _web._same_page(target, url):
            return target
    return None


def _prints_rest(entry: str, title: list[str], printed: list[str]) -> bool:
    """Whether the page also carries what the entry says beside its title.

    Who publishes a page often gives it its name, so a page may be titled as the
    author or the publisher of a work that is not there.
    """
    for part in re.split(r"[.,;:()\[\]\"\u201c\u201d]+", _web._URL_RE.sub(" ", entry)):
        words = [word for word in _words(part) if not word.isdigit() and word not in _LINK_WORDS]
        if any(len(word) > 1 for word in words) and not _contains(title, words) and not _contains(printed, words):
            return False
    return True


def _title_to_find(ref: dict, page: _CitedPage) -> tuple[str, bool]:
    """The cited title, and whether it may be the name of the author instead.

    Parse may miss the title, or take the author that opens the entry for it. The
    page then tells which part of the entry it is: the one it carries as its title.
    """
    title = str(ref.get("title") or "")
    cited, entry = _words(title), _words(_web._URL_RE.sub(" ", str(ref.get("raw_entry") or "")))
    opens_entry = bool(cited) and entry[:len(cited)] == cited
    if cited and not opens_entry:
        return title, False
    for printed in page.titles:
        first = _web._SITE_SEPARATOR_RE.split(printed.strip())[0]
        words = _words(first)
        if words != cited and _is_long(words) and _contains(entry, words):
            return " ".join(first.split()), False
    return title, opens_entry


def _is_long(title: list[str], least: int = _web._MIN_TITLE_WORDS) -> bool:
    """Whether a title is long enough not to be printed somewhere by chance."""
    return len([word for word in title if len(word) > 3 and not word.isdigit()]) >= least


def _is_titled(page: _CitedPage, cited: list[str], *, may_be_author: bool, only_lists: bool) -> bool:
    if may_be_author:
        # "<work> | <author>" is titled after the work.
        return any(_words(_web._SITE_SEPARATOR_RE.split(text.strip())[0]) == cited for text in page.titles)
    return any(_web._has_title(text, cited) for text in (
        page.titles if only_lists else [*page.titles, *page.main_headings]))


def _is_about_the_work(ref: dict, page: _CitedPage, cited: list[str]) -> bool:
    """Whether the page is titled as a review of the work, or a comment on it, and the entry is not."""
    entry = _words(_web._URL_RE.sub(" ", str(ref.get("raw_entry") or "")))
    return any(
        _words(piece) in _PAGES_ABOUT_A_WORK and not _contains(entry, _words(piece))
        for text in [*page.titles, *page.main_headings] if _web._has_title(text, cited)
        for piece in _web._SITE_SEPARATOR_RE.split(text.strip()))


def _runs_on(heading: str, cited: list[str]) -> bool:
    """Whether the heading goes on after the cited title: "<title> in children", not "<title> 2019"."""
    if not _contains(_words(heading), cited) or not any(letter.isupper() for letter in heading):
        return False
    printed = heading.split()
    for at in range(1, len(printed)):
        if (printed[at][0].islower() and printed[at - 1][-1].isalnum()
                and _words(" ".join(printed[:at]))[-len(cited):] == cited):
            before_a_name = _words(printed[at]) in _BEFORE_AN_AUTHOR and printed[at + 1:at + 2] and printed[at + 1][0].isupper()
            return not before_a_name
    return False


def _without_longer_titles(page: _CitedPage, printed: list[str], cited: list[str]) -> list[str]:
    """The words of the page without the headings of other works whose title opens or holds the cited one."""
    for words in [_words(text) for text in {*page.titles, *page.headings} if _runs_on(text, cited)]:
        at = 0
        while at <= len(printed) - len(words):
            if printed[at:at + len(words)] == words:
                printed = printed[:at] + printed[at + len(words):]
            else:
                at += 1
    return printed


def _prints_title_apart(page: _CitedPage, cited: list[str]) -> bool:
    """Whether a PDF, which seldom declares its title, prints it on its own on its first page."""
    blocks = [_words(block) for block in page.first_page]
    # A title over several lines may come as several pieces.
    return any(
        cited == [word for block in blocks[first:last] for word in block]
        for first in range(len(blocks)) for last in range(first + 1, min(first + 4, len(blocks)) + 1))


def _later_year(ref: dict, page: _CitedPage) -> int | None:
    """The year of a page that is dated well after the citation."""
    cited_year = str(ref.get("year") or "").strip()
    years = [int(year) for date in page.dates for year in _web._YEAR_RE.findall(date)]
    if cited_year.isdigit() and years and min(years) > int(cited_year) + 1:
        return min(years)
    return None


def _year_beside(ref: dict, page: _CitedPage, near: list[list[str]]) -> int | None:
    """The year of the page, when it is the one before or after the cited year.

    The page is the cited work, so its date is the date of the work. It does not
    contradict a citation whose year it prints next to the title.
    """
    cited_year = str(ref.get("year") or "").strip()
    years = {int(year) for date in page.dates for year in _web._YEAR_RE.findall(date)}
    if len(years) == 1 and cited_year.isdigit() and not any(cited_year in words for words in near):
        year = min(years)
        return year if abs(year - int(cited_year)) == 1 else None
    return None


def _judge(ref: dict, url: str, page: _CitedPage) -> dict:
    """What the page says of the citation: the fields that depend on it."""
    own_title = _own_title(page)
    title, may_be_author = _title_to_find(ref, page)
    cited = _words(title)
    refused = {"status": "unverified", "reason": own_title or "untitled page"}
    if not cited:
        # Only the address tells which page is cited: on another site it is another page.
        if (own_title and _is_only_a_link(ref) and _same_place(str(ref["url"]), url)
                and _same_site(str(ref["url"]), url)):
            return {"status": "resolved", "identity_basis": EXISTS, "matched_title": own_title, "reason": own_title}
        return {**refused, "identity_basis": OTHER_TITLE}
    printed = _words(" ".join(page.text))
    parsed = str(ref.get("title") or "")
    if (may_be_author or title != parsed) and (
        _is_home(url) or not _prints_rest(str(ref.get("raw_entry") or ""), cited, printed)
    ):
        return {**refused, "identity_basis": OTHER_TITLE}
    if _echoes(str(ref["url"]), cited) or _echoes(url, cited):
        return {**refused, "identity_basis": OTHER_TITLE}
    work_url = _linked_work(url, page, cited)
    titled = (_is_titled(page, cited, may_be_author=may_be_author, only_lists=work_url is not None)
              and not _is_about_the_work(ref, page, cited))
    near = _web._beside_title(printed if titled else _without_longer_titles(page, printed, cited), cited)
    author = _names_author(ref, page, cited, near)
    if not (titled or author or work_url or page.first_page) and _contains(
            _words(urllib.parse.unquote(urllib.parse.urlsplit(url).path)), cited):
        # A site may repeat the words of an address it does not have.
        return {**refused, "identity_basis": OTHER_TITLE}
    if not titled and (may_be_author or not near or not _is_long(cited, 3 if author else _LONG_ALONE)):
        return {**refused, "identity_basis": OTHER_TITLE}
    if _record_differs(ref, page):
        return {**refused, "identity_basis": OTHER_RECORD}
    found = {"status": "resolved", "matched_title": title, "reason": "the page opens at the cited address"}
    other_year = _web._other_year(str(ref.get("year") or "").strip(), page, cited, near)
    if other_year is None:
        other_year = _year_beside(ref, page, near)
    if (ref.get("booktitle") or ref.get("journal")) and not (titled and author and other_year is None):
        # The index of the venue may show that the work is not there.
        return {**refused, "reason": "the page does not confirm the author and year of a paper in a venue"}
    if work_url and not titled:
        return {**found, "identity_basis": LISTED, "fulltext_links": [{"url": work_url, "content_type": "html"}]}
    if not titled and not _prints_title_apart(page, cited):
        return {**found, "identity_basis": IN_TEXT_WITH_AUTHOR if author else IN_TEXT}
    later_year = _later_year(ref, page)
    if later_year is not None:
        return {**found, "identity_basis": OTHER_EDITION, "reason": str(later_year)}
    if not author:
        return {**found, "identity_basis": TITLED}
    return {**found, "identity_basis": TITLED_WITH_AUTHOR, **_web._year_mismatch(ref, other_year)}


def _sendable(url: str) -> str:
    """The address with the accents after its host encoded: "/società"."""
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit(
        (*parts[:2], *(urllib.parse.quote(part, safe="/?:@!$&'()*+,;=%~") for part in parts[2:])))


def _read(url: str) -> tuple[bytes, str]:
    from core.resolve import http
    from core.resolve import service as resolve_mod

    # A site that refuses one page says nothing about this resolver's health.
    with http.provider_failure_scope(module=None):
        _status, body, final_url = resolve_mod._get_bytes_with_final_url(_sendable(url), accept=_ACCEPT)
    return body, final_url


def _not_read(why: str) -> dict:
    return {"status": "unverified", "via": NAME, "identity_basis": NOT_READ, "reason": why}


def discover(ref: dict, read_fn=None) -> dict | None:
    from core.fetch.transport.host_limiter import HostCooldownExceeded
    from core.resolve.http import ProviderCooldownDeferred

    url = str(ref["url"])
    try:
        body, final_url = (read_fn or _read)(url)
    except urllib.error.HTTPError as exc:
        return _not_read(f"HTTP {exc.code}")
    except (ProviderCooldownDeferred, HostCooldownExceeded):
        return _not_read("the site asked to wait")
    except Exception as exc:
        return _not_read(type(exc).__name__)
    page = _parse(body)
    if page is None:
        return _not_read("unreadable page")
    if _is_home(final_url) and not _is_home(url):
        return _not_read("redirected to the home page")
    if _says_no_page(ref, page):
        return _not_read("the site answers that the page is not available")
    judged = _judge(ref, final_url, page)
    if judged["status"] != "resolved":
        return {"via": NAME, **judged}
    return {
        "via": NAME,
        "resolution_basis": "url",
        # The address was read, not an index or a strong identifier.
        "existence_confidence": "medium",
        "retracted": False,
        "fulltext_exists": True,
        "oa_status": "open",
        # Fetch retrieves the cited address itself: a link would make it doubt the page.
        "record_id": final_url,
        **judged,
    }
