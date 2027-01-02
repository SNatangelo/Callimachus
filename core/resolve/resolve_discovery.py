#!/usr/bin/env python3
# core/resolve/resolve_discovery.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Candidate discovery pipeline for one reference."""

import importlib
import re

try:
    from .providers.europepmc import (
        _discovered_doi_metadata_candidate as
        _europepmc_discovered_doi_metadata_candidate,
    )
    from . import providers as resolver_modules, policy as resolver_policy, http as _http
    from .books import _extract_book_title
    from .providers._arxiv.existence import arxiv_id_existence_check
    from .evidence import publisher_native as _publisher_native
    from .decision import _withhold_metadata_candidate_identity
    from .identifiers import _is_conference_type, _doi_authority_session
    from .matching.authors import _title_hit_contradicts_parsed_authors
    from .matching.titles import _article_like_resolution_candidate
    from .provider_attempts import _append_provider_attempt, _append_doi_authority_attempts
    from .evidence.fulltext_links import _result_doi
    from .identifier_trace import _resolved_identifier_summary
    from .doi_values import _normalized_declared_doi
    from .reference_status import _has_author
    from .metadata_alias_merge import _epmc_title_search_requires_crossref
    from .title_equivalence import (
        _adopt_preferred_metadata_candidate, _result_title_overlap,
        _promote_validated_identifier_once,
    )
    from .datacite_candidates import _datacite_validation_candidate
except ImportError:  # direct execution
    from resolve.providers.europepmc import (
        _discovered_doi_metadata_candidate as
        _europepmc_discovered_doi_metadata_candidate,
    )
    from resolve import providers as resolver_modules, policy as resolver_policy
    from resolve.books import _extract_book_title
    from resolve.providers._arxiv.existence import arxiv_id_existence_check
    _http = importlib.import_module('resolve.http')
    from resolve.evidence import publisher_native as _publisher_native
    from resolve.decision import _withhold_metadata_candidate_identity
    from resolve.identifiers import _is_conference_type, _doi_authority_session
    from resolve.matching.authors import _title_hit_contradicts_parsed_authors
    from resolve.matching.titles import _article_like_resolution_candidate
    from resolve.provider_attempts import _append_provider_attempt, _append_doi_authority_attempts
    from resolve.evidence.fulltext_links import _result_doi
    from resolve.identifier_trace import _resolved_identifier_summary
    from resolve.doi_values import _normalized_declared_doi
    from resolve.reference_status import _has_author
    from resolve.metadata_alias_merge import _epmc_title_search_requires_crossref
    from resolve.title_equivalence import (
        _adopt_preferred_metadata_candidate, _result_title_overlap,
        _promote_validated_identifier_once,
    )
    from resolve.datacite_candidates import _datacite_validation_candidate


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")

def _resolve_impl(ref: dict, *, discovery_only: bool = False) -> dict:
    # Normalize before any network access. DOI.org authority is checked below
    # before provider priming, Retraction Watch, or metadata discovery.
    doi = _normalized_declared_doi(ref)
    pmid = ref.get("pmid")
    isbn = ref.get("isbn")
    title = ref.get("title")
    url = ref.get("url")
    year = ref.get("year")
    raw_entry = ref.get("raw_entry")
    source_type = ref.get("source_type", "unknown")
    source_kind = ref.get("source_kind")
    article_candidate = _article_like_resolution_candidate(ref)

    attempts = []
    result = None

    # 0) Explicit non-DOI identifiers whose own authority adapter recognizes
    # the citation.  A provider may supersede a parser-derived scheme: JSTOR's
    # historic ``/stable/10.2307/...`` spelling, for example, is not a DOI even
    # though a generic DOI regex can extract it as one.
    superseded_schemes: set[str] = set()
    authoritative_modules: list[object] = []
    authoritative_results: list[dict] = []
    for module in resolver_modules.authoritative_identifier_capable().values():
        try:
            supported = module.supports(ref)
        except Exception as exc:
            attempts.append({
                "status": "unresolved",
                "via": getattr(module, "RESOLVE_NAME", None) or getattr(module, "NAME", None),
                "reason": f"authoritative identifier support check failed: {type(exc).__name__}",
            })
            continue
        if not supported:
            continue
        superseded_schemes.update(
            resolver_modules.superseded_identifier_schemes(module, ref)
        )
        authoritative_modules.append(module)

    doi_authority = None
    hard_doi_error = None
    if doi and "doi" not in superseded_schemes:
        doi_authority = _resolve_module()._doi_authority(doi, ref_id=ref.get("id"))
        _append_doi_authority_attempts(
            attempts, doi_authority, doi, via="doi.org",
        )
        if doi_authority.get("status") == "not_found":
            # An arXiv DOI is registered only after arXiv announces it: arXiv,
            # not doi.org, is the existence authority for it.
            arxiv_check = arxiv_id_existence_check(doi)
            # Not an arXiv DOI (no check): doi.org's not-found stands.
            arxiv_state = arxiv_check["state"] if arxiv_check else "absent"
            if arxiv_check:
                _append_provider_attempt(attempts, arxiv_check["attempt"])
            if arxiv_state == "exists":
                pass
            elif arxiv_state == "unknown":
                hard_doi_error = {
                    "status": "unresolved",
                    "via": "arxiv",
                    "reason": "DOI not found by DOI resolver; the arXiv id lookup was "
                              "inconclusive - NOT fabrication",
                }
            else:
                hard_doi_error = {
                    "status": "not_found",
                    "via": "doi.org",
                    "reason": doi_authority.get("reason") or "DOI not found by DOI resolver",
                    "_hard_identifier_error": True,
                }

    # Retraction Watch may make a network request while refreshing its cache;
    # keep it behind the DOI.org authority check for every declared DOI.
    _resolve_module()._rw.load(_http._CONTACT_EMAIL or "")

    for module in authoritative_modules:
        authoritative = _resolve_module()._call_registry_resolver(module, ref)
        if authoritative is None:
            authoritative = {
                "status": "unresolved",
                "via": getattr(module, "RESOLVE_NAME", None) or getattr(module, "NAME", None),
                "reason": "authoritative identifier adapter returned no result",
            }
        _append_provider_attempt(attempts, authoritative)
        authoritative_results.append(authoritative)

    resolved_authorities = [
        item for item in authoritative_results if item.get("status") == "resolved"
    ]
    authority_identities = {
        (
            str((item.get("resolved_identifier") or {}).get("type") or ""),
            str((item.get("resolved_identifier") or {}).get("value") or ""),
        )
        for item in resolved_authorities
    }
    if len(authority_identities) == 1:
        result = resolved_authorities[0]
    elif len(authority_identities) > 1:
        result = {
            "status": "unverified",
            "via": "authoritative_identifier_registry",
            "reason": "explicit authoritative identifiers resolve to different records",
            "resolution_basis": "identifier_conflict",
            "existence_confidence": "low",
        }
    elif authoritative_results:
        # Preserve one completed attempt as the current state. Subsequent
        # metadata/correction searches may still identify the intended work.
        result = authoritative_results[0]
    if result is None and hard_doi_error is not None:
        result = hard_doi_error

    # DOI.org is the authority check; Crossref is consulted afterward only for
    # independent metadata needed to bind the declared DOI to this work.
    if (
        doi and "doi" not in superseded_schemes
        and doi_authority is not None
        and doi_authority.get("status") != "not_found"
    ):
        authority_positive = doi_authority.get("status") == "resolved"
        agency = doi_authority.get("_registration_agency_observation")
        if not isinstance(agency, dict):
            session = _doi_authority_session.get()
            routed = session.routing_authority(doi) if session is not None else None
            agency = (
                routed.get("_registration_agency_observation")
                if isinstance(routed, dict) else None
            )
        if not isinstance(agency, dict):
            agency = {
                "status": "unresolved",
                "registration_agency": None,
                "reason": "registration-agency observation unavailable after DOI authority check",
            }
        registration_agency = (
            agency.get("registration_agency")
            if agency.get("status") == "resolved" else None
        )
        fallback_agency_unknown = registration_agency not in {"crossref", "datacite"}
        r = None
        if registration_agency != "datacite":
            r = _resolve_module()._crossref_resolver_module().resolve_doi(doi, ref=ref)
            _append_provider_attempt(attempts, r)
            # Keep exact DOI proof across fallback selection. A conflicting
            # title alone does not establish that an alternate edition differs.
            doi_context = r.get("_selected_crossref_title_context")
            if isinstance(doi_context, dict) and _resolve_module()._genuine_author_conflict(
                r.get("metadata_match"), title_equivalent=False,
            ):
                attempts[-1]["_declared_crossref_title_context"] = doi_context
            crossref_reason = str(r.get("reason") or "")
            crossref_transport_unavailable = r.get("status") == "unresolved" and (
                crossref_reason == "rate_limited (HTTP 429) - NOT fabrication"
                or re.fullmatch(r"HTTP (?:408|429|5\d\d)", crossref_reason)
                or re.fullmatch(
                    r"network: (?:HostCooldownExceeded|TimeoutError|URLError|"
                    r"ConnectionError|ConnectionResetError|ConnectionAbortedError|"
                    r"ConnectionRefusedError|RemoteDisconnected)",
                    crossref_reason,
                )
            )
            if r["status"] == "resolved":
                result = r
            elif authority_positive and (
                r["status"] == "not_found" or crossref_transport_unavailable
            ):
                # DOI.org confirms existence, while Crossref has no metadata
                # or could not be reached. Preserve the declared DOI result;
                # a completed metadata mismatch still follows its own gates.
                result = {
                    key: value for key, value in doi_authority.items()
                    if key not in {
                        "requested_doi", "request_url", "authority_method",
                        "registration_agency", "_registration_agency_observation",
                    }
                }
        if (
            registration_agency == "datacite"
            or (
                authority_positive and fallback_agency_unknown
                and isinstance(r, dict) and r.get("status") == "not_found"
            )
        ):
            datacite_module = _resolve_module()._resolver_registry().get("datacite_search")
            validate_doi = getattr(datacite_module, "validate_doi", None)
            if callable(validate_doi):
                native_validation = validate_doi(doi)
                datacite_result = _datacite_validation_candidate(
                    ref, doi, native_validation, attempts,
                )
                if isinstance(datacite_result, dict) and datacite_result.get("status") == "resolved":
                    result = datacite_result
                elif (
                    isinstance(result, dict)
                    and result.get("via") == "doi.org"
                    and fallback_agency_unknown
                    and isinstance(r, dict) and r.get("status") == "not_found"
                    and isinstance(native_validation, dict)
                    and native_validation.get("status") == "resolved"
                ):
                    # An exact DataCite record was returned but did not pass
                    # citation binding. Keep the Handle and failed metadata
                    # attempt in the audit trail; don't select Handle-only
                    # identity over completed contradictory metadata.
                    result = None
        if isinstance(r, dict) and r.get("status") == "resolved":
            # Crossref rarely flags abstract-only records, so a conference/proceedings
            # hit whose full-text existence is still "unknown" would otherwise be chased
            # as if a (paywalled) full text existed. Defer to Europe PMC, which exposes
            # the 'meeting abstract' pubType: if it can decide, adopt its determination.
            if (r["status"] == "resolved" and r.get("fulltext_exists") == "unknown"
                    and _is_conference_type(r.get("work_type"))):
                epmc = _resolve_module()._europepmc(pmid, doi, title, year)
                _append_provider_attempt(attempts, epmc)
                ft = epmc.get("fulltext_exists")
                if ft in (True, False):
                    result = dict(r)
                    result["fulltext_exists"] = ft
                    if epmc.get("oa_status") and epmc["oa_status"] != "unknown":
                        result["oa_status"] = epmc["oa_status"]
                    result["fulltext_exists_refined_by"] = "europepmc"

    # 1.5) Clinical-trial registry ids (NCT/ISRCTN/EudraCT) are strong identifiers.
    #      The cited registry page is usually a JS single-page app with no
    #      extractable text, so resolve the trial from the registry API instead.
    if result is None:
        ct_module = _resolve_module()._resolver_registry().get("clinical_trials_search")
        if ct_module is not None:
            ct = _resolve_module()._call_registry_resolver(ct_module, ref)
            if ct is not None:
                # A registry that failed or had no record is part of the audit too.
                _append_provider_attempt(attempts, ct)
                if ct.get("status") == "resolved":
                    result = ct

    # 2) PMID/DOI/title → Europe PMC (skipped for pure books: no PMIDs there).
    acl_module = _resolve_module()._acl_resolver_module()
    acl_host_match = getattr(acl_module, "_is_acl_anthology_url", None) if acl_module is not None else None
    if result is None and callable(acl_host_match) and acl_host_match(url):
        r = _resolve_module()._call_registry_resolver(acl_module, ref)
        if r is not None:
            _append_provider_attempt(attempts, r)
            if r["status"] == "resolved":
                result = r

    if result is None and (pmid or doi or (title and article_candidate)):
        r = _resolve_module()._europepmc(pmid, doi, title, year)
        _append_provider_attempt(attempts, r)
        if r["status"] == "resolved":
            # For title-only EPMC matches (no strong ID), verify the title actually
            # overlaps with the cited entry before accepting. EPMC full-text search can
            # return superficially similar titles that are different works.
            if not pmid and not doi:
                epmc_overlap = _resolve_module().title_overlap(r.get("matched_title"), raw_entry)
                if epmc_overlap is not None and epmc_overlap < 0.30:
                    # Weak title match — do NOT stop here; let Crossref try.
                    pass
                elif (year is not None and r.get("matched_year") is not None
                      and str(year) != str(r["matched_year"])):
                    # Year mismatch on a title-only EPMC hit — wrong paper.
                    pass
                elif _title_hit_contradicts_parsed_authors(ref, r):
                    # No parsed cited author is among the hit's authors: a
                    # real title under invented authors is another work.
                    pass
                else:
                    result = r
            else:
                result = r
        elif r["status"] == "unverified":
            # Title-only EPMC search returned nothing — weak signal, do NOT stop here.
            # Crossref bibliographic search has different coverage and may succeed.
            pass
        elif r["status"] == "_empty_strong":
            # Strong ID (PMID) with no EPMC match: EPMC is not exhaustive. If we have
            # a PMID, confirm on PubMed: absent => not_found; exists => resolved (no
            # abstract); network down => unverified (never accuse due to network).
            if pmid:
                ex = _resolve_module().pubmed_exists(pmid)
                pubmed_status = {
                    "exists": "resolved", "absent": "not_found", "unknown": "unresolved",
                }[ex]
                attempts.append({
                    "status": pubmed_status,
                    "via": "pubmed",
                    "reason": f"esummary: {ex}",
                })
                if ex == "absent":
                    result = {"status": "not_found", "via": "pubmed",
                              "reason": "PMID not found on PubMed (hard identifier error)"}
                elif ex == "exists":
                    result = {"status": "resolved", "via": "pubmed",
                              "reason": "PMID found on PubMed (not indexed in Europe PMC)"}
                else:
                    result = {"status": "unverified", "via": "pubmed",
                              "reason": "PMID unconfirmable (PubMed unreachable) — manual verification required"}
            else:
                # DOI only, already tried on Crossref without a conclusive result
                result = {"status": "unverified", "via": "europepmc",
                          "reason": "no match on Europe PMC; DOI non-conclusive"}

    # 3) ISBN / book title → OpenLibrary + Google Books (two-catalog corroboration).
    #    Runs when: no result yet AND (explicit ISBN present OR source_type is book).
    #    Well-formed ISBN absent from BOTH catalogs = hard identifier error (not_found).
    #    Title-only absent from both = unverified + existence_corroboration=
    #    'searched_not_found' (orange warning, never red).
    #
    #    NOTE: Crossref metadata search now runs for article_candidate even if url
    #    is present. The URL is kept as an additional fetch candidate, not a
    #    resolver substitute. This fixes unresolved article references that have
    #    publisher URLs but lack DOI identifiers. Risk: metadata search on WHO
    #    reports may find commentary instead of the report itself, mitigated by
    #    title overlap (>0.85) and author conflict checks below.
    # 2.5) An explicitly configured, local metadata accelerator may avoid a
    # remote Crossref search.  It has no authority over identity: its DOI is
    # independently validated before its result is retained.
    if result is None and article_candidate and not url:
        for module in resolver_policy.local_accelerator_modules(
            attempts,
            load_order=_resolve_module()._load_fallback_order,
            registry=_resolve_module()._resolver_registry,
        ):
            r = _resolve_module()._call_registry_resolver(module, ref)
            if r is None:
                continue
            _append_provider_attempt(attempts, r)
            candidate = _resolve_module()._promote_validated_identifier(ref, r, attempts)
            identifier = _resolved_identifier_summary(candidate)
            if (
                candidate is not None
                and candidate.get("status") == "resolved"
                and identifier is not None
                and identifier.get("type") == "doi"
            ):
                # Crossref confirms the DOI, not biblio-glutton's optional
                # DOI-to-PubMed mappings.  Keep PMID/PMCID audit-only in the
                # provider attempt until an exact authority validates them.
                confirmed_doi = _resolve_module()._normalize_doi_value(identifier.get("value"))
                if confirmed_doi:
                    candidate = dict(candidate)
                    candidate["identifiers"] = {"doi": confirmed_doi}
                result = candidate
                break

    book_metadata_candidate = (
        source_type == "book"
        and source_kind in {"book_like", "chapter_like"}
        and not isbn
        and bool(_extract_book_title(ref))
    )
    article_metadata_candidate = bool(
        article_candidate
        and (source_type == "article" or _resolve_module()._article_title_candidate(ref))
    )
    continue_crossref_after_epmc = bool(
        article_metadata_candidate
        and _epmc_title_search_requires_crossref(ref, result, attempts)
    )
    epmc_identity_locked_after_validation = False
    if continue_crossref_after_epmc and _result_doi(result):
        # Keep the continuation decision latched above, but validate the current
        # EPMC DOI before another provider can replace it. Only the existing
        # source-aware lock may protect this candidate from later adoption.
        result = _resolve_module()._promote_validated_identifier(ref, result, attempts)
        epmc_identity_locked_after_validation = _resolve_module()._resolved_identity_is_locked(
            ref,
            {"has_author": _has_author(ref), "has_year": bool(ref.get("year"))},
            result,
            attempts,
        )
    crossref_module = None
    titleless_crossref_candidate = False
    crossref_candidate_selected = False
    epmc_discovered_candidate_selected = False
    epmc_discovered_candidate_doi = None
    publisher_discovered_candidate_selected = False
    publisher_discovered_candidate_doi = None
    publisher_uri_discovered_candidate_selected = False
    publisher_uri_discovered_candidate_doi = None
    if result is None and not article_candidate:
        crossref_module = _resolve_module()._resolver_registry().get("crossref_metadata")
        crossref_supports = getattr(crossref_module, "supports", None)
        titleless_crossref_candidate = bool(
            callable(crossref_supports) and crossref_supports(ref)
        )
    if (
        (result is None and (
            article_metadata_candidate
            or book_metadata_candidate
            or titleless_crossref_candidate
        ))
        or continue_crossref_after_epmc
    ):
        r = (crossref_module or _resolve_module()._crossref_resolver_module()).discover(ref)
        _append_provider_attempt(attempts, r)
        prior_result = result
        if r["status"] in ("resolved", "unverified"):
            if prior_result is None:
                result = r
                crossref_candidate_selected = True
            elif r["status"] == "resolved":
                preferred = (
                    prior_result
                    if epmc_identity_locked_after_validation
                    else _adopt_preferred_metadata_candidate(ref, prior_result, r, attempts)
                )
                if preferred is not None:
                    result = preferred
                    crossref_candidate_selected = preferred is not prior_result
        profile = r.get("metadata_match") if isinstance(r, dict) else None
        candidate_ids = r.get("candidate_identifiers") if isinstance(r, dict) else None
        candidate_doi = candidate_ids.get("doi") if isinstance(candidate_ids, dict) else None
        if (
            crossref_candidate_selected
            and r.get("status") == "unverified"
            and r.get("via") == "crossref_metadata"
            and r.get("resolution_basis") == "metadata_search"
            and not ref.get("doi")
            and isinstance(r.get("matched_title"), str)
            and isinstance(profile, dict)
            and profile.get("author_match") is True
            and profile.get("year_match") is True
            and profile.get("title_overlap") is not None
            and profile.get("title_overlap") < 0.85
            and profile.get("ordinal_conflict") is not True
            and profile.get("metadata_conflict") is not True
            and isinstance(candidate_doi, str)
            and bool(candidate_doi.strip())
        ):
            native_candidate = _europepmc_discovered_doi_metadata_candidate(
                ref,
                candidate_doi,
            )
            if isinstance(native_candidate, dict):
                epmc_attempt = {
                    key: value for key, value in native_candidate.items()
                    if key != "candidate_identifiers"
                }
                _append_provider_attempt(attempts, epmc_attempt)
            else:
                _append_provider_attempt(attempts, native_candidate)
            if isinstance(native_candidate, dict) and native_candidate.get("status") == "resolved":
                result = native_candidate
                epmc_discovered_candidate_selected = True
                epmc_discovered_candidate_doi = candidate_doi
            elif (
                isinstance(native_candidate, dict)
                and isinstance(native_candidate.get("identity_search"), dict)
                and native_candidate["identity_search"].get("outcome")
                in {"no_compatible_identity", "inconclusive"}
            ):
                publisher_candidate = _publisher_native._publisher_native_doi_candidate(
                    ref,
                    candidate_doi,
                    get=_resolve_module()._get,
                    get_with_final_url=_resolve_module()._get_with_final_url,
                    get_crossref=_resolve_module()._crossref_resolver_module,
                    normalize_doi=_resolve_module()._normalize_doi_value,
                )
                if isinstance(publisher_candidate, dict):
                    publisher_attempt = {
                        key: value for key, value in publisher_candidate.items()
                        if key != "candidate_identifiers"
                    }
                    _append_provider_attempt(attempts, publisher_attempt)
                else:
                    _append_provider_attempt(attempts, publisher_candidate)
                if (
                    isinstance(publisher_candidate, dict)
                    and publisher_candidate.get("status") == "resolved"
                ):
                    result = publisher_candidate
                    publisher_discovered_candidate_selected = True
                    publisher_discovered_candidate_doi = candidate_doi
                elif (
                    isinstance(publisher_candidate, dict)
                    and isinstance(publisher_candidate.get("identity_search"), dict)
                    and publisher_candidate["identity_search"].get("outcome")
                    == "inconclusive"
                ):
                    publisher_uri_candidate = _publisher_native._publisher_native_pii_uri_candidate(
                        ref,
                        candidate_doi,
                        get=_resolve_module()._get,
                        get_with_final_url=_resolve_module()._get_with_final_url,
                        get_crossref=_resolve_module()._crossref_resolver_module,
                        normalize_doi=_resolve_module()._normalize_doi_value,
                    )
                    if isinstance(publisher_uri_candidate, dict):
                        publisher_uri_attempt = {
                            key: value for key, value in publisher_uri_candidate.items()
                            if key != "candidate_identifiers"
                        }
                        _append_provider_attempt(attempts, publisher_uri_attempt)
                    else:
                        _append_provider_attempt(attempts, publisher_uri_candidate)
                    if (
                        isinstance(publisher_uri_candidate, dict)
                        and publisher_uri_candidate.get("status") == "resolved"
                    ):
                        result = publisher_uri_candidate
                        publisher_uri_discovered_candidate_selected = True
                        publisher_uri_discovered_candidate_doi = candidate_doi
    if publisher_uri_discovered_candidate_selected:
        result = _promote_validated_identifier_once(
            ref,
            result,
            attempts,
            trusted_publisher_uri_attestation=True,
        )
    else:
        result = _promote_validated_identifier_once(ref, result, attempts)
    if (
        epmc_discovered_candidate_selected
        and isinstance(result, dict)
        and result.get("status") == "resolved"
        and _resolved_identifier_summary(result) is None
    ):
        result = _withhold_metadata_candidate_identity(
            result,
            doi=epmc_discovered_candidate_doi,
            reason="Europe PMC candidate did not pass direct Crossref DOI validation",
        )
    if (
        publisher_discovered_candidate_selected
        and isinstance(result, dict)
        and result.get("status") == "resolved"
        and _resolved_identifier_summary(result) is None
    ):
        result = _withhold_metadata_candidate_identity(
            result,
            doi=publisher_discovered_candidate_doi,
            reason="publisher candidate did not pass direct Crossref DOI validation",
        )
    if (
        publisher_uri_discovered_candidate_selected
        and isinstance(result, dict)
        and result.get("status") == "resolved"
        and _resolved_identifier_summary(result) is None
    ):
        result = _withhold_metadata_candidate_identity(
            result,
            doi=publisher_uri_discovered_candidate_doi,
            reason="publisher PII URI candidate did not pass direct Crossref DOI validation",
        )

    # 4) OpenAlex title search — universal index covering journals, arXiv, conference
    #    papers, bioRxiv, and more.  Called when:
    #      - no result yet,
    #      - Crossref returned unverified with low confidence, OR
    #      - Crossref returned a weak resolved from metadata_search (title overlap
    #        below 0.85 — may be the wrong paper, e.g. "Grammar in the foreign
    #        language classroom" instead of "Grammar as a Foreign Language").
    #    OpenAlex `filter=title.search:` does phrase matching on titles and
    #    reliably finds the right paper even with common keywords.
    #
    #    NOTE: Now runs for article_candidate even if url present (same risk
    #    mitigation as Crossref above).
    if article_candidate:
        need_openalex = result is None
        if not need_openalex:
            st = result.get("status")
            conf = result.get("existence_confidence")
            cr_overlap = _result_title_overlap(result)
            if st == "unverified" and conf == "low":
                need_openalex = True
            elif st == "resolved":
                # Always run OpenAlex as a second opinion for resolved results
                # that came from a title-based search (not a direct DOI lookup).
                # Crossref metadata/bibliographic searches can return records with
                # matching titles but wrong DOIs (e.g. Penn Treebank assigned a
                # DTIC report DOI, Grammar as FL assigned a Taylor & Francis
                # chapter DOI).  OpenAlex serves as an independent verifier.
                if (
                    result.get("resolution_basis") == "metadata_search"
                    and _resolved_identifier_summary(result) is None
                ):
                    need_openalex = True
            elif (st == "unverified" and conf == "medium"
                  and result.get("via") != "openalex_search"):
                # Crossref metadata_search with medium confidence but low overlap
                # may return "unverified"; OpenAlex can still find the paper.
                need_openalex = True
        if need_openalex:
            # Try OpenAlex first; on 429, cycle through every other configured
            # resolver (arXiv, CORE, DataCite, Crossref metadata) in the order
            # defined by core/resolve/providers.json.  After all fallbacks are
            # exhausted, wait and retry OpenAlex — 429 is transient.
            r = _resolve_module()._try_resolvers_with_fallback(
                "openalex_search", ref,
                result=result, attempts=attempts,
                can_use_title_search=bool(_resolve_module()._article_title_candidate(ref)),
                discovery_only=discovery_only,
                publisher_uri_discovered_candidate_selected=(
                    publisher_uri_discovered_candidate_selected
                ),
            )
            result = _resolve_module()._apply_openalex_result(ref, result, attempts, r)
    return _resolve_module()._complete_discovery_after_openalex(
        ref, result, attempts,
        publisher_uri_discovered_candidate_selected=(
            publisher_uri_discovered_candidate_selected
        ),
        discovery_only=discovery_only,
    )
