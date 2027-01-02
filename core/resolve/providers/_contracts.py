# core/resolve/providers/_contracts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed capability contracts dispatched through the provider registry.

Issue attestation, coordinate occupancy, journal coverage, article lookups and
authoritative identifiers.  Registry lookups go through the package module
(``_registry``) at call time, so a name patched on ``core.resolve.providers``
is seen here exactly as before the split.  The package re-exports every name
defined here."""

from __future__ import annotations

from collections.abc import Mapping
import re
from types import ModuleType

from .. import providers as _registry
from ._results import _provider_label

try:
    from .. import provider_config
except ImportError:  # pragma: no cover - direct execution fallback
    from resolve import provider_config


_ISSUE_STATUSES = frozenset({"complete", "enumerated", "incomplete", "not_applicable"})
_ISSUE_TARGET_STATUSES = frozenset({"present", "absent", "inconclusive"})
_OCCUPANCY_STATUSES = frozenset({"resolved", "unverified", "unresolved", "ambiguous"})
_ARTICLE_LOOKUP_COMPLETIONS = frozenset({"complete", "partial", "incomplete"})


def _module_enabled(
    module: object, configured: Mapping | None = None, *, capability_name: str | None = None,
) -> bool:
    """Apply the provider setting to auxiliary capabilities as well."""
    settings = configured
    if settings is None:
        settings = provider_config.load().get("providers", {})
    if capability_name and capability_name in settings:
        return (settings.get(capability_name) or {}).get("enabled", True) is True
    names = (
        str(getattr(module, "NAME", "") or "").strip(),
        str(_registry.origin_name(module) or "").strip(),
    )
    for name in names:
        if name and name in settings:
            return (settings.get(name) or {}).get("enabled", True) is True
    return True


def _incomplete_issue_attestation(module: object, reason: str) -> dict:
    capability = getattr(module, "ISSUE_ATTESTATION", {})
    return {
        "provider": str(capability.get("provider") or _provider_label(module)),
        "rule_version": str(capability.get("rule_version") or "unknown"),
        "status": "incomplete", "reason": reason, "scope": None,
        "target_status": "inconclusive", "target_member_order": None,
        "cited_container": None, "cited_volume": None, "cited_issue": None,
        "journal_title": None, "completeness_basis": None,
        "members": [], "sources": [], "observations": [],
    }


def _normalize_issue_attestation(module: object, value: object) -> dict:
    """Validate the provider-neutral issue-attestation boundary.

    Invalid provider data is operationally incomplete evidence, never a closed
    world assertion.  The narrow canonical shape is deliberately independent
    of any publisher's HTML or API payload.
    """
    if not isinstance(value, Mapping):
        return _incomplete_issue_attestation(module, "invalid issue attestation result")
    out = dict(value)
    capability = getattr(module, "ISSUE_ATTESTATION", {})
    if out.get("provider") != capability.get("provider") or out.get("rule_version") != capability.get("rule_version"):
        return _incomplete_issue_attestation(module, "issue attestation identity is inconsistent")
    required = {
        "provider", "rule_version", "status", "reason", "scope", "target_status",
        "target_member_order", "cited_container", "cited_volume", "cited_issue",
        "journal_title", "completeness_basis", "members", "sources", "observations",
    }
    if set(out) != required or out["status"] not in _ISSUE_STATUSES or out["target_status"] not in _ISSUE_TARGET_STATUSES:
        return _incomplete_issue_attestation(module, "issue attestation shape is invalid")
    members = out["members"]
    sources = out["sources"]
    observations = out["observations"]
    if not isinstance(members, list) or not isinstance(sources, list) or not isinstance(observations, list):
        return _incomplete_issue_attestation(module, "issue attestation collections are invalid")
    member_keys = {
        "record_id", "title", "first_author", "year", "journal", "volume",
        "issue", "locator", "pmid", "pmcid", "doi", "url",
    }
    if any(not isinstance(item, Mapping) or set(item) != member_keys for item in members):
        return _incomplete_issue_attestation(module, "issue attestation member shape is invalid")
    text_fields = (
        "record_id", "title", "first_author", "journal", "volume", "issue",
        "locator", "pmid", "pmcid", "doi", "url",
    )
    if any(
        any(member[key] is not None and not isinstance(member[key], str) for key in text_fields)
        or not str(member["record_id"] or "").strip()
        or not str(member["title"] or "").strip()
        or (member["year"] is not None and type(member["year"]) is not int)
        for member in members
    ):
        return _incomplete_issue_attestation(module, "issue attestation member value is invalid")
    if len({member["record_id"] for member in members}) != len(members):
        return _incomplete_issue_attestation(module, "issue attestation member ids are duplicated")
    if any(
        not isinstance(item, Mapping)
        or set(item) != {"role", "url", "response_sha256"}
        or not isinstance(item["role"], str)
        or not item["role"].strip()
        or (item["url"] is not None and not isinstance(item["url"], str))
        or (
            item["response_sha256"] is not None
            and (
                not isinstance(item["response_sha256"], str)
                or re.fullmatch(r"[0-9a-f]{64}", item["response_sha256"]) is None
            )
        )
        for item in sources
    ):
        return _incomplete_issue_attestation(module, "issue attestation source shape is invalid")
    if any(
        not isinstance(item, Mapping)
        or set(item) != {"key", "value_type", "text_value", "integer_value"}
        or not isinstance(item["key"], str)
        or not item["key"].strip()
        or not (
            item["value_type"] == "text"
            and isinstance(item["text_value"], str)
            and item["integer_value"] is None
            or item["value_type"] == "integer"
            and type(item["integer_value"]) is int
            and item["text_value"] is None
        )
        for item in observations
    ):
        return _incomplete_issue_attestation(module, "issue attestation observation shape is invalid")
    if len({item["key"] for item in observations}) != len(observations):
        return _incomplete_issue_attestation(module, "issue attestation observation keys are duplicated")
    if not isinstance(out["reason"], str) or not out["reason"].strip():
        return _incomplete_issue_attestation(module, "issue attestation reason is invalid")
    for key in ("scope", "cited_container", "cited_volume", "cited_issue", "journal_title", "completeness_basis"):
        if out[key] is not None and not isinstance(out[key], str):
            return _incomplete_issue_attestation(module, f"issue attestation {key} is invalid")
    if out["status"] in {"complete", "enumerated"} and (
        out["scope"] != "issue"
        or not str(out["completeness_basis"] or "").strip()
        or not members
        or not sources
        or any(
            not str(source["url"] or "").strip()
            or source["response_sha256"] is None
            for source in sources
        )
    ):
        return _incomplete_issue_attestation(module, "materialized issue attestation is incomplete")
    if out["status"] in {"incomplete", "not_applicable"}:
        if out["target_status"] != "inconclusive" or out["target_member_order"] is not None or members:
            return _incomplete_issue_attestation(module, "incomplete issue attestation asserts closed-world evidence")
    if out["status"] == "enumerated" and out["target_status"] == "absent":
        return _incomplete_issue_attestation(module, "enumerated issue attestation cannot prove absence")
    if out["target_status"] == "present":
        order = out["target_member_order"]
        if type(order) is not int or not 0 <= order < len(members):
            return _incomplete_issue_attestation(module, "present issue target has no member")
    elif out["target_member_order"] is not None:
        return _incomplete_issue_attestation(module, "non-present issue target has a member")
    return out


def issue_attestation_capable() -> dict[str, ModuleType]:
    """Return issue adapters in deterministic provider-name order."""
    capable = {}
    for module in _registry.get_registry().values():
        capability = getattr(module, "ISSUE_ATTESTATION", None)
        if (isinstance(capability, Mapping)
                and set(capability) == {"provider", "rule_version"}
                and all(isinstance(capability[key], str) and capability[key] for key in capability)
                and callable(getattr(module, "supports_issue_attestation", None))
                and callable(getattr(module, "attest_issue", None))):
            capable[capability["provider"]] = module
    return {name: capable[name] for name in sorted(capable)}


def coordinate_occupancy_capable() -> dict[str, ModuleType]:
    """Return independently registered positive-coordinate adapters."""
    capable: dict[str, ModuleType] = {}
    for module in _registry.get_registry().values():
        capability = getattr(module, "COORDINATE_OCCUPANCY", None)
        if (
            isinstance(capability, Mapping)
            and set(capability) == {"provider", "rule_version"}
            and all(isinstance(capability[key], str) and capability[key] for key in capability)
            and callable(getattr(module, "supports_coordinate_occupancy", None))
            and callable(getattr(module, "occupy_coordinates", None))
        ):
            capable[capability["provider"]] = module
    return {name: capable[name] for name in sorted(capable)}


def coordinate_occupancy_via(value: object) -> bool:
    """Whether an attempt name belongs to a registered occupancy adapter."""
    return str(value or "") in coordinate_occupancy_capable()


def _inconclusive_coordinate_occupancy(module: object, reason: str) -> dict:
    capability = getattr(module, "COORDINATE_OCCUPANCY", {})
    return {
        "status": "unresolved", "via": str(capability.get("provider") or _provider_label(module)),
        "reason": reason,
    }


def _occupancy_identity_bases() -> frozenset[str]:
    try:
        from ..matching.coordinate_occupant import OCCUPANCY_IDENTITY_BASES
    except ImportError:  # direct execution
        from resolve.matching.coordinate_occupant import OCCUPANCY_IDENTITY_BASES
    return OCCUPANCY_IDENTITY_BASES


def _coordinate_finding_consistent(attempt: dict) -> bool:
    try:
        from ..matching.coordinate_occupant import coordinate_finding_consistent
    except ImportError:  # direct execution
        from resolve.matching.coordinate_occupant import coordinate_finding_consistent
    return coordinate_finding_consistent(attempt)


def _normalize_coordinate_occupancy(module: object, value: object) -> dict:
    """Reject malformed occupancy data as an operationally inconclusive attempt."""
    if not isinstance(value, Mapping):
        return _inconclusive_coordinate_occupancy(module, "invalid coordinate occupancy result")
    out = dict(value)
    capability = getattr(module, "COORDINATE_OCCUPANCY", {})
    allowed = {
        "status", "via", "reason", "matched_title", "matched_authors", "matched_year",
        "pmid", "doi", "resolution_basis", "existence_confidence", "metadata_match",
        "identity_basis", "coordinate_finding",
    }
    if (
        set(out) - allowed
        or ("coordinate_finding" in out and not _coordinate_finding_consistent(out))
        or (
            "identity_basis" in out
            and (out["identity_basis"] not in _occupancy_identity_bases()
                 or out.get("status") != "unverified")
        )
        or out.get("via") != capability.get("provider")
        or out.get("status") not in _OCCUPANCY_STATUSES
        or not isinstance(out.get("reason"), str)
        or not out["reason"].strip()
    ):
        return _inconclusive_coordinate_occupancy(module, "coordinate occupancy shape is invalid")
    if (
        (out.get("matched_title") is not None and not isinstance(out["matched_title"], str))
        or (out.get("matched_authors") is not None and (
            not isinstance(out["matched_authors"], list)
            or any(not isinstance(name, str) for name in out["matched_authors"])
        ))
        or (out.get("matched_year") is not None and type(out["matched_year"]) is not int)
        or (out.get("pmid") is not None and not isinstance(out["pmid"], str))
        or (out.get("doi") is not None and not isinstance(out["doi"], str))
        or (out.get("resolution_basis") is not None and not isinstance(out["resolution_basis"], str))
        or (out.get("existence_confidence") is not None and not isinstance(out["existence_confidence"], str))
        or (out.get("metadata_match") is not None and not isinstance(out["metadata_match"], Mapping))
    ):
        return _inconclusive_coordinate_occupancy(module, "coordinate occupancy evidence is invalid")
    if out["status"] == "resolved" and (
        not isinstance(out.get("matched_title"), str)
        or not out["matched_title"].strip()
        or not isinstance(out.get("metadata_match"), Mapping)
    ):
        return _inconclusive_coordinate_occupancy(module, "resolved coordinate occupancy lacks identity evidence")
    return out


def occupy_coordinates(ref: dict) -> list[dict]:
    """Run configured occupancy adapters; only a positive result can refute."""
    out = []
    configured = provider_config.load().get("providers", {})
    for _name, module in coordinate_occupancy_capable().items():
        capability = module.COORDINATE_OCCUPANCY
        if not _module_enabled(
            module, configured, capability_name=capability["provider"],
        ):
            continue
        try:
            if not module.supports_coordinate_occupancy(ref):
                continue
            value = module.occupy_coordinates(ref)
        except Exception as exc:
            value = _inconclusive_coordinate_occupancy(module, f"{type(exc).__name__}: {exc}")
        out.append(_normalize_coordinate_occupancy(module, value))
    return out


def article_lookup_capable() -> dict[str, ModuleType]:
    out = {}
    for module in _registry.get_registry().values():
        cap = getattr(module, "ARTICLE_LOOKUP", None)
        if (isinstance(cap, Mapping) and set(cap) == {"resolver", "rule_version"}
                and all(isinstance(cap[k], str) and cap[k].strip() for k in cap)
                and callable(getattr(module, "lookup_article", None))
                and callable(getattr(module, "supports_article_lookup", None))):
            out[cap["resolver"]] = module
    return {key: out[key] for key in sorted(out)}


def article_lookups(ref: dict, authority: dict) -> list[dict]:
    """Strict, provider-owned article lookup capability boundary."""
    out = []
    configured = provider_config.load().get("providers", {})
    for resolver, module in article_lookup_capable().items():
        cap = module.ARTICLE_LOOKUP
        if not _module_enabled(module, configured, capability_name=resolver):
            continue
        if not module.supports_article_lookup(ref, authority):
            continue
        try:
            value = module.lookup_article(ref, authority)
        except Exception as exc:
            value = {"resolver": resolver, "rule_version": cap["rule_version"], "query_contract": "invalid", "scope": "invalid", "completion": "incomplete", "match_status": "incomplete", "source_url": None, "http_status": None, "media_type": None, "body": None, "reason": f"{type(exc).__name__}: {exc}", "candidate": None}
        required = {"resolver", "rule_version", "query_contract", "scope", "completion", "match_status", "source_url", "http_status", "media_type", "body", "reason", "candidate"}
        valid = (isinstance(value, Mapping) and set(value) == required
                 and value.get("resolver") == resolver and value.get("rule_version") == cap["rule_version"]
                 and value.get("completion") in _ARTICLE_LOOKUP_COMPLETIONS
                 and value.get("match_status") in {"no_compatible_article", "compatible", "ambiguous", "incomplete"}
                 and all(isinstance(value.get(k), str) and value[k].strip() for k in ("query_contract", "scope", "reason"))
                 and (value.get("source_url") is None or isinstance(value.get("source_url"), str))
                 and (value.get("http_status") is None or type(value.get("http_status")) is int)
                 and (value.get("media_type") is None or isinstance(value.get("media_type"), str))
                 and (value.get("body") is None or isinstance(value.get("body"), str))
                 and (value.get("candidate") is None or isinstance(value.get("candidate"), dict)))
        if valid and value["completion"] == "complete":
            valid = (value["match_status"] == "no_compatible_article" and value["http_status"] == 200 and value["media_type"] == "text/plain" and isinstance(value["body"], str) and value["candidate"] is None)
        if valid and value["completion"] != "complete" and value["match_status"] == "no_compatible_article":
            valid = False
        if not valid:
            value = {"resolver": resolver, "rule_version": cap["rule_version"], "query_contract": "invalid", "scope": "invalid", "completion": "incomplete", "match_status": "incomplete", "source_url": None, "http_status": None, "media_type": None, "body": None, "reason": "invalid article lookup result", "candidate": None}
        out.append(dict(value))
    return out


def authoritative_identifier_capable() -> dict[str, ModuleType]:
    """Return narrow authoritative-identifier adapters by declared scheme."""
    capable: dict[str, ModuleType] = {}
    for module in _registry.get_registry().values():
        capability = getattr(module, "AUTHORITATIVE_IDENTIFIER", None)
        if not isinstance(capability, Mapping) or set(capability) != {"scheme", "supersedes"}:
            continue
        scheme = capability.get("scheme")
        supersedes = capability.get("supersedes")
        if (
            not isinstance(scheme, str)
            or not scheme
            or not isinstance(supersedes, tuple)
            or any(not isinstance(item, str) or not item for item in supersedes)
            or not callable(getattr(module, "supports", None))
            or not callable(getattr(module, "discover", None))
            or scheme in capable
        ):
            continue
        capable[scheme] = module
    return {name: capable[name] for name in sorted(capable)}


def authoritative_identifier_via(via: object) -> bool:
    value = str(via or "").strip().casefold()
    return any(
        value in {_registry._resolve_name(module).casefold(), _registry.origin_name(module).casefold()}
        for module in _registry.authoritative_identifier_capable().values()
    )


def superseded_identifier_schemes(module: object, ref: dict) -> tuple[str, ...]:
    """Return only schemes this concrete authority claim proves misparsed.

    The capability declaration is an upper bound. A provider may narrow it for
    one citation so an unrelated, independently declared identifier is still
    resolved and retained in the audit trail.
    """
    capability = getattr(module, "AUTHORITATIVE_IDENTIFIER", {})
    declared = capability.get("supersedes", ()) if isinstance(capability, Mapping) else ()
    hook = getattr(module, "superseded_identifier_schemes", None)
    if not callable(hook):
        return tuple(declared)
    try:
        selected = hook(ref)
    except Exception:
        return ()
    if (
        not isinstance(selected, tuple)
        or any(item not in declared for item in selected)
        or len(set(selected)) != len(selected)
    ):
        return ()
    return selected


def attest_issues(ref: dict) -> list[dict]:
    """Run every applicable issue adapter; failures become stored incompleteness."""
    out = []
    configured = provider_config.load().get("providers", {})
    for name, module in issue_attestation_capable().items():
        settings = configured.get(name) or {}
        if settings.get("enabled", True) is not True:
            continue
        try:
            if not module.supports_issue_attestation(ref):
                continue
            value = module.attest_issue(ref)
        except Exception as exc:  # fail closed at the registry boundary
            value = _incomplete_issue_attestation(module, f"{type(exc).__name__}: {exc}")
        value = _normalize_issue_attestation(module, value)
        # An edition of proceedings has no issue, so nothing stands beside it.
        if (value.get("status") == "complete" and value.get("target_status") == "absent"
                and value.get("cited_issue")):
            doubt = _doubt_from_issues_beside(module, ref)
            if doubt is not None:
                value = {**value, "target_status": "inconclusive", "reason": doubt}
        out.append(value)
    return out


def _doubt_from_issues_beside(module: ModuleType, ref: dict) -> str | None:
    """Why a work missing from the cited issue may still be a true one.

    The issue before or after holds it, a slip in the issue number, or could not be read.
    """
    coordinates = [item for item in ref.get("cited_coordinates") or () if isinstance(item, dict)]
    cited = next((str(item.get("normalized_value") or "") for item in coordinates if item.get("kind") == "issue"), "")
    if not cited.isdecimal():
        return None
    unread = None
    for number in (int(cited) - 1, int(cited) + 1):
        if number < 1:
            continue
        issue = str(number)
        beside = {**ref, "cited_coordinates": [
            {**item, "raw_value": issue, "normalized_value": issue} if item.get("kind") == "issue" else item
            for item in coordinates]}
        try:
            found = module.attest_issue(beside)
        except ValueError:  # the site shows no such issue
            continue
        except Exception:  # an address built from the numbers may answer 404 for an issue that exists
            found = {"status": "incomplete"}
        if not isinstance(found, dict):
            continue
        if found.get("target_status") == "present":
            return f"the cited work is in issue {issue}, not in the cited one"
        if found.get("status") == "incomplete":
            unread = f"issue {issue}, beside the cited one, could not be read"
    return unread
