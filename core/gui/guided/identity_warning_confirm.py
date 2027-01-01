# core/gui/guided/identity_warning_confirm.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit acceptance of the identity warnings that refused a guided source.

Admission refuses a supplied source that raises an identity warning the answer
did not accept, and reopens its Fetch action naming the warnings.  The window
shows them, and the next source staged for that reference asks the user to
accept them; only an explicit yes puts the codes on the answer.
"""

from __future__ import annotations

from typing import Any, Mapping

from core.fetch.admission import accepted_page, identity_warnings

_REJECTION_STAGES = frozenset({"fetch_answer_ingest", "browser_challenge_ingest"})


def _rejection_message(entry: Mapping[str, Any]) -> str:
    """The refusal recorded by the reopened Fetch action of one inventory entry."""
    fetch = entry.get("fetch") if isinstance(entry, Mapping) else None
    tasks = fetch.get("pending_tasks") if isinstance(fetch, Mapping) else None
    for task in tasks if isinstance(tasks, list) else ():
        error = task.get("last_error") if isinstance(task, Mapping) else None
        if not isinstance(error, Mapping) or error.get("stage") not in _REJECTION_STAGES:
            continue
        message = str(error.get("message") or "")
        named = identity_warnings.ref_id_in_message(message)
        if named is not None and named != entry.get("ref_id"):
            continue  # another reference of the same task was refused
        if f"outcome={identity_warnings.REJECTION_OUTCOME}" in message:
            return message
    return ""


def rejected_warnings(entry: Mapping[str, Any]) -> tuple[str, ...]:
    """Warnings named by the reopened Fetch action of one inventory entry."""
    return identity_warnings.warnings_in_message(_rejection_message(entry))


def warning_lines(codes: tuple[str, ...], labels: Mapping[str, str]) -> str:
    return "\n".join(
        "• " + labels.get(f"guided_fetch_identity_warning_{code}", identity_warnings.WARNINGS[code])
        for code in codes
    )


def guidance(codes: tuple[str, ...], labels: Mapping[str, str]) -> str:
    """Why the previous source was refused, and how to accept the warnings."""
    return (
        labels["guided_fetch_identity_warnings_rejected"]
        + "\n" + warning_lines(codes, labels)
        + "\n" + labels["guided_fetch_identity_warnings_how_to_accept"]
    )


def with_accepted_warnings(window: Any, labels: Mapping[str, str], ref_id: str, payload: dict) -> dict:
    """Return ``payload`` with the warnings the user explicitly accepts now.

    A refusal keeps the payload unchanged: admission then refuses the source
    again if it still raises the warnings, so declining never stores it. What
    the user already accepted in the browser is kept and not asked again, unless
    the refusal was for something that acceptance does not cover: a yes then
    covers the file as a whole, no longer one page DOI.
    """
    if not payload.get("identity_attested"):
        return payload
    entry = window._model.entry(ref_id)
    before = tuple(payload.get("accepted_identity_warnings") or ())
    beyond_page = f"reason_code={accepted_page.NOT_COVERED}" in _rejection_message(entry)
    if beyond_page:
        before = accepted_page.without_foreign_identifier(before)
    codes = identity_warnings.unaccepted(set(rejected_warnings(entry)), before)
    if not codes:
        return payload
    accepted = window._application_modal_question(
        labels["guided_fetch_identity_warnings_title"],
        labels["guided_fetch_identity_warnings_question"]
        + "\n\n" + warning_lines(codes, labels),
    )
    if not accepted:
        return payload
    if beyond_page and payload.get("source_metadata"):
        payload = {**payload, "source_metadata": {
            key: value for key, value in payload["source_metadata"].items() if key != "doi"}}
    return {**payload, "accepted_identity_warnings": list(
        identity_warnings.validated([*before, *codes]))}
