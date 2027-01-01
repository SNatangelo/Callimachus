#!/usr/bin/env python3
# core/parse/html_biblio.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Structured bibliography of an HTML page: find the marked-up reference list
in the node tree and number its entries.

Split out of :mod:`core.parse.html_text`.
"""

from __future__ import annotations

import re

try:
    from core.parse import parser_text
except ImportError:  # pragma: no cover - standalone execution
    import parser_text  # type: ignore

try:
    from core.parse.html_tree import (
        _HEADING_TAGS, _first_heading, _local, _plain_text_len, _ser,
    )
except ImportError:  # pragma: no cover - standalone execution
    from html_tree import (  # type: ignore
        _HEADING_TAGS, _first_heading, _local, _plain_text_len, _ser,
    )


_REF_CONTAINER_TOKEN_RE = re.compile(r"(?:^|[\s_-])(?:ref-list|references|reference-list)(?:$|[\s_-])", re.I)
_REF_ITEM_ID_RE = re.compile(r"^(?:b|cr)\d", re.I)
_REF_ITEM_CLASS_RE = re.compile(r"c-article-references__item", re.I)
_LEADING_NUMBER_RE = re.compile(r"^(?:\[\d{1,4}\]|\d{1,4}[.)])\s*")


def _is_ref_container(node: dict) -> bool:
    if _local(node["tag"]) not in ("ol", "ul", "div", "section"):
        return False
    attrs = node.get("attrs", {})
    id_ = attrs.get("id", "").lower()
    cls = attrs.get("class", "").lower()
    if id_ == "references":
        return True
    return bool(_REF_CONTAINER_TOKEN_RE.search(f" {cls} ") or _REF_CONTAINER_TOKEN_RE.search(f" {id_} "))


def _ol_ordinals(node: dict) -> dict[int, int]:
    """The number a browser prints before each direct ``<li>`` of an ``<ol>``:
    ``start``, ``reversed`` and a ``<li value>`` all move it."""
    items = [c for c in node.get("children", [])
             if isinstance(c, dict) and _local(c["tag"]) == "li"]
    attrs = node.get("attrs", {})
    step = -1 if "reversed" in attrs else 1
    start = attrs.get("start", "").strip()
    counter = int(start) if start.lstrip("-").isdigit() else (
        len(items) if step < 0 else 1)
    ordinals = {}
    for item in items:
        value = item.get("attrs", {}).get("value", "").strip()
        if value.lstrip("-").isdigit():
            counter = int(value)
        ordinals[id(item)] = counter
        counter += step
    return ordinals


_CSL_MARGIN_LABEL_RE = re.compile(r"[\[(]?(\d{1,4})[.)\]]?")


def _csl_labelled(node: dict) -> str | None:
    """A pandoc ``div.csl-entry`` with its number, often bare ("1 "), in a
    ``csl-left-margin`` cell, labelled ``[n]``; ``None`` without a number."""
    children = [c for c in node.get("children", []) if isinstance(c, dict)]
    margin = next((c for c in children
                   if "csl-left-margin" in c.get("attrs", {}).get("class", "").split()), None)
    label = margin and _CSL_MARGIN_LABEL_RE.fullmatch(" ".join(_ser(margin).split()))
    if not label:
        return None
    rest = " ".join(_ser(c) for c in node.get("children", []) if c is not margin)
    return f"[{label.group(1)}] {rest}"


# One entry of a reference list: the printed ``<ol>`` number (``None`` outside an
# ``<ol>``), the text, and the index of the list it came from.
RefItem = tuple[int | None, str, int]


def _collect_ref_items(
    root: dict, *, by_heading: bool = False, include_skipped: bool = False,
) -> list[RefItem]:
    """Find a marked-up reference list (``ol.references``, ``.ref-list``,
    ``li[id^=B]``/``li[id^=CR]``, ``.c-article-references__item``, ``#references
    li``, pandoc's ``div.csl-entry``) and return each entry's printed ``<ol>``
    number (``None`` outside an ``<ol>``), text and list index, in document order.

    With *by_heading*, the first plain ``<ol>``/``<ul>`` under a bibliography
    heading is a reference list too: most hand-written pages carry no class.
    Rendered inline, its items lost their numbers and the author-year splitter
    cut them where it liked, so an entry could carry the next one's authors.

    Each collected item is marked ``skip`` so it is rendered once, in the
    ``References`` block :func:`to_canonical_text` appends: left in the body,
    its volume/issue numbers (``2018;12(3)``) read as citation markers.

    With *include_skipped* the walk also enters descendants the tree builder
    skipped: *root* is a concealed subtree already chosen as a reference list.
    """
    items: list[RefItem] = []
    seen: set[int] = set()
    ordinals: dict[int, int] = {}
    heading_re = parser_text.bibliography_heading_re()
    under_biblio_heading = False
    list_index = 0

    def walk(node: dict, in_container: bool) -> None:
        nonlocal under_biblio_heading, list_index
        tag = _local(node["tag"])
        if tag in _HEADING_TAGS:
            under_biblio_heading = bool(
                heading_re.match(" ".join(_ser(node).split())))
        elif tag == "p" and under_biblio_heading and _plain_text_len(node) >= 40:
            under_biblio_heading = False   # the references are paragraphs
        if tag == "ol":
            ordinals.update(_ol_ordinals(node))
        # Only the first list under the heading: a later link list is not it.
        heading_list = by_heading and under_biblio_heading and tag in ("ol", "ul")
        if heading_list:
            under_biblio_heading = False
        nested = in_container or _is_ref_container(node) or heading_list
        if nested and not in_container:
            list_index += 1
        attrs = node.get("attrs", {})
        csl_entry = nested and tag == "div" and "csl-entry" in attrs.get("class", "").lower().split()
        if (tag == "li" or csl_entry) and id(node) not in seen:
            if nested or _REF_ITEM_ID_RE.match(attrs.get("id", "")) or _REF_ITEM_CLASS_RE.search(attrs.get("class", "")):
                text = re.sub(r"\s+", " ", _csl_labelled(node) or _ser(node)).strip()
                if text:
                    seen.add(id(node))
                    items.append((ordinals.get(id(node)), text, list_index))
                    node["skip"] = True
                    return
        for child in node.get("children", []):
            if isinstance(child, dict) and (include_skipped or not child.get("skip")):
                walk(child, nested)

    walk(root, False)
    return items


def _bibliography_block(items: list[RefItem]) -> str | None:
    """Number the collected entries.  A label typed in every entry ("[2]
    Siegel", "5. Herbst") is the one the body cites and wins when no two
    collide; then the printed ``<ol>`` numbers (``start``, ``value`` and
    ``reversed`` lists); otherwise the entries are numbered by position."""
    if not items:
        return None
    typed = [_LEADING_NUMBER_RE.match(text) for _, text, _ in items]
    typed = [int(re.sub(r"\D", "", m.group(0))) if m else None for m in typed]
    printed = [number for number, _, _ in items]
    if None not in typed and len(set(typed)) == len(typed):
        printed = typed
    if None not in printed and len(set(printed)) == len(printed):
        numbered = sorted(zip(printed, (text for _, text, _ in items)))
    else:
        numbered = list(enumerate((text for _, text, _ in items), start=1))
    lines = ["References"]
    for number, raw_item in numbered:
        cleaned = _LEADING_NUMBER_RE.sub("", raw_item).strip()
        if cleaned:
            lines.append(f"{number}. {cleaned}")
    return "\n".join(lines) if len(lines) > 1 else None


def _list_numbers(entries: list[RefItem]) -> list[int] | None:
    """The numbers one list carries: typed in every entry, else printed by its
    ``<ol>``; ``None`` when it is not numbered throughout."""
    typed = [_LEADING_NUMBER_RE.match(text) for _, text, _ in entries]
    if None not in typed:
        return [int(re.sub(r"\D", "", m.group(0))) for m in typed]
    printed = [number for number, _, _ in entries]
    return None if None in printed else printed


def lists_restart_numbering(items: list[RefItem]) -> bool:
    """True when two reference lists of the page both number their entries and
    the later one opens at or below the earlier one's last number (a main and an
    appendix list, each from 1): which list a "[1]" in the text means cannot be
    known, so the entries must not be merged and renumbered by position."""
    by_list: dict[int, list[RefItem]] = {}
    for item in items:
        by_list.setdefault(item[2], []).append(item)
    numbered = [n for n in (_list_numbers(group) for group in by_list.values()) if n]
    return any(max(first) >= min(second) for first, second in zip(numbered, numbered[1:]))


def _is_bibliography_headed(node: dict, heading_re: re.Pattern) -> bool:
    heading = _first_heading(node)
    return heading is not None and bool(heading_re.match(" ".join(_ser(heading).split())))


def collect_concealed_ref_items(root: dict) -> list[RefItem]:
    """The reference list of a hidden panel or a ``<footer>``/``<aside>``.

    The tree builder keeps what the page hides, and its footers and asides, out of
    the prose; a hidden references accordion or a bibliography set in a footer
    still is the document's list.  Only a concealed element that is itself a
    reference container, or whose first heading is a bibliography heading, is
    read: a hidden translation or popup has neither.  Its prose stays unread.
    """
    heading_re = parser_text.bibliography_heading_re()
    items: list[RefItem] = []
    pending = [root]
    while pending:
        node = pending.pop()
        if node.get("concealed") and (
            _is_ref_container(node) or _is_bibliography_headed(node, heading_re)
        ):
            found = _collect_ref_items(node, by_heading=True, include_skipped=True)
            items.extend((n, text, group + len(items)) for n, text, group in found)
            continue
        # document order: the stack pops last-pushed first
        pending.extend(
            c for c in reversed(node.get("children", [])) if isinstance(c, dict))
    return items
