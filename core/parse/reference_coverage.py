# core/parse/reference_coverage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Coverage policy shared by Parse and the independent SQLite projection."""

import json
import os


def _load_thresholds() -> tuple[float, int]:
    path = os.path.join(os.path.dirname(__file__), "config", "coverage.json")
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
        return float(raw["min_coverage_pct"]), int(raw["min_references"])
    except (OSError, ValueError, KeyError, TypeError):
        return 50.0, 5


_MIN_COVERAGE_PCT, _MIN_COVERAGE_REFS = _load_thresholds()


def coverage_summary(
    cited: int, total: int, in_prose: int, table_only: int, *,
    format_is_blind: bool, markers: int = 0,
) -> dict:
    pct = 100.0 * cited / total if total else 0.0
    out = {
        "cited": cited, "total": total, "pct": round(pct, 1),
        "in_prose": in_prose, "in_tables": table_only,
        "warning": None, "fatal": False,
    }
    if total == 0 and markers > 0:
        # Citations were read but no reference list was: every one is an orphan and
        # nothing in the document can be verified.  A list without a recognised
        # heading is never guessed at, so the document is refused with the remedy.
        out["warning"] = (
            f"{markers} citation markers were found but no reference list was read")
        out["remedy"] = (
            "Head the list with a bibliography heading (References, Bibliography, ...) "
            "or supply a PDF")
        out["fatal"] = True
        return out
    # A large table-only share can expose accidental prose suppression.
    if table_only >= 3 and table_only * 4 > in_prose:
        out["table_warning"] = (
            f"{table_only} references appear only in table-like regions versus "
            f"{in_prose} in prose; inspect structural table suppression")
    # Compare before rounding the display value.
    if total >= _MIN_COVERAGE_REFS and pct < _MIN_COVERAGE_PCT:
        if format_is_blind:
            lead = (
                "citation markers were probably lost or not recognised: either "
                "this format cannot represent a superscript, so a paper citing "
                "by superscript arrives with its markers already gone, or the "
                "paper's in-text citations (for example author-year) were not "
                "recognised")
        else:
            lead = (
                "citation markers were probably lost: the body's citation "
                "markers may not have been recognised")
        out["warning"] = (
            f"only {cited} of {total} references are ever cited ({pct:.0f}%) — "
            f"{lead}")
        out["fatal"] = format_is_blind
    return out
