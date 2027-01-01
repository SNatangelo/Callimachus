#!/usr/bin/env python3
# core/infra/db/resolve_attempt_readers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Readers rebuilding provider, fetch-repair and ordered Resolve attempts."""

from __future__ import annotations

import json
import sqlite3
from .coordinate_identity_proof_storage import COORDINATE_IDENTITY_PROOF_FIELD, read_resolve_attempt_coordinate_identity_proof
from .resolve_attempt_fields import (
    ATTEMPT_KINDS,
    CROSSREF_NATIVE_WORK_PROOF_FIELD,
    DATACITE_NATIVE_DOI_PROOF_FIELD,
    FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS,
    JsonDict,
    PROVIDER_ATTEMPT_KINDS,
    PROVIDER_BOOLEAN_FIELDS,
    PROVIDER_TEXT_FIELDS,
)
from .resolve_attempt_metadata_readers import (
    _boolean,
    _dense,
    _read_link_context,
    _read_metadata,
)
from .resolve_attempt_validation import (
    _validate_crossref_native_work_proof,
    _validate_datacite_native_doi_proof,
    validate_resolve_attempts,
)


def _read_provider(conn: sqlite3.Connection, ref_id: str, order: int) -> JsonDict:
    row = conn.execute(
        "SELECT * FROM resolve_attempt_provider_details WHERE ref_id=? AND attempt_order=?",
        (ref_id, order),
    ).fetchone()
    if row is None:
        raise RuntimeError("typed resolve attempt provider detail is missing")
    out: JsonDict = {}
    for name in PROVIDER_TEXT_FIELDS:
        if _boolean(row[f"{name}_present"], f"provider {name} presence"):
            out[name] = row[name]
        elif row[name] is not None:
            raise RuntimeError("typed resolve attempt provider has an absent value")
    for name in PROVIDER_BOOLEAN_FIELDS:
        if _boolean(row[f"{name}_present"], f"provider {name} presence"):
            out[name] = _boolean(row[name], f"provider {name}")
        elif row[name] is not None:
            raise RuntimeError("typed resolve attempt provider has an absent boolean")
    if _boolean(row["http_status_present"], "provider http status presence"):
        out["http_status"] = row["http_status"]
    elif row["http_status"] is not None:
        raise RuntimeError("typed resolve attempt provider has an absent HTTP status")
    if row["fulltext_exists_kind"] == "boolean":
        out["fulltext_exists"] = _boolean(row["fulltext_exists_boolean"], "provider fulltext exists")
    elif row["fulltext_exists_kind"] == "text":
        out["fulltext_exists"] = row["fulltext_exists_text"]
    elif row["fulltext_exists_kind"] != "absent":
        raise RuntimeError("typed resolve attempt provider fulltext state is invalid")
    if row["matched_year_kind"] == "null":
        out["matched_year"] = None
    elif row["matched_year_kind"] == "integer":
        out["matched_year"] = row["matched_year_integer"]
    elif row["matched_year_kind"] == "text":
        out["matched_year"] = row["matched_year_text"]
    elif row["matched_year_kind"] != "absent":
        raise RuntimeError("typed resolve attempt provider year is invalid")

    for family in ("article_ids", "identifiers"):
        children = list(conn.execute(
            "SELECT identifier_order,identifier_type,identifier_value "
            "FROM resolve_attempt_identifier_values "
            "WHERE ref_id=? AND attempt_order=? AND identifier_family=? ORDER BY identifier_order",
            (ref_id, order, family),
        ))
        _dense(children, "identifier_order", f"provider {family}")
        present = _boolean(row[f"{family}_present"], f"provider {family} presence")
        if len(children) != row[f"{family}_count"] or (not present and children):
            raise RuntimeError("typed resolve attempt provider identifier count is inconsistent")
        if present:
            out[family] = {
                child["identifier_type"]: child["identifier_value"] for child in children
            }
            if len(out[family]) != len(children):
                raise RuntimeError("typed resolve attempt provider identifiers are duplicated")

    for table, key, order_key, value_key in (
        ("resolve_attempt_matched_authors", "matched_authors", "author_order", "author"),
        ("resolve_attempt_oa_license_urls", "oa_license_urls", "license_order", "license_url"),
    ):
        children = list(conn.execute(
            f"SELECT {order_key},{value_key} FROM {table} WHERE ref_id=? AND attempt_order=? ORDER BY {order_key}",
            (ref_id, order),
        ))
        _dense(children, order_key, f"provider {key}")
        present = _boolean(row[f"{key}_present"], f"provider {key} presence")
        if len(children) != row[f"{key}_count"] or (not present and children):
            raise RuntimeError("typed resolve attempt provider list count is inconsistent")
        if present:
            out[key] = [child[value_key] for child in children]

    alias_rows = list(conn.execute(
        """SELECT alias_order,title,provider,provider_record_id,
                  identifier_scheme,identifier_value,source_field
           FROM resolve_attempt_matched_title_aliases
           WHERE ref_id=? AND attempt_order=? ORDER BY alias_order""",
        (ref_id, order),
    ))
    _dense(alias_rows, "alias_order", "provider matched title aliases")
    aliases_present = _boolean(
        row["matched_title_aliases_present"], "provider matched title aliases presence",
    )
    if len(alias_rows) != row["matched_title_aliases_count"] or (
        not aliases_present and alias_rows
    ):
        raise RuntimeError("typed resolve attempt provider title alias count is inconsistent")
    if aliases_present:
        out["matched_title_aliases"] = [
            {
                "title": child["title"],
                "provider": child["provider"],
                "provider_record_id": child["provider_record_id"],
                "identifier": {
                    "scheme": child["identifier_scheme"],
                    "value": child["identifier_value"],
                },
                "source_field": child["source_field"],
            }
            for child in alias_rows
        ]

    availability = conn.execute(
        "SELECT * FROM resolve_attempt_fulltext_availability WHERE ref_id=? AND attempt_order=?",
        (ref_id, order),
    ).fetchone()
    availability_present = _boolean(row["fulltext_availability_present"], "provider availability presence")
    if availability_present != (availability is not None):
        raise RuntimeError("typed resolve attempt provider availability state is inconsistent")
    if availability is not None:
        item = {
            "status": availability["status"], "scope": availability["scope"],
            "observed_by": availability["observed_by"],
        }
        if _boolean(availability["reason_present"], "provider availability reason presence"):
            item["reason"] = availability["reason"]
        elif availability["reason"] is not None:
            raise RuntimeError("typed resolve attempt provider availability has absent reason")
        out["fulltext_availability"] = item

    identity_search = conn.execute(
        "SELECT * FROM resolve_attempt_identity_searches WHERE ref_id=? AND attempt_order=?", (ref_id, order),
    ).fetchone()
    identity_search_present = _boolean(row["identity_search_present"], "provider identity search presence")
    if identity_search_present != (identity_search is not None):
        raise RuntimeError("typed resolve attempt provider identity search state is inconsistent")
    if identity_search is not None:
        out["identity_search"] = {key: identity_search[key] for key in ("resolver", "query_contract", "completion", "outcome")}

    native_proof_present = _boolean(
        row["crossref_native_work_proof_present"], "provider Crossref native proof presence",
    )
    native_proof_json = row["crossref_native_work_proof_json"]
    if native_proof_present:
        try:
            out[CROSSREF_NATIVE_WORK_PROOF_FIELD] = _validate_crossref_native_work_proof(
                json.loads(native_proof_json)
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError("typed resolve attempt Crossref native proof is malformed") from exc
    elif native_proof_json is not None:
        raise RuntimeError("typed resolve attempt Crossref native proof has an absent value")

    datacite_proof_present = _boolean(
        row["datacite_native_doi_proof_present"],
        "provider DataCite native DOI proof presence",
    )
    datacite_proof_json = row["datacite_native_doi_proof_json"]
    if datacite_proof_present:
        try:
            out[DATACITE_NATIVE_DOI_PROOF_FIELD] = (
                _validate_datacite_native_doi_proof(
                    json.loads(datacite_proof_json)
                )
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                "typed resolve attempt DataCite native DOI proof is malformed"
            ) from exc
    elif datacite_proof_json is not None:
        raise RuntimeError(
            "typed resolve attempt DataCite native DOI proof has an absent value"
        )

    coordinate_proof_present = _boolean(
        row["coordinate_identity_proof_present"],
        "provider coordinate identity proof presence",
    )
    coordinate_proof = read_resolve_attempt_coordinate_identity_proof(
        conn, ref_id, order,
    )
    if coordinate_proof_present != (coordinate_proof is not None):
        raise RuntimeError("typed provider coordinate identity proof state is inconsistent")
    if coordinate_proof is not None:
        out[COORDINATE_IDENTITY_PROOF_FIELD] = coordinate_proof

    metadata_present = _boolean(row["metadata_match_present"], "provider metadata presence")
    metadata_exists = conn.execute(
        "SELECT 1 FROM resolve_attempt_metadata_matches WHERE ref_id=? AND attempt_order=?",
        (ref_id, order),
    ).fetchone() is not None
    if metadata_present != metadata_exists:
        raise RuntimeError("typed resolve attempt provider metadata state is inconsistent")
    if metadata_present:
        out["metadata_match"] = _read_metadata(conn, ref_id, order)

    resolved = conn.execute(
        "SELECT * FROM resolve_attempt_resolved_identifiers WHERE ref_id=? AND attempt_order=?",
        (ref_id, order),
    ).fetchone()
    resolved_present = _boolean(row["resolved_identifier_present"], "provider resolved identifier presence")
    if resolved_present != (resolved is not None):
        raise RuntimeError("typed resolve attempt provider resolved identifier state is inconsistent")
    if resolved is not None:
        out["resolved_identifier"] = {
            "type": resolved["identifier_type"], "value": resolved["identifier_value"],
            "validated_via": resolved["validated_via"],
        }

    trial = conn.execute(
        "SELECT * FROM resolve_attempt_trial_registrations WHERE ref_id=? AND attempt_order=?",
        (ref_id, order),
    ).fetchone()
    trial_present = _boolean(row["trial_registration_present"], "provider trial presence")
    if trial_present != (trial is not None):
        raise RuntimeError("typed resolve attempt provider trial state is inconsistent")
    if trial is not None:
        out["trial_registration"] = {
            "registry": trial["registry"], "id": trial["registration_id"],
            "status": trial["status"], "url": trial["url"],
        }

    links = list(conn.execute(
        "SELECT * FROM resolve_attempt_fulltext_links WHERE ref_id=? AND attempt_order=? ORDER BY link_order",
        (ref_id, order),
    ))
    _dense(links, "link_order", "provider fulltext links")
    links_present = _boolean(row["fulltext_links_present"], "provider fulltext links presence")
    if len(links) != row["fulltext_links_count"] or (not links_present and links):
        raise RuntimeError("typed resolve attempt provider link count is inconsistent")
    if links_present:
        values: list[JsonDict] = []
        for link in links:
            item = {"url": link["url"]}
            for name in FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS:
                if _boolean(link[f"{name}_present"], f"link {name} presence"):
                    item[name] = link[name]
                elif link[name] is not None:
                    raise RuntimeError("typed resolve attempt link has an absent value")
            context = conn.execute(
                "SELECT 1 FROM resolve_attempt_link_contexts WHERE ref_id=? AND attempt_order=? AND link_order=?",
                (ref_id, order, link["link_order"]),
            ).fetchone()
            context_present = _boolean(link["identity_context_present"], "link context presence")
            if context_present != (context is not None):
                raise RuntimeError("typed resolve attempt link context state is inconsistent")
            if context_present:
                item["identity_context"] = _read_link_context(
                    conn, ref_id, order, link["link_order"],
                )
            values.append(item)
        out["fulltext_links"] = values
    return out


def _read_fetch_repair(conn: sqlite3.Connection, ref_id: str, order: int) -> JsonDict:
    row = conn.execute(
        "SELECT * FROM resolve_attempt_fetch_repairs WHERE ref_id=? AND attempt_order=?",
        (ref_id, order),
    ).fetchone()
    if row is None:
        raise RuntimeError("typed resolve attempt fetch repair is missing")
    if row["corroborate_score_kind"] == "null":
        score = None
    elif row["corroborate_score_kind"] == "integer":
        score = row["corroborate_score_integer"]
    elif row["corroborate_score_kind"] == "real":
        score = row["corroborate_score_real"]
    else:
        raise RuntimeError("typed resolve attempt fetch-repair score is invalid")
    direct = list(conn.execute(
        "SELECT * FROM resolve_attempt_fetch_repair_direct WHERE ref_id=? AND attempt_order=? ORDER BY direct_order",
        (ref_id, order),
    ))
    execution = list(conn.execute(
        "SELECT * FROM resolve_attempt_fetch_repair_execution WHERE ref_id=? AND attempt_order=? ORDER BY execution_order",
        (ref_id, order),
    ))
    _dense(direct, "direct_order", "fetch-repair direct attempts")
    _dense(execution, "execution_order", "fetch-repair execution attempts")
    if len(direct) != row["direct_attempt_count"] or len(execution) != row["execution_attempt_count"]:
        raise RuntimeError("typed resolve attempt fetch-repair count is inconsistent")
    return {
        "method": row["method"], "pdf_url": row["pdf_url"],
        "content_version": row["content_version"],
        "corroborate_signal": row["corroborate_signal"], "corroborate_score": score,
        "direct_attempts": [
            {
                "method": child["method"], "source_ref": child["source_ref"],
                "outcome": child["outcome"], "reason": child["reason"],
            }
            for child in direct
        ],
        "execution_attempts": [
            {
                "method": child["method"], "url": child["url"],
                "final_url": child["final_url"], "kind": child["kind"],
                "outcome": child["outcome"], "reason": child["reason"],
                "status": child["status"], "content_type": child["content_type"],
            }
            for child in execution
        ],
    }


def read_resolve_attempts(
    conn: sqlite3.Connection,
    ref_id: str,
) -> list[JsonDict] | None:
    state = conn.execute(
        "SELECT state,attempt_count FROM resolve_attempt_states WHERE ref_id=?",
        (ref_id,),
    ).fetchone()
    if state is None:
        raise RuntimeError("typed resolve attempt state is missing")
    attempt_rows = list(conn.execute(
        "SELECT * FROM resolve_attempts WHERE ref_id=? ORDER BY attempt_order",
        (ref_id,),
    ))
    if state["state"] == "attempts_not_produced":
        if state["attempt_count"] != 0 or attempt_rows:
            raise RuntimeError("typed attempts-not-produced state has attempt rows")
        return None
    if state["state"] != "produced":
        raise RuntimeError("typed resolve attempt state is invalid")
    _dense(attempt_rows, "attempt_order", "parent")
    if len(attempt_rows) != state["attempt_count"]:
        raise RuntimeError("typed resolve attempt count is inconsistent")

    rows: list[JsonDict] = []
    for row in attempt_rows:
        kind = row["attempt_kind"]
        if kind not in ATTEMPT_KINDS:
            raise RuntimeError("typed resolve attempt kind is invalid")
        item: JsonDict = {"via": row["via"]}
        if _boolean(row["status_present"], "status presence"):
            item["status"] = row["status"]
        elif row["status"] is not None:
            raise RuntimeError("typed resolve attempt has an absent status")
        if _boolean(row["reason_present"], "reason presence"):
            item["reason"] = row["reason"]
        elif row["reason"] is not None:
            raise RuntimeError("typed resolve attempt has an absent reason")
        if kind == "identifier_validation":
            item["identifier_type"] = row["identifier_type"]
            item["identifier_value"] = row["identifier_value"]
        elif row["identifier_type"] is not None or row["identifier_value"] is not None:
            raise RuntimeError("typed resolve attempt has unexpected identifier validation")
        if kind == "identifier_fallback":
            item["attempt_kind"] = "identifier_fallback"
            if not _boolean(row["provider_via_present"], "provider via presence"):
                raise RuntimeError("typed resolve attempt identifier fallback lacks provider via")
            item["provider_via"] = row["provider_via"]
        elif _boolean(row["provider_via_present"], "provider via presence") or row["provider_via"] is not None:
            raise RuntimeError("typed resolve attempt has unexpected provider via")
        if kind == "enrichment":
            item["enrichment_only"] = True

        provider_exists = conn.execute(
            "SELECT 1 FROM resolve_attempt_provider_details WHERE ref_id=? AND attempt_order=?",
            (ref_id, row["attempt_order"]),
        ).fetchone() is not None
        exception_exists = conn.execute(
            "SELECT 1 FROM resolve_attempt_exceptions WHERE ref_id=? AND attempt_order=?",
            (ref_id, row["attempt_order"]),
        ).fetchone() is not None
        fetch_exists = conn.execute(
            "SELECT 1 FROM resolve_attempt_fetch_repairs WHERE ref_id=? AND attempt_order=?",
            (ref_id, row["attempt_order"]),
        ).fetchone() is not None
        expected = (
            (True, False, False) if kind in PROVIDER_ATTEMPT_KINDS
            else (False, True, False) if kind in {"resolver_exception", "repair_exception"}
            else (False, False, True) if kind == "fetch_repair"
            else (False, False, False)
        )
        if (provider_exists, exception_exists, fetch_exists) != expected:
            raise RuntimeError("typed resolve attempt subtype is inconsistent")
        if provider_exists:
            item.update(_read_provider(conn, ref_id, row["attempt_order"]))
        elif exception_exists:
            detail = conn.execute(
                "SELECT * FROM resolve_attempt_exceptions WHERE ref_id=? AND attempt_order=?",
                (ref_id, row["attempt_order"]),
            ).fetchone()
            item["exception"] = {
                "type": detail["exception_type"], "message": detail["message"],
                "traceback": detail["traceback"],
            }
        elif fetch_exists:
            item.update(_read_fetch_repair(conn, ref_id, row["attempt_order"]))
        rows.append(item)
    try:
        validated = validate_resolve_attempts(rows)
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("typed resolve attempts are invalid") from exc
    if validated is None:
        raise RuntimeError("typed resolve attempts unexpectedly decoded as absent")
    for item in validated:
        item.pop("_attempt_kind", None)
    return validated
