#!/usr/bin/env python3
# core/parse/parse_debug_view.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Markdown debug view of a parse result (moved verbatim from parse_manuscript)."""

try:
    from core.parse import citation_schemes, power_or_citation, reference_list_notices
    from core.parse.citation_schemes import _one_style
    from core.parse.extractors import markdown_citeproc
except ImportError:  # direct file execution
    import citation_schemes
    import power_or_citation
    from extractors import markdown_citeproc  # type: ignore[no-redef]
    from citation_schemes import _one_style  # type: ignore[no-redef]
    import reference_list_notices


def _render_debug(result: dict, rows, cut_debug) -> str:
    d = result["_debug"]
    out = ["# Parser debug view (§11)\n"]
    out.append(f"- Format: **{result['manuscript']['format']}**")
    out.append(f"- Citation mode: **{d.get('citation_mode')}**")
    em = d.get("extract") or {}
    if em.get("bib_source"):
        out.append(f"- LaTeX bibliography from: `{em['bib_source']}`")
    if em.get("unknown_cite_keys"):
        out.append(f"- ⚠️ \\cite keys without a bibliography entry (→ orphan citations): "
                   + ", ".join(f"`{k}`→[{n}]" for k, n in em["unknown_cite_keys"].items()))
    if em.get("missing_inputs"):
        out.append("- ⚠️ LaTeX input file(s) not found and left out of the text: "
                   + ", ".join(f"`{n}`" for n in em["missing_inputs"]))
    if em.get("possible_citations"):
        out.append(f"- ⚠️ {power_or_citation.warning_text(em['possible_citations'], shown=None)}")
    if em.get("raised_not_read"):
        out.append(f"- ⚠️ {_one_style.warning_text(em['raised_not_read'], shown=None)}")
    if em.get(reference_list_notices.KEY):
        out.append(f"- ⚠️ {reference_list_notices.warning_text(em[reference_list_notices.KEY], shown=None)}")
    if em.get(markdown_citeproc.META_KEY):
        out.append(f"- ⚠️ {markdown_citeproc.warning_text(em[markdown_citeproc.META_KEY])}")
    if em.get("pdf_method"):
        out.append(f"- PDF extraction: `{em['pdf_method']}` (best-effort: check the sentences below)")
    out.append(f"- Total sentences: **{d['n_sentences']}**")
    out.append(f"- Claim sentences (with marker): **{d['n_claims']}**")
    out.append(f"- Total markers: **{d['n_markers']}**  "
               f"(claims ≠ markers: adjacent markers merge into one group = 1 claim; "
               f"marker groups separated by prose = separate claims)")
    if citation_schemes.synthesizes_references(d.get("citation_mode")):
        out.append(f"- References synthesised from inline DOIs/arXiv ids "
                   f"(draft format, no bibliography): **{d['n_references']}**\n")
    else:
        out.append(f"- References in bibliography: **{d['n_references']}**\n")
    cov = d.get("reference_coverage") or {}
    if cov.get("warning"):
        out.append(f"- 🚨 **Citation markers probably lost** — {cov['warning']}\n")
    if cov.get("total"):
        out.append(
            f"- Reference coverage: **{cov['cited']}/{cov['total']} "
            f"({cov['pct']:.1f}%)** cited — {cov.get('in_prose', 0)} in prose"
            + (f", {cov['in_tables']} only in a table" if cov.get("in_tables") else "")
        )
        # The list to read.  A reference the document never names, anywhere, is
        # either a marker we failed to find or one the authors never cited — and
        # there is no third possibility, which is what makes it worth printing.
        uncited = cov.get("uncited") or []
        if uncited:
            shown = ", ".join(f"[{n}]" for n in uncited[:25])
            out.append(
                f"- ⚠️ **Cited nowhere — not in prose, not in a table: "
                f"{len(uncited)}** — {shown}"
                + (" …" if len(uncited) > 25 else "")
            )
        out.append("")
    if cov.get("table_warning"):
        out.append(
            f"- ⚠️ **Table-only citation concentration** — "
            f"{cov['table_warning']}\n"
        )
    if d.get("table_citations_verified"):
        out.append("- Table citations: **verified** (`--verify-table-citations`) — a "
                   "marker inside a table row produces a claim like any other\n")
    sup = d.get("suppressed_markers") or []
    if sup:
        paren_sup = [s for s in sup if s.get("reason") is None]
        formula_sup = [s for s in sup if s.get("reason") == "formula_context"]
        table_sup = [s for s in sup if s.get("reason") == "table_row"]
        ambiguous_table_sup = [
            s for s in table_sup if s.get("structural_ambiguity")
        ]
        if paren_sup:
            out.append(
                f"- Parenthetical numbers suppressed as non-citations "
                f"(document citation style is [n]/superscript): **{len(paren_sup)}** — "
                + ", ".join(
                    f"`{s['marker_raw']}` (sent. {s['sentence_index']})"
                    for s in paren_sup[:15]
                )
                + (" …" if len(paren_sup) > 15 else "")
                + "\n"
            )
        if formula_sup:
            out.append(
                f"- Bracket markers suppressed (formula/expression context): "
                f"**{len(formula_sup)}** — "
                + ", ".join(
                    f"`{s['marker_raw']}` (sent. {s['sentence_index']})"
                    for s in formula_sup[:15]
                )
                + (" …" if len(formula_sup) > 15 else "")
                + "\n"
            )
        raised = [s for s in sup if s.get("reason") == "exponent_bracket_style"]
        if raised:
            out.append(
                "- Raised numbers after a digit read as exponents, not citations "
                f"(the document cites with brackets): **{len(raised)}** — "
                + ", ".join(
                    f"`{s.get('context') or s['marker_raw']}` (sent. {s['sentence_index']})"
                    for s in raised[:15]
                )
                + (" …" if len(raised) > 15 else "")
                + "\n"
            )
        titled = [s for s in sup if s.get("reason") == "raised_on_title_line"]
        if titled:
            out.append(
                f"- Raised numbers on a heading or name line, left as text: "
                f"**{len(titled)}** — "
                + ", ".join(f"`{s['context']}`" for s in titled[:15])
                + (" …" if len(titled) > 15 else "")
                + "\n"
            )
        if table_sup:
            out.append(
                f"- Markers suppressed (table / benchmark row): "
                f"**{len(table_sup)}** — "
                + ", ".join(
                    f"`{s['marker_raw']}` (sent. {s['sentence_index']})"
                    for s in table_sup[:15]
                )
                + (" …" if len(table_sup) > 15 else "")
                + "\n"
            )
        if ambiguous_table_sup:
            out.append(
                "- ⚠️ **Markers at ambiguous checklist boundaries (suppressed "
                f"by default, opt in with `--verify-table-citations`): "
                f"{len(ambiguous_table_sup)}** — "
                + ", ".join(
                    f"`{s['marker_raw']}` (sent. {s['sentence_index']})"
                    for s in ambiguous_table_sup[:15]
                )
                + (" …" if len(ambiguous_table_sup) > 15 else "")
                + "\n"
            )
    table_only = d.get("table_only_citations") or []
    if table_only:
        out.append(
            f"- ⚠️ **Cited ONLY inside a table (never in prose → NOT verified, "
            f"review by hand): {len(table_only)}**\n"
        )
        out.append("## Table-only citations — no prose mention, no verify task\n")
        for t in table_only:
            entry = (t.get("raw_entry") or "").strip()
            out.append(
                f"- `{t.get('marker_raw')}` → [{t.get('ref_number')}]"
                + (f" {entry}" if entry else "")
            )
        out.append("")
    out.append("## Bibliography cut point\n")
    out.append(f"- Cut line: `{cut_debug.get('cut_line_index')}` "
               f"of `{cut_debug.get('total_lines')}`")
    out.append(f"- Context around cut:\n\n> {cut_debug.get('context', '')}\n")
    amb = d.get("ambiguities") or []
    orph = d.get("orphans") or []
    if amb:
        out.append(f"- **Ambiguous** citations (resolution suspended, user decides): "
                   f"**{len(amb)}**")
        if amb:
            out.append("## AMBIGUOUS citations — which source? (you decide)\n")
            for a in amb:
                cands = "; ".join(f"[{c['ref_number']}] {c['raw_entry']}" for c in a["candidates"])
                out.append(f"- `{a['marker_raw']}` → candidates: {cands}")
            out.append("")
    if orph:
        out.append(f"- **Orphan** citations (no entry in bibliography): **{len(orph)}**\n")
        if orph:
            out.append("## ORPHAN citations (not in bibliography)\n")
            for o in orph:
                out.append(f"- `{o.get('marker_raw', '?')}`")
            out.append("")
    user_res = d.get("user_resolved") or []
    if user_res:
        out.append(f"- **User-selected** associations (manually chosen for an "
                   f"orphan): **{len(user_res)}**\n")
        out.append("## USER-SELECTED associations (chosen by hand)\n")
        for u in user_res:
            entry = (u.get("raw_entry") or "").strip()
            out.append(f"- `{u.get('marker_raw')}` → [{u.get('ref_number')}]"
                       + (f" {entry}" if entry else ""))
        out.append("")
    rec = d.get("missegmented_recovered") or []
    if rec:
        out.append(f"- **Recovered** sources (present in bibliography but "
                   f"mis-segmented, split out with correct metadata): **{len(rec)}**\n")
        out.append("## RECOVERED sources (split from a mis-segmented entry)\n")
        for r in rec:
            if r.get("provenance") == "link_aliased":
                # No new entry here: the PDF's link says this citation names a
                # reference we already read, under a name the authors mistyped.
                out.append(f"- ({r['surname']}, {r['year']}) → existing ref "
                           f"[{r['ref_number']}] “{r.get('title') or '?'}” "
                           f"(the PDF link points there; the citation spells it "
                           f"differently)")
                continue
            out.append(f"- ({r['surname']}, {r['year']}) → new ref [{r['ref_number']}] "
                       f"“{r.get('title') or '?'}” (split from [{r.get('split_from_ref_number')}])")
        out.append("")
    out.append("## Claim sentences found (numbered)\n")
    for n, nmark, text in rows:
        flag = f"  ⟵ {nmark} marker(s)" if nmark else ""
        out.append(f"{n}. {text}{flag}")
    return "\n".join(out) + "\n"
