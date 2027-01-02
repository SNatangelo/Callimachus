#!/usr/bin/env python3
# core/parse/footnotes.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Chicago Notes-Bibliography footnote references.

Some manuscripts cite with superscript numbers whose *references* live in
numbered footnotes at the bottom of each page (with a separate, unnumbered
alphabetical bibliography at the end).  The end bibliography cannot resolve the
superscript numbers; the numbered footnotes can.

This module recovers those footnotes as a numbered reference list.  It operates
on extracted text where page boundaries are marked with a form-feed (``\\f``);
the PDF extractor inserts them for the manuscript path only, and strips them
again after this runs, so the rest of the pipeline is unaffected.

Detection is deliberately strict — a *sequential* run 1, 2, 3, … of
number-plus-citation lines — so ordinary documents (whose page footers are line
numbers or nothing) never trigger it.
"""


from __future__ import annotations

# The responsibilities live in sibling modules; every name stays importable from here.
try:
    from core.parse.footnote_apparatus import (  # noqa: F401
        PAGE_BREAK,
        _NOTE_START_RE,
        _SUBSECTION_START_RE,
        _SECTION_POINTER_RE,
        _PAREN_YEAR_RE,
        _BARE_NUMBER_RE,
        _MIN_NOTES,
        _FONT_MIN_NOTES,
        _NOTE_START_RELAXED_RE,
        _APPARATUS_SIGNAL_RE,
        _TEXT_AUTHOR_JOURNAL_RE,
        _APPARATUS_MIN_FRACTION,
        _resolve_parsing_common,
        _text_note_has_citation_evidence,
        _note_continues_at_subsection,
        extract_footnote_references,
        _page_footnote_lines,
        _segment_font_notes,
        extract_footnote_references_from_pdf,
        _normalize_pdf_note_text)
    from core.parse.footnote_references import (  # noqa: F401
        _QUOTED_TITLE_RE,
        _OSCOLA_QUOTED_TITLE_RE,
        _PERSONAL_AUTHOR_BOOK_TITLE_RE,
        _LEGAL_REPORTER_TAIL_IN_TITLE_RE,
        _INSTITUTIONAL_NOTE_TITLE_RE,
        _EMBEDDED_LEGAL_SOURCE_RE,
        _EMBEDDED_BLUEBOOK_ARTICLE_RE,
        _EMBEDDED_AUTHORYEAR_ARTICLE_RE,
        _ALPHABETIC_WORD_RE,
        _single_embedded_legal_source_span,
        _single_embedded_source_span,
        _note_year,
        _institutional_note_title,
        _note_title,
        _BIB_ENTRY_SPLIT_RE,
        _DOI_RE,
        _COMPARE_NOTE_RE,
        _COMPARE_WITH_RE,
        _REPORTER_YEAR_RE,
        _SEMICOLON_SOURCE_SIGNAL_RE,
        _SEMICOLON_SOURCE_AUTHOR_RE,
        _SEMICOLON_SOURCE_YEAR_RE,
        _SEMICOLON_SOURCE_END_RE,
        _TRAILING_CITATION_COMMENT_RE,
        _semicolon_note_source_spans,
        _first_surname,
        _parse_end_bibliography,
        _match_end_bib,
        _complete_page_interval,
        _is_literal_title_extension,
        _container_extension_key,
        _end_bib_extension_matches_publication,
        _unique_end_bib_title_extension,
        _compare_source_has_independent_citation_form,
        _compare_note_source_spans,
        build_note_references)
    from core.parse.footnote_cross_references import (  # noqa: F401
        _PINPOINT_RE,
        _PARA_PINPOINT_RE,
        _ID_HEAD_RE,
        _ID_TAIL_NEW_SOURCE_RE,
        _CLAUSE_BREAK,
        _SIGNALLED_SOURCE_RE,
        _POINTER_IN_CLAUSE_RE,
        _SUPRA_RE,
        _NOTE_SPAN_RE,
        _pinpoint,
        _supra_is_the_whole_note,
        _classify_cross_reference,
        _MANUSCRIPT_SECTION_RE,
        _CITATION_SIGNATURE_RE,
        _NEW_WORK_RE,
        manuscript_pointer_ids,
        cross_reference_map)
except ImportError:  # direct execution fallback
    from footnote_apparatus import (  # noqa: F401
        PAGE_BREAK,
        _NOTE_START_RE,
        _SUBSECTION_START_RE,
        _SECTION_POINTER_RE,
        _PAREN_YEAR_RE,
        _BARE_NUMBER_RE,
        _MIN_NOTES,
        _FONT_MIN_NOTES,
        _NOTE_START_RELAXED_RE,
        _APPARATUS_SIGNAL_RE,
        _TEXT_AUTHOR_JOURNAL_RE,
        _APPARATUS_MIN_FRACTION,
        _resolve_parsing_common,
        _text_note_has_citation_evidence,
        _note_continues_at_subsection,
        extract_footnote_references,
        _page_footnote_lines,
        _segment_font_notes,
        extract_footnote_references_from_pdf,
        _normalize_pdf_note_text)
    from footnote_references import (  # noqa: F401
        _QUOTED_TITLE_RE,
        _OSCOLA_QUOTED_TITLE_RE,
        _PERSONAL_AUTHOR_BOOK_TITLE_RE,
        _LEGAL_REPORTER_TAIL_IN_TITLE_RE,
        _INSTITUTIONAL_NOTE_TITLE_RE,
        _EMBEDDED_LEGAL_SOURCE_RE,
        _EMBEDDED_BLUEBOOK_ARTICLE_RE,
        _EMBEDDED_AUTHORYEAR_ARTICLE_RE,
        _ALPHABETIC_WORD_RE,
        _single_embedded_legal_source_span,
        _single_embedded_source_span,
        _note_year,
        _institutional_note_title,
        _note_title,
        _BIB_ENTRY_SPLIT_RE,
        _DOI_RE,
        _COMPARE_NOTE_RE,
        _COMPARE_WITH_RE,
        _REPORTER_YEAR_RE,
        _SEMICOLON_SOURCE_SIGNAL_RE,
        _SEMICOLON_SOURCE_AUTHOR_RE,
        _SEMICOLON_SOURCE_YEAR_RE,
        _SEMICOLON_SOURCE_END_RE,
        _TRAILING_CITATION_COMMENT_RE,
        _semicolon_note_source_spans,
        _first_surname,
        _parse_end_bibliography,
        _match_end_bib,
        _complete_page_interval,
        _is_literal_title_extension,
        _container_extension_key,
        _end_bib_extension_matches_publication,
        _unique_end_bib_title_extension,
        _compare_source_has_independent_citation_form,
        _compare_note_source_spans,
        build_note_references)
    from footnote_cross_references import (  # noqa: F401
        _PINPOINT_RE,
        _PARA_PINPOINT_RE,
        _ID_HEAD_RE,
        _ID_TAIL_NEW_SOURCE_RE,
        _CLAUSE_BREAK,
        _SIGNALLED_SOURCE_RE,
        _POINTER_IN_CLAUSE_RE,
        _SUPRA_RE,
        _NOTE_SPAN_RE,
        _pinpoint,
        _supra_is_the_whole_note,
        _classify_cross_reference,
        _MANUSCRIPT_SECTION_RE,
        _CITATION_SIGNATURE_RE,
        _NEW_WORK_RE,
        manuscript_pointer_ids,
        cross_reference_map)
