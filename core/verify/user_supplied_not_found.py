# core/verify/user_supplied_not_found.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Verify's own record of a text the user supplied for a work the program did not find.

Resolve can flag a reference as suspected fabricated: the program found no
record of the cited work. The user may still supply its text through Guided
Fetch, once they accept that warning (B4b-04). Verify then admits the text, and
the report must agree with Verify: the finding is "not found by the program,
text supplied by the user", a warning, never a hard fabrication finding.

The decision belongs to Verify and is read back from what Verify persisted:

* :func:`source_identity_evidence` is the one builder of the identity evidence
  that Verify's gate judges, so the report judges the same fields;
* :func:`admits_text_not_found_by_program` holds only when the gate admits the
  text *because* the user accepted the suspected-fabrication warning that
  Resolve raises now; it re-checks the gate's own predicate for a user text
  (:func:`core.verify.identity_gate.user_text_admitted_on_resolve`);
* :func:`admitted_refs` reads Verify's admission record: a claim-evidence task
  Verify created only after the gate admitted the exact stored text (same
  source_text_id and sha256), for a current verification pair, and that text
  is still the one Verify reads for the reference (``best_for``). No such task,
  a text Verify no longer reads, an operator ``keep_unverified`` decision, a
  text the user did not supply, or a Resolve warning the user did not accept:
  nothing is recorded (fail closed). A back-reference note ("Id.", "supra")
  inherits its antecedent's Resolve row and Verify reads the antecedent's text
  for it: the note is recorded too, only when its own current task read that
  admitted text and its own inherited row is accepted the same way.

Every other finding on the reference keeps its own severity.
"""
from __future__ import annotations

from typing import Any, Collection, Iterable, Mapping

from core.fetch.admission import identity_warnings as _iw
from core.parse.footnotes import cross_reference_map
from core.resolve.sources_store import best_for
from core.verify.identity_gate import user_text_admitted_on_resolve

STATUS = "user_supplied_not_found_by_program"
_GATED_TIERS = frozenset({"fulltext", "abstract"})
_EVIDENCE_FIELDS = (
    "identity_status", "match_signal", "match_score", "origin", "mapping",
    "supplied_by", "supplied_via", "source_ref", "arxiv_version",
    "accepted_identity_warnings", "provenance_relation",
)


def source_identity_evidence(entry: Mapping[str, Any], resolve: Any) -> dict[str, Any]:
    """The identity evidence Verify's gate judges for one stored source row."""
    evidence = {field: entry.get(field) for field in _EVIDENCE_FIELDS}
    evidence["resolve"] = resolve if isinstance(resolve, dict) else {}
    return evidence


def identity_task(
    entry: Mapping[str, Any], reference: Any, resolve: Any,
) -> dict[str, Any]:
    """The identity task Verify's gate judges for one stored source row."""
    task: dict[str, Any] = {
        "reference": reference if isinstance(reference, dict) else None,
        "source_identity_evidence": source_identity_evidence(entry, resolve),
    }
    if entry.get("tier") == "abstract":
        task["source_tier"] = "abstract"
    return task


def admits_text_not_found_by_program(task: Mapping[str, Any]) -> bool:
    """Whether Verify admits this text only on the user's acceptance that the
    program found no record of the cited work."""
    evidence = task.get("source_identity_evidence")
    resolve = evidence.get("resolve") if isinstance(evidence, dict) else None
    return (
        isinstance(resolve, dict)
        and _iw.SUSPECTED_FABRICATED in _iw.resolve_warnings(resolve)
        and user_text_admitted_on_resolve(dict(task))
    )


def admitted_refs(
    tasks: Iterable[Any],
    current_pairs: Collection[tuple[str, str, str, str]],
    manifest_entries: Iterable[Mapping[str, Any]],
    resolve_map: Mapping[str, Any],
    kept_unverified: Collection[str],
    references: Mapping[str, Any],
) -> dict[str, Mapping[str, Any]]:
    """Map each reference to the source row Verify admitted on that basis.

    ``tasks`` are the run's task records, ``current_pairs`` the current
    verification pairs as ``(claim_id, ref_id, scope, input_generation)``,
    ``references`` the parsed references by id.
    """
    admitted: set[tuple[str, str, str]] = set()
    for task in tasks:
        payload = getattr(task, "task_payload", None)
        if (
            getattr(task, "status", None) == "cancelled"
            or not isinstance(payload, dict)
            or payload.get("kind") != "claim_evidence"
        ):
            continue
        pair = (
            payload.get("claim_id"), payload.get("ref_id"), payload.get("scope"),
            payload.get("input_generation") or "",
        )
        if pair not in current_pairs:
            continue
        text_id, sha256 = payload.get("source_text_id"), payload.get("source_text_sha256")
        if isinstance(text_id, str) and text_id and isinstance(sha256, str) and sha256:
            admitted.add((payload.get("ref_id"), text_id, sha256))
    admitted_texts = {(text_id, sha256) for _ref_id, text_id, sha256 in admitted}
    manifest = {"entries": [dict(entry) for entry in manifest_entries]}
    found: dict[str, Mapping[str, Any]] = {}
    for ref_id in dict.fromkeys(entry.get("ref_id") for entry in manifest["entries"]):
        if not isinstance(ref_id, str) or not ref_id or ref_id in kept_unverified:
            continue
        # Verify reads only this row for the reference: an older admission of
        # another row (an abstract a full text since outranked) admits nothing.
        entry = best_for(manifest, ref_id)
        if (
            entry is None
            or entry.get("tier") not in _GATED_TIERS
            or (entry.get("source_text_id"), entry.get("sha256")) not in admitted_texts
        ):
            continue
        task = identity_task(entry, references.get(ref_id), resolve_map.get(ref_id))
        if admits_text_not_found_by_program(task):
            found[ref_id] = entry
    for ref_id, (antecedent_id, _pinpoint) in cross_reference_map(
        [ref for ref in references.values() if isinstance(ref, dict)],
    ).items():
        entry = found.get(antecedent_id)
        if (
            entry is None
            or ref_id in found
            or ref_id in kept_unverified
            or (ref_id, entry.get("source_text_id"), entry.get("sha256")) not in admitted
        ):
            continue
        task = identity_task(entry, references.get(antecedent_id), resolve_map.get(ref_id))
        if admits_text_not_found_by_program(task):
            found[ref_id] = entry
    return found
