#!/usr/bin/env python3
# core/infra/db/resolve/evidence_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""SQL write path for persisted resolve evidence profiles."""

from __future__ import annotations

import sqlite3
from typing import Any

from .evidence_profile import _METADATA_COORDINATE_COMPARISONS_KEY, _validate_resolve_evidence_profile


def _replace_resolve_evidence_profile(conn: sqlite3.Connection, ref_id: str, profile: dict[str, Any] | None) -> None:
    profile = _validate_resolve_evidence_profile(profile)
    tables = (
        "resolve_evidence_bibliographic_suspicion_providers", "resolve_evidence_bibliographic_suspicions",
        "resolve_evidence_journal_alias_candidates", "resolve_evidence_journal_alias_assessments",
        "resolve_evidence_resolver_coverage_article_lookups", "resolve_evidence_resolver_coverage_payloads", "resolve_evidence_resolver_coverage_issns", "resolve_evidence_resolver_coverages",
        "resolve_evidence_abstract_dispositions", "resolve_evidence_fetch_repairs",
        "resolve_evidence_repair_failed", "resolve_evidence_exceptions",
        "resolve_evidence_fulltext_availability", "resolve_evidence_risks",
        "resolve_evidence_issue_attestation_observations",
        "resolve_evidence_issue_attestation_sources",
        "resolve_evidence_issue_attestation_members",
        "resolve_evidence_issue_attestations",
        "resolve_evidence_bibliographic_refutations",
        "resolve_evidence_bibliographic_adjudications",
        "resolve_evidence_journal_authorities",
        "resolve_evidence_identifier_fallback_links",
        "resolve_evidence_identifier_fallback_licenses",
        "resolve_evidence_identifier_fallback_authors",
        "resolve_evidence_identifier_fallbacks", "resolve_evidence_best_candidates",
        "resolve_evidence_metadata_ordinals",
        "resolve_evidence_metadata_hard_conflicts",
        "resolve_evidence_metadata_coordinate_comparisons",
        "resolve_evidence_metadata_conflicts", "resolve_evidence_metadata_matches",
        "resolve_evidence_best_candidate_authors", "resolve_evidence_risk_signals",
        "resolve_evidence_source_type_evidence", "resolve_evidence_checks",
        "resolve_evidence_profiles", "resolve_evidence_profile_states",
    )
    for table in tables:
        conn.execute(f"DELETE FROM {table} WHERE ref_id=?", (ref_id,))
    conn.execute(
        "INSERT INTO resolve_evidence_profile_states(ref_id,is_null) VALUES(?,?)",
        (ref_id, int(profile is None)),
    )
    if profile is None:
        return

    def present_value(item: dict[str, Any], key: str) -> tuple[Any, int]:
        return item.get(key), int(key in item)

    kind = "resolver_exception" if profile["resolution_basis"] == "resolver_exception" else "normal"
    checks = list(profile.get("checks_completed", []))
    source_evidence = list(profile.get("source_type_evidence", []))
    conn.execute(
        """
        INSERT INTO resolve_evidence_profiles(
          ref_id,profile_kind,has_identifier,
          has_searchable_title,has_searchable_title_present,
          has_author,has_author_present,has_year,has_year_present,
          has_venue,has_venue_present,source_kind,source_kind_present,
          source_type_confidence,source_type_confidence_present,
          indexability,indexability_present,
          minimum_checks_completed,minimum_checks_completed_present,
          resolution_basis,existence_confidence,existence_confidence_present,
          title_overlap,title_overlap_present,checks_count,
          source_type_evidence_count,best_candidate_is_null,
          metadata_match_is_null,identifier_fallback_is_null,
          fulltext_availability_present,exception_present,
          repair_exception_present,repair_failed_present,fetch_repair_present,
          journal_authority_present,journal_alias_assessment_present,bibliographic_suspicion_present,issue_attestations_present,issue_attestations_count,
          bibliographic_adjudication_present
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            ref_id, kind, int(profile["has_identifier"]),
            *present_value(profile, "has_searchable_title"),
            *present_value(profile, "has_author"),
            *present_value(profile, "has_year"),
            *present_value(profile, "has_venue"),
            *present_value(profile, "source_kind"),
            *present_value(profile, "source_type_confidence"),
            *present_value(profile, "indexability"),
            *present_value(profile, "minimum_checks_completed"),
            profile["resolution_basis"],
            *present_value(profile, "existence_confidence"),
            *present_value(profile, "title_overlap"),
            len(checks), len(source_evidence),
            int(profile.get("best_candidate") is None),
            int(profile.get("metadata_match") is None),
            int(profile.get("identifier_fallback") is None),
            int("fulltext_availability" in profile), int("exception" in profile),
            int("repair_exception" in profile), int("repair_failed" in profile),
            int("fetch_repair" in profile),
            int("journal_authority" in profile),
            int("journal_alias_assessment" in profile),
            int("bibliographic_suspicion" in profile),
            int("issue_attestations" in profile),
            len(profile.get("issue_attestations") or []),
            int("bibliographic_adjudication" in profile),
        ),
    )
    authority = profile.get("journal_authority")
    if authority is not None:
        conn.execute(
            "INSERT INTO resolve_evidence_journal_authorities VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                ref_id, authority["status"], authority["registry"],
                authority["registry_version"], authority["record_id"],
                authority["cited_venue"], authority["canonical_title"],
                authority["matched_alias"], authority["match_basis"],
                authority["snapshot_sha256"],
            ),
        )
    alias_assessment = profile.get("journal_alias_assessment")
    if alias_assessment is not None:
        conn.execute("INSERT INTO resolve_evidence_journal_alias_assessments VALUES(?,?,?,?,?,?)", (
            ref_id, alias_assessment["status"], alias_assessment["registry"],
            alias_assessment["registry_version"], alias_assessment["cited_venue"],
            alias_assessment["snapshot_sha256"],
        ))
        for order, candidate in enumerate(alias_assessment["candidates"]):
            conn.execute("INSERT INTO resolve_evidence_journal_alias_candidates VALUES(?,?,?,?,?,?)", (
                ref_id, order, candidate["record_id"], candidate["canonical_title"],
                candidate["matched_alias"], candidate["distance"],
            ))
    bibliographic_suspicion = profile.get("bibliographic_suspicion")
    if bibliographic_suspicion is not None:
        conn.execute("INSERT INTO resolve_evidence_bibliographic_suspicions VALUES(?,?,?)", (
            ref_id, bibliographic_suspicion["suspicion_level"], bibliographic_suspicion["conclusion"],
        ))
        for order, provider in enumerate(bibliographic_suspicion["providers"]):
            conn.execute("INSERT INTO resolve_evidence_bibliographic_suspicion_providers VALUES(?,?,?)", (ref_id, order, provider))
    coverage = profile.get("resolver_coverage")
    if coverage is not None:
        item = coverage["authority"]
        conn.execute("INSERT INTO resolve_evidence_resolver_coverages VALUES(?,?,?,?,?,?,?)", (
            ref_id, item["record_id"], item["snapshot_sha256"], item["canonical_title"], item["authority_hash"],
            int(any(item["completion"] == "complete" for item in coverage["article_lookups"])), "no_compatible_article" if any(item["match_status"] == "no_compatible_article" for item in coverage["article_lookups"]) else "incomplete",
        ))
        for issn_order, issn in enumerate(item["issns"]):
            conn.execute("INSERT INTO resolve_evidence_resolver_coverage_issns VALUES(?,?,?)", (ref_id, issn_order, issn))
        for payload in coverage["payloads"]:
            conn.execute("INSERT INTO resolve_evidence_resolver_coverage_payloads VALUES(?,?,?,?)", (ref_id, payload["sha256"], payload["media_type"], payload["body"].encode()))
        for order, lookup in enumerate(coverage["article_lookups"]):
            conn.execute("INSERT INTO resolve_evidence_resolver_coverage_article_lookups VALUES(?,?,?,?,?,?,?,?,?,?,?)", (ref_id, order, lookup["resolver"], lookup["query_contract"], lookup["scope"], lookup["completion"], lookup["match_status"], lookup["source_url"], lookup["http_status"], lookup["response_sha256"], lookup["reason"]))
    for attestation_order, attestation in enumerate(profile.get("issue_attestations") or []):
        conn.execute("""INSERT INTO resolve_evidence_issue_attestations(
          ref_id,attestation_order,rule_version,provider,status,reason,scope,target_status,
          target_member_order,cited_container,cited_volume,cited_issue,journal_title,
          completeness_basis,members_count,sources_count,observations_count)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          (ref_id, attestation_order, attestation["rule_version"], attestation["provider"],
           attestation["status"], attestation["reason"], attestation["scope"],
           attestation["target_status"], attestation["target_member_order"],
           attestation["cited_container"], attestation["cited_volume"], attestation["cited_issue"],
           attestation["journal_title"], attestation["completeness_basis"],
           len(attestation["members"]), len(attestation["sources"]),
           len(attestation["observations"])))
        for member_order, member in enumerate(attestation["members"]):
            conn.execute("""INSERT INTO resolve_evidence_issue_attestation_members(
              ref_id,attestation_order,member_order,record_id,pmcid,pmid,doi,title,first_author,year,journal,volume,issue,locator,url)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (ref_id, attestation_order, member_order, member["record_id"], member["pmcid"], member["pmid"], member["doi"], member["title"], member["first_author"], member["year"], member["journal"], member["volume"], member["issue"], member["locator"], member["url"]))
        for source_order, source in enumerate(attestation["sources"]):
            conn.execute("INSERT INTO resolve_evidence_issue_attestation_sources VALUES(?,?,?,?,?,?)",
                         (ref_id, attestation_order, source_order, source["role"], source["url"], source["response_sha256"]))
        for observation_order, observation in enumerate(attestation["observations"]):
            conn.execute("INSERT INTO resolve_evidence_issue_attestation_observations VALUES(?,?,?,?,?,?,?)",
                         (ref_id, attestation_order, observation_order, observation["key"], observation["value_type"], observation["text_value"], observation["integer_value"]))
    adjudication = profile.get("bibliographic_adjudication")
    if adjudication is not None:
        refutations = adjudication["refutations"]
        conn.execute(
            "INSERT INTO resolve_evidence_bibliographic_adjudications "
            "VALUES(?,?,?,?,?,?,?)",
            (
                ref_id, adjudication["rule_version"], adjudication["outcome"],
                adjudication["identity_status"], adjudication["check_status"],
                adjudication["correction_status"], len(refutations),
            ),
        )
        for order, item in enumerate(refutations):
            conn.execute(
                "INSERT INTO resolve_evidence_bibliographic_refutations "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    ref_id, order, item["kind"], item["field"],
                    item["cited_value"], item["observed_value"], item["source"],
                    item["basis"],
                ),
            )
    for order, text in enumerate(checks):
        conn.execute(
            "INSERT INTO resolve_evidence_checks(ref_id,check_order,check_name) VALUES(?,?,?)",
            (ref_id, order, text),
        )
    for order, text in enumerate(source_evidence):
        conn.execute(
            "INSERT INTO resolve_evidence_source_type_evidence(ref_id,evidence_order,evidence) VALUES(?,?,?)",
            (ref_id, order, text),
        )

    meta_scalar_keys = (
        "score", "title_overlap", "author_match", "cited_first_author",
        "matched_first_author", "year_match", "matched_year", "venue_overlap",
        "matched_venue",
    )

    def write_metadata(role: str, item: dict[str, Any] | None) -> None:
        if item is None:
            return
        values = tuple(
            value
            for key in meta_scalar_keys
            for value in (item.get(key), int(key in item))
        )
        conn.execute(
            "INSERT INTO resolve_evidence_metadata_matches VALUES("
            + ",".join("?" for _ in range(22)) + ")",
            (
                ref_id, role, *values,
                int(_METADATA_COORDINATE_COMPARISONS_KEY in item),
                len(item.get(_METADATA_COORDINATE_COMPARISONS_KEY, [])),
            ),
        )
        for order, comparison in enumerate(item.get(_METADATA_COORDINATE_COMPARISONS_KEY, [])):
            conn.execute(
                "INSERT INTO resolve_evidence_metadata_coordinate_comparisons VALUES(?,?,?,?,?,?,?)",
                (
                    ref_id, role, order, comparison["kind"], comparison["cited_value"],
                    comparison["matched_value"], comparison["status"],
                ),
            )
        conflict_keys = (
            "author_conflict", "metadata_conflict", "venue_conflict", "year_conflict",
            "ordinal_conflict", "year_mismatch_plausible",
        )
        conflict_values = tuple(
            value
            for key in conflict_keys
            for value in (
                None if key not in item else int(item[key]),
                int(key in item),
            )
        )
        hard_conflicts = list(item.get("hard_conflicts", []))
        cited_ordinals = list(item.get("cited_ordinals", []))
        matched_ordinals = list(item.get("matched_ordinals", []))
        conn.execute(
            """
            INSERT INTO resolve_evidence_metadata_conflicts(
              ref_id,role,author_conflict,author_conflict_present,
              metadata_conflict,metadata_conflict_present,
              venue_conflict,venue_conflict_present,year_conflict,year_conflict_present,
              ordinal_conflict,ordinal_conflict_present,
              year_mismatch_plausible,year_mismatch_plausible_present,
              hard_conflicts_present,hard_conflicts_count,
              cited_ordinals_count,matched_ordinals_count
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                ref_id, role, *conflict_values, int("hard_conflicts" in item),
                len(hard_conflicts), len(cited_ordinals), len(matched_ordinals),
            ),
        )
        for key, ordinal_kind in (
            ("cited_ordinals", "cited"), ("matched_ordinals", "matched")
        ):
            for order, ordinal in enumerate(item.get(key, [])):
                conn.execute(
                    "INSERT INTO resolve_evidence_metadata_ordinals VALUES(?,?,?,?,?)",
                    (ref_id, role, ordinal_kind, order, ordinal),
                )
        for order, conflict in enumerate(hard_conflicts):
            conn.execute(
                "INSERT INTO resolve_evidence_metadata_hard_conflicts VALUES(?,?,?,?)",
                (ref_id, role, order, conflict),
            )

    best = profile.get("best_candidate")
    fallback = profile.get("identifier_fallback")
    write_metadata("top", profile.get("metadata_match"))
    write_metadata("best", best.get("metadata_match") if best else None)
    write_metadata("fallback", fallback.get("metadata_match") if fallback else None)

    if best is not None:
        authors = list(best.get("authors") or [])
        scalar_values = tuple(
            value
            for key in ("source", "title", "title_overlap", "status", "reason")
            for value in present_value(best, key)
        )
        conn.execute(
            """
            INSERT INTO resolve_evidence_best_candidates(
              ref_id,source,source_present,title,title_present,
              title_overlap,title_overlap_present,status,status_present,
              reason,reason_present,metadata_match_present,metadata_match_is_null,
              authors_present,authors_is_null,authors_count
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                ref_id, *scalar_values, int("metadata_match" in best),
                int(best.get("metadata_match") is None), int("authors" in best),
                int("authors" in best and best["authors"] is None), len(authors),
            ),
        )
        for order, author in enumerate(authors):
            conn.execute(
                "INSERT INTO resolve_evidence_best_candidate_authors VALUES(?,?,?)",
                (ref_id, order, author),
            )

    if fallback is not None:
        scalar_keys = (
            "status", "via", "reason", "matched_title", "abstract", "retracted",
            "oa_status", "work_type", "resolution_basis", "existence_confidence",
            "oa_declared_status", "book_availability", "availability_note",
            "existence_corroboration",
        )
        scalar_values: list[Any] = []
        for key in scalar_keys:
            raw = fallback.get(key)
            if key == "retracted" and key in fallback:
                raw = int(raw)
            scalar_values.extend((raw, int(key in fallback)))
        fulltext_exists = fallback.get("fulltext_exists")
        fulltext_state = {
            True: "true", False: "false", None: None, "unknown": "unknown",
        }.get(fulltext_exists)
        authors = list(fallback.get("matched_authors") or [])
        licenses = list(fallback.get("oa_license_urls") or [])
        links = list(fallback.get("fulltext_links") or [])

        def list_kind(key: str) -> str:
            if key not in fallback:
                return "absent"
            return "null" if fallback[key] is None else "list"

        conn.execute(
            """
            INSERT INTO resolve_evidence_identifier_fallbacks(
              ref_id,status,status_present,via,via_present,reason,reason_present,
              metadata_match_present,matched_title,matched_title_present,
              abstract,abstract_present,retracted,retracted_present,
              fulltext_exists,fulltext_exists_present,oa_status,oa_status_present,
              work_type,work_type_present,resolution_basis,resolution_basis_present,
              existence_confidence,existence_confidence_present,
              oa_declared_status,oa_declared_status_present,
              book_availability,book_availability_present,
              availability_note,availability_note_present,
              existence_corroboration,existence_corroboration_present,
              matched_authors_kind,matched_authors_count,
              oa_license_urls_kind,oa_license_urls_count,
              fulltext_links_kind,fulltext_links_count
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                ref_id,
                *scalar_values[:6], int("metadata_match" in fallback),
                *scalar_values[6:10], *scalar_values[10:12],
                fulltext_state, int("fulltext_exists" in fallback),
                *scalar_values[12:],
                list_kind("matched_authors"), len(authors),
                list_kind("oa_license_urls"), len(licenses),
                list_kind("fulltext_links"), len(links),
            ),
        )
        for order, author in enumerate(authors):
            conn.execute(
                "INSERT INTO resolve_evidence_identifier_fallback_authors VALUES(?,?,?)",
                (ref_id, order, author),
            )
        for order, url in enumerate(licenses):
            conn.execute(
                "INSERT INTO resolve_evidence_identifier_fallback_licenses VALUES(?,?,?)",
                (ref_id, order, url),
            )
        for order, link in enumerate(links):
            conn.execute(
                "INSERT INTO resolve_evidence_identifier_fallback_links VALUES(?,?,?,?,?,?,?)",
                (
                    ref_id, order, link["url"], link.get("content_type"),
                    int("content_type" in link), link.get("intended_application"),
                    int("intended_application" in link),
                ),
            )

    risk = profile.get("synthetic_reference_risk")
    if risk is not None:
        conn.execute(
            """
            INSERT INTO resolve_evidence_risks(
              ref_id,score,score_present,band,band_present,reason,reason_present,signals_count
            ) VALUES(?,?,?,?,?,?,?,?)
            """,
            (
                ref_id, risk["score"], 1, risk["band"], 1,
                risk.get("reason"), int("reason" in risk), len(risk["signals"]),
            ),
        )
        for order, signal in enumerate(risk["signals"]):
            conn.execute(
                "INSERT INTO resolve_evidence_risk_signals VALUES(?,?,?)",
                (ref_id, order, signal),
            )

    availability = profile.get("fulltext_availability")
    if availability is not None:
        values = tuple(
            value
            for key in ("status", "scope", "observed_by", "reason")
            for value in present_value(availability, key)
        )
        conn.execute(
            "INSERT INTO resolve_evidence_fulltext_availability VALUES(?,?,?,?,?,?,?,?,?)",
            (ref_id, *values),
        )

    def write_exception(role: str, overlay: dict[str, Any] | None) -> None:
        if overlay is None:
            return
        detail = overlay["exception"] if role == "repair" else overlay
        trigger = overlay.get("trigger") if role == "repair" else None
        conn.execute(
            """
            INSERT INTO resolve_evidence_exceptions(
              ref_id,role,trigger,trigger_present,type,type_present,
              message,message_present,traceback,traceback_present
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            """,
            (
                ref_id, role, trigger, int(role == "repair"),
                detail["type"], 1, detail["message"], 1, detail["traceback"], 1,
            ),
        )

    write_exception("resolver", profile.get("exception"))
    write_exception("repair", profile.get("repair_exception"))

    failed = profile.get("repair_failed")
    if failed is not None:
        values = tuple(
            value
            for key in ("trigger", "fetch_status", "fetch_method", "fetch_reason")
            for value in present_value(failed, key)
        )
        conn.execute(
            "INSERT INTO resolve_evidence_repair_failed VALUES(?,?,?,?,?,?,?,?,?)",
            (ref_id, *values),
        )

    repair = profile.get("fetch_repair")
    if repair is not None:
        values = tuple(
            value
            for key in (
                "trigger", "original_status", "original_via", "stored_via",
                "stored_source_ref", "content_version", "corroborate_signal",
                "corroborate_score",
            )
            for value in present_value(repair, key)
        )
        conn.execute(
            "INSERT INTO resolve_evidence_fetch_repairs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ref_id, *values, 1),
        )
        disposition = repair["abstract_disposition"]
        conn.execute(
            """
            INSERT INTO resolve_evidence_abstract_dispositions(
              ref_id,action,reason,corroborate_signal,corroborate_score,source_ref,origin
            ) VALUES(?,?,?,?,?,?,?)
            """,
            (
                ref_id, disposition["action"], disposition.get("reason"),
                disposition.get("corroborate_signal"),
                disposition.get("corroborate_score"), disposition.get("source_ref"),
                disposition.get("origin"),
            ),
        )
