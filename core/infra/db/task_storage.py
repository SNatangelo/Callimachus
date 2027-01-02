# core/infra/db/task_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed relational persistence for interactive task contracts.

The public task API exposes dictionaries as transient projections; the durable
authority is the current typed task and answer relations.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from urllib.parse import quote
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping
from urllib.parse import urlparse

from core.verify.claim_evidence.evidence.context import (
    ContextError,
    build_effective_context,
    context_from_snapshot,
)


from core.infra.db.task_storage_values import (
    JsonDict,
    _LAST_ERROR_FIELDS,
    _SHA256,
    _clean_text,
    _dense,
    _exact,
    _last_error,
    _mapping,
    _nonempty_text,
    _nonnegative_int,
    _nullable_text,
    _positive_int,
    _row_value,
    _sanitize,
    _sha256,
    _text,
    _validate_parent,
    _validate_status,
)
from core.infra.db.task_storage_identity import (
    _FETCH_REFERENCE_FIELDS,
    _metadata_match,
    _operational_reference,
    _read_source_text,
    _resolve_evidence_profile,
    _resolve_title_alias_binding,
    _source_asset,
    _source_identity,
    _source_identity_attestation_sha,
    _source_identity_attestation_snapshot,
    _source_reference_is_authorized,
    manual_review_correction_binding,
    manual_review_reference_text,
)
from core.infra.db.task_storage_payload import (
    _RESEARCH_REFERENCE_FIELDS,
    _TASK_TABLES,
    normalize_task_payload,
    read_task_payload,
    replace_task_payload,
)
from core.infra.db.task_storage_answer import (
    _ANSWER_TABLES,
    _OCR_SCAN_ATTACHMENT_MARKER,
    _OCR_SCAN_SOURCE_REF_RE,
    _SOURCE_METADATA_INPUT_FIELDS,
    _SOURCE_METADATA_SCALAR_FIELDS,
    _SOURCE_METADATA_TEXT_FIELDS,
    _answer_source,
    _normalize_source_metadata,
    _read_source_metadata,
    _replace_source_metadata,
    _sha256_file,
    _source_answer,
    normalize_task_answer,
    read_task_answer,
    replace_task_answer,
)
