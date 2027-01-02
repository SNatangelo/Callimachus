# core/gui/guided/fields.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Text helpers for Guided Fetch metadata fields."""
from __future__ import annotations

from html import escape as _html_escape
import re


def _breakable(text: str) -> str:
    """Insert zero-width break opportunities into long unbroken tokens."""
    def _split(match):
        token = match.group(0)
        if len(token) <= 12:
            return token
        return "\u200b".join(token[i:i + 6] for i in range(0, len(token), 6))

    return re.sub(r"\S+", _split, text)


def _doi_href(value: str) -> str | None:
    """Return the doi.org URL for a well-formed DOI, otherwise None."""
    from urllib.parse import quote

    doi = re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", str(value).strip(),
        flags=re.IGNORECASE,
    )
    if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
        return None
    return "https://doi.org/" + quote(doi, safe="/:;()[]@,~!$'*+=")


def _field_value_html(
    value: str, href: str | None = None, link_color: str | None = None,
) -> str:
    text = _html_escape(_breakable(value), quote=False).replace("\n", "<br>")
    if href is not None:
        # An inline colour: the window style sheet resets the label palette,
        # so Qt would otherwise draw the link in its default dark blue.
        style = (
            f' style="color: {link_color};"'
            if link_color is not None and re.fullmatch(r"#[0-9a-fA-F]{6}", link_color)
            else ""
        )
        text = f'<a href="{_html_escape(href, quote=True)}"{style}>{text}</a>'
    return text
