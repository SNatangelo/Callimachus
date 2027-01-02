# core/resolve/matching/__init__.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Public matching entry points; implementation helpers live with their owner."""

from . import authors, coordinates, profiles, titles

from .titles import (
    TITLE_MIN_TOKENS,
    TITLE_MISMATCH_MAX,
    TITLE_WARN_MAX,
    _title_match_score,
    colon_suffix_title_match,
    quoted_title,
    title_flag,
    title_overlap,
)

from .authors import (
    AUTHOR_CONFLICT_MAX_OVERLAP,
    requires_same_work_correction_author_gate,
)

from .profiles import (
    ABBREVIATED_TITLE_MAX_TOKENS,
    is_same_work_correction_shape,
    is_unique_same_work_correction_candidate,
)

__all__ = [
    'ABBREVIATED_TITLE_MAX_TOKENS',
    'AUTHOR_CONFLICT_MAX_OVERLAP',
    'TITLE_MIN_TOKENS',
    'TITLE_MISMATCH_MAX',
    'TITLE_WARN_MAX',
    '_title_match_score',
    'colon_suffix_title_match',
    'is_same_work_correction_shape',
    'is_unique_same_work_correction_candidate',
    'quoted_title',
    'requires_same_work_correction_author_gate',
    'title_flag',
    'title_overlap',
]
