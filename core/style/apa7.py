# core/style/apa7.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""APA 7th (author-date)."""
import re
from . import common as c
from .source_type import without_trailing_link

_Y = r"(?:1[5-9]\d{2}|20\d{2})[a-z]?"
_MONTH = r"[A-Za-z]+\.?"
APA_DATE = re.compile(
    r"\(\s*(?:(?:ca\.\s*)?" + _Y + r"(?:\s*[-\u2013/]\s*" + _Y + r")?"
    r"(?:,\s*" + _MONTH + r"(?:\s*[-\u2013]\s*" + _MONTH + r")?"
    r"(?:\s+\d{1,2}(?:\s*[-\u2013]\s*\d{1,2})?)?)?"
    r"|n\.\s?d\.(?:-[a-z])?|in\s+press(?:-[a-z])?)\s*\)",
    re.IGNORECASE)
# A date right after the author block, just not (fully) in parentheses:
# "Rossi, M. 2019.", "Rossi, M., & Bianchi, L. (2019.", "Rossi, M. et al. n.d.".
# Case-sensitive on purpose: "Brown, N. D." is an author, not "n.d.".
BARE_DATE_AFTER_AUTHORS = re.compile(
    r"(?:\b[A-Z]\.|\bet al\.)\s*,?\s*\(?\s*(?:" + _Y + r"\b|n\.\s?d\.|in press\b)")


def check(entry: str, source_type: str) -> dict:
    d = []
    # APA wants the date in parentheses near authors: "(2020).", and also
    # "(2020, March 15).", "(2020, March-April).", "(2019-2020).", "(1923/2010).",
    # "(ca. 1920).", "(n.d.)." and "(in press)." (APA 7, 9.14-9.17, 9.41).
    # A missing date is METADATA (no_year); a date in the right place but
    # without its parentheses is FORMAT (year_parens). Only the former reaches
    # the badge, so anything less certain than a bare date right after the
    # authors counts as missing (fail closed): a year elsewhere may be a DOI,
    # URL, title or page number.
    if not APA_DATE.search(entry):
        if BARE_DATE_AFTER_AUTHORS.search(entry):
            d.append(c.dev("year_parens", "Year not in parentheses as required by APA: '(2020).'", "error"))
        else:
            d.append(c.dev("no_year", "Year not detected.", "error"))
    if not c.INITIALS_DOTTED.search(entry):
        d.append(c.dev("authors_format",
                       "Expected 'Surname, A. B.' with dotted initials (APA)."))

    if source_type == "article":
        if not c.has_doi(entry):
            d.append(c.dev("no_doi", "APA 7 requires the DOI as URL (https://doi.org/...) if available."))
        elif not c.DOI_URL.search(entry):
            d.append(c.dev("doi_as_url", "DOI present but not as https://doi.org/... URL.", "warning"))
        if not re.search(r"\b\d+\s*\(\s*\d+\s*\)", entry):
            d.append(c.dev("vol_issue", "Volume(issue) not detected, e.g. '12(3)'.", "warning"))
    elif source_type == "book":
        if not re.search(r"[A-Z][a-zà-ÿ].*\.\s*$", without_trailing_link(entry)):
            d.append(c.dev("publisher", "Final publisher not detected (APA: '... Publisher.')."))
    elif source_type == "webpage":
        if not c.has_url(entry):
            d.append(c.dev("no_url", "Webpage without URL.", "error"))
    else:
        d.append(c.dev("unknown_type", "source_type undetermined: style cannot be fully checked.", "warning"))

    return c.result(d)
