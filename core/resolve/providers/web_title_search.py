# core/resolve/providers/web_title_search.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Ask the web whether the work no archive knows has a page of its own.

A published article has one: the publisher's, a repository's, its PDF. A page
that only cites the title proves nothing: it may be the very paper under check,
or a list of invented citations. The search therefore only suggests which pages
to open (``_found_page``). The answer never confirms the citation by itself. It
tells two kinds of "not found" apart:

  * ``TITLE_ON_WEB``: a page is the cited work by its own title and record. The
    work may exist: the citation stays not verified, unless the DOI the page
    declares passes the usual checks;
  * ``TITLE_NOT_ON_WEB``: Tavily answered with other pages, and none of them is.
    The archives and the web know no such work.

A page that looks like the work and does not show itself settles nothing. One
the search lists under the very title cited is enough for ``TITLE_ON_WEB``.

Only Tavily's silence counts. On known works a SearXNG server missed the title
too often, so it may show the title, which spares the paid searches, but not
deny it. Works that are often not online are never asked about: grey
literature, theses, chapters, talks, patents, news, translated titles, works
from before the web, works of this year.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Mapping

from core.resolve.blocked_lookups import blocked_archives
from core.parse.reference_readers._pubmed_words import PUBMED_WORDS
from core.resolve.book_catalog_confirmation import _contains, _words
from core.resolve.sources_identity_titles import _first_author_surname

from ..word_lists import any_of, word_list
from . import _found_page as _found
from . import cited_page as _page
from . import web_fallback as _web

NAME = "web_title_search"
RESOLVE_NAME = "web_title_search"
MANIFEST = {"origin": "websearch"}
# Invoked only through its dedicated gate, after every other route.
OPTIONAL_STAGE = False

# ``identity_basis`` of the attempt: what the web says of the title.
TITLE_ON_WEB = "title_found_only_on_web"
TITLE_NOT_ON_WEB = "title_not_on_web"

_JUDGE = "tavily"
_KINDS = frozenset({"article_like", "book_like", "unknown"})
_IDENTIFIERS = ("doi", "pmid", "pmcid", "isbn", "arxiv_id")
# A shorter title may be a heading, or a piece Parse cut from a longer one.
_MIN_WORDS = 6
_FIRST_YEAR = 1990
_MAX_RESULTS = 10
# Pages opened for one search, and seconds after which none is opened for this entry.
_MAX_OPENED = 3
_OPENING_SECONDS = 45
# A PDF is often titled with its file name: its passage opens with the title, after a few words at most.
_WORDS_BEFORE_HEADING = 6
_HEADING_RE = re.compile(r"(?m)^\s*#{1,2}\s+(\S.*)$")
# Fewer pages than these are no search to rely on.
_MIN_PAGES = 3
# Lookups whose silence hides no title: checks of the cited volume and pages,
# and an archive that turns away nearly every automated request.
_NO_TITLE_LOOKUPS = frozenset({
    "crossref_coordinate_occupancy", "pubmed_coordinate_occupancy", "pubmed_citation_match",
    "pmc_complete_issue", "publisher_native_metadata", "scholar_archive_search",
})
_MIN_ARCHIVES = 2
_SELDOM_ONLINE_RE = re.compile(
    r"\b(?:thesis|dissertation|tesi|tech(?:nical)?\.?\s+(?:rep|memo|note)\w*|research\s+rep\w*"
    r"|working\s+paper|discussion\s+paper|white\s+paper|manuscript|unpublished|in\s+press|forthcoming"
    r"|in\s+preparation|submitted|personal\s+communication|lecture\s+notes|mimeo\w*|eds?\.|editors?"
    rf"|{any_of(word_list('web_pages', 'words_of_works_seldom_online'))}"
    r"|poster|presented\s+(?:at|to)|paper\s+presented|keynote|talk|patent|newspaper|magazine|computer\s+software|abstracts?|translated|translators?|original\s+work)(?!\w)"
    r"|[(\[]\s*in\s+[A-Z][a-z]+\s*[)\]]"
    # The full date of a news item: "1996, March 4", "4 March 1996", "March 4, 1996".
    r"|\b(?:19|20)\d\d,?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b"
    r"|\b\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(?:19|20)\d\d\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+(?:19|20)\d\d\b",
    re.IGNORECASE)
# A chapter: "In <book> (pp. 45-60)", but not "In Proceedings of ... (pp. 45-60)".
_CHAPTER_RE = re.compile(r"\bIn:?\s+([^()]{8,}?)[,.]?\s*\((?:[^()]*,\s*)?pp?\.\s*\d")
_MEETING_RE = re.compile(
    any_of(word_list("venue_words", "meeting_words") + word_list("venue_words", "series_words")
           + word_list("web_pages", "words_of_meeting_papers")), re.IGNORECASE)
# The title was translated: "[Article in Italian]", "(in Italian, with English summary)",
# and, after the pages, "Italian.".
# No title is translated from English into another language here: "(in English)" says nothing.
_LANGUAGE = (rf"(?:(?!English\b){PUBMED_WORDS['languages']}"
             rf"|{any_of(word_list('web_pages', 'languages_beside_a_reference'))})")
_TRANSLATED_RE = re.compile(
    rf"[(\[][^()\[\]]*\b(?:in|en|auf|em)\s+{_LANGUAGE}\b|[.;\])]\s*{_LANGUAGE}\s*(?:\.|$)", re.IGNORECASE)



def _resembles(ref: dict, text: str) -> bool:
    """Whether a record an archive proposed has the cited title, or most of it and the first author."""
    share = _found.title_share(str(ref.get("title")), text)
    return share >= _found.SAME_TITLE or share >= _found.SAME_AUTHOR and set(_surname(ref)) <= set(_words(text))


def _own_titles(title: str, result: Mapping) -> list[str]:
    """What the page calls itself: its title, its headings and the opening of its passage."""
    content = str(result.get("content") or "")
    opening = _words(content)[:len(_words(title)) + _WORDS_BEFORE_HEADING]
    return [str(result.get("title") or ""), *_HEADING_RE.findall(content), " ".join(opening)]


def _may_be_the_work(ref: dict, title: str, result: Mapping) -> bool:
    """Whether the page looks like the cited work from what the search shows of it."""
    own = _own_titles(title, result)
    if any(_found.title_share(title, name) >= _found.SAME_TITLE for name in own) or _found.is_shortened(title, own[0]):
        return True
    # A title that only resembles it needs the first author, printed anywhere on the page.
    surname = set(_surname(ref))
    return bool(surname and _found.title_share(title, own[0]) >= _found.SAME_AUTHOR
                and surname <= set(_words(f"{own[0]} {result.get('content') or ''}")))


def _is_chapter(after: str) -> bool:
    """Whether a book with its own title, and no meeting, follows the title of the entry."""
    book = _CHAPTER_RE.search(after)
    return book is not None and _MEETING_RE.search(book[1]) is None and sum(
        word[:1].isalpha() and not word.isupper() for word in book[1].split()) > 1  # not "In ECCV 2020"


def _is_translated(before: str, title: str, after: str) -> bool:
    """Whether the entry prints a translation of the title, which only the entry may carry."""
    return (title.startswith("[") or before.rstrip().endswith("[") and after.lstrip(" .").startswith("]")
            or _TRANSLATED_RE.search(after) is not None)


def _surname(ref: dict) -> list[str]:
    return _words(_first_author_surname(ref))


def _first_author_is_read(ref: dict) -> bool:
    """Whether Parse read the first author, on its own or at the head of the author list."""
    surname = _surname(ref)
    if ref.get("first_author"):
        return bool(surname)
    authors = ref.get("authors")
    return bool(surname and isinstance(authors, list) and authors
                and set(surname) <= set(_words(str(authors[0]))))


def supports(ref: dict) -> bool:
    if (os.environ.get(_web.ENV_ENABLED, "").strip().lower() not in _web._ON
            or _JUDGE not in _rounds()):
        return False
    if any(str(ref.get(key) or "").strip() for key in _IDENTIFIERS):
        return False
    parts = _web._entry_parts(ref)
    year = str(ref.get("year") or "")
    return bool(
        parts is not None
        and (ref.get("source_kind") or "unknown") in _KINDS
        and len(_words(parts[1])) >= _MIN_WORDS
        and not re.search(r"[^\W\d_\u0000-\u024f]", parts[1])  # Latin letters only
        and _first_author_is_read(ref)
        and year.isdecimal() and _FIRST_YEAR <= int(year) < time.gmtime().tm_year
        and not _SELDOM_ONLINE_RE.search(parts[0] + " " + parts[2])
        and not _is_chapter(parts[2])
        and not _is_translated(*parts)
    )


def every_archive_answered(attempts: object) -> bool:
    """Whether no lookup by title failed or stayed silent, so that a miss is a miss."""
    if blocked_archives(attempts):
        return False
    last = {
        str(attempt.get("via")): attempt.get("status")
        for attempt in (attempts if isinstance(attempts, (list, tuple)) else ())
        if isinstance(attempt, Mapping) and attempt.get("enrichment_only") is not True
    }
    titles = {via: status for via, status in last.items() if via not in _NO_TITLE_LOOKUPS}
    # Two lookups of one archive ("crossref_metadata", "crossref_search") count once.
    archives = {via.split("_")[0] for via in titles.keys() - {NAME, _page.NAME, _web.RESOLVE_NAME}}
    return ("resolver_exception" not in last and "unresolved" not in titles.values()
            and len(archives) >= _MIN_ARCHIVES)


def archives_know_nothing(ref: dict, attempts: list) -> bool:
    """Whether every archive answered and none proposed a work that resembles this one.

    A cited web address must have been opened, and must show another title.
    """
    known = [attempt for attempt in attempts if isinstance(attempt, Mapping)]
    printed = str(ref.get("url") or "").strip() or _web._URL_RE.search(str(ref.get("raw_entry") or ""))
    if printed and [
        attempt.get("identity_basis") for attempt in known if attempt.get("via") == _page.NAME
    ][-1:] != [_page.OTHER_TITLE]:
        return False
    return every_archive_answered(attempts) and not any(
        _resembles(ref, " ".join(
            [str(attempt.get("matched_title")), *map(str, attempt.get("matched_authors") or ())]))
        for attempt in known if attempt.get("matched_title")
    )


def _rounds() -> list[str]:
    """SearXNG when set, then Tavily when it has a key and the user's order allows it."""
    from core.search import router
    from core.search.keys import configured_search_backends

    order = router.backend_order()
    usable = {"searxng", *configured_search_backends(order)}
    return [name for name in ("searxng", _JUDGE) if name in order and name in usable]


def _pages_to_open(ref: dict, title: str, results: list) -> list[tuple[Mapping, bool]]:
    """The pages that look like the work, best first, then those that print its title somewhere.

    The flag tells the first from the others, which are most often pages that cite the work.
    """
    likely = [result for result in results if _may_be_the_work(ref, title, result)]
    likely.sort(key=lambda result: -_found.title_share(title, str(result.get("title") or "")))
    printing = [result for result in results if result not in likely
                and _found.title_share(title, str(result.get("content") or "")) >= _found.SAME_TITLE]
    return [(result, True) for result in likely] + [(result, False) for result in printing]


def _seen(url: str, work: _found.FoundPage | None = None) -> dict:
    found = {"status": "unverified", "via": NAME, "identity_basis": TITLE_ON_WEB, "record_id": url,
             "reason": f"a web page has the cited title: {url}"}
    if work is None:
        return {**found, "reason": f"the web search lists a page with the cited title, which the page itself did not confirm: {url}"}
    if work.agrees_on:
        found["reason"] += f" (it also gives the cited {', '.join(work.agrees_on)})"
    if work.doi:
        found["candidate_identifiers"] = {"doi": work.doi}
    found["fulltext_links"] = [{"url": url, "content_type": "html"}]
    if work.pdf_url:
        found["fulltext_links"].insert(0, {"url": work.pdf_url, "content_type": "pdf"})
    return found


def discover(ref: dict, search_fn=None, read_fn=None) -> dict | None:
    from core.resolve import transport_telemetry
    from . import institutional

    title = str(ref.get("title") or "").strip(" .")
    results = None
    opened: set[str] = set()
    unsettled = False  # a page that may be the work did not show itself
    started = time.monotonic()
    for name in _rounds():
        # Tavily gives the same pages with and without the quotation marks.
        query = title if name == _JUDGE else '"' + title.replace('"', " ") + '"'
        results, provenance = institutional._search_with_provenance(
            query, {"max_results": _MAX_RESULTS}, search_fn=search_fn, backends=[name])
        transport_telemetry.record_institutional_search(query, provenance, results or [])
        titled, to_open = None, _MAX_OPENED
        for result, likely in _pages_to_open(ref, title, results or []):
            url = str(result.get("url") or "")
            if url in opened:
                continue
            opened.add(url)
            in_time = time.monotonic() - started < _OPENING_SECONDS
            read = _found.read(url, read_fn) if to_open > 0 and in_time else None
            to_open -= 1
            work = _found.the_work(ref, title, *read) if read is not None else None
            if work is not None:
                return _seen(work.url, work)
            listed = str(result.get("title") or "")
            if titled is None and _web._has_title(listed, _words(title)):
                titled = url
            elif (read is None or _found.may_be_the_work(ref, title, read[0])
                  or not (_found.shows(read[0], listed) if likely else _found.prints(read[0], title))):
                unsettled = True
        if titled is not None:
            return _seen(titled)
    # The last round is Tavily's.
    if results is None:
        return {"status": "unresolved", "via": NAME, "reason": "web search did not answer"}
    # A long title always brings pages, and passages of them: a handful is no search to rely on.
    if sum(bool(result.get("content")) for result in results) < _MIN_PAGES:
        return {"status": "unverified", "via": NAME, "reason": "web search returned too few pages; nothing concluded"}
    if unsettled:
        return {"status": "unverified", "via": NAME,
                "reason": "a web page that may be the cited work could not be opened, or did not settle it; nothing concluded"}
    return {"status": "unverified", "via": NAME, "identity_basis": TITLE_NOT_ON_WEB,
            "reason": f"none of the {len(results)} pages Tavily returned has the cited title"}
