#!/usr/bin/env python3
# core/shared/url_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read addresses typed in a manuscript, sent by a provider or found in a page.

``urllib`` raises ``ValueError`` on some of them. One bad address must not stop
the reference, the page or the phase, so these readers never raise.
"""

from __future__ import annotations

import urllib.parse


def split_url(url: object) -> urllib.parse.SplitResult:
    """``urlsplit``; an unreadable address has no parts."""
    try:
        return urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return urllib.parse.urlsplit("")


def parse_url(url: object) -> urllib.parse.ParseResult:
    """``urlparse``; an unreadable address has no parts."""
    try:
        return urllib.parse.urlparse(str(url or ""))
    except ValueError:
        return urllib.parse.urlparse("")


def join_url(base: str, reference: str) -> str:
    """``urljoin``; empty when either address is unreadable."""
    try:
        return urllib.parse.urljoin(base, reference)
    except ValueError:
        return ""


def is_readable_url(url: object) -> bool:
    """False for an address that cannot be split or whose port is not a number.

    Identity checks ask this first: an unreadable address matches no route.
    """
    try:
        urllib.parse.urlsplit(str(url or "")).port
    except ValueError:
        return False
    return True


def without_unreadable_url(ref: dict) -> dict:
    """The reference as Resolve's identity helpers can read it.

    They parse ``ref["url"]`` and raise on an address ``urllib`` cannot split;
    an address that is not readable (``is_readable_url``) names no source, so it
    is left out.
    """
    if is_readable_url(ref.get("url")):
        return ref
    return {**ref, "url": None}
