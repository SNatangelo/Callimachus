# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure Crossref candidate-set helpers."""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from core.resolve.matching.authors import _fold_author
from core.resolve.matching.profiles import _crossref_first_author, _crossref_year
from core.resolve.matching.titles import (
    TITLE_MIN_TOKENS,
    _title_key,
    _title_pair_tokens,
)
from core.resolve.word_lists import word_list

_SMALL_WORDS = frozenset(word_list("venue_words", "small_words_in_journal_initials"))
_CHAPTER_TYPES = frozenset({"book-chapter", "book-part", "book-section", "reference-entry"})


def candidate_dedupe_key(
    msg: dict,
    *,
    complete_title: Callable[[object], object],
    compact_title: Callable[[object], object],
) -> tuple[str, object]:
    """Return the (DOI, compact title) identity used to deduplicate candidates."""
    return (
        str(msg.get("DOI") or "").strip().casefold(),
        compact_title(complete_title(msg)),
    )


def has_viable_identity(
    items: Iterable[dict],
    *,
    author: object,
    verify_min: float,
    match_profile: Callable[[dict], dict],
    is_eligible: Callable[[dict, dict], bool],
) -> bool:
    """Return whether any eligible candidate carries a viable identity signal."""
    return any(
        (
            profile.get("title_overlap") is not None
            and profile["title_overlap"] >= 0.85
            and (
                profile.get("author_match") is True
                or not author
            )
        )
        or profile.get("score", 0.0) >= verify_min
        for msg in items
        for profile in [match_profile(msg)]
        if is_eligible(msg, profile)
    )


def _prints_journal(raw_entry: str, msg: dict) -> bool:
    """Whether the entry prints the journal's name, whole or abbreviated: "N Engl J Med"."""
    def words(text: object) -> list[str]:
        return [word for word in _title_key(text).split() if word not in _SMALL_WORDS]

    printed = words(raw_entry)
    for name in (*(msg.get("container-title") or ()), *(msg.get("short-container-title") or ())):
        journal = words(name)
        for at in range(len(printed) - len(journal) + 1 if journal else 0):
            short = printed[at:at + len(journal)]
            # Four letters at least: "N. C." are the initials of an author.
            if short == journal or len("".join(short)) > 3 and all(map(str.startswith, journal, short)):
                return True
    return False


def titleless_entry_names_record(
    raw_entry: object, msg: dict, *, titles: Iterable[object],
) -> bool:
    """Whether an entry whose title was not read still names this Crossref record.

    Either the entry prints the record's own title, preceded by nothing or by its
    first author too, or it prints together its first author, year (the one
    before or after will do), volume and first page or article number, with the
    same last page when it prints one. A record without a volume or pages, or with
    a volume that is no number, is named by its first author, year and journal,
    unless the volume it has is not printed. This never
    identifies the cited work: it only says the search did not come back empty.
    A record titled like its own journal (front matter) is named by every entry
    of that journal, so its title names nothing.
    """
    entry = f" {_title_key(raw_entry)} " if isinstance(raw_entry, str) else ""
    if not entry.strip() or not isinstance(msg, dict):
        return False
    containers = msg.get("container-title")
    own_containers = {
        _title_key(name) for name in (containers if isinstance(containers, list) else [containers])
        if isinstance(name, str)
    }
    author = _fold_author(_crossref_first_author(msg))
    for title in titles:
        if (
            isinstance(title, str) and _title_key(title) not in own_containers
            and len(_title_pair_tokens(title, title)[0]) >= TITLE_MIN_TOKENS
        ):
            before, printed, _after = entry.partition(f" {_title_key(title)} ")
            if printed and (
                not author or not re.search(r"[^\W\d_]{2}", before)
                or f" {author} " in f" {_fold_author(before)} "
            ):
                return True
    names = _fold_author(re.sub(r"\s+", " ", raw_entry))
    volume, page = msg.get("volume"), msg.get("page") or msg.get("article-number")
    pages = re.fullmatch(
        r"\s*([a-z]{0,2}\d+)(?:\s*[-‐‑–—]\s*([a-z]{0,2}\d+))?\s*", page, re.IGNORECASE,
    ) if isinstance(page, str) else None
    year = _crossref_year(msg)
    if year is None or len(author) < 2:
        return False
    if f" {author} " not in f" {names} " or not any(f" {year + near} " in entry for near in (-1, 0, 1)):
        return False
    numbered = isinstance(volume, str) and volume.strip().isdigit()
    if pages is None or not numbered:
        return (not numbered or f" {volume.strip()} " in entry) and _prints_journal(raw_entry, msg)
    first, last = pages[1], pages[2] or pages[1]
    # "1123-31" abbreviates "1123-1131".
    ends = {last, last.lstrip("0")} | {last[cut:] for cut in range(1, len(last)) if len(last) == len(first)
                                        and last[:cut] == first[:cut]}
    # "S77" may be cited as "77".
    letters = re.match(r"[a-z]*", first, re.IGNORECASE)[0]
    ends |= {end[len(letters):] for end in ends if letters and end.startswith(letters)}
    return re.search(
        rf"(?<!\d){volume.strip()}\b.*?(?<!\d)(?:{letters})?{first[len(letters):]}(?!\d)"
        rf"(?!\s*[-‐‑‒–—−]+\s*(?!(?:{'|'.join(sorted(ends))})(?!\d))[a-z]{{0,2}}\d)",
        raw_entry, re.DOTALL | re.IGNORECASE,
    ) is not None


def search_result_total_complete(
    total_results: object, items: list,
) -> tuple[int | None, bool]:
    """Return the usable Crossref total-results and whether it covers every item."""
    total = (
        total_results if type(total_results) is int and total_results >= 0 else None
    )
    complete = (
        type(total_results) is int
        and total_results >= 0
        and total_results == len(items)
    )
    return total, complete


def chapter_of_the_cited_book(
    ref: dict,
    msg: dict,
    *,
    complete_title: Callable[[dict], object],
    same_title: Callable[[dict, object], bool],
) -> bool:
    """Whether a record is one chapter of the book that the entry cites whole.

    Only an entry that prints no volume, pages or other part cites the whole book.
    """
    containers = msg.get("container-title") or ()
    if isinstance(containers, str):
        containers = [containers]
    return (
        msg.get("type") in _CHAPTER_TYPES
        and not ref.get("cited_coordinates")
        and any(same_title(ref, name) for name in containers)
        and not same_title(ref, complete_title(msg))
    )
