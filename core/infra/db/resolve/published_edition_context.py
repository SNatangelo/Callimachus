#!/usr/bin/env python3
# core/infra/db/resolve/published_edition_context.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Persisted strong-DOI identity and published-edition resolution context."""

from __future__ import annotations

from typing import Any

from ..models import ResolveResultRecord

JsonDict = dict[str, Any]


def _persisted_strong_doi_identity(
    row: ResolveResultRecord,
) -> tuple[str, JsonDict] | None:
    """Project a DOI identity only from a self-consistent typed trace."""
    return _persisted_strong_doi_identity_from_parts(
        row.status, row.via, row.resolution_basis, row.trace,
    )


def _published_edition_resolution_context(
    row,
    *,
    resolved_identifier: JsonDict | None,
    selected_metadata_receipt: JsonDict | None,
    attempts: JsonDict | list[JsonDict] | None,
    title_alias_binding: JsonDict | None,
    strong_identity: tuple[str, JsonDict] | None,
) -> JsonDict:
    """Share the current typed identity/alias projection used by observation reads and writes."""
    context: JsonDict = {
        "status": row["status"],
        "via": row["via"],
        "resolution_basis": row["resolution_basis"],
        "matched_title": row["matched_title"],
        "retracted": bool(row["retracted"]),
        "resolved_identifier": resolved_identifier,
        "selected_metadata_receipt": selected_metadata_receipt,
        "attempts": attempts,
        "identifiers": (
            title_alias_binding.get("identifiers", {})
            if isinstance(title_alias_binding, dict) else {}
        ),
    }
    if isinstance(title_alias_binding, dict):
        context["matched_title_aliases"] = title_alias_binding.get("matched_title_aliases")
    if strong_identity is not None:
        context["identity_state"], context["identity"] = strong_identity
    return context


def _persisted_strong_doi_identity_from_parts(
    status: str,
    via: str | None,
    resolution_basis: str | None,
    trace: JsonDict | list[JsonDict] | None,
) -> tuple[str, JsonDict] | None:
    """Rebuild the same strong identity projection from typed current trace fields."""
    return _persisted_strong_identity_from_parts(
        status, via, resolution_basis, trace, schemes=frozenset({"doi"}),
    )


def _persisted_strong_identity_from_parts(
    status: str,
    via: str | None,
    resolution_basis: str | None,
    trace: JsonDict | list[JsonDict] | None,
    *,
    schemes: frozenset[str],
) -> tuple[str, JsonDict] | None:
    """The strong identity of one of ``schemes`` that the typed trace confirmed.

    Only a self-consistent trace counts: one final resolution of a strong
    state matching ``status``/``via``, one confirmation with the same state and
    basis, and one identity row of a strong global identifier.
    """
    if not isinstance(trace, list):
        return None

    final_rows = [
        item for item in trace
        if isinstance(item, dict) and item.get("stage") == "final_resolution"
    ]
    if len(final_rows) != 1:
        return None
    final = final_rows[0]
    final_detail = final.get("detail")
    identity_state = final.get("outcome")
    if (
        not isinstance(final_detail, dict)
        or identity_state not in {
            "resolved_strong_declared", "resolved_strong_discovered",
        }
        or final_detail.get("status") != status
        or final_detail.get("via") != via
    ):
        return None

    confirmations = [
        item for item in trace
        if isinstance(item, dict) and item.get("stage") == "strong_confirmed"
    ]
    if len(confirmations) != 1:
        return None
    confirmation = confirmations[0]
    confirmation_detail = confirmation.get("detail")
    if (
        confirmation.get("outcome") != "confirmed"
        or not isinstance(confirmation_detail, dict)
        or confirmation_detail.get("identity_state") != identity_state
        or confirmation_detail.get("resolution_basis") != resolution_basis
    ):
        return None

    identity_stage = (
        "declared_present"
        if identity_state == "resolved_strong_declared"
        else "strong_discovery"
    )
    identity_rows = [
        item for item in trace
        if isinstance(item, dict) and item.get("stage") == identity_stage
    ]
    if len(identity_rows) != 1:
        return None
    identity = identity_rows[0].get("detail")
    if (
        not isinstance(identity, dict)
        or identity.get("scheme") not in schemes
        or identity.get("is_strong") is not True
        or identity.get("class_") != "global"
        or not isinstance(identity.get("value"), str)
        or not identity["value"].strip()
    ):
        return None
    return identity_state, {
        "scheme": identity["scheme"],
        "value": identity["value"],
        "is_strong": True,
        "class_": "global",
    }

