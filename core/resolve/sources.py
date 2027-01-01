#!/usr/bin/env python3
# core/resolve/sources.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
sources.py — management of retrieved sources: provenance manifest, file-to-reference
matcher with corroboration, normalisation to .txt.

Principle: the mapping "this file IS reference [n]" is not a model's act of faith.
Either it is deterministic (the file contains the DOI/PMID, or almost all tokens from
the bibliographic entry), or the model proposes and THIS code corroborates
(author+year / title present in the text). If not corroborated, no mapping:
it is flagged. Everything saved is recorded in the manifest as a PROVENANCE FACT,
never as a narrative.

Layout (in runs/<ts>/sources/):
  provided/<...>                     raw originals SUPPLIED BY THE USER (audit copy;
                                     the run stays self-contained). Downloads are NOT
                                     kept here — only their parsed text is saved.
  parsed/<ref_number>_<tier>_<origin>.txt
                                     normalised text of EVERY source (provided, fetched,
                                     web, OCR output). This is what preprocess/guard read.
  ocr_queue/<...>.unreadable.pdf     unreadable PDFs (scans) parked awaiting opt-in OCR;
                                     DELETED once OCR'd into parsed/ (see resolve_unreadable).
  (metadata lives in the run database; no JSON sidecar files are written)

tier   = fulltext | abstract | web        (reliability tier)
origin = user | crossref | europepmc | pubmed | unpaywall | openalex | core | arxiv | webfetch | websearch | googlebooks | manual
"""
import hashlib
import os
import re
import shutil
import tempfile
import threading
import unicodedata
import urllib.parse
import html as _html
from html.parser import HTMLParser
from datetime import date
from collections.abc import Iterator, Set

try:
    from core.infra.db.connection import serialized_source_mutation
    from core.fetch.storage import content_store
    from core.parse.manuscript_identity import bounded_front_matter
    from . import provider_config
    from core.infra.db import RunRepository
except ImportError:  # direct execution
    from infra.db.connection import serialized_source_mutation
    import content_store
    from parse.manuscript_identity import bounded_front_matter
    from resolve import provider_config
    from db import RunRepository

try:
    from .sources_constants import (
        AUTO_THRESHOLD, CONTENT_VERSIONS, CORROBORATE_THRESHOLD,
        DOCUMENT_IDENTITY_HEAD_CHARS, DOCUMENT_IDENTITY_SPLIT_TITLE_MAX_SPAN_RATIO,
        DOCUMENT_IDENTITY_SPLIT_TITLE_ORDERED_RATIO,
        DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP, DOCUMENT_IDENTITY_TITLE_THRESHOLD,
        NON_RECORD_VERSIONS, OCR_SUBDIR, OFFICIALLY_SURFACED_COPY, ORIGINS,
        PARSED_SUBDIR, PREPRINT_TITLE_THRESHOLD, PROVENANCE_RELATIONS, PROVIDED_SUBDIR,
        PROVISIONAL_SOURCE_VERSIONS, PUBLISHED_VERSION, TIERS, TIER_RANK,
        UNKNOWN_VERSION, _BASE_ORIGINS, _BOOTSTRAP_LOCK, _OriginRegistry,
        _provider_origins,
    )
    from .sources_versions import (
        _PREPRINT_PATTERN_CACHE, _VERSION_LABELS, _is_authoritative_pmc_fulltext_url,
        _preprint_doi_patterns, _preprint_markers, _url_host, content_version_for,
        host_is_preprint, infer_provenance_relation, non_record_identity_note,
        normalize_content_version, preprint_identity_ok, ref_is_preprint,
    )
    from .sources_identity_text import (
        LOCATOR_TITLE_RE, _BIBLIOGRAPHY_HEADING_RE, _IDENTITY_HTML_BLOCK_TAGS,
        _IDENTITY_HTML_HIDDEN_TAGS, _IDENTITY_HTML_TAGS, _IDENTITY_INLINE_STYLE_TAGS,
        _IDENTITY_SCRIPT_MARKERS, _IdentityVisibleHTMLParser, _OUTLINE_HEADING_RE,
        _OUTLINE_LINE_RE, _OUTLINE_MARKER, _STOP, _TITLE_FUNCTION_WORDS, _WORD,
        _bibliography_heading_position, _identity_bibliography_heading_position,
        _identity_comparison_phrase, _identity_comparison_tokens, _identity_decode_data,
        _identity_distinctive_tokens, _identity_normalized_text, _identity_visible_text,
        _is_contents_outline_entry, _is_latin_letter, _norm, _phrase_text,
        _phrase_words, _title_in_body_after_outline, _tokens, _venue_aliases_from_ref,
        probe_title_is_usable,
    )
    from .sources_identity_titles import (
        _CITATION_TITLE_TOKEN_RE, _INLINE_MARKUP_RE,
        _OBSERVED_RESOLVED_TITLE_VARIANT_WORDS, _citation_owned_title_span,
        _citation_title_token_key, _citation_title_tokens, _expected_probe_title,
        _expected_probe_title_info, _first_author_surname,
        _front_matter_before_abstract, _has_spaced_hyphen_artifact,
        _ordered_title_window, _resolved_title_is_citation_function_word_variant,
        _strip_leading_parenthesized_page_range, _title_is_isolated_in_head, _title_key,
    )
    from .sources_identity_coordinate import (
        _coordinate_identity_proof_state, _coordinate_record_document_probe,
        _layout_split_context_signals,
    )
    from .sources_identity_probe import (
        _document_identity_probe_for_title, corroborate, document_identity_probe,
        manuscript_title_identity_probe,
    )
    from .sources_identity_context import (
        _DOI_SHAPE_RE, _DOI_URL_HOSTS, _doi_url_value,
        _identity_context_identifiers_conflict, weak_metadata_abstract_invalidated,
    )
    from .sources_repo import (
        _ensure_reference, _now, _repo_open, _repo_require, _source_text_id,
        ocr_queue_dir, parsed_dir, provided_dir,
    )
    from .sources_arxiv import (
        _ARXIV_CITATION_IDENTIFIER_IN_TEXT_RE, _ARXIV_HEADER_BOUNDARY_RE,
        _ARXIV_HEADER_RE, _ARXIV_ID, _ARXIV_ID_VERSION_RE,
        _arxiv_citation_identifier_scope, _arxiv_citation_title_spans,
        _arxiv_header_date, _arxiv_identifier, _arxiv_identifier_from_doi,
        _arxiv_identifier_from_url, _arxiv_ref_identifiers, _arxiv_version_for_source,
        _bounded_arxiv_header_area, _explicit_arxiv_citation_revisions,
    )
    from .sources_store import (
        _after_materialization_replace, _reconcile_existing_materializations, _safe,
        _stored_structure_flags, best_by_tier, best_for, delete_text, load_manifest,
        materialize_cached_text, reconcile_materialized_texts, save_manifest,
        store_text,
    )
    from .sources_unreadable import (
        load_unreadable, park_unreadable, resolve_unreadable, save_unreadable,
        store_provided_raw,
    )
except ImportError:  # direct execution fallback
    from resolve.sources_constants import (
        AUTO_THRESHOLD, CONTENT_VERSIONS, CORROBORATE_THRESHOLD,
        DOCUMENT_IDENTITY_HEAD_CHARS, DOCUMENT_IDENTITY_SPLIT_TITLE_MAX_SPAN_RATIO,
        DOCUMENT_IDENTITY_SPLIT_TITLE_ORDERED_RATIO,
        DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP, DOCUMENT_IDENTITY_TITLE_THRESHOLD,
        NON_RECORD_VERSIONS, OCR_SUBDIR, OFFICIALLY_SURFACED_COPY, ORIGINS,
        PARSED_SUBDIR, PREPRINT_TITLE_THRESHOLD, PROVENANCE_RELATIONS, PROVIDED_SUBDIR,
        PROVISIONAL_SOURCE_VERSIONS, PUBLISHED_VERSION, TIERS, TIER_RANK,
        UNKNOWN_VERSION, _BASE_ORIGINS, _BOOTSTRAP_LOCK, _OriginRegistry,
        _provider_origins,
    )
    from resolve.sources_versions import (
        _PREPRINT_PATTERN_CACHE, _VERSION_LABELS, _is_authoritative_pmc_fulltext_url,
        _preprint_doi_patterns, _preprint_markers, _url_host, content_version_for,
        host_is_preprint, infer_provenance_relation, non_record_identity_note,
        normalize_content_version, preprint_identity_ok, ref_is_preprint,
    )
    from resolve.sources_identity_text import (
        LOCATOR_TITLE_RE, _BIBLIOGRAPHY_HEADING_RE, _IDENTITY_HTML_BLOCK_TAGS,
        _IDENTITY_HTML_HIDDEN_TAGS, _IDENTITY_HTML_TAGS, _IDENTITY_INLINE_STYLE_TAGS,
        _IDENTITY_SCRIPT_MARKERS, _IdentityVisibleHTMLParser, _OUTLINE_HEADING_RE,
        _OUTLINE_LINE_RE, _OUTLINE_MARKER, _STOP, _TITLE_FUNCTION_WORDS, _WORD,
        _bibliography_heading_position, _identity_bibliography_heading_position,
        _identity_comparison_phrase, _identity_comparison_tokens, _identity_decode_data,
        _identity_distinctive_tokens, _identity_normalized_text, _identity_visible_text,
        _is_contents_outline_entry, _is_latin_letter, _norm, _phrase_text,
        _phrase_words, _title_in_body_after_outline, _tokens, _venue_aliases_from_ref,
        probe_title_is_usable,
    )
    from resolve.sources_identity_titles import (
        _CITATION_TITLE_TOKEN_RE, _INLINE_MARKUP_RE,
        _OBSERVED_RESOLVED_TITLE_VARIANT_WORDS, _citation_owned_title_span,
        _citation_title_token_key, _citation_title_tokens, _expected_probe_title,
        _expected_probe_title_info, _first_author_surname,
        _front_matter_before_abstract, _has_spaced_hyphen_artifact,
        _ordered_title_window, _resolved_title_is_citation_function_word_variant,
        _strip_leading_parenthesized_page_range, _title_is_isolated_in_head, _title_key,
    )
    from resolve.sources_identity_coordinate import (
        _coordinate_identity_proof_state, _coordinate_record_document_probe,
        _layout_split_context_signals,
    )
    from resolve.sources_identity_probe import (
        _document_identity_probe_for_title, corroborate, document_identity_probe,
        manuscript_title_identity_probe,
    )
    from resolve.sources_identity_context import (
        _DOI_SHAPE_RE, _DOI_URL_HOSTS, _doi_url_value,
        _identity_context_identifiers_conflict, weak_metadata_abstract_invalidated,
    )
    from resolve.sources_repo import (
        _ensure_reference, _now, _repo_open, _repo_require, _source_text_id,
        ocr_queue_dir, parsed_dir, provided_dir,
    )
    from resolve.sources_arxiv import (
        _ARXIV_CITATION_IDENTIFIER_IN_TEXT_RE, _ARXIV_HEADER_BOUNDARY_RE,
        _ARXIV_HEADER_RE, _ARXIV_ID, _ARXIV_ID_VERSION_RE,
        _arxiv_citation_identifier_scope, _arxiv_citation_title_spans,
        _arxiv_header_date, _arxiv_identifier, _arxiv_identifier_from_doi,
        _arxiv_identifier_from_url, _arxiv_ref_identifiers, _arxiv_version_for_source,
        _bounded_arxiv_header_area, _explicit_arxiv_citation_revisions,
    )
    from resolve.sources_store import (
        _after_materialization_replace, _reconcile_existing_materializations, _safe,
        _stored_structure_flags, best_by_tier, best_for, delete_text, load_manifest,
        materialize_cached_text, reconcile_materialized_texts, save_manifest,
        store_text,
    )
    from resolve.sources_unreadable import (
        load_unreadable, park_unreadable, resolve_unreadable, save_unreadable,
        store_provided_raw,
    )
