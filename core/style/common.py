# core/style/common.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
common.py - helpers shared by all style modules.

Each style module exposes: check(entry: str, source_type: str) -> dict
with shape: {"conforms": bool, "deviations": [{"code","message","severity"}]}.

Severity levels:
  "error"   — definite format violation; always blocks conforms.
  "warning" — likely format issue that can be verified from plain text; blocks conforms.
  "note"    — structural limitation (e.g. italics not verifiable from plain text);
              does NOT block conforms, shown as informational in the report.

Checks are heuristic and declared as such: they catch obvious deviations
(missing year, malformed DOI, absent quotes where required, author-year order)
but do not replace a full citation validator. A labelled false-positive warning
is better than a wrongly declared conformance.
"""
import re

YEAR = re.compile(r"\b(1[5-9]\d{2}|20\d{2})\b")
DOI = re.compile(r"10\.\d{4,9}/\S+")
DOI_URL = re.compile(r"https?://(?:dx\.)?doi\.org/10\.\d{4,9}/", re.IGNORECASE)
URL = re.compile(r"https?://[^\s)]+")
PAGES = re.compile(r"\b(?:\d+\s*[-\u2013]\s*\d+|e\d{4,}|[A-Za-z]\d{4,})\b")
# Initials like "AB" or "A.B." after a surname (Vancouver/AMA). In "Diederik P.
# Kingma and Jimmy Ba" the letter is a middle initial: a surname follows it.
INITIALS_VANC = re.compile(
    r"[A-Z][a-zA-ZÀ-ÿ]+\s+[A-Z]{1,3}\b(?!\.\s+[A-Z][\w'’-]+(?:,|\s+and\b))")
# "Surname, A. B." (APA/Chicago/MLA author-date)
INITIALS_DOTTED = re.compile(r"[A-Z][a-zA-ZÀ-ÿ]+,\s+[A-Z]\.")
ACCESSED = re.compile(r"accessed|consultato|retrieved|visitato", re.IGNORECASE)
# A page range opened after a volume/issue colon or "p."/"pp.":
# "393(10167):1958-72", "14:1958-72", "pp. 1958-70". Not an ISO date
# ("Accessed: 2021-05-03"), whose colon follows a word and whose tail is "-MM-DD".
_PAGE_RANGE_LEAD = re.compile(r"(?:[\d)]\s*:|\bpp?\.)\s*$", re.IGNORECASE)
_RANGE_TAIL = re.compile(r"\s*[-\u2013]\s*\d(?!\d?-\d{1,2}\b)")
# A list marker the parser may leave on an entry: "[1] ", "1. ", "1) ".
_LEADING_MARKER = re.compile(r"\s*(?:\[\d+\]|\d{1,3}[.)])\s+")
# First author with dotted initials and no comma: "Rossi M.A.", "Rossi M. A.", "Rossi M.,".
# Not a one-initial author followed by a genus abbreviation: "Rossi M. E. coli ...".
_FIRST_AUTHOR_DOTTED = re.compile(
    r"\s*[A-Z\u00c0-\u00de][A-Za-z\u00c0-\u00ff'\u2019\-]+\s+[A-Z]\."
    r"(?:\s?[A-Z]\.(?!\s[a-z])|,)")
# "Surname AB" also for a surname with a non-ASCII capital ("Öztürk A").
_VANC_AUTHOR = re.compile(r"[A-Z\u00c0-\u00de][a-zA-Z\u00c0-\u00ff]+\s+[A-Z]{1,3}\b")


FORMAT, METADATA = "format", "metadata"
# FORMAT: how an element is written (punctuation, order, labels, quotes,
# parentheses, initials). METADATA: a required element is missing or malformed.
# Only an error-severity METADATA deviation degrades the claim badge: a missing
# element can mean a fabricated or broken reference, a formatting slip cannot.
DEVIATION_KIND = {
    "no_year": METADATA, "no_url": METADATA, "no_pages": METADATA,
    "no_accessed": METADATA, "no_doi": METADATA, "book_fields": METADATA,
    "publisher": METADATA,
    "year_parens": FORMAT, "authors_format": FORMAT, "authors_dotted": FORMAT,
    "doi_prefix": FORMAT, "doi_as_url": FORMAT, "vol_issue": FORMAT,
    "vol_issue_pages": FORMAT, "vol_label": FORMAT, "no_label": FORMAT,
    "pp_label": FORMAT, "title_quotes": FORMAT, "italics_unverifiable": FORMAT,
    "unknown_type": FORMAT,  # checker limitation, not a property of the entry
}


def deviation_kind(code: str) -> str:
    # Fail closed: an unclassified code counts as METADATA, so it keeps flagging.
    return DEVIATION_KIND.get(code, METADATA)


def degrades_badge(deviation: dict) -> bool:
    return (deviation.get("severity") == "error"
            and deviation_kind(deviation.get("code")) == METADATA)


def dev(code: str, message: str, severity: str = "warning") -> dict:
    return {"code": code, "message": message, "severity": severity}


def result(deviations: list[dict]) -> dict:
    blocking = [d for d in deviations if d["severity"] != "note"]
    return {"conforms": len(blocking) == 0,
            "deviations": deviations}


def has_year(entry: str) -> bool:
    """A publication-year-like number that is not the start of a page range."""
    for m in YEAR.finditer(entry):
        if (_PAGE_RANGE_LEAD.search(entry, 0, m.start())
                and _RANGE_TAIL.match(entry, m.end())):
            continue
        return True
    return False


def has_pages(entry: str) -> bool:
    """Page range or e-locator outside DOIs and URLs (whose digits are not pages)."""
    return bool(PAGES.search(URL.sub(" ", DOI.sub(" ", entry))))


def vanc_authors_at_start(entry: str) -> bool:
    """'Surname AB' within the author list, i.e. before the first '. '."""
    entry = _LEADING_MARKER.sub("", entry, count=1)
    return bool(_VANC_AUTHOR.search(re.split(r"\.\s", entry, maxsplit=1)[0]))


def first_author_dotted(entry: str) -> bool:
    return bool(_FIRST_AUTHOR_DOTTED.match(_LEADING_MARKER.sub("", entry, count=1)))


def has_doi(entry: str) -> bool:
    return bool(DOI.search(entry) or DOI_URL.search(entry))


def has_url(entry: str) -> bool:
    return bool(URL.search(entry))
