#!/usr/bin/env python3
# core/fetch/storage/content_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
content_store.py - persistent cross-run content store.

This module keeps a global SQLite index plus filesystem-backed caches for:
  - user-supplied original files (library)
  - parsed source texts (full text / abstract / web)

Run-local `sources/` remain the audit record; this store lets a later run reuse
already-identified content before going back to the network.
"""

from __future__ import annotations

import functools  # noqa: F401
import contextlib  # noqa: F401
import hashlib  # noqa: F401
import json  # noqa: F401
import os  # noqa: F401
import re  # noqa: F401
import shutil  # noqa: F401
import sqlite3  # noqa: F401
import threading  # noqa: F401
import unicodedata  # noqa: F401
from datetime import datetime, timezone  # noqa: F401
from typing import Any  # noqa: F401
from urllib.parse import urlparse  # noqa: F401
from core.shared.filesystem_paths import io_path, logical_path  # noqa: F401
from .coordinate_identity_cache import CACHE_COORDINATE_IDENTITY_PROOF_DDL  # noqa: F401

from .content_store_paths import (  # noqa: F401
    ContentStoreReplacementError,
    DB_FILENAME,
    ENV_STATE_DIR,
    PARSED_CACHE_SUBDIR,
    QUARANTINE_SUBDIR,
    SCHEMA_VERSION,
    STORE_SUBDIR,
    TIERS,
    TIER_RANK,
    USER_LIBRARY_SUBDIR,
    _BOOTSTRAP_LOCK_FILENAME,
    _BOOTSTRAP_PROCESS_LOCK,
    _DOCUMENTED_CATALOG_SIBLING_DIRS,
    _DOCUMENTED_CATALOG_SIBLING_FILES,
    _EXTERNAL_CACHE_SUBDIR,
    _USER_LIBRARY_EXTENSIONS,
    _V5_PARSED_TEXT_COLUMNS,
    _guard_browser_fulltext_admission,
    _managed_text_path,
    _now,
    _repo_root_from_run,
    active_fulltext_snapshot,
    db_path,
    parsed_cache_dir,
    parsed_text_file_is_usable,
    quarantine_dir,
    storage_root,
    user_library_dir,
)
from .content_store_identity import (  # noqa: F401
    IDENTITY_SCHEMES,
    _DOI_URL_RE,
    _NON_ALNUM,
    _WORD,
    _canon_arxiv,
    _canon_doi,
    _canon_isbn,
    _canon_pmcid,
    _canon_pmid,
    _canon_url,
    _norm_text,
    _primary_identity,
    _raw_entry_key,
    _sha256_file,
    _slug,
    _strip_accents,
    _surname,
    _title_author_year_key,
    _user_library_extension,
    _year_int,
    identity_aliases_for_ref,
)
from .content_store_schema_sql import (  # noqa: F401
    SCHEMA_SQL,
)
from .content_store_connection import (  # noqa: F401
    _bootstrap_lock,
    _bootstrap_schema,
    _connect,
    _current_schema_is_valid,
    _expected_current_schema_signature,
    _inspect_existing_store,
    _normalized_schema_sql,
    _probe_existing_schema_version,
    _schema_signature,
    preflight,
)
from .content_store_library import (  # noqa: F401
    _infer_file_category,
    _upsert_work,
    _work_snapshot,
    archive_user_original,
    library_original_relpath,
)
from .content_store_parsed import (  # noqa: F401
    _acquisition_mode,
    _normalized_flags,
    _replace_flags,
    deactivate_parsed_texts,
    record_parsed_text,
)
from .content_store_reuse import (  # noqa: F401
    _cached_fulltext_quality_status,
    _current_preparation_version,
    _mark_missing,
    _mark_stale_preparation,
    _resolve_has_hard_identity_conflict,
    _reusable_fulltext_identity_ok,
    _reusable_fulltext_material_ok,
    _reusable_fulltext_relation_probe,
    _source_ref_matches_strong_identifier,
    _stored_flags,
    _tier_case,
    _verified_catalog_text,
    debug_snapshot,
    find_reusable_parsed_text,
)
