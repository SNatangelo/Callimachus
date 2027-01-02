#!/usr/bin/env python3
# core/resolve/providers/clinical_trials/isrctn.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""ISRCTN registry sub-provider via the public query API (returns XML)."""

from __future__ import annotations

import html
import re

from ._ids import find_ids as _find_ids

REGISTRY = "ISRCTN"
_ID_RE = re.compile(r"\bISRCTN\d{8}\b", re.IGNORECASE)
_API = "https://www.isrctn.com/api/query/format/default?q={}"


def find_ids(text: str) -> list[str]:
    return _find_ids(text, _ID_RE)


def _tag(body: str, name: str) -> str | None:
    match = re.search(rf"<{name}>(.*?)</{name}>", body, re.S)
    if not match:
        return None
    text = re.sub(r"<[^>]+>", " ", html.unescape(match.group(1)))
    return re.sub(r"\s+", " ", text).strip() or None


def _trial_block(body: str, trial_id: str) -> str | None:
    """The one <trial> whose canonical id is the cited one.

    The query is a full-text search: it may also return a trial that only
    mentions the id, listed first, so the record is chosen by its own id.
    """
    marker = f'publicIdentifierCanonical="{trial_id}"'
    blocks = [block for block in re.findall(r"<trial\b.*?</trial>", body, re.S) if marker in block]
    return blocks[0] if len(blocks) == 1 else None


def fetch(trial_id: str) -> dict | None:
    from core.resolve import service as resolve_mod

    status, body = resolve_mod._get(_API.format(trial_id), accept="application/xml")
    if status != 200:
        return None
    # Identity guard: the record read is the one whose canonical id we asked for.
    body = _trial_block(body, trial_id)
    if body is None:
        return None
    title = _tag(body, "title") or _tag(body, "scientificTitle")
    if not title:
        return None
    return {
        "trial_id": trial_id,
        "registry": REGISTRY,
        "title": title,
        "titles": [t for t in (_tag(body, "title"), _tag(body, "scientificTitle")) if t],
        "status": _tag(body, "trialStatus"),
        "summary": _tag(body, "plainEnglishSummary") or "",
        "url": f"https://www.isrctn.com/{trial_id}",
    }
