# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed, source-bound proof for a declared DOI and journal coordinates."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import urllib.parse
from typing import Any


_PROOF_FIELDS = frozenset({
    "version", "basis", "selected_identifier", "native_receipt",
    "parse_reader", "parse_version", "witnesses", "journal_authority",
})
_SELECTED_IDENTIFIER_FIELDS = frozenset({"type", "value", "validated_via"})
_NATIVE_RECEIPT_FIELDS = frozenset({
    "version", "requested_doi", "request_url", "http_status",
    "response_body", "response_sha256", "source_raw_sha256",
})
_JOURNAL_AUTHORITY_FIELDS = frozenset({
    "registry", "registry_version", "record_id", "canonical_title",
    "matched_alias", "snapshot_sha256", "registered_issns", "candidate_issns",
})
_WITNESS_FIELDS = frozenset({
    "role", "field", "rule", "value", "raw_start", "raw_end", "raw_value",
})
_COORDINATE_WITNESS_FIELDS = frozenset({
    "coordinate_kind", "coordinate_raw_value", "coordinate_normalized_value",
    "coordinate_rule_id", "coordinate_extractor_version",
})
_ROLE_FIELDS = {
    "first_author": "first_author",
    "year": "year",
    "container": "journal",
    "volume": "volume",
    "issue": "issue",
    "locator": "pages",
}
_COORDINATE_KINDS = {
    "container": frozenset({"container"}),
    "volume": frozenset({"volume"}),
    "issue": frozenset({"issue"}),
    "locator": frozenset({
        "article_page_range", "article_locator", "article_number", "elocator",
    }),
}
_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$", re.IGNORECASE)
_HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CROSSREF_VALIDATION_PART_RE = re.compile(r"(?:^|[+:])crossref(?:$|[+:])", re.I)
_LEADING_LABEL_RE = re.compile(r"^\s*(?:\[\d{1,9}\]|\d{1,9}[.)])\s+")
_PUBLICATION_DATE_FIELDS = ("published-print", "published-online", "published", "issued")
_LOCATOR_KIND_BY_SOURCE = {
    "article_page_range": "page",
    "article_locator": "page",
    "article_number": "article-number",
    "elocator": "article-number",
}


def _doi_key(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    text = re.sub(
        r"^https?://(?:dx\.)?doi\.org/", "", text, flags=re.IGNORECASE,
    )
    text = re.sub(r"[.,;:'\"<>\]}]+$", "", text).strip()
    return text if _DOI_RE.fullmatch(text) else None


def _identifier(value: object) -> dict[str, str]:
    if type(value) is not dict or set(value) != _SELECTED_IDENTIFIER_FIELDS:
        raise ValueError("coordinate proof selected identifier is malformed")
    scheme = value.get("type")
    doi = _doi_key(value.get("value"))
    validated_via = value.get("validated_via")
    if (
        scheme != "doi"
        or doi is None
        or not isinstance(validated_via, str)
        or not validated_via.strip()
        or validated_via.strip() != validated_via
        or _CROSSREF_VALIDATION_PART_RE.search(validated_via) is None
    ):
        raise ValueError("coordinate proof selected identifier is unsupported")
    return {
        "type": "doi",
        "value": value["value"],
        "validated_via": validated_via,
    }


def _native_receipt(value: object) -> dict[str, Any]:
    if type(value) is not dict or set(value) != _NATIVE_RECEIPT_FIELDS:
        raise ValueError("coordinate proof native receipt is malformed")
    if (
        type(value.get("version")) is not int or value["version"] != 2
        or not isinstance(value.get("requested_doi"), str)
        or _doi_key(value["requested_doi"]) != value["requested_doi"]
        or type(value.get("http_status")) is not int
        or value["http_status"] != 200
        or not isinstance(value.get("request_url"), str)
        or not isinstance(value.get("response_body"), str)
        or not value["response_body"]
        or not isinstance(value.get("response_sha256"), str)
        or _HEX_SHA256_RE.fullmatch(value["response_sha256"]) is None
        or not isinstance(value.get("source_raw_sha256"), str)
        or _HEX_SHA256_RE.fullmatch(value["source_raw_sha256"]) is None
    ):
        raise ValueError("coordinate proof native receipt fields are invalid")
    expected_url = (
        "https://api.crossref.org/works/"
        + urllib.parse.quote(value["requested_doi"])
    )
    if value["request_url"] != expected_url:
        raise ValueError("coordinate proof native receipt URL is invalid")
    if hashlib.sha256(value["response_body"].encode("utf-8")).hexdigest() != value[
        "response_sha256"
    ]:
        raise ValueError("coordinate proof native response digest is invalid")
    # The response body is opaque signed-by-digest evidence. In particular, do
    # not NFC-normalize it as generic user text may be normalized elsewhere.
    return {
        "version": 2,
        "requested_doi": value["requested_doi"],
        "request_url": value["request_url"],
        "http_status": 200,
        "response_body": value["response_body"],
        "response_sha256": value["response_sha256"],
        "source_raw_sha256": value["source_raw_sha256"],
    }


def _normalize_journal_authority(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    if type(value) is not dict or set(value) != _JOURNAL_AUTHORITY_FIELDS:
        raise ValueError("coordinate proof journal authority is malformed")
    scalar_fields = (
        "registry", "registry_version", "record_id", "canonical_title",
        "matched_alias", "snapshot_sha256",
    )
    if any(
        not isinstance(value.get(key), str) or not value[key].strip()
        or value[key].strip() != value[key]
        for key in scalar_fields
    ):
        raise ValueError("coordinate proof journal authority fields are invalid")
    if (
        value["registry"] != "nlm-pubmed"
        or _HEX_SHA256_RE.fullmatch(value["snapshot_sha256"]) is None
    ):
        raise ValueError("coordinate proof journal authority is unsupported")
    registered = value.get("registered_issns")
    candidates = value.get("candidate_issns")
    if (
        type(registered) is not list or type(candidates) is not list
        or not registered or not candidates
    ):
        raise ValueError("coordinate proof journal authority ISSNs are invalid")
    normalize_issn = _normalize_issn
    for rows in (registered, candidates):
        if (
            any(
                not isinstance(item, str) or normalize_issn(item) != item
                for item in rows
            )
            or rows != sorted(set(rows))
        ):
            raise ValueError("coordinate proof journal authority ISSNs are not canonical")
    if not (set(registered) & set(candidates)):
        raise ValueError("coordinate proof journal authority has no ISSN intersection")
    return {
        **{key: value[key] for key in scalar_fields},
        "registered_issns": list(registered),
        "candidate_issns": list(candidates),
    }


def _witnesses(value: object) -> list[dict[str, Any]]:
    if type(value) is not list:
        raise ValueError("coordinate proof witnesses must be an ordered list")
    rows: list[dict[str, Any]] = []
    roles: list[str] = []
    for item in value:
        if type(item) is not dict:
            raise ValueError("coordinate proof witness is malformed")
        role = item.get("role")
        if role not in _ROLE_FIELDS:
            raise ValueError("coordinate proof witness role is unsupported")
        is_coordinate = role in _COORDINATE_KINDS
        expected_fields = _WITNESS_FIELDS | (
            _COORDINATE_WITNESS_FIELDS if is_coordinate else frozenset()
        )
        if set(item) != expected_fields:
            raise ValueError("coordinate proof witness fields are not closed")
        field = _ROLE_FIELDS[role]
        raw_start = item.get("raw_start")
        raw_end = item.get("raw_end")
        raw_value = item.get("raw_value")
        rule = item.get("rule")
        source_value = item.get("value")
        if (
            item.get("field") != field
            or not isinstance(rule, str) or not rule.strip()
            or not isinstance(raw_start, int) or isinstance(raw_start, bool)
            or not isinstance(raw_end, int) or isinstance(raw_end, bool)
            or raw_start < 0 or raw_end <= raw_start
            or not isinstance(raw_value, str) or not raw_value
            or (role == "year" and (
                not isinstance(source_value, int) or isinstance(source_value, bool)
            ))
            or (role != "year" and (
                not isinstance(source_value, str) or not source_value.strip()
            ))
        ):
            raise ValueError("coordinate proof witness source fields are invalid")
        row: dict[str, Any] = {
            "role": role,
            "field": field,
            "rule": rule,
            "value": source_value,
            "raw_start": raw_start,
            "raw_end": raw_end,
            "raw_value": raw_value,
        }
        if is_coordinate:
            kind = item.get("coordinate_kind")
            coordinate_raw = item.get("coordinate_raw_value")
            normalized = item.get("coordinate_normalized_value")
            rule_id = item.get("coordinate_rule_id")
            version = item.get("coordinate_extractor_version")
            if (
                kind not in _COORDINATE_KINDS[role]
                or coordinate_raw != raw_value
                or not isinstance(normalized, str) or not normalized.strip()
                or not isinstance(rule_id, str) or not rule_id.strip()
                or version != "cited-coordinates/v2"
            ):
                raise ValueError("coordinate proof witness coordinate fields are invalid")
            row.update({
                "coordinate_kind": kind,
                "coordinate_raw_value": coordinate_raw,
                "coordinate_normalized_value": normalized,
                "coordinate_rule_id": rule_id,
                "coordinate_extractor_version": version,
            })
        roles.append(role)
        rows.append(row)
    expected_role_order = ["first_author", "year", "container", "volume"]
    if "issue" in roles:
        expected_role_order.append("issue")
    expected_role_order.append("locator")
    if roles != expected_role_order:
        raise ValueError("coordinate proof witnesses are incomplete or unordered")
    spans = sorted((row["raw_start"], row["raw_end"]) for row in rows)
    if any(left_end > right_start for (_, left_end), (right_start, _) in zip(spans, spans[1:])):
        raise ValueError("coordinate proof witness spans overlap")
    return rows


def normalize_coordinate_identity_proof(value: object) -> dict[str, Any]:
    """Validate and return the closed, deterministically ordered proof shape."""
    if type(value) is not dict or set(value) != _PROOF_FIELDS:
        raise ValueError("coordinate identity proof is malformed")
    if type(value.get("version")) is not int or value["version"] != 1:
        raise ValueError("coordinate identity proof version is unsupported")
    if value.get("basis") != "declared_doi":
        raise ValueError("coordinate identity proof basis is unsupported")
    parse_reader = value.get("parse_reader")
    parse_version = value.get("parse_version")
    if (
        not isinstance(parse_reader, str) or not parse_reader.strip()
        or not isinstance(parse_version, str) or not parse_version.strip()
    ):
        raise ValueError("coordinate identity proof Parse provenance is invalid")
    return {
        "version": 1,
        "basis": "declared_doi",
        "selected_identifier": _identifier(value.get("selected_identifier")),
        "native_receipt": _native_receipt(value.get("native_receipt")),
        "parse_reader": parse_reader,
        "parse_version": parse_version,
        "witnesses": _witnesses(value.get("witnesses")),
        "journal_authority": _normalize_journal_authority(
            value.get("journal_authority"),
        ),
    }


def _normalize_issn(value: object) -> str | None:
    from core.resolve.journal_authority import normalize_issn

    return normalize_issn(value)


def _fold_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value).casefold()
    return " ".join("".join(
        char for char in decomposed
        if not unicodedata.combining(char) and (char.isalnum() or char.isspace())
    ).split())


def _actual_parse(reference: dict) -> tuple[str, dict[str, Any]] | None:
    raw = reference.get("raw_entry")
    supplied = reference.get("bibliographic_parse")
    if (
        not isinstance(raw, str) or not raw
        or raw != unicodedata.normalize("NFC", raw)
        or type(supplied) is not dict
        or supplied.get("status") != "parsed"
    ):
        return None
    try:
        from core.parse.reference_readers import get_registry, parse_entry, validate_parse

        if not validate_parse(supplied, raw):
            return None
        current = parse_entry(raw, include_generic=False)
        registry = {
            getattr(module, "NAME", None) or module.__name__.rsplit(".", 1)[-1]: module
            for module in get_registry()
        }
    except (ImportError, TypeError, ValueError):
        return None
    supplied_fields = supplied.get("fields")
    current_fields = current.get("fields") if type(current) is dict else None
    if (
        type(current) is not dict
        or current.get("status") != "parsed"
        or supplied.get("reader") != current.get("reader")
        or supplied.get("version") != current.get("version")
        or not isinstance(supplied_fields, dict)
        or not isinstance(current_fields, dict)
        or supplied.get("conflicts", []) != current.get("conflicts", [])
        or not current.get("reader")
        or any(supplied_fields.get(name) != fact for name, fact in current_fields.items())
    ):
        return None
    # _make_reference aligns its real structural Parse with the same
    # source-backed unique-literal DOI/URL/year values exposed by the reference.
    # Permit only those known additions, and verify their exact producer rule.
    extra_fields = set(supplied_fields) - set(current_fields)
    if not extra_fields <= {"doi", "url", "year"}:
        return None
    for name in extra_fields:
        fact = supplied_fields.get(name)
        spans = fact.get("spans") if type(fact) is dict else None
        value = fact.get("value") if type(fact) is dict else None
        if (
            type(fact) is not dict
            or fact.get("rule") != "common-extractor:unique-literal-value"
            or value != reference.get(name)
            or type(spans) is not list or len(spans) != 1
            or type(spans[0]) is not dict
        ):
            return None
        start, end, raw_value = (
            spans[0].get("start"), spans[0].get("end"),
            spans[0].get("raw_value"),
        )
        if (
            type(start) is not int or type(end) is not int
            or not 0 <= start < end <= len(raw)
            or not isinstance(raw_value, str) or raw[start:end] != raw_value
            or raw_value != str(value)
            or len(list(re.finditer(re.escape(str(value)), raw))) != 1
        ):
            return None
    readers = str(current["reader"]).split("+")
    if any(
        reader not in registry
        or getattr(registry[reader], "STRUCTURAL", False) is not True
        or getattr(registry[reader], "GENERIC", False) is True
        for reader in readers
    ):
        return None
    fields = current.get("fields")
    if not isinstance(fields, dict):
        return None
    supplied_doi = supplied_fields.get("doi")
    declared_doi = _doi_key(reference.get("doi"))
    parsed_doi = (
        _doi_key(supplied_doi.get("value"))
        if type(supplied_doi) is dict else None
    )
    if (
        type(supplied_doi) is not dict
        or declared_doi is None
        or parsed_doi is None
        or parsed_doi.casefold() != declared_doi.casefold()
    ):
        return None
    doi_spans = supplied_doi.get("spans")
    span_doi = (
        _doi_key(doi_spans[0].get("raw_value"))
        if type(doi_spans) is list and len(doi_spans) == 1
        and type(doi_spans[0]) is dict else None
    )
    if (
        type(doi_spans) is not list or len(doi_spans) != 1
        or type(doi_spans[0]) is not dict
        or not isinstance(doi_spans[0].get("raw_value"), str)
        or span_doi is None
        or span_doi.casefold() != declared_doi.casefold()
    ):
        return None
    return raw, supplied


def _parse_field_witness(raw: str, fields: dict, name: str) -> dict | None:
    field = fields.get(name)
    if type(field) is not dict:
        return None
    value = field.get("value")
    spans = field.get("spans")
    rule = field.get("rule")
    if (
        not isinstance(rule, str) or not rule.strip()
        or type(spans) is not list or len(spans) != 1
        or type(spans[0]) is not dict
    ):
        return None
    span = spans[0]
    start, end, raw_value = span.get("start"), span.get("end"), span.get("raw_value")
    if (
        type(start) is not int or type(end) is not int
        or not 0 <= start < end <= len(raw)
        or not isinstance(raw_value, str) or raw[start:end] != raw_value
        or (name == "year" and (
            type(value) is not int or isinstance(value, bool)
        ))
        or (name != "year" and (
            not isinstance(value, str) or not value.strip()
        ))
    ):
        return None
    return {
        "field": name,
        "rule": rule,
        "value": value,
        "raw_start": start,
        "raw_end": end,
        "raw_value": raw_value,
    }


def _coordinate_witness(
    reference: dict, raw: str, fields: dict, role: str, field_name: str,
    kind: str,
) -> dict | None:
    parse_fact = _parse_field_witness(raw, fields, field_name)
    if parse_fact is None:
        return None
    try:
        from core.parse.citation_coordinates import extract_cited_coordinates

        fresh = extract_cited_coordinates(
            raw,
            fields.get("title", {}).get("value")
            if isinstance(fields.get("title"), dict) else None,
        )
    except (ImportError, TypeError, ValueError):
        return None
    current_rows = reference.get("cited_coordinates")
    if type(current_rows) not in {list, tuple}:
        return None
    supplied = [
        row for row in current_rows
        if type(row) is dict and row.get("kind") == kind
    ]
    rebuilt = [
        row for row in fresh
        if type(row) is dict and row.get("kind") == kind
    ]
    if len(supplied) != 1 or len(rebuilt) != 1 or supplied[0] != rebuilt[0]:
        return None
    coordinate = supplied[0]
    spans = coordinate.get("spans")
    if (
        type(spans) is not list or len(spans) != 1
        or type(spans[0]) is not dict
        or spans[0].get("raw_start") != parse_fact["raw_start"]
        or spans[0].get("raw_end") != parse_fact["raw_end"]
        or coordinate.get("raw_value") != parse_fact["raw_value"]
        or not isinstance(coordinate.get("normalized_value"), str)
        or not coordinate["normalized_value"].strip()
        or not isinstance(coordinate.get("rule_id"), str)
        or not coordinate["rule_id"].strip()
        or coordinate.get("extractor_version") != "cited-coordinates/v2"
    ):
        return None
    return {
        "role": role,
        "field": field_name,
        "rule": parse_fact["rule"],
        "value": parse_fact["value"],
        "raw_start": parse_fact["raw_start"],
        "raw_end": parse_fact["raw_end"],
        "raw_value": parse_fact["raw_value"],
        "coordinate_kind": kind,
        "coordinate_raw_value": coordinate["raw_value"],
        "coordinate_normalized_value": coordinate["normalized_value"],
        "coordinate_rule_id": coordinate["rule_id"],
        "coordinate_extractor_version": coordinate["extractor_version"],
    }


def _coordinate_value(kind: str, value: object) -> str | None:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return None
    try:
        from core.resolve.matching.coordinates import _coordinate_comparison_value

        return _coordinate_comparison_value(kind, value)
    except (ImportError, TypeError, ValueError):
        return None


def _native_year(message: dict) -> int | None:
    for key in _PUBLICATION_DATE_FIELDS:
        publication = message.get(key)
        if not isinstance(publication, dict):
            continue
        parts = publication.get("date-parts")
        if not isinstance(parts, list) or not parts or not isinstance(parts[0], list) or not parts[0]:
            continue
        raw_year = parts[0][0]
        if type(raw_year) is int:
            year = raw_year
        elif isinstance(raw_year, str) and re.fullmatch(r"\d{4}", raw_year):
            year = int(raw_year)
        else:
            return None
        return year if 1800 <= year <= 2999 else None
    return None


def _message(receipt: dict) -> dict | None:
    try:
        payload = json.loads(receipt["response_body"])
    except (TypeError, ValueError):
        return None
    message = payload.get("message") if type(payload) is dict else None
    if (
        type(message) is not dict
        or message.get("type") != "journal-article"
        or _doi_key(message.get("DOI")) is None
        or _doi_key(message.get("DOI")).casefold()
        != receipt["requested_doi"].casefold()
    ):
        return None
    return message


def _native_issns(message: dict) -> list[str]:
    values = message.get("ISSN")
    if type(values) is not list:
        return []
    return sorted({
        normalized for item in values
        if (normalized := _normalize_issn(item)) is not None
    })


def _journal_authority(
    reference: dict, cited_container: str, native_container: str, message: dict,
) -> dict[str, Any] | None | bool:
    cited_key = _coordinate_value("container", cited_container)
    native_key = _coordinate_value("container", native_container)
    if cited_key is None or native_key is None:
        return False
    if cited_key == native_key:
        return None
    try:
        from core.resolve.journal_authority import (
            assess_local_journal, issns_for_record,
        )

        recognized = assess_local_journal(reference)
        if (
            type(recognized) is not dict
            or recognized.get("status") != "recognized"
            or recognized.get("registry") != "nlm-pubmed"
        ):
            return False
        registered = sorted(set(issns_for_record(recognized)))
        candidates = _native_issns(message)
        if not registered or not candidates or not (set(registered) & set(candidates)):
            return False

        native_coordinates = []
        for row in reference.get("cited_coordinates") or ():
            if type(row) is not dict:
                continue
            if row.get("kind") == "container":
                native_coordinates.append({
                    **row, "normalized_value": native_container,
                    "raw_value": native_container,
                })
            else:
                native_coordinates.append(row)
        native_recognized = assess_local_journal({
            **reference, "cited_coordinates": native_coordinates,
        })
        if (
            type(native_recognized) is dict
            and native_recognized.get("status") == "recognized"
            and native_recognized.get("record_id") != recognized.get("record_id")
        ):
            return False
        return {
            "registry": recognized["registry"],
            "registry_version": recognized["registry_version"],
            "record_id": recognized["record_id"],
            "canonical_title": recognized["canonical_title"],
            "matched_alias": recognized["matched_alias"],
            "snapshot_sha256": recognized["snapshot_sha256"],
            "registered_issns": registered,
            "candidate_issns": candidates,
        }
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        return False


def _build_proof(
    reference: object, *, selected_identifier: object,
    native_receipt: object,
) -> dict[str, Any] | None:
    if type(reference) is not dict:
        return None
    try:
        selected = _identifier(selected_identifier)
        receipt = _native_receipt(native_receipt)
    except (TypeError, ValueError):
        return None
    raw_and_parse = _actual_parse(reference)
    if raw_and_parse is None:
        return None
    raw, parsed = raw_and_parse
    source_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    declared_doi = _doi_key(reference.get("doi"))
    selected_doi = _doi_key(selected["value"])
    if (
        not declared_doi or selected_doi is None
        or declared_doi.casefold() != selected_doi.casefold()
        or declared_doi.casefold() != receipt["requested_doi"].casefold()
        or receipt["source_raw_sha256"] != source_hash
        or reference.get("source_type") not in {None, "unknown", "article"}
        or reference.get("source_kind") not in {None, "unknown", "article_like"}
    ):
        return None
    message = _message(receipt)
    if message is None:
        return None
    fields = parsed["fields"]
    role_fields = (
        ("first_author", "first_author"),
        ("year", "year"),
    )
    witnesses: list[dict[str, Any]] = []
    simple: dict[str, dict] = {}
    for role, field_name in role_fields:
        fact = _parse_field_witness(raw, fields, field_name)
        if fact is None:
            return None
        simple[role] = fact
        witnesses.append({
            "role": role, **fact,
        })
    for role, field_name, kind in (
        ("container", "journal", "container"),
        ("volume", "volume", "volume"),
    ):
        fact = _coordinate_witness(
            reference, raw, fields, role, field_name, kind,
        )
        if fact is None:
            return None
        simple[role] = fact
        witnesses.append(fact)
    issue_present = "issue" in fields
    if issue_present:
        issue = _coordinate_witness(
            reference, raw, fields, "issue", "issue", "issue",
        )
        if issue is None:
            return None
        simple["issue"] = issue
        witnesses.append(issue)
    locator_rows = [
        row for row in reference.get("cited_coordinates") or ()
        if type(row) is dict and row.get("kind") in _COORDINATE_KINDS["locator"]
    ]
    if len(locator_rows) != 1:
        return None
    locator_kind = locator_rows[0]["kind"]
    locator = _coordinate_witness(
        reference, raw, fields, "locator", "pages", locator_kind,
    )
    if locator is None:
        return None
    witnesses.append(locator)

    title_fields = fields.get("title")
    if type(title_fields) is not dict or not isinstance(title_fields.get("value"), str):
        return None
    excluded = []
    for name in ("title", "doi", "url"):
        field = fields.get(name)
        if type(field) is not dict:
            continue
        for span in field.get("spans") or ():
            if type(span) is dict:
                start, end = span.get("start"), span.get("end")
                if type(start) is int and type(end) is int:
                    excluded.append((start, end))
    first_author_start = simple["first_author"]["raw_start"]
    prefix = raw[:first_author_start]
    if prefix.strip() and _LEADING_LABEL_RE.fullmatch(prefix) is None:
        return None
    ordered_spans = sorted(
        (row["raw_start"], row["raw_end"]) for row in witnesses
    )
    if any(
        left_end > right_start
        for (_, left_end), (right_start, _) in zip(ordered_spans, ordered_spans[1:])
    ):
        return None
    if any(
        not (
            witness_end <= excluded_start or excluded_end <= witness_start
        )
        for witness_start, witness_end in ordered_spans
        for excluded_start, excluded_end in excluded
    ):
        return None

    author_rows = message.get("author")
    first_native_author = (
        author_rows[0] if type(author_rows) is list and author_rows
        and type(author_rows[0]) is dict else None
    )
    native_family = (
        first_native_author.get("family")
        if isinstance(first_native_author, dict) else None
    )
    if (
        not isinstance(native_family, str) or not native_family.strip()
        or _fold_name(simple["first_author"]["value"])
        != _fold_name(native_family)
        or _native_year(message) != simple["year"]["value"]
    ):
        return None

    native_containers = message.get("container-title")
    if type(native_containers) is not list:
        return None
    nonempty_containers = [
        value for value in native_containers
        if isinstance(value, str) and value.strip()
    ]
    if len(nonempty_containers) != 1:
        return None
    native_container = nonempty_containers[0]
    if _coordinate_value(
        "container", simple["container"]["value"],
    ) is None or _coordinate_value("container", native_container) is None:
        return None
    authority = _journal_authority(
        reference, simple["container"]["value"], native_container, message,
    )
    if authority is False:
        return None

    native_volume = message.get("volume")
    if (
        _coordinate_value("volume", simple["volume"]["value"]) is None
        or _coordinate_value("volume", native_volume) is None
        or _coordinate_value("volume", simple["volume"]["value"])
        != _coordinate_value("volume", native_volume)
    ):
        return None
    if issue_present:
        native_issue = message.get("issue")
        if (
            _coordinate_value("issue", simple.get("issue", {}).get("value")) is None
            or _coordinate_value("issue", native_issue) is None
            or _coordinate_value("issue", simple["issue"]["value"])
            != _coordinate_value("issue", native_issue)
        ):
            return None
    if not _native_locator_matches(locator_kind, locator["coordinate_normalized_value"], message):
        return None

    proof = {
        "version": 1,
        "basis": "declared_doi",
        "selected_identifier": selected,
        "native_receipt": receipt,
        "parse_reader": parsed["reader"],
        "parse_version": parsed["version"],
        "witnesses": witnesses,
        "journal_authority": authority,
    }
    try:
        return normalize_coordinate_identity_proof(proof)
    except (TypeError, ValueError):
        return None


def _native_locator_matches(kind: str, cited_value: str, message: dict) -> bool:
    from core.resolve.matching.coordinates import (
        _coordinate_comparison_value, _expand_abbreviated_page_range,
    )

    normalized_cited = _coordinate_comparison_value(kind, cited_value)
    article_number = message.get("article-number")
    page = message.get("page")
    if kind == "article_page_range":
        if not isinstance(page, str) or not page.strip():
            return False
        normalized_page = _coordinate_comparison_value(kind, page)
        if normalized_cited == normalized_page:
            return True
        cited_range = re.fullmatch(r"(\d+-\d+)", normalized_cited)
        extended_page = re.fullmatch(r"(\d+-\d+)\.e([1-9]\d*)", normalized_page)
        return bool(
            cited_range and extended_page
            and _expand_abbreviated_page_range(cited_range[1])
            == _expand_abbreviated_page_range(extended_page[1])
        )
    if kind == "article_locator":
        if not isinstance(page, str) or not page.strip():
            return False
        normalized_page = _coordinate_comparison_value(kind, page)
        if normalized_page == normalized_cited:
            return True
        return bool(
            re.fullmatch(r"\d+", normalized_cited)
            and re.fullmatch(rf"{re.escape(normalized_cited)}-\d+", normalized_page)
        )
    if kind == "article_number":
        return bool(
            isinstance(article_number, str) and article_number.strip()
            and normalized_cited
            == _coordinate_comparison_value(kind, article_number)
        )
    if kind == "elocator":
        selected = (
            article_number
            if isinstance(article_number, str) and article_number.strip()
            else page
        )
        return bool(
            isinstance(selected, str) and selected.strip()
            and normalized_cited == _coordinate_comparison_value(kind, selected)
        )
    return False


def build_declared_doi_coordinate_proof(
    reference: object, *, selected_identifier: object,
    native_receipt: object,
) -> dict[str, Any] | None:
    """Construct proof only from one current structural Parse and native DOI body."""
    return _build_proof(
        reference, selected_identifier=selected_identifier,
        native_receipt=native_receipt,
    )


def validate_declared_doi_coordinate_proof(
    value: object, reference: object, *, selected_identifier: object,
) -> bool:
    """Replay a closed proof against the current Parse, DOI and native receipt."""
    try:
        proof = normalize_coordinate_identity_proof(value)
        selected = _identifier(selected_identifier)
        if (
            proof["selected_identifier"]["type"] != selected["type"]
            or _doi_key(proof["selected_identifier"]["value"]).casefold()
            != _doi_key(selected["value"]).casefold()
        ):
            return False
        expected = _build_proof(
            reference,
            # The selected identity's aggregate validation label can differ
            # between a direct fresh result and a replayed/cache result. Both
            # labels must be valid Crossref provenance, but the retained proof
            # keeps the label from the original selected result.
            selected_identifier=proof["selected_identifier"],
            native_receipt=proof["native_receipt"],
        )
        return expected == proof
    except (TypeError, ValueError, KeyError):
        return False


def coordinate_native_record_title(value: object) -> str | None:
    """Derive the canonical title from a validated proof's native Crossref body.

    Callers must first replay the proof against the current reference and selected
    identifier. This helper only extracts the title carried by that closed native
    receipt; it never trusts the mutable Resolve ``matched_title`` projection.
    """
    try:
        proof = normalize_coordinate_identity_proof(value)
        message = _message(proof["native_receipt"])
        if message is None:
            return None
        from core.resolve.providers.crossref_metadata import _crossref_complete_title

        title = _crossref_complete_title(message)
        return title if isinstance(title, str) and title.strip() else None
    except (ImportError, TypeError, ValueError, KeyError):
        return None


def coordinate_native_record_title_matches(
    value: object, projected_title: object,
) -> bool:
    """Check a projected canonical title against its native record title."""
    native_title = coordinate_native_record_title(value)
    if native_title is None or not isinstance(projected_title, str):
        return False
    try:
        from core.resolve.providers.crossref_metadata import _titles_exactly_equivalent

        return _titles_exactly_equivalent(projected_title, native_title)
    except (ImportError, TypeError, ValueError):
        return False


__all__ = [
    "normalize_coordinate_identity_proof",
    "build_declared_doi_coordinate_proof",
    "validate_declared_doi_coordinate_proof",
    "coordinate_native_record_title",
    "coordinate_native_record_title_matches",
]
