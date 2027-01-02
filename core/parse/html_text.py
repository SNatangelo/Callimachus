#!/usr/bin/env python3
# core/parse/html_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Canonical HTML -> text conversion for the citation parser (Phase 1).

A publisher HTML page (an article's own full-text page, or a landing page) is not
prose: it is chrome (nav/header/footer/cookie banners), metadata, and — somewhere
inside it — the article.  Turning that into text a citation parser can read means
finding the article, dropping the chrome, and NOT throwing away the two things a
citation marker can be made of in HTML: a raised ``<sup>`` and a link to a
bibliography entry (``<a href="#ref-3">3</a>``).  Both survive here verbatim (the
``<sup>`` tag literally, the numeric link as ``[3]``) so the existing extractors
(:mod:`core.parse.extractors.superscript`, the numeric scheme) find them exactly
as they would in a hand-written Markdown or DOCX manuscript.

Stdlib-only, like the rest of ``core/``: no HTML/DOM library and no JavaScript, so
a JS-only single-page app is reported as the explicit ``empty_body`` outcome.

Importable as ``core.parse.html_text`` and standalone (``try/except ImportError``
fallbacks, as across ``core/parse/extractors``).
"""

from __future__ import annotations

import codecs
from copy import deepcopy
import html as html_mod
import json
from pathlib import Path
import re

try:
    from core.fetch.extraction import fetch_html
except ImportError:  # pragma: no cover - standalone execution
    import fetch_html  # type: ignore

try:
    from core.parse import boilerplate
except ImportError:  # pragma: no cover - standalone execution
    import boilerplate  # type: ignore

try:
    from core.parse.html_biblio import (
        _bibliography_block, _collect_ref_items, _is_ref_container,
        collect_concealed_ref_items, lists_restart_numbering,
    )
except ImportError:  # pragma: no cover - standalone execution
    from html_biblio import (  # type: ignore
        _bibliography_block, _collect_ref_items, _is_ref_container,
        collect_concealed_ref_items, lists_restart_numbering,
    )

try:
    from core.parse.html_tree import (
        _CHROME_RE, _TreeBuilder, _clean_text, _hidden, _iter_nonskip, _link_text_len,
        _local, _plain_text_len, _ser, hidden_paragraph_chars,
    )
except ImportError:  # pragma: no cover - standalone execution
    from html_tree import (  # type: ignore
        _CHROME_RE, _TreeBuilder, _clean_text, _hidden, _iter_nonskip, _link_text_len,
        _local, _plain_text_len, _ser, hidden_paragraph_chars,
    )


# ---------------------------------------------------------------------------
# Publisher-family selector config
# ---------------------------------------------------------------------------

_HERE = Path(__file__).resolve().parent
_SELECTORS_PATH = _HERE / "config" / "html_selectors.json"

# Mirrors config/html_selectors.json; used when the file is missing or invalid so
# the converter never crashes, and by anyone importing this module without the repo
# layout around it.  Order matters: publisher families are tried most-specific
# first, "generic" last (see _select_container).
DEFAULT_SELECTOR_FAMILIES: list[dict] = [
    {"family": "springer_nature", "selectors": ["c-article-body", "main-content"]},
    {"family": "elsevier", "selectors": ["#body", ".Body"]},
    {"family": "wiley", "selectors": ["article__body"]},
    {"family": "mdpi", "selectors": ["html-body", "articlebody"]},
    {"family": "plos", "selectors": ["#artText"]},
    {"family": "oup_silverchair", "selectors": [".article-body", ".widget-ArticleFulltext"]},
    {"family": "taylor_francis", "selectors": [".hlFld-Fulltext"]},
    {"family": "arxiv_ar5iv", "selectors": ["ltx_document", "ltx_page_content"]},
    {"family": "wikipedia", "selectors": ["mw-content-text"]},
    {"family": "generic", "selectors": ["#content"]},
]

_SELECTORS_CACHE: list[dict] | None = None


def _parse_family_entry(entry: object) -> dict | None:
    if not isinstance(entry, dict):
        return None
    family = entry.get("family")
    selectors = entry.get("selectors")
    if not isinstance(family, str) or not isinstance(selectors, list):
        return None
    clean = [s for s in selectors if isinstance(s, str) and s.strip()]
    return {"family": family, "selectors": clean} if clean else None


def load_selector_families(path: str | Path | None = None) -> list[dict]:
    """Load publisher-family selectors, falling back to defaults defensively.

    A missing file, invalid JSON, or a malformed entry never raises: the converter
    keeps working with :data:`DEFAULT_SELECTOR_FAMILIES` (or whatever prior valid
    entries were parsed) rather than failing the whole conversion over a config typo.
    """
    global _SELECTORS_CACHE
    target = Path(path) if path is not None else _SELECTORS_PATH
    if path is None and _SELECTORS_CACHE is not None:
        return deepcopy(_SELECTORS_CACHE)
    families = deepcopy(DEFAULT_SELECTOR_FAMILIES)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    if isinstance(raw, list):
        parsed = [f for f in (_parse_family_entry(e) for e in raw) if f]
        if parsed:
            families = parsed
    if path is None:
        _SELECTORS_CACHE = deepcopy(families)
    return families


def reset_for_tests() -> None:
    global _SELECTORS_CACHE
    _SELECTORS_CACHE = None


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------

_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
    (codecs.BOM_UTF8, "utf-8-sig"),
)
_CHARSET_RE = re.compile(rb'charset\s*=\s*["\']?\s*([a-zA-Z0-9_\-]+)', re.I)


def _decode(raw: bytes | str) -> str:
    if isinstance(raw, str):
        return raw
    for bom, enc in _BOMS:
        if raw.startswith(bom):
            try:
                return raw.decode(enc, errors="replace")
            except (LookupError, UnicodeError):
                break
    match = _CHARSET_RE.search(raw[:4096])
    if match:
        try:
            return raw.decode(match.group(1).decode("ascii", "ignore"), errors="replace")
        except (LookupError, UnicodeError):
            pass
    return raw.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Challenge / paywall / login gate
# ---------------------------------------------------------------------------

# Mirrors core.resolve.user_sources._challenge_marker: strong access-gate language
# that fetch_html's marker tuples do not carry verbatim (they lean on a title check
# instead). The scan includes page furniture and text hidden by styles, so
# an isolated sign-in prompt needs to be weighed against the article body.
_LOGIN_CHALLENGE_RE = re.compile(
    r"\b(?:access\s+denied|please\s+(?:log\s*in|sign\s+in)|"
    r"(?:log|sign)\s+in\s+to\s+(?:continue|access)|captcha|"
    r"verify\s+you\s+are\s+human|enable\s+javascript|checking\s+your\s+browser|"
    r"security\s+check|unusual\s+traffic|cloudflare)\b",
    re.I,
)


def _visible_raw_text(decoded: str, *, ignore_noscript: bool = False) -> str:
    payload = "script|style|noscript" if ignore_noscript else "script|style"
    without_payload = re.sub(
        rf"(?is)<\s*(?:{payload})[^>]*>.*?<\s*/\s*(?:{payload})\s*>", " ", decoded)
    return re.sub(r"(?s)<[^>]*>", " ", without_payload)


def _login_challenge_phrases(decoded: str, *, ignore_noscript: bool = False) -> set[str]:
    """Access-gate phrases in the page's raw text.  A manuscript ignores
    ``<noscript>`` ("Please enable JavaScript"): it is never the article."""
    visible = re.sub(
        r"\s+", " ",
        html_mod.unescape(_visible_raw_text(decoded, ignore_noscript=ignore_noscript)),
    ).strip()
    return {phrase.casefold() for phrase in _LOGIN_CHALLENGE_RE.findall(visible)}


# ---------------------------------------------------------------------------
# JSON-LD metadata
# ---------------------------------------------------------------------------

_JSONLD_SCRIPT_RE = re.compile(
    r"(?is)<script\b[^>]*type\s*=\s*[\"']application/ld\+json(?:\s*;[^\"']*)?[\"'][^>]*>(.*?)</script>")


def _jsonld_meta(decoded: str) -> dict:
    values: dict = {}
    for script in _JSONLD_SCRIPT_RE.findall(decoded):
        try:
            payload = json.loads(html_mod.unescape(script.strip()))
        except (TypeError, ValueError):
            continue
        items = payload if isinstance(payload, list) else [payload]
        stack = [item for item in items if isinstance(item, dict)]
        while stack:
            obj = stack.pop(0)
            for key in ("abstract", "name", "headline", "datePublished", "author", "identifier"):
                if key in obj and key not in values:
                    values[key] = obj[key]
            for value in obj.values():
                if isinstance(value, dict):
                    stack.append(value)
                elif isinstance(value, list):
                    stack.extend(v for v in value if isinstance(v, dict))
    return values



# ---------------------------------------------------------------------------
# Container selection: fallback chain, richest wins at each level
# ---------------------------------------------------------------------------

def _parse_selector(sel: str) -> tuple[str, str]:
    sel = sel.strip()
    if sel.startswith("#"):
        return "id", sel[1:].strip().lower()
    if sel.startswith("."):
        return "class", sel[1:].strip().lower()
    return "auto", sel.lower()


def _selector_matches(node: dict, kind: str, token: str) -> bool:
    if not token:
        return False
    attrs = node.get("attrs", {})
    id_ = attrs.get("id", "").lower()
    classes = attrs.get("class", "").lower().split()
    if kind == "id":
        return id_ == token
    if kind == "class":
        return token in classes
    # A publisher family is a SPECIFIC id/class signal, never a bare tag name.
    # Matching a generic tag ("article") here let a family short-circuit the
    # whole level on any page built from <article> teaser cards, hiding the real
    # <main> content behind a 30-char card. Selecting a bare <main>/<article> is
    # the job of the main_or_article fallback level, which ranks them globally.
    # Match the configured token as a whole ID or class; substring matches can
    # mistake unrelated hyphenated names (such as Drupal's ``field-body``) for
    # publisher-specific containers.
    return id_ == token or token in classes


def _select_by_family(root: dict, families: list[dict]) -> tuple[str | None, dict | None]:
    """Level (a): try each publisher family in order; within a family, richest wins.

    The first family with ANY match wins the whole level — a later, more generic
    family (e.g. "generic" / "#content") never overrides an earlier, more specific
    publisher match just because it happens to enclose more text.
    """
    for family in families:
        name = str(family.get("family") or "family")
        parsed = [(k, t) for k, t in (_parse_selector(s) for s in family.get("selectors") or []) if t]
        if not parsed:
            continue
        best_node, best_len = None, 0
        for node in _iter_nonskip(root):
            if any(_selector_matches(node, kind, token) for kind, token in parsed):
                length = _plain_text_len(node)
                if length > best_len:
                    best_node, best_len = node, length
        if best_node is not None:
            return name, best_node
    return None, None


def _select_main_or_article(root: dict) -> dict | None:
    """Level (b): the richest <main>/<article>, preferring <main> on a tie
    (ports the same richest-wins idea as fetch_html.extract_page_text)."""
    best, best_key = None, (-1, -1)
    for node in _iter_nonskip(root):
        tag = _local(node["tag"])
        if tag not in ("main", "article"):
            continue
        key = (_plain_text_len(node), 1 if tag == "main" else 0)
        if key > best_key:
            best, best_key = node, key
    return best


def _select_text_density(root: dict) -> dict | None:
    """Level (c): the div/section with the most text and a low link density —
    a crude but stdlib-only stand-in for a readability algorithm."""
    best, best_key = None, (-1.0, -1.0)
    for node in _iter_nonskip(root):
        if _local(node["tag"]) not in ("div", "section"):
            continue
        length = _plain_text_len(node)
        if length < 200:
            continue
        density = _link_text_len(node) / length
        if density > 0.5:
            continue
        key = (float(length), -density)
        if key > best_key:
            best, best_key = node, key
    return best


def _select_body(root: dict) -> dict:
    """Level (d): the whole <body>, or the document root if there is none."""
    for node in _iter_nonskip(root):
        if _local(node["tag"]) == "body":
            return node
    return root


def _holds_all_prose(root: dict, node: dict) -> bool:
    """True when no paragraph of the page lies outside *node*.

    Reference-list containers are not prose: they are emitted on their own."""
    inside = {id(n) for n in _iter_nonskip(node)}
    pending = [root]
    while pending:
        current = pending.pop()
        for child in current.get("children", []):
            if not isinstance(child, dict) or child.get("skip") or id(child) in inside:
                continue
            if _is_ref_container(child):
                continue
            if _local(child["tag"]) == "p" and _plain_text_len(child) >= 40:
                return False
            pending.append(child)
    return True


def _select_container(
    root: dict, families: list[dict], *, whole_article: bool = False,
) -> tuple[str, dict]:
    name, node = _select_by_family(root, families)
    if node is not None:
        return f"family:{name}", node
    node = _select_main_or_article(root)
    if node is not None:
        return "main_or_article", node
    node = _select_text_density(root)
    # A manuscript without <main>/<article> is often a run of sibling
    # <section>s: the densest one is only part of the paper, and the claims of
    # the others were silently lost.  The densest block stands for the page only
    # when it holds every paragraph; otherwise the whole body is read.
    if node is not None and (not whole_article or _holds_all_prose(root, node)):
        return "text_density", node
    return "body_boilerplate_trim", _select_body(root)


# Letters of hidden paragraph text that make an empty visible body "hidden", not "empty".
_HIDDEN_BODY_MIN_ALPHA = 500


def _shows_article_text(root: dict) -> bool:
    """True when the container the page would be read from already carries the
    article: enough visible text, not a challenge or login stub.  Measured before
    the reference list is detached, so it only has to rule a stub out."""
    _label, node = _select_container(root, load_selector_families(), whole_article=True)
    return fetch_html.html_fulltext_ok(_clean_text(_ser(node, False, False)))


def _article_beside_sign_in(root: dict) -> dict | None:
    """Find explicit article prose when a page-wide form also holds sign-in UI."""
    candidates = []
    pending = [root]
    while pending:
        node = pending.pop()
        attrs = node["attrs"]
        css_class = attrs.get("class", "").casefold()
        tag = _local(node["tag"])
        if node["skip"] and (tag != "form" or _CHROME_RE.search(
            css_class + " " + attrs.get("id", ""),
        )):
            continue
        if _hidden(attrs):
            node["skip"] = True
            continue
        pending.extend(child for child in node["children"] if isinstance(child, dict))
        if (
            tag == "article"
            or attrs.get("itemprop", "").casefold() == "articlebody"
            or {"article-body", "article__body"}.intersection(css_class.split())
        ):
            candidates.append(node)

    best, best_size = None, 0
    for node in candidates:
        text = _clean_text(_ser(node, False, False))
        if (
            len(text) > best_size
            and fetch_html.html_fulltext_ok(text)
            and not _LOGIN_CHALLENGE_RE.search(text)
            and sum(
                _plain_text_len(child) >= 120
                for child in _iter_nonskip(node) if child["tag"] == "p"
            ) >= 2
        ):
            best, best_size = node, len(text)
    return best



# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def to_canonical_text(
    raw: bytes | str, *, base_url: str | None = None, preserve_markers: bool = True
) -> dict:
    """Convert a publisher HTML page to canonical text for the citation parser.

    Returns ``{"text", "meta", "outcome", "container"}``.  ``outcome`` is one of
    ``"ok"``, ``"challenge_or_login_page"``, ``"empty_body"``, ``"abstract_only"`` —
    always explicit, never a silently empty parse — and, for a manuscript only,
    ``"hidden_body"`` (the article text is inside an element the page hides) and
    ``"two_reference_lists"`` (two reference lists whose numbers restart).  ``container`` records which
    level of the fallback chain produced the text (``"family:<name>"``,
    ``"main_or_article"``, ``"text_density"``, or ``"body_boilerplate_trim"``), or
    ``None`` when the page was rejected at the entry gate.

    *base_url* is accepted for callers that already have it (e.g. to resolve a
    ``citation_pdf_url``); this module does not need it to preserve citation
    markers, since it only ever inspects anchors' fragment identifiers.

    *preserve_markers* (default ``True``) controls whether citation markers survive
    the HTML->text boundary.  A MANUSCRIPT (the default) needs them preserved so the
    downstream citation extractors can still find them: a ``<sup>`` is re-emitted
    literally and a numeric bibliography anchor is rebracketed as ``[n]``, and a
    structured ``References`` block is appended.  A fetched SOURCE's body is read by
    the verifier and string-matched by the passage guard, so ``preserve_markers=False``
    renders ``<sup>`` as plain inner text, a bibliography anchor as its plain visible
    text (no ``[n]``), and does NOT append the ``References`` block — though a
    marked-up reference list is still detached from the inline flow so it is not
    rendered twice.
    """
    del base_url
    decoded = _decode(raw)

    meta = fetch_html.meta_map(decoded)
    jsonld = _jsonld_meta(decoded)
    if jsonld:
        meta = dict(meta)
        meta["jsonld"] = jsonld

    login_phrases = _login_challenge_phrases(decoded, ignore_noscript=preserve_markers)
    walled = fetch_html.is_challenge_html(decoded) or bool(
        login_phrases and (login_phrases != {"sign in to access"} or not meta.get("citation_title")))
    if walled and not preserve_markers:
        return {"text": "", "meta": meta, "outcome": "challenge_or_login_page", "container": None}

    builder = _TreeBuilder()
    try:
        builder.feed(decoded)
        builder.close()
    except Exception:
        pass  # HTMLParser is lenient; keep whatever was built from a truncated page

    if preserve_markers and (walled or login_phrases) and _shows_article_text(builder.root):
        # The word "CAPTCHA" or a sign-in prompt inside a page that carries its
        # article is the article's own prose or page furniture, not a wall.
        walled, login_phrases = False, set()
    if walled:
        return {"text": "", "meta": meta, "outcome": "challenge_or_login_page", "container": None}

    reference_root = builder.root
    if login_phrases:
        # A generic PDF sign-in prompt can sit alongside a fully rendered article.
        article = _article_beside_sign_in(builder.root)
        if article is None:
            return {"text": "", "meta": meta, "outcome": "challenge_or_login_page", "container": None}
        container_label, container_node = "main_or_article", article
        reference_root = article
    else:
        container_label, container_node = _select_container(
            builder.root, load_selector_families(), whole_article=preserve_markers)
    # Detach a marked-up reference list from the inline flow BEFORE serializing,
    # so it is emitted exactly once (as the structured block below) rather than
    # also being rendered here as prose the citation parser would misread.
    ref_items = _collect_ref_items(reference_root, by_heading=preserve_markers)
    if preserve_markers and not ref_items:
        # A references accordion the page keeps closed, or a bibliography set in
        # a footer: the list is still the document's; its prose is not read.
        ref_items = collect_concealed_ref_items(reference_root)
    text = _ser(container_node, False, preserve_markers) if container_node is not None else ""
    if container_label == "body_boilerplate_trim":
        watermark_lines = boilerplate.boilerplate_lines(text)
        if watermark_lines:
            text = boilerplate.strip_boilerplate(text, watermark_lines)
    text = _clean_text(text)

    alpha_len = sum(1 for c in text if c.isalpha())
    has_abstract_signal = bool(
        meta.get("citation_abstract") or meta.get("dc.description.abstract")
        or meta.get("dcterms.abstract") or jsonld.get("abstract")
    )
    if alpha_len < 200:
        # A body the page hides (a closed tab) is not a body the page lacks.
        hidden_body = preserve_markers and hidden_paragraph_chars(builder.root) >= _HIDDEN_BODY_MIN_ALPHA
        outcome = "hidden_body" if hidden_body else "empty_body"
    elif not fetch_html.html_fulltext_ok(text) and (
        has_abstract_signal or re.search(r"(?im)^\s*abstract\s*[:\-]?\s*$", text)
    ):
        outcome = "abstract_only"
    else:
        outcome = "ok"
    if preserve_markers and lists_restart_numbering(ref_items):
        outcome = "two_reference_lists"

    biblio = _bibliography_block(ref_items) if preserve_markers else None
    if biblio:
        text = (text.rstrip() + "\n\n" + biblio).strip()

    return {"text": text, "meta": meta, "outcome": outcome, "container": container_label}
