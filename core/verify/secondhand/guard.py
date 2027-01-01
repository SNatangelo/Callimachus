#!/usr/bin/env python3
# core/verify/secondhand/guard.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Checks a page the agent reported before it is shown beside a citation.

The agent's word counts for nothing here: the program reads the page itself,
the quote must be printed on it, the page must name the cited work and be by
others, and the quote must report something that shares its terms with the
claim. Passing all of them still makes the page only a pointer for the reader;
no verdict is ever taken from it.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from functools import lru_cache
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import unquote_plus

from core.fetch.storage.fetch_ids import _normalise_doi
from core.fetch.storage.fetch_web_locate_identity import _names_author, _title_occurrences
from core.infra.db.verify.secondhand_storage import ACCEPTED
from core.resolve.sources_identity_probe import _contains_doi
from core.resolve.sources_identity_text import _norm
from core.resolve.sources_identity_titles import _first_author_surname
from core.verify.claim_evidence.evidence.grounding import (
    normalize_for_matching, normalize_with_positions,
)
from core.verify.secondhand.page import read_page
from core.verify.secondhand.third_party import (
    is_the_work, only_names_the_work, prints_a_sentence, repeats_a_sentence,
)
from core.verify.secondhand.words import UNSPACED, stems

_MIN_TITLE_WORDS = 3
_SHARED_STEMS = 2


def shares_terms(quote: str, claim: str) -> bool:
    """Whether the quote speaks of what the claim speaks of."""
    claimed = stems(claim)
    return bool(claimed) and len(claimed & stems(quote)) >= min(_SHARED_STEMS, len(claimed))


def _without_the_word(surname: str, page: str, ref: Mapping[str, Any]) -> str:
    """*page* without the surname in lower case: "he" and "long" name nobody.

    Nothing is taken out for a surname the citation prints that way ("boyd"),
    nor from a page without capitals.  ``ay_surname`` is always in lower case,
    and the title may hold the word: neither says how the name is printed.
    """
    alone = rf"(?<![^\W_]){re.escape(surname)}(?![^\W_])"
    entry, title = str(ref.get("raw_entry") or ""), str(ref.get("title") or "")
    names = entry.partition(title)[0] if title else entry
    printed = " ".join([names, *(str(ref.get(key) or "") for key in ("authors", "first_author"))])
    if page.islower() or not printed.strip() or re.search(alone, printed):
        return page
    return re.sub(alone, " ", page)


def names_source(page: str, ref: Mapping[str, Any]) -> bool:
    """Whether the page prints the DOI, the title, or first author and year."""
    doi = _normalise_doi(ref.get("doi"))
    if doi and _contains_doi(_norm(page), doi):
        return True
    title = str(ref.get("title") or "")
    surname = _first_author_surname(dict(ref))
    names_author = bool(surname) and _names_author(surname, _without_the_word(surname, page, ref))
    if _title_occurrences(title, page) and (
        names_author or len(re.findall(r"\w+", title)) >= _MIN_TITLE_WORDS
    ):
        return True
    year = str(ref.get("year") or "").strip()
    return names_author and bool(
        re.fullmatch(r"\d{4}[a-z]?", year)
        and re.search(rf"(?<!\d){year[:4]}(?!\d)", page)
    )


def is_own_page(url: str, response: Mapping[str, Any], ref: Mapping[str, Any]) -> bool:
    """Whether a page that was read is the cited work's own, also after a redirect."""
    html, text = read_page(response)
    return any(is_the_work(address, ref, html, text) for address in {
        url, str(response.get("url") or url),
    })


@lru_cache(maxsize=8)
def _printed(text: str) -> str:
    # An accented letter may be written as one character or as two.
    return normalize_for_matching(unicodedata.normalize("NFC", text))


def _spans(page: str, quote: str) -> list[tuple[int, int]]:
    """Where the page prints the quote, from the start of a word to the end of one."""
    printed, wanted = _printed(page), _printed(quote)

    def cuts_a_word(position: int) -> bool:
        around = printed[position - 1:position + 1] if position else ""
        return len(around) == 2 and around.isalnum() and not UNSPACED.search(around)

    spans = []
    start = printed.find(wanted) if wanted else -1
    while start >= 0:
        end = start + len(wanted)
        if not cuts_a_word(start) and not cuts_a_word(end):
            spans.append((start, end))
        start = printed.find(wanted, start + 1)
    return spans


_WORD_RE = re.compile(r"[^\W\d_]+")
# "glu- cose": a line of the printed article ended inside the word.
_BROKEN_WORD_RE = re.compile(r"([^\W\d_]+)[-\u2010\u2011]\s+([^\W\d_]+)")


def _with_whole_words(passage: str, page: str, reported: str) -> str:
    """The passage without the hyphens that only broke a word at the end of a line.

    Only what the page or the reported passage writes whole elsewhere is such a word: "T- cell",
    "well- known" and "pre- and post-treatment" keep their hyphen."""
    if not _BROKEN_WORD_RE.search(passage):
        return passage
    whole = set(_WORD_RE.findall(f"{page} {reported}".casefold()))
    hyphenated = re.sub("[\u2010\u2011]", "-", page.casefold())

    def join(broken: re.Match[str]) -> str:
        first, rest = broken.groups()
        word = (first + rest).casefold()
        if not word.isalpha() or word not in whole or f"{first}-{rest}".casefold() in hyphenated:
            return broken.group()
        return first + rest

    return _BROKEN_WORD_RE.sub(join, passage)


def _as_printed(page: str, quote: str) -> str:
    """The passage as the page prints it, which may differ in case from the one reported.

    Case tells units and symbols apart (mW, MW), so the reported text is not shown.
    """
    _normal, printed = normalize_with_positions(unicodedata.normalize("NFC", page))
    found = [" ".join(printed(start, end).split()) for start, end in _spans(page, quote)]
    reported = " ".join(normalize_with_positions(quote)[1](0, None).split())
    return _with_whole_words(reported if reported in found else found[0], page, quote)


def _overlap(spans: list[tuple[int, int]], others: list[tuple[int, int]]) -> bool:
    """Whether two lists of places, each in order, share a character."""
    first = second = 0
    while first < len(spans) and second < len(others):
        (start, end), (other_start, other_end) = spans[first], others[second]
        if start < other_end and other_start < end:
            return True
        if end <= other_start:
            first += 1
        else:
            second += 1
    return False


def _quoted_on(page: str, quote: str, url: str) -> bool:
    # A page that only echoes its own address (a search page) quotes nobody.
    return bool(_spans(page, quote)) and (
        normalize_for_matching(quote) not in normalize_for_matching(unquote_plus(url))
    )


def check_finding(
    finding: Mapping[str, Any], *, order: int, ref: Mapping[str, Any],
    claims: Iterable[Mapping[str, Any]], fetch_page: Callable[[str], Mapping[str, Any] | None],
    citing: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Rows to record for one reported page: one per claim named and concerned, or a refusal.

    ``citing`` are the other sentences of the manuscript that cite the work: a
    copy of the manuscript prints them all, not only those asked about.
    """
    base = {
        "finding_order": order, "ref_id": ref["id"], "claim_id": None,
        "url": finding["url"], "agent_stance": finding["stance"], "quote": finding["quote"],
        "page_sha256": None,
    }
    response = fetch_page(finding["url"])
    page = read_page(response)[1]
    if not page:
        return [{**base, "guard_result": "page_unavailable"}]
    base["page_sha256"] = hashlib.sha256(page.encode("utf-8")).hexdigest()
    if not _quoted_on(page, finding["quote"], finding["url"]):
        return [{**base, "guard_result": "quote_not_on_page"}]
    base["quote"] = quote = _as_printed(page, finding["quote"])
    claims = list(claims)
    sentences = [str(claim.get("sentence") or "") for claim in claims]
    sentences += [sentence for sentence in citing if sentence not in sentences]
    if (
        not names_source(page, ref) or is_own_page(finding["url"], response, ref)
        or prints_a_sentence(page, sentences)
    ):
        return [{**base, "guard_result": "page_not_about_source"}]
    named = set(finding["claim_ids"])  # the stance is about these and no other
    concerned = [
        claim["id"] for claim in claims
        if claim["id"] in named and shares_terms(quote, str(claim.get("sentence") or ""))
    ]
    if (
        not concerned or only_names_the_work(quote, ref)
        or repeats_a_sentence(quote, sentences)
    ):
        return [{**base, "guard_result": "quote_unrelated_to_claim"}]
    return [{**base, "claim_id": claim_id, "guard_result": ACCEPTED} for claim_id in concerned]


def check_findings(
    findings: Iterable[Mapping[str, Any]], *, ref: Mapping[str, Any],
    claims: Iterable[Mapping[str, Any]], citing: Iterable[str],
    fetch_page: Callable[[str], Mapping[str, Any] | None],
) -> list[dict[str, Any]]:
    """Rows to record for all the pages reported about one work, each read once."""
    claims, citing = list(claims), list(citing)
    pages: dict[str, Mapping[str, Any] | None] = {}

    def read(url: str) -> Mapping[str, Any] | None:
        if url not in pages:
            pages[url] = fetch_page(url)
        return pages[url]

    rows: list[dict[str, Any]] = []
    for order, finding in enumerate(findings):
        rows += check_finding(
            finding, order=order, ref=ref, claims=claims, fetch_page=read, citing=citing,
        )

    def both_ways(row: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
        """One passage of one page read for and against the same claim."""
        if (
            row["claim_id"] is None or row["claim_id"] != other["claim_id"]
            or row["page_sha256"] != other["page_sha256"]
            or row["agent_stance"] == other["agent_stance"]
        ):
            return False
        page = read_page(pages[row["url"]])[1]
        return _overlap(_spans(page, row["quote"]), _spans(page, other["quote"]))

    checked: list[dict[str, Any]] = []
    for row in rows:
        if any(both_ways(row, other) for other in rows):
            row = {**row, "claim_id": None, "guard_result": "quote_unrelated_to_claim"}
            if row in checked:  # already refused for another claim
                continue
        checked.append(row)
    return checked
