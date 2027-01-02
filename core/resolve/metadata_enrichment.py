#!/usr/bin/env python3
# core/resolve/metadata_enrichment.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Co-identified sibling harvesting, repository attestation and registry enrichment of resolved metadata."""

import importlib

try:
    from .retraction_basis import flagged_basis, merge_basis
    from .retraction_signals import RETRACTION_BASIS_RETRACTION_WATCH, selected_record_attempts
    from .identifier_repair import ProviderDeferredWork
    from .provider_attempts import _append_provider_attempt, _attempt_year
    from .matching.titles import TITLE_MIN_TOKENS, _article_like_resolution_candidate, _title_key, _title_pair_tokens
    from .matching.authors import _author_names_equivalent, _fold_author, _title_hit_shares_parsed_author
    from .evidence.fulltext_links import (
        _capture_auxiliary_fulltext_links,
        _links_have_fulltext,
        _merge_fulltext_links,
        _result_doi,
        _without_published_preprint_links,
    )
    from . import http as _http, providers as resolver_modules
    from .doi_values import _normalize_doi_value
    from .result_metadata import _resolution_provenance
    from .identifier_trace import _resolved_identifier_summary
    from core.infra.db.resolve.result_fields import MATCHED_METADATA_KEYS
    from .metadata_alias_merge import _copy_verified_identifiers, _effective_enrichment_ref, _merge_admitted_title_aliases
    from .metadata_alias_merge import selected_work_identity
except ImportError:  # direct execution
    from resolve.retraction_basis import flagged_basis, merge_basis
    from resolve.retraction_signals import RETRACTION_BASIS_RETRACTION_WATCH, selected_record_attempts
    from resolve.identifier_repair import ProviderDeferredWork
    from resolve.provider_attempts import _append_provider_attempt, _attempt_year
    from resolve.matching.titles import TITLE_MIN_TOKENS, _article_like_resolution_candidate, _title_key, _title_pair_tokens
    from resolve.matching.authors import _author_names_equivalent, _fold_author, _title_hit_shares_parsed_author
    from resolve.evidence.fulltext_links import (
        _capture_auxiliary_fulltext_links,
        _links_have_fulltext,
        _merge_fulltext_links,
        _result_doi,
        _without_published_preprint_links,
    )
    from resolve.doi_values import _normalize_doi_value
    from resolve.result_metadata import _resolution_provenance
    from resolve.identifier_trace import _resolved_identifier_summary
    from infra.db.resolve.result_fields import MATCHED_METADATA_KEYS
    from resolve import providers as resolver_modules
    from resolve.metadata_alias_merge import _copy_verified_identifiers, _effective_enrichment_ref, _merge_admitted_title_aliases
    from resolve.metadata_alias_merge import selected_work_identity
    _http = importlib.import_module("resolve.http")


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _co_identified(winner: dict, sibling: dict) -> bool:
    """Whether ``sibling`` is provably the same work as ``winner`` — the gate for
    borrowing its abstract/links. Requires a normalized-title match and vetoes any
    DOI or year conflict, so a same-title-different-work sibling is never adopted.

    The year veto tolerates a one-year gap: conference proceedings routinely carry
    the publication year (e.g. NeurIPS 2008 indexed as 2009) while another resolver
    reports the conference year, and the two are the same work. A wider gap on an
    identical title still reads as a distinct reissue and is rejected.
    """
    winner_title = _title_key(winner.get("matched_title"))
    sibling_title = _title_key(sibling.get("matched_title"))
    if not winner_title or winner_title != sibling_title:
        return False
    winner_doi, sibling_doi = _result_doi(winner).lower(), _result_doi(sibling).lower()
    if winner_doi and sibling_doi and winner_doi != sibling_doi:
        return False
    winner_year, sibling_year = _attempt_year(winner), _attempt_year(sibling)
    if (
        winner_year is not None
        and sibling_year is not None
        and abs(winner_year - sibling_year) > 1
    ):
        return False

    winner_profile = winner.get("metadata_match") or {}
    sibling_profile = sibling.get("metadata_match") or {}
    same_doi_proof = bool(winner_doi and sibling_doi and winner_doi == sibling_doi)
    if not same_doi_proof and (
        winner_profile.get("author_match") is True
        and sibling_profile.get("author_match") is False
    ):
        winner_cited = _fold_author(winner_profile.get("cited_first_author"))
        sibling_cited = _fold_author(sibling_profile.get("cited_first_author"))
        winner_observed = _fold_author(winner_profile.get("matched_first_author"))
        sibling_observed = _fold_author(sibling_profile.get("matched_first_author"))
        if (
            winner_cited
            and winner_cited == sibling_cited
            and winner_observed
            and sibling_observed
            and _author_names_equivalent(winner_cited, winner_observed)
            and not _author_names_equivalent(winner_cited, sibling_observed)
            and not _author_names_equivalent(winner_observed, sibling_observed)
        ):
            return False
    return True


def _harvest_co_identified_siblings(
    result: dict,
    attempts: list[dict],
    *,
    ref: dict | None = None,
) -> dict:
    """Fill a resolved result's missing abstract / full-text links from co-identified
    sibling attempts already collected, with no new network request.

    When several resolvers independently resolve the same work (e.g. OpenAlex,
    NeurIPS and Semantic Scholar), the winner is picked on match quality — which
    can be a record that lacks an abstract or an OA link even though a sibling has
    them. Rather than re-query by identifier (which fails for DOI-less papers),
    borrow from a sibling, but only when :func:`_co_identified` proves it is the
    same work. Full-text links are additionally re-verified by the fetch identity
    probe; abstracts have no such downstream guard, so the same-work check is the
    only thing standing between them and contamination — hence it gates both.
    """
    _svc = _resolve_module()
    _is_published_preprint_candidate = _svc._is_published_preprint_candidate
    _promote_validated_identifier = _svc._promote_validated_identifier
    if not isinstance(result, dict) or result.get("status") != "resolved":
        return result
    if _is_published_preprint_candidate(ref, result, attempts):
        return _promote_validated_identifier(ref, result, attempts)
    if result.get("abstract") and _links_have_fulltext(result.get("fulltext_links")):
        return _without_published_preprint_links(ref, result)
    enriched = dict(result)
    enriched = _without_published_preprint_links(ref, enriched)
    for attempt in attempts or []:
        if not isinstance(attempt, dict) or attempt is result:
            continue
        if attempt.get("status") != "resolved" or attempt.get("enrichment_only"):
            continue
        if _is_published_preprint_candidate(ref, attempt, attempts):
            continue
        if attempt.get("via") and attempt.get("via") == result.get("via"):
            continue
        if not _co_identified(result, attempt):
            continue
        if not _links_have_fulltext(enriched.get("fulltext_links")):
            merged = _merge_fulltext_links(enriched.get("fulltext_links"), attempt.get("fulltext_links"))
            if _links_have_fulltext(merged):
                enriched["fulltext_links"] = merged
                if enriched.get("fulltext_exists") in (None, "unknown") and attempt.get("fulltext_exists") is True:
                    enriched["fulltext_exists"] = True
                    enriched["fulltext_exists_refined_by"] = attempt.get("via")
                if enriched.get("oa_status") in (None, "unknown") and attempt.get("oa_status") not in (None, "unknown"):
                    enriched["oa_status"] = attempt.get("oa_status")
        if not enriched.get("abstract") and attempt.get("abstract"):
            enriched["abstract"] = attempt.get("abstract")
            enriched["abstract_via"] = attempt.get("via")
    return _without_published_preprint_links(ref, enriched)


def _other_doi(first: dict, second: dict) -> bool:
    """Whether both records name a DOI and share none."""
    mine, theirs = (
        {value for scheme, value in _identity_keys(record) if scheme == "doi"}
        for record in (first, second)
    )
    return bool(mine and theirs and not mine & theirs)


def _enrich_attestation(
    ref: dict, attested: dict, records: list[dict], attempts: list[dict],
) -> dict:
    """The attested result with what the replaced records of the same work knew.

    ``records`` starts with the one whose link led to the page; any other must
    be provably the same work.  The page says nothing about retraction, so a
    record's flag stands.  Its own observations win; the records fill what it
    does not print, and their work type, page range and complete byline replace
    the page's narrower ones.
    """
    merged = dict(attested)
    for position, record in enumerate(records):
        if _other_doi(merged, record) or position and not _co_identified(merged, record):
            continue
        if record.get("retracted") is True:
            basis = merge_basis(flagged_basis(merged), flagged_basis(record))
            merged["retracted"] = True
            if basis is not None:
                merged["retraction_basis"] = basis
        elif record.get("retracted") is False:
            # What a record did check stays said.
            merged.setdefault("retracted", False)
        if not _co_identified(merged, record):
            continue
        for field in ("resolved_identifier", "matched_author_records", *MATCHED_METADATA_KEYS):
            if merged.get(field) in (None, "", []) and record.get(field) not in (None, "", []):
                merged[field] = record[field]
        for field in ("work_type", "matched_page"):
            if record.get(field) and merged.get(field) == attested.get(field):
                merged[field] = record[field]
        if len(record.get("matched_authors") or ()) > len(merged.get("matched_authors") or ()):
            merged["matched_authors"] = record["matched_authors"]
        identifiers = {**(record.get("identifiers") or {}), **(merged.get("identifiers") or {})}
        if identifiers:
            merged["identifiers"] = identifiers
        merged["fulltext_links"] = _merge_fulltext_links(
            merged.get("fulltext_links"), record.get("fulltext_links"),
        )
    for row in attempts:
        _merge_identified_retraction(merged, row, ref)
    return merged


def _attest_repository_record(
    ref: dict, result: dict, attempts: list[dict],
) -> dict:
    """Promote only an exact, official repository record.

    A sibling's repository landing is useful only after the sibling has already
    been shown to carry the citation's exact title.  The provider then performs
    the stricter author/coordinates/DOI attestation; failed pages leave the
    existing result untouched.
    """
    _svc = _resolve_module()
    _article_title_candidate = _svc._article_title_candidate
    cited_title = _title_key(_article_title_candidate(ref) or ref.get("title"))
    if not cited_title:
        return result
    try:
        from .providers import repository
    except ImportError:  # pragma: no cover - direct execution fallback
        from resolve.providers import repository
    seen = set()
    for candidate in (result, *(attempts or ())):
        if not isinstance(candidate, dict) or candidate.get("status") != "resolved":
            continue
        if _title_key(candidate.get("matched_title")) != cited_title:
            continue
        for link in candidate.get("fulltext_links") or ():
            if not isinstance(link, dict):
                continue
            url = str(link.get("url") or "")
            if not url or url in seen:
                continue
            seen.add(url)
            if repository.is_bepress_article_landing_url(url):
                attested = repository.attest_bepress_record(ref, url)
            elif repository.is_ojs_article_download_url(url):
                attested = repository.attest_ojs_download_record(ref, url)
            else:
                continue
            if attested is None:
                continue
            resolved_identifier = _resolved_identifier_summary(result) or {}
            resolved_doi = (
                _normalize_doi_value(resolved_identifier.get("value"))
                if str(resolved_identifier.get("type") or "").lower() == "doi"
                else None
            )
            observed_doi = _normalize_doi_value(
                (attested.get("identifiers") or {}).get("doi")
            )
            # Parse may have omitted a DOI even though an earlier resolver has
            # already established one.  A repository page naming another DOI
            # cannot replace that identity merely because its title matches.
            if (
                resolved_doi
                and observed_doi
                and resolved_doi.casefold() != observed_doi.casefold()
            ):
                continue
            # Cited pages that the page itself or a record it stands for
            # contradicts are not confirmed, so a candidate rejected for its
            # pages is not brought back.
            records = [
                record for record in (candidate, result)
                if record.get("status") == "resolved"
                and _title_key(record.get("matched_title")) == cited_title
            ]
            if any(
                repository.contradicts_cited_pages(comparison)
                for source in (attested, candidate, result)
                if _title_key(source.get("matched_title")) == cited_title
                for comparison in (source.get("metadata_match") or {}).get("coordinate_comparisons") or ()
            ):
                continue
            # The attestation replaces weak identity metadata, not already
            # acquired same-work content.  Keep that provenance for Fetch and
            # the report while the canonical repository PDF becomes primary.
            for field in ("abstract", "abstract_via", "auxiliary_fulltext_links"):
                if result.get(field) is not None and attested.get(field) is None:
                    attested[field] = result[field]
            attempt = dict(attested)
            # Auxiliary links belong to the selected final projection.  The
            # typed provider-attempt schema records only the attested primary
            # links and deliberately has no auxiliary_fulltext_links field.
            attempt.pop("auxiliary_fulltext_links", None)
            # The attempt row keeps only what the page itself said.
            _append_provider_attempt(attempts, attempt)
            return _enrich_attestation(ref, attested, records, attempts)
    return result


def _identity_keys(result: dict, declared_ref: dict | None = None) -> set[tuple[str, str]]:
    """DOI/PMID keys of a result.

    A result resolved from the reference's declared DOI or PMID (doi.org,
    PubMed esummary) may not repeat it; that declared identifier is then the
    result's own, as long as the result names no other one of that scheme.
    """
    identifiers = result.get("identifiers") if isinstance(result.get("identifiers"), dict) else {}
    # A PubMed record lists its own DOI and PMID under ``article_ids``.
    article_ids = result.get("article_ids") if isinstance(result.get("article_ids"), dict) else {}
    resolved = result.get("resolved_identifier")
    resolved = resolved if isinstance(resolved, dict) else {}
    resolved_doi = resolved.get("value") if resolved.get("type") == "doi" else None
    resolved_pmid = resolved.get("value") if resolved.get("type") == "pmid" else None
    keys = set()
    for value in (result.get("doi"), identifiers.get("doi"), article_ids.get("doi"), resolved_doi):
        doi = _normalize_doi_value(value) if isinstance(value, str) else None
        if doi:
            keys.add(("doi", doi.casefold()))
    for value in (result.get("pmid"), identifiers.get("pmid"), article_ids.get("pubmed"), resolved_pmid):
        pmid = str(value).strip() if isinstance(value, (str, int)) else ""
        if pmid:
            keys.add(("pmid", pmid))
    basis = (
        _resolution_provenance(declared_ref, result)["resolution_basis"]
        if isinstance(declared_ref, dict) else None
    )
    if basis in ("doi", "pmid"):
        if not any(scheme == basis for scheme, _value in keys):
            declared = declared_ref.get(basis)
            if basis == "doi" and isinstance(declared, str):
                declared = _normalize_doi_value(declared)
                if declared:
                    keys.add(("doi", declared.casefold()))
            elif basis == "pmid" and isinstance(declared, (str, int)) and str(declared).strip():
                keys.add(("pmid", str(declared).strip()))
    return keys


def _shares_selected_identity(
    selected: dict, candidate: dict, declared_ref: dict | None = None,
) -> bool:
    """*candidate* repeats a DOI or PMID the selected work has itself (not one
    that enrichment copied onto it from another record)."""
    return bool(
        _identity_keys(selected_work_identity(selected), declared_ref)
        & _identity_keys(candidate)
    )


def _describes_selected_work(
    selected: dict, candidate: dict, declared_ref: dict | None = None,
) -> bool:
    """Whether an enrichment record may lend its abstract and full-text facts.

    It repeats a DOI or PMID of the selected work, or it carries the identical
    title and neither its DOI, PMID, year nor authors contradict that work.
    A title under ``TITLE_MIN_TOKENS`` distinctive words names many works, so
    the same year or an author in common must also confirm it.
    """
    if _shares_selected_identity(selected, candidate, declared_ref):
        return True
    if not _co_identified(selected, candidate):
        return False
    own_schemes = {
        scheme for scheme, _value in _identity_keys(selected_work_identity(selected), declared_ref)
    }
    if own_schemes & {scheme for scheme, _value in _identity_keys(candidate)}:
        return False  # The same kind of identifier with another value.
    byline = {
        "authors": selected.get("matched_authors"),
        "first_author": (selected.get("metadata_match") or {}).get("matched_first_author"),
    }
    shared_author = _title_hit_shares_parsed_author(byline, candidate)
    if shared_author is False:
        return False
    title = selected.get("matched_title")
    if len(_title_pair_tokens(title, title)[0]) >= TITLE_MIN_TOKENS:
        return True
    year = _attempt_year(selected)
    return shared_author is True or (year is not None and year == _attempt_year(candidate))


def _merge_identified_retraction(
    target: dict, candidate: dict | None, declared_ref: dict | None = None,
) -> None:
    """Keep a retraction flagged by an enrichment record of the same DOI or PMID.

    Positive evidence only (True wins, never True -> False), and only when the
    enrichment record repeats an identifier of the selected work: a title
    match alone never transfers a retraction. The identifiers are read from
    ``target`` as it stands, less those that enrichment copied onto it from
    other records (``selected_work_identity``). The basis merges too: an authority
    basis wins over Retraction Watch and an existing one is never replaced.
    """
    if (
        not isinstance(candidate, dict)
        or candidate.get("status") != "resolved"
        or candidate.get("retracted") is not True
    ):
        return
    if not _shares_selected_identity(target, candidate, declared_ref):
        return
    target["retracted"] = True
    basis = merge_basis(flagged_basis(target), flagged_basis(candidate))
    if basis is not None:
        target["retraction_basis"] = basis


def _remerge_after_own_record(
    enriched: dict, own_before: set[tuple[str, str]], attempts: list[dict], declared_ref: dict,
) -> None:
    """Merge the enrichment records again once the work's own record named more of its identity.

    A record matched by title alone (Europe PMC, a registry enricher) may carry
    a DOI that the selected work did not yet have as its own: its retraction
    flag was held back. When the work's own record (PubMed, sharing its PMID)
    then names that DOI, it becomes the work's own (``_copy_verified_identifiers``
    unmarks or adds it), and every enrichment record kept in the attempts is
    merged again against that identity. Only a shared DOI or PMID transfers a
    flag, as in ``_merge_identified_retraction``.
    """
    if not _identity_keys(selected_work_identity(enriched), declared_ref) - own_before:
        return
    for row in attempts:
        if isinstance(row, dict) and row.get("enrichment_only") is True:
            _merge_identified_retraction(enriched, row, declared_ref)


def _merge_content_facts(
    enriched: dict, record: dict, *, via: str, refined_by: str | None,
) -> bool:
    """Fill missing abstract and full-text facts from a record of the same work.

    Returns whether the record contributed a full-text link.
    """
    if not enriched.get("abstract") and record.get("abstract"):
        enriched["abstract"] = record.get("abstract")
        enriched["abstract_via"] = via
    has_fulltext = _capture_auxiliary_fulltext_links(
        enriched, via=via, links=record.get("fulltext_links"), candidate=record,
    )
    if enriched.get("oa_status") == "unknown" and record.get("oa_status") not in (None, "unknown"):
        enriched["oa_status"] = record.get("oa_status")
    if enriched.get("fulltext_exists") == "unknown" and record.get("fulltext_exists") in (True, False):
        enriched["fulltext_exists"] = record.get("fulltext_exists")
        enriched["fulltext_exists_refined_by"] = refined_by
    return has_fulltext


def _apply_registry_enrichment(
    ref: dict, enriched: dict, attempts: list[dict], module, enrichment: dict | None,
) -> bool:
    """Record a provider result and apply the admitted enrichment fields.

    A retraction flag transfers only on the work's own identifiers as they stand
    when the provider answers (``selected_work_identity``: what its own records
    named, never what an enrichment matched by title alone copied onto
    ``enriched``). A provider answering before the work's own record named more
    of its identity is merged again then (``_remerge_after_own_record``).
    """
    if enrichment is None:
        return False
    via = resolver_modules.origin_name(module) or str(getattr(module, "NAME", "resolver"))
    _append_provider_attempt(
        attempts, enrichment, prefix={"via": via, "enrichment_only": True},
    )
    if enrichment.get("status") != "resolved":
        return False
    _merge_identified_retraction(enriched, enrichment, ref)
    _merge_admitted_title_aliases(enriched, enrichment, ref)
    if not enriched.get("abstract") and enrichment.get("abstract"):
        enriched["abstract"] = enrichment["abstract"]
        enriched["abstract_via"] = via
    return _capture_auxiliary_fulltext_links(
        enriched, via=via,
        links=enrichment.get("fulltext_links") or [], candidate=enrichment,
    )


def _selected_work_dois(ref: dict, result: dict) -> set[str]:
    """Normalized DOIs that belong to the selected work itself.

    The result's own DOIs only; the cited DOI is used solely when the result is
    the DOI authority's confirmation of exactly that DOI (``via`` doi.org with
    DOI resolution basis), where the confirmation carries no DOI of its own.
    """
    identifiers = result.get("identifiers") if isinstance(result.get("identifiers"), dict) else {}
    resolved = result.get("resolved_identifier")
    resolved = resolved if isinstance(resolved, dict) else {}
    values = [result.get("doi"), identifiers.get("doi")]
    if resolved.get("type") == "doi":
        values.append(resolved.get("value"))
    dois = {
        normalized.casefold()
        for value in values
        if isinstance(value, str)
        for normalized in (_normalize_doi_value(value),)
        if normalized
    }
    if (
        not dois
        and result.get("via") == "doi.org"
        and _resolution_provenance(ref, result)["resolution_basis"] == "doi"
        and isinstance(ref.get("doi"), str)
    ):
        declared = _normalize_doi_value(ref["doi"])
        if declared:
            dois.add(declared.casefold())
    return dois


def _apply_registry_retraction(ref: dict, result: dict, selected: dict) -> dict:
    """Positive-only Retraction Watch check for the selected resolved work.

    The DOIs are the selected work's own: those of *selected*, the result as
    selected before enrichment, and those *result* gained since (its own
    Europe PMC record, a promoted DOI), minus every identifier enrichment copied
    from a record matched by title alone, since a title match never transfers a
    retraction.

    Providers consult the registry only on some paths; a work selected through
    doi.org, DataCite, PubMed or arXiv would otherwise keep ``retracted: False``
    even when its DOI is listed.  This never clears a flag and never touches a
    result that is not ``resolved``.
    """
    if (
        not isinstance(result, dict)
        or result.get("status") != "resolved"
        or result.get("retracted") is True
    ):
        return result
    is_retracted = _resolve_module()._rw.is_retracted
    dois = (
        _selected_work_dois(ref, selected_work_identity(selected))
        | _selected_work_dois(ref, selected_work_identity(result))
    )
    if any(is_retracted(doi) for doi in sorted(dois)):
        flagged = dict(result)
        flagged["retracted"] = True
        flagged["retraction_basis"] = RETRACTION_BASIS_RETRACTION_WATCH
        return flagged
    return result


def _withhold_unadmitted_retraction(
    ref: dict, result: dict, attempts: list[dict], *, status: str, basis: str | None,
) -> bool:
    """Whether Resolve withholds the retraction status of a record not admitted.

    Only a ``resolved`` metadata-search record's: a declared identifier's record
    keeps its flag (the cited work's on a confirmed handle,
    ``foreign_record_retracted`` on ``identifier_mismatch``), and a candidate
    demoted to ``unverified`` keeps its own treatment.  An unflagged record's
    status is withheld too: its check reads unknown, not clean.  A flag is
    withheld only when it stays on an attempt that describes the selected record
    (``selected_record_attempts``), where the report and the attestation gate
    read it.  The central registry check flags the selected result, not its
    provider attempts: the registry listing of such an attempt's own DOI is
    recorded on that attempt (as a provider that consults the registry records
    it).  When no such attempt carries the flag, the work keeps it (fail closed).
    """
    if status != "resolved" or basis != "metadata_search":
        return False
    if not result.get("retracted", False):
        return True
    view = {"via": result.get("via"), "matched_title": result.get("matched_title"), "attempts": attempts}
    if any(attempt.get("retracted") is True for attempt in selected_record_attempts(view)):
        return True
    is_retracted = _resolve_module()._rw.is_retracted
    for attempt in selected_record_attempts(view):
        if any(is_retracted(doi) for doi in sorted(_selected_work_dois(ref, attempt))):
            index = next(i for i, item in enumerate(attempts) if item is attempt)
            attempts[index] = {
                **attempt, "retracted": True,
                "retraction_basis": RETRACTION_BASIS_RETRACTION_WATCH,
            }
    return any(attempt.get("retracted") is True for attempt in selected_record_attempts(view))


def _enrich_resolved_metadata(
    ref: dict, result: dict, attempts: list[dict], *, continuation: dict | None = None,
) -> dict:
    """Enrich a resolved record, then apply the central registry retraction check."""
    return _apply_registry_retraction(
        ref, _enrich_resolved_body(ref, result, attempts, continuation=continuation), result,
    )


def _enrich_resolved_body(
    ref: dict, result: dict, attempts: list[dict], *, continuation: dict | None = None,
) -> dict:
    """Fill missing abstract/auxiliary metadata from a secondary deterministic source.

    This never changes the primary existence verdict; it only enriches a already-resolved
    record when the first resolver lacked an abstract or useful auxiliary metadata.  The one
    verdict-adjacent fact it may add is a retraction flagged by an enrichment record of the
    same DOI/PMID (``_merge_identified_retraction``).
    """
    _svc = _resolve_module()
    _europepmc = _svc._europepmc
    _googlebooks = _svc._googlebooks
    _pubmed_enrich = _svc._pubmed_enrich
    if result.get("status") != "resolved":
        return result

    if continuation is not None and continuation.get("kind") == "enrichment_done":
        return dict(continuation["enriched"])

    if continuation is not None and continuation.get("kind") == "enrichment_provider":
        module = continuation["module"]
        try:
            with _http.provider_failure_scope(module=module):
                with resolver_modules.credential_scope_for_resolver(module):
                    enrichment = module.enrich(continuation["effective_ref"])
        except _http.ProviderCooldownDeferred as exc:
            exc.continuation = continuation
            raise
        enriched = dict(continuation["enriched"])
        _apply_registry_enrichment(ref, enriched, continuation["attempts"], module, enrichment)
        return enriched

    if continuation is not None:
        enriched = dict(continuation["enriched"])
        effective_ref = dict(continuation["effective_ref"])
        auxiliary_has_fulltext = bool(continuation["auxiliary_has_fulltext"])
        enrichers = list(continuation["enrichers"])
        start_index = int(continuation["next_index"])
    else:
        # Cheapest enrichment first: reuse abstract/full-text links already fetched by a
        # co-identified sibling resolver before re-querying providers by identifier
        # (which fails for DOI-less papers like older conference proceedings).
        result = _harvest_co_identified_siblings(result, attempts, ref=ref)

        via = result.get("via")
        enriched = dict(result)
        effective_ref = _effective_enrichment_ref(ref, result)
        source_kind = effective_ref.get("source_kind") or effective_ref.get("source_type")

        if ((source_kind == "book_like" or effective_ref.get("source_type") == "book")
            and not _article_like_resolution_candidate(effective_ref)) or effective_ref.get("isbn"):
            if via == "googlebooks":
                return result
            gb = _googlebooks(effective_ref)
            _append_provider_attempt(
                attempts, gb, prefix={"via": "googlebooks", "enrichment_only": True},
            )
            if gb.get("status") == "resolved":
                if gb.get("abstract"):
                    enriched["abstract"] = gb.get("abstract")
                    enriched["abstract_via"] = "googlebooks"
                if (not enriched.get("matched_authors")) and gb.get("matched_authors"):
                    enriched["matched_authors"] = gb.get("matched_authors")
                if enriched.get("book_availability") in (None, "unknown") and gb.get("book_availability"):
                    enriched["book_availability"] = gb.get("book_availability")
                    enriched["availability_note"] = gb.get("availability_note")
            return enriched

        if via == "europepmc":
            return result
        pmid = effective_ref.get("pmid")
        doi = effective_ref.get("doi")
        title = effective_ref.get("title")
        if not (pmid or doi or (title and effective_ref.get("source_type") != "book")):
            return result
        epmc = _europepmc(pmid, doi, title, effective_ref.get("year"))
        _append_provider_attempt(
            attempts, epmc, prefix={"via": "europepmc", "enrichment_only": True},
        )
        auxiliary_has_fulltext = _links_have_fulltext(enriched.get("auxiliary_fulltext_links"))
        if epmc.get("status") == "resolved":
            _merge_identified_retraction(enriched, epmc, effective_ref)
            _copy_verified_identifiers(
                enriched, epmc, same_work=_shares_selected_identity(result, epmc, effective_ref),
            )
            _merge_admitted_title_aliases(enriched, epmc, ref)
            if _describes_selected_work(result, epmc, effective_ref):
                auxiliary_has_fulltext = _merge_content_facts(
                    enriched, epmc, via="europepmc", refined_by="europepmc",
                )

        enrichers = list(resolver_modules.resolve_enrichers())
        start_index = 0

    deferred_enrichers: list[tuple[_http.ProviderCooldownDeferred, object]] = []
    has_fulltext = _links_have_fulltext(enriched.get("fulltext_links"))
    need_registry_enrichment = (not enriched.get("abstract")) or (not has_fulltext and not auxiliary_has_fulltext)
    if need_registry_enrichment:
        for index, module in enumerate(enrichers[start_index:], start=start_index):
            if enriched.get("abstract") and (has_fulltext or auxiliary_has_fulltext):
                break
            enricher = getattr(module, "enrich", None)
            if not callable(enricher):
                continue
            try:
                with _http.provider_failure_scope(module=module):
                    with resolver_modules.credential_scope_for_resolver(module):
                        enrichment = enricher(effective_ref)
            except _http.ProviderCooldownDeferred as exc:
                deferred_enrichers.append((exc, module))
                attempts.append({
                    "via": resolver_modules.origin_name(module) or str(getattr(module, "NAME", "resolver")),
                    "status": "unresolved", "enrichment_only": True,
                    "reason": "rate_limit_deferred (no request sent)",
                })
                continue
            auxiliary_has_fulltext = (
                _apply_registry_enrichment(ref, enriched, attempts, module, enrichment)
                or auxiliary_has_fulltext
            )
    # A result selected through PubMed has its own record as the retraction
    # source, so PubMed enrichment runs even when abstract and full text exist.
    if (
        enriched.get("abstract") and (has_fulltext or auxiliary_has_fulltext)
        and result.get("via") != "pubmed"
    ):
        return enriched
    pubmed = _pubmed_enrich(effective_ref)
    if pubmed is not None:
        _append_provider_attempt(
            attempts, pubmed, prefix={"via": "pubmed", "enrichment_only": True},
        )
        _merge_identified_retraction(enriched, pubmed, effective_ref)
        own_before = _identity_keys(selected_work_identity(enriched), effective_ref)
        _copy_verified_identifiers(
            enriched, pubmed, same_work=_shares_selected_identity(result, pubmed, effective_ref),
        )
        _remerge_after_own_record(enriched, own_before, attempts, effective_ref)
        _merge_admitted_title_aliases(enriched, pubmed, ref)
        if _describes_selected_work(result, pubmed, effective_ref):
            auxiliary_has_fulltext = _merge_content_facts(
                enriched, pubmed, via="pubmed",
                refined_by=pubmed.get("fulltext_exists_refined_by"),
            ) or auxiliary_has_fulltext
    has_fulltext = _links_have_fulltext(enriched.get("fulltext_links"))
    if (deferred_enrichers
            and not (enriched.get("abstract") and (has_fulltext or auxiliary_has_fulltext))):
        raise ProviderDeferredWork(
            kind="enrichment_provider", tasks=deferred_enrichers, state={
                "ref": dict(ref), "result": dict(result), "attempts": attempts,
                "enriched": dict(enriched), "effective_ref": dict(effective_ref),
                "auxiliary_has_fulltext": auxiliary_has_fulltext,
            },
        )
    return enriched
