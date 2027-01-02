# core/resolve/providers/web_fallback.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Last-resort web search for a citation that no archive has resolved.

Off unless the user turns it on. The search engine only suggests addresses: the
work is confirmed by the page itself, read from the site of the body the
citation names, and only when that page

  1. is on the site of the cited link, or on a site named after a body the entry
     names (for an organisational author, named after that author);
  2. has exactly the cited title;
  3. names every cited author next to that title (a site named after the
     organisational author already does);
  4. gives the cited year there. Only the very page the citation links to may
     give no year at all.

One difference is reported instead of ignored: a page that matches a personal
author's citation in all but the year, and whose own record declares another
one, confirms the work. One year apart is tolerated, as in the catalogues; an
earlier year is a wrong year; a later one may only date an update of the page.
Any other page that could be the cited one leaves the year open.

Anything else leaves the citation as it was. A missing page is never evidence
against the citation, and a service that did not answer is reported as such.
"""

from __future__ import annotations

import html
import json
import os
import re
import urllib.error
import urllib.parse
from html.parser import HTMLParser

from core.resolve.book_catalog_confirmation import _cited_given_initial, _words
from core.resolve.sources_identity_titles import _first_author_surname
from core.search.keys import web_search_configured
from ..word_lists import word_list

NAME = "web_fallback_search"
RESOLVE_NAME = "web_fallback_search"
MANIFEST = {"origin": "websearch"}
# Invoked only through its dedicated gate, after every other route.
OPTIONAL_STAGE = False

ENV_ENABLED = "CITATION_VERIFIER_RESOLVE_WEB_SEARCH"

_ON = {"1", "true", "yes", "on"}
_MAX_RESULTS = 10
_MAX_PAGES = 3
_MIN_TITLE_WORDS = 3
_YEAR_RE = re.compile(r"(?<!\d)(?:1[5-9]|20)\d{2}(?!\d)")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
# An article or a chapter belongs to the archives: volume(issue), a page range,
# or the containing work after the title.
_PART_OF_A_WORK_RE = re.compile(
    r"\d\s*\(\s*\d|[,:]\s*[A-Za-z]?\d+\s*[-\u2013\u2014]\s*[A-Za-z]?\d|\bpp?\.\s*\d"
    r"|^\W*In:?\s+[A-Z]")
_SITE_SEPARATOR_RE = re.compile(r"\s+(?:[|\u2013\u2014\u00b7-]|::)\s+")
_BYLINE_FILLER = set(word_list("web_pages", "words_beside_authors"))
# Country registries that sell names one level down: "example.ac.uk".
_SECOND_LEVEL = set(word_list("web_pages", "second_level_domains"))
# Sites where anybody publishes: being on one says nothing of who wrote the page.
_SHARED_HOSTS = set(word_list("web_pages", "shared_sites"))
_SHARED_SUBSITES = set(word_list("web_pages", "shared_subsites"))
_BODY_SUFFIXES = frozenset(word_list("web_pages", "body_suffixes"))
_TITLE_META = {"citation_title", "dc.title", "og:title"}
_AUTHOR_META = {"author", "article:author", "citation_author", "dc.creator", "parsely-author"}
_DATE_META = {
    "article:published_time", "citation_date", "citation_publication_date",
    "date", "dc.date", "dc.date.issued", "dcterms.issued",
}
_WORDS_BEFORE_TITLE = 40
_WORDS_AFTER_TITLE = 150
# A byline stands next to the title; a name further away may be anybody's.
_BYLINE_WORDS = 30
_NAME_GAP = 4
# Words that end a line of names: "... Thanks to", "... Photo by".
_NAMES_END = set(word_list("web_pages", "words_after_a_name"))
# "In March 2011" speaks of the subject; it does not date the page.
_IN_TEXT = set(word_list("web_pages", "words_before_a_date_in_text"))
_MONTHS = {
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
}
_COPYRIGHT_RE = re.compile(
    r"(?:\u00a9|\(c\)|\bcopyright\b)[\s\u00a9]*(?:\d{4}\s*[-\u2013]\s*)?\d{4}", re.IGNORECASE)


# --------------------------------------------------------------------------- #
#  Citation side                                                               #
# --------------------------------------------------------------------------- #

def _entry_parts(ref: dict) -> tuple[str, str, str] | None:
    """The byline, title and remainder of an entry that prints its title whole."""
    title = str(ref.get("title") or "").strip(" .")
    raw = _URL_RE.sub(" ", str(ref.get("raw_entry") or ""))
    if not title or raw.count(title) != 1 or title.endswith(("...", "\u2026")):
        return None
    before, _, after = raw.partition(title)
    return before, title, after


def _organisational(ref: dict) -> bool:
    from . import institutional

    return institutional._is_organisational_author(ref, institutional._config())


def _cited_names(byline: str) -> set[str]:
    """Every surname and full given name printed in the byline, without initials."""
    printed = re.findall(r"[^\W\d_]+", re.sub(r"['\u2018\u2019]", "", byline))
    names = {
        folded for word in printed
        if len(word) > 1 and not (word.isupper() and len(word) < 4)
        for folded in _words(word)
    }
    return names - _BYLINE_FILLER


def _names_first_author(ref: dict, byline: str, printed: list[str]) -> bool:
    """Whether the first author's surname stands beside a given name that fits."""
    surname = _words(_first_author_surname(ref))
    initial = _cited_given_initial(byline, surname) if surname else None
    if initial is None:
        return False
    size = len(surname)
    return any(
        printed[at:at + size] == surname and any(
            word[0] == initial
            for word in printed[max(0, at - 3):at] + printed[at + size:at + size + 2])
        for at in range(len(printed) - size + 1)
    )


def supports(ref: dict) -> bool:
    if os.environ.get(ENV_ENABLED, "").strip().lower() not in _ON or not web_search_configured():
        return False
    if any(str(ref.get(key) or "").strip() for key in ("doi", "pmid", "pmcid", "isbn", "arxiv_id")):
        return False
    parts = _entry_parts(ref)
    if parts is None:
        return False
    byline, title, after = parts
    return bool(
        (_organisational(ref) or _cited_names(byline))
        and len([word for word in _words(title) if len(word) > 2]) >= _MIN_TITLE_WORDS
        and not _PART_OF_A_WORK_RE.search(after)
    )


# --------------------------------------------------------------------------- #
#  The site                                                                    #
# --------------------------------------------------------------------------- #

def _host(url: str) -> str:
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def _site_label(host: str) -> str:
    """The name a site is registered under: "cato" for "store.cato.org"."""
    labels = host.split(".")
    if len(labels) < 2:
        return ""
    if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        return labels[-3]
    return labels[-2]


def _names_site(text: str, label: str, suffixes: frozenset[str] = frozenset()) -> list[str] | None:
    """The body named whole in ``text`` whose name, or initials, spell ``label``.

    A word inside a longer name is not that body: "Shell Foundation" does not
    own shell.com. ``suffixes`` are closing words a site may leave out.
    """
    label = "".join(_words(label))
    if len(label) < 3:
        return None
    text = re.sub(r"['\u2018\u2019]", "", re.sub(r"\bU\.\s?S\.", "US", text))
    for segment in re.split(r"[.,;:()\[\]\"\u201c\u201d]", text):
        printed = [word for word in re.findall(r"[^\W_]+", segment) if not word.isdigit()]
        if printed and printed[0].lower() == "the":
            printed = printed[1:]
        if not printed or not printed[0][0].isupper():
            continue
        shorter = printed[:-1] if len(printed) > 1 and printed[-1].lower() in suffixes else printed
        initials = "".join("".join(_words(word))[:1] for word in printed if word[0].isupper())
        if label in ("".join(_words(" ".join(printed))), "".join(_words(" ".join(shorter))), initials):
            return _words(" ".join(printed))
    return None


def _within_page(url: str, cited_url: str) -> bool:
    """Whether ``url`` is the cited page of a shared site, or a file of the cited repository or site.

    Elsewhere the pages below an address may be anybody's ("/r/science", "/pulse").
    """
    if _same_page(url, cited_url):
        return True
    path, cited_path = (
        urllib.parse.unquote(urllib.parse.urlsplit(address).path).rstrip("/") + "/"
        for address in (url, cited_url))
    host = _host(url)
    return ((_site_label(host) in {"github", "gitlab"} or host == "sites.google.com")
            and host == _host(cited_url) and len(cited_path.strip("/").split("/")) >= 2
            and path.startswith(cited_path))


def _on_cited_site(ref: dict, url: str, byline: str, after: str, organisational: bool) -> bool:
    host = _host(url)
    label = _site_label(host)
    if organisational:
        return _names_site(byline, label) is not None
    shared = label in _SHARED_HOSTS or host in _SHARED_SUBSITES
    cited_url = str(ref.get("url") or "")
    cited_host = _host(cited_url)
    if cited_host and (host == cited_host or host.endswith("." + cited_host)):
        return not shared or _within_page(url, cited_url)
    # "Cambridge, MA: MIT Press": the place before the colon is not the publisher.
    publisher = re.sub(r"[^.:]*:", " ", re.sub(r"\bU\.\s?S\.", "US", after))
    return not shared and _names_site(publisher, label, _BODY_SUFFIXES) is not None


def _same_page(left: str, right: str) -> bool:
    def route(url: str) -> tuple[str, str, str]:
        parsed = urllib.parse.urlsplit(url)
        return _host(url), urllib.parse.unquote(parsed.path).rstrip("/"), urllib.parse.unquote(parsed.query)

    return bool(left and right) and route(left) == route(right)


# --------------------------------------------------------------------------- #
#  The page                                                                    #
# --------------------------------------------------------------------------- #

class _Page(HTMLParser):
    """Title, metadata and visible words of one page."""

    _HIDDEN = {"script", "style", "noscript", "template", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.titles: list[str] = []
        self.authors: list[str] = []
        self.dates: list[str] = []
        self.text: list[str] = []
        # Schema.org records: the title of each work, its date and the persons it credits.
        self.records: list[tuple[str, str, list[str]]] = []
        self._linked_data: list[str] | None = None
        self._open: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            row = {key.lower(): value or "" for key, value in attrs}
            name = (row.get("name") or row.get("property") or "").strip().lower()
            content = html.unescape(row.get("content", ""))
            for names, target in ((_TITLE_META, self.titles), (_AUTHOR_META, self.authors), (_DATE_META, self.dates)):
                if name in names:
                    target.append(content)
        elif self._open is None and (tag in self._HIDDEN or tag == "title"):
            self._open = tag
            if tag == "script" and "ld+json" in (dict(attrs).get("type") or "").lower():
                self._linked_data = []

    def handle_endtag(self, tag):
        if tag == self._open:
            self._open = None
            if self._linked_data is not None:
                self._read_records("".join(self._linked_data))
                self._linked_data = None

    def _read_records(self, data: str) -> None:
        try:
            pending = [json.loads(data)]
        except (ValueError, RecursionError):
            return
        while pending:
            item = pending.pop()
            if isinstance(item, list):
                pending.extend(item)
            elif isinstance(item, dict):
                pending.extend(item.values())
                credited = item.get("author") or item.get("creator") or []
                names = [
                    str(person.get("name") or "") if isinstance(person, dict) else str(person)
                    for person in (credited if isinstance(credited, list) else [credited])
                    if not isinstance(person, dict) or person.get("@type") == "Person"]
                if isinstance(item.get("headline"), str):
                    self.records.append((
                        html.unescape(item["headline"]), str(item.get("datePublished") or ""), names))

    def handle_data(self, data):
        if self._open == "title":
            self.titles.append(data)
        elif self._open == "script":
            self.dates.extend(re.findall(r'"datePublished"\s*:\s*"([^"]*)"', data))
            if self._linked_data is not None:
                self._linked_data.append(data)
        elif self._open is None:
            self.text.append(data)


def _has_title(printed: str, cited: list[str]) -> bool:
    """``printed`` is the cited title, alone or beside the name of the site."""
    pieces = _SITE_SEPARATOR_RE.split(printed.strip())
    return any(
        _words(" ".join(pieces[start:stop])) == cited
        for start in range(len(pieces)) for stop in range(start + 1, len(pieces) + 1)
    )


def _is_titled(printed: str, cited: list[str], label: str) -> bool:
    """``printed`` is the cited title; what stands beside it only names the site.

    "Book review - <title>" is another work.
    """
    pieces = _SITE_SEPARATOR_RE.split(printed.strip())
    return any(
        _words(" ".join(pieces[start:stop])) == cited
        and all(_names_site(piece, label, _BODY_SUFFIXES) for piece in pieces[:start] + pieces[stop:])
        for start in range(len(pieces)) for stop in range(start + 1, len(pieces) + 1)
    )


def _may_have_title(printed: str, cited: list[str]) -> bool:
    """Whether a search result is worth reading; engines cut long titles short."""
    cut = re.split(r"\.\.\.|\u2026", printed)[0]
    found = _words(cut)
    return _has_title(printed, cited) or (
        cut != printed and len(found) >= _MIN_TITLE_WORDS and cited[:len(found)] == found)


def _beside_title(words: list[str], title: list[str]) -> list[list[str]]:
    """The words before and after each occurrence of the title, without the title."""
    near: list[list[str]] = []
    for start in range(len(words) - len(title) + 1):
        if words[start:start + len(title)] == title:
            stop = start + len(title)
            near.append(words[max(0, start - _WORDS_BEFORE_TITLE):start])
            near.append(words[stop:stop + _WORDS_AFTER_TITLE])
    return near


def _name_line(words: list[str], start: int, cited: set[str]) -> list[str]:
    """The words from ``start`` for as long as cited names keep following each other."""
    stop = start
    for reach in range(start, len(words)):
        if reach - stop >= _NAME_GAP or words[reach] in _NAMES_END:
            break
        if words[reach] in cited:
            stop = reach + 1
    return words[start:stop]


def _printed_bylines(ref: dict, byline: str, words: list[str], *, after_title: bool) -> list[list[str]]:
    """The names after each "by", and those standing right under the title."""
    cited = _cited_names(byline)
    lines = []
    if after_title:
        # "Daniel L. Byman" opens the line; "Moderated by", "Experts:" do not.
        opening = _name_line(words, 0, cited)
        if any(_names_first_author(ref, byline, opening[:size]) and not
               _names_first_author(ref, byline, opening[1:size]) for size in range(1, _NAME_GAP + 1)):
            lines.append(opening)
    for at, word in enumerate(words):
        # "Moderated by", "Photo by", "Translation by": not the author of the work.
        if word == "by" and (not at or words[at - 1].isdigit() or words[at - 1] == "written"):
            lines.append(_name_line(words, at + 1, cited))
    return lines


def _printed_date_years(words: list[str]) -> list[str]:
    """The years of the dates printed in ``words``: "June 2018", "17 June 2013", "June 17, 2013"."""
    return [
        word for at, word in enumerate(words)
        if _YEAR_RE.fullmatch(word) and _MONTHS.intersection(words[max(0, at - 2):at])
        and not _IN_TEXT.intersection(words[max(0, at - 3):at])
    ]


def _other_year(year: str, page: _Page, cited: list[str], near: list[list[str]]) -> int | None:
    """The year the page's own record gives this work, when it is not the cited one.

    A page that prints the cited year next to the title does not contradict it.
    """
    declared = set(_YEAR_RE.findall(" ".join(page.dates)))
    own_years = {found for headline, date, _names in page.records if _words(headline) == cited
                 for found in _YEAR_RE.findall(date)}
    printed_near = {word for before, following in zip(near[::2], near[1::2])
                    for word in before[-_BYLINE_WORDS:] + following[:_BYLINE_WORDS]}
    if (
        len(declared) == 1 and own_years == declared and year not in declared | printed_near
        and year.isdigit() and int(min(declared)) <= int(year) + 1
    ):
        return int(min(declared))
    return None


def _confirm(ref: dict, url: str, body: str, organisational: bool) -> tuple[str, int | None] | None:
    """How this page confirms the citation, or None when it does not.

    The second value is the year the page declares when it is not the cited one.
    """
    byline, title, after = _entry_parts(ref) or ("", "", "")
    cited = _words(title)
    page = _Page()
    try:
        page.feed(body)
        page.close()
    except (AssertionError, ValueError):
        return None
    if not any(_is_titled(printed, cited, _site_label(_host(url))) for printed in page.titles):
        return None
    own_records = [(date, names) for headline, date, names in page.records if _words(headline) == cited]
    near = _beside_title(_words(_COPYRIGHT_RE.sub(" ", " ".join(page.text))), cited)
    if organisational:
        # Two bodies may share initials: the page must print the cited name.
        name = _names_site(byline, _site_label(_host(url)))
        if not name or not _beside_title(_words(" ".join([*page.titles, *page.authors, *page.text])), name):
            return None
    else:
        # The authors a page declares are its authors. When it declares none, only
        # the names right under the title or on a "By ..." line next to it do.
        declared_names = page.authors + [name for _date, names in own_records for name in names]
        credited = [_words(author) for author in declared_names if author.strip()] or [
            line for before, following in zip(near[::2], near[1::2])
            for words, after_title in (
                (before[-_BYLINE_WORDS:], False), (following[:_BYLINE_WORDS], True))
            for line in _printed_bylines(ref, byline, words, after_title=after_title)]
        if not _cited_names(byline) <= {word for words in credited for word in words}:
            return None
        if not any(_names_first_author(ref, byline, words) for words in credited):
            return None
    year = str(ref.get("year") or "").strip()
    if not year:
        # "n.d.": nothing to compare. A year Parse could not settle is not that.
        return None if _YEAR_RE.search(byline + after) else ("title and author", None)
    declared = set(_YEAR_RE.findall(" ".join(page.dates)))
    # A date the page declares settles the matter. Without one, the printed date
    # closest to the title, on either side, must carry the cited year.
    closest = set()
    for before, following in zip(near[::2], near[1::2]):
        closest.update(_printed_date_years(before[-_BYLINE_WORDS:])[-1:]
                       + _printed_date_years(following[:_BYLINE_WORDS])[:1])
    if year in cited or (declared or closest) == {year}:
        return "title, author and year", None
    if not declared and _same_page(url, str(ref.get("url") or "")):
        return "title and author; the page declares no publication year", None
    # An organisation may issue the same title every year: another edition.
    other_year = None if organisational else _other_year(year, page, cited, near)
    return other_year and ("title and author; the page declares another year", other_year)


def _read(url: str) -> tuple[str, str]:
    """The text of one HTML page and the address that finally served it."""
    from core.resolve import service as resolve_mod
    from core.resolve import http

    # A site that refuses one page says nothing about this resolver's health.
    with http.provider_failure_scope(module=None):
        _status, body, final_url = resolve_mod._get_with_final_url(url, accept="text/html")
    return body, final_url


def _found(ref: dict, title: str, url: str, how: str, other_year: int | None) -> dict:
    found = {
        "status": "resolved",
        "via": NAME,
        "matched_title": title,
        "reason": f"confirmed on the cited body's own site by {how}",
        # Found by web search, not by a strong identifier or an index:
        # the same capped confidence as an institutional report.
        "resolution_basis": "institutional_web",
        "existence_confidence": "medium",
        "identity_basis": "web_search",
        "retracted": False,
        "fulltext_exists": True,
        "oa_status": "open",
        "work_type": "report",
        "fulltext_links": [{"url": url, "content_type": "html"}],
    }
    return found | _year_mismatch(ref, other_year)


def _year_mismatch(ref: dict, other_year: int | None) -> dict:
    if other_year is None:
        return {}
    match = {"title_overlap": 1.0, "year_match": False, "matched_year": other_year}
    if abs(int(ref["year"]) - other_year) == 1:
        match["year_mismatch_plausible"] = True
    return {"matched_year": other_year, "metadata_match": match}


def discover(ref: dict, search_fn=None, read_fn=None) -> dict | None:
    from core.resolve import transport_telemetry
    from core.search import router
    from . import institutional

    parts = _entry_parts(ref)
    if parts is None:
        return None
    byline, title, after = parts
    organisational = _organisational(ref)
    cited = _words(title)
    silent: list[str] = []
    seen: set[str] = set()
    pages = 0
    another_year: dict | None = None
    # Whether another page of the cited body could be the cited edition.
    year_open = False
    rounds = router.search_rounds()
    if not rounds:
        silent.append("web search not performed: no usable search service")
    for backends in rounds:
        results, provenance = institutional._search_with_provenance(
            title, {"max_results": _MAX_RESULTS}, search_fn=search_fn, backends=backends)
        transport_telemetry.record_institutional_search(title, provenance, results or [])
        if results is None:
            silent.append("web search did not answer")
            continue
        for result in results:
            url = str(result.get("url") or "")
            if (
                url in seen
                or not _on_cited_site(ref, url, byline, after, organisational)
                or not _may_have_title(str(result.get("title") or ""), cited)
            ):
                continue
            seen.add(url)
            if pages >= _MAX_PAGES or institutional._content_type(url) == "pdf":
                year_open = True
                continue
            pages += 1
            try:
                body, final_url = (read_fn or _read)(url)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 or exc.code >= 500:
                    silent.append(f"the official page did not answer (HTTP {exc.code})")
                year_open = True
                continue
            except Exception as exc:
                silent.append(f"the official page did not answer ({type(exc).__name__})")
                continue
            confirmed = (
                _confirm(ref, final_url, body, organisational)
                if _on_cited_site(ref, final_url, byline, after, organisational) else None)
            if confirmed is None:
                year_open = True
                continue
            found = _found(ref, title, final_url, *confirmed)
            if confirmed[1] is None:
                return found
            year_open = year_open or bool(another_year and another_year["matched_year"] != confirmed[1])
            another_year = found
    if silent:
        return {"status": "unresolved", "via": NAME, "reason": "; ".join(dict.fromkeys(silent))}
    if another_year is not None and not year_open:
        return another_year
    return {
        "status": "unverified", "via": NAME,
        "reason": "no page of the cited body confirms the citation; absence is not evidence",
    }
