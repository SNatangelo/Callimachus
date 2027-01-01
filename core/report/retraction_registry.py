# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Retraction Watch registry notes read from the stored retraction check.

The last ``retraction_check`` trace stage of a resolution carries two booleans
beside the verdict: ``registry_available`` (Retraction Watch data was usable when
the retraction check was recorded for the source) and ``registry_reinstated``
(only on a work that stays retracted: Retraction Watch lists it as reinstated while
other retraction evidence still stands).  Both notes are informational: they never change a retraction verdict.

Fail closed: a missing or non-boolean value is *unknown*.  Unknown produces neither
the "registry unavailable" warning nor any claim that the registry was used.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping


def _last_retraction_check(resolution: Mapping) -> Mapping | None:
    checks = resolution.get("retraction_checks")
    if not isinstance(checks, list) or not checks or not isinstance(checks[-1], Mapping):
        return None
    return checks[-1]


def _check_detail(check: Mapping) -> Mapping:
    detail = check.get("detail")
    return detail if isinstance(detail, Mapping) else {}


def registry_unavailable_not_retracted(resolution: Mapping) -> bool:
    """A ``not_retracted`` verdict reached while Retraction Watch data was unavailable."""
    check = _last_retraction_check(resolution)
    if check is None or check.get("outcome") != "not_retracted":
        return False
    return _check_detail(check).get("registry_available") is False


def registry_reinstatement_noted(resolution: Mapping) -> bool:
    """Retraction Watch lists a reinstatement on a work that is still recorded retracted."""
    if not resolution.get("retracted"):
        return False
    check = _last_retraction_check(resolution)
    if check is None or check.get("outcome") != "retracted":
        return False
    return _check_detail(check).get("registry_reinstated") is True


def count_registry_unavailable(
    ref_ids: Iterable[str], resolve_map: Mapping[str, Mapping],
) -> int:
    """Distinct sources whose clean retraction verdict relied on Crossref alone."""
    return sum(
        registry_unavailable_not_retracted(resolve_map.get(ref_id) or {})
        for ref_id in set(ref_ids)
    )


def registry_unavailable_warning(count: int) -> str:
    """Markdown run-level warning for ``count`` sources (empty when none)."""
    if count <= 0:
        return ""
    return (
        "- ⚠️ **Retraction Watch data was unavailable** when "
        f"**{count}** source(s) were checked: their retraction check relied on "
        "publisher metadata (Crossref) only."
    )


def registry_unavailable_lines(ref_ids: Iterable[str], resolve_map: Mapping[str, Mapping]) -> list[str]:
    """The run-level warning as report lines (empty when no source qualifies)."""
    warning = registry_unavailable_warning(count_registry_unavailable(ref_ids, resolve_map))
    return [warning] if warning else []


REGISTRY_REINSTATED_NOTE = (
    "Retraction Watch reports a reinstatement; other retraction evidence for this "
    "work still stands, so it remains marked retracted."
)


def registry_reinstated_suffix(resolution: Mapping) -> str:
    """Markdown suffix for a source line (empty when no reinstatement is noted)."""
    return f" — ℹ️ {REGISTRY_REINSTATED_NOTE}" if registry_reinstatement_noted(resolution) else ""
