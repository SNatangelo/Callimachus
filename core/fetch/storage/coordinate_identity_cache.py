#!/usr/bin/env python3
# core/fetch/storage/coordinate_identity_cache.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed Library-cache storage for source-bound coordinate identity proofs."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from typing import Any

JsonDict = dict[str, Any]
CACHE_COORDINATE_IDENTITY_PROOF_DDL = """
CREATE TABLE IF NOT EXISTS work_resolution_coordinate_identity_proofs (
  proof_id INTEGER PRIMARY KEY,
  work_id TEXT NOT NULL UNIQUE REFERENCES work_resolution_cache(work_id) ON DELETE CASCADE,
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
  projection_role_count INTEGER NOT NULL CHECK(typeof(projection_role_count)='integer' AND projection_role_count BETWEEN 1 AND 3),
  proof_sha256 TEXT NOT NULL CHECK(length(proof_sha256)=64 AND proof_sha256 NOT GLOB '*[^0-9a-f]*'),
  CHECK((journal_authority_present=0 AND journal_authority_registry IS NULL AND journal_authority_registry_version IS NULL AND journal_authority_record_id IS NULL AND journal_authority_canonical_title IS NULL AND journal_authority_matched_alias IS NULL AND journal_authority_snapshot_sha256 IS NULL AND journal_authority_registered_issn_count=0 AND journal_authority_candidate_issn_count=0) OR
        (journal_authority_present=1 AND journal_authority_registry IS NOT NULL AND journal_authority_registry_version IS NOT NULL AND journal_authority_record_id IS NOT NULL AND journal_authority_canonical_title IS NOT NULL AND journal_authority_matched_alias IS NOT NULL AND journal_authority_snapshot_sha256 IS NOT NULL AND length(journal_authority_snapshot_sha256)=64))
);
CREATE TABLE IF NOT EXISTS work_resolution_coordinate_identity_proof_witnesses (
  proof_id INTEGER NOT NULL REFERENCES work_resolution_coordinate_identity_proofs(proof_id) ON DELETE CASCADE,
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
CREATE TABLE IF NOT EXISTS work_resolution_coordinate_identity_proof_roles (
  proof_id INTEGER NOT NULL REFERENCES work_resolution_coordinate_identity_proofs(proof_id) ON DELETE CASCADE,
  role_order INTEGER NOT NULL CHECK(typeof(role_order)='integer' AND role_order BETWEEN 0 AND 2),
  role TEXT NOT NULL CHECK(role IN ('top','evidence_payload','evidence_profile')),
  PRIMARY KEY(proof_id,role_order),
  UNIQUE(proof_id,role)
);
CREATE TABLE IF NOT EXISTS work_resolution_coordinate_identity_proof_authority_issns (
  proof_id INTEGER NOT NULL REFERENCES work_resolution_coordinate_identity_proofs(proof_id) ON DELETE CASCADE,
  list_kind TEXT NOT NULL CHECK(list_kind IN ('registered','candidate')),
  ordinal INTEGER NOT NULL CHECK(typeof(ordinal)='integer' AND ordinal>=0),
  issn TEXT NOT NULL CHECK(typeof(issn)='text' AND length(trim(issn))>0),
  PRIMARY KEY(proof_id,list_kind,ordinal),
  UNIQUE(proof_id,list_kind,issn)
);
"""

ROLE_ORDER = ("top", "evidence_payload", "evidence_profile")


class StaleCachedCoordinateIdentityProof(ValueError):
    """A valid stored proof belongs to a different current source/selection."""


def replace_cached_coordinate_identity_proof(
    conn: sqlite3.Connection,
    work_id: str,
    proof: Any,
    roles: Sequence[str],
) -> None:
    conn.execute(
        "DELETE FROM work_resolution_coordinate_identity_proofs WHERE work_id=?",
        (work_id,),
    )
    if proof is None:
        conn.execute(
            "UPDATE work_resolution_cache SET coordinate_identity_proof_present=0 WHERE work_id=?",
            (work_id,),
        )
        return
    normalized = _normalize_proof(proof)
    normalized_roles = tuple(role for role in ROLE_ORDER if role in set(roles))
    if not normalized_roles or len(normalized_roles) != len(tuple(roles)):
        raise ValueError("cached coordinate proof projection roles are invalid")
    _write(conn, work_id, normalized, normalized_roles)
    conn.execute(
        "UPDATE work_resolution_cache SET coordinate_identity_proof_present=1 WHERE work_id=?",
        (work_id,),
    )


def read_cached_coordinate_identity_proof(
    conn: sqlite3.Connection,
    work_id: str,
    *,
    present: Any,
    reference: Mapping[str, Any] | None,
    selected_identifier: Mapping[str, Any] | None,
) -> tuple[JsonDict | None, tuple[str, ...]]:
    if type(present) is not int or present not in (0, 1):
        raise RuntimeError("cached coordinate proof parent presence is invalid")
    row = conn.execute(
        "SELECT * FROM work_resolution_coordinate_identity_proofs WHERE work_id=?",
        (work_id,),
    ).fetchone()
    if not present:
        if row is not None:
            raise RuntimeError("absent cached coordinate proof has typed storage")
        return None, ()
    if row is None:
        raise RuntimeError("cached coordinate proof parent requires missing typed storage")
    proof = _read(conn, row)
    role_rows = list(conn.execute(
        "SELECT role_order,role FROM work_resolution_coordinate_identity_proof_roles WHERE proof_id=? ORDER BY role_order",
        (row["proof_id"],),
    ))
    _dense(role_rows, "role_order", "cached proof projection roles")
    if len(role_rows) != row["projection_role_count"]:
        raise RuntimeError("cached coordinate proof projection role count is inconsistent")
    roles = tuple(item["role"] for item in role_rows)
    if not roles or roles != tuple(role for role in ROLE_ORDER if role in set(roles)):
        raise RuntimeError("cached coordinate proof projection roles are invalid")
    if not isinstance(reference, Mapping) or type(reference.get("raw_entry")) is not str:
        raise StaleCachedCoordinateIdentityProof("cached coordinate proof has no current source text")
    current_source_hash = hashlib.sha256(reference["raw_entry"].encode("utf-8")).hexdigest()
    if current_source_hash != proof["native_receipt"]["source_raw_sha256"]:
        raise StaleCachedCoordinateIdentityProof("cached coordinate proof source citation has changed")
    if not isinstance(selected_identifier, Mapping):
        raise StaleCachedCoordinateIdentityProof("cached coordinate proof has no selected identifier")
    try:
        from core.resolve.evidence.coordinate_identity import (
            validate_declared_doi_coordinate_proof,
        )

        valid = validate_declared_doi_coordinate_proof(
            proof, dict(reference), selected_identifier=dict(selected_identifier),
        )
    except (TypeError, ValueError):
        valid = False
    if valid is not True:
        raise StaleCachedCoordinateIdentityProof("cached coordinate proof no longer replays")
    return proof, roles


def _write(conn: sqlite3.Connection, work_id: str, proof: JsonDict, roles: Sequence[str]) -> None:
    receipt = proof["native_receipt"]
    authority = proof["journal_authority"]
    authority_fields = (
        "registry", "registry_version", "record_id", "canonical_title", "matched_alias", "snapshot_sha256",
    )
    encoded = _canonical_json(proof)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    conn.execute(
        """INSERT INTO work_resolution_coordinate_identity_proofs(
             work_id,version,basis,selected_identifier_type,selected_identifier_value,
             selected_identifier_validated_via,parse_reader,parse_version,native_receipt_version,
             native_requested_doi,native_request_url,native_http_status,native_response_body,
             native_response_sha256,native_source_raw_sha256,journal_authority_present,
             journal_authority_registry,journal_authority_registry_version,journal_authority_record_id,
             journal_authority_canonical_title,journal_authority_matched_alias,
             journal_authority_snapshot_sha256,journal_authority_registered_issn_count,
             journal_authority_candidate_issn_count,witness_count,projection_role_count,proof_sha256
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            work_id, proof["version"], proof["basis"], proof["selected_identifier"]["type"],
            proof["selected_identifier"]["value"], proof["selected_identifier"]["validated_via"],
            proof["parse_reader"], proof["parse_version"], receipt["version"], receipt["requested_doi"],
            receipt["request_url"], receipt["http_status"], receipt["response_body"],
            receipt["response_sha256"], receipt["source_raw_sha256"], int(authority is not None),
            *(authority.get(name) if authority is not None else None for name in authority_fields),
            len(authority["registered_issns"]) if authority is not None else 0,
            len(authority["candidate_issns"]) if authority is not None else 0,
            len(proof["witnesses"]), len(roles), digest,
        ),
    )
    proof_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    for order, witness in enumerate(proof["witnesses"]):
        value = witness["value"]
        coordinate = witness.get("coordinate_kind") is not None
        conn.execute(
            """INSERT INTO work_resolution_coordinate_identity_proof_witnesses(
                 proof_id,witness_order,role,field,rule,value_kind,value_integer,value_text,
                 raw_start,raw_end,raw_value,coordinate_present,coordinate_kind,
                 coordinate_raw_value,coordinate_normalized_value,coordinate_rule_id,
                 coordinate_extractor_version
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                proof_id, order, witness["role"], witness["field"], witness["rule"],
                "integer" if type(value) is int else "text", value if type(value) is int else None,
                value if type(value) is str else None, witness["raw_start"], witness["raw_end"],
                witness["raw_value"], int(coordinate), witness.get("coordinate_kind"),
                witness.get("coordinate_raw_value"), witness.get("coordinate_normalized_value"),
                witness.get("coordinate_rule_id"), witness.get("coordinate_extractor_version"),
            ),
        )
    for role_order, role in enumerate(roles):
        conn.execute(
            "INSERT INTO work_resolution_coordinate_identity_proof_roles(proof_id,role_order,role) VALUES(?,?,?)",
            (proof_id, role_order, role),
        )
    if authority is not None:
        for list_kind, key in (("registered", "registered_issns"), ("candidate", "candidate_issns")):
            for order, issn in enumerate(authority[key]):
                conn.execute(
                    "INSERT INTO work_resolution_coordinate_identity_proof_authority_issns(proof_id,list_kind,ordinal,issn) VALUES(?,?,?,?)",
                    (proof_id, list_kind, order, issn),
                )


def _read(conn: sqlite3.Connection, row: sqlite3.Row) -> JsonDict:
    witness_rows = list(conn.execute(
        "SELECT * FROM work_resolution_coordinate_identity_proof_witnesses WHERE proof_id=? ORDER BY witness_order",
        (row["proof_id"],),
    ))
    _dense(witness_rows, "witness_order", "cached proof witnesses")
    if len(witness_rows) != row["witness_count"]:
        raise RuntimeError("cached coordinate proof witness count is inconsistent")
    witnesses: list[JsonDict] = []
    for item in witness_rows:
        if item["value_kind"] == "integer" and type(item["value_integer"]) is int and item["value_text"] is None:
            value: Any = item["value_integer"]
        elif item["value_kind"] == "text" and isinstance(item["value_text"], str) and item["value_integer"] is None:
            value = item["value_text"]
        else:
            raise RuntimeError("cached coordinate proof witness value is malformed")
        coordinate_present = _bool(item["coordinate_present"], "cached coordinate fields presence")
        witness: JsonDict = {
            "role": item["role"], "field": item["field"], "rule": item["rule"], "value": value,
            "raw_start": item["raw_start"], "raw_end": item["raw_end"], "raw_value": item["raw_value"],
        }
        coordinate_fields = (
            "coordinate_kind", "coordinate_raw_value", "coordinate_normalized_value",
            "coordinate_rule_id", "coordinate_extractor_version",
        )
        if coordinate_present:
            if any(not isinstance(item[name], str) for name in coordinate_fields):
                raise RuntimeError("cached coordinate proof coordinate fields are incomplete")
            witness.update({name: item[name] for name in coordinate_fields})
        elif any(item[name] is not None for name in coordinate_fields):
            raise RuntimeError("cached coordinate proof has unexpected coordinate fields")
        witnesses.append(witness)

    authority_present = _bool(row["journal_authority_present"], "cached proof journal authority presence")
    authority = None
    scalar_fields = (
        "registry", "registry_version", "record_id", "canonical_title", "matched_alias", "snapshot_sha256",
    )
    issn_rows = list(conn.execute(
        "SELECT list_kind,ordinal,issn FROM work_resolution_coordinate_identity_proof_authority_issns WHERE proof_id=? ORDER BY list_kind,ordinal",
        (row["proof_id"],),
    ))
    issns: dict[str, list[str]] = {"registered": [], "candidate": []}
    for kind in issns:
        items = [item for item in issn_rows if item["list_kind"] == kind]
        _dense(items, "ordinal", f"cached proof {kind} ISSNs")
        issns[kind] = [item["issn"] for item in items]
    if authority_present:
        if len(issns["registered"]) != row["journal_authority_registered_issn_count"] or len(issns["candidate"]) != row["journal_authority_candidate_issn_count"]:
            raise RuntimeError("cached coordinate proof authority ISSN count is inconsistent")
        if any(not isinstance(row[f"journal_authority_{name}"], str) for name in scalar_fields):
            raise RuntimeError("cached coordinate proof journal authority is incomplete")
        authority = {name: row[f"journal_authority_{name}"] for name in scalar_fields}
        authority["registered_issns"] = issns["registered"]
        authority["candidate_issns"] = issns["candidate"]
    elif issn_rows or any(row[f"journal_authority_{name}"] is not None for name in scalar_fields):
        raise RuntimeError("cached coordinate proof has unexpected journal authority facts")

    proof: JsonDict = {
        "version": row["version"], "basis": row["basis"],
        "selected_identifier": {
            "type": row["selected_identifier_type"], "value": row["selected_identifier_value"],
            "validated_via": row["selected_identifier_validated_via"],
        },
        "native_receipt": {
            "version": row["native_receipt_version"], "requested_doi": row["native_requested_doi"],
            "request_url": row["native_request_url"], "http_status": row["native_http_status"],
            "response_body": row["native_response_body"], "response_sha256": row["native_response_sha256"],
            "source_raw_sha256": row["native_source_raw_sha256"],
        },
        "parse_reader": row["parse_reader"], "parse_version": row["parse_version"],
        "witnesses": witnesses, "journal_authority": authority,
    }
    try:
        normalized = _normalize_proof(proof)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("cached typed coordinate identity proof is malformed") from exc
    digest = hashlib.sha256(_canonical_json(normalized).encode("utf-8")).hexdigest()
    if digest != row["proof_sha256"]:
        raise RuntimeError("cached typed coordinate identity proof digest mismatch")
    return normalized


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _normalize_proof(value: Any) -> JsonDict:
    from core.resolve.evidence.coordinate_identity import (
        normalize_coordinate_identity_proof,
    )

    return normalize_coordinate_identity_proof(value)


def _dense(rows: Sequence[sqlite3.Row], key: str, label: str) -> None:
    if [row[key] for row in rows] != list(range(len(rows))):
        raise RuntimeError(f"{label} order is sparse")


def _bool(value: Any, label: str) -> bool:
    if type(value) is not int or value not in (0, 1):
        raise RuntimeError(f"{label} is invalid")
    return bool(value)
