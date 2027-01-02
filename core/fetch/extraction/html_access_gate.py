# core/fetch/extraction/html_access_gate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pages that reach the full-text size floor without carrying the article body.

``html_fulltext_ok`` admits any page of 1200 characters.  A publisher preview,
an abstract page with its header, a JATS record holding only the front matter
or a MEDLINE/RIS export all pass that floor.  This module names the reason such
a page is not the cited article's full text, so the classifier keeps it out of
the ``fulltext_html`` tier.  It only reads the response; it never decides
identity.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

from core.fetch.extraction.fetch_html import (
    HTML_FULLTEXT_MIN_CHARS, extract_abstract_with_source, extract_page_text, meta_map, strip_tags,
)

ACCESS_WORDING = "access_wording"
NO_BODY_BEYOND_ABSTRACT = "no_body_beyond_abstract"
STRUCTURED_RECORD = "structured_record_without_body"

# Matched on the visible text, so inline markup inside a phrase does not hide it.
#
# The wordings split by what they state.  An EXPLICIT statement says that this
# page is a preview or a teaser of an article the reader has not been given
# ("this is a preview of subscription content", "check access to the full
# text", "continue reading this article", "will be available in PMC on", an
# "access this article/chapter" heading next to a purchase offer).  No amount
# of text on the page contradicts it: publishers print such a statement above
# section snippets, "cited by" blurbs, reference lists, extended-data legends
# and back matter that all look like prose, so these keep gating whatever the
# page size.  A WEAK wording only mentions a login or a policy in passing and
# is printed on open articles too: a bare "access through your institution"
# link or tools box ("... to save articles"), an embargo or open-access policy
# sentence, a related-content box quoting "preview of subscription content".
# Weak wordings gate only when the page does not carry the article body.
_EXPLICIT_WORDING_RE = re.compile(
    r"this is a preview of subscription content"
    r"|check access to the full text"
    r"|continue reading this article"
    r"|will be available in pmc on"
)
_WEAK_WORDING_RE = re.compile(
    r"(?:access|sign(?:ing)? in|log(?:ging)? in)[^.]{0,60}"
    r"through your (?:institution|organi[sz]ation)"
    r"|preview of subscription content"
    r"|delayed release \(embargo\)"
)
# "Access this article" alone is a heading on open pages too; it names a gate
# only next to an institutional login or a purchase offer, and then it is explicit.
_ACCESS_THIS_RE = re.compile(r"access this (?:article|chapter)")
_ACCESS_OFFER_RE = re.compile(r"log in via an institution|buy (?:article|chapter)")
EXPLICIT = "explicit"
WEAK = "weak"

_JATS_FRONT_RE = re.compile(r"<article-meta\b", re.IGNORECASE)
_JATS_BODY_RE = re.compile(r"<body\b[^>]*>(.*?)</body\s*>", re.IGNORECASE | re.DOTALL)
_JATS_EMPTY_BODY_RE = re.compile(r"<body\b[^>]*/>", re.IGNORECASE)
# PMC back-scanned records: the body holds only a pointer to page images.
_SCANNED_COPY_RE = re.compile(r"available as a scanned copy of the original print version")
_CAPTION_LINE_RE = re.compile(
    r"^\s*(?:supplementary\s+)?(?:figure|fig\.|table)\s*[a-z]?\d+[a-z]?\s*[.:|]",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\n+")
_ABSTRACT_FOUND_SHARE = 0.8
_ABSTRACT_CHUNK_MIN_CHARS = 20
_MEDLINE_TAG_RE = re.compile(
    r"^(PMID|OWN|STAT|DCOM|LR|IS|VI|IP|DP|TI|PG|LID|AB|FAU|AU|AD|LA|PT|PL|TA|JT|JID|"
    r"MH|OT|EDAT|MHDA|CRDT|PHST|AID|PST|SO)\s*- ",
    re.MULTILINE,
)
_RIS_TAG_RE = re.compile(r"^(TY|T1|TI|AU|A1|JO|JF|PY|Y1|AB|N2|VL|IS|SP|EP|DO|UR|KW|SN|ER)  - ",
                         re.MULTILINE)
_RECORD_MIN_TAGGED_LINES = 5
# A weak access wording gates a page unless the shown text also carries the
# article body: distinct prose paragraphs outside the abstract.  A preview shows
# the abstract and one or two paragraphs; an open article with a login link, an
# embargo sentence or a related-content box shows many more.  The abstract
# extractor can return only its first section, so the other abstract sections
# (up to five paragraphs) may still be counted: eight paragraphs of 200
# characters, 3000 characters together, stays above abstract plus teaser and
# below the shortest full article the controls model (nine paragraphs).
#
# Only the article proper counts.  Section snippets, "cited by" blurbs, reference
# entries, extended-data legends and back matter are prose-shaped but are not
# the article, so counting stops at the first back-matter heading and skips
# reference-shaped lines.  An article also ends in a Discussion or Conclusion
# section: that heading must follow some body paragraphs and be followed by at
# least one more.  The page text keeps headings as short lines of their own.
_BODY_PARAGRAPH_MIN_CHARS = 200
_BODY_MIN_PARAGRAPHS = 8
_BODY_MIN_CHARS = 3000
_BODY_PARAGRAPHS_BEFORE_CONCLUSION = 3
_HEADING_MAX_CHARS = 100
_REFERENCE_MAX_CHARS = 400
_HEADING_NUMBER = r"(?:(?:\d+(?:\.\d+)*|[ivx]+)[.)]?\s+)?"
_BACK_MATTER_HEADING_RE = re.compile(
    rf"^{_HEADING_NUMBER}(?:references?|bibliography|acknowledg(?:e)?ments?"
    r"|author information|author(?:s['\u2019]?)? contributions?|cited by|section snippets"
    r"|extended data(?: figures?)?(?: and tables?)?|supplementary (?:information|materials?|data)"
    r"|rights and permissions|additional information|competing interests?"
    r"|declarations?(?: of competing interests?)?|conflicts? of interests?|funding"
    r"|data availability(?: statement)?|ethics declarations?)"
    r"(?:\s*\(\d+\))?\s*[.:]?$",
    re.IGNORECASE,
)
_CONCLUSION_HEADING_RE = re.compile(
    rf"^{_HEADING_NUMBER}(?:(?:results|summary|general)\s+(?:and\s+)?)?"
    r"(?:discussion|conclusions?|concluding remarks)"
    r"(?:\s+(?:and|&)\s+(?:conclusions?|discussion|limitations|implications"
    r"|future (?:work|directions)|perspectives?))?\s*[.:]?$",
    re.IGNORECASE,
)
# A leading number or bracket number, a DOI, a CrossRef or PubMed link, a
# "year;volume:pages" citation, and a short "et al." line with a year.
_REFERENCE_LINE_RE = re.compile(
    r"^\s*(?:\[\d+\]|\(\d+\)|\d+[.)\]])\s"
    r"|\bdoi:|\bdoi\.org/|\bcrossref\b|\bpubmed\b"
    r"|\b(?:19|20)\d\d;\s*\d+(?:\(\d+\))?:\s*\d+",
    re.IGNORECASE,
)
_ET_AL_YEAR_RE = re.compile(r"\bet al\b[^\n]{0,80}?\b(?:19|20)\d\d\b", re.IGNORECASE)


def _visible_text(html_text: str) -> str:
    return re.sub(r"\s+", " ", strip_tags(html_text or "")).casefold()


# Site chrome repeated on every page of a publisher, open articles included (a
# header "Sign in through your institution" link), and text the page does not
# show (a dialog kept hidden until a paywall opens it).
_CHROME_TAGS = {"script", "style", "noscript", "template", "header", "nav", "footer"}
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}
_HIDDEN_STYLE_RE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", re.IGNORECASE,
)


# What the storage check leaves out (see ``shows_any_beside_article``): code
# anywhere, and the site's own menu, header or footer, written directly in <body>;
# a header there that holds the page's <h1> is the article's own and is read.
# Anything nested (in <main>, <article> or a wrapper), every template and every
# hidden box is read: when the page's structure is unclear, the prompt counts.
_SKIPPED_EVERYWHERE = {"script", "style"}
_SITE_CHROME_TAGS = {"nav", "header", "footer"}
_DOCUMENT_TAGS = {"html", "body"}


class _ShownText(HTMLParser):
    """The page's shown text outside site chrome.

    ``site_chrome_only`` narrows the chrome to the site's own: code, and a menu,
    header (without the page's <h1>) or footer written directly in <body>.
    Everything else is read, templates and hidden boxes included.
    """

    def __init__(self, site_chrome_only: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._stack: list[tuple[str, bool]] = []
        self._skipping = 0
        self._site_chrome_only = site_chrome_only
        # Text of an open body-level <header>, kept if an <h1> shows up in it.
        self._header_parts: list[str] | None = None
        self._header_has_h1 = False

    def handle_starttag(self, tag, attrs):
        if tag in _VOID_TAGS:
            return
        values = {name: (value or "") for name, value in attrs}
        hidden = "hidden" in values or bool(_HIDDEN_STYLE_RE.search(values.get("style", "")))
        if self._site_chrome_only:
            site_level = all(name in _DOCUMENT_TAGS for name, _skip in self._stack)
            skip = tag in _SKIPPED_EVERYWHERE or (site_level and tag in _SITE_CHROME_TAGS)
            if site_level and tag == "header":
                self._header_parts, self._header_has_h1 = [], False
            elif tag == "h1" and self._header_parts is not None:
                self._header_has_h1 = True
        else:
            skip = tag in _CHROME_TAGS or hidden
        self._stack.append((tag, skip))
        self._skipping += skip

    def handle_startendtag(self, tag, attrs):
        # A browser keeps a self-closed <div/> open: count it so that what follows
        # stays nested (it never starts a skipped box).  Inside a skipped box it
        # changes nothing and must not take that box's own end tag.
        if not self._site_chrome_only or tag in _VOID_TAGS:
            return
        if tag == "h1" and self._header_parts is not None:
            self._header_has_h1 = True
        if not self._skipping:
            self._stack.append((tag, False))

    def handle_endtag(self, tag):
        if self._site_chrome_only and tag in _DOCUMENT_TAGS:
            # A stray </body> must not pop the wrappers a browser keeps, but it
            # does end a site box left open, so what follows is read.
            skipped = [i for i, (_name, skip) in enumerate(self._stack) if skip]
            if skipped:
                self._pop_to(skipped[0])
                # Past a document end that closed a site box, nothing is site chrome.
                self._stack.append(("", False))
            return
        if not any(name == tag for name, _skip in self._stack):
            return
        while self._stack:
            name, _skip = self._stack[-1]
            self._pop_to(len(self._stack) - 1)
            if name == tag:
                break

    def _pop_to(self, index: int) -> None:
        while len(self._stack) > index:
            name, skip = self._stack.pop()
            self._skipping -= skip
            if name == "header" and skip and self._header_parts is not None:
                self._end_body_header()

    def handle_data(self, data):
        if not self._skipping:
            self.parts.append(data)
        elif self._skipping == 1 and self._header_parts is not None:
            self._header_parts.append(data)

    def close(self):
        super().close()
        if self._header_parts is not None:
            self._end_body_header()

    def _end_body_header(self) -> None:
        if self._header_has_h1:
            self.parts.extend(self._header_parts or [])
        self._header_parts, self._header_has_h1 = None, False


def _shown_text(html_text: str, *, site_chrome_only: bool = False) -> str:
    parser = _ShownText(site_chrome_only)
    parser.feed(html_text or "")
    parser.close()
    return re.sub(r"\s+", " ", " ".join(parser.parts)).casefold()


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", (text or "").casefold()))


def access_wording_strength(html_text: str) -> str | None:
    """``EXPLICIT`` for a preview or paywall statement, ``WEAK`` for a passing
    mention of a login or policy, ``None`` when the shown text has neither."""
    visible = _shown_text(html_text)
    if _EXPLICIT_WORDING_RE.search(visible) or (
        _ACCESS_THIS_RE.search(visible) and _ACCESS_OFFER_RE.search(visible)
    ):
        return EXPLICIT
    if _WEAK_WORDING_RE.search(visible):
        return WEAK
    return None


def shows_any_beside_article(html_text: str, markers: tuple[str, ...]) -> bool:
    """Whether ``markers`` appear outside the site's own chrome, hidden boxes included.

    The storage check reads a prompt anywhere in the page, a box a script reveals
    and a template included, as wording about the article; only code and a menu,
    header (without the page's <h1>) or footer written directly in <body> are the
    site's and say nothing about it.
    """
    visible = _shown_text(html_text, site_chrome_only=True)
    return any(marker in visible for marker in markers)


def access_wording(html_text: str) -> bool:
    """Whether the page tells the reader the article sits behind an access gate."""
    return access_wording_strength(html_text) is not None


def structured_record_without_body(raw_text: str) -> bool:
    """A JATS front matter without ``<body>``, or a MEDLINE/RIS citation export."""
    raw = raw_text or ""
    if _JATS_FRONT_RE.search(raw):
        # A self-closing <body/> holds nothing, and must not open a match that
        # runs on into the back matter.
        body = _JATS_BODY_RE.search(_JATS_EMPTY_BODY_RE.sub("", raw))
        if body is None:
            return True
        body_text = _visible_text(body.group(1))
        if not body_text.strip():
            return True
        if _SCANNED_COPY_RE.search(body_text) and len(body_text) < HTML_FULLTEXT_MIN_CHARS:
            return True
    medline = {match.group(1) for match in _MEDLINE_TAG_RE.finditer(raw)}
    if "PMID" in medline and len(_MEDLINE_TAG_RE.findall(raw)) >= _RECORD_MIN_TAGGED_LINES:
        return True
    ris = {match.group(1) for match in _RIS_TAG_RE.finditer(raw)}
    return {"TY", "ER"} <= ris and len(_RIS_TAG_RE.findall(raw)) >= _RECORD_MIN_TAGGED_LINES


def _chars_outside_abstract(page_text: str, abstract_text: str | None) -> int | None:
    """Characters of page prose that are neither the abstract nor a caption.

    The abstract is matched sentence by sentence: an extracted abstract can
    lose a fragment (``P<0.001`` read as a tag) and still be the page's
    abstract.  ``None`` when the abstract is not found in the page.
    """
    chunks = [
        _words(chunk) for chunk in _SENTENCE_SPLIT_RE.split(abstract_text or "")
    ]
    chunks = [chunk for chunk in chunks if len(chunk) >= _ABSTRACT_CHUNK_MIN_CHARS]
    total = sum(len(chunk) for chunk in chunks)
    if not total:
        return None
    body_lines = [line for line in (page_text or "").splitlines() if not _CAPTION_LINE_RE.match(line)]
    page = _words("\n".join(body_lines))
    matched = sum(len(chunk) for chunk in chunks if chunk in page)
    if matched < _ABSTRACT_FOUND_SHARE * total:
        return None
    return len(page) - matched


def _is_reference_line(line: str) -> bool:
    return bool(_REFERENCE_LINE_RE.search(line)) or (
        len(line) < _REFERENCE_MAX_CHARS and bool(_ET_AL_YEAR_RE.search(line))
    )


def carries_article_body(page_text: str, abstract_text: str | None) -> bool:
    """The page text holds a substantial article body next to any abstract.

    Counts distinct prose paragraphs of the article proper: not the abstract,
    a caption, repeated boilerplate, a reference-shaped line, or anything from
    the first back-matter heading on.  The body must also reach a Discussion or
    Conclusion heading and hold a paragraph after it.  Abstract paragraphs are
    left out only when the abstract was extracted; otherwise the thresholds
    alone separate a preview from an article.
    """
    abstract = _words(abstract_text or "")
    paragraphs: set[str] = set()
    concluded_after: set[str] | None = None
    for line in (page_text or "").splitlines():
        text = line.strip()
        if len(text) <= _HEADING_MAX_CHARS:
            if _BACK_MATTER_HEADING_RE.match(text):
                break
            if (
                concluded_after is None
                and _CONCLUSION_HEADING_RE.match(text)
                and len(paragraphs) >= _BODY_PARAGRAPHS_BEFORE_CONCLUSION
            ):
                concluded_after = set()
            continue
        if (
            len(text) < _BODY_PARAGRAPH_MIN_CHARS
            or _CAPTION_LINE_RE.match(line)
            or _is_reference_line(text)
        ):
            continue
        words = _words(line)
        if abstract and words in abstract:
            continue
        if words not in paragraphs and concluded_after is not None:
            concluded_after.add(words)
        paragraphs.add(words)
    return (
        bool(concluded_after)
        and len(paragraphs) >= _BODY_MIN_PARAGRAPHS
        and sum(len(paragraph) for paragraph in paragraphs) >= _BODY_MIN_CHARS
    )


def no_body_beyond_abstract(page_text: str, abstract_text: str | None) -> bool:
    """The page is the abstract, captions and page furniture, not an article body.

    Only an abstract found in the page is subtracted.  A truncated metadata
    abstract (reviewer item B10) is not found and the rule then stays silent.
    """
    outside = _chars_outside_abstract(page_text, abstract_text)
    if outside is None:
        return False
    return outside < max(HTML_FULLTEXT_MIN_CHARS, len(_words(abstract_text or "")))


def weak_prompt_marks_a_paywall(html_text: str, low: str, markers: tuple[str, ...]) -> bool:
    """Whether a weak access prompt (``markers``, printed on open articles too) marks
    ``html_text`` as paywalled; ``low`` is the page lowercased.

    A prompt only in the site chrome (a menu, header or footer written directly in
    <body>) is not wording about the article; one in the article's own header (one
    nested, or holding the page's <h1>), a template or a hidden box still is,
    unless the page carries the article body.
    """
    if not any(marker in low for marker in markers):
        return False
    if not shows_any_beside_article(html_text, markers):
        return False
    return not weak_wording_beside_article_body(
        html_text,
        extract_page_text(html_text),
        extract_abstract_with_source(html_text, meta_map(html_text))[0],
    )


def weak_wording_beside_article_body(
    html_text: str, page_text: str, abstract_text: str | None
) -> bool:
    """No explicit access statement, and the page carries the article body.

    The classifier lets such a page through; storage asks the same question so
    the two agree.
    """
    return access_wording_strength(html_text) != EXPLICIT and carries_article_body(
        page_text, abstract_text
    )


def access_gate_reason(html_text: str, page_text: str, abstract_text: str | None) -> str | None:
    """Why this response is not the article's full text, or ``None``."""
    strength = access_wording_strength(html_text)
    if strength == EXPLICIT or (strength == WEAK and not carries_article_body(page_text, abstract_text)):
        return ACCESS_WORDING
    if structured_record_without_body(html_text):
        return STRUCTURED_RECORD
    if no_body_beyond_abstract(page_text, abstract_text):
        return NO_BODY_BEYOND_ABSTRACT
    return None
