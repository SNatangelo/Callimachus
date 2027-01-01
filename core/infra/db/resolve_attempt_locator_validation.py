#!/usr/bin/env python3
# core/infra/db/resolve_attempt_locator_validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Generic article-locator certificate validation for Resolve attempts."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import urllib.parse
from typing import Any
from .resolve_attempt_fields import (
    GENERIC_ARTICLE_LOCATOR_CERTIFICATE_RULE_VERSION,
    GENERIC_ARTICLE_LOCATOR_REGISTERED_SCOPE_RULE_VERSION,
    GENERIC_ARTICLE_LOCATOR_SEARCH_RULE_VERSION,
    GENERIC_CERTIFICATE_FIELDS,
    GENERIC_NATIVE_RECORD_FIELDS,
    JsonDict,
)
from .resolve_attempt_values import (
    _text,
    _text_list,
)


def _generic_locator_certificate_error(detail: str) -> ValueError:
    return ValueError(f"resolve attempt generic article locator certificate {detail} is invalid")


def _generic_locator_digest(value: Any, label: str) -> str:
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise _generic_locator_certificate_error(label)
    return value


def _generic_locator_json_sha256(value: Any, label: str) -> str:
    try:
        serialized = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise _generic_locator_certificate_error(label) from exc
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _generic_locator_json_value(value: Any) -> bool:
    if value is None or type(value) in {str, bool, int}:
        return True
    if type(value) is float:
        return math.isfinite(value)
    if type(value) is list:
        return all(_generic_locator_json_value(item) for item in value)
    if type(value) is dict:
        return all(
            type(key) is str and _generic_locator_json_value(item)
            for key, item in value.items()
        )
    return False


def _generic_locator_span(value: Any, label: str, *, allow_empty: bool = False) -> list[int]:
    if (
        type(value) is not list
        or len(value) != 2
        or any(type(item) is not int for item in value)
        or value[0] < 0
        or (value[1] < value[0] if allow_empty else value[1] <= value[0])
    ):
        raise _generic_locator_certificate_error(label)
    return list(value)


def _validate_generic_native_record_snapshot(
    value: Any,
    label: str,
    *,
    require_certificate_record: bool = False,
    registered_scope: bool = False,
) -> JsonDict:
    if type(value) is not dict or not _generic_locator_json_value(value):
        raise _generic_locator_certificate_error(label)
    allowed = GENERIC_NATIVE_RECORD_FIELDS | ({"ISSN"} if registered_scope else set())
    if set(value) - allowed:
        raise _generic_locator_certificate_error(label)
    if not require_certificate_record:
        return copy.deepcopy(value)
    for key in ("DOI", "type", "volume"):
        if key in value:
            _text(value[key], f"{label}.{key}", nonempty=True)
    for key in ("title", "container-title"):
        if key in value:
            _text_list(value[key], f"{label}.{key}")
    for key in ("subtitle", "short-container-title"):
        if key in value and value[key] is not None:
            _text_list(value[key], f"{label}.{key}")
    for key in ("published-print", "published-online", "published", "issued"):
        if key in value and value[key] is not None and type(value[key]) is not dict:
            raise _generic_locator_certificate_error(f"{label}.{key}")
    for key in ("page", "article-number"):
        if key in value and value[key] is not None:
            _text(value[key], f"{label}.{key}")
    if registered_scope and "ISSN" in value:
        _text_list(value["ISSN"], f"{label}.ISSN")
    required = {"DOI", "type", "title", "author", "container-title", "volume"}
    if not required <= set(value) or value.get("type") != "journal-article":
        raise _generic_locator_certificate_error(label)
    if not any(type(value.get(key)) is dict for key in (
        "published-print", "published-online", "published", "issued",
    )):
        raise _generic_locator_certificate_error(f"{label}.publication_date")
    title = _text_list(value["title"], f"{label}.title")
    container = _text_list(value["container-title"], f"{label}.container-title")
    authors = value["author"]
    if (
        not title or not title[0].strip()
        or len(container) != 1 or not container[0].strip()
        or type(authors) is not list or not authors
        or type(authors[0]) is not dict
        or not _generic_locator_json_value(authors)
    ):
        raise _generic_locator_certificate_error(label)
    first_author = authors[0].get("family") or authors[0].get("name")
    _text(first_author, f"{label}.author.family", nonempty=True)
    _text(value["volume"], f"{label}.volume", nonempty=True)
    if registered_scope:
        if "ISSN" not in value or not value["ISSN"]:
            raise _generic_locator_certificate_error(f"{label}.ISSN")
    return copy.deepcopy(value)


def _validate_generic_locator_source(value: Any, raw_digest: str) -> JsonDict:
    required = {
        "author", "year", "container", "volume", "issue", "locator",
        "spans", "title_span", "source_titleless",
    }
    if type(value) is not dict or set(value) != required:
        raise _generic_locator_certificate_error("source field set")
    for key in ("author", "container", "volume", "locator"):
        _text(value[key], f"source.{key}", nonempty=True)
    _text(value["issue"], "source.issue", nullable=True)
    if (
        type(value["year"]) is not int
        or re.fullmatch(r"[0-9]{1,4}", value["volume"]) is None
        or re.fullmatch(r"[0-9]+", value["locator"]) is None
        or (value["issue"] is not None and re.fullmatch(r"[0-9]+", value["issue"]) is None)
        or type(value["source_titleless"]) is not bool
    ):
        raise _generic_locator_certificate_error("source")
    spans = value["spans"]
    expected_span_keys = {"container", "volume", "article_locator"}
    if value["issue"] is not None:
        expected_span_keys.add("issue")
    if type(spans) is not dict or set(spans) != expected_span_keys:
        raise _generic_locator_certificate_error("source.spans field set")
    for key, span in spans.items():
        _generic_locator_span(span, f"source.spans.{key}")
    _generic_locator_span(value["title_span"], "source.title_span", allow_empty=True)
    return copy.deepcopy(value)


def _validate_generic_locator_native_venue(
    value: Any, snapshot: JsonDict, raw_digest: str,
) -> JsonDict:
    if type(value) is not dict:
        raise _generic_locator_certificate_error("native_venue")
    primary_values = snapshot.get("container-title")
    short_values = snapshot.get("short-container-title")
    expected_short = (
        short_values[0].strip()
        if type(short_values) is list and len(short_values) == 1
        and type(short_values[0]) is str else None
    )
    _text(value.get("primary"), "native_venue.primary", nonempty=True)
    _text(value.get("short"), "native_venue.short", nullable=True)
    if (
        type(primary_values) is not list or len(primary_values) != 1
        or value["primary"] != primary_values[0].strip()
        or value["short"] != expected_short
    ):
        raise _generic_locator_certificate_error("native_venue binding")
    mode = value.get("mode")
    if mode == "literal":
        if set(value) != {"primary", "short", "mode", "alias"}:
            raise _generic_locator_certificate_error("native_venue literal field set")
        _text(value["alias"], "native_venue.alias")
        if value["alias"] and not value["short"]:
            raise _generic_locator_certificate_error("native_venue alias")
    elif mode == "ordered_primary_short":
        required = {
            "primary", "short", "mode", "rule", "raw_entry_sha256",
            "native_primary", "native_short",
        }
        if set(value) != required:
            raise _generic_locator_certificate_error("native_venue composition field set")
        if (
            value["rule"] != "ordered_native_primary_short_tokens_v1"
            or value["raw_entry_sha256"] != raw_digest
            or value["native_primary"] != value["primary"]
            or value["native_short"] != value["short"]
            or not value["short"]
        ):
            raise _generic_locator_certificate_error("native_venue composition")
    else:
        raise _generic_locator_certificate_error("native_venue mode")
    return copy.deepcopy(value)


def _registered_generic_locator_source_scope_query(source: JsonDict) -> JsonDict:
    return {
        "kind": "generic",
        "author": source["author"],
        "year": source["year"],
        "volume": source["volume"],
        "locator": source["locator"],
        "locator_kind": "article_locator",
        "bibliographic": "",
    }


def _generic_scope_record_projection(value: JsonDict) -> JsonDict:
    return {
        key: item for key, item in value.items()
        if key in GENERIC_NATIVE_RECORD_FIELDS
        and not (key == "subtitle" and item == [])
        and not (key == "subtitle" and item is None)
    }


def _validate_registered_generic_locator_search(
    value: Any,
    source: JsonDict,
    raw_digest: str,
    native_snapshot: JsonDict,
) -> JsonDict:
    required = {
        "rule_version", "source_scope", "query", "scopes", "selected_doi",
        "selected_native_record_snapshot", "selected_native_record_sha256",
        "direct_native_record_snapshot", "direct_native_record_sha256",
    }
    if type(value) is not dict or set(value) != required:
        raise _generic_locator_certificate_error("registered search field set")
    expected_query = _registered_generic_locator_source_scope_query(source)
    query = value["query"]
    if (
        value["rule_version"] != GENERIC_ARTICLE_LOCATOR_REGISTERED_SCOPE_RULE_VERSION
        or type(query) is not dict
        or set(query) != set(expected_query)
        or type(query.get("year")) is not int
        or any(type(query.get(key)) is not str for key in expected_query if key != "year")
        or query != expected_query
    ):
        raise _generic_locator_certificate_error("registered search query")

    scope = value["source_scope"]
    scope_fields = {
        "status", "registry", "registry_version", "record_id", "cited_venue",
        "canonical_title", "matched_alias", "match_basis", "snapshot_sha256",
        "issns", "source", "venue_witness",
    }
    if type(scope) is not dict or set(scope) != scope_fields:
        raise _generic_locator_certificate_error("registered source scope field set")
    for key in (
        "registry_version", "record_id", "cited_venue", "canonical_title",
        "matched_alias",
    ):
        _text(scope[key], f"registered source scope.{key}", nonempty=True)
    if (
        scope["status"] != "recognized"
        or scope["registry"] != "nlm-pubmed"
        or scope["match_basis"] not in {
            "canonical_title", "registered_alias", "registered_title_alias_composition",
        }
    ):
        raise _generic_locator_certificate_error("registered source scope identity")
    _generic_locator_digest(scope["snapshot_sha256"], "registered source scope snapshot_sha256")
    issns = _text_list(scope["issns"], "registered source scope.issns")
    if not issns or len(issns) != len(set(issns)):
        raise _generic_locator_certificate_error("registered source scope issns")
    scope_source = scope["source"]
    if type(scope_source) is not dict or set(scope_source) != {
        "raw_entry_sha256", "container_span", "container_value",
    }:
        raise _generic_locator_certificate_error("registered source scope source")
    if _generic_locator_digest(
        scope_source["raw_entry_sha256"], "registered source scope raw_entry_sha256",
    ) != raw_digest:
        raise _generic_locator_certificate_error("registered source scope raw_entry_sha256")
    _generic_locator_span(scope_source["container_span"], "registered source scope container_span")
    _text(scope_source["container_value"], "registered source scope container_value", nonempty=True)
    venue_witness = scope["venue_witness"]
    if type(venue_witness) is not dict or set(venue_witness) != {
        "mode", "canonical_title", "registered_alias",
    }:
        raise _generic_locator_certificate_error("registered source scope venue witness")
    if venue_witness["mode"] not in {
        "exact_registered_name", "ordered_canonical_registered_alias_tokens_v1",
    }:
        raise _generic_locator_certificate_error("registered source scope venue witness mode")
    for key in ("canonical_title", "registered_alias"):
        _text(venue_witness[key], f"registered source scope venue witness.{key}", nonempty=True)
    if venue_witness["canonical_title"] != scope["canonical_title"]:
        raise _generic_locator_certificate_error("registered source scope venue witness binding")

    scopes = value["scopes"]
    if type(scopes) is not list or len(scopes) != len(issns):
        raise _generic_locator_certificate_error("registered search scopes")
    for expected_issn, item in zip(issns, scopes):
        if type(item) is not dict or set(item) != {
            "issn", "request_url", "complete", "result_total", "records", "records_sha256",
        }:
            raise _generic_locator_certificate_error("registered search scope field set")
        _text(item["issn"], "registered search scope issn", nonempty=True)
        if item["issn"] != expected_issn or item["complete"] is not True:
            raise _generic_locator_certificate_error("registered search scope identity")
        expected_url = "https://api.crossref.org/journals/" + urllib.parse.quote(
            expected_issn, safe="",
        ) + "/works?" + urllib.parse.urlencode({
            "rows": "1000",
            "query.author": source["author"],
            "filter": (
                f"from-pub-date:{source['year']}-01-01,"
                f"until-pub-date:{source['year']}-12-31"
            ),
        })
        if item["request_url"] != expected_url:
            raise _generic_locator_certificate_error("registered search scope request_url")
        records = item["records"]
        total = item["result_total"]
        _generic_locator_digest(item["records_sha256"], "registered search scope records_sha256")
        if (
            type(records) is not list or type(total) is not int
            or total != len(records) or total > 1000
            or _generic_locator_json_sha256(records, "registered search scope records")
            != item["records_sha256"]
        ):
            raise _generic_locator_certificate_error("registered search scope records")
        for record in records:
            _validate_generic_native_record_snapshot(
                record, "registered search record", registered_scope=True,
            )

    selected = _validate_generic_native_record_snapshot(
        value["selected_native_record_snapshot"], "registered selected record",
        require_certificate_record=True, registered_scope=True,
    )
    direct = _validate_generic_native_record_snapshot(
        value["direct_native_record_snapshot"], "registered direct record",
        require_certificate_record=True, registered_scope=True,
    )
    selected_digest = _generic_locator_digest(
        value["selected_native_record_sha256"], "selected_native_record_sha256",
    )
    direct_digest = _generic_locator_digest(
        value["direct_native_record_sha256"], "direct_native_record_sha256",
    )
    selected_doi = _text(value["selected_doi"], "registered selected_doi", nonempty=True)
    if (
        _generic_locator_json_sha256(selected, "selected native record") != selected_digest
        or _generic_locator_json_sha256(direct, "direct native record") != direct_digest
        or selected != direct
        or selected["DOI"].strip().casefold() != selected_doi.casefold()
        or _generic_scope_record_projection(selected) != native_snapshot
    ):
        raise _generic_locator_certificate_error("registered selected record binding")
    return copy.deepcopy(value)


def _validate_generic_locator_search_evidence(
    value: Any,
    source: JsonDict,
    raw_digest: str,
    native_snapshot: JsonDict,
) -> JsonDict:
    if type(value) is not dict:
        raise _generic_locator_certificate_error("search_evidence")
    if "registered_source_scope" in value or "route" in value:
        required = {"rule_version", "route", "registered_source_scope"}
        if (
            set(value) != required
            or value["rule_version"] != GENERIC_ARTICLE_LOCATOR_SEARCH_RULE_VERSION
            or value["route"] != GENERIC_ARTICLE_LOCATOR_REGISTERED_SCOPE_RULE_VERSION
        ):
            raise _generic_locator_certificate_error("registered search_evidence field set")
        _validate_registered_generic_locator_search(
            value["registered_source_scope"], source, raw_digest, native_snapshot,
        )
        return copy.deepcopy(value)

    required = {
        "rule_version", "query", "request_url", "complete", "result_total",
        "records", "records_sha256",
    }
    if set(value) != required or value["rule_version"] != GENERIC_ARTICLE_LOCATOR_SEARCH_RULE_VERSION:
        raise _generic_locator_certificate_error("search_evidence field set")
    query = value["query"]
    expected_query = {
        "bibliographic": " ".join((
            str(source["year"]), source["container"], source["volume"], source["locator"],
        )),
        "author": source["author"],
        "year": source["year"],
    }
    if (
        type(query) is not dict
        or set(query) != set(expected_query)
        or type(query.get("year")) is not int
        or any(type(query.get(key)) is not str for key in expected_query if key != "year")
        or query != expected_query
    ):
        raise _generic_locator_certificate_error("search_evidence query")
    expected_url = "https://api.crossref.org/works?" + urllib.parse.urlencode({
        "query.bibliographic": expected_query["bibliographic"],
        "rows": "1000",
        "query.author": expected_query["author"],
        "filter": (
            f"from-pub-date:{source['year']}-01-01,"
            f"until-pub-date:{source['year']}-12-31"
        ),
    })
    if value["request_url"] != expected_url or value["complete"] is not True:
        raise _generic_locator_certificate_error("search_evidence request")
    records = value["records"]
    total = value["result_total"]
    record_digest = _generic_locator_digest(value["records_sha256"], "records_sha256")
    if (
        type(records) is not list or not records
        or type(total) is not int or total != len(records) or total > 1000
        or _generic_locator_json_sha256(records, "search_evidence records") != record_digest
    ):
        raise _generic_locator_certificate_error("search_evidence records")
    for record in records:
        _validate_generic_native_record_snapshot(record, "search record")
    if sum(record == native_snapshot for record in records) != 1:
        raise _generic_locator_certificate_error("search_evidence selected record")
    return copy.deepcopy(value)


def _validate_generic_article_locator_certificate(value: Any) -> JsonDict:
    if type(value) is not dict or set(value) - (GENERIC_CERTIFICATE_FIELDS | {"search_evidence"}) or not GENERIC_CERTIFICATE_FIELDS <= set(value):
        raise _generic_locator_certificate_error("field set")
    if value["rule_version"] != GENERIC_ARTICLE_LOCATOR_CERTIFICATE_RULE_VERSION:
        raise _generic_locator_certificate_error("rule_version")
    raw_digest = _generic_locator_digest(value["raw_entry_sha256"], "raw_entry_sha256")
    source = _validate_generic_locator_source(value["source"], raw_digest)
    native_snapshot = _validate_generic_native_record_snapshot(
        value["native_record_snapshot"], "native_record_snapshot",
        require_certificate_record=True,
    )
    snapshot_digest = _generic_locator_digest(
        value["native_record_sha256"], "native_record_sha256",
    )
    if _generic_locator_json_sha256(native_snapshot, "native_record_snapshot") != snapshot_digest:
        raise _generic_locator_certificate_error("native_record_sha256 binding")
    locator_field = value["native_locator_field"]
    if locator_field not in {"article-number", "page"}:
        raise _generic_locator_certificate_error("native_locator_field")
    locator_value = _text(value["native_locator_value"], "native_locator_value", nonempty=True)
    supplied = [
        key for key in ("article-number", "page")
        if native_snapshot.get(key) is not None and native_snapshot.get(key) != ""
    ]
    if (
        supplied != [locator_field]
        or native_snapshot.get(locator_field) != locator_value
        or (locator_field == "article-number" and locator_value != source["locator"])
    ):
        raise _generic_locator_certificate_error("native locator binding")
    if locator_field == "page":
        match = re.fullmatch(r"([0-9]+)\s*[-‐‑‒–—−]\s*([0-9]+)", locator_value)
        if (
            match is None or match.group(1) != source["locator"]
            or int(match.group(2)) < int(match.group(1))
        ):
            raise _generic_locator_certificate_error("native page range")
    _validate_generic_locator_native_venue(value["native_venue"], native_snapshot, raw_digest)
    if "search_evidence" in value:
        _validate_generic_locator_search_evidence(
            value["search_evidence"], source, raw_digest, native_snapshot,
        )
    return copy.deepcopy(value)


def _validate_generic_locator_venue_companion(
    value: Any, certificate: JsonDict,
) -> JsonDict:
    required = {"rule", "raw_entry_sha256", "native_primary", "native_short"}
    if type(value) is not dict or set(value) != required:
        raise _generic_locator_certificate_error("native venue companion field set")
    _text(value["rule"], "native venue companion.rule", nonempty=True)
    _generic_locator_digest(
        value["raw_entry_sha256"], "native venue companion.raw_entry_sha256",
    )
    _text(value["native_primary"], "native venue companion.native_primary", nonempty=True)
    _text(value["native_short"], "native venue companion.native_short", nonempty=True)

    native_venue = certificate["native_venue"]
    if (
        native_venue.get("mode") != "ordered_primary_short"
        or {key: native_venue.get(key) for key in required} != value
    ):
        raise _generic_locator_certificate_error("native venue companion binding")
    return copy.deepcopy(value)
