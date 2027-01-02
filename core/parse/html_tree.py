#!/usr/bin/env python3
# core/parse/html_tree.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Minimal HTML node tree and its text serialization (stdlib only).

Split out of :mod:`core.parse.html_text`: the tree builder (with the rules that
mark an element as skipped: page furniture, hidden, math) and the rendering of a
node back to canonical text.  Container selection and the structured
bibliography live in their own modules.
"""

from __future__ import annotations

from html.parser import HTMLParser
import re

try:
    from core.parse.parsing_common import NUMBER_RUN
except ImportError:  # pragma: no cover - standalone execution
    from parsing_common import NUMBER_RUN  # type: ignore


_VOID_ELEMENTS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}
# Same chrome vocabulary as core.resolve.user_sources._HTML: page furniture that is
# never article prose.  MathML is dropped for a different reason (see _ser): its
# rendering leaves spurious digits behind that look like citation markers.
_SKIP_TAGS = {"script", "style", "nav", "footer", "form", "aside", "header", "noscript"}
# A "with-sidebar" layout wraps article prose; only the sidebar itself is chrome.
# The words are matched inside generated slugs ("CybotCookiebotDialog"), except
# where an article's own section slug carries them: an "informed-consent"
# statement, a "cytochrome-p450" section.
_CHROME_RE = re.compile(
    r"(?:cookie|(?<!informed[-_ ])consent|paywall|login|toolbar|(?<!with[-_])sidebar"
    r"|(?<![a-z])chrome|banner)",
    re.I,
)
# Layout modifiers WordPress and friends put on <body> or a wrapper
# ("has-sidebar", "with-top-banner") say how the page is laid out, not that the
# element is furniture; html/body/main/article are the page and its article.
_LAYOUT_MODIFIER_RE = re.compile(r"(?:has|with)-", re.I)
_NEVER_FURNITURE_TAGS = {"html", "body", "main", "article"}


def named_as_furniture(tag: str, classes: str, element_id: str) -> str | None:
    """Which name marks the element as page furniture: ``"class"``, ``"id"`` or None."""
    if tag in _NEVER_FURNITURE_TAGS:
        return None
    own = " ".join(t for t in classes.split() if not _LAYOUT_MODIFIER_RE.match(t))
    if _CHROME_RE.search(own.lower()):
        return "class"
    return "id" if _CHROME_RE.search(element_id.lower()) else None


_HIDDEN_STYLE_RE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", re.I,
)


# KaTeX and MathJax 3 show a formula in an aria-hidden element and give screen
# readers its MathML twin, which is dropped here (see _SKIP_TAGS): the
# aria-hidden rendering is then the only text of the formula.
_MATH_RENDER_CLASS_RE = re.compile(r"\bkatex", re.I)


def _hidden(attrs: dict, tag: str = "") -> bool:
    """True for an element the page does not show: its text is not the page's."""
    aria_hidden = attrs.get("aria-hidden", "").casefold() == "true" and not (
        tag.startswith("mjx-") or _MATH_RENDER_CLASS_RE.search(attrs.get("class", ""))
    )
    return (
        "hidden" in attrs
        or aria_hidden
        or bool(_HIDDEN_STYLE_RE.search(attrs.get("style", "")))
    )

_BLOCK_TAGS = {"p", "div", "section", "article", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def _local(tag: str) -> str:
    """Strip an XML namespace prefix (``mml:math`` -> ``math``)."""
    return tag.rsplit(":", 1)[-1].lower()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")


def _first_heading(node: dict) -> dict | None:
    for child in node.get("children", []):
        if not isinstance(child, dict):
            continue
        if _local(child["tag"]) in _HEADING_TAGS:
            return child
        found = _first_heading(child)
        if found is not None:
            return found
    return None


def _concealed_kind(tag: str, hidden: bool) -> str | None:
    """Why a skipped element may still hold a reference list: the page hides
    it ("hidden": a closed accordion or tab) or it is a footer/aside."""
    if hidden:
        return "hidden"
    return "furniture" if tag in ("footer", "aside") else None


class _TreeBuilder(HTMLParser):
    """Builds a minimal node tree: {tag, attrs, children, skip}.

    Not a spec-compliant DOM (no implied tags, no void-element auto-closing rules
    beyond the fixed list) — just enough structure to find a container by
    id/class/tag and serialize it back to text.  Mismatched or missing close tags
    are tolerated: an end tag closes the nearest matching open ancestor, or is
    ignored if none is open, so a somewhat malformed real-world page still parses
    instead of raising.

    An element skipped because the page hides it, or because it is a
    ``<footer>``/``<aside>``, also records ``concealed`` (``"hidden"`` or
    ``"furniture"``): its text stays out of the prose, but a reference list it
    holds is still the document's (see :mod:`core.parse.html_biblio`).
    An element skipped only because its ID reads like furniture is decided at
    its end tag, when its own heading is known: a section whose id is the slug
    of its heading ("consent-to-participate") is article, not furniture.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root: dict = {"tag": "#root", "attrs": {}, "children": [], "skip": False}
        self._stack: list[dict] = [self.root]

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        attrs_d = {str(k).lower(): (str(v) if v is not None else "") for k, v in attrs}
        hidden = _hidden(attrs_d, tag)
        skip = tag in _SKIP_TAGS or _local(tag) == "math" or hidden
        node = {"tag": tag, "attrs": attrs_d, "children": [], "skip": skip}
        concealed = _concealed_kind(tag, hidden) if skip else None
        if concealed:
            node["concealed"] = concealed
        if not skip:
            named = named_as_furniture(tag, attrs_d.get("class", ""), attrs_d.get("id", ""))
            if named:
                node["skip"] = True
            if named == "id":
                node["id_furniture"] = True
        self._stack[-1]["children"].append(node)
        if tag not in _VOID_ELEMENTS:
            self._stack.append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i]["tag"] == tag:
                for node in self._stack[i:]:
                    self._settle(node)
                del self._stack[i:]
                return
        # unmatched close tag: ignore rather than corrupt the open stack

    def close(self):
        super().close()
        for node in self._stack[1:]:
            self._settle(node)

    @staticmethod
    def _settle(node: dict) -> None:
        if not node.pop("id_furniture", False):
            return
        heading = _first_heading(node)
        if heading is not None and _slug(_ser(heading)) == _slug(node["attrs"].get("id", "")):
            node["skip"] = False

    def handle_data(self, data):
        if data:
            self._stack[-1]["children"].append(data)


def _iter_nonskip(node: dict):
    """Yield every element descendant in document order, never descending into
    a chrome/script/style/math subtree (those are excluded, root and all)."""
    for child in node.get("children", []):
        if isinstance(child, dict) and not child.get("skip"):
            yield child
            yield from _iter_nonskip(child)


def _plain_text_len(node) -> int:
    """Cheap richness score: total non-whitespace text under *node*, chrome
    and math excluded.  Used only to RANK candidates; the winner is re-rendered
    properly by :func:`_ser`."""
    total = 0
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            total += len(item.strip())
            continue
        if item.get("skip") or _local(item["tag"]) == "math":
            continue
        stack.extend(item.get("children", []))
    return total


def _link_text_len(node) -> int:
    total = 0
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            continue
        if item.get("skip"):
            continue
        if _local(item["tag"]) == "a":
            total += _plain_text_len(item)
            continue
        stack.extend(item.get("children", []))
    return total


def _paragraph_alpha_chars(node) -> int:
    """Letters in every ``<p>`` under *node*, hidden or not (never script/style)."""
    if isinstance(node, str):
        return 0
    tag = _local(node["tag"])
    if tag in ("script", "style"):
        return 0
    if tag == "p":
        return sum(_alpha_chars(child) for child in node.get("children", []))
    return sum(_paragraph_alpha_chars(child) for child in node.get("children", []))


def _alpha_chars(node) -> int:
    if isinstance(node, str):
        return sum(1 for c in node if c.isalpha())
    if _local(node["tag"]) in ("script", "style"):
        return 0
    return sum(_alpha_chars(child) for child in node.get("children", []))


def hidden_paragraph_chars(root: dict) -> int:
    """Letters of paragraph text the page hides (a closed tab or panel).

    Measured only to tell "the article is there but hidden" from "no article":
    the text is not read."""
    total, pending = 0, [root]
    while pending:
        node = pending.pop()
        if node.get("concealed") == "hidden":
            total += _paragraph_alpha_chars(node)
            continue
        pending.extend(c for c in node.get("children", []) if isinstance(c, dict))
    return total


# ---------------------------------------------------------------------------
# Serialization: node tree -> canonical text
# ---------------------------------------------------------------------------

_REF_HREF_RE = re.compile(r"#(?:ref|bib|b|cr|cite|r|reference|core-collateral)[-_]?\d", re.I)
_NUMBER_RUN_FULL_RE = re.compile(NUMBER_RUN)


def _ser_children(children: list, in_sup: bool, preserve_markers: bool = True) -> str:
    return "".join(_ser(c, in_sup, preserve_markers) for c in children)


def _ser(node, in_sup: bool = False, preserve_markers: bool = True) -> str:
    """Render a node (or a text leaf) back to text.

    Two rules exist only to keep a citation marker alive across the HTML->text
    boundary: a ``<sup>`` is re-emitted literally (so
    ``core.parse.extractors.superscript.convert`` still finds it downstream), and a
    numeric link to a bibliography anchor is re-bracketed as ``[n]`` (so the numeric
    scheme still finds it).  Neither applies to a link already INSIDE a ``<sup>``:
    ``<sup><a href="#B3">3</a></sup>`` must come out as ``<sup>3</sup>``, not
    ``<sup>[3]</sup>`` — the bracket is not a digit, and the sup regex feeding
    ``superscript.convert`` would then simply not match it.

    When *preserve_markers* is False (source mode: the text is a fetched source's
    body, read by the verifier and string-matched by the passage guard, not a
    manuscript to be re-parsed for citation markers) both rules are suppressed: a
    ``<sup>`` renders as its inner text with no tags, and a bibliography anchor
    renders as its visible text with no ``[n]`` rebracketing.
    """
    if isinstance(node, str):
        return node
    tag = _local(node["tag"])
    if node.get("skip") or tag == "math":
        return ""
    if tag == "br":
        return "\n"
    if tag == "sup":
        inner = _ser_children(node.get("children", []), True, preserve_markers)
        if not preserve_markers:
            return inner
        stripped = re.sub(r"\s+", " ", inner).strip()
        if stripped and len(stripped) <= 40 and "\n" not in inner:
            return f"<sup>{stripped}</sup>"
        return inner
    if tag == "a":
        text = _ser_children(node.get("children", []), in_sup, preserve_markers).strip()
        if in_sup:
            return text
        href = node.get("attrs", {}).get("href", "")
        if preserve_markers and text and _REF_HREF_RE.search(href) and _NUMBER_RUN_FULL_RE.fullmatch(text):
            return f"[{text}]"
        return text
    body = _ser_children(node.get("children", []), in_sup, preserve_markers)
    if tag in ("td", "th"):
        return body + " "
    if tag in _BLOCK_TAGS:
        prefix = "\n" if tag in _HEADING_TAGS else ""
        return prefix + body + "\n"
    return body


def _clean_text(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\u00ad", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
