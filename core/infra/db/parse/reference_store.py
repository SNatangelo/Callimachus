#!/usr/bin/env python3
# core/infra/db/parse/reference_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository parse coverage, claims, references and reference identity (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import json
from typing import Any
from core.parse.reference_coverage import coverage_summary
from core.infra.db.models import CitationRecord, ClaimRecord, ReferenceRecord
from core.infra.db.projections import (
    _citation_record,
    _claim_record,
    _effective_reference_record,
    _reference_record,
)
from core.infra.db.repository_helpers import _now

JsonDict = dict[str, Any]


def parse_coverage(repo) -> JsonDict:
    state = repo._conn.execute("SELECT present FROM parse_table_citation_state WHERE singleton=1").fetchone()
    if state is None:
        raise RuntimeError("parse table citation state is missing")
    if not state["present"]:
        return {}
    references = repo.list_references()
    parent_ids = {
        row["ref_id"] for row in repo._conn.execute(
            "SELECT ref_id FROM footnote_note_parents"
        )
    }
    projected_child_ids = {
        row["ref_id"] for row in repo._conn.execute(
            "SELECT ref_id FROM footnote_note_sources"
        )
    } - parent_ids
    prose = {row.ref_id for row in repo.list_citations()} | {
        row["ref_id"] for row in repo._parse_link_silent_citations()
    }
    tables = {row["ref_id"] for row in repo.parse_table_citations()}
    cited = prose | tables
    further = {row[0] for row in repo._conn.execute("SELECT ref_id FROM parse_coverage_further_reading")}
    counted = [row for row in references
               if row.ref_id not in projected_child_ids
               and (row.ref_id not in further or row.ref_id in cited)]
    source = repo._conn.execute("SELECT superscript_source_kind,superscript_source,further_reading_count,missing_latex_inputs FROM parse_coverage_state WHERE singleton=1").fetchone()
    if source is None:
        raise RuntimeError("parse coverage state is missing")
    if source["further_reading_count"] != len(further):
        raise RuntimeError("parse coverage storage is inconsistent")
    if source["superscript_source_kind"] not in {"absent", "null", "text"} or (
        source["superscript_source_kind"] == "text" and (
            type(source["superscript_source"]) is not str or not source["superscript_source"] or "\0" in source["superscript_source"]
        )
    ) or (source["superscript_source_kind"] != "text" and source["superscript_source"] is not None):
        raise RuntimeError("parse coverage storage is inconsistent")
    out = coverage_summary(
        len(cited), len(counted), len(prose), len(tables - prose),
        format_is_blind=source["superscript_source_kind"] == "null",
    )
    out["uncited"] = [row.ref_number for row in counted if row.ref_id not in cited]
    excluded = [row.ref_number for row in references if row.ref_id in further and row.ref_id not in cited]
    if excluded:
        out["further_reading"] = excluded
    missing_inputs = json.loads(source["missing_latex_inputs"])
    if missing_inputs:
        out["missing_latex_inputs"] = missing_inputs
    return out


def _replace_parse_coverage_inputs(repo, coverage: JsonDict, extract: JsonDict) -> None:
    further = coverage.get("further_reading", [])
    if type(further) is not list or any(type(number) is not int for number in further):
        raise ValueError("parse coverage further_reading is invalid")
    refs = {row["ref_number"]: row["ref_id"] for row in repo._conn.execute("SELECT ref_id,ref_number FROM reference_entries")}
    if len(set(further)) != len(further) or any(number not in refs for number in further):
        raise ValueError("parse coverage further_reading references an unknown reference")
    if type(extract) is not dict:
        raise ValueError("parse extract is invalid")
    missing_inputs = coverage.get("missing_latex_inputs", [])
    if type(missing_inputs) is not list or any(
            type(name) is not str or not name or "\0" in name for name in missing_inputs):
        raise ValueError("parse coverage missing_latex_inputs is invalid")
    value = extract.get("superscript_source")
    kind = "absent" if "superscript_source" not in extract else ("null" if value is None else "text")
    if kind == "text" and (type(value) is not str or not value or "\0" in value):
        raise ValueError("parse superscript source is invalid")
    repo._conn.execute("DELETE FROM parse_coverage_further_reading")
    repo._conn.execute("UPDATE parse_coverage_state SET superscript_source_kind=?,superscript_source=?,further_reading_count=?,missing_latex_inputs=? WHERE singleton=1", (kind, value if kind == "text" else None, len(further), json.dumps(missing_inputs)))
    repo._conn.executemany("INSERT INTO parse_coverage_further_reading(ref_id) VALUES(?)", ((refs[number],) for number in further))


def list_claims(repo) -> list[ClaimRecord]:
    rows = repo._conn.execute(
        """
            SELECT * FROM claims
            ORDER BY claim_order, claim_id
            """
    ).fetchall()
    return [_claim_record(row) for row in rows]


def _claim_marker_numbers(repo, claim_id: str) -> list[object]:
    rows = repo._conn.execute(
        """
            SELECT marker_number FROM claim_marker_members
            WHERE claim_id = ? ORDER BY member_order
            """,
        (claim_id,),
    ).fetchall()
    return [row["marker_number"] for row in rows]


def list_references(
    repo, *, offset: int = 0, limit: int | None = None,
) -> list[ReferenceRecord]:
    """Return Parse references in stable order, optionally as a DB page."""
    if type(offset) is not int or not 0 <= offset <= (1 << 63) - 1:
        raise ValueError("reference offset must be a non-negative SQLite integer")
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("reference limit must be a positive integer")
    if limit is None and offset == 0:
        rows = repo._conn.execute(
            """
                SELECT * FROM reference_entries
                ORDER BY ref_number, ref_id
                """
        ).fetchall()
    elif limit is None:
        rows = repo._conn.execute(
            """
                SELECT * FROM reference_entries
                ORDER BY ref_number, ref_id
                LIMIT -1 OFFSET ?
                """,
            (offset,),
        ).fetchall()
    else:
        rows = repo._conn.execute(
            """
                SELECT * FROM reference_entries
                ORDER BY ref_number, ref_id
                LIMIT ? OFFSET ?
                """,
            (limit, offset),
        ).fetchall()
    return [_reference_record(repo._conn, row) for row in rows]


def count_references(repo) -> int:
    """Count Parse references without materializing their records."""
    row = repo._conn.execute(
        "SELECT COUNT(*) FROM reference_entries"
    ).fetchone()
    return int(row[0])


def list_effective_references(
    repo, *, offset: int = 0, limit: int | None = None,
) -> list[ReferenceRecord]:
    """Return current operational sources, including immutable child overlays."""
    if type(offset) is not int or not 0 <= offset <= (1 << 63) - 1:
        raise ValueError("reference offset must be a non-negative SQLite integer")
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("reference limit must be a positive integer")
    rows = repo.effective_parse_payload().get("references", [])
    ordered = sorted(
        rows,
        key=lambda row: (int(row.get("ref_number", 0)), str(row.get("id") or "")),
    )
    page = ordered[offset:] if limit is None else ordered[offset:offset + limit]
    return [_effective_reference_record(row) for row in page]


def count_effective_references(repo) -> int:
    """Count current operational sources after footnote/correction overlays."""
    return len(repo.effective_parse_payload().get("references", []))


def get_effective_reference(repo, ref_id: str) -> ReferenceRecord | None:
    """Resolve one current operational source, including corrected children."""
    row = next(
        (item for item in repo.effective_parse_payload().get("references", ())
         if item.get("id") == ref_id),
        None,
    )
    return None if row is None else _effective_reference_record(row)


def _reference_payload(repo, ref_id: str | None) -> JsonDict | None:
    """Return the full current effective reference mapping, including Parse facts."""
    if not ref_id:
        return None
    reference = repo.get_effective_reference(ref_id)
    return None if reference is None else vars(reference)


def _effective_reference_for_task(repo, row) -> JsonDict | None:
    """Provide source-identity task replay with the actual current Parse reference."""
    if row["task_kind"] != "source_identity_attestation":
        return None
    return repo._reference_payload(row["ref_id"])


def list_citations(repo) -> list[CitationRecord]:
    rows = repo._conn.execute(
        """
            SELECT * FROM citations
            ORDER BY citation_id
            """
    ).fetchall()
    return [_citation_record(row) for row in rows]


def get_reference(repo, ref_id: str) -> ReferenceRecord | None:
    row = repo._conn.execute(
        """
            SELECT * FROM reference_entries
            WHERE ref_id = ?
            """,
        (ref_id,),
    ).fetchone()
    return None if row is None else _reference_record(repo._conn, row)


def upsert_reference_identity(
    repo,
    ref_id: str,
    *,
    identity_key: str,
    identity_scheme: str,
    canonical_doi: str | None = None,
    canonical_pmid: str | None = None,
    canonical_isbn: str | None = None,
    canonical_url: str | None = None,
    normalized_title: str | None = None,
    normalized_author_year: str | None = None,
    identity_status: str,
) -> None:
    with repo._conn:
        repo._conn.execute(
            """
                INSERT INTO reference_identity(
                  ref_id, identity_key, identity_scheme, canonical_doi, canonical_pmid,
                  canonical_isbn, canonical_url, normalized_title, normalized_author_year,
                  identity_status
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ref_id) DO UPDATE SET
                  identity_key = excluded.identity_key,
                  identity_scheme = excluded.identity_scheme,
                  canonical_doi = excluded.canonical_doi,
                  canonical_pmid = excluded.canonical_pmid,
                  canonical_isbn = excluded.canonical_isbn,
                  canonical_url = excluded.canonical_url,
                  normalized_title = excluded.normalized_title,
                  normalized_author_year = excluded.normalized_author_year,
                  identity_status = excluded.identity_status
                """,
            (
                ref_id,
                identity_key,
                identity_scheme,
                canonical_doi,
                canonical_pmid,
                canonical_isbn,
                canonical_url,
                normalized_title,
                normalized_author_year,
                identity_status,
            ),
        )
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))


def effective_reference_identity(repo, ref_id: str) -> JsonDict:
    row = repo._conn.execute("SELECT e.title,e.doi,o.title_present,o.title AS override_title,o.doi_present,o.doi AS override_doi FROM reference_entries e LEFT JOIN manual_reference_identity_overrides o ON o.ref_id=e.ref_id WHERE e.ref_id=?", (ref_id,)).fetchone()
    if row is None: raise ValueError("reference is unavailable")
    return {"title": row["override_title"] if row["title_present"] else row["title"], "doi": row["override_doi"] if row["doi_present"] else row["doi"]}


def effective_footnote_sources(repo, note_id: str) -> list[JsonDict]:
    """Resolved-only footnote sources; raw parse citations are untouched."""
    row = repo._conn.execute("SELECT extraction_status FROM footnote_notes WHERE note_id=?", (note_id,)).fetchone()
    if row is None: raise ValueError("footnote note is unavailable")
    override = repo._manual_footnote_source_overrides().get(note_id)
    if override is not None:
        if override["action"] != "split_sources":
            return []
        return [
            source for source in repo._manual_footnote_override_sources()
            if source["note_id"] == note_id
        ]
    if row["extraction_status"] != "sources_extracted": return []
    return [dict(item) for item in repo._conn.execute("SELECT ref_id,source_order,raw_start,raw_end FROM footnote_note_sources WHERE note_id=? ORDER BY source_order", (note_id,))]


def reference_recorded_at(repo) -> dict[str, str]:
    """When each reference row was written; a child run keeps its parent's instants."""
    return {row["ref_id"]: row["created_at"] for row in repo._conn.execute(
        "SELECT ref_id,created_at FROM operational_references")}
