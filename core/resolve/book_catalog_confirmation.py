# core/resolve/book_catalog_confirmation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Catalog confirmation of a whole book that no other route has resolved.

A citation often names a book without saying so ("London: Verso", "Knopf").
The entry only decides whether the catalogs are asked; a catalog record decides
whether the book exists. Absence from the catalogs is never evidence against
the citation.
"""

import re
import unicodedata
import urllib.error

try:
    from . import books as _books
except ImportError:  # direct execution
    from resolve import books as _books
from .word_lists import word_list

_CONFIRMABLE_KINDS = {None, "", "unknown", "report_like", "book_like"}
# What follows the title of an article or a chapter: volume(issue), a page
# range, or the containing work.
_PART_OF_A_WORK_RE = re.compile(
    r"\b\d+\s*\(|,\s*\d+\s*,\s*[A-Za-z]?\d|\d\s*[-\u2013\u2014]\s*[A-Za-z]{0,3}\d|\bpp?\.\s*\d|\bvol(?:ume)?\b|\bno\.\s*\d"
    r"|(?:^|[.,;]\s*)In:?\s+(?!press\b)", re.IGNORECASE)
_IMPRINT_FILLER = set(word_list("venue_words", "publisher_filler"))
_HONORIFICS = set(word_list("author_words", "honorifics"))
# ", M. (2012)" and ", M., Pollard", but not ", F. Engels": initials with no surname after them.
_INITIALS_ONLY_RE = re.compile(r"\s*(?:[^\W\d_]\.[\s-]*)+(?:$|[,(&;\d]|and\b|et\b)")
# Without the cited year or publisher, a shorter title may be anybody's book.
_DISTINCTIVE_TITLE_WORDS = 4
_TITLE_FILLER = set(word_list("title_words", "small_words_in_book_titles"))

# "London: Verso", "Cambridge, MA: MIT Press, 2008": all that follows the title.
_IMPRINT_RE = re.compile(
    r"[^\W\d_][^:;()\d]{1,60}:\s*[^\W\d_][^:;()\d]{1,80}(?:,?\s*\(?(?:1[5-9]|20)\d{2}\)?)?\s*\.?")


def cited_book_imprint(ref: dict) -> bool:
    """Whether the entry closes with "Place: Publisher" right after its title."""
    title, raw = str(ref.get("title") or "").strip(" ."), str(ref.get("raw_entry") or "")
    if not title or title not in raw:
        return False
    after = raw.partition(title)[2]
    return after[:1] == "." and _IMPRINT_RE.fullmatch(after[1:].strip()) is not None


def _words(value) -> list[str]:
    """Letters and digits without accents, so that "Brontë" reads as "Bronte"."""
    text = "".join(
        char for char in unicodedata.normalize("NFKD", str(value or ""))
        if not unicodedata.combining(char)
    )
    return re.findall(r"[^\W_]+", re.sub(r"['’]", "", text).casefold())


def _contains(words: list[str], phrase: list[str]) -> bool:
    return bool(phrase) and any(
        words[i:i + len(phrase)] == phrase for i in range(len(words) - len(phrase) + 1))


def _cited_given_initial(byline: str, surname: list[str]) -> str | None:
    """The first author's given-name initial as printed, or None when there is none."""
    family, _, rest = byline.partition(",")
    family_words = _words(family)
    given = [word for word in _words(rest) if word not in _HONORIFICS]
    # "Smith, Robert"; "Parker Pearson, M." is a compound surname, "John Torpey, Jane Doe" is not.
    if given and (family_words == surname or (
            family_words[-len(surname):] == surname and _INITIALS_ONLY_RE.match(rest))):
        return given[0][0]
    # "Smith R, Jones P", "Smith RJ.", "R. Smith and P. Jones", "Robert Smith"
    first = re.split(r"\s(?:and|et|with)\s|[&;(]", family)[0]
    words = _words(first)
    if not _contains(words, surname):
        return None
    start = next(i for i in range(len(words)) if words[i:i + len(surname)] == surname)
    initials = re.search(r"\s((?:[^\W\d_]\.?[\s-]?){1,3})\s*$", first)
    after = words[start + len(surname):]
    if after:
        return after[0][0] if initials and initials.group(1).isupper() else None
    given = [word for word in words[:start] if word not in _HONORIFICS]
    return given[0][0] if given else None


_CONFIRMED = "book confirmed by title, first author and "
_UNREACHABLE = "book catalogs unreachable (transient): "
_ABSENT = "no catalog record confirms the cited book; absence is not evidence"


def catalogs_were_asked(attempts: list[dict]) -> bool:
    """Whether ``confirm_book`` already answered for this citation."""
    return any(
        str(attempt.get("reason") or "").startswith((_CONFIRMED, _UNREACHABLE, _ABSENT))
        for attempt in attempts if isinstance(attempt, dict)
    )


def confirmation_route(ref: dict) -> dict | None:
    """What the entry states about a whole book, or None when it is not one."""
    if (
        ref.get("source_kind") not in _CONFIRMABLE_KINDS
        or any(str(ref.get(key) or "").strip() for key in ("doi", "pmid", "isbn", "url", "arxiv_id"))
        or not isinstance(ref.get("year"), int)
    ):
        return None
    route = _books._title_only_catalog_route(ref)
    raw = str(ref.get("raw_entry") or "")
    if not route or route["title"] not in raw:
        return None
    title = route["title"].strip(" .,;:\"“”")
    before, _, after = raw.partition(route["title"])
    # "Climate Change" read from "Climate Change 2013: ..." is not the whole title.
    cut_short = title[-1:].isalnum() and re.match(r"\s*[^\W_]", after)
    if cut_short or _PART_OF_A_WORK_RE.search(after):
        return None
    main_title, separator, subtitle = title.partition(":")
    surname = _words(route["first_author_surname"])
    if not _words(main_title) or not _contains(_words(before), surname):
        return None
    return {
        "title": title, "main_title": main_title.strip(), "has_subtitle": bool(separator and _words(subtitle)),
        "surname": route["first_author_surname"], "year": ref["year"], "imprint": _words(after),
        "given_initial": _cited_given_initial(before, surname),
    }


def _same_first_author(route: dict, authors) -> bool:
    names = [name for name in authors or () if isinstance(name, str)]
    words = _words(names[0]) if names else []
    surname = _words(route["surname"])
    if not _contains(words, surname):
        return False
    initials = {word[0] for word in words if word not in surname and word not in _HONORIFICS}
    initial = route["given_initial"]
    return initial is None or not initials or not initial.isalpha() or initial in initials


def _publisher_is_cited(route: dict, publishers) -> bool:
    for publisher in publishers or ():
        name = [word for word in _words(publisher) if word not in _IMPRINT_FILLER]
        if any(len(word) >= 4 for word in name) and _contains(route["imprint"], name):
            return True
    return False


def confirm_record(route: dict, record: dict) -> str | None:
    """How far one catalog record confirms the citation.

    ``edition`` when the record also carries the cited year or publisher (both,
    when the record leaves the cited subtitle out), ``work`` when only a
    distinctive complete title and the author agree.
    """
    if not _same_first_author(route, record.get("authors")):
        return None
    title, subtitle = _words(record.get("title")), _words(record.get("subtitle"))
    cited = _words(route["title"])
    complete = cited in (title, title + subtitle)
    if not complete and (
        subtitle or not route["has_subtitle"] or title != _words(route["main_title"])
    ):
        return None
    same_year = route["year"] in record["years"]
    same_publisher = _publisher_is_cited(route, record.get("publishers"))
    if (same_year or same_publisher) if complete else (same_year and same_publisher):
        return "edition"
    distinctive = [word for word in cited if word not in _TITLE_FILLER]
    return "work" if complete and len(distinctive) >= _DISTINCTIVE_TITLE_WORDS else None


def _openlibrary_records(route: dict) -> list[dict]:
    return [{
        "via": "openlibrary", "title": doc.get("title"), "subtitle": doc.get("subtitle"),
        "authors": doc.get("author_name"), "publishers": doc.get("publisher") or [],
        "years": {year for year in doc.get("publish_year") or () if isinstance(year, int)},
        "first_year": doc.get("first_publish_year"), "abstract": None, "availability": "unknown",
        "url": "https://openlibrary.org" + str(doc["key"]) if doc.get("key") else None,
    } for doc in _books._openlibrary_docs({
        "title": route["main_title"][:200], "author": route["surname"], "limit": "20",
        "fields": "key,title,subtitle,author_name,first_publish_year,publish_year,publisher",
    })]


def _googlebooks_records(route: dict) -> list[dict]:
    records = []
    for item in _books._google_volumes(
        f'intitle:"{route["main_title"][:200]}" inauthor:"{route["surname"]}"', "20",
    ):
        volume = item.get("volumeInfo") or {}
        year = _books._book_year(volume.get("publishedDate"))
        records.append({
            "via": "googlebooks", "title": volume.get("title"), "subtitle": volume.get("subtitle"),
            "authors": volume.get("authors"), "publishers": [volume.get("publisher")],
            "years": {year} if year else set(), "first_year": year,
            "abstract": volume.get("description"), "url": volume.get("infoLink"),
            "availability": _books._gb_availability(item.get("accessInfo") or {}),
        })
    return records


def _confirmed_result(route: dict, ref: dict, record: dict, level: str) -> dict:
    year = route["year"] if route["year"] in record["years"] else record["first_year"]
    title = " ".join(str(record["title"]).split())
    if record.get("subtitle") and _words(route["title"]) != _words(title):
        title = f"{title}: {' '.join(str(record['subtitle']).split())}"
    publisher = next(
        (name for name in record["publishers"] if _publisher_is_cited(route, [name])), None)
    result = _books._book_meta(
        record["via"], title, record["authors"], record["abstract"],
        _CONFIRMED
        + ("cited year or publisher" if level == "edition" else "no matching edition: verify the edition"),
        availability=record["availability"],
        metadata={
            "matched_publisher": publisher, "matched_year": year,
            "publication_date": str(year) if year else None, "matched_url": record["url"],
        },
    )
    result["metadata_match"] = _books._title_route_metadata_match(
        {"title": route["title"], "first_author_surname": route["surname"]},
        ref, title, record["authors"], year)
    result["metadata_match"]["author_match"] = True
    if year and year != route["year"]:
        # The catalog lists the book, not the cited edition: a note, never an error.
        result["metadata_match"].update(year_match=False, year_mismatch_plausible=True)
    result["existence_corroboration"] = "corroborated"
    return result


def confirm_book(ref: dict) -> dict | None:
    """Ask the catalogs for the cited book; None when the entry is not a whole book."""
    route = confirmation_route(ref)
    if route is None:
        return None
    work, failure = None, None
    for via, records_of in (("openlibrary", _openlibrary_records), ("googlebooks", _googlebooks_records)):
        try:
            records = records_of(route)
        except urllib.error.HTTPError as error:
            failure = f"{via}: HTTP {error.code}"
            continue
        except Exception as error:
            failure = f"{via}: network: {type(error).__name__}"
            continue
        for record in records:
            level = confirm_record(route, record)
            if level == "edition":
                return _confirmed_result(route, ref, record, level)
            if level == "work" and work is None:
                work = record
    if work is not None:
        return _confirmed_result(route, ref, work, "work")
    if failure:
        return {"status": "unresolved", "via": "openlibrary/googlebooks",
                "reason": f"{_UNREACHABLE}{failure}"}
    return {"status": "unverified", "via": "openlibrary+googlebooks",
            "reason": _ABSENT}
