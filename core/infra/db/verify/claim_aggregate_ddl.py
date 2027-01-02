#!/usr/bin/env python3
# core/infra/db/verify/claim_aggregate_ddl.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Append-only DDL of the multi-source aggregator ledger.

One request per citation group (parser ``claim_id``) and fingerprint; its
labelled sources and passages mirror ``core.verify.aggregate.payload.LabelMap``
and its decision mirrors ``core.verify.aggregate.response``. Every table is
append-only. The module has no imports so the schema bootstrap never loads the
verifier.
"""

from __future__ import annotations

_SHA256 = "length({col})=64 AND {col} NOT GLOB '*[^0-9a-f]*'"
_NONEMPTY = "length(trim({col}))>0"

_TABLES = (
    "claim_aggregate_requests",
    "claim_aggregate_request_sources",
    "claim_aggregate_request_passages",
    "claim_aggregate_attempts",
    "claim_aggregate_decisions",
    "claim_aggregate_decision_passages",
    "claim_aggregate_decision_parts",
)


def _append_only(table: str) -> str:
    return (
        f"CREATE TRIGGER IF NOT EXISTS {table}_no_update BEFORE UPDATE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END;\n"
        f"CREATE TRIGGER IF NOT EXISTS {table}_no_delete BEFORE DELETE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END;\n"
    )


CLAIM_AGGREGATE_DDL = f"""
CREATE TABLE IF NOT EXISTS claim_aggregate_requests (
  request_id TEXT PRIMARY KEY CHECK(request_id = 'aggregate:' || claim_id || ':' || fingerprint),
  claim_id TEXT NOT NULL REFERENCES claims(claim_id),
  fingerprint TEXT NOT NULL CHECK({_SHA256.format(col='fingerprint')}),
  prompt_id TEXT NOT NULL CHECK({_NONEMPTY.format(col='prompt_id')}),
  prompt_sha256 TEXT NOT NULL CHECK({_SHA256.format(col='prompt_sha256')}),
  model TEXT NOT NULL CHECK({_NONEMPTY.format(col='model')}),
  call_params_json TEXT NOT NULL CHECK(json_valid(call_params_json) AND json_type(call_params_json)='object'),
  payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND json_type(payload_json)='object'),
  activation_reason TEXT NOT NULL CHECK({_NONEMPTY.format(col='activation_reason')}),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_claim_aggregate_requests_claim
ON claim_aggregate_requests(claim_id);

CREATE TABLE IF NOT EXISTS claim_aggregate_request_sources (
  request_id TEXT NOT NULL REFERENCES claim_aggregate_requests(request_id),
  source_label TEXT NOT NULL CHECK(source_label GLOB 'S[1-9]*' AND substr(source_label,2) NOT GLOB '*[^0-9]*'),
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id),
  unread INTEGER NOT NULL CHECK(typeof(unread)='integer' AND unread IN (0,1)),
  PRIMARY KEY(request_id, source_label),
  UNIQUE(request_id, ref_id)
);

CREATE TABLE IF NOT EXISTS claim_aggregate_request_passages (
  request_id TEXT NOT NULL,
  passage_id TEXT NOT NULL CHECK(passage_id GLOB 'P[1-9]*' AND substr(passage_id,2) NOT GLOB '*[^0-9]*'),
  source_label TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  scope TEXT NOT NULL CHECK({_NONEMPTY.format(col='scope')}),
  input_generation TEXT NOT NULL CHECK(
    input_generation = '' OR ({_SHA256.format(col='input_generation')})
  ),
  candidate_id TEXT,
  evidence_order INTEGER NOT NULL CHECK(typeof(evidence_order)='integer' AND evidence_order>=0),
  PRIMARY KEY(request_id, passage_id),
  UNIQUE(request_id, ref_id, evidence_order),
  FOREIGN KEY(request_id, source_label)
    REFERENCES claim_aggregate_request_sources(request_id, source_label),
  FOREIGN KEY(request_id, ref_id)
    REFERENCES claim_aggregate_request_sources(request_id, ref_id),
  FOREIGN KEY(candidate_id, evidence_order)
    REFERENCES verification_candidate_grounding(candidate_id, evidence_order)
);

CREATE TABLE IF NOT EXISTS claim_aggregate_attempts (
  request_id TEXT NOT NULL REFERENCES claim_aggregate_requests(request_id),
  attempt_no INTEGER NOT NULL CHECK(typeof(attempt_no)='integer' AND attempt_no>=1),
  raw_response TEXT,
  error_code TEXT CHECK(error_code IS NULL OR {_NONEMPTY.format(col='error_code')}),
  created_at TEXT NOT NULL,
  PRIMARY KEY(request_id, attempt_no),
  CHECK(raw_response IS NOT NULL OR error_code IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS claim_aggregate_decisions (
  request_id TEXT PRIMARY KEY REFERENCES claim_aggregate_requests(request_id),
  valid INTEGER NOT NULL CHECK(typeof(valid)='integer' AND valid IN (0,1)),
  outcome TEXT,
  reason TEXT,
  invalid_code TEXT,
  invalid_detail TEXT,
  created_at TEXT NOT NULL,
  CHECK(
    (valid=1 AND outcome IN ('supports','partial')
      AND reason IS NOT NULL AND {_NONEMPTY.format(col='reason')} AND length(reason)<=2000
      AND invalid_code IS NULL AND invalid_detail IS NULL)
    OR
    (valid=0 AND outcome IS NULL AND reason IS NULL
      AND invalid_code IS NOT NULL AND {_NONEMPTY.format(col='invalid_code')}
      AND invalid_detail IS NOT NULL)
  )
);

CREATE TABLE IF NOT EXISTS claim_aggregate_decision_passages (
  request_id TEXT NOT NULL REFERENCES claim_aggregate_decisions(request_id),
  passage_order INTEGER NOT NULL CHECK(typeof(passage_order)='integer' AND passage_order>=0),
  passage_id TEXT NOT NULL,
  PRIMARY KEY(request_id, passage_order),
  UNIQUE(request_id, passage_id),
  FOREIGN KEY(request_id, passage_id)
    REFERENCES claim_aggregate_request_passages(request_id, passage_id)
);

CREATE TABLE IF NOT EXISTS claim_aggregate_decision_parts (
  request_id TEXT NOT NULL REFERENCES claim_aggregate_decisions(request_id),
  kind TEXT NOT NULL CHECK(kind IN ('missing','author_owned')),
  part_order INTEGER NOT NULL CHECK(typeof(part_order)='integer' AND part_order>=0),
  text TEXT NOT NULL CHECK({_NONEMPTY.format(col='text')}),
  PRIMARY KEY(request_id, kind, part_order),
  UNIQUE(request_id, kind, text)
);

CREATE TRIGGER IF NOT EXISTS claim_aggregate_decision_passages_valid_guard
BEFORE INSERT ON claim_aggregate_decision_passages
WHEN NOT EXISTS (
  SELECT 1 FROM claim_aggregate_decisions WHERE request_id=NEW.request_id AND valid=1
)
BEGIN SELECT RAISE(ABORT, 'aggregate decision passages need a valid decision'); END;
CREATE TRIGGER IF NOT EXISTS claim_aggregate_decision_parts_valid_guard
BEFORE INSERT ON claim_aggregate_decision_parts
WHEN NOT EXISTS (
  SELECT 1 FROM claim_aggregate_decisions WHERE request_id=NEW.request_id AND valid=1
) OR (NEW.kind='missing' AND EXISTS (
  SELECT 1 FROM claim_aggregate_decisions WHERE request_id=NEW.request_id AND outcome='supports'
))
BEGIN SELECT RAISE(ABORT, 'aggregate decision parts are inconsistent with the decision'); END;
""" + "".join(_append_only(table) for table in _TABLES)
