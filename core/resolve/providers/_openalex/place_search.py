# core/resolve/providers/_openalex/place_search.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether OpenAlex has, at a cited volume and first page, an article by a cited author.

A search on the words of an entry without a title can miss the article it cites
("D. Autor, J. Econ. Perspect. 29, 3 (2015)"). The articles of any journal with
that volume, first page and year are few enough to be read one by one.
"""

import difflib
import json
import re
import urllib.error
import urllib.parse
import unicodedata

from ... import transport_telemetry
from ...matching.authors import _expand_german_umlauts
from ...matching.entry_closure import _LINKS, _tokens
from ...word_lists import word_list
from .. import openalex

VIA = "openalex_place"
_ROWS = 100
_PAGES = 3
# Supplements, and articles that journals born online number instead of paging, are
# registered by OpenAlex under other numbers or not at all.
_SUPPLEMENT_RE = re.compile(r"\d_?suppl|\bsuppl", re.IGNORECASE)
_FIRST_YEAR_OF_ARTICLE_NUMBERS = 2000
# Words that nearly every journal's name shares, abbreviated or not.
_JOURNAL_WORDS = frozenset(word_list("venue_words", "words_shared_by_journal_names"))


def search_cited_place(ref: dict, place: tuple[str, str], *, resolve_mod) -> dict:
    """"not_found" only when every article at the cited place was read and none may be the cited one."""
    def answer(status: str, reason: str, **fields: object) -> dict:
        return {"status": status, "via": VIA, "reason": reason, **fields}

    volume, page = place
    year = str(ref.get("year") or "")
    if not year.isdigit() or not openalex.enabled(email=resolve_mod._http._CONTACT_EMAIL):
        return answer("unverified", "OpenAlex could not be asked for the cited volume and page")
    params = {
        "filter": f"biblio.volume:{volume},biblio.first_page:{page},"
                  f"publication_year:{int(year) - 2}-{int(year) + 1}",
        "per_page": str(_ROWS), "select": "id,title,authorships,primary_location",
    }
    if resolve_mod._http._CONTACT_EMAIL:
        params["mailto"] = resolve_mod._http._CONTACT_EMAIL
    if resolve_mod._OPENALEX_API_KEY:
        params["api_key"] = resolve_mod._OPENALEX_API_KEY
    try:
        works, count = [], None
        for number in range(1, _PAGES + 1):
            url = f"{openalex.OPENALEX_WORKS_URL}?" + urllib.parse.urlencode({**params, "page": str(number)})
            with transport_telemetry.operation(
                provider="openalex", operation="cited_place", mode="scalar",
                ref_ids=[ref["id"]] if ref.get("id") else [],
            ):
                status, body = resolve_mod._get(url)
            payload = json.loads(body)
            rows, count = payload["results"], payload["meta"]["count"]
            if status != 200 or type(count) is not int or not all(isinstance(row, dict) for row in rows):
                raise ValueError("malformed OpenAlex answer")
            works += rows
            if not rows or len(works) >= count or count > _PAGES * _ROWS:
                break
        entry = _LINKS.sub(" ", ref.get("raw_entry") or "")
        printed = _name_words(entry)
        by_cited_author = [work for work in works if _may_have_cited_author(work, printed)]
        # Another article at that place of the cited journal itself: the articles of
        # the journals whose names cannot be read are then not the cited one.
        occupied = any(_all_authors_readable(work) and _in_cited_journal(work, entry) for work in works)
        unsigned = [
            work for work in works
            if not _all_authors_readable(work) and _may_be_cited_journal(work, printed)
            and not (occupied and _journal(work) and not _tokens(_journal(work)))
        ]
    except urllib.error.HTTPError as exc:
        return answer("unresolved", f"HTTP {exc.code}")
    except Exception as exc:  # an archive that does not answer never completes an accusation
        return answer("unresolved", f"network: {type(exc).__name__}")
    if by_cited_author:
        return answer(
            "unverified", "OpenAlex has an article by a cited author at the cited volume and page",
            matched_title=by_cited_author[0].get("title"))
    if count > len(works) or unsigned:
        return answer("unverified", "OpenAlex has too many or unsigned articles at the cited volume and page")
    if not occupied and _may_be_unlisted(entry, page, int(year)):
        return answer("unverified", "OpenAlex often lacks a supplement, or the article number given as a page")
    return answer("not_found", "OpenAlex has no article by a cited author at the cited volume and page")


def _may_be_unlisted(entry: str, page: str, year: int) -> bool:
    """Whether the cited page may be an article number, or one of a supplement.

    "Nat Commun 5, 4077 (2014)": four digits with no last page.
    """
    if not (page.isdigit() and len(page) < 5) or _SUPPLEMENT_RE.search(entry):
        return True
    return (len(page) == 4 and year >= _FIRST_YEAR_OF_ARTICLE_NUMBERS
            and not re.search(rf"\b{page}\s*[-‐‑‒–—−]+\s*\d", entry))


def _name_words(text: str) -> set[str]:
    """The words of a text, "Müller" also as "Mueller"."""
    return {word for word in (*_tokens(text), *_tokens(_expand_german_umlauts(text))) if len(word) > 1}


def _authors(work: dict) -> list[set[str]]:
    return [
        _name_words(f"{row.get('raw_author_name') or ''} {(row.get('author') or {}).get('display_name') or ''}")
        for row in work.get("authorships") or ()
    ]


def _all_authors_readable(work: dict) -> bool:
    """False without authors, or with one not written in Latin letters."""
    authors = _authors(work)
    return bool(authors) and all(authors)


def _may_have_cited_author(work: dict, printed: set[str]) -> bool:
    """A name in common; in the cited journal also a similar one: "Tchebyshev", "Chebyshev"."""
    words = set().union(*_authors(work))
    return bool(words & printed) or _may_be_cited_journal(work, printed) and any(
        difflib.get_close_matches(word, printed, n=1, cutoff=0.65) for word in words if len(word) > 3)


def _journal(work: dict) -> str:
    return ((work.get("primary_location") or {}).get("source") or {}).get("display_name") or ""


def _fold_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text).lower()
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _in_cited_journal(work: dict, entry: str) -> bool:
    """Whether the entry prints the whole name of the article's journal, of two words or more.

    "Korean Journal of Pediatrics" is not "Journal of Pediatrics".
    """
    name = [word for word in _tokens(_journal(work)) if word not in ("the", "and", "amp")]
    blank = r"\W+(?:(?:the|and|amp)\W+)*"
    return len(name) > 1 and bool(re.search(
        rf"(?:^|[^\w\s]|\d)\s*(?:the\s+)?{blank.join(name)}\b", _fold_accents(entry)))


def _may_be_cited_journal(work: dict, printed: set[str]) -> bool:
    """Whether an article may be in the cited journal: "J Ind Ecol", "JIE".

    Only a journal none of whose words begins like a printed one, and whose
    initials are not printed, is another journal.
    """
    words = [word for word in _tokens(_journal(work)) if word not in _JOURNAL_WORDS]
    initials = "".join(word[0] for word in _tokens(_journal(work)))
    beginnings = {word[:2] for word in printed - _JOURNAL_WORDS}
    return (
        not words or any(word[:2] in beginnings for word in words)
        or any(len(word) > 2 and _in_order(word, initials) for word in printed)
    )


def _in_order(letters: str, initials: str) -> bool:
    """"jama" is read in "jotama", the initials of Journal of the American Medical Association."""
    rest = iter(initials)
    return all(letter in rest for letter in letters)
