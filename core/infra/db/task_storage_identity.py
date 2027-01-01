# core/infra/db/task_storage_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source identity, attestation snapshot and source asset readers for task storage."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping

from core.infra.db.task_storage_values import JsonDict, _nonempty_text, _sha256


_FETCH_REFERENCE_FIELDS = (
    "ref_number", "raw_entry", "title", "doi", "pmid", "url", "isbn",
    "year", "source_type", "source_kind", "indexability",
    "source_type_confidence",
)


class SourceAssetChanged(ValueError):
    """A run-local source file no longer matches the copy its ledger recorded."""

    def __init__(self, reason: str, stored_path: str):
        super().__init__(reason)
        self.reason = reason
        self.stored_path = stored_path


class SourceAssetIntegrityError(RuntimeError):
    """A task cannot be read because its run-local source file changed on disk.

    Nothing may be judged or shown from the changed file, so every reader of
    the task stops; the operator restores the file or starts a fresh child run.
    """

    def __init__(self, reason: str, *, ref_id: str, stored_path: str):
        self.reason = reason
        self.ref_id = ref_id
        self.stored_path = stored_path
        super().__init__(
            f"the stored source text {stored_path} (reference {ref_id}) no longer "
            f"matches the copy recorded in this run ({reason}); nothing was judged "
            "on it. Restore the original file and resume, or start a child run "
            "with --fresh-start to fetch the source again."
        )


def manual_review_reference_text(conn: sqlite3.Connection, ref_id: str) -> str | None:
    """Read original or immutable corrected text for a review target."""
    row = conn.execute("SELECT raw_entry FROM reference_entries WHERE ref_id=?", (ref_id,)).fetchone()
    if row is not None:
        return row[0]
    row = conn.execute(
        "SELECT source_text,source_sha256 FROM source_correction_children WHERE child_ref_id=?",
        (ref_id,),
    ).fetchone()
    if row is None:
        return None
    if hashlib.sha256(row[0].encode("utf-8")).hexdigest() != row[1]:
        raise ValueError("corrected source review text does not match its immutable hash")
    return row[0]


def manual_review_correction_binding(conn: sqlite3.Connection, candidates: list[dict]) -> str:
    """Add immutable child text hashes to successor input, preserving old hashes."""
    bindings = []
    for item in candidates:
        if item["origin"] != "source_correction":
            continue
        text = manual_review_reference_text(conn, item["id"])
        if text is None or conn.execute(
            "SELECT 1 FROM source_correction_children WHERE child_ref_id=?", (item["id"],),
        ).fetchone() is None:
            raise ValueError("corrected source review candidate is unavailable")
        bindings.append({"ref_id": item["id"], "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()})
    return json.dumps(bindings, sort_keys=True, separators=(",", ":")) if bindings else ""


def _source_identity_attestation_snapshot(
    conn: sqlite3.Connection, ref_id: str, source_text_id: str, *,
    effective_reference: Mapping[str, Any] | None = None,
) -> JsonDict:
    """Closed, non-secret attestation target reconstructed from authoritative rows."""
    reference = _operational_reference(conn, ref_id, _FETCH_REFERENCE_FIELDS)
    source = conn.execute(
        """
        SELECT source_text_id,ref_id,sha256,tier,identity_key,origin,mapping,
               match_signal,match_score,identity_status,identity_note,
               content_version,provenance_relation,supplied_by,supplied_via,
               accepted_identity_warnings
        FROM source_texts WHERE source_text_id=?
        """,
        (source_text_id,),
    ).fetchone()
    if source is None or source["ref_id"] != ref_id:
        raise ValueError(
            "attestation source is unavailable or belongs to another reference"
        )
    resolve = conn.execute(
        """
        SELECT status,matched_title,reference_status_tag,fabrication_risk,
               retracted,resolution_basis,reason,tag_reason,
               resolved_identifier_type,resolved_identifier_value,
               resolved_identifier_validated_via,via,
               coordinate_identity_proof_present
        FROM resolve_results WHERE ref_id=?
        """,
        (ref_id,),
    ).fetchone()
    if resolve is None:
        raise ValueError("attestation Resolve identity is unavailable")
    profile = _resolve_evidence_profile(conn, ref_id)
    context_conflict = conn.execute(
        """
        SELECT 1 FROM resolve_fulltext_links
        WHERE ref_id=? AND identity_context_conflict=1
        """,
        (ref_id,),
    ).fetchone() is not None
    identity = {
        **{
            key: resolve[key]
            for key in (
                "status", "matched_title", "reference_status_tag",
                "fabrication_risk", "retracted", "resolution_basis",
                "reason", "tag_reason", "resolved_identifier_type",
                "resolved_identifier_value",
                "resolved_identifier_validated_via",
            )
        },
        # Resolve stores these values as relational scalar fields.  Identity
        # admission consumes the canonical identifier object, so reconstruct it
        # at this persistence boundary instead of making a task consumer depend
        # on one representation or the other.
        "resolved_identifier": {
            "type": resolve["resolved_identifier_type"],
            "value": resolve["resolved_identifier_value"],
            "validated_via": resolve["resolved_identifier_validated_via"],
        },
        "metadata_match": (
            None if profile is None else profile.get("metadata_match")
        ),
        "evidence_profile": profile,
        "identity_context_conflict": context_conflict,
    }
    if conn.execute(
        "SELECT 1 FROM resolve_attempt_provider_details WHERE ref_id=? AND retracted=1 LIMIT 1",
        (ref_id,),
    ).fetchone() is not None:
        from core.resolve.retraction_signals import retraction_unverifiable
        from .resolve_attempt_storage import read_resolve_attempts

        # The snapshot carries no attempts: derive the fact from the stored
        # attempts the report reads, and state it only when true so the
        # snapshot of every other reference is unchanged.
        attempts = read_resolve_attempts(conn, ref_id) or []
        if retraction_unverifiable({**identity, "via": resolve["via"], "attempts": attempts}):
            identity["retraction_flag_withheld"] = True
    alias_binding = _resolve_title_alias_binding(conn, ref_id, resolve)
    if alias_binding is not None:
        identity.update(alias_binding)
    from .coordinate_identity_proof_storage import (
        read_resolve_coordinate_identity_proof_record,
    )
    selected_identifier = identity["resolved_identifier"]
    proof, proof_roles = read_resolve_coordinate_identity_proof_record(
        conn,
        ref_id,
        reference=(
            dict(effective_reference)
            if isinstance(effective_reference, Mapping) else None
        ),
        selected_identifier=selected_identifier,
    )
    if proof is not None:
        identity["coordinate_identity_proof"] = proof
        if "evidence_profile" in proof_roles:
            if not isinstance(profile, dict):
                raise RuntimeError(
                    "selected coordinate proof evidence-profile carrier is missing"
                )
            profile = dict(profile)
            profile["coordinate_identity_proof"] = proof
            identity["evidence_profile"] = profile
        if not isinstance(effective_reference, Mapping):
            raise RuntimeError(
                "selected coordinate proof requires the current effective Parse reference"
            )
        reference = dict(reference)
        for field in _FETCH_REFERENCE_FIELDS:
            if field in effective_reference:
                reference[field] = effective_reference[field]
        reference["bibliographic_parse"] = effective_reference.get(
            "bibliographic_parse",
        )
        reference["cited_coordinates"] = [
            dict(item) for item in (effective_reference.get("cited_coordinates") or ())
            if isinstance(item, Mapping)
        ]
    source_identity = {
        key: source[key]
        for key in (
            "identity_key", "origin", "mapping", "match_signal",
            "match_score", "identity_status", "identity_note",
            "content_version", "provenance_relation", "supplied_by",
            "supplied_via",
        )
    }
    if source["accepted_identity_warnings"] is not None:
        # Only present when the user accepted warnings, so other targets keep their hash.
        source_identity["accepted_identity_warnings"] = source["accepted_identity_warnings"]
    return {
        "ref_id": ref_id,
        "ref_number": reference["ref_number"],
        "reference": reference,
        "source_text_id": source["source_text_id"],
        "source_text_sha256": source["sha256"],
        "source_tier": source["tier"],
        "source_identity": source_identity,
        "resolve_identity": identity,
    }


def _source_identity_attestation_sha(snapshot: JsonDict) -> str:
    encoded = json.dumps(
        snapshot, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _operational_reference(
    conn: sqlite3.Connection, ref_id: str, fields: tuple[str, ...],
) -> JsonDict:
    """Return the current snapshot for an operational ID.

    Raw Parse rows carry the applied manual identity correction (title/DOI
    overlay), exactly as the effective Parse projection that emits Fetch work
    does; manual splits and source corrections are immutable child snapshots.
    """
    row = conn.execute(
        """
        SELECT o.provenance_kind,o.ref_number,
               r.raw_entry,r.title,r.doi,r.pmid,r.url,r.isbn,r.year,
               r.source_type,r.source_kind,r.indexability,r.source_type_confidence,
               s.source_text,c.source_text AS corrected_text,
               i.title_present,i.title AS override_title,
               i.doi_present,i.doi AS override_doi
        FROM operational_references o
        LEFT JOIN reference_entries r ON r.ref_id=o.ref_id
        LEFT JOIN manual_footnote_source_override_sources s ON s.source_ref_id=o.ref_id
        LEFT JOIN source_correction_children c ON c.child_ref_id=o.ref_id
        LEFT JOIN manual_reference_identity_overrides i ON i.ref_id=o.ref_id
        WHERE o.ref_id=?
        """,
        (ref_id,),
    ).fetchone()
    if row is None:
        raise ValueError("task reference is unavailable")
    if row["provenance_kind"] == "raw_parse":
        if row["raw_entry"] is None or row["source_text"] is not None:
            raise RuntimeError("raw operational reference snapshot is inconsistent")
        snapshot = {field: row[field] for field in _FETCH_REFERENCE_FIELDS}
        if row["title_present"]:
            snapshot["title"] = row["override_title"]
        if row["doi_present"]:
            snapshot["doi"] = row["override_doi"]
    elif row["provenance_kind"] == "manual_footnote_split":
        if row["raw_entry"] is not None or row["source_text"] is None:
            raise RuntimeError("manual split operational reference snapshot is inconsistent")
        snapshot = {
            "ref_number": row["ref_number"], "raw_entry": row["source_text"],
            "title": None, "doi": None, "pmid": None, "url": None,
            "isbn": None, "year": None, "source_type": "unknown",
            "source_kind": "footnote_source", "indexability": "unknown",
            "source_type_confidence": "manual_split",
        }
    elif row["provenance_kind"] == "manual_source_correction":
        if row["raw_entry"] is not None or row["source_text"] is not None or row["corrected_text"] is None:
            raise RuntimeError("corrected operational reference snapshot is inconsistent")
        from core.app.source_corrections.contracts import parse_corrected_source
        snapshot = parse_corrected_source(row["corrected_text"], ref_id=ref_id, ref_number=row["ref_number"])
    else:
        raise RuntimeError("operational reference has an unsupported provenance kind")
    return {field: snapshot[field] for field in fields}


def _metadata_match(conn: sqlite3.Connection, ref_id: str) -> Any:
    # The evidence-profile decoder is already the strict authority for these
    # relations.  Import lazily to avoid a repository-module import cycle.
    from .repository import _read_resolve_evidence_profile

    profile = _read_resolve_evidence_profile(conn, ref_id)
    return None if profile is None else profile.get("metadata_match")


def _resolve_evidence_profile(conn: sqlite3.Connection, ref_id: str) -> Any:
    from .repository import _read_resolve_evidence_profile
    return _read_resolve_evidence_profile(conn, ref_id)


def _resolve_title_alias_binding(
    conn: sqlite3.Connection, ref_id: str, row: Mapping[str, Any],
) -> JsonDict | None:
    from .resolve_title_alias_storage import read_resolve_title_alias_binding

    identifier = None
    if (
        row["resolved_identifier_type"] is not None
        and row["resolved_identifier_value"] is not None
    ):
        identifier = {
            "type": row["resolved_identifier_type"],
            "value": row["resolved_identifier_value"],
            "validated_via": row["resolved_identifier_validated_via"],
        }
    context = {
        "status": row["status"],
        "via": row["via"],
        "reference_status_tag": row["reference_status_tag"],
        "resolved_identifier": identifier,
    }
    binding = read_resolve_title_alias_binding(conn, ref_id, context)
    if binding is None:
        return None
    identifier_rows = list(conn.execute(
        """SELECT ordinal,scheme,value FROM resolve_result_identifiers
           WHERE ref_id=? ORDER BY ordinal""",
        (ref_id,),
    ))
    binding["resolve_result_identifier_rows"] = [
        {
            "ordinal": int(item["ordinal"]),
            "scheme": item["scheme"],
            "value": item["value"],
        }
        for item in identifier_rows
    ]
    return binding


def _source_identity(conn: sqlite3.Connection, ref_id: str) -> JsonDict:
    row = conn.execute(
        """
        SELECT status,via,reference_status_tag,fabrication_risk,matched_title,
               tag_reason,resolved_identifier_type,resolved_identifier_value,
               resolved_identifier_validated_via
        FROM resolve_results WHERE ref_id = ?
        """,
        (ref_id,),
    ).fetchone()
    if row is None:
        raise ValueError("Fetch task Resolve identity is unavailable")
    identity = {
        "reference_status_tag": row["reference_status_tag"],
        "fabrication_risk": row["fabrication_risk"],
        "tag_reason": row["tag_reason"],
        "matched_title": row["matched_title"],
        "metadata_match": _metadata_match(conn, ref_id),
    }
    alias_binding = _resolve_title_alias_binding(conn, ref_id, row)
    if alias_binding is not None:
        identity.update(alias_binding)
    return identity


def _source_reference_is_authorized(
    conn: sqlite3.Connection,
    task_ref_id: str,
    source_ref_id: str,
) -> bool:
    if source_ref_id == task_ref_id:
        return True
    source_reference = conn.execute(
        "SELECT ref_number FROM reference_entries WHERE ref_id = ?", (source_ref_id,),
    ).fetchone()
    resolution = conn.execute(
        "SELECT resolution_basis, via FROM resolve_results WHERE ref_id = ?", (task_ref_id,),
    ).fetchone()
    return (
        source_reference is not None
        and resolution is not None
        and resolution["resolution_basis"] == "cross_reference"
        and resolution["via"] == f"cross_reference:note_{source_reference['ref_number']}"
    )


def _source_asset(
    conn: sqlite3.Connection,
    run_dir: str,
    row: Mapping[str, Any],
    payload: JsonDict,
) -> tuple[Mapping[str, Any], str]:
    source_id = _nonempty_text(payload.get("source_text_id"), "source_text_id", exact=True)
    expected_sha = _sha256(payload.get("source_text_sha256"), "source_text_sha256")
    source = conn.execute(
        "SELECT * FROM source_texts WHERE source_text_id = ?", (source_id,),
    ).fetchone()
    if source is None:
        raise ValueError("ClaimEvidence source identity is unavailable")
    if not _source_reference_is_authorized(conn, row["ref_id"], source["ref_id"]):
        raise ValueError("ClaimEvidence source belongs to another reference")
    expected_sha = _sha256(expected_sha, "source_text_sha256")
    if source["sha256"] != expected_sha:
        raise ValueError("ClaimEvidence source ledger hash mismatch")

    stored_path = source["stored_path"]
    if (
        not isinstance(stored_path, str)
        or not stored_path
        or "\\" in stored_path
        or PurePosixPath(stored_path).is_absolute()
        or PureWindowsPath(stored_path).is_absolute()
        or ".." in PurePosixPath(stored_path).parts
        or PurePosixPath(stored_path).parts[:1] != ("sources",)
    ):
        raise ValueError("ClaimEvidence source path is not run-local")
    root = Path(run_dir).resolve()
    try:
        path = (root / Path(*PurePosixPath(stored_path).parts)).resolve(strict=True)
        path.relative_to(root)
    except (OSError, ValueError) as exc:
        raise SourceAssetChanged("ClaimEvidence source asset is unavailable", stored_path) from exc
    if not path.is_file():
        raise SourceAssetChanged("ClaimEvidence source asset is not a regular file", stored_path)
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise SourceAssetChanged("ClaimEvidence source asset is not strict UTF-8", stored_path) from exc
    if hashlib.sha256(raw).hexdigest() != source["sha256"]:
        raise SourceAssetChanged("ClaimEvidence source asset hash mismatch", stored_path)
    if len(text) != int(source["char_count"]):
        raise SourceAssetChanged("ClaimEvidence source asset length does not match its ledger", stored_path)
    return source, text


def _read_source_text(
    conn: sqlite3.Connection,
    run_dir: str,
    source_text_id: str,
    sha: str,
    expected_ref_id: str,
) -> str:
    source_row = conn.execute(
        "SELECT ref_id FROM source_texts WHERE source_text_id = ?", (source_text_id,),
    ).fetchone()
    if source_row is None:
        raise RuntimeError("typed ClaimEvidence source identity is unavailable")
    if not _source_reference_is_authorized(conn, expected_ref_id, source_row["ref_id"]):
        raise RuntimeError("typed ClaimEvidence source belongs to another reference")
    row = {"ref_id": expected_ref_id}
    try:
        source, text = _source_asset(
            conn,
            run_dir,
            row,
            {"source_text_id": source_text_id, "source_text_sha256": sha},
        )
    except SourceAssetChanged as exc:
        raise SourceAssetIntegrityError(
            exc.reason, ref_id=expected_ref_id, stored_path=exc.stored_path,
        ) from exc
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    if source["source_text_id"] != source_text_id:
        raise RuntimeError("typed ClaimEvidence source binding is inconsistent")
    return text
