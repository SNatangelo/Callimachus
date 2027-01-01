# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref provider name, certificate keys and rule identifiers."""
from __future__ import annotations

NAME = "crossref_metadata"
_TITLELESS_NATIVE_VENUE_COMPOSITION_KEY = "_titleless_native_venue_composition"
_GENERIC_ARTICLE_LOCATOR_CERTIFICATE_KEY = "_crossref_generic_article_locator_certificate"
_GENERIC_ARTICLE_LOCATOR_RULE = "crossref-generic-locator-role/v1"
_GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA = "crossref:generic_article_locator_role_certificate"
_GENERIC_ARTICLE_LOCATOR_SEARCH_RULE = "crossref-complete-generic-locator-query/v1"
_REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY = "_registered_source_scope_certificate"
_REGISTERED_SOURCE_SCOPE_SEARCH_RULE = "crossref-nlm-issn-source-scope/v2"
_CROSSREF_NATIVE_WORK_PROOF_FIELD = "_crossref_native_work_proof"
_SELECTED_CROSSREF_TITLE_CONTEXT_FIELD = "_selected_crossref_title_context"
_AMBIGUOUS_TITLE_JOURNAL_VALIDATED_VIA = (
    "crossref:ambiguous_title_journal_boundary_certificate"
)
_AMBIGUOUS_TITLE_JOURNAL_RULE = "crossref-ambiguous-title-journal-boundary/v1"
_REGISTERED_TITLED_COORDINATE_VALIDATION = (
    "crossref:registered_coordinate_certificate"
)
_REGISTERED_TITLED_COORDINATE_RULE = "crossref-nlm-registered-coordinates/v1"
