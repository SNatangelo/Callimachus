#!/usr/bin/env python3
# core/infra/db/parse/footnote_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository parse payload, manual parse review and footnote provenance (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import hashlib
from typing import Any
from core.infra.db.parse.projection import (
    effective_parse_payload as _effective_parse_payload_projection,
    parse_payload as _parse_payload_projection,
)
from core.infra.db.parse.storage import (
    replace_cited_coordinates as _store_cited_coordinates,
    replace_parse_payload as _store_parse_payload,
)
from core.infra.db.value_contracts import _validate_identifier
from core.infra.db.repository_helpers import _now

JsonDict = dict[str, Any]


def replace_parse_payload(
    repo,
    *,
    claims: list[JsonDict],
    references: list[JsonDict],
    citations: list[JsonDict],
    manuscript_text: str | None = None,
    manuscript_identity: JsonDict | None = None,
    manuscript_extraction: JsonDict | None = None,
    table_only_citations: list[JsonDict] | None = None,
    coverage: JsonDict | None = None,
    parse_extract: JsonDict | None = None,
    footnote_notes: list[JsonDict] | None = None,
    footnote_note_sources: list[JsonDict] | None = None,
    claim_footnotes: list[JsonDict] | None = None,
    footnote_note_parents: list[JsonDict] | None = None,
    ambiguities: list[JsonDict] | None = None,
    orphan_diagnostics: list[JsonDict] | None = None,
    advance_phase: bool = True,
) -> None:
    _store_parse_payload(
        repo,
        now_factory=_now,
        claims=claims,
        references=references,
        citations=citations,
        manuscript_text=manuscript_text,
        manuscript_identity=manuscript_identity,
        manuscript_extraction=manuscript_extraction,
        table_only_citations=table_only_citations,
        coverage=coverage,
        parse_extract=parse_extract,
        footnote_notes=footnote_notes,
        footnote_note_sources=footnote_note_sources,
        claim_footnotes=claim_footnotes,
        footnote_note_parents=footnote_note_parents,
        ambiguities=ambiguities,
        orphan_diagnostics=orphan_diagnostics,
        advance_phase=advance_phase,
    )


def _replace_cited_coordinates(
    repo, ref_id: str, raw_entry: str, coordinates: object,
) -> None:
    """Store closed-vocabulary Parse coordinate facts and their raw spans."""
    _store_cited_coordinates(repo, ref_id, raw_entry, coordinates)


def parse_payload(repo) -> JsonDict:
    return _parse_payload_projection(repo)


def effective_parse_payload(repo) -> JsonDict:
    """Non-mutating Parse projection for operational Resolve/Fetch consumers."""
    return _effective_parse_payload_projection(repo)


def manual_parse_review_projection(repo) -> list[JsonDict]:
    """Audit projection of applied Parse adjudications and open note facts.

    This intentionally reads only accepted answers that were atomically
    applied.  Pending instructions and unaccepted answer attempts are not
    operational evidence and must not leak into a report projection.
    """
    applied = {
        row["task_id"]: dict(row)
        for row in repo._conn.execute(
            """
                SELECT t.task_id,t.note_id,t.ref_id,d.review_kind,d.target_sha256,
                       a.answer_id,a.actor_type,a.submitted_at,x.action,x.reason,
                       q.producer_class,q.producer_identity,q.ingress_kind,q.authority_id,
                       p.applied_at
                FROM tasks t
                JOIN task_manual_parse_review_details d ON d.task_id=t.task_id
                JOIN manual_parse_review_applications p ON p.task_id=t.task_id
                JOIN task_answers a ON a.answer_id=p.answer_id
                JOIN task_manual_parse_review_answers x ON x.answer_id=a.answer_id
                LEFT JOIN task_answer_provenance q ON q.answer_id=a.answer_id
                WHERE t.task_kind='manual_parse_review' AND t.status='applied'
                  AND a.accepted_for_processing=1 AND a.generation=t.generation
                  AND p.generation=t.generation
                ORDER BY t.task_id
                """
        )
    }
    applied_by_note = {
        row["note_id"]: row for row in applied.values() if row["note_id"] is not None
    }
    rows: list[JsonDict] = []
    source_counts = {
        row["note_id"]: int(row["source_count"])
        for row in repo._conn.execute(
            "SELECT note_id,COUNT(*) AS source_count FROM footnote_note_sources GROUP BY note_id"
        )
    }
    for note_id, override in repo._manual_footnote_source_overrides().items():
        source_counts[note_id] = (
            int(repo._conn.execute(
                "SELECT COUNT(*) FROM manual_footnote_source_override_sources WHERE note_id=?",
                (note_id,),
            ).fetchone()[0])
            if override["action"] == "split_sources" else 0
        )
    for note in repo._conn.execute(
        "SELECT note_id,note_number,extraction_status FROM footnote_notes ORDER BY manuscript_id,note_number,note_id"
    ):
        decision = applied_by_note.get(note["note_id"])
        if note["extraction_status"] not in {"no_sources", "ambiguous"} and not (
            decision and decision["action"] in {"split_sources", "skip_review"}
        ):
            continue
        effective_status = note["extraction_status"]
        if decision and decision["action"] == "split_sources":
            effective_status = "sources_extracted"
        elif decision and decision["action"] == "no_sources":
            effective_status = "no_sources"
        elif decision and decision["action"] == "keep_ambiguous":
            effective_status = "ambiguous"
        elif decision and decision["action"] == "skip_review":
            effective_status = "skipped"
        rows.append({
            "subject_type": "footnote_note",
            "subject_id": note["note_id"],
            "note_number": note["note_number"],
            "status": effective_status,
            "action": decision["action"] if decision else None,
            "source_count": source_counts.get(note["note_id"], 0),
            "manual_review_required": effective_status == "ambiguous" and decision is None,
            "task_id": decision["task_id"] if decision else None,
            "answer_id": decision["answer_id"] if decision else None,
            "target_sha256": decision["target_sha256"] if decision else None,
            "reason": decision["reason"] if decision else None,
            "actor_type": decision["actor_type"] if decision else None,
            "producer_class": decision["producer_class"] if decision else None,
            "producer_identity": decision["producer_identity"] if decision else None,
            "ingress_kind": decision["ingress_kind"] if decision else None,
            "authority_id": decision["authority_id"] if decision else None,
            "submitted_at": decision["submitted_at"] if decision else None,
            "applied_at": decision["applied_at"] if decision else None,
        })
    for override in repo._conn.execute(
        """
            SELECT e.ref_id,e.ref_number,e.title AS original_title,e.doi AS original_doi,
                   o.title_present,o.title AS override_title,o.doi_present,o.doi AS override_doi,
                   d.target_sha256,a.task_id,a.answer_id,a.actor_type,a.submitted_at,x.reason,
                   q.producer_class,q.producer_identity,q.ingress_kind,q.authority_id,p.applied_at
            FROM manual_reference_identity_overrides o
            JOIN reference_entries e ON e.ref_id=o.ref_id
            JOIN task_answers a ON a.answer_id=o.answer_id
            JOIN tasks t ON t.task_id=a.task_id
            JOIN task_manual_parse_review_details d ON d.task_id=t.task_id
            JOIN task_manual_parse_review_answers x ON x.answer_id=a.answer_id
            JOIN manual_parse_review_applications p ON p.task_id=t.task_id AND p.answer_id=a.answer_id
            LEFT JOIN task_answer_provenance q ON q.answer_id=a.answer_id
            WHERE t.task_kind='manual_parse_review' AND t.status='applied'
              AND a.accepted_for_processing=1 AND a.generation=t.generation
              AND p.generation=t.generation
            ORDER BY e.ref_number,e.ref_id
            """
    ):
        rows.append({
            "subject_type": "reference_identity",
            "subject_id": override["ref_id"],
            "ref_number": override["ref_number"],
            "status": "identity_overridden",
            "action": "correct_identity",
            "source_count": None,
            "manual_review_required": False,
            "task_id": override["task_id"],
            "answer_id": override["answer_id"],
            "target_sha256": override["target_sha256"],
            "reason": override["reason"],
            "actor_type": override["actor_type"],
            "producer_class": override["producer_class"],
            "producer_identity": override["producer_identity"],
            "ingress_kind": override["ingress_kind"],
            "authority_id": override["authority_id"],
            "submitted_at": override["submitted_at"],
            "applied_at": override["applied_at"],
            "original_title": override["original_title"],
            "original_doi": override["original_doi"],
            "effective_title": override["override_title"] if override["title_present"] else override["original_title"],
            "effective_doi": override["override_doi"] if override["doi_present"] else override["original_doi"],
        })
    for decision in sorted(applied.values(), key=lambda item: item["task_id"]):
        if (
            decision["review_kind"] != "reference_identity_review"
            or decision["action"] not in {"keep_ambiguous", "skip_review"}
        ):
            continue
        ref = repo._conn.execute(
            "SELECT ref_id,ref_number,title,doi FROM reference_entries WHERE ref_id=?",
            (decision["ref_id"],),
        ).fetchone()
        if ref is None:
            raise RuntimeError("manual Parse identity target is unavailable")
        status = (
            "skipped" if decision["action"] == "skip_review"
            else "identity_ambiguous"
        )
        rows.append({
            "subject_type": "reference_identity",
            "subject_id": ref["ref_id"], "ref_number": ref["ref_number"],
            "status": status, "action": decision["action"],
            "source_count": None, "manual_review_required": False,
            "task_id": decision["task_id"], "answer_id": decision["answer_id"],
            "target_sha256": decision["target_sha256"], "reason": decision["reason"],
            "actor_type": decision["actor_type"],
            "producer_class": decision["producer_class"],
            "producer_identity": decision["producer_identity"],
            "ingress_kind": decision["ingress_kind"],
            "authority_id": decision["authority_id"],
            "submitted_at": decision["submitted_at"], "applied_at": decision["applied_at"],
            "original_title": ref["title"], "original_doi": ref["doi"],
            "effective_title": ref["title"], "effective_doi": ref["doi"],
        })
    for override in repo._conn.execute("""
            SELECT o.*, d.target_sha256,x.reason,a.actor_type,a.submitted_at,
                   q.producer_class,q.producer_identity,q.ingress_kind,q.authority_id
            FROM manual_citation_attribution_overrides o
            JOIN tasks t ON t.task_id=o.task_id
            JOIN task_manual_parse_review_details d ON d.task_id=t.task_id
            JOIN task_answers a ON a.answer_id=o.answer_id
            JOIN task_manual_parse_review_answers x ON x.answer_id=a.answer_id
            LEFT JOIN task_answer_provenance q ON q.answer_id=a.answer_id
            ORDER BY o.task_id
        """):
        forward_claim = repo._conn.execute("SELECT claim_id FROM unresolved_citations WHERE occurrence_id=?", (override["occurrence_id"],)).fetchone() if override["occurrence_id"] else None
        rows.append({"subject_type": "citation_attribution", "subject_id": override["occurrence_id"] or override["ref_id"], "claim_id": forward_claim["claim_id"] if forward_claim else override["claim_id"], "ref_id": override["ref_id"], "status": "attribution_overridden", "action": "select_reference" if override["direction"] == "citation_to_reference" else "select_claim", "task_id": override["task_id"], "answer_id": override["answer_id"], "target_sha256": override["target_sha256"], "reason": override["reason"], "actor_type": override["actor_type"], "producer_class": override["producer_class"], "producer_identity": override["producer_identity"], "ingress_kind": override["ingress_kind"], "authority_id": override["authority_id"], "submitted_at": override["submitted_at"], "applied_at": override["applied_at"], "direction": override["direction"], "candidate_origin": override["candidate_origin"], "candidate_score": override["candidate_score"]})
    for decision in applied.values():
        if (
            decision["review_kind"] not in {"citation_reference_review", "reference_claim_review"}
            or decision["action"] not in {"keep_unresolved", "skip_review"}
        ):
            continue
        task = repo._conn.execute("SELECT claim_id,ref_id,scope FROM tasks WHERE task_id=?", (decision["task_id"],)).fetchone()
        if task is None:
            raise RuntimeError("manual Parse attribution target is unavailable")
        skipped = decision["action"] == "skip_review"
        rows.append({"subject_type": "citation_attribution", "subject_id": task["scope"] or task["ref_id"], "claim_id": task["claim_id"], "ref_id": task["ref_id"], "status": "skipped" if skipped else "kept_unresolved", "action": decision["action"], "task_id": decision["task_id"], "answer_id": decision["answer_id"], "target_sha256": decision["target_sha256"], "reason": decision["reason"], "actor_type": decision["actor_type"], "producer_class": decision["producer_class"], "producer_identity": decision["producer_identity"], "ingress_kind": decision["ingress_kind"], "authority_id": decision["authority_id"], "submitted_at": decision["submitted_at"], "applied_at": decision["applied_at"]})
    return rows


def _replace_footnote_provenance(repo, notes, sources, claim_footnotes, parents=None) -> None:
    parents = [] if parents is None else parents
    if not all(type(rows) is list for rows in (notes, sources, claim_footnotes, parents)):
        raise ValueError("footnote provenance collections must be lists")
    note_ids = set()
    for note in notes:
        if type(note) is not dict or set(note) != {
            "note_id", "manuscript_id", "note_number", "raw_note",
            "extraction_status",
        }:
            raise ValueError("footnote note has invalid shape")
        note_id = _validate_identifier("note_id", str(note["note_id"]))
        if note_id in note_ids or type(note["note_number"]) is not int or note["note_number"] <= 0:
            raise ValueError("footnote note is invalid")
        if note["extraction_status"] not in {"no_sources", "sources_extracted", "ambiguous"}:
            raise ValueError("footnote extraction status is invalid")
        raw_note = note["raw_note"]
        if not isinstance(raw_note, str) or not raw_note or "\0" in raw_note:
            raise ValueError("footnote raw note is invalid")
        manuscript_id = note["manuscript_id"]
        if (
            not isinstance(manuscript_id, str)
            or not manuscript_id
            or "\0" in manuscript_id
        ):
            raise ValueError("footnote manuscript id is invalid")
        note_ids.add(note_id)
        repo._conn.execute(
            "INSERT INTO footnote_notes VALUES(?,?,?,?,?)",
            (note_id, manuscript_id, note["note_number"], raw_note,
             note["extraction_status"]),
        )
    ref_raw = {
        row["ref_id"]: row["raw_entry"]
        for row in repo._conn.execute(
            "SELECT ref_id,raw_entry FROM reference_entries"
        )
    }
    by_note = {n["note_id"]: n for n in notes}
    orders = {}
    source_pairs = set()
    for source in sources:
        if type(source) is not dict or set(source) != {
            "note_id", "ref_id", "source_order", "raw_start", "raw_end",
        }:
            raise ValueError("footnote source has invalid shape")
        nid, rid = source["note_id"], source["ref_id"]
        if (
            nid not in note_ids
            or rid not in ref_raw
            or type(source["source_order"]) is not int
            or type(source["raw_start"]) is not int
            or type(source["raw_end"]) is not int
        ):
            raise ValueError("footnote source has invalid identifiers")
        if source["source_order"] < 0 or source["raw_start"] < 0 or source["raw_end"] <= source["raw_start"]:
            raise ValueError("footnote source span is invalid")
        note = by_note[nid]
        if ref_raw[rid] != note["raw_note"][source["raw_start"]:source["raw_end"]]:
            raise ValueError("footnote source span does not match reference raw_entry")
        if (nid, rid) in source_pairs:
            raise ValueError("footnote source is duplicated")
        source_pairs.add((nid, rid))
        orders.setdefault(nid, []).append(source["source_order"])
        repo._conn.execute(
            "INSERT INTO footnote_note_sources VALUES(?,?,?,?,?)",
            (nid, rid, source["source_order"], source["raw_start"], source["raw_end"]),
        )
    for nid, note in by_note.items():
        actual = sorted(orders.get(nid, []))
        if (
            actual != list(range(len(actual)))
            or (note["extraction_status"] == "sources_extracted") != bool(actual)
        ):
            raise ValueError("footnote status/cardinality is inconsistent")
    for row in claim_footnotes:
        if type(row) is not dict or set(row) != {"claim_id", "note_id"}:
            raise ValueError("claim footnote has invalid shape")
        cid, nid = row["claim_id"], row["note_id"]
        if nid not in note_ids:
            raise ValueError("claim footnote has dangling note")
        if repo._conn.execute("SELECT 1 FROM claims WHERE claim_id=?", (cid,)).fetchone() is None:
            raise ValueError("claim footnote has dangling claim")
        if repo._conn.execute(
            "SELECT 1 FROM claim_marker_members WHERE claim_id=? AND marker_number=?",
            (cid, by_note[nid]["note_number"]),
        ).fetchone() is None:
            raise ValueError("claim footnote must have matching marker")
        repo._conn.execute("INSERT INTO claim_footnotes VALUES(?,?)", (cid, nid))
    for row in parents:
        if type(row) is not dict or set(row) != {"note_id", "ref_id"} or row["note_id"] not in note_ids or row["ref_id"] not in ref_raw:
            raise ValueError("footnote parent has invalid shape")
        repo._conn.execute("INSERT INTO footnote_note_parents VALUES(?,?)", (row["note_id"], row["ref_id"]))


def _footnote_notes(repo):
    return [dict(row) for row in repo._conn.execute(
        "SELECT note_id,manuscript_id,note_number,raw_note,extraction_status "
        "FROM footnote_notes ORDER BY manuscript_id,note_number"
    )]


def _footnote_note_sources(repo):
    return [
        dict(row)
        for row in repo._conn.execute(
            "SELECT note_id,ref_id,source_order,raw_start,raw_end "
            "FROM footnote_note_sources ORDER BY note_id,source_order"
        )
    ]


def _manual_footnote_source_overrides(repo) -> dict[str, JsonDict]:
    return {
        row["note_id"]: dict(row)
        for row in repo._conn.execute(
            "SELECT note_id,action,original_raw_note_sha256,answer_id,applied_at "
            "FROM manual_footnote_source_overrides ORDER BY note_id"
        )
    }


def _manual_footnote_override_sources(repo) -> list[JsonDict]:
    return [
        dict(row)
        for row in repo._conn.execute(
            """
                SELECT s.note_id,s.source_ref_id AS ref_id,o.ref_number,s.source_order,
                       s.source_text,s.raw_start,s.raw_end
                FROM manual_footnote_source_override_sources s
                JOIN operational_references o ON o.ref_id=s.source_ref_id
                JOIN footnote_notes n ON n.note_id=s.note_id
                ORDER BY n.manuscript_id,n.note_number,n.note_id,s.source_order
                """
        )
    ]


def _claim_footnotes(repo):
    return [
        dict(row)
        for row in repo._conn.execute(
            "SELECT claim_id,note_id FROM claim_footnotes ORDER BY claim_id,note_id"
        )
    ]


def get_manuscript_text(repo) -> str | None:
    row = repo._conn.execute(
        "SELECT content,sha256,char_count FROM manuscript_text WHERE singleton=1"
    ).fetchone()
    if row is None:
        return None
    content = row["content"]
    if (
        not isinstance(content, str)
        or len(content) != row["char_count"]
        or hashlib.sha256(content.encode("utf-8")).hexdigest() != row["sha256"]
    ):
        raise RuntimeError("persisted manuscript text is internally inconsistent")
    return content
