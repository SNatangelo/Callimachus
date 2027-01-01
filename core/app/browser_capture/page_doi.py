# core/app/browser_capture/page_doi.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The user's confirmation, in the browser, of a page with a DOI other than the cited one.

The queue keeps the DOI of the page with the capture's metadata and opens the
recorded reason with a fixed sentence that only this module writes. A differing
DOI without that sentence is not confirmed: staging refuses it.
"""
from __future__ import annotations

import re
from typing import Any

from core.app.browser_capture.validation import BrowserCaptureError

_DOI_RE = re.compile(r"10\.\d{4,9}/\S+")
_CONFIRMED = "The user accepted the page DOI "


def _canonical(value: Any) -> str:
    from core.fetch.storage import content_store
    from core.parse.biblio.doi_wraps import _trim_citation_doi_wrappers

    text = re.sub(r"^\s*doi:\s*", "", str(value or ""), flags=re.IGNORECASE)
    return _trim_citation_doi_wrappers(content_store._canon_doi(text) or "")


def _recorded(doi: str) -> str:
    return f"{_CONFIRMED}{doi}. "


def confirm(value: Any, metadata: dict, request: dict, reason: str) -> tuple[dict, str]:
    """The metadata and reason to store for ``value``, the confirmed page DOI, or None."""
    if reason.startswith(_CONFIRMED):
        raise BrowserCaptureError("the confirmed page DOI must be sent in its own field")
    written = (
        (request.get("bibliography") or {}).get("doi")
        or (request.get("original_citation") or {}).get("doi")
    )
    cited = _canonical(written)
    if value is None:
        # Trailing punctuation is no difference: staging compares the bare strings.
        same = bool(cited) and _canonical(metadata.get("doi")) == cited
        return ({**metadata, "doi": written} if same else metadata), reason
    page = _canonical(value) if isinstance(value, str) else ""
    if not _DOI_RE.fullmatch(page):
        raise BrowserCaptureError("the confirmed page DOI is not a valid DOI")
    if not cited or page == cited:
        raise BrowserCaptureError("the confirmed page DOI does not differ from the cited DOI")
    if metadata.get("doi") and _canonical(metadata["doi"]) != page:
        raise BrowserCaptureError("the confirmed page DOI is not the DOI in the metadata")
    return {**metadata, "doi": page}, _recorded(page) + reason


def confirmed(metadata: dict, operator_reason: Any) -> str | None:
    """The page DOI the user accepted for a stored capture, if any."""
    doi = metadata.get("doi")
    return doi if doi and str(operator_reason or "").startswith(_recorded(doi)) else None
