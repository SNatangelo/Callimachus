# core/resolve/providers/_issue_common.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Small deterministic helpers shared by official issue adapters."""

from __future__ import annotations

import re
import unicodedata


def coordinate(ref: dict, kind: str) -> str | None:
    for item in ref.get("cited_coordinates") or ():
        if isinstance(item, dict) and item.get("kind") == kind:
            value = item.get("normalized_value") or item.get("raw_value")
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def text_key(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


# Leading-anchored supplement page forms: "S110", "S-110", "S 110", "110S",
# "110S-112S", "Suppl 110", "suppl. 110", "Suppl110".  The parser emits an
# S-prefixed page as an e-locator or locator ("S110", "S110-S112") and a fused
# "Suppl110" as an e-locator; the other forms are kept recognized so that a
# supplement page never reaches a numbered-issue inventory (fail closed).  A
# plain page or range ("110-120"), an e-locator ("e123"), an article number and
# a Roman numeral never match.
_SUPPLEMENT_LOCATOR = re.compile(
    r"(?:S[\s-]?\d|\d+S(?![A-Z0-9])|SUPPL(?:EMENT)?\.?\s*\d)", re.IGNORECASE,
)
_LEADING_PAGE = re.compile(r"(\d+)")


def has_supplement_locator(ref: dict) -> bool:
    """Whether the cited page locator is a supplement page form.

    Recognized: "S110", "S110-S112", "S-110", "S 110", "110S", "110S-112S",
    "Suppl 110", "suppl. 110" and "Suppl110" (see ``_SUPPLEMENT_LOCATOR``).

    A supplement page printed after a volume(issue) pair does not locate the
    regular numbered issue, so a numbered-issue table of contents cannot attest
    it.  Unprefixed pages and e-locators such as "e123" are not supplements.
    """
    for kind in ("article_page_range", "article_locator", "elocator"):
        value = coordinate(ref, kind)
        if value is not None and _SUPPLEMENT_LOCATOR.match(value):
            return True
    return False


def supports_numbered_issue(ref: dict, aliases: frozenset[str]) -> bool:
    source_kind = ref.get("source_kind") or ref.get("source_type")
    return bool(
        source_kind in {"article_like", "article"}
        and text_key(coordinate(ref, "container")) in aliases
        and str(coordinate(ref, "volume") or "").isdigit()
        and str(coordinate(ref, "issue") or "").isdigit()
        and not has_supplement_locator(ref)
    )


def _shares_first_page_or_author(ref: dict, members: list[dict]) -> bool:
    """Whether any member positively shares the cited first page or first author.

    Only member fields actually present are used (``locator``, ``first_author``);
    a member lacking them contributes nothing.
    """
    try:
        from core.resolve.matching.authors import _name_family, _name_may_be_registered
    except ImportError:  # direct execution
        from resolve.matching.authors import _name_family, _name_may_be_registered

    cited_locator = coordinate(ref, "article_page_range") or coordinate(ref, "article_locator")
    page_match = _LEADING_PAGE.match(cited_locator or "")
    cited_page = int(page_match.group(1)) if page_match else None
    names = [name for name in ref.get("authors") or () if isinstance(name, str)]
    if not names and isinstance(ref.get("first_author"), str):
        names = [ref["first_author"]]
    family = _name_family(names[0]) if names else ""
    for member in members:
        member_page = _LEADING_PAGE.match(str(member.get("locator") or "").strip())
        if cited_page is not None and member_page and int(member_page.group(1)) == cited_page:
            return True
        author = member.get("first_author")
        if len(family) >= 2 and isinstance(author, str) and _name_may_be_registered(author, [family]):
            return True
    return False


def target_status(ref: dict, members: list[dict]) -> tuple[str, int | None]:
    """Find a unique member while keeping unreliable parsed titles non-negative.

    Exact normalized containment in the original citation is positive evidence.
    Absence is allowed only when the parser supplied a substantial title that is
    itself visibly present in the original citation.  Locator-only and malformed
    title fragments therefore remain inconclusive.  A short cited title form may
    abbreviate a longer member title, so absence is also withheld when any member
    positively shares the cited first page or the cited first author.
    """
    raw_key = text_key(ref.get("raw_entry"))
    cited_title_key = text_key(ref.get("title"))
    cited_year = str(ref.get("year") or "").strip()
    present: list[int] = []
    borderline = False
    for order, member in enumerate(members):
        title_key = text_key(member.get("title"))
        if not title_key:
            continue
        member_year = str(member.get("year") or "").strip()
        year_ok = not cited_year or not member_year or cited_year == member_year
        exact_in_raw = len(title_key.split()) >= 3 and title_key in raw_key
        exact_parsed = bool(cited_title_key and cited_title_key == title_key)
        if year_ok and (exact_in_raw or exact_parsed):
            present.append(order)
            continue
        cited_tokens = set(cited_title_key.split())
        member_tokens = set(title_key.split())
        if cited_tokens and member_tokens:
            overlap = len(cited_tokens & member_tokens) / len(cited_tokens | member_tokens)
            borderline = borderline or overlap >= 0.50
    if len(present) == 1:
        return "present", present[0]
    if present or borderline:
        return "inconclusive", None
    title_tokens = cited_title_key.split()
    title_reliable = (
        len(title_tokens) >= 4
        and cited_title_key in raw_key
        and sum(token.isalpha() for token in title_tokens) >= 3
    )
    if title_reliable and not _shares_first_page_or_author(ref, members):
        return "absent", None
    return "inconclusive", None
