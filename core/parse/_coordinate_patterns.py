# core/parse/_coordinate_patterns.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regex fragments and compiled patterns shared by the coordinate extractor."""

from __future__ import annotations

import re

try:
    from core.parse.name_chars import LETTER, LOWER, UPPER
except ImportError:  # direct execution fallback
    from name_chars import LETTER, LOWER, UPPER


_DASHES = "-‐‑‒–—−"

_ELOCATOR_TOKEN = r"[A-Za-z][A-Za-z0-9]*\d[A-Za-z0-9]*"

_ELOCATOR_RANGE = rf"{_ELOCATOR_TOKEN}\s*[{_DASHES}]\s*{_ELOCATOR_TOKEN}"

_LOCATOR = (
    rf"(?:{_ELOCATOR_RANGE}|{_ELOCATOR_TOKEN}|"
    rf"\d+\s*[{_DASHES}]\s*\d+)"
)

# A double volume is printed "1-2" or "1/2". It never opens after another number or
# dash ("0-12-345"), where the last number alone is the volume, as before.
_VOLUME = rf"(?:(?<![{_DASHES}\d/])\d{{1,3}}[{_DASHES}/]\d{{1,3}}|\d{{1,4}})"
# In "2014;1-2:2-7" the year is not the volume and "1-2" is not its page range.
_NOT_YEAR_BEFORE_DOUBLE_VOLUME = (
    rf"(?!(?:19|20)\d{{2}}\s*;\s*\d{{1,3}}[{_DASHES}/]\d{{1,3}}\s*[:(])"
)
_ISSUE = rf"[A-Za-z0-9/]+(?:\s*[{_DASHES}]\s*[A-Za-z0-9/]+)?"
# A supplement issue ("Suppl", "Suppl 1", "Supplement_1", "Suppl. 2") is kept as
# printed, like any other issue token: the stored value must equal its source
# span.  It is never a numbered issue, so digit-only issue checks reject it.
_SUPPLEMENT_ISSUE = r"Suppl(?:ement)?\.?(?:[\s_]*\d{1,3})?(?![A-Za-z0-9])"
# ``132(Suppl 1):``, ``132 Suppl 1:`` and ``38, suppl. 1:`` (parenthesis opened and
# closed together).  The volume must follow the year-and-volume delimiter (``;`` or
# ``<year>,``), so title prose such as ``omega-3 supplement: 12-week trial`` can
# never be read as ``volume 3, supplement issue, locator 12``.
_SUPPLEMENT_TUPLE_HEAD = (
    r"(?:(?<=;)|(?<=\b(?:19|20)\d{2},))\s*"
    rf"(?P<volume>\d+)(?:\s*(?P<paren>\()\s*|,?\s+)"
    rf"(?P<issue>{_SUPPLEMENT_ISSUE})\s*(?(paren)\))\s*[,;:]\s*"
)

_PARENTHESIZED_YEAR_TAIL_RE = re.compile(
    rf"(?P<volume>\d{{1,4}})\s*\(\s*(?P<year>(?:19|20)\d{{2}})\s*\)\s*:?\s*"
    rf"(?P<locator>{_LOCATOR}|\d{{1,9}})"
    r"(?=\s*[.;]?\s*(?:\[[A-Za-z0-9][A-Za-z0-9:./_-]{0,79}\]\s*)*"
    r"[.;]?\s*$)",
    re.I,
)

_REPEATED_VOLUME_COLON_ISSUE_PAGES_RE = re.compile(
    rf"\b(?P<volume>\d{{1,4}})\s*:\s*(?P<issue>{_ISSUE})\s+"
    rf"(?P=volume)\s*,\s*(?P<locator>\d+\s*[{_DASHES}]\s*\d+)"
    rf"\s*\((?:19|20)\d{{2}}\)\s*[.]?\s*$",
    re.I,
)

_ATTACHED_VENUE_VOLUME_PAGE_RANGE_YEAR_RE = re.compile(
    rf"(?<=[^\W\d_])(?P<volume>\d{{1,4}})\s*,\s*"
    rf"(?P<pages>\d+\s*[{_DASHES}]\s*\d+)\s*"
    r"\(\s*(?P<year>(?:19|20)\d{2})\s*\)\s*[.]?\s*$"
)

_POST_LOCATOR_YEAR_RE = re.compile(
    r"(?P<volume>\d{1,4})\s*,\s*(?P<locator>\d{2,9})\s*"
    r"\(\s*(?P<year>(?:19|20)\d{2})\s*\)",
    re.I,
)

_COMPACT_INITIAL_AUTHOR = (
    rf"[{UPPER}][{LETTER}'’.-]+\s+[A-Z]{{1,4}}"
)

_COMPACT_INITIAL_AUTHOR_HEAD_RE = re.compile(
    r"^\s*(?:" + _COMPACT_INITIAL_AUTHOR + r",\s+)+"
    + _COMPACT_INITIAL_AUTHOR + r"\.\s+"
)

_COMPACT_INITIAL_CONTAINER_YEAR_RE = re.compile(
    rf"\.(?P<container>[A-Z][{LETTER} .&'’()\-]{{1,100}}?)"
    r"(?P<year>(?:18|19|20|21)\d{2});"
)

_COMPACT_INITIAL_ISSUE_PAGE_RANGE_RE = re.compile(
    rf"\d{{1,4}}\(\s*{_ISSUE}\s*\)\s*:\s*"
    rf"\d{{1,9}}\s*[{_DASHES}]\s*\d{{1,9}}\.?\s*$"
)

_AUTHOR_UPPER = f"{UPPER}"

_AUTHOR_NAME_TOKEN = (
    rf"(?:(?:[{LOWER}][{LETTER}'’‐‑‒–—\-]*\s+){{0,2}}"
    rf"[{_AUTHOR_UPPER}][{LETTER}'’‐‑‒–—\-]*)"
)

_AUTHOR_SURNAME = (
    rf"{_AUTHOR_NAME_TOKEN}(?:\s+{_AUTHOR_NAME_TOKEN}){{0,2}}"
)

_AUTHOR_INITIAL_ATOM = (
    rf"[{_AUTHOR_UPPER}]\.(?:-\s*[{_AUTHOR_UPPER}]\.)?"
    rf"(?!\s+(?!(?i:et\s+al\.))[{LOWER}])"
)

_AUTHOR_INITIAL_SEQUENCE = (
    rf"{_AUTHOR_INITIAL_ATOM}"
    rf"(?:(?:\s+|(?=[{_AUTHOR_UPPER}]\.)){_AUTHOR_INITIAL_ATOM}){{0,3}}"
    rf"(?:\s+[{_AUTHOR_UPPER}](?=\s*(?:,|&|(?i:and)\b)))?"
)

_SURNAME_FIRST_AUTHOR = re.compile(
    rf"{_AUTHOR_SURNAME},\s*{_AUTHOR_INITIAL_SEQUENCE}"
    r"(?:\s+(?i:Jr|Sr|II|III|IV))?"
)

_AUTHOR_LIST_SEPARATOR = re.compile(
    r"\s*(?:,\s*(?:&\s*|(?i:and)\s+)?|&\s*|(?i:and)\s+)"
)

_AUTHOR_ET_AL = re.compile(r"\s*(?i:et\s+al\.)")

_ABBREVIATED_CONTAINER_TAIL = re.compile(
    rf"(?:[{UPPER}]\.|[{UPPER}][{LETTER}0-9&'’/-]{{1,}}\.)\s*"
    rf"(?:[{UPPER}][{LETTER}0-9&'’/-]*\.?\s*){{1,10}}"
)

_BARE_CONTAINER_INITIALISM = re.compile(r"[A-Z]{2,10}")

_CAMELCASE_CONTAINER_TAIL = re.compile(r"(?=[a-z])(?=.*[A-Z])[A-Za-z0-9]+$")
_MONTH = (
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
    r"(?:\s*[-/]\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?)?"
    r"(?:\s+\d{1,2})?"
)
