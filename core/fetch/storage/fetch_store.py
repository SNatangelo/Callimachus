#!/usr/bin/env python3
# core/fetch/storage/fetch_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Storage and corroboration entry point for deterministic source fetches."""

from __future__ import annotations
import hashlib  # noqa: F401
import os  # noqa: F401
import re  # noqa: F401
import tempfile  # noqa: F401
import urllib.parse  # noqa: F401
import unicodedata  # noqa: F401
from xml.etree import ElementTree as ET  # noqa: F401
from core.shared.preprint_content import preprint_content_identity  # noqa: F401
from core.fetch.admission import identity_warnings as _identity_warnings
try:
    from core.fetch.storage import content_store as _content_store
except ImportError:
    from storage import content_store as _content_store
try:
    from core.resolve import sources as _sources
except ImportError:
    import sources as _sources
try:
    from core.parse import source_text as _source_text
except ImportError:
    import source_text as _source_text
try:
    from core.fetch.extraction.document_relation import document_relation_probe
    from core.fetch.extraction.pdf import _quality as _prepared_text_quality
    from core.fetch.extraction.pdf_extent import extent_rejection_fields, pdf_extent_issue
except ImportError:
    from extraction.document_relation import document_relation_probe  # type: ignore
    from extraction.pdf import _quality as _prepared_text_quality  # type: ignore
    from extraction.pdf_extent import extent_rejection_fields, pdf_extent_issue  # type: ignore
from core.fetch.storage.fetch_ids import (  # noqa: F401
    _DOI_IN_TEXT_RE, _acl_id, _arxiv_id, _arxiv_latest_version, _candidate_identifiers, _doi_values_in_text, _normalise_doi,
    _resolve_has_hard_identity_conflict, _resolved_doi_values,
)
from core.fetch.storage.fetch_corroboration import citation_only_recheck, corroborate_document
from core.fetch.storage.fetch_cited_route import (  # noqa: F401
    _WEB_LIKE_SOURCE_TYPES, _canonical_cited_route, _cited_landing_pdf_identity, _explicit_cited_route_matches,
    _explicit_cited_route_ok, _identity_preserving_redirect, _last_path_segment, _same_origin, _source_type, corroborated,
    explicit_cited_url_requires_identity, is_doi_url, is_explicit_cited_url,
    only_names_the_work,
)
from core.fetch.storage.fetch_exact_identity import (  # noqa: F401
    _doi_anchored_resolved_candidate_probe, _exact_acl_source_identity, _exact_arxiv_source_identity, _exact_author_copy_identity,
    _trusted_springer_jats_front_confirmed,
)
from core.fetch.storage.fetch_official_identity import (  # noqa: F401
    _cited_first_author, _exact_official_curated_document_identity, _exact_openai_report_document_identity,
    _neurips_exact_title_prefix_with_proceedings_tail, _official_proceedings_document_identity,
    _official_route_first_author_matches,
)
from core.fetch.storage.fetch_origin import (  # noqa: F401
    _web_search_identity, abstract_origin, abstract_source_ref, metadata_origin, origin_for_method, store_if_new_abstract,
    store_resolver_abstract_if_present,
)
from core.fetch.storage import fetch_web_locate_identity as _web_locate_identity
from core.resolve.agent_page_note import agent_page_title_only
from core.fetch.storage.fetch_library import (  # noqa: F401
    _STORAGE_PROVENANCE_FIELDS, _explicit_arxiv_revision_rejection, _explicit_preprint_revision_rejection,
    _library_ref_for_resolution, _record_fulltext_in_library, _store_prepared_fulltext, _validated_storage_provenance,
)


def _stored_result(
    entry: dict, *, method: str, source_ref: str, sig: str, score: float,
    corroboration: dict, identity_probe: dict, extract_method: str | None,
    extra: dict,
) -> dict:
    """The stored result of a corroborated document; ``extra`` keeps the caller's key order."""
    result = {
        "status": "stored",
        "stored_as": entry["stored_as"],
        "method": method,
        "pdf_url": source_ref,
        "corroborate_signal": sig,
        "corroborate_score": score,
        # A stored source records that it was corroborated, but not which
        # check answered nor which title the identity probe compared against.
        # Without those, a wrong attribution cannot be audited afterwards -
        # and inferring the branch from the signal alone gave the wrong answer
        # on the only rows where it mattered.
        "corroborate_branch": corroboration.get("branch"),
        "corroborate_resolve_status": corroboration.get("resolve_status"),
        "identity_reason_code": identity_probe.get("reason_code"),
        "identity_expected_title_source": identity_probe.get("expected_title_source"),
        "identity_probe": identity_probe,
        **extra,
    }
    if entry.get("content_version"):
        result["content_version"] = entry["content_version"]
    if extract_method:
        result["extract_method"] = extract_method
    return result


def try_store_fulltext(
    run_dir: str,
    ref: dict,
    resolve_result: dict,
    text: str,
    *,
    method: str,
    source_ref: str,
    extract_method: str | None = None,
    identity_extract_text: str | None = None,
    corroborate_text: str | None = None,
    content_version: str | None = None,
    candidate_context: dict | None = None,
    identity_extract_method: str | None = None,
    extraction_flags: list[str] | None = None,
    redirect_chain: list | None = None,
    storage_provenance: dict | None = None,
    identity_attested: bool = False,
    original_source_path: str | None = None,
    original_source_bytes: bytes | None = None,
    original_file_format: str | None = None,
    source_metadata: dict | None = None,
    arxiv_version_get=None,
    accepted_identity_warnings: tuple[str, ...] = (),
) -> dict:
    storage_provenance = _validated_storage_provenance(storage_provenance)
    accepted_identity_warnings = _identity_warnings.validated(accepted_identity_warnings)
    if accepted_identity_warnings and not identity_attested:
        raise ValueError("only a user-attested text accepts identity warnings")
    # A document the user supplied certifies its own identity: the A6 refusals
    # (supplementary-information relation, PDF extent, arXiv route evidence) do not apply.
    user_supplied = storage_provenance.get("supplied_by") == "user"
    library_store_kwargs = {
        "resolve_result": resolve_result,
        "original_source_path": original_source_path,
        "original_source_bytes": original_source_bytes,
        "original_file_format": original_file_format,
        "source_metadata": source_metadata,
    }
    if type(identity_attested) is not bool:
        raise ValueError("identity_attested must be boolean")
    if identity_attested and not (
        storage_provenance.get("mapping") == "controlled_task_answer"
        and storage_provenance.get("supplied_by") == "user"
        and str(storage_provenance.get("supplied_via") or "").startswith("controlled_task_answer:")
    ):
        raise ValueError("identity attestation requires authenticated controlled task provenance")
    revision_rejection = _explicit_preprint_revision_rejection(
        ref, source_ref, identity_attested=identity_attested,
    )
    if revision_rejection is not None:
        return {"method": method, **revision_rejection}
    revision_rejection = _explicit_arxiv_revision_rejection(
        ref, source_ref, text,
    )
    if revision_rejection is not None:
        return {"method": method, **revision_rejection}
    # Identity checks below deliberately use the native extraction, including
    # front matter and references.  The text persisted for verify is prepared
    # separately: it is source prose, not a bibliography for the LLM to read.
    verify_text, preparation = _source_text.prepare_for_verify(
        text, format_hint=extract_method)
    if not verify_text:
        return {
            "status": "quality_error",
            "method": method,
            "reason": "source body was empty after canonical preparation",
            "reason_code": "empty_prepared_source",
        }
    native_quality_ok = _prepared_text_quality(text)
    prepared_quality_ok = _prepared_text_quality(verify_text)
    preparation["native_quality_ok"] = bool(native_quality_ok)
    preparation["prepared_quality_ok"] = bool(prepared_quality_ok)
    extent_issue: str | None = None  # set once the operator-attested branch has returned

    def _quality_rejection(**identity: object) -> dict:
        transformed_loss = native_quality_ok and not prepared_quality_ok
        result = {
            "status": "quality_error",
            "method": method,
            "reason": (
                "source body fell below the full-text quality gate after "
                "canonical preparation"
                if transformed_loss
                else "source text did not pass the full-text quality gate"
            ),
            "reason_code": (
                "prepared_source_below_quality_threshold"
                if transformed_loss
                else "source_below_quality_threshold"
            ),
            "preparation": preparation,
        }
        if prepared_quality_ok and extent_issue:
            result.update(extent_rejection_fields(extent_issue))
        result.update({key: value for key, value in identity.items() if value is not None})
        return result

    # If a healthy native extraction became unhealthy during preparation, the
    # transformation itself is the primary diagnosis; no identity work is
    # needed.  Native low-text inputs continue through the read-only identity
    # probe below, but every storage branch still rejects them.
    if native_quality_ok and not prepared_quality_ok:
        return _quality_rejection()

    document_relation = document_relation_probe(ref, text)
    if document_relation["decision"] == "incompatible" and not (
        user_supplied and document_relation["reason_code"] == "supplementary_information_not_cited_work"
    ):
        return {
            "status": "identity_mismatch",
            "method": method,
            "reason": document_relation["reason"],
            "reason_code": document_relation["reason_code"],
            "document_relation": document_relation,
        }
    if identity_attested:
        if not prepared_quality_ok:
            return _quality_rejection()
        entry = _store_prepared_fulltext(
            run_dir, ref, origin_for_method(method, resolve_result, candidate_context), verify_text,
            preparation=preparation, extraction_flags=extraction_flags,
            extraction_method=extract_method, storage_provenance={
                **storage_provenance, "mapping": "operator_attested",
            }, source_ref=source_ref, signal="operator_confirmation", score=1.0,
            identity_status="operator_attested",
            identity_note=_identity_warnings.identity_note(accepted_identity_warnings),
            accepted_identity_warnings=accepted_identity_warnings,
            content_version=content_version,
            arxiv_version_get=arxiv_version_get,
            **library_store_kwargs,
        )
        store_resolver_abstract_if_present(run_dir, ref, resolve_result)
        return {
            "status": "stored", "stored_as": entry["stored_as"], "method": method,
            "pdf_url": source_ref, "corroborate_signal": "operator_confirmation",
            "corroborate_score": 1.0, "identity_status": "operator_attested",
            "document_relation": document_relation, "source_preparation": preparation,
        }

    if original_file_format == "pdf" and original_source_path and not user_supplied:
        extent_issue = pdf_extent_issue(original_source_path, ref, resolve_result, extract_method=extract_method)
    if not user_supplied and only_names_the_work(ref, method, source_ref, resolve_result):
        return {
            "status": "identity_inconclusive", "method": method, "reason_code": "cited_page_only_names_work",
            "reason": "the cited page only names or links to the work; its text is not the text of the work",
        }
    explicit_cited_url = is_explicit_cited_url(ref, method)
    explicit_cited_url_eligible = (
        explicit_cited_url
        and not explicit_cited_url_requires_identity(ref, resolve_result)
    )
    # Literal route match is the primary trust path; a redirect that is not a
    # literal match can still qualify when it is provably identity-preserving
    # (permanent redirect, not onto the site root, same last path segment) —
    # e.g. a repository transfer. See `_identity_preserving_redirect`.
    explicit_cited_url_route_ok = explicit_cited_url_eligible and _explicit_cited_route_ok(
        ref, source_ref, redirect_chain, resolve_result
    )
    if explicit_cited_url_eligible and not explicit_cited_url_route_ok:
        return {
            "status": "identity_inconclusive",
            "method": method,
            "reason": (
                "explicit cited webpage redirected to a different route; "
                "a host-only redirect cannot establish source identity"
            ),
            "reason_code": "cited_url_route_mismatch",
        }
    if explicit_cited_url_route_ok:
        if not prepared_quality_ok or extent_issue:
            return _quality_rejection(
                corroborate_signal="url",
                corroborate_score=1.0,
            )
        origin = origin_for_method(method, resolve_result, candidate_context)
        entry = _store_prepared_fulltext(
            run_dir,
            ref,
            origin,
            verify_text,
            preparation=preparation,
            extraction_flags=extraction_flags,
            extraction_method=extract_method,
            storage_provenance=storage_provenance,
            source_ref=source_ref,
            mapping="cited_url",
            signal="url",
            score=1.0,
            identity_status="cited_url_reachable",
            identity_note=("URL explicitly cited in the manuscript; the retrieved text "
                           "is anchored to that cited URL rather than inferred from "
                           "bibliographic metadata"),
            arxiv_version_get=arxiv_version_get,
            **library_store_kwargs,
        )
        store_resolver_abstract_if_present(run_dir, ref, resolve_result)
        result = {
            "status": "stored",
            "stored_as": entry["stored_as"],
            "method": method,
            "pdf_url": source_ref,
            "corroborate_signal": "url",
            "corroborate_score": 1.0,
            "identity_probe": {
                "ok": True,
                "decision": "confirmed",
                "reason": (
                    "identity is anchored to the exact URL explicitly cited "
                    "in the manuscript"
                ),
                "reason_code": "identity_confirmed_explicit_cited_url",
            },
            "document_relation": document_relation,
            "source_preparation": preparation,
        }
        if extract_method:
            result["extract_method"] = extract_method
        return result
    # Landing metadata can corroborate a declared DOI/PMID, but it is not part of
    # the retrieved document.  A landing page must not supply a title that then
    # confirms an unrelated native body, so all document/provenance checks use
    # the native extraction only.
    document_identity_text = identity_extract_text or text
    web_located = (candidate_context or {}).get("web_located") is True
    hard_resolve_conflict = _resolve_has_hard_identity_conflict(resolve_result)
    citation_conflict_probe = None
    if hard_resolve_conflict:
        # A conflicting resolver candidate may not vouch for the document.  The
        # document can still prove itself directly against the citation's own
        # title/author (for example an exact Adam manuscript recovered from an
        # author repository).  Do not pass resolver or candidate context into
        # this escape hatch: that would make the conflicting candidate circular.
        citation_conflict_probe = _sources.document_identity_probe(
            ref, document_identity_text, None, None
        )
        citation_title_source = citation_conflict_probe.get("expected_title_source")
        citation_identity_confirmed = bool(
            citation_conflict_probe.get("ok")
            and citation_conflict_probe.get("decision") == "confirmed"
            and citation_conflict_probe.get("author_ok") is not False
            and citation_title_source
            in {"citation", "citation_quoted", "citation_raw_entry"}
        )
        if not citation_identity_confirmed:
            return {
                "status": "identity_mismatch",
                "method": method,
                "reason": (
                    "resolver metadata has hard conflicts with the cited work; "
                    "the document did not independently confirm the citation identity"
                ),
                "reason_code": "resolve_metadata_identity_conflict",
                "identity_probe": citation_conflict_probe,
            }
    # Which check answered, and what the resolution's status was at that moment.
    # The signal alone cannot tell the citation's own DOI from one the resolver
    # discovered, so a stored manifest row cannot be audited after the fact.
    identity_resolution = None if hard_resolve_conflict else resolve_result
    identity_candidate_context = None if hard_resolve_conflict else candidate_context
    sig, score, corroboration = corroborate_document(
        ref, document_identity_text, identity_resolution, corroborate_text
    )
    citation_probe = citation_conflict_probe or _sources.document_identity_probe(
        ref, document_identity_text, identity_resolution, None
    )
    # This probe intentionally excludes resolver/candidate metadata.  The
    # cited-landing exception rests on the citation's own title plus the PDF's
    # front matter, never on a tautological author or resolver signal.
    cited_landing_pdf_probe = None
    if (candidate_context or {}).get("cited_landing_pdf") is True:
        cited_landing_pdf_probe = _sources.document_identity_probe(
            ref, document_identity_text, None, None
        )
    citation_probe_confirmed = bool(
        citation_probe.get("ok")
        and citation_probe.get("decision") == "confirmed"
        and citation_probe.get("author_ok") is not False
        and citation_probe.get("reason_code") != "identity_confirmed_no_expected_title"
        and citation_probe.get("expected_title_source")
        in {"citation", "citation_quoted", "citation_raw_entry"}
    )
    cited_route_identity_confirmed = bool(
        explicit_cited_url
        and explicit_cited_url_requires_identity(ref, resolve_result)
        and _explicit_cited_route_ok(ref, source_ref, redirect_chain, resolve_result)
        and not hard_resolve_conflict
        and citation_probe_confirmed
    )
    identity_probe = (
        citation_probe
        if citation_probe_confirmed
        else _sources.document_identity_probe(
            ref, document_identity_text, identity_resolution, identity_candidate_context
        )
    )
    decision = identity_probe.get("decision") or (
        "confirmed" if identity_probe.get("ok") else "inconclusive"
    )
    doi_anchored_candidate_probe = (
        _doi_anchored_resolved_candidate_probe(
            ref, resolve_result, candidate_context, document_identity_text
        )
        if decision == "inconclusive"
        else None
    )
    if doi_anchored_candidate_probe is not None:
        identity_probe = doi_anchored_candidate_probe
        decision = "confirmed"
    exact_arxiv_id = _exact_arxiv_source_identity(
        ref, resolve_result, candidate_context, source_ref, identity_probe,
        user_supplied=user_supplied,
    )
    exact_acl_id = _exact_acl_source_identity(
        ref, resolve_result, candidate_context, source_ref
    )
    author_copy_identity = _exact_author_copy_identity(
        ref, resolve_result, candidate_context, source_ref, document_identity_text
    )
    official_curated_document_identity = _exact_official_curated_document_identity(
        ref, resolve_result, candidate_context, source_ref, document_identity_text
    )
    openai_report_document_identity = _exact_openai_report_document_identity(
        ref, resolve_result, candidate_context, source_ref, document_identity_text
    )
    official_proceedings_document_identity = _official_proceedings_document_identity(
        ref, resolve_result, candidate_context, source_ref, document_identity_text
    )
    cited_landing_pdf_identity = _cited_landing_pdf_identity(
        ref,
        resolve_result,
        candidate_context,
        source_ref,
        method,
        cited_landing_pdf_probe,
    )
    if cited_landing_pdf_identity:
        identity_probe = dict(cited_landing_pdf_probe)
        decision = "confirmed"
    fallback_kind = (
        "doi_anchored_resolved_candidate" if doi_anchored_candidate_probe else
        "exact_arxiv_id" if exact_arxiv_id else
        "exact_acl_id" if exact_acl_id else
        "exact_author_copy" if author_copy_identity else
        "exact_official_curated_document"
        if (
            official_curated_document_identity
            or openai_report_document_identity
            or official_proceedings_document_identity
        ) else "cited_landing_pdf" if cited_landing_pdf_identity else None
    )
    strong_fallback = bool(
        fallback_kind
        and decision != "rejected"
        and not (candidate_context or {}).get("context_conflict")
        and not (candidate_context or {}).get("identity_conflict")
        and not _resolve_has_hard_identity_conflict(resolve_result)
    )
    if not corroborated(sig, score) and not strong_fallback:
        return {
            "status": "identity_mismatch",
            "method": method,
            "reason": "downloaded text did not corroborate the cited source identity",
            "reason_code": "identity_corroboration_insufficient",
            "corroborate_signal": sig,
            "corroborate_score": score,
            "corroborate_branch": corroboration.get("branch"),
            "corroborate_resolve_status": corroboration.get("resolve_status"),
            "identity_probe": identity_probe,
        }
    # A non-record version (preprint / accepted manuscript) has a different DOI than the
    # cited work, so identifier match cannot vouch for it: re-check identity at a higher
    # bar before accepting it, to avoid latching onto a different paper with a similar title.
    if (
        content_version in _sources.NON_RECORD_VERSIONS
        and sig not in ("doi", "pmid")
        and not strong_fallback
        and not _sources.preprint_identity_ok(ref, document_identity_text)
    ):
        return {
            "status": "identity_mismatch",
            "method": method,
            "reason": (
                "preprint candidate did not meet the stricter title/author identity bar "
                "required for a non-record version"
            ),
            "corroborate_signal": sig,
            "corroborate_score": score,
            "corroborate_branch": corroboration.get("branch"),
            "corroborate_resolve_status": corroboration.get("resolve_status"),
            "reason_code": "preprint_identity_insufficient",
        }
    provenance_relation = _sources.infer_provenance_relation(
        ref,
        document_identity_text,
        content_version=content_version,
    )
    if (
        decision == "confirmed"
        and (candidate_context or {}).get("context_conflict")
        and sig not in ("doi", "pmid")
        and identity_probe.get("author_ok") is not True
    ):
        decision = "inconclusive"
        identity_probe = dict(identity_probe)
        identity_probe.update({
            "ok": False,
            "decision": "inconclusive",
            "reason_code": "candidate_context_conflict",
            "reason": (
                "conflicting identities were attached to this URL and the cited author "
                "was not confirmed in the document front matter"
            ),
        })
    if strong_fallback and decision != "rejected":
        decision = "confirmed"
        identity_probe = dict(identity_probe)
        if fallback_kind == "doi_anchored_resolved_candidate":
            sig, score = "doi", 1.0
            reason_code = "identity_confirmed_doi_anchored_resolved_candidate"
            reason = (
                "citation DOI, resolved DOI, candidate DOI, and native document "
                "front matter confirmed the resolved candidate title"
            )
        elif fallback_kind == "exact_arxiv_id":
            sig, score = "arxiv_id", 1.0
            reason_code = "identity_confirmed_exact_arxiv_id"
            reason = f"source URL arXiv ID {exact_arxiv_id} exactly matched expected identity"
        elif fallback_kind == "exact_acl_id":
            sig, score = "acl_id", 1.0
            reason_code = "identity_confirmed_exact_acl_id"
            reason = f"ACL Anthology ID {exact_acl_id} exactly matched expected identity"
        elif fallback_kind == "exact_official_curated_document":
            sig, score = "official_curated_document", 1.0
            reason_code = "identity_confirmed_exact_official_curated_document"
            reason = (
                "exact official curated-document route, catalogue metadata, and "
                "front-matter title/institution signal confirmed a layout-split document"
            )
        elif fallback_kind == "cited_landing_pdf":
            sig, score = "cited_landing_pdf", 1.0
            reason_code = "identity_confirmed_cited_landing_pdf"
            reason = (
                "a normal same-origin PDF anchor from the exact cited landing route "
                "and the citation-owned front-matter title confirmed the document"
            )
        else:
            sig, score = "author_copy", 1.0
            reason_code = "identity_confirmed_exact_author_copy"
            reason = (
                "exact candidate DOI, author-owned URL, cited author and title tokens "
                "confirmed a layout-split author copy"
            )
        identity_probe.update({
            "ok": True,
            "decision": "confirmed",
            "reason_code": reason_code,
            "reason": reason,
            "fallback_confirmation": fallback_kind,
        })
    if decision != "confirmed":
        if (
            decision == "inconclusive"
            and explicit_cited_url
            and explicit_cited_url_requires_identity(ref, resolve_result)
        ):
            if not prepared_quality_ok or extent_issue:
                return _quality_rejection(
                    corroborate_signal=sig,
                    corroborate_score=score,
                    identity_probe=identity_probe,
                )
            inconclusive, sig, score, corroboration = citation_only_recheck(
                ref, document_identity_text, method, identity_probe, sig, score, corroboration
            )
            if inconclusive is not None:
                return inconclusive
            origin = origin_for_method(method, resolve_result, candidate_context)
            entry = _store_prepared_fulltext(
                run_dir,
                ref,
                origin,
                verify_text,
                preparation=preparation,
                extraction_flags=extraction_flags,
                extraction_method=extract_method,
                storage_provenance=storage_provenance,
                source_ref=source_ref,
                mapping="cited_url",
                signal=sig,
                score=score,
                identity_status="cited_url_unconfirmed",
                identity_note=(
                    "URL explicitly cited in the manuscript; the retrieved text "
                    "corroborated the cited source broadly, but document front matter "
                    "did not confidently confirm the expected source identity"
                ),
                content_version=content_version,
                provenance_relation=provenance_relation,
                arxiv_version_get=arxiv_version_get,
                **library_store_kwargs,
            )
            result = _stored_result(
                entry, method=method, source_ref=source_ref, sig=sig, score=score,
                corroboration=corroboration, identity_probe=identity_probe,
                extract_method=extract_method, extra={
                    "identity_status": "cited_url_unconfirmed",
                    "document_relation": document_relation,
                    "source_preparation": preparation,
                },
            )
            store_resolver_abstract_if_present(run_dir, ref, resolve_result)
            return result
        if _web_search_identity(resolve_result) and decision != "rejected" and not web_located:
            # Institutional / grey-literature report recovered by web search: the
            # resolver already discriminated an authoritative, institution-coherent,
            # title-coherent source. Front matter could not independently confirm the
            # identity (no DOI/PMID), but it did not contradict it either, so the text
            # is stored as externally-corroborated — usable for verification, yet
            # capped in reliability so the claim can never be fully green.
            if not prepared_quality_ok or extent_issue:
                return _quality_rejection(
                    corroborate_signal=sig,
                    corroborate_score=score,
                    identity_probe=identity_probe,
                )
            inconclusive, sig, score, corroboration = citation_only_recheck(
                ref, document_identity_text, method, identity_probe, sig, score, corroboration
            )
            if inconclusive is not None:
                return inconclusive
            origin = origin_for_method(method, resolve_result, candidate_context)
            entry = _store_prepared_fulltext(
                run_dir,
                ref,
                origin,
                verify_text,
                preparation=preparation,
                extraction_flags=extraction_flags,
                extraction_method=extract_method,
                storage_provenance=storage_provenance,
                source_ref=source_ref,
                mapping="web",
                signal=sig,
                score=score,
                identity_status="externally_corroborated_text",
                identity_note=(
                    "recovered from an authoritative web source matching the cited "
                    "institution and title; usable for claim verification, but its "
                    "identity was established by web search of a non-scholarly, "
                    "link-less citation, not by a strong identifier or scholarly index"
                ),
                content_version=content_version,
                provenance_relation=provenance_relation,
                arxiv_version_get=arxiv_version_get,
                **library_store_kwargs,
            )
            result = _stored_result(
                entry, method=method, source_ref=source_ref, sig=sig, score=score,
                corroboration=corroboration, identity_probe=identity_probe,
                extract_method=extract_method, extra={
                    "identity_status": "externally_corroborated_text",
                    "document_relation": document_relation,
                    "source_preparation": preparation,
                },
            )
            store_resolver_abstract_if_present(run_dir, ref, resolve_result)
            return result
        return {
            "status": (
                "identity_mismatch" if decision == "rejected" else "identity_inconclusive"
            ),
            "method": method,
            "reason": identity_probe.get("reason")
            or "document front matter did not match the cited source identity",
            "corroborate_signal": sig,
            "corroborate_score": score,
            "corroborate_branch": corroboration.get("branch"),
            "corroborate_resolve_status": corroboration.get("resolve_status"),
            "identity_probe": identity_probe,
            "reason_code": identity_probe.get("reason_code"),
        }
    origin = origin_for_method(method, resolve_result, candidate_context)
    mapping = (
        "cited_url" if explicit_cited_url else
        "cited_landing_pdf" if fallback_kind == "cited_landing_pdf" else
        ("auto" if sig in ("doi", "pmid") else "tokens")
    )
    identity_status = None
    identity_note = None
    if fallback_kind == "exact_acl_id":
        identity_status = "exact_acl_id_confirmed"
        identity_note = identity_probe.get("reason")
    elif explicit_cited_url:
        identity_status = "cited_url_reachable"
        identity_note = (
            "URL explicitly cited in the manuscript; the retrieved text also "
            "corroborated the cited source identity in document front matter"
        )
    elif fallback_kind == "exact_arxiv_id":
        identity_status = "exact_arxiv_id_confirmed"
        identity_note = identity_probe.get("reason")
    elif fallback_kind == "doi_anchored_resolved_candidate":
        identity_status = "doi_anchored_resolved_candidate_confirmed"
        identity_note = identity_probe.get("reason")
    elif _trusted_springer_jats_front_confirmed(
        ref,
        resolve_result,
        candidate_context,
        source_ref,
        identity_extract_text,
        identity_extract_method,
        extract_method,
        method,
        decision,
    ):
        identity_status = "trusted_springer_jats_front_confirmed"
        identity_note = identity_probe.get("reason")
    elif fallback_kind == "exact_author_copy":
        identity_status = "exact_author_copy_confirmed"
        identity_note = identity_probe.get("reason")
    elif fallback_kind == "exact_official_curated_document":
        identity_status = "exact_official_curated_document_confirmed"
        identity_note = identity_probe.get("reason")
    elif fallback_kind == "cited_landing_pdf":
        identity_status = "cited_landing_pdf_confirmed"
        identity_note = identity_probe.get("reason")
    elif _web_search_identity(resolve_result):
        # Web-recovered institutional report: even when front matter corroborated
        # the identity, the resolution route was a web search of a non-scholarly,
        # link-less citation — cap it as externally-corroborated so it never greens.
        identity_status = "externally_corroborated_text"
        identity_note = (
            "recovered from an authoritative web source matching the cited "
            "institution and title; identity established by web search of a "
            "non-scholarly, link-less citation, not by a strong identifier"
        )
    if web_located:
        located_decision, located_note = _web_locate_identity.web_located_identity(
            ref, resolve_result, document_identity_text, original_file_format, text
        )
        if located_decision == "rejected":
            return {
                "status": "identity_mismatch", "method": method, "reason": located_note,
                "reason_code": "web_located_listing", "corroborate_signal": sig,
                "corroborate_score": score, "identity_probe": identity_probe,
            }
        origin = _web_locate_identity.ORIGIN
        if located_decision == "capped":
            mapping, identity_status = "web", _web_locate_identity.CAPPED_STATUS
        identity_note = identity_note if identity_status and located_decision == "admitted" else located_note
    if not prepared_quality_ok or extent_issue:
        return _quality_rejection(
            corroborate_signal=sig,
            corroborate_score=score,
            identity_probe=identity_probe,
        )
    stored_signal, stored_score = sig, score
    if cited_route_identity_confirmed and identity_status == "cited_url_reachable":
        # The exact cited route plus a citation-owned native front-matter probe
        # is the URL identity receipt. Keep token corroboration in the Fetch
        # result for diagnostics, but persist the independent route proof.
        stored_signal, stored_score = "url", 1.0
    identity_note = identity_note or agent_page_title_only(identity_status, storage_provenance, stored_signal, identity_probe)
    entry = _store_prepared_fulltext(
        run_dir,
        ref,
        origin,
        verify_text,
        preparation=preparation,
        extraction_flags=extraction_flags,
        extraction_method=extract_method,
        storage_provenance=storage_provenance,
        source_ref=source_ref,
        mapping=mapping,
        signal=stored_signal,
        score=stored_score,
        identity_status=identity_status,
        identity_note=identity_note,
        content_version=content_version,
        provenance_relation=provenance_relation,
        arxiv_version_get=arxiv_version_get,
        **library_store_kwargs,
    )
    store_resolver_abstract_if_present(run_dir, ref, resolve_result)
    result = _stored_result(
        entry, method=method, source_ref=source_ref, sig=sig, score=score,
        corroboration=corroboration, identity_probe=identity_probe,
        extract_method=extract_method, extra={
            "document_relation": document_relation,
            "source_preparation": preparation,
            **({"identity_status": identity_status} if identity_status else {}),
        },
    )
    if identity_extract_method:
        result["identity_extract_method"] = identity_extract_method
        result["stored_extract_method"] = extract_method or method
    return result
