#!/usr/bin/env python3
# core/resolve/sources_identity_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Visible-text normalisation and token helpers used by source identity checks.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import html as _html
import re
import unicodedata
from html.parser import HTMLParser

try:
    from .sources_constants import DOCUMENT_IDENTITY_HEAD_CHARS
except ImportError:  # direct execution fallback
    from resolve.sources_constants import DOCUMENT_IDENTITY_HEAD_CHARS
from .word_lists import word_list


_STOP = set(word_list("title_words", "common_words_in_documents"))
_WORD = re.compile(r"[a-zA-Zà-ÿ]{3,}")

# A locator is not a title, wherever the question is asked; matching's own title
# guard reads this same pattern rather than keeping a second copy of the rule.
LOCATOR_TITLE_RE = re.compile(r"^(?:https?://|www\.|doi:|10\.\d{4,9}/)", re.IGNORECASE)

# Whether a title exists at all is a different question from which of its words are
# distinctive, so this deliberately does NOT use _STOP.  That list carries journal
# names — science, nature, cell, lancet — because they are noise when scanning a
# document's text; judged by it, "The skewness of science" is a titleless reference,
# which is how a real title came to be checked against nothing.
_TITLE_FUNCTION_WORDS = frozenset(word_list("title_words", "small_words_in_document_titles"))


def probe_title_is_usable(title: str | None) -> bool:
    """Whether there is enough of a title here to check a document against."""
    text = str(title or "").strip()
    if not text or LOCATOR_TITLE_RE.match(text):
        return False
    words = []
    for word in _identity_comparison_tokens(text):
        if word in _IDENTITY_SCRIPT_MARKERS:
            continue
        letters = "".join(char for char in word if char.isalpha())
        if len(letters) >= 3:
            words.append(word)
    return len([word for word in words if word not in _TITLE_FUNCTION_WORDS]) >= 2


def _norm(s: str) -> str:
    text = unicodedata.normalize("NFC", s or "").lower()
    text = text.replace("\u00ad", "")
    # Rejoin words split by PDF/line-break hyphenation artifacts such as
    # "convolu- tional" or "im- age" before token and phrase matching.
    text = re.sub(r"(?<=\w)-\s+(?=\w)", "", text)
    return text


_IDENTITY_HTML_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl",
    "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2",
    "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol",
    "p", "pre", "section", "table", "tbody", "td", "tfoot", "th", "thead",
    "tr", "ul",
})
_IDENTITY_HTML_HIDDEN_TAGS = frozenset({"head", "noscript", "script", "style", "template", "title"})
_IDENTITY_INLINE_STYLE_TAGS = frozenset({"b", "em", "i", "strong"})
_IDENTITY_HTML_TAGS = frozenset({
    "a", "abbr", "acronym", "address", "area", "article", "aside", "audio", "b",
    "base", "bdi", "bdo", "blockquote", "body", "br", "button", "canvas", "caption",
    "cite", "code", "col", "colgroup", "data", "datalist", "dd", "del", "details",
    "dfn", "dialog", "dir", "div", "dl", "dt", "em", "embed", "fieldset", "figcaption",
    "figure", "font", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "head",
    "header", "hgroup", "hr", "html", "i", "iframe", "img", "input", "ins", "kbd",
    "label", "legend", "li", "link", "main", "map", "mark", "menu", "meta", "meter",
    "nav", "noscript", "object", "ol", "optgroup", "option", "output", "p", "param",
    "picture", "pre", "progress", "q", "rp", "rt", "ruby", "s", "samp", "script",
    "search", "section", "select", "slot", "small", "source", "span", "strong", "style",
    "sub", "summary", "sup", "table", "tbody", "td", "template", "textarea", "tfoot",
    "th", "thead", "time", "title", "tr", "track", "u", "ul", "var", "video", "wbr",
    # Crossref and publisher title markup also uses this small-caps wrapper.
    "scp",
}) | _IDENTITY_HTML_HIDDEN_TAGS
_IDENTITY_SCRIPT_MARKERS = frozenset({
    "subscriptopen", "subscriptclose", "superscriptopen", "superscriptclose",
})


def _identity_decode_data(value: str) -> str:
    """Decode one additional entity layer and unwrap safe encoded title spans."""
    decoded = _html.unescape(value)
    for tag in ("scp", "span"):
        pattern = re.compile(rf"<{tag}\b[^<>]*>(?P<body>[^<>]*)</{tag}\s*>", re.IGNORECASE)
        decoded = pattern.sub(lambda match: match.group("body"), decoded)
    return decoded


class _IdentityVisibleHTMLParser(HTMLParser):
    """Expose visible HTML text for identity comparisons without retaining markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _IDENTITY_HTML_HIDDEN_TAGS:
            self._hidden_stack.append(tag)
            return
        if self._hidden_stack:
            return
        if tag in _IDENTITY_HTML_BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in _IDENTITY_INLINE_STYLE_TAGS:
            # The valid-style helper has already rendered complete supported
            # wrappers. Anything still present is ambiguous and must remain
            # distinguishable from a plain title.
            self.parts.append(" unsupportedstyleopen ")
        elif tag == "scp":
            # Only a complete, bare small-caps pair is rendered before parsing.
            self.parts.append(" unsupportedmarkupopen ")
        elif tag == "sub":
            self.parts.append(" subscriptopen ")
        elif tag == "sup":
            self.parts.append(" superscriptopen ")
        elif tag not in _IDENTITY_HTML_TAGS and not attrs and "-" not in tag:
            # Preserve an unfamiliar bare angle-bracketed word as visible input.
            # This keeps literal comparisons such as ``a <comparison> b`` from
            # silently turning into HTML tags during identity matching.
            self.parts.append(f" {tag} ")

    def handle_endtag(self, tag: str) -> None:
        if self._hidden_stack:
            if tag in self._hidden_stack:
                while self._hidden_stack:
                    if self._hidden_stack.pop() == tag:
                        break
            return
        if tag in _IDENTITY_HTML_BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in _IDENTITY_INLINE_STYLE_TAGS:
            self.parts.append(" unsupportedstyleclose ")
        elif tag == "scp":
            self.parts.append(" unsupportedmarkupclose ")
        elif tag == "sub":
            self.parts.append(" subscriptclose ")
        elif tag == "sup":
            self.parts.append(" superscriptclose ")
        elif tag not in _IDENTITY_HTML_TAGS and "-" not in tag:
            self.parts.append(f" {tag} ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if not self._hidden_stack:
            self.parts.append(data)


def _identity_visible_text(value: str | None) -> str:
    """Return a bounded, visible-text view used only by identity comparisons."""
    original = str(value or "")
    if "<" not in original and not re.search(r"&(?:#[0-9]+|#x[0-9a-f]+|[a-z][a-z0-9]+);", original, re.IGNORECASE):
        return original
    try:
        from .matching.titles import _comparison_text_with_valid_inline_styles
    except ImportError:  # pragma: no cover - direct execution fallback
        from matching.titles import _comparison_text_with_valid_inline_styles

    value, _ = _comparison_text_with_valid_inline_styles(original)
    # Crossref small-caps is a known plain-text style wrapper outside matching's
    # supported i/em/b/strong styles. Strip only a complete, bare pair.
    value = re.sub(r"<scp>([^<>]+)</scp\s*>", r"\1", value, flags=re.IGNORECASE)
    parser = _IdentityVisibleHTMLParser()
    parser.feed(value)
    parser.close()
    return "".join(_identity_decode_data(part) for part in parser.parts)


def _is_latin_letter(char: str) -> bool:
    return char.isalpha() and unicodedata.name(char, "").startswith("LATIN ")


def _identity_normalized_text(value: str | None) -> str:
    """Normalize a title comparison while preserving non-Latin combining marks."""
    visible = unicodedata.normalize("NFKC", _identity_visible_text(value)).casefold()
    folded: list[str] = []
    previous_base_is_latin = False
    for char in visible:
        if unicodedata.category(char).startswith("M"):
            if not previous_base_is_latin:
                folded.append(char)
            continue
        decomposed = unicodedata.normalize("NFKD", char)
        if (
            decomposed
            and _is_latin_letter(decomposed[0])
            and all(unicodedata.category(item).startswith("M") for item in decomposed[1:])
        ):
            folded.append(decomposed[0])
            previous_base_is_latin = True
            continue
        folded.extend(decomposed)
        previous_base_is_latin = _is_latin_letter(decomposed[-1]) if decomposed else False
    normalized = "".join(folded).replace("\u00ad", "")
    return re.sub(r"(?<=\w)-\s+(?=\w)", "", normalized)


def _identity_comparison_tokens(value: str | None) -> list[str]:
    """Tokenize visible, Unicode-normalized text for title identity checks."""
    tokens: list[str] = []
    current: list[str] = []
    for char in _identity_normalized_text(value):
        category = unicodedata.category(char)
        if char.isalnum() or (category.startswith("M") and current):
            current.append(char)
        elif current:
            tokens.append("".join(current))
            current = []
    if current:
        tokens.append("".join(current))
    return tokens


def _identity_distinctive_tokens(value: str | None) -> set[str]:
    """Match the existing distinctive-token policy with Unicode title words."""
    result = set()
    for token in _identity_comparison_tokens(value):
        letters = "".join(char for char in token if char.isalpha())
        if len(letters) >= 3 and token not in _STOP:
            result.add(token)
    return result


def _identity_comparison_phrase(value: str | None) -> str:
    return " ".join(_identity_comparison_tokens(value))


_BIBLIOGRAPHY_HEADING_RE = re.compile(
    r"^[ \t]*(?:(?:\d+(?:\.\d+)*|[A-Z])[.)]?[ \t]+)?"
    r"(?:references|bibliography)"
    r"(?:[ \t]*[:.][ \t]*.*|[ \t]+(?:\[\s*\d+\s*\]|\d+[.)]|"
    r"[A-Z][\w'’.-]{1,40},).*)?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _bibliography_heading_position(text: str) -> int:
    """Return a normalized-text offset only for a bibliography section heading."""
    match = _BIBLIOGRAPHY_HEADING_RE.search(text or "")
    if match is None:
        return -1
    return len(_phrase_text((text or "")[:match.start()]))


_OUTLINE_MARKER = r"(?:[A-Za-z]|[0-9]+|[ivxlcdmIVXLCDM]+)[.)][ \t]+"
_OUTLINE_HEADING_RE = re.compile(_OUTLINE_MARKER + r"[^\d.,;:!?\r\n]{1,100}")
_OUTLINE_LINE_RE = re.compile(r"^([ \t]*" + _OUTLINE_MARKER + r"[^\n]*)", re.MULTILINE)


def _is_contents_outline_entry(match: re.Match[str]) -> bool:
    """Require a labelled contents list or the same headings repeated in the body."""
    text = match.string
    before = [line.strip() for line in text[:match.start()].splitlines()]
    next_start = match.end() + 1
    next_break = text.find("\n", next_start)
    after = text[next_start:next_break if next_break >= 0 else len(text)].strip()
    headings = [*before[-2:], match.group().strip()]
    if len(headings) < 3 or not all(
        _OUTLINE_HEADING_RE.fullmatch(line) for line in (*headings, after)
    ):
        return False

    for line in reversed(before):
        if line.casefold() in {"contents", "table of contents"}:
            return True
        if not _OUTLINE_HEADING_RE.fullmatch(line):
            break

    # PDF extraction can omit the contents label. Confirm that each named
    # section, including References, reappears on its own line in order.
    pos = match.end()
    for heading in headings:
        section = re.compile(r"^[ \t]*" + re.escape(heading) + r"[ \t]*\r?$", re.I | re.M)
        repeated = section.search(text, pos)
        if repeated is None:
            return False
        pos = repeated.end()
    return True


def _title_in_body_after_outline(match: re.Match[str], title_phrase: str) -> bool:
    text = match.string
    head_end = min(len(text), DOCUMENT_IDENTITY_HEAD_CHARS)
    boundary = _BIBLIOGRAPHY_HEADING_RE.search(text, match.end(), head_end)
    body_end = boundary.start() if boundary else head_end
    earlier_headings = {
        heading.strip().casefold() for heading in _OUTLINE_LINE_RE.findall(text[:match.start()])
    }
    parts = _OUTLINE_LINE_RE.split(text[match.end():body_end])
    for heading, passage in zip(parts[1::2], parts[2::2]):
        if heading.strip().casefold() not in earlier_headings:
            # Before a section from the outline reappears, an unnumbered
            # continuation can still be part of a wrapped index entry.
            paragraph = re.search(r"\n[ \t\r]*\n", passage)
            if paragraph is None:
                continue
            passage = passage[paragraph.end():]
        if title_phrase and title_phrase in _identity_comparison_phrase(passage):
            return True
    return False


def _identity_bibliography_headings(text: str, title_phrase: str, pattern: re.Pattern[str]):
    """Heading matches of *pattern* that are not entries of a contents outline."""
    for match in pattern.finditer(text):
        if (
            match.start() < DOCUMENT_IDENTITY_HEAD_CHARS
            and _is_contents_outline_entry(match)
            and _title_in_body_after_outline(match, title_phrase)
        ):
            continue
        yield match


def _identity_bibliography_heading_position(text: str, title_phrase: str) -> int:
    """Return a visible-text title offset for an identity bibliography boundary."""
    visible = _identity_visible_text(text)
    for match in _identity_bibliography_headings(visible, title_phrase, _BIBLIOGRAPHY_HEADING_RE):
        return len(_identity_comparison_phrase(visible[:match.start()]))
    return -1


def _tokens(s: str) -> set:
    return {w for w in _WORD.findall(_norm(s)) if w not in _STOP}


def _venue_aliases_from_ref(ref: dict) -> set[str]:
    raw = str(ref.get("raw_entry") or "")
    aliases: set[str] = set()
    for match in re.findall(r"\(([A-Za-z][A-Za-z0-9&./ -]{2,})\)", raw):
        alias = " ".join(match.split()).strip(" ,.;")
        if alias:
            aliases.add(_norm(alias))
    for match in re.finditer(r"\bIn\s+([^.;]+)", raw, flags=re.IGNORECASE):
        phrase = match.group(1)
        phrase = re.split(
            r",\s*(?:pages?|pp\.?|editors?|eds?\.?)\b",
            phrase,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        phrase = re.split(r",\s*\d{4}\b", phrase, maxsplit=1)[0]
        phrase = phrase.strip(" ,.;")
        if len(_tokens(phrase)) >= 2:
            aliases.add(_norm(phrase))
    return {alias for alias in aliases if alias}


def _phrase_words(s: str) -> list[str]:
    return re.findall(r"[a-zA-Zà-ÿ0-9]+", _norm(s))


def _phrase_text(s: str) -> str:
    return " ".join(_phrase_words(s))
