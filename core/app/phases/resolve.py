#!/usr/bin/env python3
# core/app/phases/resolve.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Phase: resolve — existence + abstract retrieval, deterministic + web.

Resolve references (DOI, PubMed, ISBN lookup) and optionally perform inline
fetch repair for weak / unresolved references.

The implementation is split by responsibility into sibling modules
(``resolve_cooldown``, ``resolve_discovery``, ``resolve_library``,
``resolve_reference``, ``resolve_manuscript``, ``resolve_repair`` and
``resolve_scheduler``).  Every name stays importable from this module and the
sibling modules look patched names up here at call time.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import copy
import logging
import math
import os
import time

from core.app.runtime.credentials import _print_phase_credential_warnings
from core.app.runtime.fetch_audit import _record_fetch_attempts
from core.app.runtime.repository import (
    _load_parse_payload,
    _now,
    _repo_open,
    _repo_run_year,
    _repo_sync_resolve_result,
)
from core.app.runtime.resolve_failures import (
    _repair_exception_result,
    _repair_failed_result,
    _resolve_exception_result,
)
from core.app.runtime.settings import _progress, _resolve_worker_count
from core.app.runtime.sources import (
    _fetch_evidence_payload,
    _ref_has_source_tier,
    _repair_abstract_payload,
    _store_resolve_abstract_if_needed,
    _suppress_repair_abstract_entries,
)

from core.resolve import service as _resolve
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata
from core.resolve.evidence.proceedings_venue import (
    crossref_neurips_internal_author_notice, library_neurips_review,
    proceedings_venue_notice, terminal_neurips_author_notice,
)
from core.resolve.evidence.published_edition import published_edition_notice
from core.fetch import service as _fetch
from core.app import pipeline as _pipeline
from core.infra import perf as _perf
from core.parse.footnotes import cross_reference_map, manuscript_pointer_ids
from core.resolve import manuscript_identity as _manuscript_identity
from core.resolve import sources as _resolve_sources
from core.resolve import transport_telemetry


# The imports above are kept so every name this module exposed stays reachable
# as ``core.app.phases.resolve.<name>`` (tests and callers patch them here).
# Keep a durable boundary within the observed OneDrive process window.  Five
# references retain provider batching while allowing a checkpoint before a
# short-lived runner terminates a large resolve phase.
_DISCOVERY_CHECKPOINT_CHUNK_SIZE = 5

from core.app.phases.resolve_cooldown import (  # noqa: E402,F401
    _COOLDOWN_PROVIDER_DETAILS,
    _phase_resolve_progress,
    _progress_deferred_wait,
    _wait_for_deferred_provider,
)
from core.app.phases.resolve_discovery import (  # noqa: E402,F401
    _DISCOVERY_UNIT_GROUP,
    _bind_batch_sessions,
    _discover_reference,
    _discovery_payload,
    _final_resolve_ids,
    _finalize_exhausted_continuation,
    _finalize_reference_discovery,
    _finalize_resumed_semantic_scholar,
    _load_discovery_snapshots,
    _persist_discovery_wave,
    _prime_phase_batch_sessions,
    _resume_discovery_continuation,
    _validate_discovery_state,
)
from core.app.phases.resolve_library import (  # noqa: E402,F401
    _library_resolution_compatible,
    _library_resolution_evidence,
    _library_resolutions_for_refs,
    _record_library_resolution,
)
from core.app.phases.resolve_manuscript import (  # noqa: E402,F401
    _inherit_cross_reference,
    _record_cached_neurips_editions,
    _record_manuscript_pointer,
    _resolve_manuscript_title,
)
from core.app.phases.resolve_reference import (  # noqa: E402,F401
    _persist_or_block,
    _persist_resolve_with_bibliographic_integrity,
    _progress_result_refused,
    _resolve_reference_pipeline,
)
from core.app.phases.resolve_repair import (  # noqa: E402,F401
    _maybe_inline_resolve_repair,
    _resolve_repair_attempt_summary,
    _resolve_repair_has_hard_identity_conflict,
    _resolve_repair_payload,
    _resolve_repair_trigger,
)
from core.app.phases.resolve_scheduler import phase_resolve  # noqa: E402,F401
