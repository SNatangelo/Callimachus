# core/infra/fulltext_absence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""When ``fulltext_exists == False`` means that a work has no full text.

Several resolvers record False when they only confirmed the work and located no
text (a court opinion, a UN document, a manuscript pointer). Only a few records
establish that none was ever published; anything else is read as "not located".
"""
from __future__ import annotations

from collections.abc import Mapping

_UNESTABLISHED = frozenset({
    "unverified", "unresolved", "not_found", "identifier_mismatch", "suspected_fabricated",
})


def no_full_text_is_a_fact(resolve: Mapping) -> bool:
    """True for a Europe PMC abstract-only record, a trial registry record, or
    recorded work-scoped unavailability. Callers also require the abstract."""
    if resolve.get("fulltext_exists") is not False:
        return False
    if (resolve.get("status") in _UNESTABLISHED
            or resolve.get("reference_status_tag") == "suspected_fabricated"):
        return False
    availability = resolve.get("fulltext_availability")
    # "unknown" for one provider or location says nothing about the others (OpenAlex
    # records it before Europe PMC is asked); any other record decides.
    if availability and not (availability.get("status") == "unknown"
                             and availability.get("scope") in ("provider", "location")):
        return (availability.get("status") == "not_available"
                and availability.get("scope") == "work")
    return (resolve.get("via") == "clinical_trials_search"
            or "europepmc" in (resolve.get("via"), resolve.get("fulltext_exists_refined_by")))


def abstract_is_ceiling(resolve: Mapping, *, stored_abstract: bool) -> bool:
    """True when no full text exists and an abstract is held, stored or in the record."""
    return no_full_text_is_a_fact(resolve) and bool(stored_abstract or resolve.get("abstract"))
