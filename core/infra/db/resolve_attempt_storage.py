#!/usr/bin/env python3
# core/infra/db/resolve_attempt_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed typed storage for ordered current Resolve attempt facts.

Facade: the implementation lives in the ``resolve_attempt_*`` modules; every
name stays importable from here.
"""

from __future__ import annotations

from .resolve_attempt_fields import (  # noqa: F401
    ATTEMPT_KINDS,
    ATTEMPT_TABLES,
    CROSSREF_NATIVE_ARTICLE_PROOF_FIELDS,
    CROSSREF_NATIVE_WORK_PROOF_FIELD,
    CROSSREF_NATIVE_WORK_PROOF_FIELDS,
    DATACITE_NATIVE_DOI_PROOF_FIELD,
    DATACITE_NATIVE_DOI_PROOF_FIELDS,
    DIRECT_ATTEMPT_FIELDS,
    EXECUTION_ATTEMPT_FIELDS,
    FETCH_REPAIR_FIELDS,
    FULLTEXT_LINK_FIELDS,
    FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS,
    GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD,
    GENERIC_ARTICLE_LOCATOR_CERTIFICATE_RULE_VERSION,
    GENERIC_ARTICLE_LOCATOR_REGISTERED_SCOPE_RULE_VERSION,
    GENERIC_ARTICLE_LOCATOR_SEARCH_RULE_VERSION,
    GENERIC_CERTIFICATE_FIELDS,
    GENERIC_NATIVE_RECORD_FIELDS,
    IDENTITY_CONTEXT_FIELDS,
    JsonDict,
    METADATA_CONFLICT_FIELDS,
    METADATA_COORDINATE_COMPARISONS_FIELD,
    METADATA_COORDINATE_KINDS,
    METADATA_COORDINATE_STATUSES,
    METADATA_MINIMAL_FIELDS,
    METADATA_MINIMAL_OPTIONAL_FIELDS,
    METADATA_ORDINAL_FIELDS,
    METADATA_ORDINARY_FIELDS,
    NULLABLE_PROVIDER_TEXT_FIELDS,
    PROVIDER_ATTEMPT_KINDS,
    PROVIDER_BOOLEAN_FIELDS,
    PROVIDER_COLLECTION_FIELDS,
    PROVIDER_FIELDS,
    PROVIDER_OBJECT_FIELDS,
    PROVIDER_TEXT_FIELDS,
    PUBLISHER_NATIVE_URI_PROOF_FIELD,
    PUBLISHER_NATIVE_URI_PROOF_FIELDS,
    REGISTERED_COORDINATE_CERTIFICATE_FIELD,
    REGISTERED_COORDINATE_CERTIFICATE_RULE_VERSION,
    TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD,
)
from .resolve_attempt_ddl import (  # noqa: F401
    ATTEMPT_DDL,
    ATTEMPT_TRIGGERS,
    _LINK_TEXT_CHECKS,
    _LINK_TEXT_DDL,
    _PROVIDER_TEXT_CHECKS,
    _PROVIDER_TEXT_DDL,
    _presence_checks,
    _present_columns,
)
from .resolve_attempt_values import (  # noqa: F401
    _finite_number,
    _fraction,
    _identifier_map,
    _provider_title_aliases,
    _text,
    _text_list,
)
from .resolve_attempt_metadata_validation import (  # noqa: F401
    _is_minimal_metadata_match,
    _registered_coordinate_certificate_error,
    _validate_metadata_match,
    _validate_publisher_native_uri_proof,
    _validate_registered_coordinate_certificate,
)
from .resolve_attempt_locator_validation import (  # noqa: F401
    _generic_locator_certificate_error,
    _generic_locator_digest,
    _generic_locator_json_sha256,
    _generic_locator_json_value,
    _generic_locator_span,
    _generic_scope_record_projection,
    _registered_generic_locator_source_scope_query,
    _validate_generic_article_locator_certificate,
    _validate_generic_locator_native_venue,
    _validate_generic_locator_search_evidence,
    _validate_generic_locator_source,
    _validate_generic_locator_venue_companion,
    _validate_generic_native_record_snapshot,
    _validate_registered_generic_locator_search,
)
from .resolve_attempt_validation import (  # noqa: F401
    _attempt_kind,
    _validate_crossref_native_article_proof,
    _validate_crossref_native_work_proof,
    _validate_datacite_native_doi_proof,
    _validate_exception_attempt,
    _validate_fetch_repair,
    _validate_fulltext_links,
    _validate_identity_context,
    _validate_provider_attempt,
    validate_resolve_attempts,
)
from .resolve_attempt_writers import (  # noqa: F401
    _presence_values,
    _tagged_number,
    _tagged_year,
    _write_fetch_repair,
    _write_link_context,
    _write_metadata,
    _write_provider,
    replace_resolve_attempts,
)
from .resolve_attempt_metadata_readers import (  # noqa: F401
    _boolean,
    _dense,
    _read_link_context,
    _read_metadata,
)
from .resolve_attempt_readers import (  # noqa: F401
    _read_fetch_repair,
    _read_provider,
    read_resolve_attempts,
)
