# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Task, bibliography and navigation view builders plus capture-queue request builders."""
from __future__ import annotations

import os
import urllib.parse
from pathlib import Path
from typing import Any, TYPE_CHECKING

from core.app.browser_capture.validation import BrowserCaptureError, _HEX_256, _safe_url

if TYPE_CHECKING:
    from core.app.browser_capture.service import BrowserCaptureService


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


_ACTIVE_NAVIGATION_URLS: dict[str, str] = {}


def _task_bibliography_snapshot(
    run_dir: str,
    parse_reference: dict[str, Any],
    reference_record: Any,
    resolve_result: Any,
    *,
    environ: dict[str, str] | None,
) -> dict[str, Any]:
    """Build reviewed form defaults from Parse, Resolve, then a strong catalog cache."""
    from core.app.library import catalog, catalog_metadata, catalog_resolution
    from core.app.library import metadata as library_metadata
    from core.fetch.storage import content_store

    allowed = set(catalog_metadata._METADATA_ALLOWED)
    parse_values = {
        field: value for field, value in parse_reference.items()
        if field in allowed
    }
    parsed = getattr(reference_record, "bibliographic_parse", None)
    parsed_fields = parsed.get("fields") if isinstance(parsed, dict) else None
    if isinstance(parsed_fields, dict):
        for field, evidence in parsed_fields.items():
            target = {"place": "publisher_place"}.get(field, field)
            if target not in allowed or not isinstance(evidence, dict) or "value" not in evidence:
                continue
            if parse_values.get(target) in (None, "", [], {}):
                parse_values[target] = evidence["value"]
    parsed_metadata = catalog_metadata._normalize_metadata(parse_values, {})

    resolved_values: dict[str, Any] = {}
    resolved_identifier = getattr(resolve_result, "resolved_identifier", None)
    resolved_scheme = (
        str(resolved_identifier.get("type") or "").strip().casefold()
        if isinstance(resolved_identifier, dict) else ""
    )
    resolved_value = (
        resolved_identifier.get("value")
        if isinstance(resolved_identifier, dict) else None
    )
    matched_title = getattr(resolve_result, "matched_title", None)
    resolve_status = getattr(resolve_result, "status", None)
    evidence_profile = getattr(resolve_result, "evidence_profile", None)
    profile = evidence_profile if isinstance(evidence_profile, dict) else {}
    metadata_match = profile.get("metadata_match")
    resolve_fields: dict[str, Any] = {
        "status": resolve_status,
        "matched_title": matched_title,
        "work_type": getattr(resolve_result, "work_type", None),
    }
    if isinstance(metadata_match, dict):
        for field in (
            "matched_year", "matched_venue", "matched_volume", "matched_issue",
            "matched_page", "matched_publisher", "matched_url",
            "matched_journal_abbrev", "matched_booktitle", "matched_page_start",
            "matched_page_end", "matched_article_number", "matched_website",
            "matched_site_name", "matched_access_date", "matched_language",
            "matched_note", "matched_edition", "matched_series", "matched_chapter",
            "matched_publisher_place", "matched_issn", "publication_date",
        ):
            if metadata_match.get(field) is not None:
                resolve_fields[field] = metadata_match[field]
    best_candidate = profile.get("best_candidate")
    if (
        resolve_status == "resolved"
        and isinstance(best_candidate, dict)
        and best_candidate.get("status") == "resolved"
        and isinstance(matched_title, str)
        and best_candidate.get("title") == matched_title
    ):
        candidate_source = best_candidate.get("source")
        resolved_via = str(getattr(resolve_result, "via", None) or "")
        selected_sources = {
            item.strip().casefold()
            for item in resolved_via.replace(":", "+").split("+")
            if item.strip()
        }
        if (
            isinstance(candidate_source, str)
            and candidate_source.casefold() in selected_sources
            and isinstance(best_candidate.get("authors"), list)
            and best_candidate["authors"]
        ):
            resolve_fields["matched_authors"] = best_candidate["authors"]
    if resolve_status == "resolved":
        resolved_values.update(library_metadata.metadata_from_resolution(resolve_fields))
    if resolve_status == "resolved" and isinstance(resolved_identifier, dict) and resolved_value:
        validated_via = resolved_identifier.get("validated_via")
        if isinstance(validated_via, str) and validated_via.strip():
            if resolved_scheme in allowed:
                resolved_values[resolved_scheme] = resolved_value
    if resolve_status == "resolved":
        work_type = str(getattr(resolve_result, "work_type", None) or "").strip().casefold().replace("_", "-")
        if work_type in {"book-chapter", "chapter", "book-section"}:
            resolved_values["source_kind"] = "chapter"
        elif work_type in {"article", "journal-article", "journal article"}:
            resolved_values["source_kind"] = "article"
        elif work_type in {"book", "monograph"}:
            resolved_values["source_kind"] = "book"
    resolved_metadata = catalog_metadata._normalize_metadata(resolved_values, {})

    merged = {
        field: value for field, value in parsed_metadata.items()
        if value not in (None, "", [], {})
    }
    merged.update({
        field: value for field, value in resolved_metadata.items()
        if value not in (None, "", [], {})
    })

    # Context fields keep a chapter lookup scoped to its cited collection and
    # edition. Resolve's admitted type supersedes a conflicting parser label.
    lookup_ref = {
        field: resolved_metadata.get(field) or parsed_metadata.get(field)
        for field in ("source_kind", "booktitle", "edition")
        if resolved_metadata.get(field) not in (None, "")
        or parsed_metadata.get(field) not in (None, "")
    }
    lookup_ref.update({
        field: value for field, value in resolved_metadata.items()
        if field not in {"url", "raw_entry", "editors"}
        and value not in (None, "", [], {})
    })
    validated_resolve_identity = (
        resolve_status == "resolved"
        and isinstance(resolved_identifier, dict)
        and isinstance(resolved_identifier.get("validated_via"), str)
        and bool(resolved_identifier.get("validated_via", "").strip())
    )
    if validated_resolve_identity:
        if (
            resolved_scheme in content_store.IDENTITY_SCHEMES
            and resolved_scheme in allowed
            and isinstance(resolved_value, str)
            and resolved_value.strip()
        ):
            lookup_ref[resolved_scheme] = resolved_value
        else:
            # Authority-local identities cannot become catalog identifier
            # fields. They can still find an existing strong catalog resolution
            # through the exact bibliography admitted by Resolve, without
            # inventing a DOI.
            exact_fields = ("title", "year", "authors")
            if not all(lookup_ref.get(field) not in (None, "", [], {}) for field in exact_fields):
                lookup_ref = {}
    else:
        lookup_ref = {}
    if lookup_ref:
        recovered = catalog.lookup_resolution(run_dir, lookup_ref, environ=environ)
        if (
            isinstance(recovered, dict)
            and recovered.get("status") == "resolved"
            and recovered.get("identity_state") in catalog_resolution._RESOLVED_STATES
            and isinstance(recovered.get("identity"), dict)
            and recovered["identity"].get("is_strong") is True
        ):
            recovered_values = {
                field: value for field, value in (recovered.get("metadata") or {}).items()
                if field in allowed
            }
            recovered_metadata = catalog_metadata._normalize_metadata(recovered_values, {})
            merged.update({
                field: value for field, value in recovered_metadata.items()
                if value not in (None, "", [], {})
            })
    bibliography = catalog_metadata._normalize_metadata(merged, {})
    if bibliography.get("url") not in (None, ""):
        bibliography["url"] = _safe_url(bibliography["url"])
    return bibliography


def _citation_from_run(
    run_dir: str, ref_id: str, *, environ: dict[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from core.app.guided_fetch import GuidedFetchController
    from core.infra.db.repository import RunRepository

    target_run = str(Path(run_dir).expanduser().resolve())
    controller = GuidedFetchController(target_run)
    tasks = controller._pending_tasks_by_ref().get(ref_id, [])
    retrievals = [
        task for task in tasks if task.get("kind") in {"fetch", "browser_challenge"}
    ]
    if len(retrievals) != 1:
        raise BrowserCaptureError("reference must match exactly one pending Guided Fetch task")
    repo = RunRepository.open_readonly(target_run)
    try:
        payload = repo.effective_parse_payload()
        references = payload.get("references") if isinstance(payload, dict) else None
        matches = [
            row for row in (references or [])
            if isinstance(row, dict) and str(row.get("id") or "") == ref_id
        ]
        if len(matches) != 1:
            raise BrowserCaptureError("original citation is missing or ambiguous")
        ref = matches[0]
        reference_record = repo.get_reference(ref_id)
        resolve_result = repo.get_resolve_result(ref_id)
        if reference_record is None:
            raise BrowserCaptureError("typed original citation is missing")
        task = retrievals[0]
        citation = {
            field: ref.get(field)
            for field in ("title", "raw_entry", "url", "doi", "pmid", "pmcid", "arxiv_id", "isbn", "year", "authors")
            if ref.get(field) not in (None, "", [], {})
        }
        task_view = {
            "task_id": task.get("task_id"),
            "task_generation": task.get("task_generation"),
            "task_kind": task.get("kind") or task.get("task_kind"),
        }
        bibliography = _task_bibliography_snapshot(
            target_run, ref, reference_record, resolve_result, environ=environ,
        )
        return citation, task_view, bibliography
    finally:
        repo.close()


def _validated_navigation_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > 8192:
        return None
    try:
        parsed = urllib.parse.urlsplit(value.strip())
        if (
            parsed.scheme.casefold() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None
        parsed.port
    except (ValueError, UnicodeError):
        return None
    return value.strip()


def _safe_navigation_fallback(value: Any) -> str | None:
    navigation = _validated_navigation_url(value)
    safe = _safe_url(navigation)
    if not safe:
        return None
    parsed = urllib.parse.urlsplit(safe)
    if any(
        "[redacted]" in value.casefold()
        for _key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    ):
        # A redacted placeholder is never a navigable value. Keep the stable
        # page path for a restart fallback; the exact signed URL lives only in
        # the process-local navigation map.
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
    return safe


def _citation_open_url(citation: dict[str, Any]) -> str:
    direct = citation.get("url")
    safe = _safe_navigation_fallback(direct)
    if safe:
        return safe
    doi = citation.get("doi")
    if isinstance(doi, str) and doi.strip():
        normalized = doi.strip().removeprefix("https://doi.org/").removeprefix("http://doi.org/")
        return "https://doi.org/" + urllib.parse.quote(normalized, safe="/().;:+-_")
    terms = []
    if citation.get("title"):
        terms.append(str(citation["title"]))
    authors = citation.get("authors")
    if isinstance(authors, list) and authors:
        person = authors[0]
        if isinstance(person, str):
            terms.append(person)
        elif isinstance(person, dict) and person.get("name"):
            terms.append(str(person["name"]))
    if citation.get("year"):
        terms.append(str(citation["year"]))
    if not terms and citation.get("raw_entry"):
        terms.append(str(citation["raw_entry"]))
    return "https://scholar.google.com/scholar?q=" + urllib.parse.quote_plus(" ".join(terms))


def _capture_navigation(
    citation: dict[str, Any], navigation_url: str | None,
) -> tuple[str, str | None]:
    if navigation_url is None:
        exact = _validated_navigation_url(citation.get("url"))
    else:
        exact = _validated_navigation_url(navigation_url)
        if exact is None:
            raise BrowserCaptureError("navigation URL must be an HTTP or HTTPS URL")
    safe = _safe_navigation_fallback(exact) if exact else None
    return safe or _citation_open_url(citation), exact


def _metadata_missing(citation: dict[str, Any]) -> list[str]:
    return [
        key for key in ("title", "authors", "year", "doi", "pmid", "pmcid", "arxiv_id", "isbn")
        if citation.get(key) in (None, "", [], {})
    ]


def queue_task_capture(
    run_dir: str | os.PathLike[str], ref_id: str,
    *, service: BrowserCaptureService | None = None,
    navigation_url: str | None = None,
) -> dict[str, Any]:
    """Durably bind one pending retrieval request to its original citation/task generation."""
    if not isinstance(ref_id, str) or not ref_id.strip():
        raise BrowserCaptureError("ref_id must be non-empty")
    target = service or _service_module().BrowserCaptureService()
    citation, task, bibliography = _citation_from_run(
        str(run_dir), ref_id, environ=target.environ,
    )
    if service is None:
        from .install import refresh_library_registration
        refresh_library_registration(target)
    authors = citation.get("authors")
    if isinstance(authors, list):
        author_text = "\n".join(
            person if isinstance(person, str) else str(person.get("name") or "")
            for person in authors if isinstance(person, (str, dict))
        )
    else:
        author_text = str(authors or "")
    request_id = target.store.new_request_id()
    safe_citation_url = _safe_url(citation.get("url"))
    open_url, exact_navigation_url = _capture_navigation(citation, navigation_url)
    values = (
        request_id, "task", "queued", str(Path(run_dir).expanduser().resolve()), ref_id,
        task["task_id"], task["task_generation"], task["task_kind"], None, open_url,
        safe_citation_url, citation.get("title"), citation.get("raw_entry"), author_text,
        citation.get("year"), citation.get("doi"), citation.get("pmid"),
        citation.get("pmcid"), citation.get("arxiv_id"), citation.get("isbn"),
        ",".join(_metadata_missing(citation)), _service_module().utc_now(), _service_module().utc_now(),
    )
    normalized_bibliography = target._normalize_metadata(bibliography)
    with target.store.connect() as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,run_dir,ref_id,task_id,task_generation,task_kind,target_sha256,open_url,citation_url,citation_title,citation_raw_entry,citation_authors,citation_year,citation_doi,citation_pmid,citation_pmcid,citation_arxiv_id,citation_isbn,metadata_missing,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            values,
        )
        target._save_request_bibliography(connection, request_id, normalized_bibliography)
    if exact_navigation_url:
        _ACTIVE_NAVIGATION_URLS[request_id] = exact_navigation_url
    view = target._request_view(target._request(request_id))
    return {"status": "queued", **view}


def queue_identity_review(
    run_dir: str | os.PathLike[str], ref_id: str,
    *, service: BrowserCaptureService | None = None,
    navigation_url: str | None = None,
) -> dict[str, Any]:
    """Queue a hash-bound identity review for explicit extension-page approval."""
    if not isinstance(ref_id, str) or not ref_id.strip():
        raise BrowserCaptureError("ref_id must be non-empty")
    from core.app.guided_fetch import GuidedFetchController

    target = service or _service_module().BrowserCaptureService()
    target_run = str(Path(run_dir).expanduser().resolve())
    tasks = GuidedFetchController(target_run)._pending_tasks_by_ref().get(ref_id, [])
    matches = [task for task in tasks if task.get("kind") == "source_identity_attestation"]
    if len(matches) != 1:
        raise BrowserCaptureError("reference must match exactly one pending identity review")
    task = matches[0]
    digest = task.get("target_sha256")
    if not isinstance(digest, str) or not _HEX_256.fullmatch(digest):
        raise BrowserCaptureError("pending identity review has no valid target hash")
    repo = None
    from core.infra.db.repository import RunRepository

    repo = RunRepository.open_readonly(target_run)
    try:
        source_text_id = task.get("source_text_id")
        if not isinstance(source_text_id, str) or not source_text_id:
            raise BrowserCaptureError("pending identity review has no source text id")
        identity_target = repo.source_identity_attestation_target(
            ref_id=ref_id, source_text_id=source_text_id,
        )
        if identity_target.get("target_sha256") != digest:
            raise BrowserCaptureError("pending identity review target changed before it was queued")
        citation = identity_target.get("reference")
        if not isinstance(citation, dict):
            raise BrowserCaptureError("original citation is missing or ambiguous")
    finally:
        repo.close()
    task_view = {
        "task_id": task.get("task_id"),
        "task_generation": task.get("task_generation"),
        "task_kind": task.get("kind"),
    }
    open_url, exact_navigation_url = _capture_navigation(citation, navigation_url)
    authors = citation.get("authors")
    author_text = "\n".join(
        person if isinstance(person, str) else str(person.get("name") or "")
        for person in authors if isinstance(person, (str, dict))
    ) if isinstance(authors, list) else str(authors or "")
    request_id = target.store.new_request_id()
    citation_url = _safe_url(citation.get("url"))
    now = _service_module().utc_now()
    with target.store.connect() as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,run_dir,ref_id,task_id,task_generation,task_kind,target_sha256,source_text_id,source_text_sha256,source_tier,open_url,citation_url,citation_title,citation_raw_entry,citation_authors,citation_year,citation_doi,citation_pmid,citation_pmcid,citation_arxiv_id,citation_isbn,metadata_missing,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                request_id, "identity", "queued", target_run, ref_id, task_view["task_id"],
                task_view["task_generation"], task_view["task_kind"], digest, source_text_id,
                identity_target.get("source_text_sha256"), identity_target.get("source_tier"), open_url,
                citation_url, citation.get("title"), citation.get("raw_entry"), author_text,
                citation.get("year"), citation.get("doi"), citation.get("pmid"),
                citation.get("pmcid"), citation.get("arxiv_id"), citation.get("isbn"),
                ",".join(_metadata_missing(citation)), now, now,
            ),
        )
    if exact_navigation_url:
        _ACTIVE_NAVIGATION_URLS[request_id] = exact_navigation_url
    return {"status": "queued", **target._request_view(target._request(request_id))}


def queue_library_capture(*, service: BrowserCaptureService | None = None) -> dict[str, Any]:
    target = service or _service_module().BrowserCaptureService()
    if service is None:
        from .install import refresh_library_registration
        refresh_library_registration(target)
    request_id = target.store.new_request_id()
    now = _service_module().utc_now()
    with target.store.connect() as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,created_at,updated_at) VALUES(?,?,?,?,?)",
            (request_id, "library", "queued", now, now),
        )
    return {"status": "queued", **target._request_view(target._request(request_id))}
