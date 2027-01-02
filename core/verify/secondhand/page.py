# core/verify/secondhand/page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""How a page found on the web is read, whatever it holds.

Nobody chose these pages, and the shared HTML helpers take time that grows with
the square of a page whose tags are never closed or run on for ever. The page is
first brought to what a browser would make of it, in one pass per pattern.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from core.fetch.extraction import fetch_html as _fetch_html

# An article with its scripts, without them, and the text of a book of 80,000 words.
MAX_BODY_BYTES = 4_000_000
MAX_MARKUP_CHARS = 1_500_000
MAX_TEXT_CHARS = 500_000
# Longer tags hold an embedded image, never a title or an address.
_MAX_TAG_CHARS = 10_000

# Nothing here is read by a person. Without its end, it lasts to the end of the page.
_UNREAD = re.compile(
    r"<!--(?:-?>|.*?(?:-->|\Z))"
    r"|<(script|style|textarea|iframe|noembed|noframes|xmp)\b.*?(?:</\1\s*>|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_TAG = re.compile(r"<(?:[a-z/!?][^>]*(>|\Z))?", re.IGNORECASE)
_TITLE = re.compile(r"<title\b[^>]*>.*?(</title>|\Z)", re.IGNORECASE | re.DOTALL)
# An attribute with its value, to keep, or a run too long to be a name.
_ATTRIBUTE = re.compile(
    r"""([-\w:.]{1,64}\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))|[-\w:.]{65,}""", re.ASCII,
)


def _plain_tag(tag: re.Match[str]) -> str:
    if tag.group(0) == "<":  # no letter after it: "p < 0.05"
        return "&lt;"
    if not tag.group(1) or len(tag.group(0)) > _MAX_TAG_CHARS:
        return " "
    return _ATTRIBUTE.sub(lambda found: found.group(1) or "", tag.group(0))


@lru_cache(maxsize=8)
def _read(body: bytes, content_type: str | None) -> tuple[str, str]:
    html = _fetch_html.decode_textual_body(body, content_type) or ""
    html = _TAG.sub(_plain_tag, _UNREAD.sub(" ", html)[:MAX_MARKUP_CHARS])
    html = _TITLE.sub(lambda title: title.group(0) if title.group(1) else " ", html)
    try:
        return html, _fetch_html.extract_page_text(html)[:MAX_TEXT_CHARS].strip() if html else ""
    except RecursionError:  # nested deeper than the reader can follow
        return "", ""


def read_page(response: Mapping[str, Any] | None) -> tuple[str, str]:
    """Markup and readable text of a fetched page, both empty when it was not served."""
    if (
        not response or str(response.get("status") or "") != "200"
        or response.get("challenge_markers") or response.get("content_decoding_error")
    ):
        return "", ""
    return _read(bytes((response.get("body") or b"")[:MAX_BODY_BYTES]), response.get("content_type"))
