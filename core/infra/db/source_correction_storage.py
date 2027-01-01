# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Schema for hash-bound, revisioned source corrections."""

SOURCE_CORRECTION_DDL = """
CREATE TABLE IF NOT EXISTS source_correction_requests (
  request_id TEXT PRIMARY KEY CHECK(length(request_id)>0 AND instr(request_id,char(0))=0),
  target_ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE RESTRICT,
  base_sha256 TEXT NOT NULL CHECK(length(base_sha256)=64 AND base_sha256 NOT GLOB '*[^0-9a-f]*'),
  children_json TEXT NOT NULL CHECK(json_valid(children_json) AND json_type(children_json)='array'),
  attributions_json TEXT NOT NULL CHECK(json_valid(attributions_json) AND json_type(attributions_json)='array'),
  origin_kind TEXT NOT NULL CHECK(origin_kind IN ('source_inventory','orphan_reference_claim_review','orphan_citation_reference_review')),
  origin_task_id TEXT CHECK(origin_task_id IS NULL OR (length(origin_task_id)>0 AND instr(origin_task_id,char(0))=0)),
  channel_id TEXT NOT NULL CHECK(length(channel_id)=64 AND channel_id NOT GLOB '*[^0-9a-f]*'),
  producer_class TEXT NOT NULL CHECK(producer_class IN ('authority_authenticated_operator','local_operator_unattested')),
  producer_identity TEXT NOT NULL CHECK(length(trim(producer_identity))>0 AND instr(producer_identity,char(0))=0),
  authority_id TEXT CHECK(authority_id IS NULL OR (length(authority_id)>0 AND instr(authority_id,char(0))=0)),
  parent_import_id TEXT REFERENCES source_correction_parent_imports(import_id) ON DELETE RESTRICT,
  parent_base_sha256 TEXT CHECK(parent_base_sha256 IS NULL OR (length(parent_base_sha256)=64 AND parent_base_sha256 NOT GLOB '*[^0-9a-f]*')),
  status TEXT NOT NULL CHECK(status IN ('pending','applied','stale','failed')),
  correction_id TEXT UNIQUE REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  error TEXT,
  created_at TEXT NOT NULL,
  applied_at TEXT,
  CHECK((parent_import_id IS NULL AND parent_base_sha256 IS NULL) OR (parent_import_id IS NOT NULL AND parent_base_sha256 IS NOT NULL)),
  CHECK((status='applied' AND correction_id IS NOT NULL AND applied_at IS NOT NULL AND error IS NULL)
     OR (status='pending' AND correction_id IS NULL AND applied_at IS NULL AND error IS NULL)
     OR (status IN ('stale','failed') AND correction_id IS NULL AND applied_at IS NULL AND error IS NOT NULL))
);
CREATE TRIGGER IF NOT EXISTS source_correction_requests_no_delete
BEFORE DELETE ON source_correction_requests
BEGIN SELECT RAISE(ABORT, 'source correction requests are retained'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_requests_fields_immutable
BEFORE UPDATE OF request_id,target_ref_id,base_sha256,children_json,attributions_json,origin_kind,origin_task_id,
                 channel_id,producer_class,producer_identity,authority_id,parent_import_id,parent_base_sha256,created_at
ON source_correction_requests
BEGIN SELECT RAISE(ABORT, 'source correction request contents are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_requests_terminal
BEFORE UPDATE ON source_correction_requests
WHEN OLD.status<>'pending' OR NEW.status NOT IN ('applied','stale','failed')
BEGIN SELECT RAISE(ABORT, 'source correction request is not pending'); END;

CREATE TABLE IF NOT EXISTS source_correction_request_retries (
  request_id TEXT NOT NULL REFERENCES source_correction_requests(request_id) ON DELETE RESTRICT,
  channel_id TEXT NOT NULL CHECK(length(channel_id)=64 AND channel_id NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL,
  PRIMARY KEY(request_id,channel_id)
);
CREATE TRIGGER IF NOT EXISTS source_correction_request_retries_no_update BEFORE UPDATE ON source_correction_request_retries BEGIN SELECT RAISE(ABORT, 'source correction retries are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_request_retries_no_delete BEFORE DELETE ON source_correction_request_retries BEGIN SELECT RAISE(ABORT, 'source correction retries are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_revisions (
  correction_id TEXT PRIMARY KEY CHECK(length(correction_id)>0 AND instr(correction_id,char(0))=0),
  request_id TEXT NOT NULL UNIQUE REFERENCES source_correction_requests(request_id) ON DELETE RESTRICT,
  target_ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE RESTRICT,
  parent_revision_id TEXT REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  original_ref_id TEXT NOT NULL REFERENCES reference_entries(ref_id) ON DELETE RESTRICT,
  original_target_text TEXT NOT NULL CHECK(length(trim(original_target_text))>0 AND instr(original_target_text,char(0))=0),
  original_target_sha256 TEXT NOT NULL CHECK(length(original_target_sha256)=64 AND original_target_sha256 NOT GLOB '*[^0-9a-f]*'),
  origin_kind TEXT NOT NULL CHECK(origin_kind IN ('source_inventory','orphan_reference_claim_review','orphan_citation_reference_review')),
  origin_task_id TEXT CHECK(origin_task_id IS NULL OR (length(origin_task_id)>0 AND instr(origin_task_id,char(0))=0)),
  occurrence_snapshot_sha256 TEXT NOT NULL CHECK(length(occurrence_snapshot_sha256)=64 AND occurrence_snapshot_sha256 NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS source_correction_revisions_no_update
BEFORE UPDATE ON source_correction_revisions
BEGIN SELECT RAISE(ABORT, 'source correction revisions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_revisions_no_delete
BEFORE DELETE ON source_correction_revisions
BEGIN SELECT RAISE(ABORT, 'source correction revisions are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_children (
  correction_id TEXT NOT NULL REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  child_order INTEGER NOT NULL CHECK(typeof(child_order)='integer' AND child_order>=0),
  child_ref_id TEXT NOT NULL UNIQUE REFERENCES operational_references(ref_id) ON DELETE RESTRICT,
  source_text TEXT NOT NULL CHECK(length(trim(source_text))>0 AND instr(source_text,char(0))=0),
  source_sha256 TEXT NOT NULL CHECK(length(source_sha256)=64 AND source_sha256 NOT GLOB '*[^0-9a-f]*'),
  text_origin TEXT NOT NULL CHECK(text_origin IN ('original_slice','manual')),
  original_start INTEGER,
  original_end INTEGER,
  PRIMARY KEY(correction_id, child_order),
  UNIQUE(correction_id, child_ref_id),
  UNIQUE(correction_id, source_text),
  CHECK((text_origin='original_slice' AND original_start IS NOT NULL AND original_end IS NOT NULL
         AND typeof(original_start)='integer' AND original_start>=0
         AND typeof(original_end)='integer' AND original_end>original_start)
     OR (text_origin='manual' AND original_start IS NULL AND original_end IS NULL))
);
CREATE TRIGGER IF NOT EXISTS source_correction_children_no_update
BEFORE UPDATE ON source_correction_children
BEGIN SELECT RAISE(ABORT, 'source correction children are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_children_no_delete
BEFORE DELETE ON source_correction_children
BEGIN SELECT RAISE(ABORT, 'source correction children are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_occurrences (
  correction_id TEXT NOT NULL REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  occurrence_id TEXT NOT NULL CHECK(length(occurrence_id)=64 AND occurrence_id NOT GLOB '*[^0-9a-f]*'),
  target_ref_id TEXT NOT NULL REFERENCES operational_references(ref_id) ON DELETE RESTRICT,
  role TEXT NOT NULL CHECK(role IN ('claim_citation','table_citation','link_silent','unresolved_citation')),
  claim_id TEXT REFERENCES claims(claim_id) ON DELETE RESTRICT,
  marker_raw TEXT CHECK(marker_raw IS NULL OR instr(marker_raw,char(0))=0),
  claim_scope TEXT CHECK(claim_scope IS NULL OR claim_scope IN ('sentence','sentence_fragment')),
  marker_group_index INTEGER CHECK(marker_group_index IS NULL OR (typeof(marker_group_index)='integer' AND marker_group_index>=0)),
  marker_start INTEGER CHECK(marker_start IS NULL OR (typeof(marker_start)='integer' AND marker_start>=0)),
  marker_end INTEGER CHECK(marker_end IS NULL OR (typeof(marker_end)='integer' AND typeof(marker_start)='integer' AND marker_end>marker_start)),
  occurrence_order INTEGER NOT NULL CHECK(typeof(occurrence_order)='integer' AND occurrence_order>=0),
  evidence_json TEXT NOT NULL CHECK(json_valid(evidence_json) AND json_type(evidence_json)='object'),
  PRIMARY KEY(correction_id, occurrence_id),
  CHECK((role='claim_citation' AND claim_id IS NOT NULL) OR (role<>'claim_citation'))
);
CREATE TRIGGER IF NOT EXISTS source_correction_occurrences_no_update
BEFORE UPDATE ON source_correction_occurrences
BEGIN SELECT RAISE(ABORT, 'source correction occurrences are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_occurrences_no_delete
BEFORE DELETE ON source_correction_occurrences
BEGIN SELECT RAISE(ABORT, 'source correction occurrences are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_attribution_batches (
  batch_id TEXT PRIMARY KEY CHECK(length(batch_id)>0 AND instr(batch_id,char(0))=0),
  correction_id TEXT NOT NULL REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  actor_type TEXT NOT NULL CHECK(actor_type IN ('engine','user')),
  reason TEXT NOT NULL CHECK(length(trim(reason))>0 AND instr(reason,char(0))=0),
  authority_id TEXT CHECK(authority_id IS NULL OR (length(authority_id)>0 AND instr(authority_id,char(0))=0)),
  created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS source_correction_attribution_batches_no_update
BEFORE UPDATE ON source_correction_attribution_batches
BEGIN SELECT RAISE(ABORT, 'source correction attribution batches are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_attribution_batches_no_delete
BEFORE DELETE ON source_correction_attribution_batches
BEGIN SELECT RAISE(ABORT, 'source correction attribution batches are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_attribution_decisions (
  decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_id TEXT NOT NULL REFERENCES source_correction_attribution_batches(batch_id) ON DELETE RESTRICT,
  correction_id TEXT NOT NULL,
  occurrence_id TEXT NOT NULL,
  action TEXT NOT NULL CHECK(action IN ('assign_child','leave_unresolved')),
  child_ref_id TEXT,
  matching_rule TEXT,
  CHECK((action='assign_child' AND child_ref_id IS NOT NULL)
     OR (action='leave_unresolved' AND child_ref_id IS NULL)),
  FOREIGN KEY(correction_id,occurrence_id)
    REFERENCES source_correction_occurrences(correction_id,occurrence_id) ON DELETE RESTRICT,
  FOREIGN KEY(correction_id,child_ref_id)
    REFERENCES source_correction_children(correction_id,child_ref_id) ON DELETE RESTRICT
);
CREATE TRIGGER IF NOT EXISTS source_correction_attribution_decisions_no_update
BEFORE UPDATE ON source_correction_attribution_decisions
BEGIN SELECT RAISE(ABORT, 'source correction attribution decisions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_attribution_decisions_no_delete
BEFORE DELETE ON source_correction_attribution_decisions
BEGIN SELECT RAISE(ABORT, 'source correction attribution decisions are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_pair_revisions (
  correction_id TEXT NOT NULL REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  claim_id TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  scope TEXT NOT NULL,
  prior_generation TEXT NOT NULL CHECK(prior_generation='' OR (length(prior_generation)=64 AND prior_generation NOT GLOB '*[^0-9a-f]*')),
  input_generation TEXT NOT NULL CHECK(length(input_generation)=64 AND input_generation NOT GLOB '*[^0-9a-f]*'),
  prior_status TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(correction_id,claim_id,ref_id,scope)
);
CREATE TRIGGER IF NOT EXISTS source_correction_pair_revisions_no_update
BEFORE UPDATE ON source_correction_pair_revisions
BEGIN SELECT RAISE(ABORT, 'source correction pair revisions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_pair_revisions_no_delete
BEFORE DELETE ON source_correction_pair_revisions
BEGIN SELECT RAISE(ABORT, 'source correction pair revisions are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_task_successors (
  correction_id TEXT NOT NULL REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  prior_task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE RESTRICT,
  successor_task_id TEXT REFERENCES tasks(task_id) ON DELETE RESTRICT,
  prior_status TEXT NOT NULL CHECK(prior_status IN ('pending','answered')),
  created_at TEXT NOT NULL,
  PRIMARY KEY(correction_id,prior_task_id), UNIQUE(successor_task_id)
);
CREATE TRIGGER IF NOT EXISTS source_correction_task_successors_no_update
BEFORE UPDATE ON source_correction_task_successors
BEGIN SELECT RAISE(ABORT, 'source correction task successors are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_task_successors_no_delete
BEFORE DELETE ON source_correction_task_successors
BEGIN SELECT RAISE(ABORT, 'source correction task successors are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_task_successor_members (
  correction_id TEXT NOT NULL,
  prior_task_id TEXT NOT NULL,
  successor_task_id TEXT NOT NULL UNIQUE REFERENCES tasks(task_id) ON DELETE RESTRICT,
  PRIMARY KEY(correction_id,prior_task_id,successor_task_id),
  FOREIGN KEY(correction_id,prior_task_id) REFERENCES source_correction_task_successors(correction_id,prior_task_id) ON DELETE RESTRICT
);
CREATE TRIGGER IF NOT EXISTS source_correction_task_successor_members_no_update
BEFORE UPDATE ON source_correction_task_successor_members
BEGIN SELECT RAISE(ABORT, 'source correction task successor members are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_task_successor_members_no_delete
BEFORE DELETE ON source_correction_task_successor_members
BEGIN SELECT RAISE(ABORT, 'source correction task successor members are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_answer_replays (
  correction_id TEXT NOT NULL REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  prior_task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE RESTRICT,
  prior_answer_id TEXT NOT NULL REFERENCES task_answers(answer_id) ON DELETE RESTRICT,
  successor_task_id TEXT NOT NULL UNIQUE REFERENCES tasks(task_id) ON DELETE RESTRICT,
  successor_answer_id TEXT NOT NULL UNIQUE REFERENCES task_answers(answer_id) ON DELETE RESTRICT,
  retained_items_sha256 TEXT NOT NULL CHECK(length(retained_items_sha256)=64 AND retained_items_sha256 NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL,
  PRIMARY KEY(correction_id,prior_task_id,successor_task_id)
);
CREATE TRIGGER IF NOT EXISTS source_correction_answer_replays_no_update BEFORE UPDATE ON source_correction_answer_replays BEGIN SELECT RAISE(ABORT, 'source correction answer replays are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_answer_replays_no_delete BEFORE DELETE ON source_correction_answer_replays BEGIN SELECT RAISE(ABORT, 'source correction answer replays are immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_work (
  correction_id TEXT PRIMARY KEY REFERENCES source_correction_revisions(correction_id) ON DELETE RESTRICT,
  resume_phase TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('pending','scheduled','published','failed')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS source_correction_work_no_delete
BEFORE DELETE ON source_correction_work
BEGIN SELECT RAISE(ABORT, 'source correction work is retained'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_work_identity_immutable
BEFORE UPDATE OF correction_id,resume_phase,created_at ON source_correction_work
BEGIN SELECT RAISE(ABORT, 'source correction work identity is immutable'); END;

CREATE TABLE IF NOT EXISTS source_correction_parent_imports (
  import_id TEXT PRIMARY KEY CHECK(length(import_id)=64 AND import_id NOT GLOB '*[^0-9a-f]*'),
  parent_run_id TEXT NOT NULL CHECK(length(trim(parent_run_id))>0),
  parent_input_sha256 TEXT NOT NULL CHECK(length(parent_input_sha256)=64 AND parent_input_sha256 NOT GLOB '*[^0-9a-f]*'),
  parent_report_sha256 TEXT NOT NULL CHECK(length(parent_report_sha256)=64 AND parent_report_sha256 NOT GLOB '*[^0-9a-f]*'),
  parent_journal_sha256 TEXT NOT NULL CHECK(length(parent_journal_sha256)=64 AND parent_journal_sha256 NOT GLOB '*[^0-9a-f]*'),
  source_inventory_sha256 TEXT NOT NULL CHECK(length(source_inventory_sha256)=64 AND source_inventory_sha256 NOT GLOB '*[^0-9a-f]*'),
  source_audit_sha256 TEXT NOT NULL CHECK(length(source_audit_sha256)=64 AND source_audit_sha256 NOT GLOB '*[^0-9a-f]*'),
  verification_ledger_sha256 TEXT NOT NULL CHECK(length(verification_ledger_sha256)=64 AND verification_ledger_sha256 NOT GLOB '*[^0-9a-f]*'),
  parent_snapshot_sha256 TEXT NOT NULL CHECK(length(parent_snapshot_sha256)=64 AND parent_snapshot_sha256 NOT GLOB '*[^0-9a-f]*'),
  created_at TEXT NOT NULL CHECK(length(trim(created_at))>0)
);
CREATE TABLE IF NOT EXISTS source_correction_imported_dispatch_events (
  event_id TEXT PRIMARY KEY REFERENCES llm_dispatch_events(event_id) ON DELETE RESTRICT,
  import_id TEXT NOT NULL REFERENCES source_correction_parent_imports(import_id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS source_correction_imported_pairs (
  import_id TEXT NOT NULL REFERENCES source_correction_parent_imports(import_id) ON DELETE RESTRICT,
  claim_id TEXT NOT NULL,
  ref_id TEXT NOT NULL,
  scope TEXT NOT NULL,
  input_generation TEXT NOT NULL CHECK(input_generation='' OR (length(input_generation)=64 AND input_generation NOT GLOB '*[^0-9a-f]*')),
  input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64 AND input_sha256 NOT GLOB '*[^0-9a-f]*'),
  PRIMARY KEY(import_id,claim_id,ref_id,scope,input_generation)
);
CREATE TRIGGER IF NOT EXISTS source_correction_parent_imports_no_update BEFORE UPDATE ON source_correction_parent_imports BEGIN SELECT RAISE(ABORT, 'source correction imports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_parent_imports_no_delete BEFORE DELETE ON source_correction_parent_imports BEGIN SELECT RAISE(ABORT, 'source correction imports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_imported_dispatch_events_no_update BEFORE UPDATE ON source_correction_imported_dispatch_events BEGIN SELECT RAISE(ABORT, 'source correction imports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_imported_dispatch_events_no_delete BEFORE DELETE ON source_correction_imported_dispatch_events BEGIN SELECT RAISE(ABORT, 'source correction imports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_imported_pairs_no_update BEFORE UPDATE ON source_correction_imported_pairs BEGIN SELECT RAISE(ABORT, 'source correction imports are immutable'); END;
CREATE TRIGGER IF NOT EXISTS source_correction_imported_pairs_no_delete BEFORE DELETE ON source_correction_imported_pairs BEGIN SELECT RAISE(ABORT, 'source correction imports are immutable'); END;

CREATE INDEX IF NOT EXISTS idx_source_correction_requests_status
ON source_correction_requests(status, created_at, request_id);
CREATE INDEX IF NOT EXISTS idx_source_correction_revision_target
ON source_correction_revisions(target_ref_id, created_at, correction_id);
CREATE INDEX IF NOT EXISTS idx_source_correction_decision_occurrence
ON source_correction_attribution_decisions(correction_id, occurrence_id, decision_id);
"""
