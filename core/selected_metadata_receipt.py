# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed selected-record receipts for author and venue metadata projections.

This module is deliberately below ``core.resolve`` so database-first imports do
not execute the resolver package initializer.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any, Mapping


RECEIPT_VERSION = 1
_PROVIDERS = {
    "crossref", "europepmc", "pubmed", "openlibrary", "googlebooks",
    "openalex", "semantic_scholar", "arxiv", "pmlr", "datacite",
}
_IDENTIFIER_SCHEMES = {"doi", "pmid", "pmcid", "isbn", "url", "arxiv_id"}
_ARXIV_ID_VALUE = re.compile(
    r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})(?:v\d+)?",
    re.IGNORECASE,
)
_ARXIV_VERSIONED_ID = re.compile(r"(?P<base>.+)v(?P<version>[1-9]\d*)", re.IGNORECASE)
_AUTHOR_RECORD_FIELDS = {
    "name", "given", "family", "particle", "suffix", "literal", "orcid",
}
_VENUE_METADATA_FIELDS = {
    "matched_venue", "matched_journal_abbrev", "matched_booktitle",
}
_RECEIPT_KEYS = {
    "version", "provider", "record_identity", "selected_title",
    "selected_identifiers", "author_projection", "venue_variants",
}
_IDENTITY_KEYS = {"scheme", "value"}
_IDENTIFIER_KEYS = {"scheme", "value"}
_AUTHOR_PROJECTION_KEYS = {
    "source_field", "source_array_present", "source_item_count",
    "retained_source_indexes", "projection_lossless", "order_preserved",
    "records",
}
_VENUE_VARIANT_KEYS = {"metadata_field", "source_field", "value"}


def _text(value: Any, field: str, *, optional: bool = False) -> str | None:
    if optional and value is None:
        return None
    if type(value) is not str or not value.strip() or "\x00" in value:
        raise ValueError(f"invalid selected metadata receipt {field}")
    return value


def _identifier(value: Any, field: str) -> dict[str, str]:
    if type(value) is not dict or set(value) != _IDENTIFIER_KEYS:
        raise ValueError(f"invalid selected metadata receipt {field}")
    scheme = _text(value["scheme"], f"{field} scheme")
    identifier = _text(value["value"], f"{field} value")
    if scheme not in _IDENTIFIER_SCHEMES:
        raise ValueError(f"unsupported selected metadata receipt {field} scheme")
    return {"scheme": scheme, "value": identifier}


def _author_record(value: Any) -> dict[str, str]:
    if type(value) is not dict or set(value) - _AUTHOR_RECORD_FIELDS or "name" not in value:
        raise ValueError("invalid selected metadata receipt author record")
    record = {"name": _text(value["name"], "author name")}
    for field in sorted(_AUTHOR_RECORD_FIELDS - {"name"}):
        if field in value:
            record[field] = _text(value[field], f"author {field}")
    return record


def _identifier_key(scheme: str, value: str) -> str:
    text = value.strip()
    if scheme == "doi":
        for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
            if text.casefold().startswith(prefix):
                text = text[len(prefix):]
                break
        return text.casefold()
    if scheme == "pmid":
        text = text.removeprefix("PMID:").removeprefix("pmid:").strip()
        return text
    if scheme == "pmcid":
        return text.upper().removeprefix("PMC")
    if scheme == "isbn":
        return "".join(char for char in text.upper() if char.isdigit() or char == "X")
    return text


def _arxiv_receipt_is_source_bound(
    record_identity: Mapping[str, str],
    selected_identifiers: list[dict[str, str]],
    selected_title: str | None,
    author_projection: Mapping[str, Any],
) -> bool:
    """Require a complete byline bound to the selected Atom version and ID."""
    if record_identity.get("scheme") != "arxiv_id" or not selected_title:
        return False
    arxiv_ids = [item["value"] for item in selected_identifiers if item["scheme"] == "arxiv_id"]
    atom_urls = [item["value"] for item in selected_identifiers if item["scheme"] == "url"]
    if len(arxiv_ids) != 1 or len(atom_urls) != 1:
        return False
    record_id = record_identity["value"]
    if (
        _ARXIV_ID_VALUE.fullmatch(arxiv_ids[0]) is None
        or _ARXIV_ID_VALUE.fullmatch(record_id) is None
        or arxiv_ids[0].casefold() != record_id.casefold()
    ):
        return False

    try:
        parsed_url = urllib.parse.urlsplit(atom_urls[0])
    except ValueError:
        return False
    hostname = (parsed_url.hostname or "").casefold()
    if (
        parsed_url.scheme.casefold() not in {"http", "https"}
        or hostname not in {"arxiv.org", "export.arxiv.org"}
        or parsed_url.netloc.casefold() != hostname
        or parsed_url.query
        or parsed_url.fragment
        or parsed_url.username is not None
        or parsed_url.password is not None
        or not parsed_url.path.startswith("/abs/")
    ):
        return False
    atom_id = parsed_url.path[len("/abs/"):]
    versioned = _ARXIV_VERSIONED_ID.fullmatch(atom_id)
    if versioned is None or _ARXIV_ID_VALUE.fullmatch(atom_id) is None:
        return False
    record_versioned = _ARXIV_VERSIONED_ID.fullmatch(record_id)
    if versioned.group("base").casefold() != (
        record_versioned.group("base") if record_versioned else record_id
    ).casefold():
        return False
    if record_versioned and record_versioned.group("version") != versioned.group("version"):
        return False

    count = author_projection.get("source_item_count")
    records = author_projection.get("records")
    return bool(
        author_projection.get("source_field") == "atom:author"
        and author_projection.get("source_array_present") is True
        and type(count) is int
        and count > 0
        and type(records) is list
        and len(records) == count
        and author_projection.get("retained_source_indexes") == list(range(count))
        and author_projection.get("projection_lossless") is True
        and author_projection.get("order_preserved") is True
    )


def _provider_is_bound(provider: str, resolution: Mapping[str, Any]) -> bool:
    aliases = {
        "crossref": {"crossref", "crossref_metadata", "crossref+doi.org"},
        "europepmc": {"europepmc", "europepmc+pubmed", "pubmed+europepmc"},
        "pubmed": {
            "pubmed", "pubmed+europepmc", "europepmc+pubmed",
            "pubmed_citation_match",
        },
        "openlibrary": {"openlibrary"},
        "googlebooks": {"googlebooks"},
        "openalex": {"openalex_search"},
        "semantic_scholar": {"semantic_scholar", "semantic_scholar_search"},
        "arxiv": {"arxiv_search"},
        "pmlr": {"pmlr_search"},
        "datacite": {"datacite"},
    }
    via = resolution.get("via")
    if isinstance(via, str) and via.casefold() in aliases[provider]:
        return True
    if isinstance(via, str) and via.casefold().startswith("fetch_repair:"):
        evidence = resolution.get("evidence_profile")
        repair = evidence.get("fetch_repair") if isinstance(evidence, Mapping) else None
        original_via = repair.get("original_via") if isinstance(repair, Mapping) else None
        return isinstance(original_via, str) and original_via.casefold() in aliases[provider]
    return False


def _identity_claims(resolution: Mapping[str, Any]) -> list[dict[str, str]] | None:
    claims: list[dict[str, str]] = []
    identity = resolution.get("identity")
    if isinstance(identity, Mapping) and identity.get("is_strong") is True:
        scheme, value = identity.get("scheme"), identity.get("value")
        if isinstance(scheme, str) and isinstance(value, str):
            claims.append({"scheme": scheme.casefold(), "value": value})
    resolved = resolution.get("resolved_identifier")
    if isinstance(resolved, Mapping):
        scheme = resolved.get("scheme") or resolved.get("type")
        value = resolved.get("value")
        if (
            isinstance(scheme, str) and isinstance(value, str)
            and isinstance(resolved.get("validated_via"), str)
            and resolved["validated_via"].strip()
        ):
            claims.append({"scheme": scheme.casefold(), "value": value})
    if not claims:
        return None
    by_scheme: dict[str, set[str]] = {}
    for claim in claims:
        by_scheme.setdefault(claim["scheme"], set()).add(
            _identifier_key(claim["scheme"], claim["value"]),
        )
    if any(len(values) != 1 for values in by_scheme.values()):
        return None
    return claims


def _pmlr_landing_parts(value: Any) -> tuple[str, str] | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = urllib.parse.urlsplit(value)
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or parsed.netloc != "proceedings.mlr.press"
        or parsed.query
        or parsed.fragment
    ):
        return None
    match = re.fullmatch(
        r"/v([1-9][0-9]*)/([A-Za-z0-9][A-Za-z0-9._-]*)\.html", parsed.path,
    )
    return (match.group(1), match.group(2)) if match is not None else None


def _pmlr_link_context_is_consistent(
    link: Mapping[str, Any], slug: str, resolution: Mapping[str, Any],
    *, require_record_binding: bool = False,
) -> bool:
    if link.get("identity_context_conflict") is True:
        return False
    discovered_via = link.get("discovered_via")
    if discovered_via is not None and (
        not isinstance(discovered_via, str)
        or discovered_via.casefold() not in {"pmlr_search", "pmlr"}
    ):
        return False
    context = link.get("identity_context")
    if context is None:
        return not require_record_binding
    if not isinstance(context, Mapping):
        return False
    provider = context.get("provider")
    if provider is not None and (
        not isinstance(provider, str)
        or provider.casefold() not in {"pmlr_search", "pmlr"}
    ):
        return False
    if context.get("canonical_host") is not None and context.get("canonical_host") is not True:
        return False
    provider_record_id = context.get("provider_record_id")
    if provider_record_id is not None and provider_record_id != slug:
        return False
    context_title = context.get("title")
    if context_title is not None and context_title != resolution.get("matched_title"):
        return False
    profile = resolution.get("metadata_match")
    matched_year = resolution.get("matched_year")
    if matched_year is None and isinstance(profile, Mapping):
        matched_year = profile.get("matched_year")
    context_year = context.get("year")
    if context_year is not None and context_year != matched_year:
        return False
    context_authors = context.get("authors")
    if context_authors is not None and context_authors != resolution.get("matched_authors"):
        return False
    identifiers = context.get("identifiers")
    if (
        isinstance(identifiers, Mapping)
        and any(value is not None and value != "" for value in identifiers.values())
    ):
        return False
    if require_record_binding and (
        provider not in {"pmlr", "pmlr_search"}
        or context.get("provider_record_id") != slug
        or context.get("canonical_host") is not True
        or context_title != resolution.get("matched_title")
        or context_year is None or context_year != matched_year
        or context_authors != resolution.get("matched_authors")
    ):
        return False
    return True


def _pmlr_record_is_bound(
    receipt: Mapping[str, Any], resolution: Mapping[str, Any],
    *, companion: bool = False,
) -> bool:
    """Bind PMLR's optional author proof to the selected published HTML record."""
    identity = receipt["record_identity"]
    selected = receipt["selected_identifiers"]
    url = identity["value"]
    landing_parts = _pmlr_landing_parts(url)
    if (
        identity["scheme"] != "url"
        or selected != [{"scheme": "url", "value": url}]
        or landing_parts is None
        or receipt["author_projection"]["source_field"]
        != "citation_author+bibtex.author"
        or resolution.get("via") != "pmlr_search"
        or resolution.get("status") != "resolved"
    ):
        return False
    volume, slug = landing_parts

    native_identity = resolution.get("identity")
    if resolution.get("resolved_identifier") is not None:
        return False
    if companion:
        if native_identity is not None or resolution.get("record_id") != slug:
            return False
    elif (
        not isinstance(native_identity, Mapping)
        or native_identity.get("is_strong") is not False
        or native_identity.get("scheme") != "none"
        or native_identity.get("value") not in (None, "")
    ):
        return False

    raw_identifiers = resolution.get("identifiers")
    if isinstance(raw_identifiers, Mapping) and any(
        isinstance(scheme, str) and scheme.casefold() != "url"
        and value is not None and value != ""
        for scheme, value in raw_identifiers.items()
    ):
        return False
    if any(
        resolution.get(scheme) is not None and resolution.get(scheme) != ""
        for scheme in _IDENTIFIER_SCHEMES - {"url"}
    ) or _identity_claims(resolution) is not None:
        return False

    matched_volume = resolution.get("matched_volume")
    if type(matched_volume) is int:
        matched_volume = str(matched_volume)
    record_id = resolution.get("record_id")
    if matched_volume != volume or (record_id is not None and record_id != slug):
        return False

    links = resolution.get("fulltext_links")
    pmlr_landings = [
        link for link in links
        if isinstance(link, Mapping)
        and link.get("content_type") == "html"
        and link.get("content_version") == "published"
        and _pmlr_landing_parts(link.get("url")) is not None
    ] if isinstance(links, list) else []
    if len(pmlr_landings) != 1 or pmlr_landings[0].get("url") != url:
        return False
    if not _pmlr_link_context_is_consistent(
        pmlr_landings[0], slug, resolution, require_record_binding=record_id is None,
    ):
        return False

    projection = receipt["author_projection"]
    count = projection["source_item_count"]
    indexes = projection["retained_source_indexes"]
    records = projection["records"]
    names = [record["name"] for record in records]
    booktitle = resolution.get("matched_booktitle")
    if not isinstance(booktitle, str) or not booktitle.strip():
        return False
    expected_booktitle = [{
        "metadata_field": "matched_booktitle",
        "source_field": "bibtex.booktitle",
        "value": booktitle,
    }]
    return bool(
        projection["source_array_present"] is True
        and type(count) is int and count > 0
        and indexes == list(range(count))
        and projection["projection_lossless"] is True
        and projection["order_preserved"] is True
        and receipt["venue_variants"] == expected_booktitle
        and names
        and resolution.get("matched_authors") == names
        and resolution.get("matched_author_records") == records
    )


def _author_projection(value: Any) -> dict[str, Any]:
    if type(value) is not dict or set(value) != _AUTHOR_PROJECTION_KEYS:
        raise ValueError("invalid selected metadata receipt author projection")
    source_field = _text(value["source_field"], "author source field")
    array_present = value["source_array_present"]
    count = value["source_item_count"]
    indexes = value["retained_source_indexes"]
    records = value["records"]
    if type(array_present) is not bool:
        raise ValueError("invalid selected metadata receipt author array state")
    if array_present:
        if type(count) is not int or count < 0:
            raise ValueError("invalid selected metadata receipt source author count")
    elif count is not None:
        raise ValueError("absent author array has a source count")
    if type(indexes) is not list or any(type(index) is not int for index in indexes):
        raise ValueError("invalid selected metadata receipt source indexes")
    if type(records) is not list:
        raise ValueError("invalid selected metadata receipt projected authors")
    normalized_records = [_author_record(record) for record in records]
    if len(indexes) != len(normalized_records):
        raise ValueError("selected metadata receipt author indexes do not cover projected rows")
    if len(set(indexes)) != len(indexes):
        raise ValueError("selected metadata receipt repeats a source author index")
    if array_present and any(index < 0 or index >= count for index in indexes):
        raise ValueError("selected metadata receipt author index is outside its source array")
    if not array_present and (indexes or normalized_records):
        raise ValueError("absent author array has projected authors")

    lossless = bool(array_present and len(indexes) == count and set(indexes) == set(range(count)))
    order_preserved = bool(array_present and indexes == sorted(indexes))
    if (
        type(value["projection_lossless"]) is not bool
        or value["projection_lossless"] is not lossless
        or type(value["order_preserved"]) is not bool
        or value["order_preserved"] is not order_preserved
    ):
        raise ValueError("selected metadata receipt author quality contradicts retained indexes")
    return {
        "source_field": source_field,
        "source_array_present": array_present,
        "source_item_count": count,
        "retained_source_indexes": list(indexes),
        "projection_lossless": lossless,
        "order_preserved": order_preserved,
        "records": normalized_records,
    }


def _venue_variants(value: Any) -> list[dict[str, str]]:
    if type(value) is not list:
        raise ValueError("invalid selected metadata receipt venue variants")
    variants: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value:
        if type(item) is not dict or set(item) != _VENUE_VARIANT_KEYS:
            raise ValueError("invalid selected metadata receipt venue variant")
        metadata_field = _text(item["metadata_field"], "venue metadata field")
        source_field = _text(item["source_field"], "venue source field")
        text = _text(item["value"], "venue value")
        if metadata_field not in _VENUE_METADATA_FIELDS or metadata_field in seen:
            raise ValueError("invalid selected metadata receipt venue field")
        variants.append({
            "metadata_field": metadata_field,
            "source_field": source_field,
            "value": text,
        })
        seen.add(metadata_field)
    return variants


def validate_selected_metadata_receipt(value: Any) -> dict[str, Any] | None:
    """Validate and copy the closed receipt. Invalid non-null receipts fail closed."""
    if value is None:
        return None
    if type(value) is not dict or set(value) != _RECEIPT_KEYS:
        raise ValueError("invalid selected metadata receipt")
    if type(value["version"]) is not int or value["version"] != RECEIPT_VERSION:
        raise ValueError("unsupported selected metadata receipt version")
    provider = _text(value["provider"], "provider")
    if provider not in _PROVIDERS:
        raise ValueError("unsupported selected metadata receipt provider")
    record_identity = _identifier(value["record_identity"], "record identity")
    selected_title = _text(value["selected_title"], "selected title", optional=True)
    selected_identifiers_value = value["selected_identifiers"]
    if type(selected_identifiers_value) is not list:
        raise ValueError("invalid selected metadata receipt selected identifiers")
    selected_identifiers = [
        _identifier(item, "selected identifier") for item in selected_identifiers_value
    ]
    if not selected_identifiers:
        raise ValueError("selected metadata receipt requires selected identifiers")
    if len({item["scheme"] for item in selected_identifiers}) != len(selected_identifiers):
        raise ValueError("selected metadata receipt repeats an identifier scheme")
    if record_identity not in selected_identifiers:
        raise ValueError("record identity is absent from selected identifiers")
    author_projection = _author_projection(value["author_projection"])
    venue_variants = _venue_variants(value["venue_variants"])
    if provider == "arxiv" and not _arxiv_receipt_is_source_bound(
        record_identity, selected_identifiers, selected_title, author_projection,
    ):
        raise ValueError("invalid selected arXiv metadata receipt binding")
    return {
        "version": RECEIPT_VERSION,
        "provider": provider,
        "record_identity": record_identity,
        "selected_title": selected_title,
        "selected_identifiers": selected_identifiers,
        "author_projection": author_projection,
        "venue_variants": venue_variants,
    }


def build_selected_metadata_receipt(
    *,
    provider: str,
    record_identity: Mapping[str, str],
    selected_title: str | None,
    selected_identifiers: list[Mapping[str, str]],
    author_source_field: str,
    author_source_array_present: bool,
    author_source_item_count: int | None,
    retained_source_indexes: list[int],
    matched_author_records: list[Mapping[str, str]],
    venue_variants: list[Mapping[str, str]],
) -> dict[str, Any]:
    """Build a receipt and derive projection quality from source indexes."""
    indexes = list(retained_source_indexes)
    count = author_source_item_count
    lossless = bool(
        author_source_array_present
        and type(count) is int
        and count >= 0
        and len(indexes) == count
        and set(indexes) == set(range(count))
    )
    order_preserved = bool(author_source_array_present and indexes == sorted(indexes))
    return validate_selected_metadata_receipt({
        "version": RECEIPT_VERSION,
        "provider": provider,
        "record_identity": dict(record_identity),
        "selected_title": selected_title,
        "selected_identifiers": [dict(item) for item in selected_identifiers],
        "author_projection": {
            "source_field": author_source_field,
            "source_array_present": author_source_array_present,
            "source_item_count": count,
            "retained_source_indexes": indexes,
            "projection_lossless": lossless,
            "order_preserved": order_preserved,
            "records": [dict(item) for item in matched_author_records],
        },
        "venue_variants": [dict(item) for item in venue_variants],
    })


def selected_metadata_receipt_matches(resolution: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the receipt only when selected record and exact snapshots still agree."""
    return _metadata_receipt_matches(resolution)


def pmlr_companion_metadata_receipt_matches(candidate: Mapping[str, Any]) -> dict[str, Any] | None:
    """Bind a publisher receipt to its live PMLR candidate, before primary selection."""
    return _metadata_receipt_matches(candidate, pmlr_companion=True)


def _metadata_receipt_matches(
    resolution: Mapping[str, Any], *, pmlr_companion: bool = False,
) -> dict[str, Any] | None:
    try:
        receipt = validate_selected_metadata_receipt(
            resolution.get("selected_metadata_receipt"),
        )
    except (TypeError, ValueError):
        return None
    if receipt is None:
        return None
    provider = receipt["provider"]
    if pmlr_companion and provider != "pmlr":
        return None
    if not _provider_is_bound(provider, resolution):
        return None
    if receipt["selected_title"] != resolution.get("matched_title"):
        return None

    selected_identifiers: dict[str, str] = {}
    for selected in receipt["selected_identifiers"]:
        scheme = selected["scheme"]
        if scheme in selected_identifiers:
            return None
        selected_identifiers[scheme] = selected["value"]

    if provider == "pmlr":
        if not _pmlr_record_is_bound(receipt, resolution, companion=pmlr_companion):
            return None
        claims = []
    else:
        claims = _identity_claims(resolution)
        if claims is None:
            return None
        # Every winning identity must be part of the source-bound identifier set.
        # This permits cross-scheme binding only when the selected provider record
        # itself attested both identifiers.
        for claim in claims:
            selected = selected_identifiers.get(claim["scheme"])
            if (
                selected is None
                or _identifier_key(claim["scheme"], selected)
                != _identifier_key(claim["scheme"], claim["value"])
            ):
                return None

    current_identifiers: dict[str, set[str]] = {}
    raw_identifiers = resolution.get("identifiers")
    if isinstance(raw_identifiers, Mapping):
        for scheme, value in raw_identifiers.items():
            if isinstance(scheme, str) and isinstance(value, str):
                key = scheme.casefold()
                current_identifiers.setdefault(key, set()).add(_identifier_key(key, value))
    for scheme in _IDENTIFIER_SCHEMES - {"url"}:
        direct = resolution.get(scheme)
        if isinstance(direct, str):
            current_identifiers.setdefault(scheme, set()).add(_identifier_key(scheme, direct))
    for claim in claims:
        current_identifiers.setdefault(claim["scheme"], set()).add(
            _identifier_key(claim["scheme"], claim["value"]),
        )
    for scheme, values in current_identifiers.items():
        if len(values) > 1:
            return None
    for selected in receipt["selected_identifiers"]:
        observed_identifiers = current_identifiers.get(selected["scheme"], set())
        selected_key = _identifier_key(selected["scheme"], selected["value"])
        if observed_identifiers and selected_key not in observed_identifiers:
            return None
        if selected["scheme"] == "url":
            matched_url = resolution.get("matched_url")
            if matched_url is not None and matched_url != selected["value"]:
                return None

    author_projection = receipt["author_projection"]
    if author_projection["records"] != (resolution.get("matched_author_records") or []):
        return None
    for variant in receipt["venue_variants"]:
        observed = resolution.get(variant["metadata_field"])
        if variant["metadata_field"] == "matched_venue" and observed is None:
            observed = resolution.get("_library_venue")
        if observed != variant["value"]:
            return None
    return receipt
