#!/usr/bin/env python3
# core/infra/db/resolve/evidence_profile_reader.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed resolve evidence-profile reader."""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from ..value_contracts import _require_dense_ordinals
from .evidence_profile import (
    _METADATA_COORDINATE_COMPARISONS_KEY,
    _validate_bibliographic_adjudication,
    _validate_issue_attestations,
    _validate_journal_authority,
    _validate_metadata_match,
    _validate_resolve_evidence_profile,
)


def _read_resolve_evidence_profile(conn: sqlite3.Connection, ref_id: str) -> dict[str, Any] | None:
    state = conn.execute(
        "SELECT is_null FROM resolve_evidence_profile_states WHERE ref_id=?", (ref_id,)
    ).fetchone()
    if state is None:
        raise RuntimeError("typed resolve evidence profile state is missing")
    row = conn.execute(
        "SELECT * FROM resolve_evidence_profiles WHERE ref_id=?", (ref_id,)
    ).fetchone()
    if bool(state["is_null"]):
        if row is not None:
            raise RuntimeError("null typed resolve evidence profile has payload")
        return None
    if row is None:
        raise RuntimeError("typed resolve evidence profile payload is missing")

    def read_fields(source: Any, keys: tuple[str, ...]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        boolean_keys = {
            "author_match", "year_match", "author_conflict", "metadata_conflict",
            "venue_conflict", "year_conflict", "ordinal_conflict",
            "year_mismatch_plausible",
        }
        for key in keys:
            present = bool(source[f"{key}_present"])
            raw = source[key]
            if not present:
                if raw is not None:
                    raise RuntimeError(f"typed resolve evidence {key} presence is inconsistent")
                continue
            if key == "year_match" and raw is None:
                result[key] = None  # uncompared year; never coerce to a mismatch
                continue
            result[key] = bool(raw) if key in boolean_keys else raw
        return result

    def ordered_rows(
        sql: str,
        parameters: tuple[Any, ...],
        *,
        order_key: str,
        value_key: str,
        expected: int,
        label: str,
    ) -> list[Any]:
        rows = list(conn.execute(sql, parameters))
        _require_dense_ordinals(rows, order_key, label)
        if len(rows) != expected:
            raise RuntimeError(f"{label} count does not match its parent")
        return [item[value_key] for item in rows]

    out: dict[str, Any] = {
        "has_identifier": bool(row["has_identifier"]),
        "resolution_basis": row["resolution_basis"],
    }
    for key in (
        "has_searchable_title", "has_author", "has_year", "has_venue",
        "source_kind", "source_type_confidence", "indexability",
        "minimum_checks_completed", "existence_confidence", "title_overlap",
    ):
        values = read_fields(row, (key,))
        if key in values:
            out[key] = (
                bool(values[key])
                if key.startswith("has_") or key == "minimum_checks_completed"
                else values[key]
            )

    authority = conn.execute(
        "SELECT * FROM resolve_evidence_journal_authorities WHERE ref_id=?",
        (ref_id,),
    ).fetchone()
    if bool(row["journal_authority_present"]):
        if authority is None:
            raise RuntimeError("typed resolve journal authority is missing")
        out["journal_authority"] = {
            "status": authority["status"],
            "registry": authority["registry"],
            "registry_version": authority["registry_version"],
            "record_id": authority["record_id"],
            "cited_venue": authority["cited_venue"],
            "canonical_title": authority["canonical_title"],
            "matched_alias": authority["matched_alias"],
            "match_basis": authority["match_basis"],
            "snapshot_sha256": authority["snapshot_sha256"],
        }
        try:
            _validate_journal_authority(out["journal_authority"], "journal_authority")
        except ValueError as exc:
            raise RuntimeError("typed resolve journal authority is inconsistent") from exc
    elif authority is not None:
        raise RuntimeError("typed resolve journal authority is unexpected")

    alias = conn.execute(
        "SELECT * FROM resolve_evidence_journal_alias_assessments WHERE ref_id=?", (ref_id,),
    ).fetchone()
    alias_candidates = list(conn.execute(
        "SELECT * FROM resolve_evidence_journal_alias_candidates WHERE ref_id=? ORDER BY candidate_order", (ref_id,),
    ))
    _require_dense_ordinals(alias_candidates, "candidate_order", "typed journal alias candidates")
    if bool(row["journal_alias_assessment_present"]):
        if alias is None:
            raise RuntimeError("typed resolve journal alias assessment is missing")
        out["journal_alias_assessment"] = {
            "status": alias["status"], "registry": alias["registry"],
            "registry_version": alias["registry_version"], "cited_venue": alias["cited_venue"],
            "snapshot_sha256": alias["snapshot_sha256"], "candidates": [
                {key: item[key] for key in ("record_id", "canonical_title", "matched_alias", "distance")}
                for item in alias_candidates
            ],
        }
    elif alias is not None or alias_candidates:
        raise RuntimeError("typed resolve journal alias assessment is unexpected")

    suspicion = conn.execute(
        "SELECT * FROM resolve_evidence_bibliographic_suspicions WHERE ref_id=?", (ref_id,),
    ).fetchone()
    suspicion_providers = list(conn.execute(
        "SELECT * FROM resolve_evidence_bibliographic_suspicion_providers WHERE ref_id=? ORDER BY provider_order", (ref_id,),
    ))
    _require_dense_ordinals(suspicion_providers, "provider_order", "typed bibliographic suspicion providers")
    if bool(row["bibliographic_suspicion_present"]):
        if suspicion is None:
            raise RuntimeError("typed bibliographic suspicion is missing")
        out["bibliographic_suspicion"] = {
            "suspicion_level": suspicion["suspicion_level"], "conclusion": suspicion["conclusion"],
            "providers": [item["provider"] for item in suspicion_providers],
        }
    elif suspicion is not None or suspicion_providers:
        raise RuntimeError("typed bibliographic suspicion is unexpected")

    coverage = conn.execute(
        "SELECT * FROM resolve_evidence_resolver_coverages WHERE ref_id=?", (ref_id,)
    ).fetchone()
    coverage_issns = list(conn.execute("SELECT issn_order,issn FROM resolve_evidence_resolver_coverage_issns WHERE ref_id=? ORDER BY issn_order", (ref_id,)))
    coverage_lookups = list(conn.execute("SELECT * FROM resolve_evidence_resolver_coverage_article_lookups WHERE ref_id=? ORDER BY lookup_order", (ref_id,)))
    coverage_payloads = list(conn.execute("SELECT * FROM resolve_evidence_resolver_coverage_payloads WHERE ref_id=? ORDER BY payload_sha256", (ref_id,)))
    _require_dense_ordinals(coverage_issns, "issn_order", "typed resolver coverage ISSNs")
    _require_dense_ordinals(coverage_lookups, "lookup_order", "typed resolver coverage article lookups")
    if coverage is not None:
        payloads = []
        for payload in coverage_payloads:
            body = bytes(payload["payload_body"])
            if hashlib.sha256(body).hexdigest() != payload["payload_sha256"]:
                raise RuntimeError("typed resolver coverage payload hash is inconsistent")
            payloads.append({"sha256": payload["payload_sha256"], "media_type": payload["media_type"], "body": body.decode()})
        out["resolver_coverage"] = {
            "authority": {
                "record_id": coverage["authority_record_id"],
                "snapshot_sha256": coverage["authority_snapshot_sha256"],
                "canonical_title": coverage["canonical_title"],
                "issns": [item["issn"] for item in coverage_issns], "authority_hash": coverage["authority_hash"],
            },
            "payloads": payloads,
            "article_lookups": [{key: item[key] for key in ("resolver", "query_contract", "scope", "completion", "match_status", "source_url", "http_status", "response_sha256", "reason")} for item in coverage_lookups],
        }
    elif coverage_issns or coverage_lookups or coverage_payloads:
        raise RuntimeError("typed resolver coverage records are unexpected")

    attestations = list(conn.execute("SELECT * FROM resolve_evidence_issue_attestations WHERE ref_id=? ORDER BY attestation_order", (ref_id,)))
    _require_dense_ordinals(
        attestations, "attestation_order", "typed issue attestations",
    )
    if len(attestations) != int(row["issue_attestations_count"]):
        raise RuntimeError("typed issue attestation count does not match profile")
    if bool(row["issue_attestations_present"]):
        out["issue_attestations"] = []
        for parent in attestations:
            order = parent["attestation_order"]
            members = list(conn.execute("SELECT * FROM resolve_evidence_issue_attestation_members WHERE ref_id=? AND attestation_order=? ORDER BY member_order", (ref_id, order)))
            sources = list(conn.execute("SELECT * FROM resolve_evidence_issue_attestation_sources WHERE ref_id=? AND attestation_order=? ORDER BY source_order", (ref_id, order)))
            observations = list(conn.execute("SELECT * FROM resolve_evidence_issue_attestation_observations WHERE ref_id=? AND attestation_order=? ORDER BY observation_order", (ref_id, order)))
            _require_dense_ordinals(members, "member_order", "typed issue attestation members")
            _require_dense_ordinals(sources, "source_order", "typed issue attestation sources")
            _require_dense_ordinals(observations, "observation_order", "typed issue attestation observations")
            if len(members) != int(parent["members_count"]):
                raise RuntimeError("typed issue attestation member count does not match parent")
            if len(sources) != int(parent["sources_count"]):
                raise RuntimeError("typed issue attestation source count does not match parent")
            if len(observations) != int(parent["observations_count"]):
                raise RuntimeError("typed issue attestation observation count does not match parent")
            out["issue_attestations"].append({
                **{key: parent[key] for key in ("rule_version", "provider", "status", "reason", "scope", "target_status", "target_member_order", "cited_container", "cited_volume", "cited_issue", "journal_title", "completeness_basis")},
                "members": [{key: member[key] for key in ("record_id", "title", "first_author", "year", "journal", "volume", "issue", "locator", "pmid", "pmcid", "doi", "url")} for member in members],
                "sources": [{key: source[key] for key in ("role", "url", "response_sha256")} for source in sources],
                "observations": [{"key": observation["observation_key"], "value_type": observation["value_type"], "text_value": observation["text_value"], "integer_value": observation["integer_value"]} for observation in observations],
            })
        _validate_issue_attestations(out["issue_attestations"])
    elif attestations:
        raise RuntimeError("typed issue attestations are unexpected")

    adjudication = conn.execute(
        "SELECT * FROM resolve_evidence_bibliographic_adjudications WHERE ref_id=?",
        (ref_id,),
    ).fetchone()
    refutation_rows = list(conn.execute(
        "SELECT * FROM resolve_evidence_bibliographic_refutations "
        "WHERE ref_id=? ORDER BY refutation_order",
        (ref_id,),
    ))
    _require_dense_ordinals(
        refutation_rows, "refutation_order", "typed bibliographic refutations",
    )
    if bool(row["bibliographic_adjudication_present"]):
        if adjudication is None:
            raise RuntimeError("typed bibliographic adjudication is missing")
        if len(refutation_rows) != int(adjudication["refutations_count"]):
            raise RuntimeError("typed bibliographic refutation count does not match parent")
        out["bibliographic_adjudication"] = {
            "rule_version": adjudication["rule_version"],
            "outcome": adjudication["outcome"],
            "identity_status": adjudication["identity_status"],
            "check_status": adjudication["check_status"],
            "correction_status": adjudication["correction_status"],
            "refutations": [
                {
                    "kind": item["kind"], "field": item["field"],
                    "cited_value": item["cited_value"],
                    "observed_value": item["observed_value"],
                    "source": item["source"], "basis": item["basis"],
                }
                for item in refutation_rows
            ],
        }
        try:
            _validate_bibliographic_adjudication(out["bibliographic_adjudication"])
        except ValueError as exc:
            raise RuntimeError("typed bibliographic adjudication is inconsistent") from exc
    elif adjudication is not None or refutation_rows:
        raise RuntimeError("typed bibliographic adjudication is unexpected")

    checks = ordered_rows(
        "SELECT check_order,check_name FROM resolve_evidence_checks WHERE ref_id=? ORDER BY check_order",
        (ref_id,), order_key="check_order", value_key="check_name",
        expected=int(row["checks_count"]), label="typed resolve evidence checks",
    )
    source_evidence = ordered_rows(
        "SELECT evidence_order,evidence FROM resolve_evidence_source_type_evidence WHERE ref_id=? ORDER BY evidence_order",
        (ref_id,), order_key="evidence_order", value_key="evidence",
        expected=int(row["source_type_evidence_count"]),
        label="typed resolve source-type evidence",
    )
    if row["profile_kind"] == "normal":
        out["checks_completed"] = checks
        out["source_type_evidence"] = source_evidence
    elif checks or source_evidence:
        raise RuntimeError("resolver-exception profile has normal-profile children")

    meta_scalar_keys = (
        "score", "title_overlap", "author_match", "cited_first_author",
        "matched_first_author", "year_match", "matched_year", "venue_overlap",
        "matched_venue",
    )
    meta_rows = list(
        conn.execute(
            "SELECT * FROM resolve_evidence_metadata_matches WHERE ref_id=? ORDER BY role",
            (ref_id,),
        )
    )
    conflict_rows = {
        item["role"]: item
        for item in conn.execute(
            "SELECT * FROM resolve_evidence_metadata_conflicts WHERE ref_id=? ORDER BY role",
            (ref_id,),
        )
    }
    if set(conflict_rows) != {item["role"] for item in meta_rows}:
        raise RuntimeError("typed resolve metadata child state is incomplete")
    metas: dict[str, dict[str, Any]] = {}
    for meta_row in meta_rows:
        role = meta_row["role"]
        target = read_fields(meta_row, meta_scalar_keys)
        comparisons = list(conn.execute(
            """
            SELECT comparison_order,coordinate_kind,cited_value,matched_value,status
            FROM resolve_evidence_metadata_coordinate_comparisons
            WHERE ref_id=? AND role=? ORDER BY comparison_order
            """,
            (ref_id, role),
        ))
        _require_dense_ordinals(
            comparisons, "comparison_order", "typed resolve metadata coordinate comparisons",
        )
        comparisons_present = bool(meta_row["coordinate_comparisons_present"])
        if len(comparisons) != meta_row["coordinate_comparisons_count"] or (
            comparisons_present != bool(comparisons)
        ):
            raise RuntimeError(
                "typed resolve metadata coordinate comparison count does not match its parent"
            )
        if comparisons_present:
            target[_METADATA_COORDINATE_COMPARISONS_KEY] = [
                {
                    "kind": comparison["coordinate_kind"],
                    "cited_value": comparison["cited_value"],
                    "matched_value": comparison["matched_value"],
                    "status": comparison["status"],
                }
                for comparison in comparisons
            ]
        conflict = conflict_rows[role]
        target.update(
            read_fields(
                conflict,
                (
                    "author_conflict", "metadata_conflict", "venue_conflict",
                    "year_conflict", "ordinal_conflict", "year_mismatch_plausible",
                ),
            )
        )
        for key, ordinal_kind, expected_key in (
            ("cited_ordinals", "cited", "cited_ordinals_count"),
            ("matched_ordinals", "matched", "matched_ordinals_count"),
        ):
            ordinals = ordered_rows(
                """
                SELECT ordinal_order,ordinal_value
                FROM resolve_evidence_metadata_ordinals
                WHERE ref_id=? AND role=? AND ordinal_kind=?
                ORDER BY ordinal_order
                """,
                (ref_id, role, ordinal_kind), order_key="ordinal_order",
                value_key="ordinal_value", expected=int(conflict[expected_key]),
                label="typed resolve metadata ordinals",
            )
            if ordinals:
                target[key] = ordinals
        hard_conflicts = ordered_rows(
            """
            SELECT conflict_order,conflict
            FROM resolve_evidence_metadata_hard_conflicts
            WHERE ref_id=? AND role=? ORDER BY conflict_order
            """,
            (ref_id, role), order_key="conflict_order", value_key="conflict",
            expected=int(conflict["hard_conflicts_count"]),
            label="typed resolve metadata hard conflicts",
        )
        if bool(conflict["hard_conflicts_present"]):
            target["hard_conflicts"] = hard_conflicts
        elif hard_conflicts:
            raise RuntimeError("typed resolve metadata hard-conflict presence is inconsistent")
        try:
            _validate_metadata_match(target, f"{role}.metadata_match")
        except ValueError as exc:
            raise RuntimeError("typed resolve metadata match is inconsistent") from exc
        metas[role] = target

    if row["profile_kind"] == "normal":
        if bool(row["metadata_match_is_null"]):
            if "top" in metas:
                raise RuntimeError("null typed resolve metadata match has payload")
            out["metadata_match"] = None
        else:
            if "top" not in metas:
                raise RuntimeError("typed resolve metadata match is missing")
            out["metadata_match"] = metas["top"]
    elif "top" in metas:
        raise RuntimeError("resolver-exception profile has top metadata")

    best = conn.execute(
        "SELECT * FROM resolve_evidence_best_candidates WHERE ref_id=?", (ref_id,)
    ).fetchone()
    best_authors = list(
        conn.execute(
            """
            SELECT author_order,author FROM resolve_evidence_best_candidate_authors
            WHERE ref_id=? ORDER BY author_order
            """,
            (ref_id,),
        )
    )
    _require_dense_ordinals(best_authors, "author_order", "typed best-candidate authors")
    if row["profile_kind"] == "normal":
        if bool(row["best_candidate_is_null"]):
            if best is not None or best_authors or "best" in metas:
                raise RuntimeError("null typed best candidate has payload")
            out["best_candidate"] = None
        else:
            if best is None:
                raise RuntimeError("typed best candidate is missing")
            if len(best_authors) != int(best["authors_count"]):
                raise RuntimeError("typed best-candidate author count does not match parent")
            item = read_fields(best, ("source", "title", "title_overlap", "status", "reason"))
            if not bool(best["metadata_match_present"]):
                raise RuntimeError("typed best candidate metadata presence is missing")
            if bool(best["metadata_match_is_null"]):
                if "best" in metas:
                    raise RuntimeError("null typed best metadata has payload")
                item["metadata_match"] = None
            else:
                if "best" not in metas:
                    raise RuntimeError("typed best metadata is missing")
                item["metadata_match"] = metas["best"]
            if bool(best["authors_present"]):
                if bool(best["authors_is_null"]):
                    if best_authors:
                        raise RuntimeError("null typed best authors have children")
                    item["authors"] = None
                else:
                    item["authors"] = [author["author"] for author in best_authors]
            elif best_authors or int(best["authors_count"]):
                raise RuntimeError("absent typed best authors have children")
            out["best_candidate"] = item
    elif best is not None or best_authors or "best" in metas:
        raise RuntimeError("resolver-exception profile has best-candidate payload")

    fallback = conn.execute(
        "SELECT * FROM resolve_evidence_identifier_fallbacks WHERE ref_id=?", (ref_id,)
    ).fetchone()
    if row["profile_kind"] == "normal":
        if bool(row["identifier_fallback_is_null"]):
            if fallback is not None or "fallback" in metas:
                raise RuntimeError("null typed identifier fallback has payload")
            out["identifier_fallback"] = None
        else:
            if fallback is None:
                raise RuntimeError("typed identifier fallback is missing")
            item = read_fields(
                fallback,
                (
                    "status", "via", "reason", "matched_title", "abstract",
                    "retracted", "oa_status", "work_type", "resolution_basis",
                    "existence_confidence", "oa_declared_status",
                    "book_availability", "availability_note", "existence_corroboration",
                ),
            )
            if "retracted" in item:
                item["retracted"] = bool(item["retracted"])
            if bool(fallback["fulltext_exists_present"]):
                state_value = fallback["fulltext_exists"]
                if state_value not in {"true", "false", "unknown", None}:
                    raise RuntimeError("typed fallback fulltext state is invalid")
                item["fulltext_exists"] = {
                    "true": True, "false": False, "unknown": "unknown", None: None,
                }[state_value]
            elif fallback["fulltext_exists"] is not None:
                raise RuntimeError("typed fallback fulltext presence is inconsistent")
            if bool(fallback["metadata_match_present"]):
                if "fallback" not in metas:
                    raise RuntimeError("typed fallback metadata is missing")
                item["metadata_match"] = metas["fallback"]
            elif "fallback" in metas:
                raise RuntimeError("absent typed fallback metadata has payload")

            for key, table, order_key, value_key, count_key in (
                (
                    "matched_authors", "resolve_evidence_identifier_fallback_authors",
                    "author_order", "author", "matched_authors_count",
                ),
                (
                    "oa_license_urls", "resolve_evidence_identifier_fallback_licenses",
                    "license_order", "license_url", "oa_license_urls_count",
                ),
            ):
                values = ordered_rows(
                    f"SELECT {order_key},{value_key} FROM {table} WHERE ref_id=? ORDER BY {order_key}",
                    (ref_id,), order_key=order_key, value_key=value_key,
                    expected=int(fallback[count_key]), label=f"typed fallback {key}",
                )
                kind = fallback[f"{key}_kind"]
                if kind == "null":
                    if values:
                        raise RuntimeError(f"null typed fallback {key} has children")
                    item[key] = None
                elif kind == "list":
                    item[key] = values
                elif kind != "absent" or values:
                    raise RuntimeError(f"typed fallback {key} presence is inconsistent")

            link_rows = list(
                conn.execute(
                    """
                    SELECT * FROM resolve_evidence_identifier_fallback_links
                    WHERE ref_id=? ORDER BY link_order
                    """,
                    (ref_id,),
                )
            )
            _require_dense_ordinals(link_rows, "link_order", "typed fallback links")
            if len(link_rows) != int(fallback["fulltext_links_count"]):
                raise RuntimeError("typed fallback link count does not match parent")
            link_kind = fallback["fulltext_links_kind"]
            if link_kind == "null":
                if link_rows:
                    raise RuntimeError("null typed fallback links have children")
                item["fulltext_links"] = None
            elif link_kind == "list":
                links: list[dict[str, Any]] = []
                for link in link_rows:
                    link_item = {"url": link["url"]}
                    link_item.update(read_fields(link, ("content_type", "intended_application")))
                    links.append(link_item)
                item["fulltext_links"] = links
            elif link_kind != "absent" or link_rows:
                raise RuntimeError("typed fallback links presence is inconsistent")
            out["identifier_fallback"] = item
    elif fallback is not None or "fallback" in metas:
        raise RuntimeError("resolver-exception profile has identifier fallback payload")

    risk = conn.execute(
        "SELECT * FROM resolve_evidence_risks WHERE ref_id=?", (ref_id,)
    ).fetchone()
    if row["profile_kind"] == "normal":
        if risk is None:
            raise RuntimeError("typed synthetic-reference risk is missing")
        signals = ordered_rows(
            "SELECT signal_order,signal FROM resolve_evidence_risk_signals WHERE ref_id=? ORDER BY signal_order",
            (ref_id,), order_key="signal_order", value_key="signal",
            expected=int(risk["signals_count"]), label="typed synthetic-risk signals",
        )
        risk_item = read_fields(risk, ("score", "band", "reason"))
        risk_item["signals"] = signals
        out["synthetic_reference_risk"] = risk_item
    elif risk is not None:
        raise RuntimeError("resolver-exception profile has synthetic-risk payload")

    availability = conn.execute(
        "SELECT * FROM resolve_evidence_fulltext_availability WHERE ref_id=?", (ref_id,)
    ).fetchone()
    if bool(row["fulltext_availability_present"]):
        if availability is None:
            raise RuntimeError("typed fulltext availability is missing")
        out["fulltext_availability"] = read_fields(
            availability, ("status", "scope", "observed_by", "reason")
        )
    elif availability is not None:
        raise RuntimeError("absent typed fulltext availability has payload")

    exception_rows = {
        item["role"]: item
        for item in conn.execute(
            "SELECT * FROM resolve_evidence_exceptions WHERE ref_id=? ORDER BY role", (ref_id,)
        )
    }
    if bool(row["exception_present"]):
        resolver_exception = exception_rows.get("resolver")
        if resolver_exception is None:
            raise RuntimeError("typed resolver exception is missing")
        out["exception"] = read_fields(
            resolver_exception, ("type", "message", "traceback")
        )
    elif "resolver" in exception_rows:
        raise RuntimeError("absent typed resolver exception has payload")
    if bool(row["repair_exception_present"]):
        repair_exception = exception_rows.get("repair")
        if repair_exception is None:
            raise RuntimeError("typed repair exception is missing")
        out["repair_exception"] = {
            **read_fields(repair_exception, ("trigger",)),
            "exception": read_fields(repair_exception, ("type", "message", "traceback")),
        }
    elif "repair" in exception_rows:
        raise RuntimeError("absent typed repair exception has payload")

    failed = conn.execute(
        "SELECT * FROM resolve_evidence_repair_failed WHERE ref_id=?", (ref_id,)
    ).fetchone()
    if bool(row["repair_failed_present"]):
        if failed is None:
            raise RuntimeError("typed repair-failed payload is missing")
        out["repair_failed"] = read_fields(
            failed, ("trigger", "fetch_status", "fetch_method", "fetch_reason")
        )
    elif failed is not None:
        raise RuntimeError("absent typed repair-failed state has payload")

    repair = conn.execute(
        "SELECT * FROM resolve_evidence_fetch_repairs WHERE ref_id=?", (ref_id,)
    ).fetchone()
    disposition = conn.execute(
        "SELECT * FROM resolve_evidence_abstract_dispositions WHERE ref_id=?", (ref_id,)
    ).fetchone()
    if bool(row["fetch_repair_present"]):
        if repair is None:
            raise RuntimeError("typed fetch-repair payload is missing")
        repair_item = read_fields(
            repair,
            (
                "trigger", "original_status", "original_via", "stored_via",
                "stored_source_ref", "content_version", "corroborate_signal",
                "corroborate_score",
            ),
        )
        if not bool(repair["abstract_disposition_present"]) or disposition is None:
            raise RuntimeError("typed abstract disposition is missing")
        disposition_item: dict[str, Any] = {"action": disposition["action"]}
        if disposition["action"] == "absent" and any(
            disposition[key] is not None
            for key in (
                "reason", "corroborate_signal", "corroborate_score", "source_ref", "origin"
            )
        ):
            raise RuntimeError("typed absent abstract disposition has detail fields")
        if disposition["action"] == "kept" and disposition["reason"] is not None:
            raise RuntimeError("typed kept abstract disposition has a suppression reason")
        if disposition["action"] in {"kept", "suppressed"}:
            disposition_item.update(
                {
                    "corroborate_signal": disposition["corroborate_signal"],
                    "corroborate_score": disposition["corroborate_score"],
                    "source_ref": disposition["source_ref"],
                    "origin": disposition["origin"],
                }
            )
        if disposition["action"] == "suppressed":
            disposition_item["reason"] = disposition["reason"]
        repair_item["abstract_disposition"] = disposition_item
        out["fetch_repair"] = repair_item
    elif repair is not None or disposition is not None:
        raise RuntimeError("absent typed fetch-repair state has payload")

    try:
        validated = _validate_resolve_evidence_profile(out)
    except ValueError as exc:
        raise RuntimeError("typed resolve evidence profile is internally inconsistent") from exc
    if validated is None:
        raise RuntimeError("typed resolve evidence profile unexpectedly decoded as null")
    return validated

