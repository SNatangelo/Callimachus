#!/usr/bin/env python3
# core/infra/db/resolve_attempt_writers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Writers persisting validated Resolve attempts."""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from .coordinate_identity_proof_storage import replace_resolve_attempt_coordinate_identity_proofs
from .resolve_attempt_fields import (
    CROSSREF_NATIVE_WORK_PROOF_FIELD,
    DATACITE_NATIVE_DOI_PROOF_FIELD,
    FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS,
    GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD,
    JsonDict,
    METADATA_COORDINATE_COMPARISONS_FIELD,
    PROVIDER_ATTEMPT_KINDS,
    PROVIDER_BOOLEAN_FIELDS,
    PROVIDER_COLLECTION_FIELDS,
    PROVIDER_OBJECT_FIELDS,
    PROVIDER_TEXT_FIELDS,
    PUBLISHER_NATIVE_URI_PROOF_FIELD,
    REGISTERED_COORDINATE_CERTIFICATE_FIELD,
    TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD,
)
from .resolve_attempt_metadata_validation import (
    _is_minimal_metadata_match,
)
from .resolve_attempt_validation import (
    validate_resolve_attempts,
)


def _presence_values(item: JsonDict, names: tuple[str, ...]) -> tuple[Any, ...]:
    values: list[Any] = []
    for name in names:
        values.extend((item.get(name), int(name in item)))
    return tuple(values)


def _tagged_year(value: Any, *, present: bool) -> tuple[str, int | None, str | None]:
    if not present:
        return "absent", None, None
    if value is None:
        return "null", None, None
    if type(value) is int:
        return "integer", value, None
    return "text", None, value


def _tagged_number(value: Any, *, nullable: bool = True) -> tuple[str, int | None, float | None]:
    if value is None and nullable:
        return "null", None, None
    if type(value) is int:
        return "integer", value, None
    return "real", None, value


def _write_metadata(conn: sqlite3.Connection, ref_id: str, order: int, item: JsonDict) -> None:
    ordinary = not _is_minimal_metadata_match(set(item))
    scalar_fields = (
        "score", "title_overlap", "author_match", "cited_first_author",
        "matched_first_author", "year_match", "matched_year", "venue_overlap",
        "matched_venue", "year_mismatch_plausible", "ordinal_conflict",
        "author_conflict", "year_conflict", "venue_conflict", "metadata_conflict",
    )
    proof_json = (
        json.dumps(
            item[PUBLISHER_NATIVE_URI_PROOF_FIELD],
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        if PUBLISHER_NATIVE_URI_PROOF_FIELD in item else None
    )
    registered_coordinate_certificate_json = (
        json.dumps(
            item[REGISTERED_COORDINATE_CERTIFICATE_FIELD],
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        if REGISTERED_COORDINATE_CERTIFICATE_FIELD in item else None
    )
    generic_locator_certificate_json = (
        json.dumps(
            item[GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD],
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        if GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD in item else None
    )
    titleless_native_venue_composition_json = (
        json.dumps(
            item[TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD],
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        if TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD in item else None
    )
    values: list[Any] = [
        ref_id, order, "ordinary" if ordinary else "minimal", proof_json,
        registered_coordinate_certificate_json, generic_locator_certificate_json,
        titleless_native_venue_composition_json,
    ]
    for name in scalar_fields:
        value = item.get(name)
        if name in {"author_match", "year_match", "year_mismatch_plausible", "ordinal_conflict", "author_conflict", "year_conflict", "venue_conflict", "metadata_conflict"} and name in item:
            # An uncompared year_match is stored as NULL with presence 1.
            if not (name == "year_match" and value is None):
                value = int(value)
        values.extend((value, int(name in item)))
    for name in (
        "cited_ordinals", "matched_ordinals", "hard_conflicts",
        METADATA_COORDINATE_COMPARISONS_FIELD,
    ):
        values.extend((int(name in item), len(item.get(name, []))))
    columns = [
        "ref_id", "attempt_order", "metadata_kind",
        "publisher_native_uri_proof_json", "registered_coordinate_certificate_json",
        "generic_article_locator_certificate_json",
        "titleless_native_venue_composition_json",
    ]
    for name in scalar_fields:
        columns.extend((name, f"{name}_present"))
    for name in (
        "cited_ordinals", "matched_ordinals", "hard_conflicts",
        METADATA_COORDINATE_COMPARISONS_FIELD,
    ):
        columns.extend((f"{name}_present", f"{name}_count"))
    conn.execute(
        f"INSERT INTO resolve_attempt_metadata_matches({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
        tuple(values),
    )
    for kind, key in (("cited", "cited_ordinals"), ("matched", "matched_ordinals")):
        for child_order, ordinal in enumerate(item.get(key, [])):
            conn.execute(
                "INSERT INTO resolve_attempt_metadata_ordinals VALUES(?,?,?,?,?)",
                (ref_id, order, kind, child_order, ordinal),
            )
    for child_order, conflict in enumerate(item.get("hard_conflicts", [])):
        conn.execute(
            "INSERT INTO resolve_attempt_metadata_hard_conflicts VALUES(?,?,?,?)",
            (ref_id, order, child_order, conflict),
        )
    for comparison_order, comparison in enumerate(
        item.get(METADATA_COORDINATE_COMPARISONS_FIELD, [])
    ):
        conn.execute(
            "INSERT INTO resolve_attempt_metadata_coordinate_comparisons VALUES(?,?,?,?,?,?,?)",
            (
                ref_id, order, comparison_order, comparison["kind"],
                comparison["cited_value"], comparison["matched_value"], comparison["status"],
            ),
        )


def _write_link_context(
    conn: sqlite3.Connection,
    ref_id: str,
    order: int,
    link_order: int,
    context: JsonDict,
) -> None:
    year_kind, year_integer, year_text = _tagged_year(
        context.get("year"), present="year" in context,
    )
    confidence = context.get("source_confidence")
    confidence_kind = (
        "absent" if "source_confidence" not in context
        else _tagged_number(confidence)[0]
    )
    confidence_integer = confidence if confidence_kind == "integer" else None
    confidence_real = confidence if confidence_kind == "real" else None
    conn.execute(
        f"""
        INSERT INTO resolve_attempt_link_contexts(
          ref_id,attempt_order,link_order,title,title_present,
            year_kind,year_integer,year_text,provider,provider_present,
            provider_record_id,provider_record_id_present,
            first_author,first_author_present,
            source_confidence_kind,source_confidence_integer,source_confidence_real,
            canonical_host,canonical_host_present,canonical_url,canonical_url_present,
            landing_page_url,landing_page_url_present,
            expected_document_title,expected_document_title_present,
            official,official_present,
            official_document_relation,official_document_relation_present,
            authors_present,authors_count,
          identifiers_present,identifiers_count
        ) VALUES({','.join('?' for _ in range(33))})
        """,
        (
            ref_id, order, link_order, context.get("title"), int("title" in context),
            year_kind, year_integer, year_text,
            context.get("provider"), int("provider" in context),
            context.get("provider_record_id"), int("provider_record_id" in context),
            context.get("first_author"), int("first_author" in context),
            confidence_kind, confidence_integer, confidence_real,
            None if "canonical_host" not in context else int(context["canonical_host"]),
            int("canonical_host" in context),
            context.get("canonical_url"), int("canonical_url" in context),
            context.get("landing_page_url"), int("landing_page_url" in context),
            context.get("expected_document_title"), int("expected_document_title" in context),
            None if "official" not in context else int(context["official"]),
            int("official" in context),
            context.get("official_document_relation"),
            int("official_document_relation" in context),
            int("authors" in context),
            len(context.get("authors", [])), int("identifiers" in context),
            len(context.get("identifiers", {})),
        ),
    )
    for author_order, author in enumerate(context.get("authors", [])):
        conn.execute(
            "INSERT INTO resolve_attempt_link_context_authors VALUES(?,?,?,?,?)",
            (ref_id, order, link_order, author_order, author),
        )
    for identifier_order, (identifier_type, identifier_value) in enumerate(
        context.get("identifiers", {}).items()
    ):
        conn.execute(
            "INSERT INTO resolve_attempt_link_context_identifiers VALUES(?,?,?,?,?,?)",
            (ref_id, order, link_order, identifier_order, identifier_type, identifier_value),
        )


def _write_provider(conn: sqlite3.Connection, ref_id: str, order: int, item: JsonDict) -> None:
    columns = ["ref_id", "attempt_order"]
    values: list[Any] = [ref_id, order]
    for name in PROVIDER_TEXT_FIELDS:
        columns.extend((name, f"{name}_present"))
        values.extend((item.get(name), int(name in item)))
    for name in PROVIDER_BOOLEAN_FIELDS:
        columns.extend((name, f"{name}_present"))
        values.extend((None if name not in item else int(item[name]), int(name in item)))
    columns.extend(("http_status", "http_status_present"))
    values.extend((item.get("http_status"), int("http_status" in item)))
    fulltext_exists = item.get("fulltext_exists")
    fulltext_kind = (
        "absent" if "fulltext_exists" not in item
        else "boolean" if type(fulltext_exists) is bool
        else "text"
    )
    columns.extend(("fulltext_exists_kind", "fulltext_exists_boolean", "fulltext_exists_text"))
    values.extend((
        fulltext_kind,
        int(fulltext_exists) if fulltext_kind == "boolean" else None,
        fulltext_exists if fulltext_kind == "text" else None,
    ))
    year_kind, year_integer, year_text = _tagged_year(
        item.get("matched_year"), present="matched_year" in item,
    )
    columns.extend(("matched_year_kind", "matched_year_integer", "matched_year_text"))
    values.extend((year_kind, year_integer, year_text))
    for name in PROVIDER_COLLECTION_FIELDS:
        columns.extend((f"{name}_present", f"{name}_count"))
        value = item.get(name, {} if name in {"article_ids", "identifiers"} else [])
        values.extend((int(name in item), len(value)))
    for name in PROVIDER_OBJECT_FIELDS:
        columns.append(f"{name}_present")
        values.append(int(name in item))
    native_work_proof = item.get(CROSSREF_NATIVE_WORK_PROOF_FIELD)
    columns.extend(("crossref_native_work_proof_json", "crossref_native_work_proof_present"))
    values.extend((
        json.dumps(native_work_proof, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if native_work_proof is not None else None,
        int(CROSSREF_NATIVE_WORK_PROOF_FIELD in item),
    ))
    datacite_native_doi_proof = item.get(DATACITE_NATIVE_DOI_PROOF_FIELD)
    columns.extend((
        "datacite_native_doi_proof_json",
        "datacite_native_doi_proof_present",
    ))
    values.extend((
        json.dumps(
            datacite_native_doi_proof,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ) if datacite_native_doi_proof is not None else None,
        int(DATACITE_NATIVE_DOI_PROOF_FIELD in item),
    ))
    conn.execute(
        f"INSERT INTO resolve_attempt_provider_details({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
        tuple(values),
    )

    for family in ("article_ids", "identifiers"):
        for identifier_order, (identifier_type, identifier_value) in enumerate(
            item.get(family, {}).items()
        ):
            conn.execute(
                "INSERT INTO resolve_attempt_identifier_values VALUES(?,?,?,?,?,?)",
                (ref_id, order, family, identifier_order, identifier_type, identifier_value),
            )
    for author_order, author in enumerate(item.get("matched_authors", [])):
        conn.execute(
            "INSERT INTO resolve_attempt_matched_authors VALUES(?,?,?,?)",
            (ref_id, order, author_order, author),
        )
    for alias_order, alias in enumerate(item.get("matched_title_aliases", [])):
        identifier = alias["identifier"]
        conn.execute(
            """INSERT INTO resolve_attempt_matched_title_aliases(
                 ref_id,attempt_order,alias_order,title,provider,
                 provider_record_id,identifier_scheme,identifier_value,source_field
               ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                ref_id, order, alias_order, alias["title"], alias["provider"],
                alias["provider_record_id"], identifier["scheme"],
                identifier["value"], alias["source_field"],
            ),
        )
    for license_order, license_url in enumerate(item.get("oa_license_urls", [])):
        conn.execute(
            "INSERT INTO resolve_attempt_oa_license_urls VALUES(?,?,?,?)",
            (ref_id, order, license_order, license_url),
        )
    availability = item.get("fulltext_availability")
    if availability is not None:
        conn.execute(
            "INSERT INTO resolve_attempt_fulltext_availability VALUES(?,?,?,?,?,?,?)",
            (
                ref_id, order, availability["status"], availability["scope"],
                availability["observed_by"], availability.get("reason"),
                int("reason" in availability),
            ),
        )
    identity_search = item.get("identity_search")
    if identity_search is not None:
        conn.execute("INSERT INTO resolve_attempt_identity_searches VALUES(?,?,?,?,?,?)", (
            ref_id, order, identity_search["resolver"], identity_search["query_contract"],
            identity_search["completion"], identity_search["outcome"],
        ))
    resolved_identifier = item.get("resolved_identifier")
    if resolved_identifier is not None:
        conn.execute(
            "INSERT INTO resolve_attempt_resolved_identifiers VALUES(?,?,?,?,?)",
            (
                ref_id, order, resolved_identifier["type"], resolved_identifier["value"],
                resolved_identifier["validated_via"],
            ),
        )
    trial = item.get("trial_registration")
    if trial is not None:
        conn.execute(
            "INSERT INTO resolve_attempt_trial_registrations VALUES(?,?,?,?,?,?)",
            (ref_id, order, trial["registry"], trial["id"], trial["status"], trial["url"]),
        )
    metadata = item.get("metadata_match")
    if metadata is not None:
        _write_metadata(conn, ref_id, order, metadata)
    for link_order, link in enumerate(item.get("fulltext_links", [])):
        columns = ["ref_id", "attempt_order", "link_order", "url"]
        values = [ref_id, order, link_order, link["url"]]
        for name in FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS:
            columns.extend((name, f"{name}_present"))
            values.extend((link.get(name), int(name in link)))
        columns.append("identity_context_present")
        values.append(int("identity_context" in link))
        conn.execute(
            f"INSERT INTO resolve_attempt_fulltext_links({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
            tuple(values),
        )
        if "identity_context" in link:
            _write_link_context(conn, ref_id, order, link_order, link["identity_context"])


def _write_fetch_repair(conn: sqlite3.Connection, ref_id: str, order: int, item: JsonDict) -> None:
    score_kind, score_integer, score_real = _tagged_number(item["corroborate_score"])
    conn.execute(
        """
        INSERT INTO resolve_attempt_fetch_repairs(
          ref_id,attempt_order,method,pdf_url,content_version,
          corroborate_signal,corroborate_score_kind,corroborate_score_integer,
          corroborate_score_real,direct_attempt_count,execution_attempt_count
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            ref_id, order, item["method"], item["pdf_url"], item["content_version"],
            item["corroborate_signal"], score_kind,
            score_integer, score_real, len(item["direct_attempts"]),
            len(item["execution_attempts"]),
        ),
    )
    for child_order, child in enumerate(item["direct_attempts"]):
        conn.execute(
            "INSERT INTO resolve_attempt_fetch_repair_direct VALUES(?,?,?,?,?,?,?)",
            (
                ref_id, order, child_order, child["method"], child["source_ref"],
                child["outcome"], child["reason"],
            ),
        )
    for child_order, child in enumerate(item["execution_attempts"]):
        conn.execute(
            "INSERT INTO resolve_attempt_fetch_repair_execution VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                ref_id, order, child_order, child["method"], child["url"],
                child["final_url"], child["kind"], child["outcome"], child["reason"],
                child["status"], child["content_type"],
            ),
        )


def replace_resolve_attempts(
    conn: sqlite3.Connection,
    ref_id: str,
    value: Any,
) -> list[JsonDict] | None:
    rows = validate_resolve_attempts(value)
    conn.execute("DELETE FROM resolve_attempt_states WHERE ref_id=?", (ref_id,))
    conn.execute(
        "INSERT INTO resolve_attempt_states(ref_id,state,attempt_count) VALUES(?,?,?)",
        (
            ref_id,
            "attempts_not_produced" if rows is None else "produced",
            0 if rows is None else len(rows),
        ),
    )
    if rows is None:
        return None
    for order, raw in enumerate(rows):
        item = dict(raw)
        kind = item.pop("_attempt_kind")
        status_present = int("status" in item)
        reason_present = int("reason" in item)
        provider_via_present = int("provider_via" in item)
        conn.execute(
            """
            INSERT INTO resolve_attempts(
              ref_id,attempt_order,attempt_kind,status,status_present,via,
              reason,reason_present,identifier_type,identifier_value,
              provider_via,provider_via_present
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                ref_id, order, kind, item.get("status"), status_present, item["via"],
                item.get("reason"), reason_present, item.get("identifier_type"),
                item.get("identifier_value"), item.get("provider_via"),
                provider_via_present,
            ),
        )
        if kind in PROVIDER_ATTEMPT_KINDS:
            _write_provider(conn, ref_id, order, item)
        elif kind in {"resolver_exception", "repair_exception"}:
            detail = item["exception"]
            conn.execute(
                "INSERT INTO resolve_attempt_exceptions VALUES(?,?,?,?,?)",
                (ref_id, order, detail["type"], detail["message"], detail["traceback"]),
            )
        elif kind == "fetch_repair":
            _write_fetch_repair(conn, ref_id, order, item)
    replace_resolve_attempt_coordinate_identity_proofs(conn, ref_id, rows)
    return rows
