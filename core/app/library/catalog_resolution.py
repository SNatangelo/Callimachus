# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolution cache normalization, versioning, persistence and read-back for the typed catalogue."""
from __future__ import annotations

import functools
import hashlib
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from core.app.library.catalog_metadata import (
    COORDINATE_IDENTITY_PROOF_FIELD,
    _UNCACHED_LINK_CONTEXT_FIELDS,
    _authors,
    _clean_text,
    _coordinate_identity_proof_carriers,
    _normalize_links,
)
from core.fetch.storage import content_store
from core.fetch.storage.coordinate_identity_cache import (
    StaleCachedCoordinateIdentityProof,
    read_cached_coordinate_identity_proof,
    replace_cached_coordinate_identity_proof,
)
from core.fetch.storage.title_discrepancy_cache import (
    read_cached_title_discrepancy,
    replace_cached_title_discrepancy,
)
from core.selected_metadata_receipt import (
    selected_metadata_receipt_matches,
    validate_selected_metadata_receipt,
)
from core.shared import typed_canonical


_RESOLVED_STATES = {"resolved_strong_declared", "resolved_strong_discovered"}
_RESOLUTION_SCHEMES = {"doi", "pmid", "pmcid", "arxiv_id", "isbn", "issn", "url", "acl_id", "openalex_id", "s2_id"}
_MERGED_LINK_ANNOTATION_FIELDS = {"identity_contexts", "identity_context_conflict", "provenance"}


def _normalize_resolution(
    value: Any,
    *,
    reference: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not isinstance(value, dict) or value.get("status") != "resolved":
        return None
    state = value.get("identity_state")
    identity = value.get("identity")
    evidence = value.get("evidence_payload")
    if (
        state not in _RESOLVED_STATES or not isinstance(identity, dict)
        or identity.get("is_strong") is not True or identity.get("class_") not in {"global", "authority_local"}
        or str(identity.get("scheme") or "").casefold() not in _RESOLUTION_SCHEMES
        or not str(identity.get("value") or "").strip() or not isinstance(evidence, dict)
        or value.get("context_conflict") is True or value.get("identity_conflict") is True
    ):
        return None
    if isinstance(value.get("evidence_profile"), Mapping) and "title_discrepancy" in value["evidence_profile"]:
        raise ValueError("title discrepancy must use its selected top-level field")
    allowed_evidence = {"fulltext_links", "auxiliary_fulltext_links", "oa_status", "fulltext_exists", "abstract", "matched_title", "matched_title_aliases", "work_type", "via", "fulltext_availability", COORDINATE_IDENTITY_PROOF_FIELD}
    if set(evidence) - allowed_evidence:
        raise ValueError("resolution evidence contains unsupported fields")
    primary_links = _normalize_links(evidence.get("fulltext_links") or [], "primary")
    auxiliary_links = _normalize_links(evidence.get("auxiliary_fulltext_links") or [], "auxiliary")
    has_uncached_context = any(
        isinstance(link, dict)
        and (
            any(link.get(field) is not None for field in _MERGED_LINK_ANNOTATION_FIELDS)
            or (
                isinstance(link.get("identity_context"), dict)
                and any(link["identity_context"].get(field) is not None for field in _UNCACHED_LINK_CONTEXT_FIELDS)
            )
        )
        for collection in (evidence.get("fulltext_links") or [], evidence.get("auxiliary_fulltext_links") or [])
        for link in collection
    )
    evidence_via = _clean_text(evidence.get("via"))
    availability = evidence.get("fulltext_availability")
    if availability is not None:
        if not isinstance(availability, dict) or set(availability) - {"status", "scope", "observed_by", "reason"}:
            raise ValueError("full-text availability contains unsupported fields")
        reason = availability.get("reason")
        if reason is not None and not isinstance(reason, str):
            raise ValueError("full-text availability reason must be text")
        availability = {key: _clean_text(availability.get(key)) for key in ("status", "scope", "observed_by")}
    fulltext_exists = evidence.get("fulltext_exists", "unknown")
    if type(fulltext_exists) is bool:
        fulltext_exists = "true" if fulltext_exists else "false"
    elif not isinstance(fulltext_exists, str):
        raise ValueError("fulltext_exists must be boolean or text")
    if not (evidence_via or primary_links or auxiliary_links or _clean_text(evidence.get("abstract")) or _clean_text(evidence.get("matched_title"))):
        return None
    matched_authors = _authors(value.get("matched_authors"))
    selected_receipt = validate_selected_metadata_receipt(
        value.get("selected_metadata_receipt"),
    )
    selected_receipt_qualified = bool(
        selected_receipt is not None
        and selected_metadata_receipt_matches(value) is not None
    )
    matched_year = value.get("matched_year")
    if matched_year is not None and (type(matched_year) is not int or not 1 <= matched_year <= 9999):
        raise ValueError("matched_year is invalid")
    resolved = value.get("resolved_identifier") or {}
    if not isinstance(resolved, dict) or set(resolved) - {"type", "scheme", "value", "validated_via"}:
        raise ValueError("resolved_identifier is invalid")
    identifiers = value.get("identifiers") or {}
    if isinstance(identifiers, list):
        identifiers = {str(row.get("scheme") or row.get("type") or ""): str(row.get("value") or "") for row in identifiers if isinstance(row, dict)}
    if not isinstance(identifiers, dict) or any(not isinstance(key, str) or not isinstance(item, str) for key, item in identifiers.items()):
        raise ValueError("resolution identifiers are invalid")
    coordinate_proof, coordinate_proof_roles = _coordinate_identity_proof_carriers(value)
    if coordinate_proof is not None:
        from core.resolve.evidence.coordinate_identity import (
            coordinate_native_record_title_matches,
            validate_declared_doi_coordinate_proof,
        )

        if not isinstance(reference, Mapping):
            raise ValueError("cached coordinate proof requires the actual current reference")
        selected_identifier = {
            "type": _clean_text(resolved.get("type") or resolved.get("scheme")),
            "value": _clean_text(resolved.get("value")),
            "validated_via": _clean_text(resolved.get("validated_via")),
        }
        if not all(selected_identifier.values()) or validate_declared_doi_coordinate_proof(
            coordinate_proof, dict(reference), selected_identifier=selected_identifier,
        ) is not True:
            raise ValueError("cached coordinate proof does not replay against the current reference")
        if not coordinate_native_record_title_matches(
            coordinate_proof, value.get("matched_title"),
        ):
            raise ValueError("cached resolution title does not match its native coordinate proof")
        evidence_title = evidence.get("matched_title")
        if evidence_title is not None and not coordinate_native_record_title_matches(
            coordinate_proof, evidence_title,
        ):
            raise ValueError("cached evidence title does not match its native coordinate proof")
    missing_aliases = object()
    top_aliases = value.get("matched_title_aliases", missing_aliases)
    evidence_aliases = evidence.get("matched_title_aliases", missing_aliases)
    matched_title_aliases = []
    if top_aliases is not missing_aliases or evidence_aliases is not missing_aliases:
        from core.resolve.evidence.title_records import selected_title_aliases

        top_validated = None
        evidence_validated = None
        if top_aliases is not missing_aliases:
            alias_result = dict(value)
            alias_result["identifiers"] = identifiers
            alias_result["matched_title_aliases"] = top_aliases
            top_validated = selected_title_aliases({}, alias_result)
        if evidence_aliases is not missing_aliases:
            alias_result = dict(value)
            alias_result["identifiers"] = identifiers
            alias_result["matched_title_aliases"] = evidence_aliases
            evidence_validated = selected_title_aliases({}, alias_result)
        if (
            top_validated is not None and evidence_validated is not None
            and top_validated != evidence_validated
        ):
            raise ValueError("top-level and evidence title aliases disagree")
        matched_title_aliases = (
            top_validated if top_validated is not None else evidence_validated or []
        )
    if has_uncached_context:
        return None
    evidence_payload = {
        "fulltext_links": primary_links, "auxiliary_fulltext_links": auxiliary_links,
        "oa_status": _clean_text(evidence.get("oa_status")) or "unknown",
        "fulltext_exists": fulltext_exists, "abstract": _clean_text(evidence.get("abstract")),
        "matched_title": _clean_text(evidence.get("matched_title")),
        "work_type": _clean_text(evidence.get("work_type")), "via": evidence_via,
        "fulltext_availability": availability,
    }
    if matched_title_aliases:
        evidence_payload["matched_title_aliases"] = matched_title_aliases
    if coordinate_proof is not None and "evidence_payload" in coordinate_proof_roles:
        evidence_payload[COORDINATE_IDENTITY_PROOF_FIELD] = coordinate_proof
    row = {
        "status": "resolved", "identity_state": state,
        "identity_scheme": str(identity["scheme"]).casefold(), "identity_value": str(identity["value"]).strip(),
        "identity_class": identity["class_"], "resolution_basis": _clean_text(value.get("resolution_basis")),
        "resolved_identifier_type": _clean_text(resolved.get("type") or resolved.get("scheme")),
        "resolved_identifier_value": _clean_text(resolved.get("value")),
        "resolved_identifier_via": _clean_text(resolved.get("validated_via")),
        "checked_at": _clean_text(value.get("checked_at")),
        "matched_title": _clean_text(value.get("matched_title")), "matched_year": matched_year,
        "matched_venue": _clean_text(value.get("matched_venue")),
        "matched_volume": _clean_text(value.get("matched_volume")),
        "matched_issue": _clean_text(value.get("matched_issue")),
        "matched_page": _clean_text(value.get("matched_page")),
        "matched_publisher": _clean_text(value.get("matched_publisher")),
        "matched_url": _clean_text(value.get("matched_url")),
        "via": _clean_text(value.get("via")), "retracted": int(value.get("retracted") is True),
        "retraction_status": _clean_text(value.get("retraction_status")),
        "retraction_checked_via": _clean_text(value.get("retraction_checked_via")),
        "oa_status": _clean_text(evidence.get("oa_status")) or "unknown",
        "fulltext_exists": str(fulltext_exists), "evidence_via": evidence_via,
        "evidence_abstract": _clean_text(evidence.get("abstract")),
        "evidence_work_type": _clean_text(evidence.get("work_type")),
        "availability_status": (availability or {}).get("status"),
        "availability_scope": (availability or {}).get("scope"),
        "availability_observed_by": (availability or {}).get("observed_by"),
        "matched_authors": matched_authors, "identifiers": identifiers,
        "primary_links": primary_links, "auxiliary_links": auxiliary_links,
        "evidence_payload": evidence_payload,
    }
    if selected_receipt is not None:
        row["selected_metadata_receipt"] = selected_receipt
    row["_selected_metadata_receipt_qualified"] = selected_receipt_qualified
    if matched_title_aliases:
        row["matched_title_aliases"] = matched_title_aliases
    if value.get("title_discrepancy") is not None:
        from core.resolve.evidence.title_language import (
            normalize_title_discrepancy,
            title_discrepancy_matches,
        )

        title_discrepancy = normalize_title_discrepancy(value["title_discrepancy"])
        title_result = dict(value)
        title_result.update({
            "matched_title": row["matched_title"],
            "matched_title_aliases": matched_title_aliases,
            "identifiers": identifiers,
        })
        if not isinstance(reference, Mapping) or title_discrepancy_matches(
            title_discrepancy, reference, title_result,
        ) is not True:
            raise ValueError("cached title discrepancy does not match current title inputs")
        row["title_discrepancy"] = title_discrepancy
    if coordinate_proof is not None:
        row[COORDINATE_IDENTITY_PROOF_FIELD] = coordinate_proof
        row["_coordinate_identity_proof_roles"] = coordinate_proof_roles
    return row


def _resolution_digest_payload(value: dict[str, Any]) -> Any:
    """Bind the cached identity, reuse-relevant metadata and proofs into cache freshness."""
    proof = value.get(COORDINATE_IDENTITY_PROOF_FIELD)
    if proof is None and isinstance(value.get("evidence_payload"), dict):
        proof = value["evidence_payload"].get(COORDINATE_IDENTITY_PROOF_FIELD)
    if proof is None:
        proof = value.get("_coordinate_identity_proof")
    digest_payload = {
        "evidence_payload": value["evidence_payload"],
        **{key: value.get(key) for key in (
            "identity", "identity_state", "resolution_basis", "resolved_identifier",
            "identifiers", "checked_at", "matched_title", "matched_authors",
            "matched_year", "matched_venue", "matched_volume", "matched_issue",
            "matched_page", "matched_publisher", "matched_url", "via", "retracted",
            "retraction_status", "retraction_checked_via",
        )},
    }
    if proof is not None:
        digest_payload[COORDINATE_IDENTITY_PROOF_FIELD] = proof
        digest_payload["coordinate_identity_proof_roles"] = list(
            value.get("_coordinate_identity_proof_roles") or (),
        )
    if value.get("title_discrepancy") is not None:
        digest_payload["title_discrepancy"] = value["title_discrepancy"]
    if value.get("matched_title_aliases"):
        digest_payload["matched_title_aliases"] = value["matched_title_aliases"]
    if value.get("selected_metadata_receipt") is not None:
        digest_payload["selected_metadata_receipt"] = value["selected_metadata_receipt"]
        digest_payload["selected_metadata_receipt_qualified"] = value.get(
            "_selected_metadata_receipt_qualified",
        )
    return digest_payload


def _replace_cached_selected_metadata_receipt(
    conn: sqlite3.Connection,
    work_id: str,
    value: object,
) -> None:
    receipt = validate_selected_metadata_receipt(value)
    if receipt is None:
        conn.execute(
            "DELETE FROM work_resolution_selected_metadata_receipts WHERE work_id=?",
            (work_id,),
        )
        return
    if conn.execute(
        "SELECT 1 FROM work_resolution_cache WHERE work_id=?", (work_id,),
    ).fetchone() is None:
        raise ValueError("selected metadata receipt has no cached resolution")
    projection = receipt["author_projection"]
    conn.execute(
        "DELETE FROM work_resolution_selected_metadata_receipts WHERE work_id=?",
        (work_id,),
    )
    conn.execute(
        "INSERT INTO work_resolution_selected_metadata_receipts VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            work_id, receipt["version"], receipt["provider"],
            receipt["record_identity"]["scheme"], receipt["record_identity"]["value"],
            receipt["selected_title"], projection["source_field"],
            int(projection["source_array_present"]), projection["source_item_count"],
            int(projection["projection_lossless"]), int(projection["order_preserved"]),
        ),
    )
    conn.executemany(
        "INSERT INTO work_resolution_selected_metadata_identifiers VALUES(?,?,?,?)",
        [
            (work_id, ordinal, item["scheme"], item["value"])
            for ordinal, item in enumerate(receipt["selected_identifiers"])
        ],
    )
    conn.executemany(
        "INSERT INTO work_resolution_selected_metadata_authors "
        "(work_id,ordinal,source_index,name,given,family,particle,suffix,literal,orcid) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        [
            (
                work_id, ordinal, source_index, item["name"], item.get("given"),
                item.get("family"), item.get("particle"), item.get("suffix"),
                item.get("literal"), item.get("orcid"),
            )
            for ordinal, (source_index, item) in enumerate(zip(
                projection["retained_source_indexes"], projection["records"],
            ))
        ],
    )
    conn.executemany(
        "INSERT INTO work_resolution_selected_metadata_venue_variants VALUES(?,?,?,?,?)",
        [
            (work_id, ordinal, item["metadata_field"], item["source_field"], item["value"])
            for ordinal, item in enumerate(receipt["venue_variants"])
        ],
    )


def _read_cached_selected_metadata_receipt(
    conn: sqlite3.Connection,
    work_id: str,
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT version,provider,record_scheme,record_value,selected_title,"
        "author_source_field,author_array_present,author_item_count,"
        "projection_lossless,order_preserved "
        "FROM work_resolution_selected_metadata_receipts WHERE work_id=?",
        (work_id,),
    ).fetchone()
    if row is None:
        return None
    version, provider, scheme, identity, title, source_field, present, count, lossless, ordered = row
    for flag in (present, lossless, ordered):
        if type(flag) is not int or flag not in (0, 1):
            raise ValueError("stored selected metadata receipt has invalid boolean flags")
    if (present == 0 and count is not None) or (
        present == 1 and (type(count) is not int or count < 0)
    ):
        raise ValueError("stored selected metadata receipt has invalid author count")
    identifiers = conn.execute(
        "SELECT ordinal,scheme,value FROM work_resolution_selected_metadata_identifiers "
        "WHERE work_id=? ORDER BY ordinal", (work_id,),
    ).fetchall()
    authors = conn.execute(
        "SELECT ordinal,source_index,name,given,family,particle,suffix,literal,orcid "
        "FROM work_resolution_selected_metadata_authors WHERE work_id=? ORDER BY ordinal",
        (work_id,),
    ).fetchall()
    venues = conn.execute(
        "SELECT ordinal,metadata_field,source_field,value "
        "FROM work_resolution_selected_metadata_venue_variants WHERE work_id=? ORDER BY ordinal",
        (work_id,),
    ).fetchall()
    for rows, label in ((identifiers, "identifier"), (authors, "author"), (venues, "venue")):
        if [item[0] for item in rows] != list(range(len(rows))):
            raise ValueError(f"stored selected metadata {label} ordinals are invalid")
    indexes = [item[1] for item in authors]
    if any(type(index) is not int or index < 0 for index in indexes):
        raise ValueError("stored selected metadata author indexes are invalid")
    result = {
        "version": version,
        "provider": provider,
        "record_identity": {"scheme": scheme, "value": identity},
        "selected_title": title,
        "selected_identifiers": [
            {"scheme": item[1], "value": item[2]} for item in identifiers
        ],
        "author_projection": {
            "source_field": source_field,
            "source_array_present": bool(present),
            "source_item_count": count,
            "retained_source_indexes": indexes,
            "projection_lossless": bool(lossless),
            "order_preserved": bool(ordered),
            "records": [],
        },
        "venue_variants": [
            {"metadata_field": item[1], "source_field": item[2], "value": item[3]}
            for item in venues
        ],
    }
    for item in authors:
        author = {"name": item[2]}
        for key, stored in zip(
            ("given", "family", "particle", "suffix", "literal", "orcid"), item[3:],
        ):
            if stored is not None:
                author[key] = stored
        result["author_projection"]["records"].append(author)
    return validate_selected_metadata_receipt(result)


_DIGEST_PENDING = "0" * 64

# Cached resolutions are reused only by the app version that wrote them. The
# stamp is one Library meta key, not a per-row column, because a column would
# need a content-store schema bump (v9 to v10) that archives every 2.1 Library
# on upgrade; this is a one-off for 3.0. Every write re-establishes the
# invariant that all cached resolutions come from the stamped version: a write
# from another version first clears the resolution cache (texts are kept),
# then stamps its own version, so alternating versions never reuse a foreign row.
RESOLUTION_CACHE_VERSION_KEY = "resolution_cache_app_version"


@functools.lru_cache(maxsize=8)
def _read_version_file(path: str) -> str:
    """Read the VERSION file once per path; a missing or empty file raises and is never cached."""
    try:
        version = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RuntimeError("Callimachus VERSION is unavailable") from exc
    if not version:
        raise RuntimeError("Callimachus VERSION is empty")
    return version


def _app_version() -> str:
    return _read_version_file(str(Path(__file__).resolve().parents[3] / "VERSION"))


def _resolution_cache_version(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        "SELECT value FROM meta WHERE key = ?", (RESOLUTION_CACHE_VERSION_KEY,),
    ).fetchone()
    return None if row is None else row[0]


def _claim_resolution_cache(conn: sqlite3.Connection) -> None:
    """Inside the write transaction: drop another version's resolutions, then stamp this one."""
    version = _app_version()
    if _resolution_cache_version(conn) == version:
        return
    conn.execute("DELETE FROM work_resolution_cache")
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (RESOLUTION_CACHE_VERSION_KEY, version),
    )


def _write_resolution(
    conn: sqlite3.Connection,
    work_id: str,
    value: dict[str, Any],
    *,
    reference: Mapping[str, Any] | None = None,
) -> None:
    _claim_resolution_cache(conn)
    conn.execute("DELETE FROM work_resolution_cache WHERE work_id=?", (work_id,))
    fields = (
        "identity_state", "identity_scheme", "identity_value", "identity_class", "resolution_basis",
        "resolved_identifier_type", "resolved_identifier_value", "resolved_identifier_via", "checked_at",
        "matched_title", "matched_year", "matched_venue", "matched_volume", "matched_issue", "matched_page",
        "matched_publisher", "matched_url", "via", "retracted", "retraction_status", "retraction_checked_via",
        "oa_status", "fulltext_exists", "evidence_via", "evidence_abstract", "evidence_work_type", "availability_status",
        "availability_scope", "availability_observed_by", "evidence_sha256",
        "coordinate_identity_proof_present", "title_discrepancy_present",
        "selected_metadata_receipt_qualified",
    )
    conn.execute(
        f"INSERT INTO work_resolution_cache(work_id,{','.join(fields)},updated_at) VALUES({','.join('?' for _ in range(len(fields)+2))})",
        (
            work_id,
            *(
                int(value.get(COORDINATE_IDENTITY_PROOF_FIELD) is not None)
                if field == "coordinate_identity_proof_present"
                else int(value.get("title_discrepancy") is not None)
                if field == "title_discrepancy_present"
                else int(value["_selected_metadata_receipt_qualified"])
                if field == "selected_metadata_receipt_qualified"
                else _DIGEST_PENDING
                if field == "evidence_sha256"
                else value[field]
                for field in fields
            ),
            content_store._now(),
        ),
    )
    for ordinal, author in enumerate(value["matched_authors"]):
        conn.execute(
            "INSERT INTO work_resolution_authors(work_id,ordinal,name,given,family,particle,suffix,literal,orcid) VALUES(?,?,?,?,?,?,?,?,?)",
            (work_id, ordinal, author["name"], author.get("given"), author.get("family"), author.get("particle"), author.get("suffix"), author.get("literal"), author.get("orcid")),
        )
    for ordinal, (scheme, identifier) in enumerate(sorted(value["identifiers"].items())):
        if scheme and identifier:
            conn.execute("INSERT INTO work_resolution_identifiers(work_id,ordinal,scheme,value) VALUES(?,?,?,?)", (work_id, ordinal, scheme, identifier))
    _replace_cached_selected_metadata_receipt(
        conn, work_id, value.get("selected_metadata_receipt"),
    )
    for ordinal, alias in enumerate(value.get("matched_title_aliases", ())):
        identifier = alias["identifier"]
        conn.execute(
            """INSERT INTO work_resolution_title_aliases(
                 work_id,ordinal,title,provider,provider_record_id,
                 identifier_scheme,identifier_value,source_field
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (
                work_id, ordinal, alias["title"], alias["provider"],
                alias["provider_record_id"], identifier["scheme"],
                identifier["value"], alias["source_field"],
            ),
        )
    replace_cached_title_discrepancy(
        conn, work_id, value.get("title_discrepancy"),
    )
    for link_kind, key in (("primary", "primary_links"), ("auxiliary", "auxiliary_links")):
        for ordinal, link in enumerate(value[key]):
            fields = (
                "url", "content_type", "intended_application", "availability", "site", "relation", "version", "content_version", "license", "title", "source",
                "discovered_via", "identity_title", "identity_year", "identity_provider", "identity_provider_record_id",
                "identity_source_confidence", "identity_canonical_host", "identity_document_relation",
            )
            conn.execute(
                f"INSERT INTO work_resolution_links(work_id,link_kind,ordinal,{','.join(fields)}) VALUES({','.join('?' for _ in range(len(fields)+3))})",
                (work_id, link_kind, ordinal, *(link.get(field) for field in fields)),
            )
            for author_ordinal, author in enumerate(link["authors"]):
                conn.execute(
                    "INSERT INTO work_resolution_link_authors(work_id,link_kind,link_ordinal,ordinal,name,given,family,particle,suffix,literal,orcid) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (work_id, link_kind, ordinal, author_ordinal, author["name"], author.get("given"), author.get("family"), author.get("particle"), author.get("suffix"), author.get("literal"), author.get("orcid")),
                )
            for scheme, identifier in sorted(link["identifiers"].items()):
                if scheme and identifier:
                    conn.execute(
                        "INSERT INTO work_resolution_link_identifiers(work_id,link_kind,link_ordinal,scheme,value) VALUES(?,?,?,?,?)",
                        (work_id, link_kind, ordinal, scheme, identifier),
                    )

    replace_cached_coordinate_identity_proof(
        conn, work_id, value.get(COORDINATE_IDENTITY_PROOF_FIELD),
        value.get("_coordinate_identity_proof_roles", ()),
    )
    # The digest covers the persisted rows, so it is computed from their
    # read-back and replaces the placeholder the INSERT needed.
    persisted = _read_resolution(
        conn, work_id, verify_digest=False, reference=reference,
    )
    digest = hashlib.sha256(typed_canonical.encode(_resolution_digest_payload(persisted))).hexdigest()
    conn.execute("UPDATE work_resolution_cache SET evidence_sha256=? WHERE work_id=?", (digest, work_id))


def _read_resolution(
    conn: sqlite3.Connection,
    work_id: str,
    *,
    verify_digest: bool = True,
    reference: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM work_resolution_cache WHERE work_id=?", (work_id,)).fetchone()
    if row is None:
        return None
    receipt_qualified_value = row["selected_metadata_receipt_qualified"]
    if type(receipt_qualified_value) is not int or receipt_qualified_value not in (0, 1):
        raise ValueError("stored selected metadata receipt qualification flag is invalid")
    receipt_qualified = bool(receipt_qualified_value)
    authors = [dict(item) for item in conn.execute(
        "SELECT name,given,family,particle,suffix,literal,orcid FROM work_resolution_authors WHERE work_id=? ORDER BY ordinal", (work_id,)
    )]
    alias_rows = list(conn.execute(
        """SELECT ordinal,title,provider,provider_record_id,
                  identifier_scheme,identifier_value,source_field
           FROM work_resolution_title_aliases WHERE work_id=? ORDER BY ordinal""",
        (work_id,),
    ))
    identifier_rows = list(conn.execute(
        "SELECT ordinal,scheme,value FROM work_resolution_identifiers WHERE work_id=? ORDER BY ordinal",
        (work_id,),
    ))
    identifiers: dict[str, str] = {}
    if alias_rows and [item["ordinal"] for item in alias_rows] != list(range(len(alias_rows))):
        raise ValueError("stored title alias order is sparse")
    if alias_rows and [item["ordinal"] for item in identifier_rows] != list(range(len(identifier_rows))):
        raise ValueError("stored title alias binding identifier order is sparse")
    for item in identifier_rows:
        if alias_rows and (
            item["scheme"] in identifiers
            or not isinstance(item["scheme"], str)
            or not isinstance(item["value"], str)
            or not item["scheme"] or not item["value"]
            or item["scheme"].strip() != item["scheme"]
            or item["value"].strip() != item["value"]
            or item["scheme"].casefold() != item["scheme"]
            or "\x00" in item["scheme"] or "\x00" in item["value"]
        ):
            raise ValueError("stored title alias binding identifier is malformed")
        identifiers[item["scheme"]] = item["value"]
    links: dict[str, list[dict[str, Any]]] = {"primary": [], "auxiliary": []}
    link_fields = (
        "url", "content_type", "intended_application", "availability", "site", "relation", "version", "content_version", "license", "title", "source",
        "discovered_via", "identity_title", "identity_year", "identity_provider", "identity_provider_record_id",
        "identity_source_confidence", "identity_canonical_host", "identity_document_relation",
    )
    for item in conn.execute("SELECT * FROM work_resolution_links WHERE work_id=? ORDER BY link_kind,ordinal", (work_id,)):
        context = {key.removeprefix("identity_"): item[key] for key in link_fields if key.startswith("identity_") and key != "identity_canonical_host" and item[key] is not None}
        canonical_host = item["identity_canonical_host"]
        if canonical_host is not None:
            if type(canonical_host) is not int or canonical_host not in (0, 1):
                raise ValueError("stored resolution canonical_host is invalid")
            context["canonical_host"] = bool(canonical_host)
        link = {key: item[key] for key in link_fields if not key.startswith("identity_") and item[key] is not None}
        link["identity_context"] = context
        context_authors = [dict(author) for author in conn.execute(
            "SELECT name,given,family,particle,suffix,literal,orcid FROM work_resolution_link_authors WHERE work_id=? AND link_kind=? AND link_ordinal=? ORDER BY ordinal",
            (work_id, item["link_kind"], item["ordinal"]),
        )]
        if context_authors:
            context["authors"] = context_authors
        context_ids = {identifier["scheme"]: identifier["value"] for identifier in conn.execute(
            "SELECT scheme,value FROM work_resolution_link_identifiers WHERE work_id=? AND link_kind=? AND link_ordinal=? ORDER BY scheme",
            (work_id, item["link_kind"], item["ordinal"]),
        )}
        if context_ids:
            context["identifiers"] = context_ids
        links[item["link_kind"]].append(link)
    evidence = {
        "fulltext_links": links["primary"], "auxiliary_fulltext_links": links["auxiliary"],
        "oa_status": row["oa_status"],
        "fulltext_exists": (True if row["fulltext_exists"] == "true" else False if row["fulltext_exists"] == "false" else row["fulltext_exists"]),
        "via": row["evidence_via"],
        "abstract": row["evidence_abstract"], "matched_title": row["matched_title"],
        "work_type": row["evidence_work_type"],
    }
    if row["availability_status"] or row["availability_scope"] or row["availability_observed_by"]:
        evidence["fulltext_availability"] = {
            key: row[column] for key, column in (("status", "availability_status"), ("scope", "availability_scope"), ("observed_by", "availability_observed_by")) if row[column] is not None
        }
    result: dict[str, Any] = {
        "status": "resolved", "identity_state": row["identity_state"],
        "identity": {"scheme": row["identity_scheme"], "value": row["identity_value"], "is_strong": True, "class_": row["identity_class"]},
        "resolution_basis": row["resolution_basis"],
        "resolved_identifier": None if row["resolved_identifier_type"] is None else {
            "type": row["resolved_identifier_type"], "value": row["resolved_identifier_value"],
            "validated_via": row["resolved_identifier_via"],
        },
        "checked_at": row["checked_at"], "matched_title": row["matched_title"],
        "matched_authors": authors, "matched_year": row["matched_year"],
        "matched_venue": row["matched_venue"], "matched_volume": row["matched_volume"],
        "matched_issue": row["matched_issue"], "matched_page": row["matched_page"],
        "matched_publisher": row["matched_publisher"], "matched_url": row["matched_url"],
        "identifiers": identifiers, "via": row["via"], "retracted": bool(row["retracted"]),
        "retraction_status": row["retraction_status"], "retraction_checked_via": row["retraction_checked_via"],
        "evidence_payload": evidence,
        "_selected_metadata_receipt_qualified": receipt_qualified,
    }
    coordinate_proof, coordinate_proof_roles = read_cached_coordinate_identity_proof(
        conn,
        work_id,
        present=row["coordinate_identity_proof_present"],
        reference=reference,
        selected_identifier=result["resolved_identifier"],
    )
    if coordinate_proof is not None:
        from core.resolve.evidence.coordinate_identity import (
            coordinate_native_record_title_matches,
        )

        if not coordinate_native_record_title_matches(
            coordinate_proof, result.get("matched_title"),
        ):
            raise StaleCachedCoordinateIdentityProof(
                "cached canonical title differs from its native coordinate proof",
            )
        if "top" in coordinate_proof_roles:
            result[COORDINATE_IDENTITY_PROOF_FIELD] = coordinate_proof
        if "evidence_payload" in coordinate_proof_roles:
            evidence[COORDINATE_IDENTITY_PROOF_FIELD] = coordinate_proof
        result["_coordinate_identity_proof"] = coordinate_proof
        result["_coordinate_identity_proof_roles"] = coordinate_proof_roles
        result["_coordinate_identity_proof_replayed"] = True
    if alias_rows:
        aliases = [
            {
                "title": item["title"],
                "provider": item["provider"],
                "provider_record_id": item["provider_record_id"],
                "identifier": {
                    "scheme": item["identifier_scheme"],
                    "value": item["identifier_value"],
                },
                "source_field": item["source_field"],
            }
            for item in alias_rows
        ]
        from core.resolve.evidence.title_records import selected_title_aliases

        alias_result = dict(result)
        alias_result["matched_title_aliases"] = aliases
        evidence["matched_title_aliases"] = aliases
        alias_result["evidence_payload"] = evidence
        if selected_title_aliases({}, alias_result) != aliases:
            raise ValueError("stored title aliases are not in canonical order or shape")
        result["matched_title_aliases"] = aliases
    title_discrepancy = read_cached_title_discrepancy(
        conn, work_id, present=row["title_discrepancy_present"],
    )
    if title_discrepancy is not None:
        result["title_discrepancy"] = title_discrepancy
    selected_receipt = _read_cached_selected_metadata_receipt(conn, work_id)
    if selected_receipt is not None:
        result["selected_metadata_receipt"] = selected_receipt
        if receipt_qualified:
            projection = selected_receipt["author_projection"]
            candidate = dict(result)
            candidate["matched_author_records"] = [
                dict(author) for author in projection["records"]
            ]
            for variant in selected_receipt["venue_variants"]:
                current = candidate.get(variant["metadata_field"])
                if current is not None and current != variant["value"]:
                    break
                candidate[variant["metadata_field"]] = variant["value"]
            else:
                if selected_metadata_receipt_matches(candidate) is not None:
                    result["matched_author_records"] = [
                        dict(author) for author in projection["records"]
                    ]
                    for variant in selected_receipt["venue_variants"]:
                        result[variant["metadata_field"]] = variant["value"]
    elif receipt_qualified:
        raise ValueError("selected metadata receipt is marked qualified but is absent")
    observed_digest = hashlib.sha256(
        typed_canonical.encode(_resolution_digest_payload(result))
    ).hexdigest()
    if verify_digest and observed_digest != row["evidence_sha256"]:
        raise ValueError("stored resolution evidence digest mismatch")
    return result
