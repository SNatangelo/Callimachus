# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed, identifier-bound title records shared across resolve and verify."""

from __future__ import annotations

import re
from typing import Any


_TITLE_ALIAS_FIELDS = frozenset({
    "title", "provider", "provider_record_id", "identifier", "source_field",
})
_TITLE_FIELD_RULES = {
    "crossref": re.compile(r"^(?:title|original-title|short-title)\[\d+\]$"),
    "pubmed": re.compile(r"^(?:ArticleTitle|VernacularTitle)$"),
    "europepmc": re.compile(r"^title$"),
    "openalex": re.compile(r"^title$"),
}
_TITLE_ALIAS_IDENTIFIER_SCHEMES = {
    "crossref": frozenset({"doi"}),
    "pubmed": frozenset({"doi", "pmid"}),
    "europepmc": frozenset({"doi", "pmid"}),
    "openalex": frozenset({"doi"}),
}
_DOI_VALUE = re.compile(r"^10\.\d{4,9}/\S+$", re.IGNORECASE)
_PMID_VALUE = re.compile(r"^\d+$")
_EUROPEPMC_RECORD_ID = re.compile(r"^(?:\d+|PMC\d+)$", re.IGNORECASE)
_OPENALEX_RECORD_ID = re.compile(r"^https://openalex\.org/W\d+$")
_RECOVERED_IDENTIFIER_ERROR_TAG = "verified_with_identifier_error"
_IDENTIFIER_ERROR_STATUSES = frozenset({"not_found", "identifier_mismatch"})


def _binding_value(scheme: str, value: str) -> str:
    normalized = " ".join(value.split())
    if scheme == "doi":
        import re

        normalized = re.sub(
            r"^https?://(?:dx\.)?doi\.org/", "", normalized,
            flags=re.IGNORECASE,
        )
    normalized = normalized.casefold()
    if scheme == "pmid":
        return normalized.lstrip("0") or "0"
    return normalized


def _valid_identifier_value(scheme: str, value: str) -> bool:
    if scheme == "doi":
        normalized = _binding_value("doi", value)
        return _DOI_VALUE.fullmatch(normalized) is not None
    if scheme == "pmid":
        return _PMID_VALUE.fullmatch(value) is not None and int(value) > 0
    return False


def _valid_native_record_id(provider: str, value: str) -> bool:
    if provider == "crossref":
        return _valid_identifier_value("doi", value)
    if provider == "pubmed":
        return _PMID_VALUE.fullmatch(value) is not None and int(value) > 0
    if provider == "europepmc":
        if _EUROPEPMC_RECORD_ID.fullmatch(value) is None:
            return False
        suffix = value[3:] if value.casefold().startswith("pmc") else value
        return int(suffix) > 0
    if provider == "openalex":
        if _OPENALEX_RECORD_ID.fullmatch(value) is None:
            return False
        return int(value.rsplit("W", 1)[1]) > 0
    return False


def normalize_title_aliases(value: Any) -> list[dict[str, Any]]:
    """Validate and deterministically deduplicate typed title alias rows.

    This function intentionally does no title matching and makes no claims that
    one alias belongs to a selected work. Callers must separately bind the rows
    to the selected validated identifier with :func:`validate_title_aliases`.
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("matched_title_aliases must be a list")

    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != _TITLE_ALIAS_FIELDS:
            raise ValueError("matched_title_aliases contains a malformed row")
        title = item.get("title")
        provider = item.get("provider")
        record_id = item.get("provider_record_id")
        source_field = item.get("source_field")
        identifier = item.get("identifier")
        if (
            not isinstance(title, str) or not title.strip() or "\x00" in title
            or not isinstance(provider, str) or not provider.strip()
            or provider.strip() != provider or provider.casefold() != provider
            or provider not in _TITLE_FIELD_RULES
            or not isinstance(record_id, str) or not record_id.strip()
            or record_id.strip() != record_id
            or not isinstance(source_field, str) or not source_field.strip()
            or source_field.strip() != source_field
            or _TITLE_FIELD_RULES[provider].fullmatch(source_field) is None
            or not isinstance(identifier, dict)
            or set(identifier) != {"scheme", "value"}
        ):
            raise ValueError("matched_title_aliases contains an invalid field")
        scheme = identifier.get("scheme")
        identifier_value = identifier.get("value")
        if (
            not isinstance(scheme, str) or not scheme.strip()
            or scheme.strip() != scheme or scheme.casefold() != scheme
            or not isinstance(identifier_value, str) or not identifier_value.strip()
            or "\x00" in identifier_value
            or identifier_value.strip() != identifier_value
            or scheme not in _TITLE_ALIAS_IDENTIFIER_SCHEMES[provider]
            or not _valid_identifier_value(scheme, identifier_value)
            or not _valid_native_record_id(provider, record_id)
        ):
            raise ValueError("matched_title_aliases contains an invalid identifier")
        normalized_title = " ".join(title.split())
        key = (
            normalized_title.casefold(), provider, record_id, scheme,
            _binding_value(scheme, identifier_value), source_field,
        )
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "title": normalized_title,
            "provider": provider,
            "provider_record_id": record_id,
            "identifier": {"scheme": scheme, "value": identifier_value},
            "source_field": source_field,
        })
    return rows


def validate_title_aliases(
    value: Any,
    selected_identifier: dict[str, Any] | None,
    *,
    provider_record_ids: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return aliases only when every row binds to the selected identifier.

    An absent selected identifier makes any non-empty alias set inadmissible.
    Mixed or malformed lists fail as a whole; callers must not retain a partial
    subset from a record with a foreign binding.
    """
    rows = normalize_title_aliases(value)
    if not rows:
        return []
    if not isinstance(selected_identifier, dict):
        raise ValueError("title aliases have no selected identifier binding")
    scheme = selected_identifier.get("scheme", selected_identifier.get("type"))
    selected_value = selected_identifier.get("value")
    if (
        not isinstance(scheme, str) or not scheme.strip()
        or not isinstance(selected_value, str) or not selected_value.strip()
    ):
        raise ValueError("selected title alias identifier is malformed")
    scheme = scheme.strip().casefold()
    if (
        scheme not in {"doi", "pmid"}
        or not _valid_identifier_value(scheme, selected_value)
    ):
        raise ValueError("selected title alias identifier is unsupported")
    selected_binding = _binding_value(scheme, selected_value)
    for row in rows:
        identifier = row["identifier"]
        if (
            identifier["scheme"] != scheme
            or _binding_value(scheme, identifier["value"]) != selected_binding
        ):
            raise ValueError("title alias does not bind to the selected identifier")
        if row["provider"] == "crossref":
            # A Crossref work's native record identifier is its DOI.
            if scheme != "doi" or _binding_value(
                "doi", row["provider_record_id"],
            ) != selected_binding:
                raise ValueError("Crossref title alias record is not the selected DOI")
        else:
            records = (provider_record_ids or {}).get(row["provider"])
            if isinstance(records, str):
                records = [records]
            if not isinstance(records, (list, tuple, set, frozenset)) or not any(
                isinstance(record_id, str)
                and _binding_value("record", record_id)
                == _binding_value("record", row["provider_record_id"])
                for record_id in records
            ):
                raise ValueError("title alias record is not in the selected work context")
            if (
                row["provider"] == "pubmed"
                and scheme == "pmid"
                and _binding_value("pmid", row["provider_record_id"])
                != _binding_value("pmid", identifier["value"])
            ):
                raise ValueError("PubMed PMID alias does not bind its native record")
            if (
                row["provider"] == "europepmc"
                and scheme == "pmid"
            ):
                record_id = row["provider_record_id"]
                if record_id.isdigit() and _binding_value("pmid", record_id) != selected_binding:
                    raise ValueError("Europe PMC PMID record is not the selected PMID")
                if record_id.casefold().startswith("pmc") and not any(
                    isinstance(record_id, str)
                    and record_id.isdigit()
                    and _binding_value("pmid", record_id)
                    == selected_binding
                    for record_id in records
                ):
                    raise ValueError("Europe PMC PMID alias lacks returned PMID proof")
    return rows


def title_alias_context_is_admissible(
    result: dict[str, Any], *, effective_status: str | None = None,
) -> bool:
    """Allow aliases for resolved records or explicit identifier-error recovery.

    Recovery preserves the hard Resolve status.  It can authorize only title
    records already bound to a supported, explicitly validated selected ID.
    ``effective_status`` lets Resolve's finalizer pass the local verdict when
    a raw provider result still says ``resolved`` after a title downgrade.
    """
    if not isinstance(result, dict):
        return False
    status_value = effective_status if effective_status is not None else result.get("status")
    status = status_value if isinstance(status_value, str) else ""
    if status == "resolved":
        return True
    if status not in _IDENTIFIER_ERROR_STATUSES:
        return False
    if not (
        result.get("identifier_error_recovered") is True
        or result.get("reference_status_tag") == _RECOVERED_IDENTIFIER_ERROR_TAG
    ):
        return False
    selected = result.get("resolved_identifier")
    if not isinstance(selected, dict):
        return False
    scheme = selected.get("type", selected.get("scheme"))
    value = selected.get("value")
    validated_via = selected.get("validated_via")
    if (
        not isinstance(scheme, str) or not isinstance(value, str)
        or not isinstance(validated_via, str) or not validated_via.strip()
    ):
        return False
    scheme = scheme.strip().casefold()
    if scheme not in {"doi", "pmid"}:
        return False
    try:
        return _valid_identifier_value(scheme, value)
    except (TypeError, ValueError, OverflowError):
        return False


def resolution_title_alias_context(
    reference: dict[str, Any],
    result: dict[str, Any],
) -> tuple[dict[str, str] | None, dict[str, list[str]]]:
    """Derive the selected identity and admitted native record IDs for aliases."""
    if not title_alias_context_is_admissible(result):
        return None, {}
    selected = result.get("resolved_identifier")
    selected_scheme = None
    selected_value = None
    if isinstance(selected, dict) and selected.get("validated_via"):
        selected_scheme = selected.get("type", selected.get("scheme"))
        selected_value = selected.get("value")
    if not isinstance(selected_scheme, str) or not isinstance(selected_value, str):
        via = str(result.get("via") or "").strip().casefold()
        # Explicit identifiers queried directly by their provider are an
        # independent selected-work binding even when that provider's legacy
        # result shape has no resolved_identifier summary.
        if via in {"crossref", "crossref+doi.org"}:
            selected_scheme, selected_value = "doi", reference.get("doi")
        elif via in {"pubmed", "pubmed_citation_match"}:
            selected_scheme = "pmid"
            selected_value = result.get("pmid")
            if not selected_value and via == "pubmed":
                selected_value = reference.get("pmid")
            elif not selected_value and isinstance(result.get("identifiers"), dict):
                # An admitted record without a DOI carries its PMID only here.
                selected_value = result["identifiers"].get("pmid")
        elif via == "europepmc":
            result_identifiers = result.get("identifiers")
            result_identifiers = (
                result_identifiers if isinstance(result_identifiers, dict) else {}
            )
            reference_doi = reference.get("doi")
            returned_doi = result_identifiers.get("doi") or result.get("doi")
            if (
                isinstance(reference_doi, str)
                and isinstance(returned_doi, str)
                and _binding_value("doi", reference_doi)
                == _binding_value("doi", returned_doi)
            ):
                selected_scheme, selected_value = "doi", reference_doi
            else:
                selected_scheme, selected_value = "pmid", reference.get("pmid")
        elif via == "openalex":
            selected_scheme, selected_value = "doi", reference.get("doi")
    if (
        not isinstance(selected_scheme, str) or not selected_scheme.strip()
        or not isinstance(selected_value, str) or not selected_value.strip()
    ):
        return None, {}
    selected_identifier = {
        "scheme": selected_scheme.strip().casefold(),
        "value": selected_value.strip(),
    }

    record_ids: dict[str, list[str]] = {}
    result_identifiers = result.get("identifiers")
    result_identifiers = result_identifiers if isinstance(result_identifiers, dict) else {}
    for provider, candidates in {
        "pubmed": (
            result_identifiers.get("pmid"), result.get("pmid"),
        ),
        "europepmc": (
            result_identifiers.get("pmid"), result_identifiers.get("pmcid"),
            result.get("pmid"), result.get("pmcid"),
        ),
        "openalex": (
            result_identifiers.get("openalex_id"),
        ),
    }.items():
        record_ids[provider] = [
            value.strip() for value in candidates
            if isinstance(value, str) and value.strip()
        ]
    via = str(result.get("via") or "").strip().casefold()
    if via in {"pubmed", "pubmed_citation_match"} and selected_identifier["scheme"] == "pmid":
        record_ids["pubmed"].append(selected_identifier["value"])
    return selected_identifier, record_ids


def selected_title_aliases(
    reference: dict[str, Any], result: dict[str, Any],
) -> list[dict[str, Any]]:
    """Validate a result's aliases against its selected identity and records."""
    selected_identifier, provider_record_ids = resolution_title_alias_context(
        reference, result,
    )
    return validate_title_aliases(
        result.get("matched_title_aliases"), selected_identifier,
        provider_record_ids=provider_record_ids,
    )
