#!/usr/bin/env python3
# core/parse/table_citations.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Table-citation policy and table-only citation collection (moved verbatim from parse_manuscript)."""

import os


ENV_VERIFY_TABLE_CITATIONS = "CITATION_VERIFIER_VERIFY_TABLE_CITATIONS"


def verify_table_citations() -> bool:
    """Whether a citation found inside a table row becomes a verification task.

    Default OFF, and the default is the honest one: a benchmark row ("BERT 88.5
    [12]") is a label in a column, not an assertion — there is no sentence to check
    the source against, so a verdict on it would be a verdict on nothing.  Dropped
    markers are never lost silently: they are counted for reference coverage and
    listed in the report as "cited only in a table — not verified".

    Turned on (``--verify-table-citations`` / ``CITATION_VERIFIER_VERIFY_TABLE_CITATIONS=1``)
    the table markers stay in, and the row becomes an ordinary claim like any other.
    Useful when the tables ARE the argument (a review's comparison table), at the
    price of low-signal verdicts on rows that assert nothing."""
    return (os.environ.get(ENV_VERIFY_TABLE_CITATIONS, "0").strip().lower()
            in ("1", "true", "yes", "on"))


def _table_only_citations(suppressed, citations, references):
    """References cited ONLY inside a suppressed table row — never in prose.

    Table-row suppression correctly drops benchmark-score rows, but a citation
    that names a comparison system (e.g. ``CSE (Akbik et al., 2018)``) is still a
    real reference.  When such a reference appears nowhere else it would vanish
    silently and never be verified; collect these so the report can flag them for
    manual review instead."""
    cited = {row.get("ref_number") for row in citations if row.get("ref_number")}
    ref_by_num = {r["ref_number"]: r for r in references}
    out, seen = [], set()
    for s in suppressed:
        if s.get("reason") != "table_row":
            continue
        for rn in s.get("ref_numbers") or []:
            if rn in cited or rn in seen:
                continue
            seen.add(rn)
            ref = ref_by_num.get(rn, {})
            out.append({"ref_number": rn, "ref_id": ref.get("id"),
                        "marker_raw": s.get("marker_raw"),
                        "raw_entry": (ref.get("raw_entry") or "")[:160]})
    return out
