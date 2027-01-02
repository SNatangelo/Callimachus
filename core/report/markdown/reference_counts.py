# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reference existence counts and number lists for the Markdown Coverage section.

Each reference falls in exactly one existence bucket, so the bucket counts sum to
the number of references.  A retraction is attributed to the cited work only when
the resolver found that work: on ``identifier_mismatch`` the retracted record is
the *other* work the cited identifier leads to.
"""
from __future__ import annotations

from collections.abc import Mapping

from core.report.markdown.existence_labels import record_not_accepted
from core.report.rollup import cited_work_retracted, retraction_check_missing


def reference_existence_counts(refs: Mapping, resolve_map: Mapping) -> dict:
    """Return disjoint existence-bucket counts and the reference numbers behind them."""
    numbers: dict[str, list[int]] = {
        "resolved": [], "not_found": [], "identifier_mismatch": [],
        "unverified": [], "unresolved": [], "retracted": [],
    }
    retraction_unchecked = 0
    for ref_id, ref in refs.items():
        resolution = resolve_map.get(ref_id) or {}
        if retraction_check_missing(resolution):
            retraction_unchecked += 1
        status = ("unverified" if record_not_accepted(resolution, ref)
                  else resolution.get("status"))
        bucket = status if status in numbers and status != "retracted" else "unresolved"
        numbers[bucket].append(ref["ref_number"])
        if cited_work_retracted(resolution):
            numbers["retracted"].append(ref["ref_number"])
    for values in numbers.values():
        values.sort()
    return {name: len(values) for name, values in numbers.items()} | {
        "retraction_unchecked": retraction_unchecked,
        "numbers": numbers,
    }


def references_line(total: int, counts: Mapping) -> str:
    """One Coverage line whose existence buckets sum to ``total``."""
    return (
        f"- References: **{total}** — resolved **{counts['resolved']}**, "
        f"not found **{counts['not_found']}**"
        + (f", **DOI mismatch {counts['identifier_mismatch']}**"
           if counts["identifier_mismatch"] else "")
        + (f", unverified **{counts['unverified']}**" if counts["unverified"] else "")
        + (f", unresolved/skipped **{counts['unresolved']}**"
           if counts["unresolved"] else "")
        + (f", **RETRACTED {counts['retracted']}**" if counts["retracted"] else "")
        + (f", retraction not checked **{counts['retraction_unchecked']}**"
           if counts["retraction_unchecked"] else "")
    )


def reference_number_lines(counts: Mapping) -> list[str]:
    """List which references were not found, mismatched or retracted."""
    numbers = counts["numbers"]
    labels = (
        ("not_found", "❌ **Not found** (possible fabrication)"),
        ("identifier_mismatch",
         "❌ **DOI/PMID resolves to a different work**"),
        ("retracted", "❌ **Retracted** cited works"),
    )
    return [
        f"- {label}: " + ", ".join(f"[{n}]" for n in numbers[key])
        for key, label in labels
        if numbers[key]
    ]
