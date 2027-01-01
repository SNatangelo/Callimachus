# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What one Crossref metadata search is asked to find."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from types import ModuleType


@dataclass(frozen=True)
class DiscoverRequest:
    """The reference as the search reads it, and the two modules whose names tests replace."""

    ref: dict
    identifier_fallback: bool
    title: str | None
    raw: str
    author: str
    year: int | None
    query: str
    resolve_mod: ModuleType
    decision_mod: ModuleType

    @property
    def whole_entry(self) -> str:
        """The entry as the search by the whole entry sends it."""
        return re.sub(r"\s+", " ", unicodedata.normalize("NFC", self.raw)).strip()[:600]
