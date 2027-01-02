#!/usr/bin/env python3
# core/infra/db/fetch/source_text_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository source text storage and materialization (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import re
import uuid
from typing import Any
from core.infra.db.fetch_traces import normalize_source_flags, replace_source_flags
from core.infra.db.models import SourceTextRecord
from core.infra.db.projections import _source_text_record
from core.infra.db.resolve.arxiv_versions import _arxiv_version_json
from core.infra.db.value_contracts import (
    _clean_text, _validate_identifier, _validate_library_checked_at,
)
from core.infra.db.repository_helpers import _now, _tier_rank_sql, _validated_ref_ids

# Why the cross-run Library did not record a run's text (schema CHECK, same set).
LIBRARY_SKIP_REASONS = frozenset({
    "no_stable_identity", "identity_conflict", "identity_warning_accepted",
})


def _validated_library_state(
    library_checked_at: str | None, library_skip_reason: str | None,
) -> tuple[str | None, str | None]:
    """A Library reuse date and a Library skip reason, checked together."""
    if library_checked_at is not None:
        library_checked_at = _validate_library_checked_at(library_checked_at, "library_checked_at")
    if library_skip_reason is not None and library_skip_reason not in LIBRARY_SKIP_REASONS:
        raise ValueError(f"unsupported library_skip_reason: {library_skip_reason!r}")
    if library_skip_reason is not None and library_checked_at is not None:
        raise ValueError("a Library reuse has no Library skip reason")
    return library_checked_at, library_skip_reason


def _validated_user_supplied_at(
    library_checked_at: str | None, library_user_supplied_at: str | None,
) -> str | None:
    """When the user supplied a Library-reused text; only a reused row has one."""
    if library_user_supplied_at is None:
        return None
    if library_checked_at is None:
        raise ValueError("library_user_supplied_at requires a Library-reused source text")
    return _validate_library_checked_at(library_user_supplied_at, "library_user_supplied_at")

JsonDict = dict[str, Any]


def _validated_accepted_warnings(value: str | None, identity_status: str | None) -> str | None:
    """Accepted identity warnings: canonical closed codes, only on a user-attested text."""
    if value is None:
        return None
    from core.fetch.admission import identity_warnings

    if not isinstance(value, str) or identity_status != "operator_attested":
        raise ValueError("accepted identity warnings need a user-attested source text")
    codes = identity_warnings.validated(value.split(","))
    if not codes or ",".join(codes) != value:
        raise ValueError(f"unsupported accepted_identity_warnings: {value!r}")
    return value


def store_source_text(
    repo,
    *,
    source_text_id: str,
    ref_id: str,
    identity_key: str,
    tier: str,
    origin: str,
    stored_path: str,
    sha256: str,
    char_count: int,
    source_ref: str | None = None,
    mapping: str | None = None,
    match_signal: str | None = None,
    match_score: float | None = None,
    identity_status: str | None = None,
    identity_note: str | None = None,
    content_version: str | None = None,
    provenance_relation: str | None = None,
    supplied_by: str | None = None,
    supplied_via: str | None = None,
    file_format: str | None = None,
    extraction_flags: list[str] | None = None,
    extraction_method: str | None = None,
    arxiv_version: JsonDict | None = None,
    library_checked_at: str | None = None,
    library_skip_reason: str | None = None,
    library_user_supplied_at: str | None = None,
    ) -> None:
    source_text_id = _validate_identifier("source_text_id", source_text_id)
    ref_id = _validate_identifier("ref_id", ref_id)
    arxiv_version_json = _arxiv_version_json(arxiv_version)
    library_checked_at, library_skip_reason = _validated_library_state(
        library_checked_at, library_skip_reason)
    library_user_supplied_at = _validated_user_supplied_at(
        library_checked_at, library_user_supplied_at)
    now = _now()
    with repo._write_transaction():
        repo._conn.execute(
            """
                DELETE FROM source_texts
                WHERE ref_id = ? AND tier = ? AND origin = ?
                """,
            (ref_id, tier, origin),
        )
        repo._conn.execute(
            """
                INSERT INTO source_texts(
                  source_text_id, ref_id, identity_key, tier, origin, stored_path, sha256,
                  char_count, source_ref, mapping, match_signal, match_score,
                  identity_status, identity_note, content_version, provenance_relation,
                  supplied_by, supplied_via, file_format, extraction_method, arxiv_version_json,
                  library_reused, library_checked_at, library_skip_reason,
                  library_user_supplied_at, recorded_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
            (
                source_text_id,
                ref_id,
                _clean_text(identity_key) or "",
                _clean_text(tier) or "",
                _clean_text(origin) or "",
                _clean_text(stored_path) or "",
                _clean_text(sha256) or "",
                char_count,
                _clean_text(source_ref),
                _clean_text(mapping),
                _clean_text(match_signal),
                match_score,
                _clean_text(identity_status),
                _clean_text(identity_note),
                _clean_text(content_version),
                _clean_text(provenance_relation),
                _clean_text(supplied_by),
                _clean_text(supplied_via),
                _clean_text(file_format),
                _clean_text(extraction_method),
                arxiv_version_json,
                int(library_checked_at is not None),
                library_checked_at,
                library_skip_reason,
                library_user_supplied_at,
                now,
            ),
        )
        replace_source_flags(repo._conn, source_text_id, extraction_flags)
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def prepare_source_text_materialization(repo, *, source_text_id: str, ref_id: str,
    identity_key: str, tier: str, origin: str, stored_path: str, sha256: str,
    char_count: int, source_ref: str | None = None, mapping: str | None = None,
    match_signal: str | None = None, match_score: float | None = None,
    identity_status: str | None = None, identity_note: str | None = None,
    content_version: str | None = None, provenance_relation: str | None = None,
    supplied_by: str | None = None, supplied_via: str | None = None,
    file_format: str | None = None, extraction_flags: list[str] | None = None,
    extraction_method: str | None = None,
    arxiv_version: JsonDict | None = None,
    library_checked_at: str | None = None,
    library_user_supplied_at: str | None = None,
    library_skip_reason: str | None = None,
    accepted_identity_warnings: str | None = None) -> str:
    """Persist the exact source row before publishing its run-local asset.

    A Library refusal raised after registration is added to the registered
    row by record_library_skip_reason; nothing else changes it."""
    source_text_id = _validate_identifier("source_text_id", source_text_id)
    ref_id = _validate_identifier("ref_id", ref_id)
    if type(char_count) is not int or char_count < 0:
        raise ValueError("source text char_count must be a non-negative integer")
    sha256 = _clean_text(sha256) or ""
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ValueError("source text sha256 must be a lowercase SHA-256 hex digest")
    repo._materialization_path(_clean_text(stored_path) or "")
    flags = normalize_source_flags(extraction_flags)
    arxiv_version_json = _arxiv_version_json(arxiv_version)
    library_checked_at, library_skip_reason = _validated_library_state(
        library_checked_at, library_skip_reason)
    library_user_supplied_at = _validated_user_supplied_at(
        library_checked_at, library_user_supplied_at)
    accepted_identity_warnings = _validated_accepted_warnings(
        accepted_identity_warnings, identity_status)
    intent_id = "intent-" + uuid.uuid4().hex
    now = _now()
    with repo._write_transaction():
        repo._conn.execute(
            """INSERT INTO source_text_materialization_intents(
                intent_id,source_text_id,ref_id,identity_key,tier,origin,stored_path,sha256,char_count,
                source_ref,mapping,match_signal,match_score,identity_status,identity_note,content_version,
                provenance_relation,supplied_by,supplied_via,file_format,extraction_method,arxiv_version_json,
                library_reused,library_checked_at,library_user_supplied_at,library_skip_reason,
                accepted_identity_warnings,prepared_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (intent_id, source_text_id, ref_id, _clean_text(identity_key) or "",
             _clean_text(tier) or "", _clean_text(origin) or "", _clean_text(stored_path) or "",
             sha256, char_count, _clean_text(source_ref), _clean_text(mapping), _clean_text(match_signal),
             match_score, _clean_text(identity_status), _clean_text(identity_note), _clean_text(content_version),
             _clean_text(provenance_relation), _clean_text(supplied_by), _clean_text(supplied_via),
             _clean_text(file_format), _clean_text(extraction_method), arxiv_version_json,
             int(library_checked_at is not None), library_checked_at,
             library_user_supplied_at, library_skip_reason, accepted_identity_warnings, now),
        )
        repo._conn.execute(
            "INSERT INTO source_text_materialization_intent_flag_states(intent_id,is_null,flag_count) VALUES(?,?,?)",
            (intent_id, int(flags is None), 0 if flags is None else len(flags)),
        )
        for flag in flags or []:
            repo._conn.execute(
                "INSERT INTO source_text_materialization_intent_flags(intent_id,flag) VALUES(?,?)",
                (intent_id, flag),
            )
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))
    return intent_id


def record_library_skip_reason(repo, source_text_id: str, library_skip_reason: str) -> None:
    """Record why the Library refused a run's registered text, after the fact.

    The Library write follows the run's registration, so a refusal it raises
    is recorded on the registered row. Only a row with no reason yet and no
    Library reuse takes one; any other row fails closed.
    """
    source_text_id = _validate_identifier("source_text_id", source_text_id)
    _checked_at, library_skip_reason = _validated_library_state(None, library_skip_reason)
    if library_skip_reason is None:
        raise ValueError("a Library skip reason is required")
    now = _now()
    with repo._write_transaction():
        updated = repo._conn.execute(
            """UPDATE source_texts SET library_skip_reason=?
                WHERE source_text_id=? AND library_reused=0 AND library_skip_reason IS NULL""",
            (library_skip_reason, source_text_id),
        ).rowcount
        if updated != 1:
            raise RuntimeError(
                f"source text {source_text_id} cannot record a Library skip reason")
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def reconcile_source_text_materializations(repo) -> int:
    """Finalize only explicitly prepared source assets; never scan filenames."""
    rows = repo._conn.execute(
        """SELECT i.* FROM source_text_materialization_intents i
            LEFT JOIN source_text_materialization_outcomes o ON o.intent_id=i.intent_id
            WHERE o.intent_id IS NULL ORDER BY i.prepared_at, i.intent_id"""
    ).fetchall()
    for row in rows:
        repo._finalize_source_text_materialization(row)
    repo._invalidate_invalid_materialized_source_texts()
    return len(rows)


def finalize_source_text_materialization(repo, intent_id: str) -> str:
    """Finalize one prepared asset and return its durable terminal outcome."""
    intent_id = _validate_identifier("materialization intent", intent_id)
    row = repo._conn.execute(
        "SELECT * FROM source_text_materialization_intents WHERE intent_id=?",
        (intent_id,),
    ).fetchone()
    if row is None:
        raise RuntimeError("source text materialization intent is missing")
    return repo._finalize_source_text_materialization(row)


def _invalidate_invalid_materialized_source_texts(repo) -> None:
    """Remove only current materialized sources whose current asset is invalid."""
    rows = repo._conn.execute(
        """SELECT st.* FROM source_texts st WHERE EXISTS (
              SELECT 1 FROM source_text_materialization_intents i
              JOIN source_text_materialization_outcomes o ON o.intent_id=i.intent_id
              WHERE o.outcome='registered' AND i.source_text_id=st.source_text_id
                AND i.ref_id=st.ref_id AND i.tier=st.tier AND i.origin=st.origin
                AND i.stored_path=st.stored_path AND i.sha256=st.sha256
                AND i.char_count=st.char_count
                AND i.arxiv_version_json IS st.arxiv_version_json
            ) ORDER BY st.source_text_id"""
    ).fetchall()
    for row in rows:
        repo._invalidate_materialized_source_text(row)


def dropped_source_texts(repo) -> dict[str, dict[str, str]]:
    """Texts discarded because their file changed or vanished, and not replaced.

    A reference is listed only while it has no current text of the same or a
    better tier, so a text fetched again leaves nothing to report.
    """
    rows = repo._conn.execute(
        f"""
            SELECT gone.ref_id, gone.tier, gone.reason
            FROM source_text_materialization_invalidations gone
            WHERE NOT EXISTS (
                SELECT 1 FROM source_texts st
                WHERE st.ref_id = gone.ref_id
                  AND {_tier_rank_sql('st.tier')} >= {_tier_rank_sql('gone.tier')}
            )
            ORDER BY {_tier_rank_sql('gone.tier')}, gone.invalidation_id
            """
    ).fetchall()
    # The best tier lost wins, and its latest loss.
    return {
        str(row["ref_id"]): {"tier": str(row["tier"]), "reason": str(row["reason"])}
        for row in rows
    }


def list_source_texts(repo, ref_id: str | None = None) -> list[SourceTextRecord]:
    params: list[Any] = []
    where = ""
    if ref_id is not None:
        where = "WHERE st.ref_id = ?"
        params.append(ref_id)
    rows = repo._conn.execute(
        f"""
            SELECT st.*
            FROM source_texts st
                JOIN operational_references re ON re.ref_id = st.ref_id
            {where}
            ORDER BY re.ref_number, {_tier_rank_sql('st.tier')} DESC, st.recorded_at DESC, st.source_text_id
            """,
        params,
    ).fetchall()
    return [
        _source_text_record(row, repo._conn)
        for row in rows
    ]


def list_source_texts_for_refs(
    repo, ref_ids: list[str],
) -> list[SourceTextRecord]:
    """Return source records only for the supplied reference page."""
    ref_ids = _validated_ref_ids(ref_ids)
    if not ref_ids:
        return []
    placeholders = ",".join("?" for _ in ref_ids)
    rows = repo._conn.execute(
        f"""
            SELECT st.*
            FROM source_texts st
                JOIN operational_references re ON re.ref_id = st.ref_id
            WHERE st.ref_id IN ({placeholders})
            ORDER BY re.ref_number, {_tier_rank_sql('st.tier')} DESC,
                     st.recorded_at DESC, st.source_text_id
            """,
        ref_ids,
    ).fetchall()
    return [_source_text_record(row, repo._conn) for row in rows]


def get_source_text(repo, source_text_id: str) -> SourceTextRecord | None:
    source_text_id = _validate_identifier("source_text_id", source_text_id)
    row = repo._conn.execute(
        "SELECT * FROM source_texts WHERE source_text_id = ?",
        (source_text_id,),
    ).fetchone()
    return (
        None
        if row is None
        else _source_text_record(row, repo._conn)
    )


def get_best_source_text(repo, ref_id: str) -> SourceTextRecord | None:
    row = repo._conn.execute(
        f"""
            SELECT st.*
            FROM source_texts st
            WHERE st.ref_id = ?
            ORDER BY {_tier_rank_sql('st.tier')} DESC, st.recorded_at DESC, st.source_text_id DESC
            LIMIT 1
            """,
        (ref_id,),
    ).fetchone()
    return (
        None
        if row is None
        else _source_text_record(row, repo._conn)
    )


def source_text_exists(repo, ref_id: str, *, tier: str | None = None) -> bool:
    if tier is None:
        row = repo._conn.execute(
            "SELECT 1 FROM source_texts WHERE ref_id = ? LIMIT 1",
            (ref_id,),
        ).fetchone()
    else:
        row = repo._conn.execute(
            "SELECT 1 FROM source_texts WHERE ref_id = ? AND tier = ? LIMIT 1",
            (ref_id, tier),
    ).fetchone()
    return row is not None


def delete_source_texts(
    repo,
    ref_id: str,
    *,
    tier: str | None = None,
    origin: str | None = None,
    source_ref: str | None = None,
) -> list[SourceTextRecord]:
    ref_id = _validate_identifier("ref_id", ref_id)
    clauses = ["ref_id = ?"]
    params: list[Any] = [ref_id]
    if tier is not None:
        clauses.append("tier = ?")
        params.append(_clean_text(tier) or "")
    if origin is not None:
        clauses.append("origin = ?")
        params.append(_clean_text(origin) or "")
    if source_ref is not None:
        clauses.append("source_ref = ?")
        params.append(_clean_text(source_ref) or "")
    where = " AND ".join(clauses)
    rows = repo._conn.execute(
        f"SELECT * FROM source_texts WHERE {where} ORDER BY recorded_at DESC, source_text_id DESC",
        params,
    ).fetchall()
    deleted = [
        _source_text_record(row, repo._conn)
        for row in rows
    ]
    if not deleted:
        return []
    now = _now()
    with repo._write_transaction():
        repo._conn.execute(f"DELETE FROM source_texts WHERE {where}", params)
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))
    return deleted


def source_manifest_payload(repo) -> JsonDict:
    ref_numbers = {
        row["ref_id"]: row["ref_number"]
        for row in repo._conn.execute(
            "SELECT ref_id,ref_number FROM operational_references"
        )
    }
    entries = []
    for row in repo.list_source_texts():
        entry = {
            "source_text_id": row.source_text_id,
            "ref_id": row.ref_id,
            "ref_number": ref_numbers.get(row.ref_id),
            "tier": row.tier,
            "origin": row.origin,
            "stored_as": row.stored_path.replace("\\", "/").removeprefix("sources/"),
            "source_ref": row.source_ref,
            "sha256": row.sha256,
            "char_count": row.char_count,
            "mapping": row.mapping,
            "match_signal": row.match_signal,
            "match_score": row.match_score,
            "recorded_at": row.recorded_at,
        }
        if row.identity_status is not None:
            entry["identity_status"] = row.identity_status
        if row.identity_note is not None:
            entry["identity_note"] = row.identity_note
        if row.content_version is not None:
            entry["content_version"] = row.content_version
        if row.arxiv_version is not None:
            entry["arxiv_version"] = row.arxiv_version
        if row.provenance_relation is not None:
            entry["provenance_relation"] = row.provenance_relation
        if row.supplied_by is not None:
            entry["supplied_by"] = row.supplied_by
        if row.supplied_via is not None:
            entry["supplied_via"] = row.supplied_via
        if row.file_format is not None:
            entry["file_format"] = row.file_format
        if row.extraction_flags:
            entry["extraction_flags"] = row.extraction_flags
        if row.library_checked_at is not None:
            entry["library_reuse"] = True
            entry["library_checked_at"] = row.library_checked_at
            if row.library_user_supplied_at is not None:
                entry["library_user_supplied_at"] = row.library_user_supplied_at
        if row.library_skip_reason is not None:
            entry["library_skip_reason"] = row.library_skip_reason
        if row.accepted_identity_warnings is not None:
            entry["accepted_identity_warnings"] = row.accepted_identity_warnings
        if row.extraction_method is not None:
            entry["extraction_method"] = row.extraction_method
        entries.append(entry)
    return {"entries": entries}
