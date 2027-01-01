#!/usr/bin/env python3
# core/report/user_source_confirmation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report-layer derivation: a source the user supplied confirms its identity.

When the user supplies the source document for a reference, that act is the
user's confirmation of the reference's identity. The stored Resolve row is never
rewritten: the report derives ``confirmed_by_user_source`` from it and records
the original tag and the supplying source row as provenance.

The derivation is deliberately narrow and fail-closed:

* it applies only to the Resolve tag ``unverified_low_indexability`` (index
  coverage was the only reason the identity was not confirmed); fabrication,
  identifier-error, weak-metadata and every other tag are left untouched;
* it requires a full-text row recorded for the same reference with
  ``supplied_by == "user"``, in one of two forms:

  - fresh (no Library-reuse marker): the user supplied it in this run, either
    through ``fulltext-index.txt`` (``user_manifest``) or as
    ``controlled_task_answer:<answer_id>`` whose answer exists in this run for
    this reference;
  - reused (``library_reuse`` marker on the manifest entry): a user-supplied
    ``user_manifest`` or ``controlled_task_answer:`` row that the Library
    carried into this run. It is confirmed only when the entry carries the
    instant the user supplied the document (``library_user_supplied_at``);
    without a usable instant it keeps its original tag. The report then says
    "confirmed by user on <date>, reused from Library", never a bare
    "confirmed by user";

* the fresh/reused distinction comes from the reuse marker alone, so a row
  that came from the Library is never reported as fresh. Automatic fetches
  and other references' documents never qualify;
* an explicit operator ``keep_unverified`` identity decision on any source of
  the reference wins over the user's upload; a decision that cannot be read
  also blocks the confirmation.
"""

from __future__ import annotations

from typing import Any, Collection, Iterable, Mapping

from core.report.library_reuse import utc_date

CONFIRMED_TAG = "confirmed_by_user_source"
CONFIRMABLE_TAG = "unverified_low_indexability"
CONFIRMATION_KEY = "user_source_confirmation"

_ANSWER_PREFIX = "controlled_task_answer:"
_MANIFEST_VIA = "user_manifest"
_FRESH, _REUSED = "fresh", "reused"
_TAG_REASON = (
    "confirmed by user: the user supplied the source document for this reference, "
    "which confirms its identity; the original Resolve tag is kept in "
    "user_source_confirmation"
)
_REUSED_TAG_REASON = (
    "confirmed by user on {date}, reused from Library: the user supplied the source "
    "document for this reference on that date, which confirms its identity; the "
    "original Resolve tag is kept in user_source_confirmation"
)


def task_answer_refs(repo) -> dict[str, str]:
    """Map every accepted task answer of this run to the reference it targets."""
    answers: dict[str, str] = {}
    for task in repo.list_tasks():
        if not isinstance(task.ref_id, str) or not task.ref_id:
            continue
        for answer in repo.list_task_answers(task.task_id):
            if answer.accepted_for_processing:
                answers[answer.answer_id] = task.ref_id
    return answers


def kept_unverified_refs(
    repo, manifest_entries: Iterable[Mapping[str, Any]],
) -> frozenset[str]:
    """References the operator explicitly chose to keep unverified (fail closed).

    A source-identity decision that cannot be read is treated as a block for
    the reference that owns the source.
    """
    blocked: set[str] = set()
    for entry in manifest_entries:
        source_id = entry.get("source_text_id")
        entry_ref = entry.get("ref_id")
        if not isinstance(source_id, str) or not source_id:
            continue
        try:
            decision = repo.source_identity_attestation_for(source_id)
        except Exception:  # noqa: BLE001 - an unreadable decision must not confirm
            decision = {"action": "keep_unverified"}
        if decision is None or decision.get("action") != "keep_unverified":
            continue
        for ref_id in (entry_ref, decision.get("ref_id")):
            if isinstance(ref_id, str) and ref_id:
                blocked.add(ref_id)
    return frozenset(blocked)


def _user_act_kind(
    entry: Mapping[str, Any], ref_id: str, answer_refs: Mapping[str, str],
) -> str | None:
    """``fresh`` or ``reused`` when the row proves a user act, else None (fail closed)."""
    if (
        entry.get("ref_id") != ref_id
        or entry.get("tier") != "fulltext"
        or entry.get("supplied_by") != "user"
    ):
        return None
    via = entry.get("supplied_via")
    if not isinstance(via, str):
        return None
    user_origin = via == _MANIFEST_VIA or via.startswith(_ANSWER_PREFIX)
    if "library_reuse" in entry:
        if entry["library_reuse"] is not True or not user_origin:
            return None
        return _REUSED if _supply_date(entry) is not None else None
    if (
        entry.get("library_checked_at") is not None
        or entry.get("library_user_supplied_at") is not None
    ):
        return None  # a Library date without its reuse marker is a defect
    if via == _MANIFEST_VIA:
        return _FRESH
    if via.startswith(_ANSWER_PREFIX):
        return _FRESH if answer_refs.get(via.removeprefix(_ANSWER_PREFIX)) == ref_id else None
    return None


def _supply_date(entry: Mapping[str, Any]) -> str | None:
    """UTC date (YYYY-MM-DD) the user supplied a reused row, or None if unusable."""
    return utc_date(entry.get("library_user_supplied_at"))


def apply_user_source_confirmation(
    resolve_map: Mapping[str, Mapping[str, Any]],
    manifest_entries: Iterable[Mapping[str, Any]],
    answer_refs: Mapping[str, str],
    kept_unverified: Collection[str],
) -> dict[str, Any]:
    """Return a copy of ``resolve_map`` with confirmed references re-tagged.

    ``kept_unverified`` lists references with an explicit operator
    ``keep_unverified`` decision (see :func:`kept_unverified_refs`); they are
    never re-tagged.
    """
    entries = list(manifest_entries)
    derived: dict[str, Any] = dict(resolve_map)
    for ref_id, resolution in resolve_map.items():
        if resolution.get("reference_status_tag") != CONFIRMABLE_TAG:
            continue
        if ref_id in kept_unverified:
            continue
        qualifying = [
            (kind, entry) for entry in entries
            if (kind := _user_act_kind(entry, ref_id, answer_refs)) is not None
        ]
        if not qualifying:
            continue
        # A document supplied in this run outranks one the Library carried over.
        kind, source = max(
            qualifying,
            key=lambda item: (
                item[0] == _FRESH,
                str(item[1].get("recorded_at") or ""),
                str(item[1].get("source_text_id") or ""),
            ),
        )
        confirmed = dict(resolution)
        confirmed["reference_status_tag"] = CONFIRMED_TAG
        confirmed["tag_reason"] = (
            _REUSED_TAG_REASON.format(date=_supply_date(source))
            if kind == _REUSED else _TAG_REASON
        )
        confirmed[CONFIRMATION_KEY] = {
            "source_text_id": source.get("source_text_id"),
            "sha256": source.get("sha256"),
            "supplied_via": source.get("supplied_via"),
            "original_reference_status_tag": CONFIRMABLE_TAG,
            "original_tag_reason": resolution.get("tag_reason"),
        }
        if kind == _REUSED:
            confirmed[CONFIRMATION_KEY].update({
                "reused_from_library": True,
                "user_supplied_at": source["library_user_supplied_at"],
                "user_supplied_on": _supply_date(source),
            })
        derived[ref_id] = confirmed
    return derived
