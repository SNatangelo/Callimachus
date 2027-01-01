#!/usr/bin/env python3
# core/parse/manuscript_coverage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reference-coverage measure and the superscript ground-truth vocabulary (moved verbatim from parse_manuscript)."""

try:
    from core.parse.reference_coverage import coverage_summary
except ImportError:  # direct file execution
    from reference_coverage import coverage_summary


# What an extractor says about raised digits, and what each answer is worth.
#
#   "glyphs"        PDF — read off the document's own glyph flags
#   "markup"        DOCX (w:vertAlign), and any txt/markdown that spells its
#                   superscripts out: <sup>1</sup>, ^1^, ¹ (see extractors/superscript)
#   "cite-commands" LaTeX — citations are \cite{}, never conveyed typographically
#   "text-heuristic" PDF with no usable glyph metadata (scan, flattened) — inferred
#   "disabled"      PDF, superscript recovery switched off by the operator
#   None            nothing in this file says a digit is raised, and nothing in it
#                   could have — the markers, if there were any, are gone
#   absent          an extractor that does not say (third-party) — treated as unknown
#
# Only the None case is hopeless, and it is hopeless in a specific way: the information
# was destroyed before the file reached us.  Note it is a property of the FILE, not of
# the format — a .md that writes "cases^1,2^" is as sighted here as a DOCX.
_SUPERSCRIPT_GROUND_TRUTH = frozenset({"glyphs", "markup", "cite-commands"})
_SUPERSCRIPT_UNDECLARED = "unknown"


def _reference_coverage(references: list[dict], citations: list[dict],
                        superscript_source, table_only=(), orphans=(),
                        bibliography_found=True) -> dict:
    """How many of the references the document lists are actually cited.

    This is the only signal that catches a SILENT parse failure.  The orphan count
    cannot: an orphan is a citation whose source is missing, so a citation that was
    never DETECTED cannot become one.  A paper that cites by superscript, handed to
    us as .txt, parses to no markers, no claims and no orphans — plain text has no
    superscripts, so "in all cases.35" is just a number — and every check we have
    reports success on a document we read 60% of.

    A document that lists N references cites nearly all of them; when it does not,
    the markers were eaten.  On the corpus a healthy parse covers 76-100% of its
    references and a mutilated one covers 0-33%, which is a gap, not a gradient.

    A citation inside a table counts.  "Is this reference cited anywhere?" and "is
    this sentence a claim we can verify?" are two different questions, and only the
    second one has a reason to refuse a table row: a benchmark row is a label in a
    column, not an assertion.  But the reference it names IS cited — "Zhu et al.
    (2013) [40]" in Table 4 of *Attention Is All You Need* is the only mention that
    paper makes of [40] — and counting it as uncited would have this measure raise
    an alarm about the parser every time a paper compares itself to prior work in a
    table, which is most of them.  So the table markers, already collected by
    ``_table_only_citations``, are counted here and only here; they still produce no
    claim and no verification task.

    ``uncited`` is what is left: references the document lists and never names, in
    prose or in a table.  That is the list worth reading — every entry is either a
    marker we failed to find or a reference the authors never cited.

    ``fatal`` is the subset we refuse outright: coverage collapsed AND the format
    cannot carry a superscript, so the markers are not recoverable from this file by
    any means.  Low coverage in a format that CAN carry them is a parser problem —
    ours to fix, and no reason to reject the manuscript — so it only warns."""
    in_prose = {c.get("ref_id") for c in citations if c.get("ref_id")}
    in_tables = {t.get("ref_id") for t in (table_only or ()) if t.get("ref_id")}
    cited_ids = in_prose | in_tables
    # A "Further reading" entry is not a reference the paper failed to cite, it is one
    # it never meant to cite — so it belongs in neither half of this ratio.  Only an
    # UNCITED one is set aside: should the flag have reached a real reference, the
    # citation that names it keeps it counted, so the flag can never hide a marker we
    # failed to read (which is the one thing this measure exists to catch).
    further = [r.get("ref_number") for r in references
               if r.get("further_reading") and r.get("id") not in cited_ids]
    counted = [r for r in references
               if not (r.get("further_reading") and r.get("id") not in cited_ids)]
    out = coverage_summary(
        len(cited_ids), len(counted), len(in_prose), len(in_tables - in_prose),
        format_is_blind=superscript_source is None,
        # A list that was found yet yielded nothing is withheld on purpose (fail closed,
        # its markers stay orphans); only a document with no list text is refused.
        markers=0 if bibliography_found else max(len(citations), len(orphans)),
    )
    out["uncited"] = [r.get("ref_number") for r in counted if r.get("id") not in cited_ids]
    if further:  # said only when there is a second list — most papers have none
        out["further_reading"] = further
    return out
