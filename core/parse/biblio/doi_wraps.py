#!/usr/bin/env python3
# core/parse/biblio/doi_wraps.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Wrapped-DOI repair and submission-footer detection for reference text."""

import re
import urllib.parse
try:
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from word_lists import word_list


# The punctuation a DOI may contain and an address must escape: # ( ) + / : ; < > [ ]
_DOI_ESCAPE = re.compile(r"%(?:2[389BF]|3[ABCE]|5[BD])", re.IGNORECASE)


def decode_doi_escapes(doi: str) -> str:
    """A DOI copied from an address, with its own punctuation back.

    "10.1002/...3.0.CO;2-%23" is the registered "10.1002/...3.0.CO;2-#": asked for
    as printed, it does not exist.
    """
    return _DOI_ESCAPE.sub(lambda escape: urllib.parse.unquote(escape.group(0)), doi)


# A journal's submission history — "Received June 13, 2005 … Accepted March 28,
# 2006" — is printed at the foot of the article, and the extractor can leave it
# hanging past the last reference, where the splitter reads it as one more entry
# ("San Diego, CA: Academic Press. Received …", filed under "diego") that then
# shows up as a reference nobody cites.  No real reference carries a
# Received-then-Accepted date pair, so an entry that does is the footer, not a
# source.
_SUBMISSION_FOOTER_RE = re.compile(
    r"\bReceived\b[\s\S]{0,80}?\b(?:1[6-9]|20)\d{2}\b[\s\S]{0,140}?"
    r"\b(?:Accepted|Revision\s+received)\b",
    re.IGNORECASE)


def _is_submission_footer(raw: str) -> bool:
    return bool(_SUBMISSION_FOOTER_RE.search(raw or ""))


# A line wrap inside a DOI leaves a space the extractor cannot see past, so the
# DOI comes out truncated ("10.1093/be" for "10.1093/beheco/art050") or missing
# altogether when the break falls right after the slash ("10.1525/ tran...").
# Both are unresolvable, and the reference is then reported as unverified even
# though it is an ordinary indexed article.
#
# Re-joining is only safe where the continuation cannot be something else, because
# gluing a following token onto a complete DOI would forge an identifier that may
# itself resolve — to the wrong work. Two things follow a finished DOI in practice:
# prose ("... 104454 SUPPLEMENT.", "... 0330046. URL"), always capitalised, and a
# page range or year ("10.1234/abcxyz 12-34", "... 2013 study of"). Both are
# excluded below, and how much structure the continuation must show depends on
# whether the head itself already looks finished.
_DOI_HEAD_RE = re.compile(r"10\.\d{4,9}/\S*")
# A continuation may also begin with the DOI-internal "." when the wrap fell
# just before it ("10.1016/j.clgc .2017.10.006"); ``_doi_continuation`` gates it.
_DOI_CONT_RE = re.compile(r"[.a-z0-9(][^\s]*")
# A four-digit year opening a continuation is the next sentence, not the DOI's tail.
_YEAR_TOKEN_RE = re.compile(r"(?:19|20)\d{2}\b")
_DOI_REGISTRANT_WRAP_RE = re.compile(
    r"(?P<head>(?:\bdoi\s*:\s*|https?://(?:(?:www|dx)\.)?doi\.org/)10\.)"
    r"(?P<left>\d{1,8})[ \t\r\n]+(?P<right>\d{1,8})(?=/)",
    re.IGNORECASE,
)
_DOI_RESOLVER_HOSTS = frozenset(
    {"doi.org", "www.doi.org", "dx.doi.org", "www.dx.doi.org"}
)

# A PDF wrap can also split a short word inside an ordinary URL path
# (".../how-wo mens-body" -> ".../how-womens-body").  Keep this deliberately
# narrower than a general whitespace join: both fragments must be lowercase and
# short, and the continuation must immediately retain path structure.  The
# combined-word length gate rejects ordinary prose following a short URL path.
_SHORT_MIDPATH_WRAP_RE = re.compile(
    r"(?P<prefix>https?://[^\s)]*(?:/|-))"
    r"(?P<left>[a-z]{1,3})[ \t\r\n]+"
    r"(?P<right>[a-z]{1,5})(?P<tail>[-/][\w./#?=&%~+\-]+)"
)


def _rejoin_short_midpath_wrap(text: str) -> str:
    """Repair only tightly bounded, short-word URL path wraps."""
    def replace(match: re.Match) -> str:
        word = match.group("left") + match.group("right")
        if not 3 <= len(word) <= 8:
            return match.group(0)
        return match.group("prefix") + word + match.group("tail")

    return _SHORT_MIDPATH_WRAP_RE.sub(replace, text)


# A URL cannot end on a path separator, a query operator or an underscore, nor in
# the middle of a word of its last path segment; where the entry's text goes on
# with a token that no sentence and no new entry opens with, the wrap fell inside
# the URL ("…/human/" + "EPAR/keytruda", "…/study/" + "NCT02578680",
# "…/EPAR/keyt" + "ruda").
_URL_OPEN_END_RE = re.compile(r"(?P<url>https?://[^\s)]*[/=?&_-])[ \t]+(?P<cont>[\w][\w./#?=&%~+-]*)")
_URL_MIDWORD_RE = re.compile(
    r"(?P<url>https?://[^\s)]*/[A-Za-z0-9]+)[ \t]+(?P<cont>[a-z][a-z0-9]*)(?=\.?[ \t]*(?:\n|$)|\.[ \t])"
)
# Words that follow a finished URL in a reference ("Accessed 2024", "available",
# "published online 2020", "2nd ed.").
_AFTER_URL_WORDS = frozenset(word_list("reference_words", "words_after_an_address"))
# A year, an ordinal ("2nd") or a bare number opens the entry's next element, never
# a URL fragment.
# A capitalised word that is still a path segment: a file name ("Report.pdf") or a slug of
# three hyphenated segments or more ("Non-small-cell-lung-treatment-pdq"), the latter only
# when it ends the entry: "Non-small-cell lung cancer guideline" is prose.
_CAPITAL_FILE_RE = re.compile(r"\.(?:pdf|html?|aspx?|php|docx?|xml|txt)$", re.IGNORECASE)
_CAPITAL_SLUG_RE = re.compile(r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+){2,}$")
# Only the end of the entry or a closing bracket or quote may follow; ":", "," or ";" and
# a word ("State-of-the-art: a review") is prose.
_ENDS_THE_ENTRY_RE = re.compile(r"(?:$|\n|[)\]>\"'\u201d\u00bb])")
_NOT_A_FRAGMENT_RE = re.compile(r"(?:\d+(?:st|nd|rd|th)?|(?:19|20)\d{2}[a-z]?)$", re.IGNORECASE)


def _is_url_fragment(token: str, url: str = "", following: str = "") -> bool:
    """Whether *token*, the text after a wrapped URL, can be the rest of that URL: it
    carries URL punctuation ("/", ".", "-", "_", "=", "%") or is a mixed alphanumeric
    identifier ("NCT02578680").  A bare word, a year, an ordinal or a denylisted prose
    word ("accessed", "published") never is."""
    word = token.rstrip(".,;:)")
    if not word or word.lower() in _AFTER_URL_WORDS:
        return False
    if url.endswith("=") and word.isalnum():
        return True  # the value of a query parameter: "search?id=" + "12345"
    if _NOT_A_FRAGMENT_RE.match(word):
        return False
    capital_path = _CAPITAL_FILE_RE.search(word) or (
        _CAPITAL_SLUG_RE.match(word) and _ENDS_THE_ENTRY_RE.match(following))
    if word[0].isupper() and not re.search(r"[\d/_=%]", word) and not capital_path:
        return False  # a capitalised word is prose ("U.S.", "Peer-reviewed", "E-pub")
    if re.search(r"[/.\-_=%]", word):
        return True
    return bool(re.search(r"[A-Za-z]", word) and re.search(r"\d", word))


def _rejoin_wrapped_url(text: str) -> str:
    """Join a URL with the continuation of a line wrap that fell inside it."""
    def open_end(match: re.Match) -> str:
        cont = match.group("cont")
        if not _is_url_fragment(cont, match.group("url"), match.string[match.end():]):
            return match.group(0)
        return match.group("url") + cont

    def mid_word(match: re.Match) -> str:
        if match.group("cont") in _AFTER_URL_WORDS:
            return match.group(0)
        return match.group("url") + match.group("cont")

    return _URL_MIDWORD_RE.sub(mid_word, _URL_OPEN_END_RE.sub(open_end, text))


def _rejoin_wrapped_doi_registrant(text: str) -> str:
    """Repair one line wrap inside a DOI registrant in explicit DOI context."""
    def replace(match: re.Match) -> str:
        registrant = match.group("left") + match.group("right")
        if 4 <= len(registrant) <= 9:
            return match.group("head") + registrant
        return match.group(0)

    return _DOI_REGISTRANT_WRAP_RE.sub(replace, text)


def _complete_truncated_doi_url(url: str, doi: str | None, citation_context: str) -> str:
    """Complete a DOI URL only when its path is a prefix of the same DOI."""
    if not doi or doi.count("(") != doi.count(")"):
        return url
    try:
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return url
    if parsed.scheme.lower() not in {"http", "https"} or host not in _DOI_RESOLVER_HOSTS:
        return url
    observed = urllib.parse.unquote(parsed.path.lstrip("/")).rstrip(".,;>")
    if not observed or observed.casefold() == doi.casefold():
        return url
    if not doi.casefold().startswith(observed.casefold()):
        return url
    if urllib.parse.unquote(citation_context).casefold().count(observed.casefold()) != 1:
        return url
    return urllib.parse.urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            "/" + urllib.parse.quote(doi, safe="/"),
            parsed.query,
            parsed.fragment,
        )
    )


def _doi_continuation(head: str, cont: str) -> bool:
    """Whether ``cont`` is the rest of a DOI broken by a line wrap."""
    if re.match(r"[a-z][a-z0-9+.-]*://", cont, re.IGNORECASE):
        return False                       # a new URI is not a DOI continuation
    if cont.startswith("."):
        # The wrap split immediately before a DOI-internal period, so the head
        # ("…/j.clgc", "…/jmor", "…/rsbl") is unfinished and the period is its
        # separator.  Accept a multi-group numeric suffix (".2017.10.006",
        # ".2015.0694", ".20533-5") or a pure-numeric run too long to be a year
        # (".20272"); a bare wrapped year (". 2013 study of …") carries neither
        # and is left alone.
        return bool(re.search(r"\d[.\-]\d", cont) or re.search(r"\.\d{5,}", cont))
    if not re.search(r"\d", cont):
        return False                      # prose after a DOI carries no digits
    if head.endswith("/"):
        return True                       # a DOI suffix is never empty
    if "/" in cont:
        return True                       # prose words and page ranges have no slash
    if re.search(r"\d{7,}", cont):
        return True                       # no page range runs to seven digits
    if re.match(r"[a-z]", cont):
        return True                       # wrap inside a word: "heco/art050", "beh.2023..."
    if head.endswith("("):
        return True                       # a DOI never ends on an opening bracket
    if head.endswith("."):
        # A DOI does not end on its own separator either ("caac." + "21763",
        # "j.jtho.2015.09." + "009"), so the next token is its tail — when that token
        # reads as one: it carries a digit, is no bare year (the next sentence:
        # "…/y. 2013 study of") and no page range, and has room for a suffix.
        token = re.match(r"[A-Za-z0-9]+", cont)
        if (
            token and len(token.group(0)) >= 3 and re.search(r"\d", token.group(0))
            and not _YEAR_TOKEN_RE.fullmatch(token.group(0))
            and not re.match(r"\d+[-–]\d", cont)
        ):
            return True
    if head.endswith((")", ".", "-", ":")):
        # The head breaks off on a DOI-internal separator, so it is unfinished
        # whatever follows: accept a continuation carrying digit structure
        # ("10.1016/S1470-2045(17) 30891-4"). A bare year still fails this, which
        # is what keeps "...10.x/y. 2013 study of ..." intact.
        return bool(re.search(r"\d[.\-]\d", cont))
    # Head ends on an alphanumeric, so it may well be complete. Require an
    # internal period ("8.022") — that separates a broken suffix from a page
    # range, whose separator is a hyphen ("10.1234/abcxyz 12-34").
    return bool(re.search(r"\d\.\d", cont))


# A wrap right after the DOI's "10." leaves the head with no registrant at all:
# "doi:10." + "3322/caac.21763".  The continuation must read as "registrant/suffix"
# — in explicit DOI context any, elsewhere only a suffix with a letter, a dot, five
# digits or two hyphens, so "10. 2013/14 season" is not a DOI, and never after a volume or issue label
# ("vol. 10. 2008/2009.").  A year before the slash with no letter or dot after it is a
# document number ("Report 10. 2020/12345"): only a DOI label or address vouches for it.
_VOLUME_LABEL_RE = re.compile(r"\b(?:vol(?:ume)?|issue|no|nr|num(?:ber)?)\b\.?\s*$", re.IGNORECASE)
_DOI_PREFIX_WRAP_RE = re.compile(
    r"(?P<head>(?:(?:\bdoi\s*:?\s*|https?://(?:(?:www|dx)\.)?doi\.org/[ \t]*)10\.)"
    r"|(?<![\w./])10\.)[ \t]+(?P<rest>\d{4,9}/\S+)",
    re.IGNORECASE,
)
# A hyphen the compositor added before the "." that opens the next DOI group
# ("10.3322/caac-" + ".21763") is not part of the DOI.
_DOI_COMPOSITOR_HYPHEN_RE = re.compile(r"(10\.\d{4,9}/\S*?[A-Za-z])-[ \t]*(?=\.\d)")


def _rejoin_wrapped_doi_prefix(text: str) -> str:
    """Repair a wrap that fell right after the DOI's leading ``10.``."""
    def replace(match: re.Match) -> str:
        head, rest = match.group("head"), match.group("rest")
        explicit = not head.startswith("10.")
        registrant, suffix = rest.split("/", 1)
        suffix = suffix.rstrip(_DOI_CLOSERS)
        numbered = not re.search(r"[A-Za-z.]", suffix)
        if not explicit and (
            numbered and (re.fullmatch(r"(?:19|20)\d\d", registrant)
                          or not re.search(r"\d{5}|\d-\d+-\d", suffix))
            or _VOLUME_LABEL_RE.search(match.string, max(0, match.start() - 12), match.start())
        ):
            return match.group(0)
        return head + rest

    return _DOI_PREFIX_WRAP_RE.sub(replace, text)


def _rejoin_wrapped_doi(text: str) -> str:
    """Undo a line wrap that split a DOI, leaving anything after a DOI untouched."""
    out = _DOI_COMPOSITOR_HYPHEN_RE.sub(r"\1", _rejoin_wrapped_doi_prefix(text))
    for _ in range(4):  # a DOI can be broken more than once; converges quickly
        joined = _rejoin_wrapped_doi_once(out)
        if joined == out:
            break
        out = joined
    return out


# A dash set apart on both sides and followed by a plain word separates a DOI
# from prose ("... - open access", "... - ISSN 1234"); a PDF line wrap that
# breaks a DOI at a hyphen leaves a fragment with digits or a single letter.
_SPACED_WORD_DASH_RE = re.compile(r"\s+[–—-]\s+(?=[A-Za-z]{3,}(?![\w-]))")
# The space in front is taken only from where it starts: tried from every space of a
# long run, the search was quadratic.  The matches are those of "\s*dash\s*".
_DASH_RE = re.compile(r"(?:(?<!\s)\s+)?[–—-]\s*")


def _collapse_dash_spacing(text: str) -> str:
    """Join hyphens that PDF extraction spaced out, except a dash before prose."""
    parts: list[str] = []
    position = 0
    for match in _SPACED_WORD_DASH_RE.finditer(text):
        parts.append(_DASH_RE.sub("-", text[position:match.start()]))
        parts.append(match.group(0))
        position = match.end()
    parts.append(_DASH_RE.sub("-", text[position:]))
    return "".join(parts)


# What can follow a DOI inside a citation without belonging to it. "ISSN" and
# "ISBN" can also be part of the DOI itself ("10.3969/j.ISSN.1000-1234.2019.05.002",
# "10.1000/journal-ISSN.12"): they are a label only when a bare number, or nothing
# joined by "." or "-", follows them. Another label may follow that number.
_DOI_LABELS = "PMID|PMCID|Epub|Accessed|Cited|Available"
_DOI_TAIL_RE = re.compile(
    rf"[.;,:\-]?[\[(]?(?:{_DOI_LABELS}"
    rf"|ISSN(?![.\-](?!L\b|\d{{4}}-?\d{{3}}[\dXx](?:[.;,\-](?:{_DOI_LABELS}|ISSN|ISBN)|(?![\w.\-]*\w)))\w)"
    r"|ISBN(?![.\-](?!1[03]\b(?=\W|$)|97[89]|(?:\d-?){9}[\dXx](?!\w))\w))\b.*$"
)
_DOI_CLOSERS = ".,;:>\"'”’»"
_DOI_BRACKETS = {")": "(", "]": "[", "}": "{"}


def _trim_citation_doi_wrappers(value: str) -> str:
    """Remove the punctuation and trailing fields a citation puts after a DOI,
    without dropping balanced DOI parentheses or brackets."""
    doi = _DOI_TAIL_RE.sub("", value)
    while doi:
        last = doi[-1]
        if last in _DOI_CLOSERS:
            doi = doi[:-1]
        elif last in _DOI_BRACKETS and doi.count(last) > doi.count(_DOI_BRACKETS[last]):
            doi = doi[:-1]
        else:
            break
    return doi


def _rejoin_wrapped_doi_once(text: str) -> str:
    match = _DOI_HEAD_RE.search(text)
    while match:
        end = match.end()
        rest = text[end:]
        head = match.group(0)
        whitespace = " \t\r\n" if head.endswith("/") else " \t"
        space = len(rest) - len(rest.lstrip(whitespace))
        if space:
            # An empty suffix is proven unfinished. DOI suffixes are case
            # insensitive, but uppercase prose after a complete DOI stays out.
            cont = (
                re.match(_DOI_CONT_RE.pattern, rest[space:], re.IGNORECASE)
                if head.endswith("/") else _DOI_CONT_RE.match(rest[space:])
            )
            if cont and not head.endswith((",", ";")) and _doi_continuation(head, cont.group(0)):
                return text[:end] + rest[space:]
        match = _DOI_HEAD_RE.search(text, match.start() + 1)
    return text
