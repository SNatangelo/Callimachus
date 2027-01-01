# core/verify/secondhand/third_party.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a page is by others, and whether a passage of it reports anything.

The cited work's own pages, copies of the manuscript and entries of a reference
list all print the right words without anybody having said something about the
work. What cannot be told apart from them is refused.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher
from itertools import islice
from typing import Any
from urllib.parse import unquote, urlsplit

from core.fetch.extraction import fetch_html as _fetch_html
from core.fetch.storage.fetch_ids import _normalise_doi
from core.fetch.storage.fetch_web_locate_identity import (
    _cited_word, _entry_words, _leads_byline, _title_occurrences, _title_role,
)
from core.resolve.sources_identity_probe import DOCUMENT_IDENTITY_HEAD_CHARS, _contains_doi
from core.resolve.sources_identity_text import _norm
from core.resolve.sources_identity_titles import _first_author_surname
from core.verify.claim_evidence.evidence.grounding import normalize_for_matching
from core.verify.secondhand.words import UNSPACED, stems

_HEADING_META = ("dc.title", "dcterms.title", "og:title", "twitter:title")
_IDENTIFIER_META = (
    "citation_doi", "citation_pmid", "citation_isbn", "dc.identifier", "dc.identifier.doi",
    "dcterms.identifier", "prism.doi", "bepress_citation_doi", "doi", "book:isbn", "og:isbn",
)
_ADDRESS_META = ("og:url", "citation_abstract_html_url", "citation_public_url")
_MAX_HEADING_CHARS = 1_000
_MAX_HEADINGS = 20
_H1 = re.compile(r"<h1\b[^>]*>(.*?)(?:</h1>|\Z)", re.IGNORECASE | re.DOTALL)

# What may stand between a title and the name of the site, journal or author.
_QUOTES = r"\s\"'“”‘’«»"
_TITLE_STARTS = re.compile(rf"(?:^|[|:;.,!?·•»>/\])}}–—]|\s-)[{_QUOTES}]*$")
_TITLE_ENDS = re.compile(rf"[{_QUOTES}]*(?:$|[|:;.,!?·•</\[({{–—]|-\s)")
_SEPARATORS = re.compile(r"([|:;.,!?·•«»<>/\[\](){}–—]|\s-\s|^-|-$)")
# A label by which a page says that it speaks about the work it names.
_ABOUT = re.compile(
    r"(?:(?:an?|the|my|our|book|paper|article|critical|short|brief|invited|plain|language|lay) )*"
    r"(?:review(?:ed)?|commentary|comments?|critique|appraisal|reply|response|discussion|notes"
    r"|summary|explained|journal club|blog|news|press release|podcast|interview|editorial"
    # The free encyclopedia has pages on works, never the works.
    r"|wikipedia)"
    r"(?: (?:on|to|by|from|for|of|about)\b.*)?",
    re.IGNORECASE,
)
# What a publisher or a library prints beside its own title: "Full text: ...".
_KIND = re.compile(
    r"(?:(?:original|research|full|free) )*(?:articles?|paper|text|abstract|pdf|html|research)",
    re.IGNORECASE,
)

# A marker is printed in many ways, or not at all: "[3]", "(Rossi, 2014)", a superscript.
_MARKER = re.compile(r"\[[\d\s,;\-‐-―]+\]|\([^()]*\)")
_YEAR = re.compile(r"\b(?:1[6-9]|20)\d{2}[a-z]?\b")
_RUN_WORDS = 3
# Texts written apart share stock phrases of a few words ("impairs glucose
# tolerance"), or longer ones that say nothing ("as has been shown by a number of
# studies"). Eight words in a row, four of them on the subject, are a copy.
_COPIED_WORDS = 8
_COPIED_STEMS = 4
_COPIED_UNSPACED_CHARS = 16
_QUOTE_SHARE = 2 / 3
_SENTENCE_SHARE = 0.85

_LINK = re.compile(r"(?:https?://|www\.)\S+|\b10\.\d{4,}/\S+", re.IGNORECASE)
# Words a list of references, a catalogue or a mere mention adds to an entry.
_ENTRY_WORDS = frozenset("""
about abstract accessed ahead article articles author authors available bibliography book books
chapter citation citations cited cites citing conference discussed download edited edition editor
editors entitled epub issue journal library listed mentioned online pages paper papers preprint
press print proceedings published publisher reference references retrieved review reviews
research scholar thesis there these this title titled university version volume where which
articolo citata citato consultato disponibile edizione pagine pubblicato rivista ricerca volume
""".split())


def _compact(text: str) -> tuple[str, list[int]]:
    """Letters and digits only, each with its position: accents and hyphens vary."""
    letters: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        for item in "and" if char == "&" else unicodedata.normalize("NFKD", char).casefold():
            if item.isalnum():
                letters.append(item)
                positions.append(index)
    return "".join(letters), positions


def _is_name(part: str, cited: set[str]) -> bool:
    """Whether the words are a site, journal, author or year, not a statement."""
    words = re.findall(r"[^\W\d_]+", part)
    if words and words[0].casefold() in ("what", "why", "how"):
        return False
    return len(words) == 1 or all(
        len(word) < 4 or not word.islower() or _cited_word(word, cited) for word in words
    )


def _title_in(heading: str, title: str, entry: str) -> str | None:
    """How a heading holds this title.

    ``title`` when it says nothing else, but for a site, journal or author;
    ``subtitled`` when a subtitle follows; ``added`` when something else is said;
    ``about`` when the page says that it speaks about the work; None without it.
    """
    wanted = _compact(title)[0]
    found, positions = _compact(heading)
    if not wanted:
        return None
    if (  # a misprint in either
        len(wanted) >= 20 and abs(len(found) - len(wanted)) <= 3
        and SequenceMatcher(None, wanted, found, autojunk=False).ratio() >= 0.92
    ):
        return "title"
    start = found.find(wanted)
    while start >= 0:
        before = heading[:positions[start]]
        after = heading[positions[start + len(wanted) - 1] + 1:]
        if _TITLE_STARTS.search(before) and _TITLE_ENDS.match(after):
            break
        start = found.find(wanted, start + 1)
    else:
        return None
    printed, cited = _compact(entry)[0], _entry_words(entry)
    # Each part with the sign after it: a colon makes a label of what it follows.
    parts = [part.strip() for part in _SEPARATORS.split(before)] + [""]
    named = list(zip(parts[::2], parts[1::2]))
    named += [(part.strip(), "") for part in _SEPARATORS.split(after)[::2]]
    named = [
        (part, sign) for part, sign in named
        if _compact(part)[0] not in printed and not _KIND.fullmatch(part)
    ]
    if any(_ABOUT.fullmatch(part) for part, _sign in named):
        return "about"
    if any(sign == ":" for _part, sign in named):
        return "added"
    if re.match(rf"[{_QUOTES}]*:", after):
        return "subtitled"
    return "title" if all(_is_name(part, cited) for part, _sign in named) else "added"


def _work_in(heading: str, ref: Mapping[str, Any], site: str) -> str | None:
    """How a heading holds the title of the work, whole or without its subtitle."""
    title, entry = str(ref.get("title") or ""), f"{ref.get('raw_entry') or ''} {site}"
    if not title:
        printed = _compact(entry)[0]
        return "title" if len(heading.split()) >= 4 and _compact(heading)[0] in printed else None
    held = _title_in(heading, title, entry)
    main = re.split(r"[:?.–—]\s", title, maxsplit=1)[0]
    if held or main == title or len(main.split()) < 4:
        return held
    held = _title_in(heading, main, entry)
    if held != "subtitled":
        return held
    # The same main title: the subtitle may be the cited one in other words.
    subtitle = {word for word in _words(title[len(main):]) if len(word) >= 4}
    rest = heading.partition(":")[2]
    return "title" if not subtitle.isdisjoint(_words(rest)) else None


def _prints_its_authors(ref: Mapping[str, Any], head: str) -> bool:
    """Whether the title stands on a line of its own, above the first author."""
    surname = _first_author_surname(dict(ref))
    for match in _title_occurrences(str(ref.get("title") or ""), head):
        before = head[head.rfind("\n", 0, match.start()) + 1:match.start()]
        rest, _, below = head[match.end():].partition("\n")
        byline = below.strip().partition("\n")[0]
        if (
            not re.search(r"\w", before) and re.match(r"\W*$|\s*:", rest)
            and _leads_byline(surname, byline) and not re.search(r"\bet al\b|\d{4}", byline)
        ):
            return True
    return False


def _isbn_core(value: str) -> str:
    """The nine digits shared by the two forms of one ISBN."""
    digits = re.sub(r"[^0-9Xx]", "", value)
    return digits[-10:-1] if len(digits) in (10, 13) else ""


def _is_its_address(address: str, ref: Mapping[str, Any]) -> bool:
    doi = _normalise_doi(ref.get("doi"))
    pmid = str(ref.get("pmid") or "").strip()
    decoded = unquote(address)
    try:
        host = urlsplit(address).hostname or ""
    except ValueError:
        host = ""
    return bool(
        (doi and re.search(rf"{re.escape(doi)}(?!\d)", decoded, re.IGNORECASE))
        or (pmid and host.endswith(("ncbi.nlm.nih.gov", "europepmc.org"))
            and re.search(rf"(?<!\w){re.escape(pmid)}(?!\w)", decoded))
        or (address and address.rstrip("/") == str(ref.get("url") or "").strip().rstrip("/"))
    )


def _is_its_identifier(value: str, ref: Mapping[str, Any]) -> bool:
    doi = _normalise_doi(ref.get("doi"))
    pmid = str(ref.get("pmid") or "").strip()
    isbn = _isbn_core(str(ref.get("isbn") or ""))
    return bool(
        (doi and _contains_doi(_norm(value), doi))
        or (pmid and re.fullmatch(rf"(?:pmid\W*)?{re.escape(pmid)}", value.strip(), re.IGNORECASE))
        or (isbn and isbn in {_isbn_core(part) for part in re.split(r"[,;\s]+", value)})
    )


def is_the_work(url: str, ref: Mapping[str, Any], html: str = "", text: str = "") -> bool:
    """Whether a page is the cited work itself, or a publisher's or library's page of it.

    Judged by its address, by the identifiers and titles it gives itself, and by
    a text that opens as the work does. A page about the work has another title,
    or adds something to it.
    """
    if _is_its_address(url, ref):
        return True
    meta = _fetch_html.meta_map(html)
    addresses = [value for key in _ADDRESS_META for value in meta.get(key, ())]
    for tag in re.findall(r"<link\b[^>]*>", html, re.IGNORECASE):
        link = _fetch_html.attrs(tag)
        if str(link.get("rel") or "").lower() == "canonical":
            addresses.append(str(link.get("href") or ""))
    if any(_is_its_address(address, ref) for address in addresses) or any(
        _is_its_identifier(value, ref) for key in _IDENTIFIER_META for value in meta.get(key, ())
    ):
        return True

    site = " ".join(meta.get("og:site_name", ()))[:_MAX_HEADING_CHARS]

    def held(headings: Iterable[str]) -> set[str | None]:
        return {
            _work_in(" ".join(heading.split())[:_MAX_HEADING_CHARS], ref, site)
            for heading in islice(headings, _MAX_HEADINGS) if heading
        }

    # Only the page of a work, at its publisher's or in a library, declares these.
    if held(meta.get("citation_title", ())) & {"title", "subtitled"}:
        return True
    head = unicodedata.normalize("NFKC", text)[:DOCUMENT_IDENTITY_HEAD_CHARS]
    if _title_role(
        str(ref.get("title") or ""), _first_author_surname(dict(ref)), head,
        str(ref.get("raw_entry") or ""),
    ) == "own":
        return True
    roles = (
        held([_fetch_html.page_title(html) or ""])
        | held(value for key in _HEADING_META for value in meta.get(key, ()))
        | held(_fetch_html.strip_tags(found.group(1)) for found in _H1.finditer(html))
    ) - {None}
    if not roles or "about" in roles:
        return False
    # The title alone cannot be told from the work's own page; with something added,
    # the page is the work's only if it prints the authors as its own.
    return roles == {"title"} or _prints_its_authors(ref, head)


def _words(text: str) -> list[str]:
    text = _MARKER.sub(
        lambda found: found.group(0) if found.group(0)[0] == "(" and not _YEAR.search(found.group(0)) else " ",
        text,
    )
    return re.findall(r"[^\W\d_]+", normalize_for_matching(text))


def _is_distinctive(words: list[str]) -> bool:
    """Whether two texts do not print the same words by chance."""
    text = " ".join(words)
    return len(UNSPACED.findall(text)) >= _COPIED_UNSPACED_CHARS or (
        len(words) >= _COPIED_WORDS and len(stems(text)) >= _COPIED_STEMS
    )


def prints_a_sentence(page: str, sentences: Iterable[str]) -> bool:
    """Whether the page prints a citing sentence, as a copy of the manuscript does."""
    printed = f" {' '.join(_words(page))} "
    return any(
        f" {' '.join(words)} " in printed for words in map(_words, sentences) if _is_distinctive(words)
    )


def repeats_a_sentence(quote: str, sentences: Iterable[str]) -> bool:
    """Whether the quote is a citing sentence, contains one, or is mostly made of them."""
    quoted = _words(quote)
    repeated: set[int] = set()
    for sentence in map(_words, sentences):
        distinctive = _is_distinctive(sentence)
        shortest = min(_RUN_WORDS, len(sentence)) if distinctive else _RUN_WORDS
        blocks = [
            block for block in SequenceMatcher(None, quoted, sentence, autojunk=False).get_matching_blocks()
            if block.size >= shortest
        ]
        if distinctive and sum(block.size for block in blocks) >= _SENTENCE_SHARE * len(sentence):
            return True
        for block in blocks:
            repeated.update(range(block.a, block.a + block.size))
    return bool(repeated) and len(repeated) >= _QUOTE_SHARE * len(quoted)


def only_names_the_work(quote: str, ref: Mapping[str, Any]) -> bool:
    """Whether the quote is the entry of the work in a list, and says nothing of it.

    Names and journals the citation does not print are told from a statement by
    their capitals, unless the title is not there or the quote is all capitals.
    """
    title = str(ref.get("title") or "")
    quote = _LINK.sub(" ", quote)
    known = {
        word for value in (title, str(ref.get("raw_entry") or ""))
        for word in re.findall(r"[^\W\d_]+", value.casefold())
    }
    stems = tuple(word for word in known if len(word) >= 4)
    words = re.findall(r"[^\W\d_]+", quote)
    folded = {word.casefold() for word in words}
    named = [word for word in re.findall(r"[^\W\d_]+", title.casefold()) if len(word) >= 4]
    has_title = bool(named) and folded.issuperset(named)
    by_case = has_title and any(word.islower() for word in words)
    said = {
        word.casefold() for word in words
        if (len(word) >= 5 or not (word.islower() or word[0].isupper()))
        and not (by_case and word[0].isupper())
        and word.casefold() not in _ENTRY_WORDS and word.casefold() not in known
        and not word.casefold().startswith(stems)
    }
    # Printed as such, the title leaves a statement at least a verb and its object.
    return len(said) < (2 if _title_occurrences(title, quote) else 1)
