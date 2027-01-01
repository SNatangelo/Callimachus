# core/resolve/occupancy_variant.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Adoption of a coordinate occupant graded as the cited work with a title error.

A title variant (``coordinate_occupant.TITLE_VARIANT_IDENTITY_BASIS``) found by
one occupancy search is adopted only when every occupancy search of the
reference completed: a failed or ambiguous search of another provider may hold
the positive other-work occupant that would refute the citation, so adopting
the variant then would hide an unfinished check behind a resolved result.
"""

from __future__ import annotations

try:
    from . import providers as resolver_modules
    from .matching.coordinate_occupant import TITLE_VARIANT_IDENTITY_BASIS
    from .matching.titles import _title_key
except ImportError:  # direct execution
    from resolve import providers as resolver_modules
    from resolve.matching.coordinate_occupant import TITLE_VARIANT_IDENTITY_BASIS
    from resolve.matching.titles import _title_key

PUBMED_OCCUPANCY_VIA = "pubmed_coordinate_occupancy"
_INCOMPLETE_OCCUPANCY_STATUSES = frozenset({"unresolved", "ambiguous"})
_KEPT_FIELDS = (
    "via", "matched_title", "matched_authors", "matched_year", "pmid", "doi",
    "resolution_basis", "metadata_match", "identity_basis",
)


def _is_occupancy_attempt(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    via = str(item.get("via") or "")
    return via == PUBMED_OCCUPANCY_VIA or bool(resolver_modules.coordinate_occupancy_via(via))


def title_variant_occupant(attempts: list) -> dict | None:
    """The single coordinate occupant graded as the cited work with a title error.

    Returns ``None`` when there is no variant, when two variants disagree on the
    title, when any occupancy search found a positive other-work occupant, or
    when any occupancy search did not complete.
    """
    occupancy = [item for item in attempts if _is_occupancy_attempt(item)]
    if any(item.get("status") == "resolved" for item in occupancy):
        # A positive other-work occupant decides nothing here.
        return None
    if any(item.get("status") in _INCOMPLETE_OCCUPANCY_STATUSES for item in occupancy):
        # An unfinished search of any provider may still hold the other work.
        return None
    variants = [
        item for item in occupancy
        if item.get("identity_basis") == TITLE_VARIANT_IDENTITY_BASIS
        and item.get("status") == "unverified" and item.get("matched_title")
    ]
    if len({_title_key(str(item["matched_title"])) for item in variants}) != 1:
        return None
    variant = variants[0]
    return {
        **{key: variant[key] for key in _KEPT_FIELDS if key in variant},
        "status": "resolved",
        "reason": variant.get("reason"),
        "existence_confidence": "low",
        "fulltext_exists": "unknown",
        "oa_status": "unknown",
        "work_type": "article",
        "fulltext_links": [],
    }
