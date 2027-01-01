# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Hash-bound source correction contracts shared by GUI and run driver."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any


SOURCE_CORRECTION_ORIGINS = frozenset({
    "source_inventory",
    "orphan_reference_claim_review",
    "orphan_citation_reference_review",
})


def canonical_json(value: Any) -> str:
    """Serialize correction evidence deterministically and reject non-JSON data."""
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True,
        separators=(",", ":"),
    )


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def normalize_source_texts(source_texts: object) -> list[str]:
    """Validate editable child references without requiring complete metadata."""
    if not isinstance(source_texts, Sequence) or isinstance(
        source_texts, (str, bytes, bytearray)
    ):
        raise ValueError("source correction must contain a list of references")
    if len(source_texts) < 2:
        raise ValueError("source correction requires at least two references")
    normalized: list[str] = []
    fingerprints: set[str] = set()
    for item in source_texts:
        if type(item) is not str or not item.strip() or "\0" in item:
            raise ValueError("source correction references must be nonempty text")
        text = item.strip()
        fingerprint = " ".join(text.split()).casefold()
        if fingerprint in fingerprints:
            raise ValueError("source correction contains a duplicate reference")
        fingerprints.add(fingerprint)
        normalized.append(text)
    return normalized


def parse_corrected_source(source_text: str, *, ref_id: str, ref_number: int) -> dict[str, Any]:
    """Parse one edited source without re-extracting manuscript Parse facts."""
    from core.parse.parsing_common import _make_reference

    reference = _make_reference(ref_number, source_text)
    parsed_raw = reference["raw_entry"]
    reference.update(id=ref_id, ref_id=ref_id, raw_entry=source_text)
    if parsed_raw != source_text:
        # The existing parser canonicalizes to NFC before calculating offsets.
        # Those offsets cannot be claimed against a differently encoded edit.
        reference.pop("bibliographic_parse", None)
        reference.pop("cited_coordinates", None)
    return reference


def origin_context(
    origin_kind: object, origin_task_id: object = None,
) -> tuple[str, str | None]:
    if type(origin_kind) is not str or origin_kind not in SOURCE_CORRECTION_ORIGINS:
        raise ValueError("source correction origin is invalid")
    if origin_task_id is not None and (
        type(origin_task_id) is not str or not origin_task_id.strip()
        or "\0" in origin_task_id
    ):
        raise ValueError("source correction origin task is invalid")
    return origin_kind, origin_task_id


def _claim_evidence(claim: Mapping[str, Any] | None) -> dict[str, Any]:
    if claim is None:
        return {}
    return {
        key: claim.get(key)
        for key in (
            "marker_raw", "claim_scope", "parser_sentence_index", "marker_group_index",
            "marker_group_count", "marker_start", "marker_end", "claim_order",
            "sentence", "context_window",
        )
    }


def source_correction_occurrences(
    parse_payload: Mapping[str, Any], target_ref_id: str,
) -> list[dict[str, Any]]:
    """Capture each available old-source citation scope independently.

    Resolved Parse currently stores one edge per claim/reference pair. Its claim
    record carries the parser marker group and exact marker span. Those fields,
    plus the edge role and the ordinal among otherwise identical occurrences,
    form the occurrence identity; claim_id alone is deliberately insufficient.
    The position in the whole stream is not part of it: a later review answer
    that resolves an earlier unresolved citation removes that citation from
    the stream and must not re-identify the occurrences after it.
    """
    claims = {
        row.get("claim_id"): row
        for row in parse_payload.get("claims", ())
        if isinstance(row, Mapping) and isinstance(row.get("claim_id"), str)
    }
    rows: list[dict[str, Any]] = []
    duplicates: dict[str, int] = {}

    for citation in parse_payload.get("citations", ()):
        if not isinstance(citation, Mapping):
            continue
        claim_id = citation.get("claim_id")
        candidate_ids = citation.get("candidate_ref_ids") or ()
        unresolved_for_target = (
            not citation.get("ref_id") and target_ref_id in candidate_ids
        )
        if citation.get("ref_id") != target_ref_id and not unresolved_for_target:
            continue
        claim = claims.get(claim_id)
        provenance = citation.get("provenance")
        role = (
            "unresolved_citation" if unresolved_for_target else
            "link_silent" if claim_id is None and provenance == "link_silent_resolved" else
            "claim_citation" if claim_id is not None else
            "link_silent"
        )
        evidence = {
            **_claim_evidence(claim),
            "citation_marker": citation.get("marker_raw"),
            "citation_provenance": provenance,
            "unresolved_occurrence_id": citation.get("occurrence_id"),
            "candidate_ref_ids": list(candidate_ids),
        }
        rows.append(_occurrence_row(
            target_ref_id=target_ref_id,
            role=role,
            claim_id=claim_id if isinstance(claim_id, str) else None,
            marker_raw=citation.get("marker_raw"),
            order=len(rows),
            duplicates=duplicates,
            evidence=evidence,
        ))

    for table_order, citation in enumerate(parse_payload.get("table_only_citations", ())):
        if not isinstance(citation, Mapping) or citation.get("ref_id") != target_ref_id:
            continue
        rows.append(_occurrence_row(
            target_ref_id=target_ref_id,
            role="table_citation",
            claim_id=None,
            marker_raw=citation.get("marker_raw"),
            order=len(rows),
            duplicates=duplicates,
            evidence={
                "citation_provenance": citation.get("provenance"),
                "table_order": table_order,
            },
        ))

    return rows


def _occurrence_row(
    *, target_ref_id: str, role: str, claim_id: str | None,
    marker_raw: object, order: int, duplicates: dict[str, int],
    evidence: dict[str, Any],
) -> dict[str, Any]:
    clean_marker = marker_raw if type(marker_raw) is str and "\0" not in marker_raw else None
    material = {
        "target_ref_id": target_ref_id,
        "role": role,
        "claim_id": claim_id,
        "marker_raw": clean_marker,
        "evidence": evidence,
    }
    # Identical markers in one scope are still separate evidence: only they
    # are told apart by their ordinal among themselves.
    key = sha256_json(material)
    material["duplicate_order"] = duplicates.get(key, 0)
    duplicates[key] = material["duplicate_order"] + 1
    return {
        "occurrence_id": sha256_json(material),
        "target_ref_id": target_ref_id,
        "role": role,
        "claim_id": claim_id,
        "marker_raw": clean_marker,
        "claim_scope": evidence.get("claim_scope"),
        "marker_group_index": evidence.get("marker_group_index"),
        "marker_start": evidence.get("marker_start"),
        "marker_end": evidence.get("marker_end"),
        "occurrence_order": order,
        "evidence": evidence,
    }


def correction_text_provenance(
    original_text: str, source_text: str,
) -> tuple[str, int | None, int | None]:
    """Return truthful original-slice provenance when one exact span exists."""
    start = original_text.find(source_text)
    if start < 0 or original_text.find(source_text, start + 1) >= 0:
        return "manual", None, None
    return "original_slice", start, start + len(source_text)


def deterministic_child_match(
    occurrence: Mapping[str, Any], source_texts: Sequence[str],
) -> tuple[int | None, str | None]:
    """Match a single explicit identifier in the marker to one parsed child."""
    from core.app.library.metadata import _canonical
    from core.parse.parsing_common import _make_reference

    marker = occurrence.get("marker_raw")
    evidence = occurrence.get("evidence")
    if not marker and isinstance(evidence, Mapping):
        marker = evidence.get("marker_raw")
    if not isinstance(marker, str):
        return None, None
    marker = marker.strip()
    if len(marker) >= 2 and (marker[0], marker[-1]) in {("(", ")"), ("[", "]"), ("{", "}")}:
        marker = marker[1:-1].strip()
    patterns = {
        "doi": r"(?:(?:doi\s*:\s*)|(?:https?://(?:dx\.)?doi\.org/))?10\.\d{4,9}/[^\s,;]+",
        "pmid": r"PMID\s*:?\s*\d+",
        "isbn": r"ISBN\s*:?\s*[0-9Xx][0-9Xx -]*",
    }
    schemes = [scheme for scheme, pattern in patterns.items() if re.fullmatch(pattern, marker, re.IGNORECASE)]
    if len(schemes) != 1:
        return None, None
    scheme = schemes[0]
    target = _canonical(scheme, _make_reference(1, marker).get(scheme))
    if target is None:
        return None, None
    parsed = [_make_reference(index + 1, text) for index, text in enumerate(source_texts)]
    values = [_canonical(scheme, row.get(scheme)) for row in parsed]
    if scheme == "isbn":
        # ISBNs identify editions, not individual chapters. Unknown/shared
        # ISBNs or any chapter/edition locator do not prove a unique work.
        if (any(value is None for value in values) or len(set(values)) != len(values)
                or any(re.search(r"\b(?:chapters?|chap\.?|ch\.|capitolo|edition|ed\.)\b", text, re.IGNORECASE)
                       for text in source_texts)
                or any(row.get("source_type") != "book" for row in parsed)):
            return None, None
    matches = [index for index, value in enumerate(values) if value == target]
    return (matches[0], f"explicit_marker_{scheme}") if len(matches) == 1 else (None, None)


def source_correction_snapshot(
    *, run_id: str, target_ref_id: str, target_text: str,
    parent_revision_id: str | None, occurrences: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build the base snapshot bound into a correction request."""
    return {
        "schema": "callimachus.source-correction-target.v1",
        "run_id": run_id,
        "target_ref_id": target_ref_id,
        "target_text_sha256": hashlib.sha256(target_text.encode("utf-8")).hexdigest(),
        "parent_revision_id": parent_revision_id,
        "occurrences": [dict(row) for row in occurrences],
    }


def report_unresolved_corrections(parse_payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Project unresolved correction occurrences against the current source inventory."""
    refs = {row.get("id") for row in parse_payload.get("references", ())}
    claims = {row.get("id"): row for row in parse_payload.get("claims", ())}
    children = {
        row["target_ref_id"]: [child["child_ref_id"] for child in row["children"]]
        for row in parse_payload.get("source_corrections", ())
    }

    def current_refs(ref_id: str, seen: frozenset[str]) -> list[str]:
        if ref_id in refs:
            return [ref_id]
        if ref_id in seen or ref_id not in children:
            raise ValueError("unresolved source correction has invalid candidate provenance")
        return [leaf for child in children[ref_id] for leaf in current_refs(child, seen | {ref_id})]

    result = []
    for occurrence in parse_payload.get("source_correction_unresolved", ()):
        role = occurrence["role"]
        status = occurrence["status"]
        if role not in {"claim_citation", "unresolved_citation", "link_silent", "table_citation"} or status not in {"left_unresolved", "needs_confirmation"}:
            raise ValueError("unresolved source correction has invalid role or status")
        claim_id = occurrence.get("claim_id")
        marker = occurrence.get("marker_raw") or (claims.get(claim_id) or {}).get("marker_raw")
        candidates = list(dict.fromkeys(
            leaf for ref_id in occurrence["candidate_ref_ids"] for leaf in current_refs(ref_id, frozenset())
        ))
        if not candidates:
            raise ValueError("unresolved source correction has no current candidates")
        result.append({
            "correction_id": occurrence["correction_id"], "occurrence_id": occurrence["occurrence_id"],
            "claim_id": claim_id, "role": role, "marker_raw": marker,
            "status": status, "candidate_ref_ids": candidates,
        })
    return result


def report_citations(parse_payload: Mapping[str, Any], unresolved: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Add only claim-bound unresolved corrections to the report's citation view."""
    citations = [dict(row) for row in parse_payload.get("citations", ())]
    for row in unresolved:
        if row.get("claim_id") is not None:
            citations.append({
                "claim_id": row["claim_id"], "ref_id": None, "ref_number": None,
                "marker_raw": row["marker_raw"], "candidate_ref_ids": row["candidate_ref_ids"],
                "source_correction_id": row["correction_id"],
                "source_correction_occurrence_id": row["occurrence_id"],
                "source_correction_status": row["status"],
            })
    return citations


def citation_groups(parse_payload: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Return deterministic citation dependencies for each manuscript claim."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for source, kind in (("citations", "citation"), ("source_correction_unresolved", "unresolved")):
        for row in parse_payload.get(source, ()):
            if not isinstance(row, Mapping) or not isinstance(row.get("claim_id"), str):
                continue
            member = {
                "kind": kind, "ref_id": row.get("ref_id"),
                "marker_raw": row.get("marker_raw"),
                "role": row.get("citation_role") or row.get("role"),
                "candidate_ref_ids": sorted(row.get("candidate_ref_ids") or ()),
            }
            groups.setdefault(row["claim_id"], []).append(member)
    for items in groups.values():
        items.sort(key=canonical_json)
    return groups
