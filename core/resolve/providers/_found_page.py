# core/resolve/providers/_found_page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Open a page the web search found, and tell whether it is the cited work.

A page speaks for the work it holds in its own title and in the record it
declares for reference managers (the ``citation_*`` tags, the metadata of a
PDF). Whatever else it prints may be about the works it cites.
"""

from __future__ import annotations

import re
import urllib.parse
from collections import Counter
from collections.abc import Callable, Mapping
from difflib import get_close_matches
from typing import NamedTuple

from core.resolve.book_catalog_confirmation import _contains, _words
from core.resolve.matching.authors import _expand_german_umlauts
from core.resolve.matching.occupant_identity import journals_positively_equal
from core.resolve.sources_identity_titles import _first_author_surname

from ..word_lists import any_of, word_list
from . import cited_page as _page
from . import web_fallback as _web

# A byline stands at the top; further down a name may be anybody's.
_TOP_WORDS = 300
# Shares of the cited words a printed title must hold: a cut or slightly
# different title, and one that resembles it beside the same first author.
SAME_TITLE = 0.8
SAME_AUTHOR = 0.5
_SAME_WORD = 0.85  # "modelling" and "modeling"
# Words that tell a title apart when it is printed without its subtitle, or cut short.
_MIN_MAIN_TITLE = 4
_SUBTITLE_RE = re.compile(r"[:?!]\s|\s[-\u2013\u2014]\s|\.\s")
_CUT_RE = re.compile(r"\.\.\.|\u2026")
# "(PDF) <title>" at ResearchGate, "View of <title>" in the journals of OJS.
_BEFORE_TITLE_RE = re.compile(
    rf"^\W*(?:{any_of(word_list('web_pages', 'words_before_a_title'))})\W+", re.IGNORECASE)
# A word broken at the end of a line: "calibra- tion".
_BROKEN_RE = re.compile(r"(?<=\w)[-\u2010\u2011]\s+(?=\w)")
# The heading of an article may stand below the name of the journal.
_FIRST_HEADINGS = 3
_HYPHEN_RE = re.compile(r"(?<=\w)[-\u2010\u2011](?=\w)")
_COORDINATES = (
    ("volume", {"volume"}, "citation_volume"),
    ("pages", {"article_page_range", "article_locator"}, "citation_firstpage"),
)
# "Vol. 13 No. 4 (2012): August | Journal of Sports Economics"
_INDEX_PIECES_RE = re.compile(r"\s*(?:[|:;,()\u2013\u2014]|\s-\s|\bvol(?:ume)?\b|\d+)\s*", re.IGNORECASE)
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\"'<>?#&]+", re.IGNORECASE)
# What an address writes after its DOI.
_AFTER_DOI_RE = re.compile(
    rf"(?:{any_of(word_list('web_pages', 'address_endings_after_a_doi'))})+/?(?=$|[?#])", re.IGNORECASE)


class FoundPage(NamedTuple):
    """The page of the cited work: its address, its DOI, and the cited fields it repeats."""

    url: str
    doi: str | None
    pdf_url: str | None
    agrees_on: tuple[str, ...]


def _share_printed(title: str, text: str) -> float:
    """Largest share of the title's words in one stretch of ``text`` as long as the title."""
    cited = _words(title)
    wanted, size = Counter(cited), len(cited)
    printed = [word if word in wanted else (get_close_matches(word, wanted, 1, _SAME_WORD) or [word])[0]
               for word in _words(text)]
    return max(
        sum((wanted & Counter(printed[at:at + size + 3])).values()) / size
        for at in range(max(1, len(printed) - size + 1)))


def title_share(title: str, text: str) -> float:
    # "Pre-training" may be printed "pretraining", and "deep-learning" "deep learning".
    # "pres- sure" is a word broken at the end of a line, "Short- and long-term" is not.
    joined = _BROKEN_RE.sub("", text)
    return max(_share_printed(title, text), _share_printed(title, joined),
               _share_printed(_HYPHEN_RE.sub("", title), _HYPHEN_RE.sub("", joined)))


def is_shortened(title: str, printed: str) -> bool:
    """Whether a page is titled with the main title alone, or with the opening of a cut title."""
    main = _words(_SUBTITLE_RE.split(title, maxsplit=1)[0])
    if len(main) >= _MIN_MAIN_TITLE and _web._has_title(printed, main):
        return True
    opening = _words(_CUT_RE.split(printed)[0])
    return (_CUT_RE.search(printed) is not None and len(opening) > _MIN_MAIN_TITLE
            and _words(title)[:len(opening)] == opening)


def read(url: str, read_fn: Callable | None = None) -> tuple[_page._CitedPage, str] | None:
    """The page and its final address; None when the site does not show it."""
    try:
        body, final_url = (read_fn or _page._read)(url)
    except Exception:  # an unknown site may refuse, ask to wait or break off in any way
        return None
    page = _page._parse(body)
    if page is None or (_page._is_home(final_url) and not _page._is_home(url)) or _page._says_no_page({}, page):
        return None
    return page, final_url


def _pdf_titles(page: _page._CitedPage, title: str) -> list[str]:
    """The openings of the first page's pieces of text that begin as the title does.

    An entry of the reference list begins with a number or a name instead.
    """
    cited = _words(title)
    openings = []
    for at in range(len(page.first_page)):
        words = _words(" ".join(page.first_page[at:at + 3]))[:len(cited)]
        if words and get_close_matches(words[0], cited[:2], 1, _SAME_WORD):
            openings.append(" ".join(words))
    return openings


def _own_titles(page: _page._CitedPage, title: str) -> list[str]:
    return page.record.get("citation_title") or [
        *page.titles, *page.main_headings, *(_BEFORE_TITLE_RE.sub("", text) for text in page.titles),
        *_pdf_titles(page, title)]


def _agreements(ref: dict, page: _page._CitedPage, final_url: str) -> tuple[str, ...]:
    """The cited fields the page repeats, beside the title."""
    record = page.record
    agrees = []
    cited_surname = _first_author_surname(ref) or ""
    # The "author" of a web page may be "admin", or the journal.
    names = page.record_authors or [*page.authors, " ".join(_words(" ".join(page.text))[:_TOP_WORDS])]
    # "Müller" may be printed "Muller" or "Mueller".
    if any(surname and _contains(_words(spelt(name)), surname)
           for spelt in (str, _expand_german_umlauts)
           for surname in (_words(cited_surname), _words(_expand_german_umlauts(cited_surname)))
           for name in names):
        agrees.append("author")
    cited_year = str(ref.get("year") or "")
    years = {int(year) for date in page.record_dates or page.dates for year in _web._YEAR_RE.findall(date)}
    if cited_year.isdecimal() and any(abs(int(cited_year) - year) <= 1 for year in years):
        agrees.append("year")
    entry = _words(str(ref.get("raw_entry") or ""))
    venues = [*record.get("citation_journal_title", ()), *record.get("citation_conference_title", ())]
    if any(_words(venue) and _contains(entry, _words(venue)) for venue in venues):
        agrees.append("venue")
    for field, kinds, name in _COORDINATES:
        cited = [_words(str(item.get("normalized_value") or ""))[:1]
                 for item in ref.get("cited_coordinates") or () if isinstance(item, Mapping) and item.get("kind") in kinds]
        if any(words and words in cited for words in (_words(value)[:1] for value in record.get(name, ()))):
            agrees.append(field)
    return tuple(agrees)


def _doi(page: _page._CitedPage, final_url: str) -> str | None:
    """The DOI the page declares, carries in its address, or prints alone on the first page of a PDF."""
    from core.resolve.doi_values import _normalize_doi_value

    declared = [value for name in ("citation_doi", "dc.identifier", "prism.doi") for value in page.record.get(name, ())]
    for text in (" ".join(declared), _AFTER_DOI_RE.sub("", urllib.parse.unquote(final_url)),
                 " ".join(page.first_page)):
        found = {str(_normalize_doi_value(doi)).lower() for doi in _DOI_RE.findall(text)}
        if len(found) == 1:
            return found.pop()
    return None


def _pdf_url(page: _page._CitedPage, final_url: str) -> str | None:
    for href in page.record.get("citation_pdf_url", ()):
        try:
            target = urllib.parse.urljoin(final_url, href)
        except ValueError:
            continue
        if target.startswith(("http://", "https://")):
            return target
    return None


def shows(page: _page._CitedPage, listed_title: str) -> bool:
    """Whether the page shows what the search listed, and not a consent form, a refusal or a bare frame."""
    shown = " ".join((*page.record.get("citation_title", ()), *page.titles, *page.headings, *page.first_page))
    return bool(_words(listed_title)) and title_share(listed_title, shown) >= SAME_AUTHOR


def prints(page: _page._CitedPage, title: str) -> bool:
    """Whether most words of the title are on the page, which a consent form or a bare frame does not show."""
    cited = set(_words(title))
    return len(cited & set(_words(" ".join(page.text)))) >= SAME_TITLE * len(cited)


def may_be_the_work(ref: dict, title: str, page: _page._CitedPage) -> bool:
    """Whether a page that did not prove to be the work leaves the question open.

    It has the title, or nearly, and declares no author who could deny it; or it is
    the index of the cited volume, in the cited journal, and prints the title.
    """
    if page.record.get("citation_title"):
        return False
    own = [*_own_titles(page, title), *page.headings[:_FIRST_HEADINGS]]
    if not page.record_authors and any(title_share(title, text) >= SAME_TITLE for text in own if text.strip()):
        return True
    cited = {str(item.get("kind")): str(item.get("raw_value") or "") for item in ref.get("cited_coordinates") or ()
             if isinstance(item, Mapping)}
    volume, headed = _words(cited.get("volume"))[:1], " ".join((*page.titles, *page.headings[:_FIRST_HEADINGS]))
    return bool(
        volume and volume[0] in _words(headed)
        and any(journals_positively_equal(cited.get("container"), piece)
                for piece in _INDEX_PIECES_RE.split(headed))
        and _contains(_words(" ".join(page.text)), _words(title)))


def the_work(ref: dict, title: str, page: _page._CitedPage, final_url: str) -> FoundPage | None:
    """The page, when it is the cited work.

    Its own title is the cited one, whole or without its subtitle; or very close to it, beside the same first
    author; or it resembles it, beside the same author and another cited field.
    """
    own = _own_titles(page, title)
    cited = _words(title)
    same = any(_web._has_title(text, cited) or is_shortened(title, text) for text in own)
    closest = max((title_share(title, text) for text in own if text.strip()), default=0.0)
    agrees_on = _agreements(ref, page, final_url)
    if not (same or "author" in agrees_on and (
            closest >= SAME_TITLE or closest >= SAME_AUTHOR and len(agrees_on) > 1)):
        return None
    return FoundPage(final_url, _doi(page, final_url), _pdf_url(page, final_url), agrees_on)
