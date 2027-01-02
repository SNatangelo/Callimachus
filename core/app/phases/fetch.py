#!/usr/bin/env python3
# core/app/phases/fetch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Phase: fetch — source retrieval pipeline with concurrency control.

LLM/agent web tools with optional pause for missing full text. Handles:
- Deterministic OA fetch before asking the agent
- Content store reuse
- Browser challenge groups
- OCR for scanned PDFs
- Apply provenance-bound task answers on resume

The implementation is split by responsibility into sibling modules
(``fetch_auto``, ``fetch_needs``, ``fetch_summary``, ``fetch_manual_report``,
``fetch_identity`` and ``fetch_entry``).  Every name stays importable from this
module and the sibling modules look patched names up here at call time.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import heapq
import math
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path, PurePosixPath, PureWindowsPath

from core.app.runtime.credentials import _print_phase_credential_warnings
from core.app.runtime.fetch_audit import _record_fetch_attempts, record_identity_anomaly
from core.app.runtime.repository import (
    _load_parse_payload,
    _load_resolve_map,
    _now,
    _repo_open,
    _run_ref_by_id,
    _save_state,
)
from core.app.runtime.settings import (
    DEFAULT_CHALLENGE_MODE,
    ENV_CHALLENGE_MODE,
    _fetch_worker_count,
    _progress,
)
from core.app.runtime.sources import (
    _fetch_evidence_payload,
    _load_manifest_payload,
    _materialize_resolve_abstracts,
    _register_run_source_text,
    _resolve_map,
)
from core.app.runtime.tasks import (
    _answered_tasks,
    _create_task,
    _pause,
    _pending_tasks,
    _reopen_task_with_error,
    _update_task,
)
from core.app.fetch import answers as _fetch_answers
from core.app.fetch import completion as _fetch_completion
from core.app.fetch import ocr as _fetch_ocr
from core.app.fetch import replay as _fetch_replay

from core.fetch import service as _fetch
from core.fetch.queue import FetchQueuePersistenceHooks
from core.fetch.fallbacks import fetch_modes as _fetch_modes
from core.fetch.storage import content_store
from core.fetch.transport.http import FetchAdmissionDeferred
from core.fetch.transport import host_limiter as _host_limiter
from core.infra import perf as _perf
from core.fetch.admission import provided_fulltext as _provided_fulltext
from core.resolve import sources as _sources
from core.resolve import user_sources as _user_sources
from core.resolve.resolver_coverage import bibliographic_review_labels
from core.parse.footnotes import cross_reference_map
from core.verify.identity_gate import (
    bibliographic_identity_admitted,
    source_identity_attestation_block_reason,
)


# The imports above are kept so every name this module exposed stays reachable
# as ``core.app.phases.fetch.<name>`` (tests and callers patch them here).

from core.app.phases.fetch_auto import (  # noqa: E402,F401
    _FETCH_DEFERRED_MAX_PHYSICAL_429S,
    _FETCH_DEFERRED_RETRY_LIMIT,
    _FETCH_DEFERRED_WALL_SECONDS,
    _auto_fetch_fulltexts,
)
from core.app.phases.fetch_needs import (  # noqa: E402,F401
    _blocking_fetch_refs_without_trace,
    _fetch_trace_ref_ids,
    _fetchable_need_items,
    _include_table_only_need,
    _ingest_user_source_directories,
    _seed_reusable_sources,
)
from core.app.phases.fetch_summary import (  # noqa: E402,F401
    _RESOLVER_DISPLAY_NAMES,
    _joined_display_names,
    _print_automatic_fetch_summary,
    _resolver_display_name,
    _structured_refutation_explanation,
    _suspicion_explanation,
)
from core.app.phases.fetch_manual_report import (  # noqa: E402,F401
    _manual_fetch_dois,
    _no_external_fulltext_expected,
    _write_manual_fetch_report,
)
from core.app.phases.fetch_identity import (  # noqa: E402,F401
    _emit_fetch_identity_tasks,
    _pending_fetch_identity_attestations,
    _read_fetch_identity_source,
    _source_identity_attestation_task_id,
)
from core.app.phases.fetch_entry import (  # noqa: E402,F401
    _retire_retrieval_tasks,
    _retry_transient_resolve_failures,
    phase_fetch,
)
