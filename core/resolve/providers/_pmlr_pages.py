#!/usr/bin/env python3
# core/resolve/providers/_pmlr_pages.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reading of the official PMLR catalogue and volume index pages."""

from __future__ import annotations

from dataclasses import dataclass, field
import html
from html.parser import HTMLParser
import re
import urllib.parse

CATALOG_URL = "https://proceedings.mlr.press/"


def _catalog_volumes(body: str) -> list[dict]:
    out, seen = [], set()
    # Venue/year text is commonly outside the anchor, in the surrounding <li>.
    pattern = re.compile(
        r'<li\b[^>]*>(?P<block>.*?<a\b[^>]*href=["\'](?P<href>[^"\']*(?:/v|v)(?P<volume>\d+)/?)["\'][^>]*>.*?</a>.*?)</li>',
        re.I | re.S,
    )
    for match in pattern.finditer(body or ""):
        href, volume = match.group("href"), match.group("volume")
        label = re.sub(r"<[^>]+>", " ", match.group("block"))
        key = int(volume)
        if key in seen:
            continue
        seen.add(key)
        out.append({"volume": key, "label": html.unescape(re.sub(r"<[^>]+>", " ", label)), "url": urllib.parse.urljoin(CATALOG_URL, href)})
    return out


@dataclass
class _LegacyIndexPaper:
    urls: set[str] = field(default_factory=set)
    titles: list[list[str]] = field(default_factory=list)
    bylines: list[list[str]] = field(default_factory=list)


class _LegacyPdfIndexParser(HTMLParser):
    """Collect text and unambiguous links from the same actual PMLR paper entry."""

    _CONTAINERS = {"div", "article", "li"}
    _TITLE_TAGS = {"p", "h1", "h2", "h3", "h4", "h5", "h6"}
    _BYLINE_TAGS = {"p", "span"}
    _INERT = {"script", "style", "template", "noscript", "textarea", "title",
              "xmp", "iframe", "noembed", "noframes"}

    def __init__(self) -> None:
        super().__init__()
        self._stack: list[tuple[str, _LegacyIndexPaper | None, list[str] | None]] = []
        self.papers_by_href: dict[str, list[_LegacyIndexPaper]] = {}

    def _inactive(self) -> bool:
        return any(tag in self._INERT for tag, _, _ in self._stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._INERT:
            self._stack.append((tag, None, None))
            return
        if self._inactive():
            return
        class_values = [value for name, value in attrs if name == "class"]
        classes = (class_values[0] or "").split() if len(class_values) == 1 else ()
        if tag in self._CONTAINERS:
            self._stack.append((tag, _LegacyIndexPaper() if "paper" in classes else None, None))
            return
        paper = next((paper for _, paper, _ in reversed(self._stack) if paper is not None), None)
        if paper is None:
            return
        if tag == "a":
            hrefs = [value for name, value in attrs if name == "href"]
            if len(hrefs) == 1 and hrefs[0]:
                paper.urls.add(hrefs[0])
        elif tag in self._TITLE_TAGS or tag in self._BYLINE_TAGS:
            text = None
            if tag in self._TITLE_TAGS and "title" in classes:
                text = []
                paper.titles.append(text)
            elif tag in self._BYLINE_TAGS and "authors" in classes:
                text = []
                paper.bylines.append(text)
            self._stack.append((tag, None, text))

    def handle_data(self, data: str) -> None:
        if self._inactive():
            return
        for _, paper, text in reversed(self._stack):
            if text is not None:
                text.append(data)
                break
            if paper is not None:
                break

    def handle_endtag(self, tag: str) -> None:
        if self._inactive() and tag not in self._INERT:
            return
        for index in range(len(self._stack) - 1, -1, -1):
            opened, paper, _ = self._stack[index]
            if opened == tag:
                del self._stack[index:]
                if paper is not None:
                    for url in paper.urls:
                        self.papers_by_href.setdefault(url, []).append(paper)
                break


def _paper_entries(
    body: str, base_url: str, year: int | None, *, qualify_legacy_pdf: bool = False,
) -> list[dict]:
    out, seen = [], set()
    legacy_index = None
    blocks = re.findall(r'<(?:div|li|article)\b[^>]*(?:paper|container)[^>]*>(.*?)</(?:div|li|article)>', body or "", re.I | re.S)
    if not blocks:
        blocks = re.findall(r'(<p\b[^>]*class=["\'][^"\']*title[^"\']*["\'][^>]*>.*?</p>.*?(?:<p\b[^>]*class=["\'][^"\']*authors[^"\']*["\'][^>]*>.*?</p>)?)', body or "", re.I | re.S)
    for block in blocks:
        title_match = re.search(
            r'<(?:p|h\d)\b[^>]*class=["\'][^"\']*title[^"\']*["\'][^>]*>(.*?)</(?:p|h\d)>',
            block, re.I | re.S,
        )
        if not title_match:
            continue
        title = html.unescape(re.sub(r"<[^>]+>", " ", title_match.group(1))).strip()
        authors_match = re.search(r'<(?:p|span)\b[^>]*class=["\'][^"\']*authors[^"\']*["\'][^>]*>(.*?)</(?:p|span)>', block, re.I | re.S)
        authors = html.unescape(re.sub(r"<[^>]+>", " ", authors_match.group(1) if authors_match else "")).strip()
        hrefs = [html.unescape(value) for value in re.findall(r'<a\b[^>]*href=["\']([^"\']+)["\']', block, re.I)]
        landing_href = next((value for value in hrefs if re.search(r"\.html?(?:$|[?#])", value, re.I)), None)
        if not landing_href:
            continue
        landing = urllib.parse.urljoin(base_url, landing_href)
        pdf_href = next((value for value in hrefs if re.search(r"\.pdf(?:$|[?#])", value, re.I)
                         and not re.search(r"(?:supp|appendix)", value, re.I)), None)
        if landing in seen:
            continue
        seen.add(landing)
        pdf = urllib.parse.urljoin(base_url, pdf_href) if pdf_href else None
        if qualify_legacy_pdf and pdf and pdf.startswith("http://"):
            if legacy_index is None:
                legacy_index = _LegacyPdfIndexParser()
                legacy_index.feed(body)
                legacy_index.close()
            exact_rows = [
                paper for paper in legacy_index.papers_by_href.get(pdf, ())
                if landing_href in paper.urls
            ]
            if pdf != pdf_href or len(exact_rows) != 1:
                pdf = None
            else:
                paper = exact_rows[0]
                if len(paper.titles) == len(paper.bylines) == 1:
                    title = " ".join(paper.titles[0]).strip()
                    authors = " ".join(paper.bylines[0]).strip()
                else:
                    pdf = None
        out.append({"title": title, "authors": authors, "landing": landing, "pdf": pdf, "year": year})
    return out


def is_listing_page(url: str, body: str) -> bool:
    """Whether the catalogue or a volume index has what its parser reads.

    A challenge or error page served with status 200 has none of it, so it is
    no answer: it says nothing about which volumes or papers exist.
    """
    if url == CATALOG_URL:
        return any(
            item["url"].rstrip("/") == f"{CATALOG_URL}v{item['volume']}"
            for item in _catalog_volumes(body)
        )
    return bool(_paper_entries(body, url, None))
