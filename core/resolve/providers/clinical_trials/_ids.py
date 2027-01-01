#!/usr/bin/env python3
# core/resolve/providers/clinical_trials/_ids.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared handling of clinical-trial registry identifiers."""

from __future__ import annotations

import re


class NoSuchTrial(LookupError):
    """The registry answered that it holds no trial under the asked id."""


def find_ids(text: str, pattern: re.Pattern[str]) -> list[str]:
    """Return distinct matching identifiers in first-seen order, uppercased."""
    seen: list[str] = []
    for match in pattern.findall(text or ""):
        norm = match.upper()
        if norm not in seen:
            seen.append(norm)
    return seen
