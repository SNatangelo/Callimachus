# core/shared/preprint_content.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared parsing for versioned bioRxiv and medRxiv content URLs."""

from __future__ import annotations

import re
import urllib.parse


PREPRINT_CONTENT_HOSTS = frozenset({
    "biorxiv.org", "www.biorxiv.org", "medrxiv.org", "www.medrxiv.org",
})
# 10.64898 holds openRxiv preprints only; 10.1101 is shared with Cold Spring Harbor journals.
PREPRINT_DOI_PREFIXES = ("10.1101/", "10.64898/")
_PREPRINT_CONTENT_PATH_RE = re.compile(
    rf"/content/(?P<doi>(?:{'|'.join(map(re.escape, PREPRINT_DOI_PREFIXES))})[A-Z0-9._()/:+-]+)"
    r"v(?P<version>[1-9]\d*)"
    # The site's views of one revision; each names the revision as plain vN does.
    r"(?:\.full\.pdf(?:\+html)?|\.full-text|\.full|\.abstract|\.supplementary-material)?/?\Z",
    re.IGNORECASE | re.ASCII,
)


def preprint_content_identity(url: str | None) -> tuple[str, int] | None:
    """Return normalized DOI and explicit revision for a public content URL."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urllib.parse.urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or parsed.hostname not in PREPRINT_CONTENT_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
    ):
        return None
    match = _PREPRINT_CONTENT_PATH_RE.fullmatch(parsed.path)
    if match is None:
        return None
    return match.group("doi").lower(), int(match.group("version"))
