#!/usr/bin/env python3
# core/infra/db/coordinate_identity_proof_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed typed storage for selected and native-attempt coordinate proofs."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from typing import Any


JsonDict = dict[str, Any]
COORDINATE_IDENTITY_PROOF_FIELD = "coordinate_identity_proof"
COORDINATE_IDENTITY_PROOF_ROLES = (
    "top", "evidence_payload", "evidence_profile",
)
COORDINATE_IDENTITY_PROOF_DDL = """
CREATE TABLE IF NOT EXISTS resolve_coordinate_identity_proofs (
  proof_id INTEGER PRIMARY KEY,
  ref_id TEXT NOT NULL REFERENCES resolve_results(ref_id) ON DELETE CASCADE,
  proof_scope TEXT NOT NULL CHECK(proof_scope IN ('selected','attempt')),
  attempt_order INTEGER,
  bound_attempt_order INTEGER,
  version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version=1),
  basis TEXT NOT NULL CHECK(basis='declared_doi'),
  selected_identifier_type TEXT NOT NULL CHECK(selected_identifier_type='doi'),
  selected_identifier_value TEXT NOT NULL CHECK(length(trim(selected_identifier_value))>0),
  selected_identifier_validated_via TEXT NOT NULL CHECK(length(trim(selected_identifier_validated_via))>0),
  parse_reader TEXT NOT NULL CHECK(length(trim(parse_reader))>0),
  parse_version TEXT NOT NULL CHECK(length(trim(parse_version))>0),
  native_receipt_version INTEGER NOT NULL CHECK(typeof(native_receipt_version)='integer' AND native_receipt_version=2),
  native_requested_doi TEXT NOT NULL CHECK(length(trim(native_requested_doi))>0),
  native_request_url TEXT NOT NULL CHECK(length(trim(native_request_url))>0),
  native_http_status INTEGER NOT NULL CHECK(typeof(native_http_status)='integer' AND native_http_status=200),
  native_response_body TEXT NOT NULL CHECK(typeof(native_response_body)='text' AND length(native_response_body)>0),
  native_response_sha256 TEXT NOT NULL CHECK(length(native_response_sha256)=64 AND native_response_sha256 NOT GLOB '*[^0-9a-f]*'),
  native_source_raw_sha256 TEXT NOT NULL CHECK(length(native_source_raw_sha256)=64 AND native_source_raw_sha256 NOT GLOB '*[^0-9a-f]*'),
  journal_authority_present INTEGER NOT NULL CHECK(journal_authority_present IN (0,1)),
  journal_authority_registry TEXT,
  journal_authority_registry_version TEXT,
  journal_authority_record_id TEXT,
  journal_authority_canonical_title TEXT,
  journal_authority_matched_alias TEXT,
  journal_authority_snapshot_sha256 TEXT,
  journal_authority_registered_issn_count INTEGER NOT NULL CHECK(typeof(journal_authority_registered_issn_count)='integer' AND journal_authority_registered_issn_count>=0),
  journal_authority_candidate_issn_count INTEGER NOT NULL CHECK(typeof(journal_authority_candidate_issn_count)='integer' AND journal_authority_candidate_issn_count>=0),
  witness_count INTEGER NOT NULL CHECK(typeof(witness_count)='integer' AND witness_count>=5),
  projection_role_count INTEGER NOT NULL CHECK(typeof(projection_role_count)='integer' AND projection_role_count>=0),
  proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256)=64 AND proof_sha256 NOT GLOB '*[^0-9a-f]*'),
  FOREIGN KEY(ref_id,attempt_order)
    REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE,
  FOREIGN KEY(ref_id,bound_attempt_order)
    REFERENCES resolve_attempt_provider_details(ref_id,attempt_order) ON DELETE CASCADE,
  CHECK((proof_scope='selected' AND attempt_order IS NULL AND projection_role_count BETWEEN 1 AND 3) OR
        (proof_scope='attempt' AND typeof(attempt_order)='integer' AND attempt_order>=0 AND bound_attempt_order IS NULL AND projection_role_count=0)),
  CHECK((journal_authority_present=0 AND journal_authority_registry IS NULL AND journal_authority_registry_version IS NULL AND journal_authority_record_id IS NULL AND journal_authority_canonical_title IS NULL AND journal_authority_matched_alias IS NULL AND journal_authority_snapshot_sha256 IS NULL AND journal_authority_registered_issn_count=0 AND journal_authority_candidate_issn_count=0) OR
        (journal_authority_present=1 AND journal_authority_registry IS NOT NULL AND journal_authority_registry_version IS NOT NULL AND journal_authority_record_id IS NOT NULL AND journal_authority_canonical_title IS NOT NULL AND journal_authority_matched_alias IS NOT NULL AND journal_authority_snapshot_sha256 IS NOT NULL AND length(journal_authority_snapshot_sha256)=64)),
  CHECK(proof_scope='selected' OR bound_attempt_order IS NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS resolve_coordinate_identity_selected_proof_unique
  ON resolve_coordinate_identity_proofs(ref_id) WHERE proof_scope='selected';
CREATE UNIQUE INDEX IF NOT EXISTS resolve_coordinate_identity_attempt_proof_unique
  ON resolve_coordinate_identity_proofs(ref_id,attempt_order) WHERE proof_scope='attempt';

CREATE TABLE IF NOT EXISTS resolve_coordinate_identity_proof_witnesses (
  proof_id INTEGER NOT NULL REFERENCES resolve_coordinate_identity_proofs(proof_id) ON DELETE CASCADE,
  witness_order INTEGER NOT NULL CHECK(typeof(witness_order)='integer' AND witness_order>=0),
  role TEXT NOT NULL CHECK(role IN ('first_author','year','container','volume','issue','locator')),
  field TEXT NOT NULL CHECK(length(trim(field))>0),
  rule TEXT NOT NULL CHECK(length(trim(rule))>0),
  value_kind TEXT NOT NULL CHECK(value_kind IN ('integer','text')),
  value_integer INTEGER,
  value_text TEXT,
  raw_start INTEGER NOT NULL CHECK(typeof(raw_start)='integer' AND raw_start>=0),
  raw_end INTEGER NOT NULL CHECK(typeof(raw_end)='integer' AND raw_end>raw_start),
  raw_value TEXT NOT NULL CHECK(typeof(raw_value)='text' AND length(raw_value)>0),
  coordinate_present INTEGER NOT NULL CHECK(coordinate_present IN (0,1)),
  coordinate_kind TEXT,
  coordinate_raw_value TEXT,
  coordinate_normalized_value TEXT,
  coordinate_rule_id TEXT,
  coordinate_extractor_version TEXT,
  PRIMARY KEY(proof_id,witness_order),
  UNIQUE(proof_id,role),
  CHECK((value_kind='integer' AND typeof(value_integer)='integer' AND value_text IS NULL AND role='year') OR
        (value_kind='text' AND typeof(value_text)='text' AND value_integer IS NULL AND role!='year')),
  CHECK((role IN ('container','volume','issue','locator') AND coordinate_present=1 AND coordinate_kind IS NOT NULL AND coordinate_raw_value IS NOT NULL AND coordinate_normalized_value IS NOT NULL AND coordinate_rule_id IS NOT NULL AND coordinate_extractor_version IS NOT NULL) OR
        (role IN ('first_author','year') AND coordinate_present=0 AND coordinate_kind IS NULL AND coordinate_raw_value IS NULL AND coordinate_normalized_value IS NULL AND coordinate_rule_id IS NULL AND coordinate_extractor_version IS NULL))
);

CREATE TABLE IF NOT EXISTS resolve_coordinate_identity_proof_roles (
  proof_id INTEGER NOT NULL REFERENCES resolve_coordinate_identity_proofs(proof_id) ON DELETE CASCADE,
  role_order INTEGER NOT NULL CHECK(typeof(role_order)='integer' AND role_order BETWEEN 0 AND 2),
  role TEXT NOT NULL CHECK(role IN ('top','evidence_payload','evidence_profile')),
  PRIMARY KEY(proof_id,role_order),
  UNIQUE(proof_id,role)
);

CREATE TABLE IF NOT EXISTS resolve_coordinate_identity_proof_authority_issns (
  proof_id INTEGER NOT NULL REFERENCES resolve_coordinate_identity_proofs(proof_id) ON DELETE CASCADE,
  list_kind TEXT NOT NULL CHECK(list_kind IN ('registered','candidate')),
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  issn TEXT NOT NULL CHECK(typeof(issn)='text' AND length(trim(issn))>0),
  PRIMARY KEY(proof_id,list_kind,ordinal),
  UNIQUE(proof_id,list_kind,issn)
);
"""

def normalize_coordinate_identity_proof(value: Any) -> JsonDict:
    """Apply the neutral evidence owner's closed static candidate typing."""
    from core.resolve.evidence.coordinate_identity import (
        normalize_coordinate_identity_proof as normalize,
    )

    return normalize(value)


def sanitize_coordinate_identity_proof_boundary(
    value: Any,
    sanitizer: Callable[[Any], Any],
) -> Any:
    """Use generic sanitization while restoring only opaque native receipt bodies."""
    sanitized = sanitizer(value)

    def restore(original: Any, current: Any) -> None:
        if type(original) is list and type(current) is list:
            for left, right in zip(original, current):
                restore(left, right)
            return
        if type(original) is not dict or type(current) is not dict:
            return
        for key, original_item in original.items():
            current_item = current.get(key)
            if key == COORDINATE_IDENTITY_PROOF_FIELD and type(original_item) is dict and type(current_item) is dict:
                current[key] = normalize_coordinate_identity_proof(original_item)
                current_item = current[key]
            elif key == "_crossref_native_work_proof" and type(original_item) is dict and type(current_item) is dict:
                if original_item.get("version") == 2 and type(original_item.get("response_body")) is str:
                    current_item["response_body"] = original_item["response_body"]
            restore(original_item, current_item)

    restore(value, sanitized)
    return sanitized


def normalize_coordinate_identity_proof_carriers(
    value: Mapping[str, Any],
) -> tuple[JsonDict | None, tuple[str, ...]]:
    """Normalize all selected copies and return their recorded projection roles."""
    if not isinstance(value, Mapping):
        raise ValueError("resolve proof carrier must be a mapping")
    carriers: list[tuple[str, Any]] = []
    if value.get(COORDINATE_IDENTITY_PROOF_FIELD) is not None:
        carriers.append(("top", value[COORDINATE_IDENTITY_PROOF_FIELD]))
    evidence_payload = value.get("evidence_payload")
    if isinstance(evidence_payload, Mapping) and evidence_payload.get(COORDINATE_IDENTITY_PROOF_FIELD) is not None:
        carriers.append(("evidence_payload", evidence_payload[COORDINATE_IDENTITY_PROOF_FIELD]))
    evidence_profile = value.get("evidence_profile")
    if isinstance(evidence_profile, Mapping) and evidence_profile.get(COORDINATE_IDENTITY_PROOF_FIELD) is not None:
        carriers.append(("evidence_profile", evidence_profile[COORDINATE_IDENTITY_PROOF_FIELD]))
    if not carriers:
        return None, ()
    normalized = [(role, normalize_coordinate_identity_proof(proof)) for role, proof in carriers]
    proof = normalized[0][1]
    if any(candidate != proof for _, candidate in normalized[1:]):
        raise ValueError("selected coordinate proof projections disagree")
    roles = tuple(role for role in COORDINATE_IDENTITY_PROOF_ROLES if role in {name for name, _ in normalized})
    return proof, roles


def replace_resolve_attempt_coordinate_identity_proofs(
    conn: sqlite3.Connection,
    ref_id: str,
    attempts: Sequence[Mapping[str, Any]] | None,
) -> None:
    """Persist candidate proofs independently for native provider attempts."""
    conn.execute(
        "DELETE FROM resolve_coordinate_identity_proofs WHERE ref_id=? AND proof_scope='attempt'",
        (ref_id,),
    )
    if attempts is None:
        return
    for attempt_order, attempt in enumerate(attempts):
        proof = attempt.get(COORDINATE_IDENTITY_PROOF_FIELD)
        if proof is None:
            continue
        normalized = normalize_coordinate_identity_proof(proof)
        _write_proof(conn, ref_id, normalized, proof_scope="attempt", attempt_order=attempt_order)


def read_resolve_attempt_coordinate_identity_proof(
    conn: sqlite3.Connection,
    ref_id: str,
    attempt_order: int,
) -> JsonDict | None:
    row = conn.execute(
        "SELECT * FROM resolve_coordinate_identity_proofs WHERE ref_id=? AND proof_scope='attempt' AND attempt_order=?",
        (ref_id, attempt_order),
    ).fetchone()
    return None if row is None else _read_proof(conn, row)


def replace_resolve_coordinate_identity_proof(
    conn: sqlite3.Connection,
    ref_id: str,
    proof: Any,
    *,
    projection_roles: Sequence[str] = (),
    reference: Mapping[str, Any] | None = None,
    selected_identifier: Mapping[str, Any] | None = None,
    attempts: Sequence[Mapping[str, Any]] | None = None,
    trace_state: str,
) -> None:
    """Replace one selected proof and keep presence on its authoritative parent."""
    conn.execute(
        "DELETE FROM resolve_coordinate_identity_proofs WHERE ref_id=? AND proof_scope='selected'",
        (ref_id,),
    )
    if proof is None:
        conn.execute(
            "UPDATE resolve_results SET coordinate_identity_proof_present=0 WHERE ref_id=?",
            (ref_id,),
        )
        return
    normalized = normalize_coordinate_identity_proof(proof)
    roles = tuple(role for role in COORDINATE_IDENTITY_PROOF_ROLES if role in set(projection_roles))
    supplied_roles = tuple(projection_roles)
    if not roles or len(roles) != len(supplied_roles):
        raise ValueError("selected coordinate proof projection roles are invalid")
    bound_attempt_order = _validate_selected_binding(
        normalized,
        ref_id=ref_id,
        reference=reference,
        selected_identifier=selected_identifier,
        attempts=attempts,
        trace_state=trace_state,
    )
    _write_proof(
        conn, ref_id, normalized, proof_scope="selected", projection_roles=roles,
        bound_attempt_order=bound_attempt_order,
    )
    proof_id = conn.execute(
        "SELECT proof_id FROM resolve_coordinate_identity_proofs WHERE ref_id=? AND proof_scope='selected'",
        (ref_id,),
    ).fetchone()[0]
    for role_order, role in enumerate(roles):
        conn.execute(
            "INSERT INTO resolve_coordinate_identity_proof_roles(proof_id,role_order,role) VALUES(?,?,?)",
            (proof_id, role_order, role),
        )
    conn.execute(
        "UPDATE resolve_results SET coordinate_identity_proof_present=1 WHERE ref_id=?",
        (ref_id,),
    )


def read_resolve_coordinate_identity_proof(
    conn: sqlite3.Connection,
    ref_id: str,
    *,
    reference: Mapping[str, Any] | None,
    selected_identifier: Mapping[str, Any] | None,
) -> JsonDict | None:
    """Read and replay the selected proof against the actual current source."""
    proof, _roles = _read_selected_proof_record(
        conn, ref_id, reference=reference, selected_identifier=selected_identifier,
    )
    return proof


def read_resolve_coordinate_identity_proof_record(
    conn: sqlite3.Connection,
    ref_id: str,
    *,
    reference: Mapping[str, Any] | None,
    selected_identifier: Mapping[str, Any] | None,
) -> tuple[JsonDict | None, tuple[str, ...]]:
    """Private repository view retaining the original selected carrier roles."""
    return _read_selected_proof_record(
        conn, ref_id, reference=reference, selected_identifier=selected_identifier,
    )


def _read_selected_proof_record(
    conn: sqlite3.Connection,
    ref_id: str,
    *,
    reference: Mapping[str, Any] | None,
    selected_identifier: Mapping[str, Any] | None,
) -> tuple[JsonDict | None, tuple[str, ...]]:
    parent = conn.execute(
        "SELECT coordinate_identity_proof_present FROM resolve_results WHERE ref_id=?",
        (ref_id,),
    ).fetchone()
    if parent is None:
        return None, ()
    present = parent["coordinate_identity_proof_present"]
    if type(present) is not int or present not in (0, 1):
        raise RuntimeError("selected coordinate proof parent presence is invalid")
    row = conn.execute(
        "SELECT * FROM resolve_coordinate_identity_proofs WHERE ref_id=? AND proof_scope='selected'",
        (ref_id,),
    ).fetchone()
    if not present:
        if row is not None:
            raise RuntimeError("absent selected coordinate proof has typed storage")
        return None, ()
    if row is None:
        raise RuntimeError("selected coordinate proof parent requires missing typed storage")
    proof = _read_proof(conn, row)
    role_rows = list(conn.execute(
        "SELECT role_order,role FROM resolve_coordinate_identity_proof_roles WHERE proof_id=? ORDER BY role_order",
        (row["proof_id"],),
    ))
    _dense(role_rows, "role_order", "selected proof projection roles")
    if len(role_rows) != row["projection_role_count"]:
        raise RuntimeError("selected coordinate proof projection role count is inconsistent")
    roles = tuple(item["role"] for item in role_rows)
    if not roles or any(role not in COORDINATE_IDENTITY_PROOF_ROLES for role in roles):
        raise RuntimeError("selected coordinate proof projection roles are invalid")
    if roles != tuple(role for role in COORDINATE_IDENTITY_PROOF_ROLES if role in set(roles)):
        raise RuntimeError("selected coordinate proof projection roles are not in canonical order")
    trace = conn.execute(
        "SELECT state FROM resolve_trace_state WHERE ref_id=?", (ref_id,),
    ).fetchone()
    if trace is None or trace["state"] not in {"produced", "trace_not_produced"}:
        raise RuntimeError("selected coordinate proof has no current Resolve trace state")
    _validate_selected_binding(
        proof,
        ref_id=ref_id,
        reference=reference,
        selected_identifier=selected_identifier,
        attempts=None,
        trace_state=trace["state"],
        bound_attempt_order=row["bound_attempt_order"],
        conn=conn,
    )
    return proof, roles


def _validate_selected_binding(
    proof: JsonDict,
    *,
    ref_id: str,
    reference: Mapping[str, Any] | None,
    selected_identifier: Mapping[str, Any] | None,
    attempts: Sequence[Mapping[str, Any]] | None,
    trace_state: str,
    bound_attempt_order: int | None = None,
    conn: sqlite3.Connection | None = None,
) -> int | None:
    from core.resolve.evidence.coordinate_identity import (
        validate_declared_doi_coordinate_proof,
    )

    if not isinstance(reference, Mapping):
        raise ValueError("selected coordinate proof requires the actual current reference")
    if not isinstance(selected_identifier, Mapping):
        raise ValueError("selected coordinate proof requires the selected identifier summary")
    try:
        valid = validate_declared_doi_coordinate_proof(
            proof, dict(reference), selected_identifier=dict(selected_identifier),
        )
        if valid is not True:
            raise ValueError("selected coordinate proof replay returned false")
    except (TypeError, ValueError) as exc:
        raise ValueError("selected coordinate proof does not replay against its current binding") from exc

    native = proof["native_receipt"]
    receipt_key = (
        native["requested_doi"].casefold(),
        native["response_sha256"],
        native["source_raw_sha256"],
    )
    if trace_state == "trace_not_produced":
        if bound_attempt_order is not None:
            raise RuntimeError("trace-not-produced selected proof has a fabricated attempt binding")
        return None
    if trace_state != "produced":
        raise RuntimeError("selected coordinate proof trace state is invalid")

    from .resolve_attempt_storage import _validate_crossref_native_work_proof

    native = _validate_crossref_native_work_proof(native)
    matches: list[int] = []
    if conn is not None:
        attempt_state = conn.execute(
            "SELECT state,attempt_count FROM resolve_attempt_states WHERE ref_id=?", (ref_id,),
        ).fetchone()
        if attempt_state is None or attempt_state["state"] != "produced":
            raise RuntimeError("fresh selected coordinate proof has no produced attempts")
        rows = conn.execute(
            """SELECT a.attempt_order,p.crossref_native_work_proof_json,
                      p.crossref_native_work_proof_present,p.coordinate_identity_proof_present
               FROM resolve_attempts a JOIN resolve_attempt_provider_details p
                 ON p.ref_id=a.ref_id AND p.attempt_order=a.attempt_order
               WHERE a.ref_id=? AND a.attempt_kind IN ('provider_result','identifier_validation')
               ORDER BY a.attempt_order""",
            (ref_id,),
        ).fetchall()
        for row in rows:
            receipt = _read_native_attempt_receipt(row)
            if receipt is not None and _receipt_key(receipt) == receipt_key:
                try:
                    receipt = _validate_crossref_native_work_proof(receipt)
                except (TypeError, ValueError) as exc:
                    raise RuntimeError("matching native Crossref attempt receipt is malformed") from exc
                if receipt != native:
                    raise RuntimeError("selected coordinate proof receipt differs from its native attempt")
                candidate_present = _boolean(
                    row["coordinate_identity_proof_present"],
                    "native attempt coordinate proof presence",
                )
                candidate = read_resolve_attempt_coordinate_identity_proof(
                    conn, ref_id, int(row["attempt_order"]),
                ) if candidate_present else None
                if not candidate_present or candidate is None:
                    raise RuntimeError("fresh selected coordinate proof has no paired native-attempt proof")
                if candidate != proof:
                    raise RuntimeError("selected proof disagrees with its native attempt proof")
                matches.append(int(row["attempt_order"]))
        selected_order = bound_attempt_order
    else:
        for order, attempt in enumerate(attempts or ()):
            if not isinstance(attempt, Mapping):
                continue
            receipt = attempt.get("_crossref_native_work_proof")
            if isinstance(receipt, Mapping) and _receipt_key(receipt) == receipt_key:
                try:
                    receipt = _validate_crossref_native_work_proof(dict(receipt))
                except (TypeError, ValueError) as exc:
                    raise ValueError("matching native Crossref attempt receipt is malformed") from exc
                if receipt != native:
                    raise ValueError("selected coordinate proof receipt differs from its native attempt")
                candidate = attempt.get(COORDINATE_IDENTITY_PROOF_FIELD)
                if candidate is None:
                    raise ValueError("fresh selected coordinate proof has no paired native-attempt proof")
                if normalize_coordinate_identity_proof(candidate) != proof:
                    raise ValueError("selected proof disagrees with its native attempt proof")
                matches.append(order)
        selected_order = None
    if len(matches) != 1:
        raise ValueError("fresh selected coordinate proof must bind exactly one current native attempt")
    if conn is not None and selected_order is None:
        raise RuntimeError("fresh selected coordinate proof lacks its stored attempt binding")
    if selected_order is not None and selected_order != matches[0]:
        raise RuntimeError("selected coordinate proof attempt binding is inconsistent")
    return matches[0]


def _read_native_attempt_receipt(row: sqlite3.Row) -> JsonDict | None:
    present = row["crossref_native_work_proof_present"]
    value = row["crossref_native_work_proof_json"]
    if type(present) is not int or present not in (0, 1):
        raise RuntimeError("native Crossref attempt receipt presence is invalid")
    if not present:
        if value is not None:
            raise RuntimeError("absent native Crossref attempt receipt has stored JSON")
        return None
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("native Crossref attempt receipt is malformed") from exc
    if not isinstance(decoded, dict) or decoded.get("version") != 2:
        return None
    return decoded


def _receipt_key(value: Mapping[str, Any]) -> tuple[str, str, str]:
    return (
        str(value.get("requested_doi") or "").casefold(),
        str(value.get("response_sha256") or ""),
        str(value.get("source_raw_sha256") or ""),
    )


def _write_proof(
    conn: sqlite3.Connection,
    ref_id: str,
    proof: JsonDict,
    *,
    proof_scope: str,
    attempt_order: int | None = None,
    projection_roles: Sequence[str] = (),
    bound_attempt_order: int | None = None,
) -> int:
    receipt = proof["native_receipt"]
    authority = proof["journal_authority"]
    witnesses = proof["witnesses"]
    normalized_json = _canonical_json(proof)
    proof_sha256 = hashlib.sha256(normalized_json.encode("utf-8")).hexdigest()
    authority_fields = (
        "registry", "registry_version", "record_id", "canonical_title",
        "matched_alias", "snapshot_sha256",
    )
    conn.execute(
        """INSERT INTO resolve_coordinate_identity_proofs(
             ref_id,proof_scope,attempt_order,bound_attempt_order,version,basis,
             selected_identifier_type,selected_identifier_value,selected_identifier_validated_via,
             parse_reader,parse_version,native_receipt_version,native_requested_doi,
             native_request_url,native_http_status,native_response_body,native_response_sha256,
             native_source_raw_sha256,journal_authority_present,journal_authority_registry,
             journal_authority_registry_version,journal_authority_record_id,
             journal_authority_canonical_title,journal_authority_matched_alias,
             journal_authority_snapshot_sha256,journal_authority_registered_issn_count,
             journal_authority_candidate_issn_count,witness_count,projection_role_count,proof_sha256
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            ref_id, proof_scope, attempt_order, bound_attempt_order,
            proof["version"], proof["basis"], proof["selected_identifier"]["type"],
            proof["selected_identifier"]["value"], proof["selected_identifier"]["validated_via"],
            proof["parse_reader"], proof["parse_version"], receipt["version"],
            receipt["requested_doi"], receipt["request_url"], receipt["http_status"],
            receipt["response_body"], receipt["response_sha256"], receipt["source_raw_sha256"],
            int(authority is not None),
            *(authority.get(name) if authority is not None else None for name in authority_fields),
            len(authority["registered_issns"]) if authority is not None else 0,
            len(authority["candidate_issns"]) if authority is not None else 0,
            len(witnesses), len(projection_roles), proof_sha256,
        ),
    )
    proof_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    for order, witness in enumerate(witnesses):
        value = witness["value"]
        coordinate = witness.get("coordinate_kind") is not None
        conn.execute(
            """INSERT INTO resolve_coordinate_identity_proof_witnesses(
                 proof_id,witness_order,role,field,rule,value_kind,value_integer,value_text,
                 raw_start,raw_end,raw_value,coordinate_present,coordinate_kind,
                 coordinate_raw_value,coordinate_normalized_value,coordinate_rule_id,
                 coordinate_extractor_version
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                proof_id, order, witness["role"], witness["field"], witness["rule"],
                "integer" if type(value) is int else "text",
                value if type(value) is int else None,
                value if type(value) is str else None,
                witness["raw_start"], witness["raw_end"], witness["raw_value"],
                int(coordinate), witness.get("coordinate_kind"),
                witness.get("coordinate_raw_value"), witness.get("coordinate_normalized_value"),
                witness.get("coordinate_rule_id"), witness.get("coordinate_extractor_version"),
            ),
        )
    if authority is not None:
        for list_kind, field in (("registered", "registered_issns"), ("candidate", "candidate_issns")):
            for order, issn in enumerate(authority[field]):
                conn.execute(
                    "INSERT INTO resolve_coordinate_identity_proof_authority_issns(proof_id,list_kind,ordinal,issn) VALUES(?,?,?,?)",
                    (proof_id, list_kind, order, issn),
                )
    return proof_id


def _read_proof(conn: sqlite3.Connection, row: sqlite3.Row) -> JsonDict:
    witness_rows = list(conn.execute(
        "SELECT * FROM resolve_coordinate_identity_proof_witnesses WHERE proof_id=? ORDER BY witness_order",
        (row["proof_id"],),
    ))
    _dense(witness_rows, "witness_order", "ordered witnesses")
    if len(witness_rows) != row["witness_count"]:
        raise RuntimeError("typed coordinate proof witness count is inconsistent")
    witnesses: list[JsonDict] = []
    for item in witness_rows:
        if item["value_kind"] == "integer" and type(item["value_integer"]) is int and item["value_text"] is None:
            value: Any = item["value_integer"]
        elif item["value_kind"] == "text" and isinstance(item["value_text"], str) and item["value_integer"] is None:
            value = item["value_text"]
        else:
            raise RuntimeError("typed coordinate proof witness value is malformed")
        coordinate_present = _boolean(item["coordinate_present"], "coordinate witness presence")
        witness: JsonDict = {
            "role": item["role"], "field": item["field"], "rule": item["rule"],
            "value": value, "raw_start": item["raw_start"], "raw_end": item["raw_end"],
            "raw_value": item["raw_value"],
        }
        coordinate_values = (
            "coordinate_kind", "coordinate_raw_value", "coordinate_normalized_value",
            "coordinate_rule_id", "coordinate_extractor_version",
        )
        if coordinate_present:
            if any(not isinstance(item[name], str) for name in coordinate_values):
                raise RuntimeError("typed coordinate proof coordinate fields are incomplete")
            witness.update({name: item[name] for name in coordinate_values})
        elif any(item[name] is not None for name in coordinate_values):
            raise RuntimeError("typed coordinate proof has unexpected coordinate fields")
        witnesses.append(witness)

    authority_present = _boolean(row["journal_authority_present"], "journal authority presence")
    authority = None
    authority_scalar_fields = (
        "registry", "registry_version", "record_id", "canonical_title",
        "matched_alias", "snapshot_sha256",
    )
    issn_rows = list(conn.execute(
        "SELECT list_kind,ordinal,issn FROM resolve_coordinate_identity_proof_authority_issns WHERE proof_id=? ORDER BY list_kind,ordinal",
        (row["proof_id"],),
    ))
    issns: dict[str, list[str]] = {"registered": [], "candidate": []}
    for list_kind in issns:
        items = [item for item in issn_rows if item["list_kind"] == list_kind]
        _dense(items, "ordinal", f"journal authority {list_kind} ISSNs")
        issns[list_kind] = [item["issn"] for item in items]
    if authority_present:
        if len(issns["registered"]) != row["journal_authority_registered_issn_count"] or len(issns["candidate"]) != row["journal_authority_candidate_issn_count"]:
            raise RuntimeError("typed coordinate proof authority ISSN count is inconsistent")
        if any(not isinstance(row[f"journal_authority_{name}"], str) for name in authority_scalar_fields):
            raise RuntimeError("typed coordinate proof journal authority fields are incomplete")
        authority = {name: row[f"journal_authority_{name}"] for name in authority_scalar_fields}
        authority["registered_issns"] = issns["registered"]
        authority["candidate_issns"] = issns["candidate"]
    elif issn_rows or any(row[f"journal_authority_{name}"] is not None for name in authority_scalar_fields):
        raise RuntimeError("typed coordinate proof has authority facts marked absent")

    receipt = {
        "version": row["native_receipt_version"],
        "requested_doi": row["native_requested_doi"],
        "request_url": row["native_request_url"],
        "http_status": row["native_http_status"],
        "response_body": row["native_response_body"],
        "response_sha256": row["native_response_sha256"],
        "source_raw_sha256": row["native_source_raw_sha256"],
    }
    proof: JsonDict = {
        "version": row["version"], "basis": row["basis"],
        "selected_identifier": {
            "type": row["selected_identifier_type"],
            "value": row["selected_identifier_value"],
            "validated_via": row["selected_identifier_validated_via"],
        },
        "native_receipt": receipt, "parse_reader": row["parse_reader"],
        "parse_version": row["parse_version"], "witnesses": witnesses,
        "journal_authority": authority,
    }
    try:
        normalized = normalize_coordinate_identity_proof(proof)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("typed coordinate identity proof is malformed") from exc
    if _proof_sha256(normalized) != row["proof_sha256"]:
        raise RuntimeError("typed coordinate identity proof digest mismatch")
    return normalized


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _proof_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _dense(rows: Sequence[sqlite3.Row], key: str, label: str) -> None:
    if [row[key] for row in rows] != list(range(len(rows))):
        raise RuntimeError(f"typed coordinate identity proof {label} order is sparse")


def _boolean(value: Any, label: str) -> bool:
    if type(value) is not int or value not in (0, 1):
        raise RuntimeError(f"typed coordinate identity proof {label} is invalid")
    return bool(value)
