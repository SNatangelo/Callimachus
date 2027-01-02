#!/usr/bin/env python3
# core/parse/parse_manuscript.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
parse_manuscript.py — Phase 1, deterministic.

manuscript (.docx | .tex | .pdf | .md | .txt) ->
  { manuscript, claims[], references[], citations[] } + debug view.
Per-format text extraction lives in core/extract.py; for LaTeX the \\cite{key}
commands arrive already converted to numeric markers [n].

No LLM. The parser does not guess anything that is not readable from the text:
every scoping decision (which sentences are claims, which markers map to which
sources) is recorded here as data. Within a sentence, ADJACENT markers ([1], [2])
form one marker group; each group becomes its OWN claim scoped to the sentence
fragment that precedes it (deterministic split at group boundaries, with fallback
to the whole sentence when a fragment would carry too little text — the decision
is recorded in claim_scope). The disambiguation "which source covers which
fragment" in a range [12-18] is NOT done here: every source in the range receives
the SAME claim; disambiguation is deferred to the Interpreter (Phase 3).

Citation schemes:
  * numeric — [n], [n,m], [n-m], (n), (n,m), (n-m), and superscript
    (plus LaTeX \\cite via conversion);
  * author-year — "(Smith 2021)", "Smith et al. (2021)" (see authoryear.py);
  * inline-doi ("draft" format) — the paper identifier in parentheses or square
    brackets right after the statement, or after a bare "doi:" label, with no
    bibliography: "(10.1038/s41586-022-05543-x)", "[10.1038/s41586-022-05543-x]",
    "doi:10.1038/s41586-022-05543-x", "(arXiv:1706.03762)",
    "(https://doi.org/10.1001/jama.2020.1585)". Each distinct identifier
    synthesises its own reference.
'auto' picks whichever scheme dominates the body.

Usage:
  python parse_manuscript.py --input in.docx --debug parse_debug.md [--window 1]
"""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
import urllib.parse
import uuid
import zipfile
from datetime import datetime, timezone

try:
    from core.parse.extract import extract_text, supported_extensions as _supported_input_extensions
    from core.parse import authoryear
    from core.parse import boilerplate
    from core.parse import citation_schemes
    from core.parse import format_handlers, manuscript_identity
    from core.parse import parser_text
    from core.parse import power_or_citation, raised_style
    from core.parse import reference_list_notices
    from core.parse.extractors import markdown_citeproc, superscript
    from core.parse.reference_coverage import coverage_summary
    from core.parse.manuscript_text import (
        _APOSTROPHE_FOLD, _ACCENT_ABOVE, _ACCENT_BELOW, _ACCENT_ABOVE_RE, _ACCENT_BELOW_RE, _compose,
        _fold_spacing_accents, normalize,
    )
    from core.parse.manuscript_claims import (
        _DASH, MARKER_RE, _FRAGMENT_CONJUNCTION_STARTS, _FRAGMENT_RELATIVE_STARTS,
        _FRAGMENT_DEPENDENT_STARTS, _leading_fragment_phrases, _RELATIVE_COORDINATOR_RE,
        _coalesce_dependent_marker_groups, Marker, _display, _MARKER_GLUE_RE, _group_markers,
        _fragment_texts, _claim_structural_provenance, _new_claim,
    )
    from core.parse.manuscript_footnotes import (
        _consume_footnote_source_metadata, _coverage_references,
    )
    from core.parse.manuscript_input import (
        CitationMarkersLost, ManuscriptInputChanged, _sha256_file,
    )
    from core.parse.manuscript_coverage import (
        _SUPERSCRIPT_GROUND_TRUTH, _SUPERSCRIPT_UNDECLARED, _reference_coverage,
    )
    from core.parse.table_citations import (
        ENV_VERIFY_TABLE_CITATIONS, verify_table_citations, _table_only_citations,
    )
    from core.parse.reference_links import (
        _refs_from_link_layer, _DOI_RESOLVER_HOSTS, _ANNOTATION_DOI_RE, _annotation_doi_url,
        _attach_external_reference_urls, _unique_front_matter_doi, _link_layer_summary,
    )
    from core.parse.columnaware_references import (
        _columnaware_match_text, _columnaware_raw_entry_key, _columnaware_identifier,
        _columnaware_ay_anchor, _columnaware_references_conflict, _columnaware_reference_match,
        _columnaware_strong_reference_key, _columnaware_source_conserving_candidate_wins,
        _columnaware_candidate_wins,
    )
    from core.parse.parse_debug_view import (
        _render_debug,
    )
except ImportError:  # direct file execution
    from extract import extract_text, supported_extensions as _supported_input_extensions
    import authoryear
    import boilerplate
    import citation_schemes
    import format_handlers, manuscript_identity
    import parser_text
    import power_or_citation
    import raised_style
    import reference_list_notices
    from extractors import markdown_citeproc, superscript
    from reference_coverage import coverage_summary
    from manuscript_text import (
        _APOSTROPHE_FOLD, _ACCENT_ABOVE, _ACCENT_BELOW, _ACCENT_ABOVE_RE, _ACCENT_BELOW_RE, _compose,
        _fold_spacing_accents, normalize,
    )
    from manuscript_claims import (
        _DASH, MARKER_RE, _FRAGMENT_CONJUNCTION_STARTS, _FRAGMENT_RELATIVE_STARTS,
        _FRAGMENT_DEPENDENT_STARTS, _leading_fragment_phrases, _RELATIVE_COORDINATOR_RE,
        _coalesce_dependent_marker_groups, Marker, _display, _MARKER_GLUE_RE, _group_markers,
        _fragment_texts, _claim_structural_provenance, _new_claim,
    )
    from manuscript_footnotes import (
        _consume_footnote_source_metadata, _coverage_references,
    )
    from manuscript_input import (
        CitationMarkersLost, ManuscriptInputChanged, _sha256_file,
    )
    from manuscript_coverage import (
        _SUPERSCRIPT_GROUND_TRUTH, _SUPERSCRIPT_UNDECLARED, _reference_coverage,
    )
    from table_citations import (
        ENV_VERIFY_TABLE_CITATIONS, verify_table_citations, _table_only_citations,
    )
    from reference_links import (
        _refs_from_link_layer, _DOI_RESOLVER_HOSTS, _ANNOTATION_DOI_RE, _annotation_doi_url,
        _attach_external_reference_urls, _unique_front_matter_doi, _link_layer_summary,
    )
    from columnaware_references import (
        _columnaware_match_text, _columnaware_raw_entry_key, _columnaware_identifier,
        _columnaware_ay_anchor, _columnaware_references_conflict, _columnaware_reference_match,
        _columnaware_strong_reference_key, _columnaware_source_conserving_candidate_wins,
        _columnaware_candidate_wins,
    )
    from parse_debug_view import (
        _render_debug,
    )


try:
    from core.parse.parsing_common import (
        _expand_numbers, _classify_reference, _extract_arxiv_doi,
        _extract_title, _split_prose_entry_parts, _split_before_year,
        _make_reference, _align_bibliographic_parse, _AY_YEAR,
        mark_further_reading, RANGE_DASHES,
        apply_reference_readers,
        # Default parsing hooks, imported under their local alias names
        _clean_biblio_line,
        _is_biblio_noise_line,
        _is_biblio_tail_line,
        _explicit_scope_heading,
        _looks_authoryear_ref_start,
        _numbered_section_heading,
        _root_numbered_scope_heading,
        _merge_hyphen_wraps,
        _find_biblio_end_index,
        _region_has_sustained_bibliography_spine,
        _split_authoryear_references,
        _truncate_bleed,
        _merge_standalone_doi_url,
        _PAR_STRUCTURE_RE,
        _par_in_equation_context,
        _brk_in_formula_context,
        STRUCTURAL_TABLE_SENTINEL,
        STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
        default_split_body_bibliography as _split_body_bibliography,
        default_segment_sentences as _segment_sentences,
        default_parse_references as _parse_references,
    )
except ImportError:
    from parsing_common import (
        _expand_numbers, _classify_reference, _extract_arxiv_doi,
        _extract_title, _split_prose_entry_parts, _split_before_year,
        _make_reference, _align_bibliographic_parse, _AY_YEAR,
        mark_further_reading, RANGE_DASHES,
        apply_reference_readers,
        _clean_biblio_line,
        _is_biblio_noise_line,
        _is_biblio_tail_line,
        _explicit_scope_heading,
        _looks_authoryear_ref_start,
        _numbered_section_heading,
        _root_numbered_scope_heading,
        _merge_hyphen_wraps,
        _find_biblio_end_index,
        _region_has_sustained_bibliography_spine,
        _split_authoryear_references,
        _truncate_bleed,
        _merge_standalone_doi_url,
        _PAR_STRUCTURE_RE,
        _par_in_equation_context,
        _brk_in_formula_context,
        STRUCTURAL_TABLE_SENTINEL,
        STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
        default_split_body_bibliography as _split_body_bibliography,
        default_segment_sentences as _segment_sentences,
        default_parse_references as _parse_references,
    )

PARSER_VERSION = "cv-parser/0.4"


def _numeric_scheme_module():
    return citation_schemes.require_numeric()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _find_markers(sentence: str, suppressed_out: list | None = None,
                  sentence_index: int = 0) -> list[Marker]:
    return _numeric_scheme_module().find_markers(sentence, suppressed_out, sentence_index)


def _build_numeric(sentences, references, window, manuscript_id, fmt=None):
    return _numeric_scheme_module().build(sentences, references, window, manuscript_id, fmt=fmt)


@raised_style.reads_by_style
def parse(path: str, window: int, citations_mode: str = "auto",
          *, ocr_lang: str = "eng", ocr_notice=None,
          verify_tables: bool | None = None,
          interactive: bool = False, ask=input) -> tuple[dict, str]:
    if verify_tables is None:
        verify_tables = verify_table_citations()
    sha = _sha256_file(path)
    # The manuscript is the document under verification: if it is a scanned PDF with no
    # text layer, OCR it automatically (manuscript_ocr=True) rather than fail.
    text, fmt, extract_meta = extract_text(
        path, manuscript_ocr=True, ocr_lang=ocr_lang, ocr_notice=ocr_notice)
    text = normalize(text)
    title_evidence = manuscript_identity.collect_local_evidence(
        path, fmt, text, extract_meta)
    # The PDF hyperlink layer (when the extractor found one) is consumed by
    # citation resolution, not by the text seams; pop it out of the extract meta
    # so it never lands in the JSON-serialised debug view.
    link_layer, external_links = (extract_meta.pop(key, None) if isinstance(extract_meta, dict)
                                  else None for key in ("pdf_links", "pdf_external_links"))
    family = format_handlers.select(fmt)
    if (
        isinstance(extract_meta, dict)
        and family.split_body_bibliography is _split_body_bibliography
        and family.parse_references is _parse_references
    ):
        extract_meta["_allow_scoped_bibliographies"] = True
    body, biblio, cut_debug, biblio_end_index = family.split_body_bibliography(text, meta=extract_meta)
    scoped_blocks = (
        extract_meta.pop("_scoped_bibliography_blocks", None)
        if isinstance(extract_meta, dict) else None
    )
    if isinstance(extract_meta, dict):
        extract_meta.pop("_allow_scoped_bibliographies", None)
    # The page's own furniture (running head, page number) is printed wherever the page
    # breaks — including through the middle of a citation, which then matches no pattern
    # and is lost without a trace.  Detected on the whole document (a line is furniture
    # only if it REPEATS and looks like furniture), dropped from the body before the
    # sentences are cut.
    body_furniture = (
        boilerplate.boilerplate_lines(text)
        | boilerplate.journal_running_head_lines(text)
    )
    # After the cut: the reference list keeps its characters as printed.
    body = body if fmt == "latex" else superscript.read_typed(body, extract_meta.setdefault("_unread_typed", []))
    split_body = body
    body = boilerplate.strip_page_breaks(body, body_furniture)
    body = boilerplate.strip_interposed_affiliation_blocks(body)
    sentences = family.segment_sentences(body, meta=extract_meta)
    scoped_reference_map = None
    scoped_entry_sources = {}
    opaque_keyed_bibliography = None
    references = []
    if scoped_blocks:
        scoped_reference_map = {}
        ambiguous_local_numbers = {}
        for block in scoped_blocks:
            block_meta = {"_preserve_numbered_entry_labels": True}
            block_refs = family.parse_references(block["text"], meta=block_meta)
            scope = block["scope"]
            scope_map = scoped_reference_map.setdefault(scope, {})
            ambiguous = ambiguous_local_numbers.setdefault(scope, set())
            opaque_block = block_meta.pop("_opaque_keyed_bibliography", None)
            ambiguous.update(block_meta.get("_scoped_duplicate_local_numbers", []))
            scoped_entry_sources.update(block_meta.get("_scoped_entry_sources", {}))
            scoped_entry_sources.update(block_meta.pop("_opaque_entry_sources", {}))
            for reference in block_refs:
                local_number = reference.get("ref_number")
                if type(local_number) is not int or local_number < 1:
                    continue
                reference["ref_number"] = len(references) + 1
                references.append(reference)
                if opaque_block is not None:
                    continue
                if local_number in scope_map:
                    ambiguous.add(local_number)
                    scope_map.pop(local_number, None)
                elif local_number not in ambiguous:
                    scope_map[local_number] = {
                        "ref_id": reference["id"],
                        "ref_number": reference["ref_number"],
                    }
        for scope, numbers in ambiguous_local_numbers.items():
            for number in numbers:
                scoped_reference_map.get(scope, {}).pop(number, None)
        scoped_reference_map = {
            scope: dict(rows) for scope, rows in scoped_reference_map.items()
        }
    else:
        references = family.parse_references(biblio, meta=extract_meta)
        if isinstance(extract_meta, dict):
            opaque_keyed_bibliography = extract_meta.pop(
                "_opaque_keyed_bibliography", None,
            )
            scoped_entry_sources.update(
                extract_meta.pop("_opaque_entry_sources", {})
            )

    explicit_bibtex_fields = (
        extract_meta.pop("_bibtex_literal_entries", {})
        if isinstance(extract_meta, dict) else {}
    )
    explicit_bibtex_fields_by_entry = {}
    if (
        fmt == "latex"
        and isinstance(explicit_bibtex_fields, dict)
        and explicit_bibtex_fields
    ):
        explicit_bibtex_fields_by_entry = {
            (ref_number, " ".join(normalize(rendered_entry).split())):
                (year, title, literal_transport, rendered_entry)
            for ref_number, (rendered_entry, year, title, literal_transport)
            in explicit_bibtex_fields.items()
        }

    sentence_scopes = None
    if scoped_reference_map is not None:
        valid_scopes = set(scoped_reference_map)
        line_scopes = []
        active_scope = None
        for line in body.splitlines():
            explicit_scope = _explicit_scope_heading(line)
            if explicit_scope is not None:
                active_scope = explicit_scope if explicit_scope in valid_scopes else None
            else:
                numbered = _numbered_section_heading(line)
                inferred_scope = None
                if numbered is not None:
                    major = numbered[0].split(".", 1)[0]
                    inferred_scope = (
                        f"chapter:{int(major)}" if major.isdigit()
                        else f"appendix:{major.upper()}"
                    )
                else:
                    inferred_scope = _root_numbered_scope_heading(line)
                if inferred_scope is not None:
                    active_scope = inferred_scope if inferred_scope in valid_scopes else None
            line_scopes.append(active_scope)
        lineage = getattr(sentences, "lineage", None)
        sentence_scopes = []
        for index in range(len(sentences)):
            item = lineage[index] if isinstance(lineage, list) and index < len(lineage) else None
            if (
                not isinstance(item, dict)
                or type(item.get("line_start")) is not int
                or type(item.get("line_end")) is not int
            ):
                sentence_scopes.append(None)
                continue
            start = item["line_start"] - 1
            end = item["line_end"] - 1
            if start < 0 or end < start or end >= len(line_scopes):
                sentence_scopes.append(None)
                continue
            covered_scopes = set(line_scopes[start:end + 1])
            sentence_scopes.append(
                next(iter(covered_scopes))
                if len(covered_scopes) == 1 and None not in covered_scopes
                else None
            )
    manuscript_id = f"ms-{uuid.uuid4().hex[:10]}"

    def _assign_keys(refs):
        for r in refs:
            r["manuscript_id"] = manuscript_id
            sur, yr, suf = authoryear.entry_key(
                scoped_entry_sources.get(r["id"], r["raw_entry"])
            )
            if explicit_bibtex_fields_by_entry:
                raw_entry = str(r.get("raw_entry") or "")
                normalized_entry = " ".join(normalize(raw_entry).split())
                explicit_year, explicit_title, literal_transport, rendered_entry = explicit_bibtex_fields_by_entry.get(
                    (r.get("ref_number"), normalized_entry), (None, None, None, None),
                )
                if explicit_year is not None and (
                    r.get("year") != explicit_year or yr != explicit_year or suf
                ):
                    r["year"] = explicit_year
                    yr, suf = explicit_year, ""
                    _align_bibliographic_parse(r)
                if explicit_title is not None:
                    title = " ".join(normalize(explicit_title).split())
                    if title and title != r.get("title"):
                        r["title"] = title
                        _align_bibliographic_parse(r)
                        proof = r.get("bibliographic_parse") or {}
                        before, found, after = raw_entry.partition(title)
                        if (
                            proof.get("status") == "parsed" and found and title not in after
                            and (not before or before.endswith(". "))
                            and (not after or after.startswith("."))
                        ):
                            proof["fields"]["title"] = {
                                "value": title,
                                "spans": [{"start": len(before), "end": len(before) + len(title),
                                           "raw_value": title}],
                                "rule": "bibtex-literal-title",
                            }
                if literal_transport is not None:
                    proof = r.get("bibliographic_parse") or {}
                    rendered = normalize(rendered_entry)
                    if (
                        proof.get("status") == "parsed"
                        and normalize(raw_entry) == rendered
                    ):
                        if end := literal_transport.get("cited_byline_end"):
                            from core.parse.reference_readers import literal_bibtex_cited_authors

                            byline = normalize(rendered_entry[:end])
                            cited_byline = {"value": byline, "end": len(byline)}
                            if literal_bibtex_cited_authors(
                                {**proof, "cited_byline": cited_byline}, raw_entry,
                            ) is not None:
                                proof["cited_byline"] = cited_byline
                        if venue_claim := literal_transport.get("cited_venue"):
                            name, value, offset, doi = venue_claim
                            start = len(normalize(rendered_entry[:offset]))
                            value = unicodedata.normalize("NFC", value)
                            end = start + len(value)
                            if (
                                raw_entry[start:end] == value
                                and str(r.get("doi") or "").casefold() == doi.casefold()
                            ):
                                # Display provenance, separate from fields used by Resolve.
                                proof["cited_venue"] = {
                                    "field": name, "value": value, "start": start, "end": end,
                                }
                        if "authors" not in literal_transport:
                            r["ay_surname"], r["ay_year"], r["ay_suffix"] = sur, yr, suf
                            continue
                        fields = proof.setdefault("fields", {})
                        authors = literal_transport["authors"]
                        author_spans = []
                        for name_start, name_end in literal_transport["author_name_offsets"]:
                            start = len(normalize(rendered_entry[:
                                literal_transport["author_offset"] + name_start
                            ]))
                            end = len(normalize(rendered_entry[:
                                literal_transport["author_offset"] + name_end
                            ]))
                            author_spans.append({
                                "start": start, "end": end,
                                "raw_value": raw_entry[start:end],
                            })
                        booktitle_start = len(normalize(
                            rendered_entry[:literal_transport["booktitle_offset"]]
                        ))
                        booktitle_end = booktitle_start + len(normalize(
                            literal_transport["booktitle"]
                        ))
                        if (
                            all(span["raw_value"] == normalize(author)
                                for span, author in zip(author_spans, authors))
                            and raw_entry[booktitle_start:booktitle_end]
                            == normalize(literal_transport["booktitle"])
                        ):
                            rendered_authors = [span["raw_value"] for span in author_spans]
                            rendered_booktitle = raw_entry[booktitle_start:booktitle_end]
                            fields["authors"] = {
                                "value": rendered_authors, "spans": author_spans,
                                "rule": "bibtex-literal-authors",
                            }
                            fields["booktitle"] = {
                                "value": rendered_booktitle,
                                "spans": [{
                                    "start": booktitle_start, "end": booktitle_end,
                                    "raw_value": rendered_booktitle,
                                }],
                                "rule": "bibtex-literal-booktitle",
                            }
                            r["authors"] = list(rendered_authors)
                            r["booktitle"] = rendered_booktitle
            r["ay_surname"], r["ay_year"], r["ay_suffix"] = sur, yr, suf

    _assign_keys(references)

    # Column-aware bibliography recovery: publisher PDFs can arrange references
    # in two or more columns, while the default reading order interleaves entries
    # with material from adjacent columns. Ordinary candidates retain the 1.5x
    # count gate; three-column spine proof or one-to-one source conservation can
    # bypass it. The body and sentences keep the default extraction.
    # In a note apparatus the printed marker names the note, not the entry
    # at the same position in the end bibliography or in PDF anchor order.
    may_replace_references = (
        scoped_reference_map is None
        and opaque_keyed_bibliography is None
        and not any(ref.get("provenance") == "footnote" for ref in references)
    )
    if fmt == "pdf" and may_replace_references:
        try:
            from core.parse.extractors import pdf as _pdfx
        except ImportError:  # pragma: no cover - direct-execution import path
            _pdfx = None
        ca_candidate = (
            _pdfx._columnaware_bibliography_candidate(
                path,
                declared_document_doi=_unique_front_matter_doi(title_evidence),
            ) if _pdfx else None
        )
        ca_text, three_column_geometry = ca_candidate or (None, False)
        if ca_text:
            ca_text = normalize(ca_text)
            # Reading the pages as blocks keeps what the default extraction leaves
            # behind: the page's own running head, printed between two entries and
            # glueing them into one — the second reference is then not merely
            # mis-segmented, it is GONE, and the citation naming it can only ever be
            # an orphan.  The default text never carries these lines, so the furniture
            # detected on it (above) cannot see them; they must be found here, on the
            # text that actually has them.
            heads = (boilerplate.running_head_lines(ca_text)
                     | boilerplate.boilerplate_lines(ca_text))
            if heads:
                ca_text = boilerplate.strip_boilerplate(ca_text, heads)
            # A fresh meta: the re-extraction is independent, so it must not
            # inherit the main extraction's footnote_references / page state.
            _, ca_biblio, _, _ = family.split_body_bibliography(ca_text, meta={})
            ca_refs = family.parse_references(ca_biblio, meta={})
            _assign_keys(ca_refs)
            if _columnaware_candidate_wins(
                len(ca_refs), len(references), three_column_geometry,
                _region_has_sustained_bibliography_spine(ca_biblio.splitlines()),
                current_refs=references,
                candidate_refs=ca_refs,
            ):
                references = ca_refs
                _assign_keys(references)

    # Last-resort recovery from the PDF link layer: when reference parsing collapsed
    # (< 5 entries) but the layer carries >= 5 anchors, rebuild the list from them.
    # It refuses (recording why on the layer) rather than renumber across a gap, and
    # resolution stays normal, so a fabricated or absent citation is still an orphan.
    if (
        may_replace_references
        and link_layer and len(references) < 5 and len(link_layer.references) >= 5
    ):
        link_refs = _refs_from_link_layer(link_layer)
        if len(link_refs) > len(references):
            references = link_refs
            _assign_keys(references)

    _attach_external_reference_urls(references, external_links)

    # A "Further reading" list is not a bibliography: nobody cites it, by design.
    # Flagged (never dropped) once the references are final, so the entries are still
    # resolved and fetched like any other — only the coverage denominator, which asks
    # "did we read this paper's citation markers?", stops counting them against us.
    mark_further_reading(references, biblio if isinstance(biblio, str) else "\n".join(biblio))

    # Demand-driven boilerplate cleanup: re-segment a copy of the bibliography
    # with repeated watermark/header/footer lines removed, so the author-year
    # scheme can recover any reference a watermark glued into its neighbour.  Only
    # the residual orphans are recovered from this (see _rescue_via_boilerplate);
    # the primary parse above is untouched, so a false-positive removal loses
    # nothing.  Text-based, so it also applies to .txt inputs.
    boilerplate_refs = None
    boiler = boilerplate.boilerplate_lines(text)
    if (
        boiler
        and scoped_reference_map is None
        and opaque_keyed_bibliography is None
    ):
        cleaned_biblio = boilerplate.strip_boilerplate(biblio, boiler)
        if cleaned_biblio != biblio:
            boilerplate_refs = family.parse_references(cleaned_biblio, meta=extract_meta)
            for r in boilerplate_refs:
                r["manuscript_id"] = manuscript_id
                sur, yr, suf = authoryear.entry_key(r["raw_entry"])
                r["ay_surname"], r["ay_year"], r["ay_suffix"] = sur, yr, suf

    if citations_mode == "auto" and "_typed_lists_below" in extract_meta:
        citations_mode = citation_schemes.NUMERIC_NAME  # as before the steps went back to the text
    selected_scheme = citation_schemes.select(body, sentences, references, mode=citations_mode)
    mode = selected_scheme.NAME

    if citation_schemes.synthesizes_references(selected_scheme):
        # Drafts carry no bibliography; the inline identifiers ARE the references.
        # Number them after any entries a stray bibliography heading produced.
        references = references + selected_scheme.synthesize_references(
            sentences, manuscript_id, start_num=len(references))
    build_kwargs = {
        "fmt": fmt,
        "link_layer": link_layer,
        "boilerplate_refs": boilerplate_refs,
    }
    if mode == citation_schemes.NUMERIC_NAME and isinstance(extract_meta, dict):
        build_kwargs["linked_raised"] = extract_meta.pop("linked_raised", None)
    if mode in {citation_schemes.NUMERIC_NAME, citation_schemes.AUTHOR_YEAR_NAME}:
        build_kwargs["verify_tables"] = verify_tables
    if scoped_reference_map is not None and selected_scheme.NAME == "numeric":
        build_kwargs["scoped_context"] = {
            "sentence_scopes": sentence_scopes,
            "references_by_scope": scoped_reference_map,
        }
    elif opaque_keyed_bibliography is not None and selected_scheme.NAME == "numeric":
        build_kwargs["scoped_context"] = {
            "sentence_scopes": [None] * len(sentences),
            "references_by_scope": {},
        }
    claims, citations, debug_rows, extra = selected_scheme.build(
        sentences, references, window, manuscript_id, **build_kwargs)

    # The bibliography is only now complete — the author-year scheme recovers
    # entries buried in the body during build — so this is the first point at
    # which the list can say what format it is written in.
    apply_reference_readers(references)
    footnote_notes, footnote_note_sources, claim_footnotes, footnote_note_parents = (
        _consume_footnote_source_metadata(references, citations, manuscript_id)
    )
    coverage_references = _coverage_references(
        references, footnote_note_sources, footnote_note_parents
    )

    power_or_citation.keep_possible_citations(
        extract_meta, body, references, numeric=mode == citation_schemes.NUMERIC_NAME)
    extract_meta.update(extra.get("extract", {}))  # what the scheme has to tell the reader
    reference_list_notices.keep_notices(
        extract_meta, split_body, biblio, references, scoped_blocks, extra.get("citations_without_scope"), claims,
        cut_debug, numeric=mode == citation_schemes.NUMERIC_NAME, fmt=fmt)

    result = {
        "manuscript": {
            "id": manuscript_id,
            "filename": os.path.basename(path),
            "format": fmt,
            "citation_mode": mode,
            "ocr": bool(extract_meta.get("ocr")),
            "ocr_method": extract_meta.get("pdf_method") if extract_meta.get("ocr") else None,
            "sha256": sha,
            "parser_version": PARSER_VERSION,
            "uploaded_at": now(),
            "full_text": text,
            "title_evidence": title_evidence,
        },
        "claims": claims,
        "references": references,
        "citations": citations,
        "ambiguities": extra.get("ambiguities", []),
        "table_only_citations": extra.get("table_only_citations", []),
        "table_citations_verified": verify_tables,
        "_debug": {
            "bibliography_cut": cut_debug,
            "table_citations_verified": verify_tables,
            "extract": extract_meta,
            "citation_mode": mode,
            "raised_reading": extra.get("raised_reading", ""),
            "n_sentences": len(sentences),
            "n_claims": len(claims),
            "n_references": len(references),
            "n_markers": sum(n for _, n, _ in debug_rows),
            "ambiguities": extra.get("ambiguities", []),
            "orphans": extra.get("orphans", []),
            "suppressed_markers": extra.get("suppressed_markers", []) + extract_meta.pop("_unread_typed", []),
            "missegmented_recovered": extra.get("missegmented_recovered", []),
            "table_only_citations": extra.get("table_only_citations", []),
            "reference_coverage": _reference_coverage(
                coverage_references, citations,
                # Absent (an extractor that does not declare) is NOT the same as a
                # declared None (a format that structurally cannot); only the latter
                # is grounds for refusing the document.
                extract_meta.get("superscript_source", _SUPERSCRIPT_UNDECLARED),
                table_only=extra.get("table_only_citations", []),
                orphans=extra.get("orphans", []),
                bibliography_found=bool(biblio.strip() if isinstance(biblio, str) else biblio)),
            "pdf_links": _link_layer_summary(link_layer),
        },
    }
    if footnote_notes:
        result.update({
            "footnote_notes": footnote_notes,
            "footnote_note_sources": footnote_note_sources,
            "claim_footnotes": claim_footnotes,
            "footnote_note_parents": footnote_note_parents,
        })
    markdown_citeproc.refuse_keys_without_list(extract_meta, references)
    reference_list_notices.refuse_lost_markers(result["_debug"]["reference_coverage"],
        extract_meta.get(reference_list_notices.KEY), extra.get("citations_without_scope"))
    # Optional assisted manual resolution of doubtful orphans (interactive only).
    # A genuine defect with no similar reference is never offered, so it stays a
    # flagged orphan; the user's choices are recorded as user_selected.
    if interactive:
        try:
            from core.parse import orphan_match as _orphan_match
        except ImportError:  # pragma: no cover - direct-execution import path
            import orphan_match as _orphan_match
        _orphan_match.interactive_resolve(result, ask=ask)
    # Extractors and layout/identity recovery may reopen the named file. Do
    # not return their facts under the original digest if its bytes changed.
    if _sha256_file(path) != sha:
        raise ManuscriptInputChanged("Manuscript input changed during parsing.")
    debug_md = _render_debug(result, debug_rows, cut_debug)
    return result, debug_md


def main():
    supported_input_formats = _supported_input_extensions()
    citation_mode_choices = citation_schemes.mode_names(include_auto=True)
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", "--docx", dest="input", required=True,
                    help=f"manuscript: {' | '.join(supported_input_formats)}")
    ap.add_argument("--debug", required=True)
    ap.add_argument("--window", type=int, default=1)
    ap.add_argument("--citations", default="auto",
                    choices=list(citation_mode_choices),
                    help="citation scheme; 'auto' detects the scheme from the manuscript text")
    ap.add_argument("--auto", action="store_true",
                    help="resolve everything automatically; do not prompt to match "
                         "doubtful orphan citations by hand")
    args = ap.parse_args()

    if not os.path.exists(args.input):
        print(f"ERROR: file not found: {args.input}", file=sys.stderr)
        sys.exit(2)
    # Offer manual orphan matching only in a real terminal and when --auto is off,
    # so scripted/piped runs are never blocked on input.
    interactive = (not args.auto) and sys.stdin.isatty() and sys.stderr.isatty()
    try:
        result, debug_md = parse(args.input, args.window, args.citations,
                                 interactive=interactive)
    except zipfile.BadZipFile:
        bad_ext = os.path.splitext(args.input)[1].lower() or "zip-backed input"
        print(f"ERROR: unreadable zip container for {bad_ext}.", file=sys.stderr)
        sys.exit(2)
    except ValueError as e:
        # Insufficient extraction (unreadable PDF) or unsupported format:
        # EXPLICIT failure, never a silently empty parse.
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(3)

    with open(args.debug, "w", encoding="utf-8") as f:
        f.write(debug_md)

    d = result["_debug"]
    if keys := d["extract"].get(markdown_citeproc.META_KEY):
        print(f"WARNING: {markdown_citeproc.warning_text(keys)}", file=sys.stderr)

    # No verifiable claims: this is a bibliography/reference list, not a manuscript
    # with in-context citations. CitationVerifier verifies CITATIONS IN CONTEXT, not
    # the bare existence of references — for that there are dedicated tools. Stop
    # explicitly (exit 4) instead of running the whole pipeline on nothing. The parse
    # outputs are still written so the user can inspect what was detected.
    if d["n_claims"] == 0:
        print(json.dumps({
            "ok": False,
            "stop_reason": "no_verifiable_claims",
            "n_references": d["n_references"],
            "n_sentences": d["n_sentences"],
            "debug": args.debug,
            "parse": result,
        }, ensure_ascii=False))
        print(
            "STOP: no verifiable claims found (0 in-context citations). This document "
            "looks like a bibliography / reference list, not a manuscript with "
            "citations in context. CitationVerifier checks whether cited sources "
            "support the statements that cite them; it does not audit bare reference "
            "lists (other tools do that). If you expected claims, check the "
            "citation scheme and the extracted text in the debug view.",
            file=sys.stderr)
        sys.exit(4)

    print(json.dumps({
        "ok": True,
        "citation_mode": d["citation_mode"],
        "n_claims": d["n_claims"],
        "n_references": d["n_references"],
        "n_markers": d["n_markers"],
        "ambiguous": len(d.get("ambiguities") or []),
        "orphans": len(d.get("orphans") or []),
        "debug": args.debug,
        "parse": result,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
