#!/usr/bin/env python3
# core/infra/db/parse/projection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Raw and effective Parse payload projections from repository state."""

from __future__ import annotations

import json
import os

from core.parse import reference_list_notices

from ..models import JsonDict
from .manuscript_extraction import read_manuscript_extraction
from ..row_projection import _citation_dict, _claim_dict, _reference_dict

def parse_payload(repo) -> JsonDict:
    run = repo.get_run()
    manuscript_identity = repo.manuscript_identity_payload()
    payload = {
        "manuscript": {
            "id": run.run_id,
            "filename": os.path.basename(run.input_path),
            "input_path": run.input_path,
            "sha256": run.input_sha256,
            "accuracy": run.accuracy,
            # A payload stored without its extraction facts (a repository
            # built outside the Parse phase) says so instead of naming one.
            "parser_version": "db-only",
            "citation_mode": None,
        },
        "claims": [
            _claim_dict(row, repo._claim_marker_numbers(row.claim_id))
            for row in repo.list_claims()
        ],
        "references": [_reference_dict(row) for row in repo.list_references()],
        "citations": (
            [_citation_dict(row) for row in repo.list_citations()]
            + repo._parse_link_silent_citations()
        ),
        "coverage": repo.parse_coverage(),
        "table_only_citations": repo.parse_table_citations(),
        "_debug": {},
    }
    unresolved = []
    for row in repo._conn.execute("SELECT * FROM unresolved_citations ORDER BY occurrence_order"):
        raw = json.loads(row["raw_citation_json"])
        raw["occurrence_id"] = row["occurrence_id"]
        raw["claim_id"] = row["claim_id"]
        raw["marker_raw"] = row["marker_raw"]
        raw["candidate_ref_ids"] = [x["ref_id"] for x in repo._conn.execute("SELECT ref_id FROM unresolved_citation_candidates WHERE occurrence_id=? ORDER BY candidate_order", (row["occurrence_id"],))]
        raw.update(surname=row["surname"], year=row["citation_year"], canonical=row["canonical"])
        raw["_raw_citation_present"] = bool(row["raw_citation_present"])
        unresolved.append(raw)
    payload["citations"].extend(x for x in unresolved if x.pop("_raw_citation_present"))
    payload["ambiguities"] = []
    for x in unresolved:
        if not x.get("candidate_ref_ids"):
            continue
        candidates = []
        for ref_id in x["candidate_ref_ids"]:
            ref = repo.get_reference(ref_id)
            if ref is None:
                raise RuntimeError("unresolved citation candidate is unavailable")
            candidates.append({"ref_number": ref.ref_number, "raw_entry": ref.raw_entry[:160]})
        payload["ambiguities"].append({"marker_raw": x.get("marker_raw"), "surname": x.get("surname"), "year": x.get("year"), "claim_id": x.get("claim_id"), "candidates": candidates, "occurrence_id": x.get("occurrence_id")})
    payload["_debug"]["orphans"] = [x for x in unresolved if not x.get("candidate_ref_ids")]
    extraction = read_manuscript_extraction(repo._conn)
    if extraction is not None:
        extract = {key: extraction.pop(key, None)
                   for key in ("pdf_structure_flags", "possible_citations",
                               "raised_not_read", reference_list_notices.KEY)}
        payload["manuscript"].update(extraction)
        extract = {key: value for key, value in extract.items() if value}
        if extract:
            payload["_debug"]["extract"] = extract
    payload["_debug"]["reference_coverage"] = payload["coverage"]
    if manuscript_identity is not None:
        payload["manuscript"]["title"] = manuscript_identity["final_title"]
        payload["manuscript"]["title_identity"] = manuscript_identity
    footnote_notes = repo._footnote_notes()
    if footnote_notes:
        payload.update({
            "footnote_notes": footnote_notes,
            "footnote_note_sources": repo._footnote_note_sources(),
            "claim_footnotes": repo._claim_footnotes(),
        })
    return payload

def effective_parse_payload(repo) -> JsonDict:
    """Non-mutating Parse projection for operational Resolve/Fetch consumers."""
    payload = repo.parse_payload()
    notes = {row["note_id"]: row for row in payload.get("footnote_notes", [])}
    parents = {row["note_id"]: row["ref_id"] for row in repo._conn.execute("SELECT note_id,ref_id FROM footnote_note_parents")}
    if set(parents) != set(notes):
        raise RuntimeError("footnote Note parent projection is incomplete")
    sources = repo._footnote_note_sources()
    overrides = repo._manual_footnote_source_overrides()
    manual_sources = repo._manual_footnote_override_sources()
    manual_ref_ids = {source["ref_id"] for source in manual_sources}
    for source in manual_sources:
        source["_manual_override"] = True
    manual_by_note: dict[str, list[JsonDict]] = {}
    for source in manual_sources:
        manual_by_note.setdefault(source["note_id"], []).append(source)
    for note_id, override in overrides.items():
        members = manual_by_note.get(note_id, [])
        if override["action"] == "split_sources":
            if len(members) < 2 or [item["source_order"] for item in members] != list(range(len(members))):
                raise RuntimeError("manual footnote split overlay is incomplete")
        elif members:
            raise RuntimeError("manual footnote suppression overlay has sources")
    by_note: dict[str, list[JsonDict]] = {}
    for source in sources: by_note.setdefault(source["note_id"], []).append(source)
    for note_id, override in overrides.items():
        by_note[note_id] = (
            manual_by_note.get(note_id, [])
            if override["action"] == "split_sources" else []
        )
    # A deterministic one-source footnote already uses its parent reference.
    # Keep that raw projection in place; only an actual replacement by child
    # sources is a manual split and receives manual provenance downstream.
    passthrough_parents = {
        parent_id
        for note_id, parent_id in parents.items()
        if note_id not in overrides
        and notes.get(note_id, {}).get("extraction_status") == "sources_extracted"
        and len(by_note.get(note_id, [])) == 1
        and by_note[note_id][0]["ref_id"] == parent_id
    }
    suppressed = set(parents.values()) - passthrough_parents
    projected_child_ids = {
        source["ref_id"]
        for note_id, parent_id in parents.items()
        if parent_id not in passthrough_parents
        for source in by_note.get(note_id, [])
        if source["ref_id"] != parent_id and not source.get("_manual_override")
    }
    refs = {r["id"]: dict(r) for r in payload["references"] if r["id"] not in suppressed}
    parent_notes = {ref_id: note_id for note_id, ref_id in parents.items()}
    child_by_note: dict[str, list[JsonDict]] = {}
    claims = {c["claim_id"] for c in payload["claims"]}
    for note_id, parent_id in sorted(parents.items()):
        note = notes.get(note_id)
        members = by_note.get(note_id, []) if note and (
            note["extraction_status"] == "sources_extracted"
            or overrides.get(note_id, {}).get("action") == "split_sources"
        ) else []
        if parent_id in passthrough_parents:
            continue
        if not members: continue
        claim_ids = [r["claim_id"] for r in repo._conn.execute("SELECT claim_id FROM claim_footnotes WHERE note_id=? ORDER BY claim_id", (note_id,))]
        for source in members:
            if source.get("_manual_override"):
                item = {
                    "id": source["ref_id"], "ref_id": source["ref_id"],
                    "ref_number": source["ref_number"], "raw_entry": source["source_text"],
                    "title": None, "doi": None, "pmid": None, "isbn": None,
                    "url": None, "year": None, "ay_surname": None,
                    "ay_year": None, "ay_suffix": None, "source_type": "unknown",
                    "source_kind": "footnote_source", "indexability": "unknown",
                    "source_type_confidence": "manual_split",
                }
            else:
                ref = repo.get_reference(source["ref_id"])
                if ref is None: raise RuntimeError("effective footnote source is unavailable")
                item = _reference_dict(ref)
                identity = repo.effective_reference_identity(source["ref_id"])
                item.update(title=identity["title"], doi=identity["doi"])
            projection = {"note_number": note["note_number"], "source_order": source["source_order"], "source_count": len(members), "original_ref_id": parent_id}
            if source.get("_manual_override"):
                item.update(_manual_parse=projection)
            else:
                item.update(_footnote_projection=projection)
            refs[item["id"]] = item
            child_by_note.setdefault(note_id, []).append(item)
    for ref_id, item in list(refs.items()):
        if ref_id in manual_ref_ids:
            continue
        identity = repo.effective_reference_identity(ref_id)
        if identity != {"title": item.get("title"), "doi": item.get("doi")}:
            audit = repo._conn.execute("SELECT answer_id,applied_at FROM manual_reference_identity_overrides WHERE ref_id=?", (ref_id,)).fetchone()
            item.update(title=identity["title"], doi=identity["doi"], _manual_identity_overlay={"original_title": item.get("title"), "original_doi": item.get("doi"), "answer_id": audit["answer_id"], "applied_at": audit["applied_at"]})
    effective_refs = []
    for row in payload["references"]:
        if row["id"] in projected_child_ids:
            continue
        note_id = parent_notes.get(row["id"])
        if note_id is None or row["id"] in passthrough_parents:
            effective_refs.append(refs.pop(row["id"]))
        else:
            effective_refs.extend(child_by_note.get(note_id, []))
    unavailable_note_numbers = sorted(
        notes[note_id]["note_number"]
        for note_id, parent_id in parents.items()
        if parent_id not in passthrough_parents
    )
    if unavailable_note_numbers:
        for item in effective_refs:
            item["_footnote_unavailable_note_numbers"] = unavailable_note_numbers
    payload["references"] = effective_refs
    effective_citations = []
    seen_edges: set[tuple[str, str]] = set()
    for citation in payload["citations"]:
        note_id = parent_notes.get(citation.get("ref_id"))
        if note_id is None or citation.get("ref_id") in passthrough_parents:
            key = (citation.get("claim_id"), citation.get("ref_id"))
            if citation.get("ref_id") is None or key not in seen_edges:
                effective_citations.append(citation)
                seen_edges.add(key)
            continue
        members = child_by_note.get(note_id, [])
        for item in members:
            key = (citation.get("claim_id"), item["id"])
            if key in seen_edges: continue
            source = next(s for s in by_note[note_id] if s["ref_id"] == item["id"])
            effective_citations.append({**citation, "ref_id": item["id"], "ref_number": item["ref_number"], "provenance": "manual_footnote_split" if source.get("_manual_override") else "parsed_footnote_split", "note_number": notes[note_id]["note_number"], "source_order": source["source_order"], "source_count": len(members), "original_ref_id": citation["ref_id"], "original_ref_number": citation["ref_number"]})
            seen_edges.add(key)
    payload["citations"] = effective_citations
    # Applied attribution is an overlay; raw unresolved facts stay in parse_payload.
    attribution = list(repo._conn.execute("""
            SELECT o.*, a.answer_id,a.actor_type,a.submitted_at FROM manual_citation_attribution_overrides o
            JOIN task_answers a ON a.answer_id=o.answer_id
            ORDER BY o.task_id
        """))
    unresolved_ids = {row["occurrence_id"] for row in attribution if row["occurrence_id"] is not None}
    payload["citations"] = [c for c in payload["citations"] if c.get("occurrence_id") not in unresolved_ids]
    seen = {(c.get("claim_id"), c.get("ref_id")) for c in payload["citations"]}
    for row in attribution:
        if row["direction"] == "citation_to_reference":
            raw = repo._conn.execute("SELECT claim_id,marker_raw FROM unresolved_citations WHERE occurrence_id=?", (row["occurrence_id"],)).fetchone()
            claim_id, ref_id = raw["claim_id"], row["ref_id"]
            marker_raw = raw["marker_raw"]
        else:
            claim_id, ref_id, marker_raw = row["claim_id"], row["ref_id"], None
        if (claim_id, ref_id) in seen:
            # The human adjudicated a distinct unresolved occurrence which
            # happens to confirm an already-present edge.  Preserve that
            # decision in the audit projection, while keeping the effective
            # operational edge set unique.
            continue
        ref = repo._conn.execute("SELECT ref_number FROM operational_references WHERE ref_id=?", (ref_id,)).fetchone()
        if ref is None:
            raise RuntimeError("manual citation attribution source is unavailable")
        reason_row = repo._conn.execute("SELECT reason FROM task_manual_parse_review_answers WHERE answer_id=?", (row["answer_id"],)).fetchone()
        payload["citations"].append({"claim_id": claim_id, "ref_id": ref_id, "ref_number": ref["ref_number"], "marker_raw": marker_raw, "provenance": "manual_citation_attribution", "manual_attribution": {"task_id": row["task_id"], "answer_id": row["answer_id"], "direction": row["direction"], "origin": row["candidate_origin"], "score": row["candidate_score"], "reason": reason_row["reason"], "actor_type": row["actor_type"], "submitted_at": row["submitted_at"], "applied_at": row["applied_at"]}})
        seen.add((claim_id, ref_id))
    return repo._apply_source_correction_overlay(payload)
