#!/usr/bin/env python3
# core/parse/extractors/pdf.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PDF manuscript extractor."""

from __future__ import annotations

import importlib
import math
import os
import re
import unicodedata
from core.shared.pdf_text import extract_text as _pdf_text_fallback

try:
    from core.parse import parser_text, parsing_common
    from core.parse.extractors import superscript
except ImportError:
    import parser_text
    import parsing_common
    import superscript


try:
    from core.parse.extractors.pdf_text_cleanup import (  # noqa: F401
        _strip_soft_hyphens,
        _dehyphenate,
        _LIGATURES,
        _normalize_ligatures,
        _MID_SENTENCE_PAGE_BREAK,
    )
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_text_cleanup import (  # noqa: F401
        _strip_soft_hyphens,
        _dehyphenate,
        _LIGATURES,
        _normalize_ligatures,
        _MID_SENTENCE_PAGE_BREAK,
    )

try:
    from core.parse.extractors.pdf_biblio_cleanup import page_debris, strip_page_debris
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_biblio_cleanup import page_debris, strip_page_debris

try:
    from core.parse.extractors.pdf_superscript import (  # noqa: F401
        _SUP_FORMULA_PREFIXES,
        _SUP_CONTEXT_WORDS,
        _DASH,
        _paren_content_before,
        _SUP_ORACLE_CONTEXT,
        _MATH_OPERATOR_RE,
        _superscript_oracle,
        _superscript_reading,
        _oracle_denies_superscript,
        _oracle_confirms_superscript,
        _date_carries_its_note,
        _convert_pdf_superscripts,
        _BRACKET_MARKER_RE,
        _cites_by_superscript,
        _convert_detached_superscripts,
    )
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_superscript import (  # noqa: F401
        _SUP_FORMULA_PREFIXES,
        _SUP_CONTEXT_WORDS,
        _DASH,
        _paren_content_before,
        _SUP_ORACLE_CONTEXT,
        _MATH_OPERATOR_RE,
        _superscript_oracle,
        _superscript_reading,
        _oracle_denies_superscript,
        _oracle_confirms_superscript,
        _date_carries_its_note,
        _convert_pdf_superscripts,
        _BRACKET_MARKER_RE,
        _cites_by_superscript,
        _convert_detached_superscripts,
    )

try:
    from core.parse import power_or_citation
except ImportError:  # pragma: no cover - direct-execution import path
    import power_or_citation

try:
    from core.parse.extractors.pdf_columnaware_bands import (  # noqa: F401
        _columnaware_page_bands,
        _columnaware_block_band,
        _columnaware_start_band,
        _columnaware_glyph_line_band,
        _columnaware_source_text_key,
        _columnaware_raw_text_blocks,
        _columnaware_glyph_block_band,
        _columnaware_page_block_bands,
        _columnaware_has_bibliography_end,
    )
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_columnaware_bands import (  # noqa: F401
        _columnaware_page_bands,
        _columnaware_block_band,
        _columnaware_start_band,
        _columnaware_glyph_line_band,
        _columnaware_source_text_key,
        _columnaware_raw_text_blocks,
        _columnaware_glyph_block_band,
        _columnaware_page_block_bands,
        _columnaware_has_bibliography_end,
    )

try:
    from core.parse.extractors.pdf_columnaware_prefix import (  # noqa: F401
        _columnaware_prefix_source_anchor,
        _columnaware_endmatter_heading_proof,
        _columnaware_later_band_prefix_decision,
        _columnaware_block_is_at_page_margin,
        _columnaware_margin_block_is_recognized_furniture,
        _columnaware_has_declared_document_doi_seed,
    )
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_columnaware_prefix import (  # noqa: F401
        _columnaware_prefix_source_anchor,
        _columnaware_endmatter_heading_proof,
        _columnaware_later_band_prefix_decision,
        _columnaware_block_is_at_page_margin,
        _columnaware_margin_block_is_recognized_furniture,
        _columnaware_has_declared_document_doi_seed,
    )

try:
    from core.parse.extractors.pdf_columnaware import (  # noqa: F401
        _columnaware_repeated_margin_furniture_blocks,
        _columnaware_bibliography_candidate,
    )
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_columnaware import (  # noqa: F401
        _columnaware_repeated_margin_furniture_blocks,
        _columnaware_bibliography_candidate,
    )

try:
    from core.parse.extractors.pdf_layout import (  # noqa: F401
        _BOTTOM_MARGIN_NOTE_NUMBER_RE,
        _dominant_span_font,
        _bottom_margin_note_texts,
        _pymupdf_bottom_margin_notes,
        _selected_block_text,
        _pymupdf_page_layout_continuations,
        _tag_pymupdf_page_layout_interruptions,
        _relocate_pymupdf_preheading_blocks,
    )
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_layout import (  # noqa: F401
        _BOTTOM_MARGIN_NOTE_NUMBER_RE,
        _dominant_span_font,
        _bottom_margin_note_texts,
        _pymupdf_bottom_margin_notes,
        _selected_block_text,
        _pymupdf_page_layout_continuations,
        _tag_pymupdf_page_layout_interruptions,
        _relocate_pymupdf_preheading_blocks,
    )


EXTENSIONS = (".pdf",)


def _resolve_extract_module():
    try:
        return importlib.import_module("core.parse.extract")
    except ImportError:
        return importlib.import_module("extract")


def _pdf_text(path: str) -> tuple[str, dict]:
    try:
        from core.fetch.extraction import pdf as _pdf_mod
    except ImportError:
        try:
            import pdf as _pdf_mod
        except ImportError:
            _pdf_mod = None

    if _pdf_mod is not None:
        try:
            # Request form-feed page separators so postprocess can recover
            # per-page footnote references; it strips them again afterwards.
            if hasattr(_pdf_mod, "extract_with_quality_audit"):
                text, method, flags, audit = _pdf_mod.extract_with_quality_audit(
                    path, page_sep="\n\n\f")
            else:  # pragma: no cover - compatibility import path
                text, method, flags = _pdf_mod.extract_with_quality(
                    path, page_sep="\n\n\f")
                audit = None
            if text.strip():
                meta = {"pdf_method": method}
                if flags:
                    meta["pdf_structure_flags"] = flags
                if audit:
                    meta["pdf_variant_audit"] = audit
                return text, meta
        except Exception:
            pass

    return _pdf_text_fallback(path), {"pdf_method": "fallback_stdlib"}


def _split_body_bibliography(
    text: str, *, allow_headerless: bool = True,
) -> tuple[str, int | None, list[str]]:
    """Body text, the bibliography boundary index, and bibliography lines.

    Text the PDF leaves inside the reference region but that is not a reference —
    ViLT's appendix past the last entry, the column of Nature's Methods dropped in
    the middle of the list — belongs to the body, and it has to come back here,
    *before* the caller reads the superscripts: raised digits are converted on the
    body only, so text left behind keeps its citations as bare digits, which no
    marker pattern can see.  That is a citation lost in silence, and the references
    it cites read as "never cited".

    This is the PDF's split, and the defect is the PDF's: a two-column page has a
    reading order, and the extractor guesses at it.  Plain text has no columns.
    """
    lines = text.split("\n")
    cut_idx = parsing_common._select_biblio_heading_index(lines)
    headerless = cut_idx is None
    if cut_idx is None:
        if not allow_headerless:
            return text, None, lines
        start_idx = parsing_common._headerless_bibliography_start_index(lines)
        if start_idx is None:
            return text, None, lines
        boundary_idx = start_idx
        body_prefix = lines[:start_idx]
        biblio_heading = []
        biblio = lines[start_idx:]
    else:
        boundary_idx = cut_idx
        body_prefix = lines[:cut_idx]
        biblio_heading = [lines[cut_idx]]
        biblio = lines[cut_idx + 1:]
    opaque_keyed_state = parsing_common._opaque_keyed_spine_status("\n".join(biblio))
    end = parsing_common._find_biblio_end_index(
        biblio,
        opaque_keyed_spine=opaque_keyed_state is not None,
    )
    tail = []
    if end is not None:
        biblio, tail = biblio[:end], biblio[end:]

    interposed: list[str] = []
    spans = (
        parsing_common._headerless_interposed_body_spans(biblio)
        if headerless
        else parsing_common._interposed_body_spans(biblio)
    )
    if spans:
        foreign = {i for first, last in spans for i in range(first, last + 1)}
        interposed = [biblio[i] for i in sorted(foreign)]
        biblio = [ln for i, ln in enumerate(biblio) if i not in foreign]

    body_lines = body_prefix + interposed + tail
    return "\n".join(body_lines), boundary_idx, biblio_heading + biblio


def columnaware_bibliography_text(path: str) -> str | None:
    """Return re-extracted bibliography-page text in physical column order.

    The public text-only helper remains available to existing callers.  Its
    private companion also returns whether the bibliography region itself passed
    an unambiguous three-column geometry check for the Parse adoption guard.
    """
    candidate = _columnaware_bibliography_candidate(path)
    return candidate[0] if candidate is not None else None


def _pdf_links_enabled() -> bool:
    """Hyperlink-layer resolution is on by default; a debug env flag disables it.

    Set ``CITATION_VERIFIER_PDF_LINKS=0`` (or false/no/off) to force the classic
    text-only pathway, e.g. to compare behaviour or work around a bad link layer.
    """
    return (os.environ.get("CITATION_VERIFIER_PDF_LINKS", "1").strip().lower()
            not in ("0", "false", "no", "off"))


def extract(path: str, *, ocr_lang: str, ocr_notice, manuscript_ocr: bool):
    text, meta = _pdf_text(path)
    extract_mod = _resolve_extract_module()
    if not extract_mod._pdf_quality_ok(text):
        if manuscript_ocr:
            text, meta = extract_mod._manuscript_ocr(path, ocr_lang, meta, ocr_notice)
        else:
            raise ValueError(
                "PDF extraction insufficient (sparse text or binary output): extract "
                "the text with a dedicated tool and re-supply a .txt/.md; method tried: "
                f"{meta.get('pdf_method')}"
            )
    # Attach the PDF hyperlink layer (hyperref named citation links) when present
    # and enabled; the parser prefers it for resolution and falls back to the
    # text pipeline when it is absent.  A scanned/OCR'd PDF has no link layer.
    if _pdf_links_enabled() and not meta.get("ocr"):
        try:
            from core.parse import pdf_links as _pdf_links
        except ImportError:  # pragma: no cover - direct-execution import path
            import pdf_links as _pdf_links
        try:
            layer = _pdf_links.extract_link_layer(path)
        except Exception:
            layer = None
        if layer:
            meta["pdf_links"] = layer
        try:
            external_links = _pdf_links.extract_external_links(path)
        except Exception:
            external_links = []
        if external_links:
            meta["pdf_external_links"] = external_links
    # postprocess() needs the file to ask it which digits are raised; an OCR'd PDF
    # has no glyph metadata to ask about.
    if not meta.get("ocr"):
        meta["pdf_path"] = path
        if manuscript_ocr:
            meta["raised_after_ten"] = []  # postprocess() fills it
    return text, "pdf", meta


def _isolate_pymupdf_bottom_margin_notes(text: str, meta: dict) -> str:
    """Make uniquely traceable selected notes hard boundaries in their own pages."""
    if not isinstance(meta, dict) or meta.get("pdf_method") != "pymupdf":
        return text
    path = meta.get("pdf_path")
    if not path or "\f" not in text:
        return text
    notes_by_page = _pymupdf_bottom_margin_notes(path)
    if notes_by_page is None:
        return text
    pages = text.split("\f")
    if len(pages) != len(notes_by_page):
        return text
    isolated = []
    for page_text, notes in zip(pages, notes_by_page):
        for note in notes:
            # Exact, single-page traceability is the audit guard.  If the text was
            # reordered, normalized, or duplicated, there is no safe replacement.
            if page_text.count(note) != 1:
                continue
            note_start = page_text.find(note)
            # A small bottom note is not itself proof that it interrupted body text.
            # The causal extraction shape is a hyphenated body tail immediately before
            # it; URLs and ordinary footer material must keep their original flow.
            if not re.search(r"[A-Za-z]-[ \t\r\n]*$", page_text[:note_start]):
                continue
            page_text = page_text.replace(note, f"\n\n{note}\n\n", 1)
        isolated.append(page_text)
    return "\f".join(isolated)


def _drop_page_number_footers(text: str) -> str:
    """Drop a page's own number printed as its last line ("1" ending page 1).

    The evidence is positional: the last line of page k is exactly k, on at least two
    pages.  A single "1" at the end of a page could be anything; a count that follows
    the page index is a footer.  Left in, it is glued to the last entry of the page.
    """
    pages = text.split("\f")
    footers = [
        k for k, page in enumerate(pages, 1)
        if len(page.strip().split("\n")) > 1 and page.strip().split("\n")[-1].strip() == str(k)
    ]
    if len(footers) < 2:
        return text
    for k in footers:
        pages[k - 1] = pages[k - 1].rstrip().rsplit("\n", 1)[0] + "\n\n"
    return "\f".join(pages)


def postprocess(text: str, meta: dict, *, superscripts: bool = True) -> str:
    """Clean PDF-extracted text; ``superscripts`` marks raised citation numbers.

    A manuscript's raised digits are its citation markers.  A cited source is
    evidence, not a manuscript: its numbers are read as printed, so its
    preparation turns the conversion off (a decimal comma is not a marker).
    """
    text = _relocate_pymupdf_preheading_blocks(text, meta)
    # The apparatus, where there is one: lifted below, and consulted by the conversion
    # further down for the one shape only the document itself can settle.
    notes = None
    # Where a page begins and ends is known only while the markers stand.
    furniture = page_debris(text)
    # Recover Chicago Notes-Bibliography footnotes (numbered per-page references)
    # while the form-feed page markers are still present, then strip the markers
    # so the rest of the pipeline sees exactly the pre-existing "\n\n"-joined text.
    if "\f" in text:
        text = _isolate_pymupdf_bottom_margin_notes(text, meta)
        text = _tag_pymupdf_page_layout_interruptions(text, meta)
        try:
            from core.parse import footnotes as _footnotes
        except ImportError:  # pragma: no cover - import path fallback
            import footnotes as _footnotes
        notes = _footnotes.extract_footnote_references(text)
        # A law review carries no end bibliography — its sources are its numbered
        # footnotes — and the text scan above does not lift them when the note format or a
        # wrapped note number defeats it.  Fall back to the PDF's font sizes, which set
        # the footnote apparatus a step below the body and so isolate it cleanly.
        if not notes and isinstance(meta, dict) and meta.get("pdf_path"):
            notes = _footnotes.extract_footnote_references_from_pdf(meta["pdf_path"])
        if notes and isinstance(meta, dict):
            meta["footnote_references"] = notes
        # Preserve a hard boundary where a two-column text layer emits a
        # substantial right-column section before returning to the delayed
        # continuation of the left column.  This must run while form feeds are
        # still present; the sentence segmenter cannot recover the page seam
        # after the markers below are stripped.
        text = _drop_page_number_footers(text)
        text = parsing_common.isolate_interleaved_page_continuations(text)
        # A page break falls where it falls, and it can fall inside a citation: one page
        # ends on '... migration management" (IOM' and the next opens with '2024).'.  The
        # blank line between the pages is a paragraph break to the segmenter, and the two
        # halves of the marker never meet — it is never seen, and a marker never seen
        # raises no orphan and no warning.  Where the page did not finish its sentence,
        # the pages are read as one.  (boilerplate.strip_page_breaks did this by removing
        # the running head that stood between the halves, and can only do it where there
        # IS a running head; the page break itself is the honest signal, and here — while
        # the form feeds are still standing — is the one place that knows it.)
        text = _MID_SENTENCE_PAGE_BREAK.sub("\n", text)
        text = text.replace("\f", "")
    text = _strip_soft_hyphens(text)
    body, cut_idx, biblio_lines = _split_body_bibliography(
        text, allow_headerless=not bool(notes),
    )
    body = _dehyphenate(body, text)
    if cut_idx is not None:
        biblio_lines = strip_page_debris(biblio_lines, *furniture)
    body = unicodedata.normalize("NFC", body)
    body = _normalize_ligatures(body)
    body = re.sub(r"\(cid:\[?\d+\]?\)", "", body)
    pdf_path = meta.pop("pdf_path", None) if isinstance(meta, dict) else None
    # Whether the raised digits were read off the document or guessed from the text.
    # A scan, or a PDF that flags nothing, leaves us guessing — but a PDF always has
    # SOMETHING to say, which is what separates it from plain text (see txt.py): the
    # answer may be poor, it is never structurally absent.
    source = "disabled"
    if (
        superscripts
        and body.strip()
        and os.environ.get("CITATION_VERIFIER_PDF_SUPERSCRIPTS", "1").strip()
        not in ("0", "false", "no", "off")
    ):
        oracle, no_raised = _superscript_reading(pdf_path) if pdf_path else (None, False)
        if oracle and "raised_after_ten" in meta:
            meta["raised_after_ten"] = power_or_citation.flat_after_ten(
                body, lambda *place: _oracle_confirms_superscript(oracle, *place))
        linked = tuple(key for c in getattr(meta.get("pdf_links"), "citations", None) or ()
                       if len(key := superscript.link_key(getattr(c, "through", ""))) >= 4)
        body = _convert_pdf_superscripts(
            body, oracle, notes, no_raised_glyphs=no_raised, linked=linked)
        if "raised_after_ten" in meta:  # "10²" typed as characters, as .txt notes it
            meta["raised_after_ten"] += power_or_citation.raised_after_ten(body)
        source = "glyphs" if oracle else "text-heuristic"
    if isinstance(meta, dict):
        meta["superscript_source"] = source
    if cut_idx is None:
        return body
    bib_text = _normalize_ligatures(_dehyphenate("\n".join(biblio_lines), text))
    return body + "\n" + bib_text
