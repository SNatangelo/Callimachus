#!/usr/bin/env python3
# core/parse/parsing_common.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
parsing_common.py — Pure, format-independent parsing helpers.

These functions operate on text regardless of the source format (PDF, TXT,
DOCX, LaTeX, Markdown).  They are shared by format_handlers families and
by citation_schemes — neither should depend on parse_manuscript directly.
"""

import re
import unicodedata
import urllib.parse
import uuid
import warnings

if __package__:
    from .provenance.markers import (
        STRUCTURAL_TABLE_SENTINEL, STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
        PAGE_LAYOUT_INTERRUPTION_SENTINEL, PAGE_LAYOUT_REPAIRED_SENTINEL,
    )
    from .provenance.sentences import SegmentedSentences, _lineage_for_sentences
else:  # Existing direct-module execution path.
    from provenance.markers import (
        STRUCTURAL_TABLE_SENTINEL, STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
        PAGE_LAYOUT_INTERRUPTION_SENTINEL, PAGE_LAYOUT_REPAIRED_SENTINEL,
    )
    from provenance.sentences import SegmentedSentences, _lineage_for_sentences

# Layout-recognition and numeric-range helpers live in dedicated modules;
# they are re-exported here so existing importers keep working.
if __package__:
    from .ranges import (
        RANGE_DASHES, NUMBER_RUN, _expand_numbers,
    )
    from .layout.labels import (
        _NUMBERED_HEADING_RE, _HEADING_NUMBER_ONLY_RE, _HEADING_TITLE_HINT_RE,
        _FLOAT_LABEL_RE, _FLOAT_PROSE_SHOWS_RE, _SHORT_UNPUNCT_RE, _LAYOUT_CONNECTORS,
        _TABLE_VALUE_LINE_RE, _is_float_label, _COMPLETE_PROSE_END_RE,
        _contains_complete_prose, _contains_complete_physical_sentence,
        _split_numbered_heading, _looks_like_layout_label, _is_post_table_heading,
        _POSTFIX_MARKER_LINE_RE, _is_heading_after_postfix_marker,
    )
    from .layout.checklist import (
        _CHECKLIST_ITEM_LINE_RE, _CHECKLIST_ALPHA_LABEL_RE, _CHECKLIST_TERMINATORS,
        _PAGE_NUMBER_CELL_RE, _checklist_label, _coherent_checklist_label_sequence,
        _is_structural_checklist_header, _structural_checklist_regions,
    )
    from .layout.isolation import (
        _interleaved_page_continuation_starts, isolate_interleaved_page_continuations,
        _isolate_layout_lines,
    )
else:  # Existing direct-module execution path.
    from ranges import (
        RANGE_DASHES, NUMBER_RUN, _expand_numbers,
    )
    from layout.labels import (
        _NUMBERED_HEADING_RE, _HEADING_NUMBER_ONLY_RE, _HEADING_TITLE_HINT_RE,
        _FLOAT_LABEL_RE, _FLOAT_PROSE_SHOWS_RE, _SHORT_UNPUNCT_RE, _LAYOUT_CONNECTORS,
        _TABLE_VALUE_LINE_RE, _is_float_label, _COMPLETE_PROSE_END_RE,
        _contains_complete_prose, _contains_complete_physical_sentence,
        _split_numbered_heading, _looks_like_layout_label, _is_post_table_heading,
        _POSTFIX_MARKER_LINE_RE, _is_heading_after_postfix_marker,
    )
    from layout.checklist import (
        _CHECKLIST_ITEM_LINE_RE, _CHECKLIST_ALPHA_LABEL_RE, _CHECKLIST_TERMINATORS,
        _PAGE_NUMBER_CELL_RE, _checklist_label, _coherent_checklist_label_sequence,
        _is_structural_checklist_header, _structural_checklist_regions,
    )
    from layout.isolation import (
        _interleaved_page_continuation_starts, isolate_interleaved_page_continuations,
        _isolate_layout_lines,
    )

# Bibliography-segmentation and sentence-segmentation helpers live in dedicated
# modules; they are re-exported here so existing importers keep working.
if __package__:
    from .biblio.lines import (
        _AY_YEAR, _clean_biblio_line, _RUNNING_HEADER_RE, _FURTHER_READING_RE,
        _is_biblio_noise_line, _is_biblio_tail_line, _INITIAL_CLUSTER,
        _AY_NAME_PARTICLES, _looks_authoryear_ref_start, _merge_hyphen_wraps,
        _PUBLISHER_RE, _REF_MARKER_RE, _has_biblio_signal, _is_prose_like,
        _line_has_ref_marker, _AY_ENTRY_DATE, _DATED_START_RE, _PAREN_YEAR_RE,
    )
    from .biblio.label_sequence import (
        _end_before_steps, _keep_sequential_labels, _restarts, _is_year, joined_entries,
        drop_wrapped_numbers, drop_wrapped_years,
    )
    from .biblio.numbering import (
        _NUM_SEPARATOR, _NUM_MARKER, _REF_ENTRY_NUM_RE, _entry_num, _LONE_NUM_RE,
        _entry_start_num, _opaque_numeric_entry_has_substantive_body,
        _OPAQUE_KEY_ENTRY_RE, _OPAQUE_KEY_LABEL_ONLY_RE, _OPAQUE_PAGE_FOOTER_RE,
        _OPAQUE_APPENDIX_LABEL_RE, _OPAQUE_PAGE_NUMBER_RE, _opaque_key_entry_match_at,
        _opaque_keyed_spine_status, _opaque_key_entry_resumes,
        _opaque_page_furniture_end, _loose_numbered_matches, _loose_spine_trusted,
        list_above_other_labels, with_plain_raised_labels,
        _drop_hyphen_wrapped_labels,
    )
    from .biblio.two_lists import two_lists_from_one
    from .biblio.doi_wraps import (
        _SUBMISSION_FOOTER_RE, _is_submission_footer, _DOI_HEAD_RE, _DOI_CONT_RE,
        _DOI_REGISTRANT_WRAP_RE, _DOI_RESOLVER_HOSTS, _SHORT_MIDPATH_WRAP_RE,
        _rejoin_short_midpath_wrap, _rejoin_wrapped_doi_registrant,
        _complete_truncated_doi_url, _doi_continuation, _rejoin_wrapped_doi,
        _trim_citation_doi_wrappers, _rejoin_wrapped_doi_once,
    )
    from .biblio.entries import (
        _entry_spine, _wraps_previous_line, _interposed_body_spans,
        _headerless_interposed_body_spans, _foreign_run, _numbered_entry_content,
        _numbered_entry_has_bibliographic_shape, _numbered_bibliography_entries,
        _numbered_bibliography_continues,
    )
    from .biblio.boundary import (
        _numbered_refs_resume, _strong_authoryear_spine, _authoryear_list_resumes,
        _APPENDIX_FOR_QUOTED_TITLE_START_RE,
        _is_short_multiline_quoted_appendix_heading, _authoryear_refs_resume,
        _is_structured_peer_review_end, _appendix_table_boundary,
        _find_biblio_end_index,
    )
    from .biblio.headings import (
        _headerless_bibliography_evidence_lines, _authoryear_entry_count,
        _opaque_bibliography_entry_count, _region_has_sustained_bibliography_spine,
        _region_has_bibliography_entry, _select_biblio_heading_index,
        _cut_at_last_biblio_heading,
    )
    from .biblio.scoped import (
        _SCOPED_BIBLIOGRAPHY_HEADING_RE, _SCOPED_SECTION_HEADING_RE,
        _EXPLICIT_SCOPE_HEADING_RE, _SCOPED_DATE_CONTINUATION_RE, _scope_key,
        _scoped_bibliography_heading, _explicit_scope_heading,
        _numbered_section_heading, _root_numbered_scope_heading, _scoped_list_boundary,
        _split_scoped_bibliographies,
    )
    from .sentence_segmentation import (
        _PAR_STRUCTURE_RE, _par_in_equation_context, _brk_in_formula_context,
        _INITIAL_IN_CITE_RE, default_segment_sentences,
    )
else:  # Existing direct-module execution path.
    from biblio.lines import (
        _AY_YEAR, _clean_biblio_line, _RUNNING_HEADER_RE, _FURTHER_READING_RE,
        _is_biblio_noise_line, _is_biblio_tail_line, _INITIAL_CLUSTER,
        _AY_NAME_PARTICLES, _looks_authoryear_ref_start, _merge_hyphen_wraps,
        _PUBLISHER_RE, _REF_MARKER_RE, _has_biblio_signal, _is_prose_like,
        _line_has_ref_marker, _AY_ENTRY_DATE, _DATED_START_RE, _PAREN_YEAR_RE,
    )
    from biblio.label_sequence import (
        _end_before_steps, _keep_sequential_labels, _restarts, _is_year, joined_entries,
        drop_wrapped_numbers, drop_wrapped_years,
    )
    from biblio.numbering import (
        _NUM_SEPARATOR, _NUM_MARKER, _REF_ENTRY_NUM_RE, _entry_num, _LONE_NUM_RE,
        _entry_start_num, _opaque_numeric_entry_has_substantive_body,
        _OPAQUE_KEY_ENTRY_RE, _OPAQUE_KEY_LABEL_ONLY_RE, _OPAQUE_PAGE_FOOTER_RE,
        _OPAQUE_APPENDIX_LABEL_RE, _OPAQUE_PAGE_NUMBER_RE, _opaque_key_entry_match_at,
        _opaque_keyed_spine_status, _opaque_key_entry_resumes,
        _opaque_page_furniture_end, _loose_numbered_matches, _loose_spine_trusted,
        list_above_other_labels, with_plain_raised_labels,
        _drop_hyphen_wrapped_labels,
    )
    from biblio.two_lists import two_lists_from_one
    from biblio.doi_wraps import (
        _SUBMISSION_FOOTER_RE, _is_submission_footer, _DOI_HEAD_RE, _DOI_CONT_RE,
        _DOI_REGISTRANT_WRAP_RE, _DOI_RESOLVER_HOSTS, _SHORT_MIDPATH_WRAP_RE,
        _rejoin_short_midpath_wrap, _rejoin_wrapped_doi_registrant,
        _complete_truncated_doi_url, _doi_continuation, _rejoin_wrapped_doi,
        _trim_citation_doi_wrappers, _rejoin_wrapped_doi_once,
    )
    from biblio.entries import (
        _entry_spine, _wraps_previous_line, _interposed_body_spans,
        _headerless_interposed_body_spans, _foreign_run, _numbered_entry_content,
        _numbered_entry_has_bibliographic_shape, _numbered_bibliography_entries,
        _numbered_bibliography_continues,
    )
    from biblio.boundary import (
        _numbered_refs_resume, _strong_authoryear_spine, _authoryear_list_resumes,
        _APPENDIX_FOR_QUOTED_TITLE_START_RE,
        _is_short_multiline_quoted_appendix_heading, _authoryear_refs_resume,
        _is_structured_peer_review_end, _appendix_table_boundary,
        _find_biblio_end_index,
    )
    from biblio.headings import (
        _headerless_bibliography_evidence_lines, _authoryear_entry_count,
        _opaque_bibliography_entry_count, _region_has_sustained_bibliography_spine,
        _region_has_bibliography_entry, _select_biblio_heading_index,
        _cut_at_last_biblio_heading,
    )
    from biblio.scoped import (
        _SCOPED_BIBLIOGRAPHY_HEADING_RE, _SCOPED_SECTION_HEADING_RE,
        _EXPLICIT_SCOPE_HEADING_RE, _SCOPED_DATE_CONTINUATION_RE, _scope_key,
        _scoped_bibliography_heading, _explicit_scope_heading,
        _numbered_section_heading, _root_numbered_scope_heading, _scoped_list_boundary,
        _split_scoped_bibliographies,
    )
    from sentence_segmentation import (
        _PAR_STRUCTURE_RE, _par_in_equation_context, _brk_in_formula_context,
        _INITIAL_IN_CITE_RE, default_segment_sentences,
    )

try:
    import core.parse.parser_text as parser_text
except ImportError:
    import parser_text

try:
    from core.parse import reference_readers
except ImportError:  # direct execution fallback
    import reference_readers

try:
    from core.parse.citation_coordinates import (
        _container_suffix_is_closed,
        _has_closed_issue_scalar_postyear_tuple,
        _has_closed_parenthesized_journal_tuple,
        _has_closed_pre_year_colon_journal_tuple,
        _has_source_spanned_title_bounded_terminal_scalar,
        extract_cited_coordinates,
    )
except ImportError:  # direct execution fallback
    from citation_coordinates import (
        _container_suffix_is_closed,
        _has_closed_issue_scalar_postyear_tuple,
        _has_closed_parenthesized_journal_tuple,
        _has_closed_pre_year_colon_journal_tuple,
        _has_source_spanned_title_bounded_terminal_scalar,
        extract_cited_coordinates,
    )


# Reference-parsing responsibilities live in dedicated modules; every name is
# re-exported here so existing importers and patch targets keep working.
if __package__:
    from .reference_year_terminal import (
        _TERMINAL_ISSUE_PAGE_RANGE_YEAR_RE, _TERMINAL_VOLUME_PAGE_RANGE_YEAR_RE,
        _TITLE_EMBEDDED_PAGE_RANGE_YEAR_RE, _CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE,
        _coordinate_span_matches, _closed_journal_range_matches_year, _literal_title_span,
        _literal_title_terminal_journal_year, _terminal_issue_page_range_year,
    )
    from .title_extraction_base import (
        _split_prose_entry_parts, _split_before_year, _TITLE_TAIL_RE, _trim_title_tail,
        _title_after_initials, _is_title_fragment, _GENERIC_TITLE_IDENTIFIER_PREFIX_RE,
        _starts_with_reference_identifier, _is_generic_identifier_or_year_candidate,
        _TRAILING_COAUTHOR_RE, _strip_trailing_coauthor, _PDF_RIGHTS_NOTICE_LINE_RE,
        _strip_pdf_rights_notice_for_title, _SOFT_HYPHEN_BREAK_RE,
        _join_soft_hyphen_breaks, _STRICT_AIP_QUOTED_TITLE_RE,
        _CLOSED_INITIAL_QUOTED_ARTICLE_RE, _CLOSED_LABELED_ARTICLE_MONTH_RE,
        _CLOSED_LABELED_ARTICLE_TERMINAL_DATE_RE, _VANCOUVER_UNDOTTED_INITIAL_TITLE_RE,
        _extract_vancouver_undotted_initial_title, _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE,
        _VANCOUVER_TERMINAL_INITIAL_HEAD_RE, _VANCOUVER_SINGLE_TERMINAL_INITIAL_HEAD_RE,
        _VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME,
        _VANCOUVER_SINGLE_INITIAL_AUTHOR_CONTINUATION_RE,
        _VANCOUVER_SINGLE_TERMINAL_INITIAL_PREPRINT_TAIL_RE,
        _VANCOUVER_SINGLE_TERMINAL_INITIAL_ARTICLE_TAIL_RE,
        _VANCOUVER_SINGLE_TERMINAL_INITIAL_WEB_TAIL_RE,
        _VANCOUVER_SINGLE_TERMINAL_INITIAL_BOOK_TAIL_RE,
        _VANCOUVER_TERMINAL_INITIAL_COMPACT_ARTICLE_TAIL_RE,
        _VANCOUVER_UNDOTTED_INITIAL_NAME, _VANCOUVER_UNDOTTED_INITIAL_AUTHOR,
        _VANCOUVER_UNDOTTED_INITIAL_TERMINAL_HEAD_RE,
        _VANCOUVER_TERMINAL_YEAR_TITLE_TAIL_RE,
        _match_vancouver_terminal_initial_compact_article,
        _strip_vancouver_terminal_doi_url, _extract_vancouver_undotted_terminal_year_title,
        _extract_vancouver_terminal_initial_title, _COMMA_INITIAL_UPPER,
        _COMMA_INITIAL_NAME_TOKEN, _COMMA_INITIAL_SURNAME, _COMMA_INITIAL_ATOM,
        _COMMA_INITIAL_SEQUENCE, _COMMA_INITIAL_SUFFIX, _COMMA_INITIAL_AUTHOR,
        _COMMA_INITIAL_GIVEN_AUTHOR, _COMMA_INITIAL_AUTHOR_SEPARATOR,
        _COMMA_INITIAL_AUTHOR_HEAD_RE, _CLOSED_LABELED_ARTICLE_ENTRY_RE,
        _COLLECTIVE_AUTHOR_LABEL_RE, _COLLECTIVE_PERSONAL_HEAD_RE,
        _COMMA_INITIAL_UNCERTAIN_CONTINUATION_RE,
    )
    from .title_extraction_comma_initial import (
        _collective_personal_author_head, _closed_source_author_head_end,
        _compact_terminal_venue_prefix_start, _closed_journal_title_extent,
        _ET_AL_AUTHOR_HEAD_RE, _ARTICLE_LOCATOR_TAIL_RE,
        _INITIALIZED_AUTHOR_MIXED_ABBREVIATION_CONTAINER_RE,
        _extract_comma_initial_author_title,
        _is_closed_comma_initial_article_without_title,
        _extract_comma_initial_author_edited_chapter_title,
        _extract_comma_initial_author_book_title,
        _recognize_comma_initial_in_container_entry,
    )
    from .authoryear_boundaries import (
        _HANGING_YEAR_RE, _HANGING_AUTHOR_RE, _is_hanging_author_line,
        _split_hanging_authoryear_references, _page_furniture_lines, _dated_entry_start,
        _HANGING_AUTHORS_RE, _CONTINUES_AUTHORS_RE, _LINE_LEFT_OPEN_RE,
        _SPLIT_SURNAME_LINE_RE, _SPLIT_INITIAL_LINE_RE, _SPLIT_YEAR_LINE_RE,
        _AUTHOR_RUN_NAME, _INITIAL_FIRST_AUTHOR_ITEM, _INITIAL_FIRST_AUTHOR_LIST_RE,
        _AUTHOR_RUN_INITIALS, _AUTHOR_RUN_ITEM, _AUTHOR_RUN_SEPARATOR, _AUTHOR_RUN_LIST_RE,
        _AUTHOR_RUN_INITIALS_RE, _AUTHOR_RUN_DATE_RE, _AUTHOR_RUN_MAX_LINES,
        _AUTHOR_RUN_MAX_CHARS, _author_run_date_follows, _author_run_open_list,
        _author_run_continuation_span, _initial_first_author_entry_end,
        _continues_author_list, _split_surname_initial_year_start,
        _COLON_INITIAL_AUTHOR_HEAD_RE, _COLON_AUTHOR_PUBLICATION_TUPLE_RE,
        _COLON_SOFTWARE_TYPE_RE, _colon_spine_tail_is_closed, _closed_colon_author_entry,
        _closed_colon_author_title, _closed_colon_author_spine_refs,
    )
    from .title_extraction import (
        _extract_author_date_place_imprint_title, _CUREUS_AUTHOR_TITLE_RE,
        _extract_cureus_title, _APA_QUESTION_JOURNAL_TAIL_RE,
        _extract_apa_question_journal_title, _extract_strict_aip_quoted_title,
        _recognize_closed_labeled_article, _EDITED_ORIGINAL_WORK_TITLE_RE,
        _extract_edited_original_work_title, _CHICAGO_HANGING_HEAD_RE,
        _CHICAGO_HANGING_QUOTED_CHAPTER_RE, _CHICAGO_HANGING_QUOTED_DATE_RE,
        _CHICAGO_HANGING_BOOK_RE, _CHICAGO_HANGING_TRANSLATED_BOOK_RE,
        _extract_chicago_hanging_title, _extract_semicolon_initial_title,
        _extract_comma_year_volume_title, _CORPORATE_NUMBERED_REPORT_RE,
        _closed_quoted_proceedings_title, _closed_quoted_preprint_title,
        _closed_colon_series_or_proceedings_title, _bounded_wrapped_citation_url,
        _extract_title_heuristic, _extract_title,
    )
    from .reference_classification import (
        _INDEXABILITY_RANK, apply_reference_readers, _align_bibliographic_parse,
        _classify_reference, _REFERENCE_WORK_DOI_RE, _classify_by_text, _extract_arxiv_doi,
    )
    from .reference_year_historical import (
        _terminal_publisher_year, _TERMINAL_PAGINATED_PUBLICATION_YEAR_RE,
        _CLOSED_YEAR_RANGE_RE, _terminal_paginated_publication_year, _HISTORICAL_YEAR_RE,
        _historical_publication_year,
    )
    from .body_bibliography_split import (
        _HEADERLESS_BIBLIOGRAPHY_ENTRY_COUNT, _HEADERLESS_LOCATOR_COORDINATE_KINDS,
        _headerless_entry_has_bibliographic_shape,
        _headerless_entry_has_closed_identifier_citation,
        _headerless_bibliography_start_index, default_split_body_bibliography,
        _coalesce_yearless_splits,
    )
    from .authoryear_split import (
        _authoryear_entry_starts, mark_further_reading, _split_authoryear_references,
        _truncate_bleed,
    )
    from .reference_builder import (
        _make_reference, _parse_opaque_keyed_references, _merge_standalone_doi_url,
    )
else:  # Existing direct-module execution path.
    from reference_year_terminal import (
        _TERMINAL_ISSUE_PAGE_RANGE_YEAR_RE, _TERMINAL_VOLUME_PAGE_RANGE_YEAR_RE,
        _TITLE_EMBEDDED_PAGE_RANGE_YEAR_RE, _CLOSED_TERMINAL_VENUE_YEAR_VOLUME_RE,
        _coordinate_span_matches, _closed_journal_range_matches_year, _literal_title_span,
        _literal_title_terminal_journal_year, _terminal_issue_page_range_year,
    )
    from title_extraction_base import (
        _split_prose_entry_parts, _split_before_year, _TITLE_TAIL_RE, _trim_title_tail,
        _title_after_initials, _is_title_fragment, _GENERIC_TITLE_IDENTIFIER_PREFIX_RE,
        _starts_with_reference_identifier, _is_generic_identifier_or_year_candidate,
        _TRAILING_COAUTHOR_RE, _strip_trailing_coauthor, _PDF_RIGHTS_NOTICE_LINE_RE,
        _strip_pdf_rights_notice_for_title, _SOFT_HYPHEN_BREAK_RE,
        _join_soft_hyphen_breaks, _STRICT_AIP_QUOTED_TITLE_RE,
        _CLOSED_INITIAL_QUOTED_ARTICLE_RE, _CLOSED_LABELED_ARTICLE_MONTH_RE,
        _CLOSED_LABELED_ARTICLE_TERMINAL_DATE_RE, _VANCOUVER_UNDOTTED_INITIAL_TITLE_RE,
        _extract_vancouver_undotted_initial_title, _VANCOUVER_TERMINAL_INITIAL_AUTHOR_RE,
        _VANCOUVER_TERMINAL_INITIAL_HEAD_RE, _VANCOUVER_SINGLE_TERMINAL_INITIAL_HEAD_RE,
        _VANCOUVER_SINGLE_INITIAL_CONTINUATION_NAME,
        _VANCOUVER_SINGLE_INITIAL_AUTHOR_CONTINUATION_RE,
        _VANCOUVER_SINGLE_TERMINAL_INITIAL_PREPRINT_TAIL_RE,
        _VANCOUVER_SINGLE_TERMINAL_INITIAL_ARTICLE_TAIL_RE,
        _VANCOUVER_SINGLE_TERMINAL_INITIAL_WEB_TAIL_RE,
        _VANCOUVER_SINGLE_TERMINAL_INITIAL_BOOK_TAIL_RE,
        _VANCOUVER_TERMINAL_INITIAL_COMPACT_ARTICLE_TAIL_RE,
        _VANCOUVER_UNDOTTED_INITIAL_NAME, _VANCOUVER_UNDOTTED_INITIAL_AUTHOR,
        _VANCOUVER_UNDOTTED_INITIAL_TERMINAL_HEAD_RE,
        _VANCOUVER_TERMINAL_YEAR_TITLE_TAIL_RE,
        _match_vancouver_terminal_initial_compact_article,
        _strip_vancouver_terminal_doi_url, _extract_vancouver_undotted_terminal_year_title,
        _extract_vancouver_terminal_initial_title, _COMMA_INITIAL_UPPER,
        _COMMA_INITIAL_NAME_TOKEN, _COMMA_INITIAL_SURNAME, _COMMA_INITIAL_ATOM,
        _COMMA_INITIAL_SEQUENCE, _COMMA_INITIAL_SUFFIX, _COMMA_INITIAL_AUTHOR,
        _COMMA_INITIAL_GIVEN_AUTHOR, _COMMA_INITIAL_AUTHOR_SEPARATOR,
        _COMMA_INITIAL_AUTHOR_HEAD_RE, _CLOSED_LABELED_ARTICLE_ENTRY_RE,
        _COLLECTIVE_AUTHOR_LABEL_RE, _COLLECTIVE_PERSONAL_HEAD_RE,
        _COMMA_INITIAL_UNCERTAIN_CONTINUATION_RE,
    )
    from title_extraction_comma_initial import (
        _collective_personal_author_head, _closed_source_author_head_end,
        _compact_terminal_venue_prefix_start, _closed_journal_title_extent,
        _ET_AL_AUTHOR_HEAD_RE, _ARTICLE_LOCATOR_TAIL_RE,
        _INITIALIZED_AUTHOR_MIXED_ABBREVIATION_CONTAINER_RE,
        _extract_comma_initial_author_title,
        _is_closed_comma_initial_article_without_title,
        _extract_comma_initial_author_edited_chapter_title,
        _extract_comma_initial_author_book_title,
        _recognize_comma_initial_in_container_entry,
    )
    from authoryear_boundaries import (
        _HANGING_YEAR_RE, _HANGING_AUTHOR_RE, _is_hanging_author_line,
        _split_hanging_authoryear_references, _page_furniture_lines, _dated_entry_start,
        _HANGING_AUTHORS_RE, _CONTINUES_AUTHORS_RE, _LINE_LEFT_OPEN_RE,
        _SPLIT_SURNAME_LINE_RE, _SPLIT_INITIAL_LINE_RE, _SPLIT_YEAR_LINE_RE,
        _AUTHOR_RUN_NAME, _INITIAL_FIRST_AUTHOR_ITEM, _INITIAL_FIRST_AUTHOR_LIST_RE,
        _AUTHOR_RUN_INITIALS, _AUTHOR_RUN_ITEM, _AUTHOR_RUN_SEPARATOR, _AUTHOR_RUN_LIST_RE,
        _AUTHOR_RUN_INITIALS_RE, _AUTHOR_RUN_DATE_RE, _AUTHOR_RUN_MAX_LINES,
        _AUTHOR_RUN_MAX_CHARS, _author_run_date_follows, _author_run_open_list,
        _author_run_continuation_span, _initial_first_author_entry_end,
        _continues_author_list, _split_surname_initial_year_start,
        _COLON_INITIAL_AUTHOR_HEAD_RE, _COLON_AUTHOR_PUBLICATION_TUPLE_RE,
        _COLON_SOFTWARE_TYPE_RE, _colon_spine_tail_is_closed, _closed_colon_author_entry,
        _closed_colon_author_title, _closed_colon_author_spine_refs,
    )
    from title_extraction import (
        _extract_author_date_place_imprint_title, _CUREUS_AUTHOR_TITLE_RE,
        _extract_cureus_title, _APA_QUESTION_JOURNAL_TAIL_RE,
        _extract_apa_question_journal_title, _extract_strict_aip_quoted_title,
        _recognize_closed_labeled_article, _EDITED_ORIGINAL_WORK_TITLE_RE,
        _extract_edited_original_work_title, _CHICAGO_HANGING_HEAD_RE,
        _CHICAGO_HANGING_QUOTED_CHAPTER_RE, _CHICAGO_HANGING_QUOTED_DATE_RE,
        _CHICAGO_HANGING_BOOK_RE, _CHICAGO_HANGING_TRANSLATED_BOOK_RE,
        _extract_chicago_hanging_title, _extract_semicolon_initial_title,
        _extract_comma_year_volume_title, _CORPORATE_NUMBERED_REPORT_RE,
        _closed_quoted_proceedings_title, _closed_quoted_preprint_title,
        _closed_colon_series_or_proceedings_title, _bounded_wrapped_citation_url,
        _extract_title_heuristic, _extract_title,
    )
    from reference_classification import (
        _INDEXABILITY_RANK, apply_reference_readers, _align_bibliographic_parse,
        _classify_reference, _REFERENCE_WORK_DOI_RE, _classify_by_text, _extract_arxiv_doi,
    )
    from reference_year_historical import (
        _terminal_publisher_year, _TERMINAL_PAGINATED_PUBLICATION_YEAR_RE,
        _CLOSED_YEAR_RANGE_RE, _terminal_paginated_publication_year, _HISTORICAL_YEAR_RE,
        _historical_publication_year,
    )
    from body_bibliography_split import (
        _HEADERLESS_BIBLIOGRAPHY_ENTRY_COUNT, _HEADERLESS_LOCATOR_COORDINATE_KINDS,
        _headerless_entry_has_bibliographic_shape,
        _headerless_entry_has_closed_identifier_citation,
        _headerless_bibliography_start_index, default_split_body_bibliography,
        _coalesce_yearless_splits,
    )
    from authoryear_split import (
        _authoryear_entry_starts, mark_further_reading, _split_authoryear_references,
        _truncate_bleed,
    )
    from reference_builder import (
        _make_reference, _parse_opaque_keyed_references, _merge_standalone_doi_url,
    )


# A year alone on its line leaves the indentation below it to the next label ("2022." / "  5. ...").
_STRUCTURED_LABEL_RE = re.compile(
    r"(?m)^\s*(?:\[(\d+)\]|(\d+)[.\)])"
    r"(?:(?<=(?:1[5-9]|20)\d\d[.)\]])[^\S\n]*\n(?=\s*(?:\[\d+\]|\d+[.)])\s)|\s+)")


def _structured_numbered_labels(text: str, wrapped: bool = False) -> list[tuple[int, re.Match]]:
    """The numbered labels that the Markdown and LaTeX adapters read; empty when there are none.

    With *wrapped*, also the numbers other than years that open a wrapped line."""
    matches = _drop_hyphen_wrapped_labels(
        text, list(_STRUCTURED_LABEL_RE.finditer(text)), lambda m: int(m.group(1) or m.group(2)))
    found = [(int(match.group(1) or match.group(2)), match) for match in matches]
    labels = (drop_wrapped_years if wrapped else drop_wrapped_numbers)(text, found)
    if not labels or labels[0][0] <= 20 or _is_long_count(found):
        return labels
    # Only the wrapped numbers broke the count.  Those that are left tell nothing in a list without numbers.
    only_labels = _is_year(labels[0][0]) or not any(_is_year(number) for number, _match in labels)
    return labels if only_labels and _is_long_count(labels) else []


def _is_long_count(labels: list[tuple[int, re.Match]]) -> bool:
    """Whether labels that start above 20 are those of a list, and not wrapped numbers."""
    numbers = [number for number, _match in labels[:10]]
    gaps = sum(1 for first, second in zip(numbers, numbers[1:]) if second - first not in (1, 2))
    return len(labels) >= 5 and gaps <= 1


def _parse_structured_numbered_references(text: str) -> list[dict] | None:
    """Parse the numbered path shared by the Markdown and LaTeX adapters."""
    labels = _structured_numbered_labels(text)
    if not labels:
        return None
    refs = []
    for index, (number, match) in enumerate(labels):
        end = labels[index + 1][1].start() if index + 1 < len(labels) else len(text)
        raw = " ".join(text[match.end():end].split())
        refs.append(_make_reference(number, raw))
    return _merge_standalone_doi_url(refs)


def _cited_numbers(body: str, meta) -> set[int]:
    """The numbers that link the citations: only then can a step take the place of a reference."""
    try:  # the schemes import this package
        from core.parse import citation_schemes
    except ImportError:
        import citation_schemes
    sentences = default_segment_sentences(body, meta=meta)
    scheme = citation_schemes.select(body, sentences, [], mode="auto")
    if scheme.NAME != citation_schemes.NUMERIC_NAME:
        return set()
    return {number for sentence in sentences for marker in scheme.find_markers(sentence)
            for number in marker.nums}


_COPYRIGHT_TAIL_RE = re.compile(r"copyright\s+©\s+\d{4}\s+[^\W\d_].*", re.I)


def _trim_interposed_block(chunk: str) -> str:
    """Drop a post-biblio block (Acknowledgments, Author Contributions, ...) that a
    two-column PDF interposes inside a reference entry.

    When the reference list is paused by such a block and resumes afterwards, the
    block text lands between one numbered entry and the next, so it would pollute
    the raw text of the preceding reference.  We cut the chunk at the first line
    that is exactly a post-biblio heading or an explicit publisher tail label.
    The trim is local to this entry chunk: a two-column layout may interpose the
    label before later numbered references, which must remain independently
    parseable.
    """
    lines = chunk.split("\n")
    for k, ln in enumerate(lines):
        normalized = " ".join(ln.split())
        stripped = normalized.lower().rstrip(":.")
        if (
            stripped in parser_text._POST_BIBLIO_HEADINGS
            or _is_biblio_tail_line(normalized)
            or (
                _COPYRIGHT_TAIL_RE.fullmatch(normalized)
                and any(previous.strip() for previous in lines[:k])
            )
        ):
            return "\n".join(lines[:k])
    return chunk


def _structurally_complete_entry(text: str) -> bool:
    """Require source-complete fields before using a line as a boundary."""
    record = reference_readers.parse_entry(text.strip(), include_generic=False)
    if record.get("status") != "parsed":
        return False
    fields = record.get("fields") or {}
    if not {"authors", "title", "year"} <= set(fields):
        return False
    return ({"journal", "pages"} <= set(fields)
            or {"publisher", "place"} <= set(fields))


def _has_clear_numbered_entry_shape(text: str) -> bool:
    """Require a complete source shape or an explicit standalone identifier."""
    text = text.strip()
    if not text:
        return False
    if _structurally_complete_entry(text):
        return True
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    if re.fullmatch(
        r"(?:(?:doi:\s*)?10\.\d{4,9}/\S+|https?://\S+|ISBN[:\s]+[\dXx -]+)",
        text, re.I,
    ):
        return True
    reference = _make_reference(1, text)
    return (
        bool(reference.get("title"))
        and reference.get("year") is not None
        and reference.get("source_type_confidence") in {"medium", "high"}
        and bool(reference.get("source_type_evidence"))
        and _looks_authoryear_ref_start(
            lines[0], lines[1] if len(lines) > 1 else "",
        )
    )


def _split_structural_line_entries(text: str) -> list[str] | None:
    """Cut an unnumbered fallback only at enabled readers' physical starts.

    Every resulting chunk must independently have a complete structural read;
    otherwise the established fallback remains authoritative.
    """
    lines = text.splitlines(keepends=True)
    proposals = []
    offset = 0
    for line in lines:
        if line.strip() and reference_readers.entry_start_readers(line):
            proposals.append(offset)
        offset += len(line)
    if not proposals:
        return None
    if text[:proposals[0]].strip():
        return None
    proposals = sorted(set(proposals))
    if len(proposals) >= 2:
        chunks = [text[start:end].strip()
                  for start, end in zip(proposals, proposals[1:] + [len(text)])]
        if len(chunks) >= 2 and all(_structurally_complete_entry(chunk) for chunk in chunks):
            return chunks
        return None
    # A single complete wrapped entry is safer than treating each physical line
    # as a separate citation. Incomplete and ambiguous entries do not qualify.
    if len(proposals) == 1 and _structurally_complete_entry(text):
        return [text.strip()]
    return None


def default_parse_references(biblio: str, meta=None) -> list[dict]:
    """Splits the bibliography into numbered entries and extracts readable fields.

    source_type detection is heuristic and declared as such: article if there is a DOI
    or a journal-like pattern; webpage if there is a URL with 'accessed'/date; book if
    there is an ISBN or a publisher-like pattern. Otherwise 'unknown'. Actual existence
    verification is done by resolve.py; style conformance by the style/ modules.
    """
    # Chicago Notes-Bibliography and law reviews: the numbered references live in per-page
    # footnotes (recovered by the extractor into meta), and the superscript in-text numbers
    # resolve against them — not against any unnumbered end bibliography.  The footnote
    # extractor only sets these for a genuine citation apparatus (see footnotes.py), so an
    # author-year article's explanatory footnotes never reach here.
    if isinstance(meta, dict) and meta.get("footnote_references"):
        try:
            from core.parse import footnotes as _footnotes
        except ImportError:  # pragma: no cover - import path fallback
            import footnotes as _footnotes
        # The alphabetical end bibliography (this `biblio`) lists the same
        # sources in fuller Chicago form; pass it so abbreviated footnotes can
        # borrow a clean quoted title / DOI.
        note_refs = _footnotes.build_note_references(
            meta["footnote_references"], end_bibliography=biblio)
        if note_refs:
            return note_refs
    if isinstance(meta, dict):
        meta.pop("_joined_entries", None)  # of an earlier reading of the same list
    # A list the split already reads by its keys ("[R1]") is read as it was, keys and all.
    keyed = isinstance(meta, dict) and meta.get("_opaque_keyed_bibliography") in {"valid", "ambiguous"}
    text = biblio.strip() if keyed else with_plain_raised_labels(biblio.strip())
    if not text:
        return []
    opaque_keyed_state = (
        meta.get("_opaque_keyed_bibliography")
        if isinstance(meta, dict) else None
    )
    if (
        opaque_keyed_state not in {"valid", "ambiguous"}
        and not (isinstance(meta, dict) and meta.get("footnote_references"))
    ):
        opaque_keyed_state = _opaque_keyed_spine_status(text)
    if opaque_keyed_state is not None:
        if isinstance(meta, dict):
            meta["_opaque_keyed_bibliography"] = opaque_keyed_state
        if opaque_keyed_state == "ambiguous":
            if isinstance(meta, dict):
                meta["_opaque_entry_sources"] = {}
            return []
        return _parse_opaque_keyed_references(text, meta=meta)
    preserve_entry_labels = (
        isinstance(meta, dict)
        and meta.get("_preserve_numbered_entry_labels") is True
    )
    # Entry marker: [n] | n. | n) | (n) | nX. at the start of a line (see
    # _NUM_MARKER for the per-style variants).
    entry_re = re.compile(r"(?m)^\s*" + _NUM_MARKER)
    matches = _drop_hyphen_wrapped_labels(text, list(entry_re.finditer(text)), _entry_num)
    refs = []
    def _chunks_after(found: list) -> list[str]:
        return [
            _trim_interposed_block(
                text[match.end():found[index + 1].start()
                     if index + 1 < len(found) else len(text)]
            )
            for index, match in enumerate(found)
        ]

    numbered_chunks = _chunks_after(matches)
    # If the matched numbers don't look like a real reference-numbering
    # sequence (e.g. they are page numbers or years split across PDF lines),
    # fall through to the author-year path.
    _numbered_ref_ok = False
    if matches:
        first_num = _entry_num(matches[0])
        if first_num <= 20:
            first_line = text.count("\n", 0, matches[0].start())
            prefix_lines = text[:matches[0].start()].splitlines()
            strong_authoryear_prefix = _strong_authoryear_spine(
                prefix_lines, len(prefix_lines),
            )
            # A wrapped locator can look like an isolated ``1.`` after a real
            # author-year list.  Keep the established short-numbered-list path
            # unless a strong author-year prefix competes with it and no later
            # bibliographic entry corroborates an ordered numeric run.
            if not strong_authoryear_prefix:
                _numbered_ref_ok = True
            else:
                _numbered_ref_ok = any(
                    line_index > first_line
                    and first_num < number <= first_num + 3
                    for line_index, number in _numbered_bibliography_entries(
                        text.splitlines()
                    )
                )
        else:
            if len(matches) >= 5:
                # Check for a consecutive-ish sequence
                nums = [_entry_num(m) for m in matches[:10]]
                gaps = sum(1 for a, b in zip(nums, nums[1:]) if b - a not in (1, 2))
                if gaps <= 1:
                    _numbered_ref_ok = True
            if not _numbered_ref_ok and matches:
                # A short list may start above 20. Accept its literal labels only
                # in source order and when each marker has a readable source shape.
                # Unordered high markers can be wrapped locators in author-year
                # entries, even when later text in each chunk looks bibliographic.
                candidate_numbers = [_entry_num(match) for match in matches]
                # A lone marker above 20 is a list only when it opens the text; deep
                # in an author-year list it is a wrapped number ("Systems, 30.").
                _numbered_ref_ok = (
                    (len(candidate_numbers) >= 2 or not text[:matches[0].start()].strip())
                    and all(a <= b for a, b in zip(candidate_numbers, candidate_numbers[1:]))
                    and all(_has_clear_numbered_entry_shape(chunk) for chunk in numbered_chunks)
                )
    # "1 Siegel", "1.Siegel", "1: Siegel": labels the strict marker leaves
    # alone, trusted only as an exact 1..N run that sees more entries.
    strict = matches if _numbered_ref_ok else []
    loose = _loose_numbered_matches(text, strict_reading_ok=bool(strict))
    if loose is not None and len(loose) > len(strict) and _loose_spine_trusted(text, loose, strict):
        matches, _numbered_ref_ok = loose, True
        numbered_chunks = _chunks_after(matches)
    elif (above := list_above_other_labels(text, strict)) is not None:
        raise two_lists_from_one(above, numbered_chunks[0])
    if not _numbered_ref_ok:
        matches = []
    if not matches:
        hanging_refs = _split_hanging_authoryear_references(text)
        chicago_hanging = bool(hanging_refs and len(hanging_refs) >= 5)
        ay_refs = hanging_refs if chicago_hanging else _split_authoryear_references(text)
        if len(ay_refs) >= 2:
            ay_refs = _truncate_bleed(ay_refs)
            ay_refs = [r for r in ay_refs if not _is_submission_footer(r)]
            for i, raw in enumerate(ay_refs, 1):
                refs.append(_make_reference(i, raw, chicago_hanging=chicago_hanging))
            return _merge_standalone_doi_url(refs)
        structural_entries = _split_structural_line_entries(text)
        if structural_entries:
            for i, raw in enumerate(structural_entries, 1):
                refs.append(_make_reference(i, raw))
            return _merge_standalone_doi_url(refs)
        # Last-resort fallback: one entry per non-empty line, numbered in order.
        lines = [l for l in text.split("\n") if l.strip()]
        lines = _truncate_bleed(lines)
        lines = [l for l in lines if not _is_submission_footer(l)]
        for i, line in enumerate(lines, 1):
            refs.append(_make_reference(i, line.strip()))
        return _merge_standalone_doi_url(refs)
    kept, duplicate_numbers = _keep_sequential_labels(
        text, matches, numbered_chunks, preserve_entry_labels,
        _has_clear_numbered_entry_shape)
    restarts = _restarts(matches, kept, numbered_chunks)
    if isinstance(meta, dict):
        meta["_joined_entries"] = joined_entries(text, matches, kept, numbered_chunks)
    matches = kept
    # Numbered path: extract raw entries, truncate outlier entries, then build refs.
    raw_entries = []
    for i, m in enumerate(matches):
        num = _entry_num(m)
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        end = _end_before_steps(text, start, end, restarts)
        chunk = _trim_interposed_block(text[start:end])
        raw_entries.append((
            num,
            " ".join(chunk.split()),
            text[m.start():m.end()] if preserve_entry_labels else "",
        ))
    cleaned = _truncate_bleed([entry[1] for entry in raw_entries])
    entry_sources = {}
    for (num, _, label_prefix), raw in zip(raw_entries, cleaned):
        if _is_submission_footer(raw):
            continue
        persisted_raw = label_prefix + raw
        reference = _make_reference(
            num,
            persisted_raw,
            _analysis_raw=raw if preserve_entry_labels else None,
        )
        refs.append(reference)
        if preserve_entry_labels:
            entry_sources[reference["id"]] = raw
    if preserve_entry_labels and isinstance(meta, dict):
        meta["_scoped_duplicate_local_numbers"] = sorted(duplicate_numbers)
        meta["_scoped_entry_sources"] = entry_sources
    return _merge_standalone_doi_url(refs, merge_identifier_only_entries=False)
