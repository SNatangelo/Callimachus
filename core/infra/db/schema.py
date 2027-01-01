#!/usr/bin/env python3
# core/infra/db/schema.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Schema definition for DB-native run storage."""

from __future__ import annotations

from .bibliographic_integrity_storage import BIBLIOGRAPHIC_INTEGRITY_DDL
from .coordinate_identity_proof_storage import COORDINATE_IDENTITY_PROOF_DDL
from .credential_observation_storage import CREDENTIAL_OBSERVATION_DDL
from .fetch_transport_storage import FETCH_TRANSPORT_DDL
from .institutional_search_provenance_storage import (
    INSTITUTIONAL_SEARCH_PROVENANCE_DDL,
    INSTITUTIONAL_SEARCH_PROVENANCE_TRIGGERS,
)
from .integrity_storage import INTEGRITY_DDL
from .network_permission_storage import NETWORK_PERMISSION_DDL
from .published_edition_storage import PUBLISHED_EDITION_DDL
from .resolve_attempt_storage import ATTEMPT_DDL
from .resolve_title_discrepancy_storage import TITLE_DISCREPANCY_DDL
from .resolve_transport_storage import RESOLVE_TRANSPORT_DDL
from .schema_sql_fetch import SCHEMA_SQL_FETCH
from .schema_sql_llm import SCHEMA_SQL_LLM
from .schema_sql_resolve import SCHEMA_SQL_RESOLVE
from .schema_sql_run_parse import SCHEMA_SQL_RUN_PARSE
from .schema_sql_tasks import SCHEMA_SQL_TASKS
from .schema_sql_triggers import APPEND_ONLY_TRIGGERS_SQL
from .schema_sql_verify import SCHEMA_SQL_VERIFY
from .selected_metadata_receipt_storage import SELECTED_METADATA_RECEIPT_DDL
from .source_correction_storage import SOURCE_CORRECTION_DDL
from .task_answer_provenance_storage import TASK_ANSWER_PROVENANCE_DDL
from .unit_progress_storage import UNIT_PROGRESS_DDL
from .venue_notice_storage import VENUE_NOTICE_DDL
from .verify.claim_aggregate_ddl import CLAIM_AGGREGATE_DDL
from .verify.secondhand_storage import SECONDHAND_DDL

# 138: one version for both 137 changes (unreadable_sources.supplied_by and the
# retraction registry facts); a run stamped 137 by either alone is refused.
# 140: one version for both 139 changes, the closed-world findings (the typed
# coordinate_finding attempt column, the closed elevated-conclusion CHECK, the
# retired coverage columns) and the resolve/resume restart phase event
# (resumed Fetch retrying transient Resolve failures); a run stamped 139 by
# either alone, or 138 without both, is refused.
# 141: source_texts and their materialization intents record why the Library
# did not record a text (library_skip_reason, closed set).
# 142: that closed set also names an identity conflict with a Library work;
# a run stamped 141 cannot record it and is refused.
# 143: one version for both 142 changes, the identity-conflict skip reason and
# when a Library-reused text was supplied by the user (library_user_supplied_at,
# so a reused user source reads "confirmed by user"); a run stamped 142 by
# either alone is refused.
# 144: user_source_ingest_item.renamed_from keeps the original name of an
# unresolved supplied file the run renamed (B4b-07); a run stamped 143 cannot
# record it and is refused.
# 145: source_texts and their materialization intents record the identity
# warnings the user accepted for a supplied text (accepted_identity_warnings),
# and task_fetch_answers the warnings a guided answer accepts; such a text is
# kept out of the Library (library_skip_reason identity_warning_accepted). A run
# stamped 144 cannot record them and is refused.
# 146: the run database keeps what Resolve and Parse produced and refuses a
# key it would not keep: resolve_result_fields (title check, existence
# corroboration, recovered identifier, declared open access, selected
# metadata), reference_entries.source_type_evidence_json and
# manuscript_extraction (format, citation mode, parser, OCR, PDF flags).
# 147: parse_coverage_state.missing_latex_inputs records the LaTeX \input files
# a manuscript names that were not found; a run stamped 146 lacks the column
# and is refused.
# 148: the LLM dispatch ledger and the Jury2 failure causes accept
# context_window_exceeded (a prompt refused before sending because it exceeds
# the model context window); a run stamped 147 rejects that value and is refused.
# 149: the multi-source sentence aggregator keeps its single group verdict
# (claim_aggregate_* tables); a run stamped 148 lacks them and is refused.
# 150: Jury1 is one call per candidate cycle: the four gate answer tables, the
# request determined_outcome and task columns are gone; the explanation answer
# stores outcome and role and each evidence span stores its `says`; claims
# carry the attested marker text; the Jury1 provider-uncertain terminal and
# the candidate provider confidence are gone.
# 151: Fetch candidate stages accept web_locate (a document found by the
# standard_web web search); a run stamped 150 rejects that value and is refused.
# 152: secondhand_findings records the third-party pages the agent reported under
# standard_web and what the program found on them; a run stamped 151 lacks the
# table and is refused.
# 153: Verify cuts a source into sentences and leaves out its reference list by
# new rules; a request or a retrieved passage stored by a run stamped 152 no
# longer matches its source and the run is refused.
# 154: a technical failure of Jury2 closes the pair with Jury1's verdict under
# the assurance pertinence_unchecked; a run stamped 153 recorded that failure
# without a verdict (non_crediting) and is refused.
# 155: an answer of Jury2 below the confidence floor closes the pair at once with
# Jury1's verdict under the assurance pertinence_uncertain; a run stamped 154
# asked Jury1 again or closed the pair without a verdict, and is refused.
# 156: Jury1 answers closed questions again (support, overclaim, full support,
# opposite, topic) and code derives the outcome before the explanation is asked; a run
# stamped 155 holds single-call Jury1 requests and answers and is refused.
# 157: a stored explanation answer keeps its descriptive notes (citation role,
# discrepancies); a run stamped 156 lacks the columns and is refused.
# 158: a web research task and each finding of its answer name the claims
# they are about (claim ids); a run stamped 157 lacks them and is refused.
SCHEMA_VERSION = 158

SCHEMA_SQL = (
    SCHEMA_SQL_RUN_PARSE
    + SCHEMA_SQL_RESOLVE
    + SCHEMA_SQL_FETCH
    + SCHEMA_SQL_TASKS
    + SCHEMA_SQL_VERIFY
    + SCHEMA_SQL_LLM
)

SCHEMA_SQL += (
    "\n" + ATTEMPT_DDL + "\n" + COORDINATE_IDENTITY_PROOF_DDL + "\n" + INTEGRITY_DDL
    + "\n" + TASK_ANSWER_PROVENANCE_DDL + "\n" + UNIT_PROGRESS_DDL
    + "\n" + RESOLVE_TRANSPORT_DDL
    + "\n" + INSTITUTIONAL_SEARCH_PROVENANCE_DDL
    + "\n" + INSTITUTIONAL_SEARCH_PROVENANCE_TRIGGERS
    + "\n" + FETCH_TRANSPORT_DDL
    + "\n" + CREDENTIAL_OBSERVATION_DDL
    + "\n" + NETWORK_PERMISSION_DDL
)

SCHEMA_SQL += SOURCE_CORRECTION_DDL
SCHEMA_SQL += TITLE_DISCREPANCY_DDL
SCHEMA_SQL += BIBLIOGRAPHIC_INTEGRITY_DDL
SCHEMA_SQL += SELECTED_METADATA_RECEIPT_DDL
SCHEMA_SQL += VENUE_NOTICE_DDL
SCHEMA_SQL += PUBLISHED_EDITION_DDL
SCHEMA_SQL += CLAIM_AGGREGATE_DDL
SCHEMA_SQL += SECONDHAND_DDL
