# core/app/runtime/frozen_fetch/tables.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Table lists and run-origin constants for frozen-fetch copies."""

from __future__ import annotations



# A verification fork must retain the deterministic acquisition record, while
# deliberately not inheriting any model work.  Keeping this list here makes the
# boundary auditable and avoids a repository-level cloning API that could be
# accidentally reused for a different lifecycle.
_FROZEN_FETCH_COPY_TABLES = (
    # Parse facts.  Citation projections are Verify-derived and are
    # intentionally regenerated in the child.
    "manuscript_text",
    "manuscript_extraction",
    "manuscript_identity",
    "manuscript_identity_identifiers",
    "claims",
    "claim_marker_members",
    "reference_entries",
    "cited_bibliographic_coordinates",
    "cited_bibliographic_coordinate_spans",
    "operational_references",
    "footnote_notes",
    "footnote_note_sources",
    "footnote_note_parents",
    "claim_footnotes",
    "citations",
    "unresolved_citations",
    "unresolved_citation_candidates",
    "parse_table_citation_state",
    "parse_table_citation_markers",
    "parse_link_silent_citation_state",
    "parse_link_silent_citation_markers",
    "parse_coverage_state",
    "parse_coverage_further_reading",
    "reference_identity",
    # Resolve facts and their typed children, parent before child.
    "resolve_results",
    "resolve_attempt_states",
    "resolve_attempts",
    "resolve_attempt_provider_details",
    "resolve_attempt_identifier_values",
    "resolve_attempt_matched_authors",
    "resolve_attempt_oa_license_urls",
    "resolve_attempt_matched_title_aliases",
    "resolve_attempt_fulltext_availability",
    "resolve_attempt_identity_searches",
    "resolve_attempt_resolved_identifiers",
    "resolve_attempt_trial_registrations",
    "resolve_attempt_metadata_matches",
    "resolve_attempt_metadata_coordinate_comparisons",
    "resolve_attempt_metadata_hard_conflicts",
    "resolve_attempt_metadata_ordinals",
    "resolve_attempt_fulltext_links",
    "resolve_attempt_link_contexts",
    "resolve_attempt_link_context_authors",
    "resolve_attempt_link_context_identifiers",
    "resolve_attempt_exceptions",
    "resolve_attempt_fetch_repairs",
    "resolve_attempt_fetch_repair_direct",
    "resolve_attempt_fetch_repair_execution",
    "resolve_trace_state",
    "resolve_trace_stages",
    "resolve_trace_identifier_details",
    "resolve_trace_reason_details",
    "resolve_trace_status_details",
    "resolve_trace_confirmed_details",
    "resolve_trace_weak_details",
    "resolve_trace_retraction_details",
    "resolve_trace_final_details",
    "resolve_fulltext_link_sets",
    "resolve_fulltext_links",
    "resolve_fulltext_link_provenance",
    "resolve_fulltext_link_contexts",
    "resolve_fulltext_link_context_authors",
    "resolve_fulltext_link_context_identifiers",
    "resolve_evidence_profile_states",
    "resolve_evidence_profiles",
    "resolve_evidence_journal_authorities",
    "resolve_evidence_journal_alias_assessments",
    "resolve_evidence_journal_alias_candidates",
    "resolve_evidence_bibliographic_suspicions",
    "resolve_evidence_bibliographic_suspicion_providers",
    "resolve_evidence_resolver_coverages",
    "resolve_evidence_resolver_coverage_payloads",
    "resolve_evidence_resolver_coverage_issns",
    "resolve_evidence_resolver_coverage_article_lookups",
    "resolve_evidence_issue_attestations",
    "resolve_evidence_issue_attestation_members",
    "resolve_evidence_issue_attestation_sources",
    "resolve_evidence_issue_attestation_observations",
    "resolve_evidence_bibliographic_adjudications",
    "resolve_evidence_bibliographic_refutations",
    "resolve_evidence_checks",
    "resolve_evidence_source_type_evidence",
    "resolve_evidence_metadata_matches",
    "resolve_evidence_metadata_coordinate_comparisons",
    "resolve_evidence_metadata_conflicts",
    "resolve_evidence_metadata_hard_conflicts",
    "resolve_evidence_metadata_ordinals",
    "resolve_evidence_best_candidates",
    "resolve_evidence_best_candidate_authors",
    "resolve_evidence_identifier_fallbacks",
    "resolve_evidence_identifier_fallback_authors",
    "resolve_evidence_identifier_fallback_licenses",
    "resolve_evidence_identifier_fallback_links",
    "resolve_evidence_risks",
    "resolve_evidence_risk_signals",
    "resolve_evidence_fulltext_availability",
    "resolve_evidence_exceptions",
    "resolve_evidence_repair_failed",
    "resolve_evidence_fetch_repairs",
    "resolve_evidence_abstract_dispositions",
    # Typed Resolve side records read back into the Resolve record (and
    # covered by the frozen candidate-plan context fingerprint).
    "resolve_bibliographic_integrity",
    "resolve_bibliographic_integrity_fields",
    "resolve_selected_metadata_receipts",
    "resolve_selected_metadata_identifiers",
    "resolve_selected_metadata_authors",
    "resolve_selected_metadata_venue_variants",
    "resolve_result_fields",
    "resolve_title_aliases",
    "resolve_result_identifiers",
    "resolve_title_discrepancy",
    "resolve_title_discrepancy_records",
    "resolve_coordinate_identity_proofs",
    "resolve_coordinate_identity_proof_roles",
    "resolve_coordinate_identity_proof_witnesses",
    "resolve_coordinate_identity_proof_authority_issns",
    "resolve_venue_notice_payload_blobs",
    "resolve_venue_notices",
    "resolve_venue_notice_payload_links",
    "resolve_published_edition_payload_blobs",
    "resolve_published_edition_observations",
    "resolve_published_edition_authors",
    "resolve_published_edition_sources",
    "resolve_published_edition_payload_links",
    # Automatic-Fetch conclusions (row filter below).
    "integrity_unit_completions",
    # Fetch attempts and their typed trace children.
    "fetch_attempts",
    "fetch_attempt_trace_states",
    # Frozen candidate plans are immutable Fetch facts.  Copy the complete
    # parent-before-child subgraph before traces that reference its candidates.
    "fetch_candidate_plans",
    "fetch_candidate_stage_freezes",
    "fetch_frozen_candidates",
    "fetch_frozen_candidate_strings",
    "fetch_frozen_candidate_contexts",
    "fetch_frozen_candidate_context_authors",
    "fetch_frozen_candidate_context_identifiers",
    "fetch_frozen_candidate_events",
    "fetch_execution_traces",
    "fetch_execution_headers",
    "fetch_execution_markers",
    "fetch_execution_parser_variants",
    "fetch_execution_parser_flags",
    "fetch_direct_text_traces",
    "fetch_provider_diagnostic_traces",
    "fetch_provider_direct_items",
    "fetch_provider_candidate_items",
    # Run-local evidence and its typed extraction-flag state.
    "source_texts",
    "source_text_extraction_flag_states",
    "source_text_extraction_flags",
    "unreadable_sources",
)
_FROZEN_FETCH_COPY_SINGLETON_TABLES = {
    "parse_table_citation_state",
    "parse_link_silent_citation_state",
    "parse_coverage_state",
}
_FROZEN_FETCH_SETTING_KEYS = (
    "mailto",
    "max_retries",
    "fetch_workers",
    "no_fetch",
    "autonomous",
    "ocr_lang",
    "style",
    "style_confidence",
    "config_snapshot",
    "verify_table_citations",
    "user_source_ingest",
)
_FROZEN_FETCH_DEBUG_LABEL = "fork:frozen_fetch_verify"
_FROZEN_FETCH_RUN_ORIGIN = "forked_from_frozen_fetch"
_COMPLETED_VERIFY_RUN_ORIGIN = "forked_from_completed_verify"
_REFERENCE_ONLY_FETCH_RUN_ORIGIN = "forked_from_reference_only"
_COMPLETED_REMEDIATION_RUN_ORIGIN = "remediated_from_completed"


_COMPLETED_PARSE_ADJUDICATION_COPY_TABLES = (
    # Only applied Parse-review task records cross this boundary.  Fetch
    # tasks cross only through the operator-source subgraph below; Verify
    # tasks and answers never do.
    "tasks",
    "task_manual_parse_review_details",
    "task_manual_parse_review_candidates",
    "task_answers",
    "task_manual_parse_review_answers",
    "task_manual_parse_review_split_sources",
    "task_answer_provenance",
    "task_answer_provenance_files",
    # These are the operational Parse overlays produced by an applied review.
    "manual_reference_identity_overrides",
    "manual_footnote_source_overrides",
    "manual_footnote_source_override_sources",
    "manual_citation_attribution_overrides",
    "manual_parse_review_applications",
)

_COMPLETED_SOURCE_IDENTITY_ATTESTATION_COPY_TABLES = (
    # Source-identity decisions are part of the frozen Fetch evidence layer.
    # Copy only decisions applied to source texts that cross into the child.
    "tasks",
    "task_source_identity_attestation_details",
    "task_answers",
    "task_source_identity_attestation_answers",
    "task_answer_provenance",
    "task_answer_provenance_files",
    "source_identity_attestation_decisions",
)

_OPERATOR_SOURCE_ANSWER_COPY_TABLES = (
    # An operator-supplied source text is admitted by its applied Fetch task
    # answer (``source_texts.supplied_via``).  The answer, its source metadata
    # and its provenance are the record that justifies the copied source row,
    # so they cross with it.  Only a reference-only Fetch fork carries every
    # other Fetch task and answer too (see the select below).
    "tasks",
    "task_fetch_details",
    "task_answers",
    "task_fetch_answers",
    "task_fetch_answer_source_metadata",
    "task_fetch_answer_source_metadata_people",
    "task_answer_provenance",
    "task_answer_provenance_files",
)

# Automatic-Fetch conclusions are Fetch facts the report and the Fetch job
# filter read; the other unit groups are process checkpoints of the parent.
_FROZEN_FETCH_COPY_ROW_FILTERS = {
    "integrity_unit_completions": "unit_group='fetch_auto'",
}


def _operator_source_answer_select_sql(table: str, carry_fetch_tasks: bool = False) -> str:
    """Select the Fetch task subgraph that crosses into a fork.

    By default only applied Fetch answers that admitted a copied operator
    source cross.  A reference-only Fetch fork resumes the parent's unconsumed
    Fetch pause, so ``carry_fetch_tasks`` selects every Fetch task of the
    parent with all of its answers (pending, answered and applied alike).
    """
    if carry_fetch_tasks:
        bound_answer = """
            JOIN frozen.tasks t ON t.task_id=a.task_id
            WHERE t.task_kind='fetch' AND t.slot='fetch'
        """
        task_ids = "SELECT t.task_id FROM frozen.tasks t WHERE t.task_kind='fetch' AND t.slot='fetch'"
    else:
        bound_answer = """
            JOIN frozen.tasks t ON t.task_id=a.task_id
            WHERE t.task_kind='fetch' AND t.slot='fetch' AND t.status='applied'
              AND EXISTS (
                SELECT 1 FROM frozen.source_texts s
                WHERE s.supplied_via='controlled_task_answer:' || a.answer_id
              )
        """
        task_ids = f"SELECT a.task_id FROM frozen.task_answers a {bound_answer}"
    if table in {"tasks", "task_fetch_details"}:
        return f"SELECT x.* FROM frozen.{table} x WHERE x.task_id IN ({task_ids})"
    if table == "task_answers":
        return f"SELECT a.* FROM frozen.task_answers a {bound_answer}"
    if table in {
        "task_fetch_answers", "task_fetch_answer_source_metadata",
        "task_fetch_answer_source_metadata_people", "task_answer_provenance",
        "task_answer_provenance_files",
    }:
        return f"""
            SELECT x.* FROM frozen.{table} x
            WHERE x.answer_id IN (SELECT a.answer_id FROM frozen.task_answers a {bound_answer})
        """
    raise RuntimeError(f"unsupported operator source answer table: {table}")


def _completed_parse_adjudication_select_sql(table: str) -> str:
    """Select exactly the applied Parse-adjudication subgraph for ``table``."""
    applied = """
        JOIN frozen.manual_parse_review_applications p
          ON p.task_id=t.task_id
        WHERE t.task_kind='manual_parse_review' AND t.status='applied'
    """
    if table == "tasks":
        return f"SELECT t.* FROM frozen.tasks t {applied}"
    if table == "task_manual_parse_review_details":
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.tasks t ON t.task_id=x.task_id
            {applied}
        """
    if table == "task_manual_parse_review_candidates":
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.tasks t ON t.task_id=x.task_id
            {applied}
        """
    if table in {
        "task_answers", "task_manual_parse_review_answers",
        "task_manual_parse_review_split_sources", "task_answer_provenance",
        "task_answer_provenance_files",
    }:
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.manual_parse_review_applications p ON p.answer_id=x.answer_id
            JOIN frozen.tasks t ON t.task_id=p.task_id
            WHERE t.task_kind='manual_parse_review' AND t.status='applied'
        """
    if table == "manual_parse_review_applications":
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.tasks t ON t.task_id=x.task_id
            WHERE t.task_kind='manual_parse_review' AND t.status='applied'
        """
    if table in {
        "manual_reference_identity_overrides", "manual_footnote_source_overrides",
    }:
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.manual_parse_review_applications p ON p.answer_id=x.answer_id
            JOIN frozen.tasks t ON t.task_id=p.task_id
            WHERE t.task_kind='manual_parse_review' AND t.status='applied'
        """
    if table == "manual_footnote_source_override_sources":
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.manual_footnote_source_overrides o ON o.note_id=x.note_id
            JOIN frozen.manual_parse_review_applications p ON p.answer_id=o.answer_id
            JOIN frozen.tasks t ON t.task_id=p.task_id
            WHERE t.task_kind='manual_parse_review' AND t.status='applied'
        """
    if table == "manual_citation_attribution_overrides":
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.manual_parse_review_applications p
              ON p.task_id=x.task_id AND p.answer_id=x.answer_id
            JOIN frozen.tasks t ON t.task_id=p.task_id
            WHERE t.task_kind='manual_parse_review' AND t.status='applied'
        """
    raise RuntimeError(f"unsupported completed Parse table: {table}")


def _completed_source_identity_attestation_select_sql(table: str) -> str:
    """Select applied source-identity decisions for copied source texts only."""
    applied = """
        JOIN frozen.source_identity_attestation_decisions d ON d.task_id=t.task_id
        JOIN frozen.task_source_identity_attestation_details td ON td.task_id=t.task_id
        JOIN frozen.source_texts s ON s.source_text_id=td.source_text_id
        WHERE t.task_kind='source_identity_attestation' AND t.slot='fetch'
          AND t.status='applied'
    """
    if table == "tasks":
        return f"SELECT t.* FROM frozen.tasks t {applied}"
    if table == "task_source_identity_attestation_details":
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.tasks t ON t.task_id=x.task_id
            {applied}
        """
    if table in {
        "task_answers", "task_source_identity_attestation_answers",
        "task_answer_provenance", "task_answer_provenance_files",
    }:
        return f"""
            SELECT x.* FROM frozen.{table} x
            JOIN frozen.source_identity_attestation_decisions d
              ON d.answer_id=x.answer_id
            JOIN frozen.tasks t ON t.task_id=d.task_id
            JOIN frozen.task_source_identity_attestation_details td ON td.task_id=t.task_id
            JOIN frozen.source_texts s ON s.source_text_id=td.source_text_id
            WHERE t.task_kind='source_identity_attestation' AND t.slot='fetch'
              AND t.status='applied'
        """
    if table == "source_identity_attestation_decisions":
        return f"""
            SELECT d.* FROM frozen.{table} d
            JOIN frozen.tasks t ON t.task_id=d.task_id
            JOIN frozen.task_source_identity_attestation_details td ON td.task_id=t.task_id
            JOIN frozen.source_texts s ON s.source_text_id=td.source_text_id
            WHERE t.task_kind='source_identity_attestation' AND t.slot='fetch'
              AND t.status='applied'
        """
    raise RuntimeError(f"unsupported completed source identity table: {table}")
