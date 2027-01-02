# core/verify/claim_evidence/adapters/scheduler_controls.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Scope shared scheduler controls to the configured provider lanes."""
from typing import Any

from ..domain.types import ProviderPolicy


def configured_controls(
    controls: dict[str, Any], providers: tuple[ProviderPolicy, ...],
) -> dict[str, Any]:
    """Exclude controls belonging to providers absent from this run."""
    credentials = frozenset(
        (provider.name, credential_id)
        for provider in providers
        for credential_id in provider.credential_aliases
    )
    lanes = frozenset(
        (provider.name, lane.key_alias, lane.model)
        for provider in providers
        for lane in provider.lanes
    )
    return {
        "disabled_credentials": controls["disabled_credentials"] & credentials,
        "disabled_lanes": controls["disabled_lanes"] & lanes,
        "key_eligibility_ms": tuple(
            item for item in controls["key_eligibility_ms"] if item[0] in credentials
        ),
        "cooldowns": {
            key: value for key, value in controls["cooldowns"].items() if key in lanes
        },
    }


def current_key_controls(
    controls: dict[str, Any], current: dict[tuple[str, str], str],
) -> dict[str, Any]:
    """Keep the controls of the keys configured now, keyed by slot alias.

    ``current`` maps (provider, shared identity) of each configured key to
    its slot alias: controls earned by a slot's earlier key never reach a
    key rotated into that slot.
    """
    def slot(provider: str, shared: str) -> str | None:
        return current.get((provider, shared))

    return {
        "disabled_credentials": frozenset(
            (provider, alias) for provider, shared in controls["disabled_credentials"]
            if (alias := slot(provider, shared)) is not None),
        "disabled_lanes": frozenset(
            (provider, alias, model) for provider, shared, model in controls["disabled_lanes"]
            if (alias := slot(provider, shared)) is not None),
        "key_eligibility_ms": tuple(
            ((provider, alias), until) for (provider, shared), until in controls["key_eligibility_ms"]
            if (alias := slot(provider, shared)) is not None),
        "cooldowns": {
            (provider, alias, model): value
            for (provider, shared, model), value in controls["cooldowns"].items()
            if (alias := slot(provider, shared)) is not None},
    }


def current_dispatch_history(snapshot: dict[str, Any], imported: set[str]):
    """Retain old IDs for collision avoidance but exclude imported pacing."""
    all_attempts = snapshot["dispatch_attempts"]
    events = ([row for row in snapshot["dispatch_events"] if row["event_id"] not in imported]
              if imported else snapshot["dispatch_events"])
    native_ids = {row["dispatch_attempt_id"] for row in events if row.get("dispatch_attempt_id")}
    attempts = [row for row in all_attempts if row["dispatch_attempt_id"] in native_ids]
    last = max(attempts, key=lambda row: int(row["dispatch_attempt_id"].rsplit(":", 1)[1])) if attempts else {}
    started = {row["dispatch_attempt_id"] for row in events if row["event_type"] == "started"}
    starts = [row for row in attempts if row["dispatch_attempt_id"] in started and row.get("queued_at") is not None]
    counter = max((int(row["dispatch_attempt_id"].rsplit(":", 1)[1]) for row in all_attempts), default=0)
    return last, starts, counter
