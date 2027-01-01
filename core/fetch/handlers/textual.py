#!/usr/bin/env python3
# core/fetch/handlers/textual.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Textual (HTML) response handling for fetched candidates."""

from __future__ import annotations

import re
import urllib.parse

from core.fetch.handlers.contracts import FetchPipelineDeps, _failure
from core.infra import perf as _perf
from core.shared.url_text import is_readable_url


def _abstract_fetch_status(resolve_result: dict) -> str:
    """``abstract_only`` when the source genuinely has no full text, otherwise
    ``abstract_fallback`` (an abstract was reached but a fuller text may exist)."""
    return "abstract_only" if resolve_result.get("fulltext_exists") is False else "abstract_fallback"


def _abstract_identity_ok(
    identity_profile: dict | None,
    *,
    abstract_corroborated: bool = False,
) -> bool:
    """Keep landing abstracts tied to a verified work identity.

    A matched DOI/PMID/PMCID is decisive.  Identifierless landings may also be
    recovered through an exact title plus author/year, or an exact title on the
    explicitly cited route.  Any remaining landing needs corroboration from its
    extracted abstract; a shared host alone is intentionally not a route match.
    """
    profile = identity_profile or {}
    if profile.get("status") == "conflict":
        return False
    return bool(
        profile.get("status") == "matched"
        or (
            profile.get("title_match") is True
            and (
                profile.get("author_year_match") is True
                or profile.get("cited_route_match") is True
            )
        )
        or abstract_corroborated
    )


def _metadata_shell_abstract_ok(identity_profile: dict | None, abstract_source: str | None) -> bool:
    """Allow visible shell abstracts only for authoritative exact ID matches."""
    if abstract_source == "metadata":
        return True
    profile = identity_profile or {}
    scheme = profile.get("matched_scheme")
    identifier_sources = profile.get("expected_identifier_sources") or {}
    return bool(
        abstract_source == "visible"
        and profile.get("status") == "matched"
        and scheme in {"doi", "pmid", "pmcid"}
        and identifier_sources.get(scheme) in {"reference", "resolver"}
    )


def _html_library_metadata(html_text: str, final_url: str, meta: dict) -> dict[str, object]:
    """Project actual page metadata separately from the parsed citation."""
    from core.app.library.metadata import _safe_url
    from core.fetch.extraction import fetch_html

    def first(*keys: str) -> str | None:
        for key in keys:
            values = meta.get(key.lower(), []) if isinstance(meta, dict) else ()
            for value in values:
                if isinstance(value, str) and value.strip():
                    return " ".join(value.split())
        return None

    title = fetch_html.page_title(html_text) or first(
        "citation_title", "dc.title", "og:title", "twitter:title",
    )
    page_url = _safe_url(final_url)
    parsed_url = urllib.parse.urlsplit(page_url)
    website = parsed_url.hostname
    fields: dict[str, object] = {"url": page_url}
    if title:
        fields["title"] = title
    if website:
        fields["website"] = website
    for field, keys in (
        ("site_name", ("og:site_name", "application-name")),
        ("journal", ("citation_journal_title", "prism.publicationname", "journal_title")),
        ("volume", ("citation_volume", "prism.volume")),
        ("issue", ("citation_issue", "prism.number")),
        ("page_start", ("citation_firstpage", "citation_start_page", "prism.startingpage")),
        ("page_end", ("citation_lastpage", "citation_end_page", "prism.endingpage")),
        ("article_number", ("citation_article_number", "article-number")),
        ("publisher", ("citation_publisher", "dc.publisher", "publisher")),
        ("publication_date", ("article:published_time", "citation_publication_date", "dc.date", "date")),
        ("language", ("og:locale", "content-language")),
    ):
        value = first(*keys)
        if value:
            fields[field] = value
    authors = []
    for key in ("citation_author", "dc.creator", "author"):
        values = meta.get(key) if isinstance(meta, dict) else None
        if isinstance(values, list):
            authors.extend(" ".join(item.split()) for item in values if isinstance(item, str) and item.strip())
    if authors:
        fields["authors"] = authors
    work_type = first("og:type", "citation_publication_type")
    if work_type:
        fields["type"] = work_type
    return fields


def _redirect_route(url: str | None) -> tuple[str, str, str] | None:
    """Normalize only harmless URL spelling changes for redirect comparison."""
    if not is_readable_url(url):
        return None
    parsed = urllib.parse.urlsplit(str(url or ""))
    if not parsed.scheme or not parsed.hostname:
        return None
    host = parsed.hostname.lower().removeprefix("www.").rstrip(".")
    port = parsed.port
    if port not in (None, 80, 443):
        host = f"{host}:{port}"
    path = urllib.parse.unquote(parsed.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query = urllib.parse.urlencode(
        sorted(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)),
        doseq=True,
    )
    return host, path, query


def _is_soft_dead_link_redirect(
    *,
    requested_url: str,
    final_url: str,
    redirect_chain: list | None,
    status: int | None,
    content_kind: str,
    identity_profile: dict,
    abstract_entry: dict | None,
    paywalled: bool,
) -> bool:
    """Recognize an unrelated HTTP-200 redirect worth a bounded archive lookup.

    This is deliberately not a finding that the cited page no longer exists.
    It only distinguishes a materially different, identity-empty landing from
    harmless URL canonicalization so Wayback may try the original cited URL.
    """
    if (
        status != 200
        or not redirect_chain
        or content_kind != "landing_page"
        or abstract_entry is not None
        or paywalled
        or identity_profile.get("status") != "unconfirmed"
        or identity_profile.get("title_match")
        or identity_profile.get("author_year_match")
    ):
        return False
    requested_route = _redirect_route(requested_url)
    final_route = _redirect_route(final_url)
    return bool(requested_route and final_route and requested_route != final_route)


def _maybe_handle_textual_response(
    *,
    deps: FetchPipelineDeps,
    ref: dict,
    run_dir: str,
    resolve_result: dict,
    queue: list[dict],
    seen: set[str],
    failures: list[dict],
    method: str,
    strategy: str,
    requested_url: str,
    final_url: str,
    html_text: str,
    original_source_bytes: bytes | None = None,
    status: int | None,
    from_pdf_candidate: bool = False,
    content_version: str | None = None,
    candidate_context: dict | None = None,
    fallback_stage: str | None = None,
    redirect_chain: list | None = None,
) -> dict:
    with _perf.span("fetch_html_extract", ref.get("id")):
        meta = deps.meta_map(html_text)
        html_profile = deps.classify_html_content(final_url, html_text, meta)
    page_text = html_profile.get("page_text") or ""
    abstract_text = html_profile.get("abstract_text")
    abstract_source = html_profile.get("abstract_source")
    content_kind = html_profile.get("content_kind") or "landing_page"
    # Access wording read from the visible text is a paywall like the raw
    # markers.  A page gated only for lacking a body is not: it must not send
    # the fetch to Wayback for an open copy that never existed.
    paywalled = deps.is_paywalled_html(html_text) or html_profile.get("access_gated") == "access_wording"
    source_metadata = _html_library_metadata(html_text, final_url, meta)
    challenged = deps.is_challenge_html(html_text) or bool(
        callable(deps.is_challenge_url) and deps.is_challenge_url(final_url)
    )

    if challenged:
        if deps.remember_challenge_host is not None:
            deps.remember_challenge_host(
                final_url,
                profile="pdf" if from_pdf_candidate else "document",
                strategy=strategy,
            )
        failures.append(
            _failure(
                method,
                final_url,
                "publisher challenge page blocked automated retrieval",
                status=status,
            )
        )
        return {
            "result": None,
            "paywalled": paywalled,
            "abstract_entry": None,
            "abstract_reason": None,
            "last_identity": None,
            "trace_outcome": "challenge_blocked",
            "content_kind": content_kind,
            "html_profile": html_profile,
        }

    source_type = str(ref.get("source_type") or ref.get("source_kind") or "").strip().lower()
    explicit_webpage = (
        method == "reference_url"
        and bool(ref.get("url"))
        and source_type in {"webpage", "website", "web", "blog", "news", "documentation"}
    )
    if explicit_webpage and status != 200:
        failures.append(_failure(
            method, final_url,
            "explicit cited webpage did not return HTTP 200",
            status=status,
        ))
        return {
            "result": None,
            "paywalled": paywalled,
            "abstract_entry": None,
            "abstract_reason": None,
            "last_identity": {
                "status": "identity_inconclusive",
                "reason": "explicit cited webpage did not return HTTP 200",
                "reason_code": "cited_url_http_non_success",
            },
            "trace_outcome": "identity_inconclusive",
            "content_kind": content_kind,
            "html_profile": html_profile,
        }

    identity_profile = (
        deps.landing_identity_profile(
            ref, resolve_result, meta, candidate_context, requested_url, final_url
        )
        if callable(deps.landing_identity_profile)
        else {"status": "unconfirmed"}
    )
    if identity_profile.get("status") == "conflict":
        scheme = identity_profile.get("conflict_scheme") or "identifier"
        failures.append(_failure(
            method,
            final_url,
            f"landing page declared a conflicting {scheme}; not the cited work",
            status=status,
        ))
        return {
            "result": None,
            "paywalled": paywalled,
            "abstract_entry": None,
            "abstract_reason": None,
            "last_identity": {"status": "identity_mismatch", "reason": "landing page identifier conflict"},
            "trace_outcome": "identity_mismatch",
            "content_kind": content_kind,
            "html_profile": html_profile,
        }

    landing_deferred = deps.enqueue_landing_candidates(queue, seen, final_url, html_text, meta)
    last_identity = None
    # An error response is not the article, whatever its body carries (B8).
    http_success = isinstance(status, int) and 200 <= status < 300
    if content_kind == "fulltext_html" and not paywalled and not http_success:
        failures.append(_failure(
            method, final_url, "full-text page was served with an HTTP error status", status=status,
        ))
    if content_kind == "fulltext_html" and not paywalled and http_success:
        stored = deps.try_store_fulltext(
            run_dir,
            ref,
            resolve_result,
            page_text,
            method=method,
            source_ref=final_url,
            extract_method="html",
            original_source_bytes=original_source_bytes,
            original_file_format="html",
            source_metadata=source_metadata,
            corroborate_text=deps.identity_corroboration_text(page_text, meta),
            content_version=content_version,
            candidate_context=candidate_context,
            identity_extract_method="html",
            redirect_chain=redirect_chain,
        )
        if stored["status"] == "stored":
            aliases = list(dict.fromkeys(url for url in (requested_url, final_url) if url))
            if len(aliases) > 1:
                stored["source_aliases"] = aliases
            if identity_profile.get("canonical_doi"):
                stored["canonical_doi"] = identity_profile["canonical_doi"]
            stored["failures"] = failures
            return {
                "result": stored,
                "paywalled": paywalled,
                "abstract_entry": None,
                "abstract_reason": None,
                "last_identity": None,
                "trace_outcome": "stored",
                "content_kind": content_kind,
                "html_profile": html_profile,
                "landing_deferred": landing_deferred,
            }
        last_identity = stored
        failures.append(
            _failure(
                method,
                final_url,
                stored["reason"],
                corroborate_signal=stored.get("corroborate_signal"),
                corroborate_score=stored.get("corroborate_score"),
                html_content_kind=content_kind,
            )
        )

    if (
        content_kind == "landing_page"
        and explicit_webpage
        and status == 200
        and not paywalled
        and not html_profile.get("force_metadata_shell")
        and not html_profile.get("access_gated")
        and callable(deps.sustained_paragraph_profile)
        and callable(deps.explicit_cited_route_ok)
        and deps.explicit_cited_route_ok(ref, final_url, redirect_chain, resolve_result)
    ):
        recovery = deps.sustained_paragraph_profile(html_text)
        recovery_text = None
        extract_method = None
        if isinstance(recovery, dict) and recovery.get("eligible") is True:
            recovery_text = recovery.get("text")
            extract_method = "html:explicit-webpage-paragraph-fallback"
        elif isinstance(recovery, dict) and recovery.get("short_article_eligible") is True:
            cited_year = str(ref.get("year") or "").strip()
            article_metadata = any(
                str(value).strip().lower() == "article"
                for value in meta.get("og:type", [])
            )
            publication_year_match = bool(
                re.fullmatch(r"\d{4}", cited_year)
                and any(
                    re.match(rf"{re.escape(cited_year)}(?:-|$)", str(value).strip())
                    for value in meta.get("article:published_time", [])
                )
            )
            if (
                article_metadata
                and identity_profile.get("title_match") is True
                and identity_profile.get("cited_route_match") is True
                and publication_year_match
            ):
                recovery_text = recovery.get("candidate_text")
                extract_method = "html:explicit-webpage-short-article"
        if recovery_text and extract_method:
            stored = deps.try_store_fulltext(
                run_dir,
                ref,
                resolve_result,
                recovery_text,
                method=method,
                source_ref=final_url,
                extract_method=extract_method,
                original_source_bytes=original_source_bytes,
                original_file_format="html",
                source_metadata=source_metadata,
                corroborate_text=deps.identity_corroboration_text(recovery_text, meta),
                content_version=content_version,
                candidate_context=candidate_context,
                identity_extract_method=extract_method,
                redirect_chain=redirect_chain,
            )
            if stored["status"] == "stored":
                aliases = list(dict.fromkeys(
                    url for url in (requested_url, final_url) if url
                ))
                if len(aliases) > 1:
                    stored["source_aliases"] = aliases
                if identity_profile.get("canonical_doi"):
                    stored["canonical_doi"] = identity_profile["canonical_doi"]
                stored["failures"] = failures
                return {
                    "result": stored,
                    "paywalled": paywalled,
                    "abstract_entry": None,
                    "abstract_reason": None,
                    "last_identity": None,
                    "trace_outcome": "stored",
                    "content_kind": "fulltext_html",
                    "html_profile": html_profile,
                    "landing_deferred": landing_deferred,
                }
            last_identity = stored
            failures.append(
                _failure(
                    method,
                    final_url,
                    stored["reason"],
                    corroborate_signal=stored.get("corroborate_signal"),
                    corroborate_score=stored.get("corroborate_score"),
                    html_content_kind=content_kind,
                )
            )

    abstract_entry = None
    abstract_reason = None
    abstract_metadata = None
    abstract_method = None
    effective_content_kind = content_kind
    # A conflicting declared identifier is terminal. For otherwise unconfirmed
    # landings, use the existing corroborator on the explicit abstract itself.
    # Keep this dependency injected so callers/tests can preserve their source
    # policy without coupling the pipeline to resolve.sources.
    abstract_corroborated = False
    if abstract_text and callable(deps.abstract_corroborate):
        abstract_corroborated = bool(deps.abstract_corroborate(
            ref, abstract_text, resolve_result
        ))
    abstract_identity_ok = _abstract_identity_ok(
        identity_profile, abstract_corroborated=abstract_corroborated
    )
    abstract_allowed_on_shell = (
        content_kind != "metadata_shell"
        or _metadata_shell_abstract_ok(identity_profile, abstract_source)
    )
    if (
        abstract_text
        and abstract_identity_ok
        and abstract_allowed_on_shell
        and not html_profile.get("force_metadata_shell")
    ):
        abstract_entry = deps.store_if_new_abstract(
            run_dir,
            ref,
            deps.origin_for_method(method, resolve_result),
            abstract_text,
            final_url,
        )
        if (
            abstract_entry is not None
            and content_kind == "metadata_shell"
            and abstract_source == "visible"
        ):
            # Preserve the conservative raw classification in ``html_profile``.
            # Once its visible abstract has passed the authoritative identity
            # gate and has actually been stored, report the accepted tier in
            # the fetch trace rather than leaving it labelled as a shell.
            effective_content_kind = "abstract_html"
        abstract_reason = (
            "landing page exposed only an abstract"
            if paywalled
            else (
                "landing page yielded abstract but no corroborated OA full text"
                if content_kind != "metadata_shell"
                else "metadata landing page exposed an abstract but not the article body"
            )
        )
        # Name the fallback stage the abstract came from, when it came from one.
        # "landing" stays the label for a page reached the ordinary way; only a
        # stage that reads something other than the live publisher page — an
        # archived snapshot — needs to say so, because a report that calls that
        # "landing" misstates what was actually read.
        abstract_method = fallback_stage or None
        abstract_metadata = {
            "source_aliases": list(dict.fromkeys(
                url for url in (requested_url, final_url) if url
            )),
            "canonical_doi": identity_profile.get("canonical_doi"),
            "article_id": identity_profile.get("article_id"),
            "citation_pdf_url": identity_profile.get("pdf_url"),
        }
    elif content_kind == "metadata_shell":
        failures.append(
            _failure(
                method,
                final_url,
                html_profile.get("shell_reason")
                or "metadata landing page did not expose article text",
                status=status,
                html_content_kind=content_kind,
                has_pdf_link=html_profile.get("has_pdf_link"),
                shell_markers=html_profile.get("shell_markers"),
                page_chars=html_profile.get("page_chars"),
                abstract_chars=html_profile.get("abstract_chars"),
            )
        )

    if from_pdf_candidate:
        failures.append(
            _failure(
                method,
                final_url,
                "pdf candidate resolved to HTML landing page",
                status=status,
                html_content_kind=content_kind,
            )
        )

    if _is_soft_dead_link_redirect(
        requested_url=requested_url,
        final_url=final_url,
        redirect_chain=redirect_chain,
        status=status,
        content_kind=content_kind,
        identity_profile=identity_profile,
        abstract_entry=abstract_entry,
        paywalled=paywalled,
    ):
        failures.append(
            _failure(
                method,
                final_url,
                "live cited URL redirected to an unrelated landing page",
                status=status,
                reason_code="soft_dead_link_redirect",
                requested_url=requested_url,
            )
        )

    return {
        "result": None,
        "paywalled": paywalled,
        "abstract_entry": abstract_entry,
        "abstract_reason": abstract_reason,
        "abstract_metadata": abstract_metadata,
        "abstract_method": abstract_method,
        "last_identity": last_identity,
        "content_kind": effective_content_kind,
        "html_profile": html_profile,
        "identity_profile": identity_profile,
        "metadata_shell": (
            {
                "method": method,
                "url": final_url,
                "reason": html_profile.get("shell_reason")
                or "metadata landing page did not expose article text",
                "has_pdf_link": html_profile.get("has_pdf_link"),
                "shell_markers": html_profile.get("shell_markers"),
            }
            if content_kind == "metadata_shell" and abstract_entry is None
            else None
        ),
        "landing_deferred": landing_deferred,
        "trace_outcome": (
            _abstract_fetch_status(resolve_result)
            if abstract_entry is not None
            # The store already decided *why* the candidate was refused — an
            # identity mismatch and a cited-URL route mismatch are different
            # verdicts.  Flattening both to "identity_mismatch" here loses that
            # in the recorded trace, which is the only evidence a later reader
            # has, so carry the store's own status through.
            else (last_identity.get("status") or "identity_mismatch")
            if last_identity is not None
            else "metadata_shell"
            if content_kind == "metadata_shell"
            else "landing_no_store"
        ),
    }
