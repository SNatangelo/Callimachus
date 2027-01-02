# tests/infra/test_current_run_schema.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import sqlite3

import pytest

from core.infra.db.repository import RunRepository
from core.infra.db.schema import SCHEMA_VERSION


_REMOVED = (
    "citation_projections", "verdict_attempts", "jury_log",
    "llm_dispatch_jury1_answers", "llm_dispatch_jury1_answer_evidence",
)


def _repo(tmp_path) -> RunRepository:
    return RunRepository.create(
        str(tmp_path), run_id="run-current", input_path="input.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile="default", challenge_mode="off",
        fixture_fingerprint="fixture",
    )


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def test_fresh_current_schema_omits_removed_verification_objects(tmp_path):
    repo = _repo(tmp_path)
    try:
        assert SCHEMA_VERSION == 158
        assert "explanation_fields_json" in {
            row[1] for row in repo._conn.execute(
                "PRAGMA table_info(verification_candidates)"
            )
        }
        assert "input_generation" in {
            row[1] for row in repo._conn.execute(
                "PRAGMA table_info(verification_candidates)"
            )
        }
        assert "input_generation" in {
            row[1] for row in repo._conn.execute(
                "PRAGMA table_info(verification_pair_state)"
            )
        }
        assert "arxiv_version_json" in {
            row[1] for row in repo._conn.execute("PRAGMA table_info(source_texts)")
        }
        for table in ("resolve_results", "source_texts", "source_text_materialization_intents"):
            columns = {row[1] for row in repo._conn.execute(f"PRAGMA table_info({table})")}
            assert {"library_reused", "library_checked_at"} <= columns
        for table in ("source_texts", "source_text_materialization_intents"):
            columns = {row[1] for row in repo._conn.execute(f"PRAGMA table_info({table})")}
            assert "library_user_supplied_at" in columns
        assert "arxiv_version_json" in {
            row[1] for row in repo._conn.execute(
                "PRAGMA table_info(source_text_materialization_intents)"
            )
        }
        assert "identity_attested" in {
            row[1] for row in repo._conn.execute("PRAGMA table_info(task_fetch_answers)")
        }
        assert "identity_attested" in {
            row[1] for row in repo._conn.execute("PRAGMA table_info(task_browser_answer_items)")
        }
        assert _table_exists(repo._conn, "cited_bibliographic_coordinates")
        assert _table_exists(repo._conn, "cited_bibliographic_coordinate_spans")
        assert _table_exists(repo._conn, "resolve_attempt_metadata_coordinate_comparisons")
        assert _table_exists(repo._conn, "resolve_bibliographic_integrity")
        assert _table_exists(repo._conn, "resolve_bibliographic_integrity_fields")
        assert _table_exists(repo._conn, "resolve_selected_metadata_receipts")
        assert _table_exists(repo._conn, "resolve_selected_metadata_identifiers")
        assert _table_exists(repo._conn, "resolve_selected_metadata_authors")
        assert _table_exists(repo._conn, "resolve_selected_metadata_venue_variants")
        assert _table_exists(repo._conn, "resolve_venue_notices")
        assert _table_exists(repo._conn, "resolve_venue_notice_payload_blobs")
        assert _table_exists(repo._conn, "resolve_venue_notice_payload_links")
        resolve_match_columns = {
            row[1] for row in repo._conn.execute(
                "PRAGMA table_info(resolve_attempt_metadata_matches)"
            )
        }
        assert "generic_article_locator_certificate_json" in resolve_match_columns
        assert "titleless_native_venue_composition_json" in resolve_match_columns
        provider_columns = {
            row[1] for row in repo._conn.execute(
                "PRAGMA table_info(resolve_attempt_provider_details)"
            )
        }
        assert "crossref_native_work_proof_json" in provider_columns
        assert "datacite_native_doi_proof_json" in provider_columns
        assert _table_exists(repo._conn, "resolve_evidence_metadata_coordinate_comparisons")
        assert _table_exists(repo._conn, "resolve_evidence_issue_attestations")
        assert _table_exists(repo._conn, "resolve_evidence_issue_attestation_members")
        assert _table_exists(repo._conn, "resolve_evidence_issue_attestation_sources")
        assert _table_exists(repo._conn, "resolve_evidence_issue_attestation_observations")
        evidence_columns = {
            row[1] for row in repo._conn.execute(
                "PRAGMA table_info(resolve_evidence_profiles)"
            )
        }
        assert "issue_attestations_present" in evidence_columns
        assert "issue_attestations_count" in evidence_columns
        assert "journal_alias_assessment_present" in evidence_columns
        assert "bibliographic_suspicion_present" in evidence_columns
        assert _table_exists(repo._conn, "resolve_evidence_journal_alias_assessments")
        assert _table_exists(repo._conn, "resolve_evidence_journal_alias_candidates")
        assert _table_exists(repo._conn, "resolve_evidence_bibliographic_suspicions")
        assert _table_exists(repo._conn, "resolve_evidence_bibliographic_suspicion_providers")
        assert _table_exists(repo._conn, "resolve_title_discrepancy")
        assert _table_exists(repo._conn, "resolve_title_discrepancy_records")
        assert "title_discrepancy_present" in {
            row[1] for row in repo._conn.execute("PRAGMA table_info(resolve_results)")
        }
        assert _table_exists(repo._conn, "resolve_attempt_identity_searches")
        assert _table_exists(repo._conn, "source_text_materialization_intents")
        assert _table_exists(repo._conn, "source_text_materialization_intent_flag_states")
        assert _table_exists(repo._conn, "source_text_materialization_intent_flags")
        assert _table_exists(repo._conn, "source_text_materialization_outcomes")
        assert _table_exists(repo._conn, "source_text_materialization_invalidations")
        assert _table_exists(repo._conn, "credential_inventory_snapshots")
        assert _table_exists(repo._conn, "credential_inventory_entries")
        assert _table_exists(repo._conn, "credential_transport_observations")
        assert _table_exists(repo._conn, "network_permission_decisions")
        assert _table_exists(repo._conn, "network_permission_decision_addresses")
        assert _table_exists(repo._conn, "completed_remediation_provenance")
        triggers = {
            row[0] for row in repo._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            )
        }
        assert {
            "completed_remediation_provenance_no_update",
            "completed_remediation_provenance_no_delete",
            "network_permission_decisions_no_update",
            "network_permission_decisions_no_delete",
            "network_permission_decisions_insert_guard",
            "network_permission_decision_addresses_no_update",
            "network_permission_decision_addresses_no_delete",
            "network_permission_decision_addresses_insert_guard",
            "source_text_materialization_intents_no_update",
            "source_text_materialization_outcomes_no_update",
            "source_text_materialization_invalidations_no_update",
            "source_text_materialization_invalidations_no_delete",
            "institutional_search_provenance_no_update",
            "institutional_search_provenance_no_delete",
            "institutional_search_backend_attempts_no_update",
            "institutional_search_backend_attempts_no_delete",
            "institutional_search_candidates_no_update",
            "institutional_search_candidates_no_delete",
        } <= triggers
        assert _table_exists(repo._conn, "manuscript_identity")
        assert _table_exists(repo._conn, "manuscript_identity_identifiers")
        assert _table_exists(repo._conn, "footnote_notes")
        assert _table_exists(repo._conn, "footnote_note_sources")
        assert _table_exists(repo._conn, "footnote_note_parents")
        assert _table_exists(repo._conn, "operational_references")
        assert _table_exists(repo._conn, "claim_footnotes")
        assert _table_exists(repo._conn, "task_manual_parse_review_details")
        assert _table_exists(repo._conn, "task_manual_parse_review_answers")
        assert _table_exists(repo._conn, "task_manual_parse_review_split_sources")
        assert _table_exists(repo._conn, "manual_footnote_source_overrides")
        assert _table_exists(repo._conn, "manual_footnote_source_override_sources")
        assert _table_exists(repo._conn, "manual_reference_identity_overrides")
        assert _table_exists(repo._conn, "manual_parse_review_applications")
        assert _table_exists(repo._conn, "unresolved_citations")
        assert _table_exists(repo._conn, "manual_citation_attribution_overrides")
        assert _table_exists(repo._conn, "task_source_identity_attestation_details")
        assert _table_exists(repo._conn, "task_source_identity_attestation_answers")
        assert _table_exists(repo._conn, "source_identity_attestation_decisions")
        assert _table_exists(repo._conn, "artifact_checkpoints")
        assert _table_exists(repo._conn, "artifact_crash_recoveries")
        assert _table_exists(repo._conn, "artifact_crash_recovery_entries")
        assert _table_exists(repo._conn, "artifact_integrity_violations")
        assert _table_exists(repo._conn, "artifact_integrity_overrides")
        assert _table_exists(repo._conn, "task_answer_provenance")
        assert _table_exists(repo._conn, "task_answer_provenance_files")
        assert _table_exists(repo._conn, "integrity_unit_completions")
        assert _table_exists(repo._conn, "llm_dispatch_protocol_errors")
        assert _table_exists(repo._conn, "resolve_transport_operations")
        assert _table_exists(repo._conn, "resolve_transport_operation_refs")
        assert _table_exists(repo._conn, "resolve_transport_operation_manuscript_targets")
        assert _table_exists(repo._conn, "resolve_transport_http_attempts")
        assert _table_exists(repo._conn, "resolve_transport_failures")
        assert _table_exists(repo._conn, "institutional_search_provenance")
        assert _table_exists(repo._conn, "institutional_search_backend_attempts")
        assert _table_exists(repo._conn, "institutional_search_candidates")
        assert _table_exists(repo._conn, "fetch_transport_requests")
        assert _table_exists(repo._conn, "fetch_transport_http_attempts")
        assert _table_exists(repo._conn, "fetch_transport_failures")
        assert _table_exists(repo._conn, "performance_snapshot")
        assert _table_exists(repo._conn, "performance_spans")
        assert all(not _table_exists(repo._conn, name) for name in _REMOVED)
        columns = {
            row[1]
            for row in repo._conn.execute(
                "PRAGMA table_info(verify_claim_evidence_config)"
            )
        }
        assert "invalid_key_env_sync" not in columns
        assert "typesafe_min_confidence" not in columns
        assert {
            "max_tokens",
            "reasoning",
            "reasoning_effort",
            "provider_confidence_threshold",
            "confidence_policy_id",
        } <= columns
        claim_columns = {
            row[1]: row for row in repo._conn.execute("PRAGMA table_info(claims)")
        }
        assert "structural_provenance_json" in claim_columns
        assert claim_columns["structural_provenance_json"][3] == 0
        max_tokens = next(
            row
            for row in repo._conn.execute(
                "PRAGMA table_info(verify_claim_evidence_config)"
            )
            if row[1] == "max_tokens"
        )
        assert max_tokens[3] == 0
    finally:
        repo.close()


def test_current_schema_rejects_reintroduced_removed_object(tmp_path):
    repo = _repo(tmp_path)
    repo.close()
    with sqlite3.connect(tmp_path / "run.sqlite") as conn:
        conn.execute("CREATE TABLE verdict_attempts(id INTEGER PRIMARY KEY)")

    with pytest.raises(RuntimeError, match="contains removed objects"):
        RunRepository.open(str(tmp_path))


def test_schema_135_carries_per_passage_jury2_tables_and_append_only_triggers(tmp_path):
    repo = _repo(tmp_path)
    try:
        conn = repo._conn
        assert repo.schema_version == 158
        columns = lambda table: [
            row[1] for row in conn.execute(f"PRAGMA table_info({table})")
        ]
        assert "passage_id" in columns("llm_jury2_request_passages")
        assert columns("llm_dispatch_jury2_answers") == [
            "event_id", "passages_fit_claim", "provider_uncertain",
        ]
        assert columns("llm_dispatch_jury2_passage_answers") == [
            "event_id", "passage_order", "passage_id", "fits_claim",
            "reason", "provider_confidence",
        ]
        assert columns("verification_candidate_jury2_decisions") == [
            "event_id", "logical_request_id", "jury2_payload_hash",
        ]
        assert columns("verification_candidate_jury2_passage_decisions") == [
            "event_id", "passage_order", "passage_id", "fits_claim",
            "reason", "provider_confidence",
        ]
        triggers = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'"
        )}
        for table in (
            "llm_dispatch_jury2_passage_answers",
            "verification_candidate_jury2_passage_decisions",
        ):
            assert {f"{table}_no_update", f"{table}_no_delete"} <= triggers
        conn.commit()
        conn.execute("PRAGMA foreign_keys=OFF")  # exercise only the child's own constraints
        conn.execute(
            "INSERT INTO verification_candidate_jury2_passage_decisions "
            "VALUES('e', 0, 'p1', 1, 'fits', NULL)"
        )
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE verification_candidate_jury2_passage_decisions SET fits_claim=0")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM verification_candidate_jury2_passage_decisions")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO verification_candidate_jury2_passage_decisions "
                "VALUES('e', 1, 'p1', 1, 'again', NULL)"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO verification_candidate_jury2_passage_decisions "
                "VALUES('e', 1, 'passage-2', 1, 'bad id', NULL)"
            )
    finally:
        repo.close()


def test_schema_135_binds_each_passage_id_to_its_position(tmp_path):
    repo = _repo(tmp_path)
    try:
        conn = repo._conn
        conn.commit()
        conn.execute("PRAGMA foreign_keys=OFF")  # exercise only the child's own constraints
        for table, values in (
            ("verification_candidate_jury2_passage_decisions", "'e', {order}, '{pid}', 1, 'fits', NULL"),
            ("llm_dispatch_jury2_passage_answers", "'e', {order}, '{pid}', 1, 'fits', NULL"),
            ("llm_jury2_request_passages", "'e', {order}, '{pid}', 'text'"),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    f"INSERT INTO {table} VALUES({values.format(order=0, pid='p2')})"
                )
            conn.execute(
                f"INSERT INTO {table} VALUES({values.format(order=1, pid='p2')})"
            )
    finally:
        repo.close()


def test_schema_135_run_is_refused_and_left_byte_identical(tmp_path):
    from core.infra.db.connection import db_path

    repo = _repo(tmp_path)
    run_dir = str(tmp_path)
    repo._conn.execute("UPDATE meta SET value='135' WHERE key='schema_version'")
    repo._conn.commit()
    repo.close()
    path = db_path(run_dir)
    before = open(path, "rb").read()

    for opener in (RunRepository.open, RunRepository.open_readonly):
        with pytest.raises(RuntimeError, match=r"version 135 is unsupported \(current: 158\)"):
            opener(run_dir)

    assert open(path, "rb").read() == before


def test_schema_carries_both_version_137_changes(tmp_path):
    repo = _repo(tmp_path)
    try:
        columns = lambda table: {
            row[1] for row in repo._conn.execute(f"PRAGMA table_info({table})")
        }
        assert "supplied_by" in columns("unreadable_sources")
        assert {"registry_available", "registry_reinstated"} <= columns(
            "resolve_trace_retraction_details")
    finally:
        repo.close()


def test_schema_140_carries_the_closed_world_findings(tmp_path):
    repo = _repo(tmp_path)
    try:
        (ddl,) = repo._conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='resolve_evidence_bibliographic_suspicions'"
        ).fetchone()
        assert "complete_year_inventory_absence_with_completed_identity_misses" in ddl
        attempt_columns = {
            row[1] for row in repo._conn.execute("PRAGMA table_info(resolve_attempt_provider_details)")
        }
        assert "coordinate_finding" in attempt_columns
        (coverage_ddl,) = repo._conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='resolve_evidence_resolver_coverages'"
        ).fetchone()
        assert "suspicion_level" not in coverage_ddl
    finally:
        repo.close()


def test_schema_145_records_why_the_library_skipped_a_text(tmp_path):
    repo = _repo(tmp_path)
    try:
        for table in ("source_texts", "source_text_materialization_intents"):
            (ddl,) = repo._conn.execute(
                "SELECT sql FROM sqlite_master WHERE name=?", (table,)
            ).fetchone()
            assert ("library_skip_reason IN ('no_stable_identity','identity_conflict',"
                    "'identity_warning_accepted')") in ddl
            assert "CHECK (library_skip_reason IS NULL OR library_reused = 0)" in ddl
    finally:
        repo.close()


@pytest.mark.parametrize("version", ["137", "138", "139", "140", "141", "142", "143", "144", "145", "146", "147", "148", "149", "150", "151", "152", "153", "154", "155"])
def test_an_earlier_unreleased_run_is_refused(tmp_path, version):
    """A 137 run carries only one of the two 137 changes, a 138 run lacks both
    139 changes, a 139 run carries only one of them, a 140 run lacks both 141
    changes, a 141 run carries only one of them, and a 142 run either cannot
    record an identity conflict or lacks the user-supplied date of a reused
    source text, a 143 run cannot keep the original name of a renamed
    unresolved user file, a 144 run cannot record the identity warnings a
    user accepted for a supplied source, a 145 run drops resolver and
    Parse fields its readers need, a 146 run lacks the column that keeps
    the LaTeX input files not found, a 147 run rejects the
    context_window_exceeded cause, a 148 run lacks the multi-source aggregator
    tables, a 149 run still carries the Jury1 gate tables, a 150 or 151 run lacks
    the web search records, a 152 run cut its sources by other rules, a 153 run
    refuses a verdict kept without its pertinence check, a 154 run one kept on an
    uncertain check, and a 155 run lacks the Jury1 gate tables, so none is ever opened."""
    repo = _repo(tmp_path)
    run_dir = str(tmp_path)
    repo._conn.execute("UPDATE meta SET value=? WHERE key='schema_version'", (version,))
    repo._conn.commit()
    repo.close()

    for opener in (RunRepository.open, RunRepository.open_readonly):
        with pytest.raises(RuntimeError, match=rf"version {version} is unsupported \(current: 158\)"):
            opener(run_dir)


def test_schema_145_records_the_identity_warnings_a_user_accepted(tmp_path):
    repo = _repo(tmp_path)
    try:
        for table in (
            "source_texts", "source_text_materialization_intents",
            "task_fetch_answers", "task_browser_answer_items",
        ):
            columns = {row[1] for row in repo._conn.execute(f"PRAGMA table_info({table})")}
            assert "accepted_identity_warnings" in columns, table
        for table in ("source_texts", "source_text_materialization_intents"):
            (ddl,) = repo._conn.execute(
                "SELECT sql FROM sqlite_master WHERE name=?", (table,)
            ).fetchone()
            assert "identity_status = 'operator_attested'" in ddl.split(
                "accepted_identity_warnings TEXT", 1)[1], table
    finally:
        repo.close()


def test_schema_144_keeps_the_original_name_of_a_renamed_user_file(tmp_path):
    repo = _repo(tmp_path)
    try:
        columns = {row[1] for row in repo._conn.execute(
            "PRAGMA table_info(user_source_ingest_item)")}
        assert "renamed_from" in columns
    finally:
        repo.close()


def test_schema_143_records_when_a_reused_source_text_was_supplied_by_the_user(tmp_path):
    repo = _repo(tmp_path)
    try:
        for table in ("source_texts", "source_text_materialization_intents"):
            columns = {row[1] for row in repo._conn.execute(f"PRAGMA table_info({table})")}
            assert "library_user_supplied_at" in columns, table
            (ddl,) = repo._conn.execute(
                "SELECT sql FROM sqlite_master WHERE name=?", (table,)
            ).fetchone()
            assert ("CHECK (library_user_supplied_at IS NULL OR (library_reused = 1 "
                    "AND length(trim(library_user_supplied_at)) > 0))") in ddl, table
    finally:
        repo.close()


@pytest.mark.parametrize("writer", ["store_source_text", "prepare_source_text_materialization"])
@pytest.mark.parametrize("checked_at, supplied_at, message", [
    (None, "2026-12-01T09:00:00+00:00",
     "library_user_supplied_at requires a Library-reused source text"),
    ("2026-12-20T10:00:00+00:00", "2026-12-01T09:00:00", "library_user_supplied_at"),
    ("2026-12-20T10:00:00+00:00", "   ", "library_user_supplied_at"),
])
def test_the_run_database_refuses_an_invalid_user_supply_date(
        tmp_path, writer, checked_at, supplied_at, message):
    repo = _repo(tmp_path)
    try:
        with pytest.raises(ValueError, match=message):
            getattr(repo, writer)(
                source_text_id="src-x", ref_id="ref-1", identity_key="path:x",
                tier="fulltext", origin="user",
                stored_path="sources/parsed/1_fulltext_user.txt",
                sha256="0" * 64, char_count=1,
                library_checked_at=checked_at, library_user_supplied_at=supplied_at,
            )
        assert repo._conn.execute("SELECT COUNT(*) FROM source_texts").fetchone()[0] == 0
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM source_text_materialization_intents").fetchone()[0] == 0
    finally:
        repo.close()
