# core/resolve/matching/titles.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title representation and comparison (facade over the titles_* modules)."""

import html
import html.entities
import re
import unicodedata
import xml.etree.ElementTree as ET

try:
    from .. import sources as _sources
except ImportError:  # direct execution
    from resolve import sources as _sources

try:
    from core.parse.citation_coordinates import (
        _surname_first_author_list_end,
    )
except ImportError:  # direct execution
    from parse.citation_coordinates import (
        _surname_first_author_list_end,
    )

from .titles_markup import (  # noqa: F401
    _MATHML_FRAGMENT_RE,
    _MATHML_NAMESPACE,
    _FACE_MARKUP_FRAGMENT_RE,
    _INLINE_STYLE_MARKUP_FRAGMENT_RE,
    _CROSSREF_ITALIC_EMPH_MARKUP_FRAGMENT_RE,
    _CROSSREF_LT_DELIMITER,
    _CROSSREF_GT_DELIMITER,
    _CROSSREF_EMPH_FRAME_RE,
    _CROSSREF_ITALIC_EMPH_OPEN_RE,
    _VISIBLE_XMLISH_TAG_RE,
    _QUALIFIED_RELATION_TAIL_RE,
    _PLAIN_QUALIFIED_RELATION_RE,
    _XMLISH_CONTEXT_TAG_RE,
    _COMPLETE_ENTITY_RE,
    _ENTITY_DECODED_EMPH_TAG_RE,
    _MATHML_MINUS,
    _decode_complete_entities,
    _decode_unframed_entities,
    _mathml_visible_text,
    _comparison_text_with_mathml,
    _valid_face_markup_fragment,
    _valid_inline_style_markup_fragment,
    _qualified_italic_variable_relation,
    _comparison_inline_markup_matches,
    _valid_comparison_inline_markup_fragment,
    _inside_markup_element,
    _comparison_text_with_valid_inline_markup,
    _comparison_text_with_valid_inline_styles,
    _inline_script_signature_tokens,
    _comparison_text_with_face_markup,
    _unicode_comparison_tokens,
    _SCIENTIFIC_OPERATOR_ASCII_PUNCTUATION,
    _SCIENTIFIC_DASHES,
    _scientific_comparison_tokens,
    _face_markup_comparison_tokens,
    _face_markup_token_sequence,
    _has_valid_inline_script,
    _scientific_operator_signature,
)
from .titles_scoring import (  # noqa: F401
    TITLE_MISMATCH_MAX,
    TITLE_WARN_MAX,
    TITLE_MIN_TOKENS,
    _title_pair_tokens,
    _titles_exactly_match,
    _has_literal_symbols,
    _comparison_needs_direct_score,
    _ORDINALS,
    _title_ordinals,
    _REJOIN_MAX_PIECES,
    _ALPHA_PIECES_RE,
    _rejoined_tokens,
    title_overlap,
    without_retraction_marker,
    cited_title_extends_record,
    title_flag,
    _MATHSCRIPT_UNICODE_LETTERS,
    _MATHSCRIPT_TEX_SINGLE_LETTER_RE,
    _same_script_math_title_serialization,
    _title_match_score,
    _title_key,
    _same_work_title_match,
    _title_key_contains,
    colon_suffix_title_match,
    _abbreviated_title_tokens,
    _raw_title_proof_tokens,
    _raw_title_proof_pair_tokens,
)
from .titles_containers import (  # noqa: F401
    _CORRECTION_RELATION_LABEL,
    _CORRECTION_RELATION_LEAD_PATTERNS,
    _CORRECTION_RELATION_SUFFIX,
    _CONTAINER_WORK_TYPES,
    _formal_correction_cited_title,
    _raw_entry_names_correction_candidate,
    _raw_in_container_title_tail,
    _candidate_title_is_container_tail,
    _raw_titleless_edited_container_tail,
    _is_explicit_edited_book_parent,
    _is_explicit_afterword_parent,
    _metadata_candidate_is_in_container,
)
from .titles_extraction import (  # noqa: F401
    _quoted_title_candidate_coverage,
    _QUOTED_TITLE_RE,
    _LOCATOR_TITLE_RE,
    _OPENS_MID_PHRASE_RE,
    _parsed_title_span_from_raw_entry,
    quoted_title,
    _short_quoted_title_identifier_fallback_match,
    _VANCOUVER_BARE_INITIAL_AUTHOR_ITEM,
    _article_title_candidate,
    _LOCATOR_ONLY_WORDS,
    _only_locator_words,
    _degraded_title,
    _raw_title_fallback,
    _repair_interleaved_title,
    _article_like_resolution_candidate,
)
