# core/parse/reference_readers/author_date.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-date entries: the year stands between the authors and the title.

APA "Family, I., & Family, I. (YEAR). Title. ...", Elsevier "Family, I., YEAR.
Title. ...", ACL and ACM "Given Family and Given Family. YEAR. Title. ..." and
Chicago author-date "Family, Given, and Given Family. YEAR. Title. ...". The
year closes the author list; the title is the quoted text or the one sentence
that follows the year.
"""

from __future__ import annotations

import re

from ._bylines import Byline, _token_kind, read_byline
from ._style_entries import (
    MAX_ENTRY, YEAR, byline_fields, quoted_title, sentence_title, style_record,
)

NAME = "author-date"
VERSION = "1"
ORDER = 910
STRUCTURAL = True
BYLINE_ONLY = True

_MONTH = r"[A-Z][a-z]{2,8}\.?(?:\s\d{1,2})?(?:\s?[–-]\s?(?:[A-Z][a-z]{2,8}\.?\s)?\d{0,2})?"
_SLOT = re.compile(
    rf"(?:[.,]?\s\((?P<paren>{YEAR})[a-z]?(?:,\s{_MONTH})?\)[.,:]?|[.,]\s(?P<plain>{YEAR})[a-z]?[.:])\s+(?=\S)"
)


def _byline_and_slot(entry: str):
    """The author list and the year slot that closes it, when both are certain."""
    if len(entry) > MAX_ENTRY or entry != entry.strip() or "\n" in entry:
        return None
    slot = _SLOT.search(entry)
    if slot is None:
        return None
    # The stop before the year belongs to a trailing initial or "al.".
    byline = read_byline(entry, slot.start() + (entry[slot.start()] == ".")) or read_byline(entry, slot.start())
    return None if byline is None else (byline, slot)


def _may_hold_the_title(byline: Byline) -> bool:
    """"Smith J. Cancer" reads as one name, but may be "Smith J." and a title."""
    kinds = [_token_kind(token) for token in byline.names[0][0].split(" ")]
    return (len(byline.names) == 1 and kinds[0] == "word" and kinds[-1] == "word"
            and "initial" in kinds)


def _was_read_as_title(entry: str, start: int) -> bool:
    """Whether the generic reading used to take the text at ``start`` for the title."""
    try:
        from core.parse.title_extraction import _extract_title_chain
        from core.parse.title_extraction_shapes import _is_locator_before_bare_links
    except ImportError:
        from title_extraction import _extract_title_chain
        from title_extraction_shapes import _is_locator_before_bare_links
    title = _extract_title_chain(entry)
    return (bool(title) and entry.find(title) == start
            and not _is_locator_before_bare_links(entry, title))


def titleless_byline(entry: str) -> dict | None:
    """The authors alone, for an entry in which no title was read."""
    found = _byline_and_slot(entry)
    if found is None:
        return None
    byline, slot = found
    fields = byline_fields(entry, byline, NAME)
    if _may_hold_the_title(byline):
        # Read as before: the list counted only where this same text after the
        # year was taken for a title ("PMID: 1"), and never gave a surname.
        if parse_fields(entry) is None or not _was_read_as_title(entry, slot.end()):
            return None
        fields.pop("first_author", None)
    return fields


def parse_fields(entry: str) -> dict | None:
    found = _byline_and_slot(entry)
    if found is None:
        return None
    byline, slot = found
    quoted = quoted_title(entry)
    if quoted is not None and quoted[0] == slot.end():
        title = quoted[1]
    elif quoted is not None or entry[slot.end()] in "‘'":
        return None
    else:
        title = sentence_title(entry, slot.end())
    if title is None:
        return None
    return style_record(entry, NAME, VERSION, byline, title,
                        slot.span("paren") if slot.group("paren") else slot.span("plain"))
