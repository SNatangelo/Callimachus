# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""arXiv identifier derivation and Atom id matching."""

from __future__ import annotations

import re
import urllib.parse

from .constants import _ARXIV_ID_VALUE


def pdf_url(doi: str | None) -> str | None:
    if not doi:
        return None
    match = re.match(r"^10\.48550/arxiv\.(.+)$", doi, flags=re.IGNORECASE)
    if not match:
        return None
    return f"https://arxiv.org/pdf/{match.group(1)}.pdf"


def pdf_url_from_doi(doi: str | None, **kwargs) -> str | None:
    return pdf_url(doi)


def _arxiv_id_from_doi(doi: str | None) -> str | None:
    match = re.fullmatch(
        r"10\.48550/arxiv\.((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})(?:v\d+)?)",
        str(doi or "").strip(),
        flags=re.IGNORECASE,
    )
    return match.group(1) if match else None


def _atom_id_from_entry_id(entry_id: object) -> str | None:
    if not isinstance(entry_id, str):
        return None
    try:
        parsed = urllib.parse.urlsplit(entry_id.strip())
    except ValueError:
        return None
    if (
        parsed.scheme.casefold() not in {"http", "https"}
        or (parsed.hostname or "").casefold() not in {"arxiv.org", "export.arxiv.org"}
        or parsed.query or parsed.fragment
    ):
        return None
    path_prefix = "/abs/"
    if not parsed.path.startswith(path_prefix):
        return None
    observed = parsed.path[len(path_prefix):]
    if not re.fullmatch(_ARXIV_ID_VALUE, observed, re.IGNORECASE):
        return None
    return observed


def _atom_id_matches(source_id: str, entry_id: object) -> bool:
    observed = _atom_id_from_entry_id(entry_id)
    if observed is None:
        return False
    requested_version = re.search(r"v\d+$", source_id, re.I)
    if requested_version:
        return observed.casefold() == source_id.casefold()
    return re.sub(r"v\d+$", "", observed, flags=re.I).casefold() == source_id.casefold()
