#!/usr/bin/env python3
# core/fetch/storage/fetch_library.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Prepared full-text storage and library recording for fetch storage."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import tempfile
import urllib.parse

from core.shared.preprint_content import preprint_content_identity

try:
    from core.resolve import sources as _sources
except ImportError:
    import sources as _sources

try:
    from core.fetch.storage import content_store as _content_store
except ImportError:
    from storage import content_store as _content_store

from core.fetch.storage.content_store_library import LibraryIdentityConflict
from core.infra.db import RunRepository
from core.infra.db.resolve.published_edition_context import _persisted_strong_identity_from_parts
from core.fetch.storage.fetch_ids import (
    _arxiv_id,
    _arxiv_latest_version,
)
from core.shared.url_text import split_url, without_unreadable_url

_log = logging.getLogger(__name__)


_STORAGE_PROVENANCE_FIELDS = frozenset({
    "mapping",
    "supplied_by",
    "supplied_via",
    "file_format",
    "library_item_id",
    "text_supplier",
})


_TEMP_NAME = re.compile(
    r"^(?:tmp[a-z0-9_]{8}|\.library-source-[a-z0-9_]{8})\.[a-z0-9]{1,5}$", re.I,
)
_NAME_EXTENSIONS = {
    "pdf": ".pdf", "docx": ".docx", "latex": ".tex", "txt": ".txt", "markdown": ".md",
    "html": ".html",
}


def _library_display_filename(
    source_path: str, source_ref: str | None, ref: dict, file_format: str | None,
) -> str | None:
    """Readable name for an original staged under a temporary file name.

    Returns None when the staged name is already meaningful, so a file the user
    supplied keeps its own name.  Only the recorded display name changes; the
    stored path and content hash never depend on it.
    """
    if not _TEMP_NAME.match(os.path.basename(source_path)):
        return None
    suffix = os.path.splitext(source_path)[1].lower()
    extension = _NAME_EXTENSIONS.get(str(file_format or "").lower().lstrip("."), suffix or ".bin")
    if isinstance(source_ref, str) and source_ref.startswith(("http://", "https://")):
        segment = urllib.parse.unquote(
            split_url(source_ref).path.rstrip("/").rsplit("/", 1)[-1])
        segment = re.sub(r"[^\w.\-() ]+", "_", segment).strip(" ._")[:96]
        stem, dot, ending = segment.rpartition(".")
        if stem and dot and ending.lower() == extension.lstrip(".") and not _TEMP_NAME.match(segment):
            return segment
    authors = ref.get("authors")
    first = authors[0] if isinstance(authors, (list, tuple)) and authors else authors
    if isinstance(first, dict):
        first = first.get("family") or first.get("literal") or first.get("name")
    parts = [
        re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_")[:limit]
        for value, limit in ((first, 24), (ref.get("year"), 4), (ref.get("title"), 40))
    ]
    stem = "_".join(part for part in parts if part).strip("_")
    return (stem or "document") + extension


def _explicit_preprint_revision_rejection(
    ref: dict, source_ref: str, *, identity_attested: bool,
) -> dict | None:
    """Require an explicit cited preprint revision to be proven before storage."""
    cited = preprint_content_identity(without_unreadable_url(ref).get("url"))
    if cited is None:
        return None
    candidate = preprint_content_identity(source_ref)
    if candidate is None:
        if identity_attested:
            return None
        return {
            "status": "identity_inconclusive",
            "reason": "candidate route does not prove the explicitly cited preprint revision",
            "reason_code": "preprint_revision_unproven",
        }
    if candidate[0] != cited[0]:
        return {
            "status": "identity_mismatch",
            "reason": "candidate preprint route identifies a different DOI than the cited route",
            "reason_code": "preprint_route_doi_mismatch",
        }
    if candidate[1] != cited[1]:
        return {
            "status": "identity_mismatch",
            "reason": "candidate preprint revision differs from the explicitly cited revision",
            "reason_code": "preprint_revision_mismatch",
        }
    return None


def _explicit_arxiv_revision_rejection(
    ref: dict, source_ref: str, text: str,
) -> dict | None:
    """Require an explicitly cited arXiv revision to match the acquired source."""
    revisions = _sources._explicit_arxiv_citation_revisions(without_unreadable_url(ref))
    if not revisions:
        return None
    if len(revisions) != 1:
        return {
            "status": "identity_inconclusive",
            "reason": "citation carries conflicting explicit arXiv revisions",
            "reason_code": "arxiv_revision_ambiguous",
        }
    cited_id, cited_version = next(iter(revisions))
    analyzer = getattr(_sources, "_arxiv_version_for_source", None)
    try:
        acquired = analyzer(without_unreadable_url(ref), source_ref, text) if callable(analyzer) else None
    except (TypeError, ValueError):
        acquired = None
    if not isinstance(acquired, dict):
        return {
            "status": "identity_inconclusive",
            "reason": "candidate route or document header does not prove the explicitly cited arXiv revision",
            "reason_code": "arxiv_revision_unproven",
        }
    acquired_id = acquired.get("arxiv_id")
    acquired_version = acquired.get("version")
    if (
        not isinstance(acquired_id, str)
        or acquired_id.casefold() != cited_id.casefold()
        or type(acquired_version) is not int
        or acquired_version <= 0
    ):
        return {
            "status": "identity_mismatch",
            "reason": "candidate source identifies a different arXiv work",
            "reason_code": "arxiv_revision_identity_mismatch",
        }
    if acquired_version != cited_version:
        return {
            "status": "identity_mismatch",
            "reason": "candidate arXiv revision differs from the explicitly cited revision",
            "reason_code": "arxiv_revision_mismatch",
        }
    return None


def _validated_storage_provenance(value: dict | None) -> dict:
    """Validate storage-only annotations without admitting identity overrides."""
    if value is None:
        return {}
    if type(value) is not dict:
        raise ValueError("storage_provenance must be a dict or None")
    unknown = set(value) - _STORAGE_PROVENANCE_FIELDS
    if unknown:
        raise ValueError(
            "unsupported storage_provenance fields: " + ", ".join(sorted(unknown))
        )
    normalized = {}
    for key, raw in value.items():
        if not isinstance(raw, str) or not raw.strip() or "\0" in raw:
            raise ValueError(f"storage_provenance.{key} must be nonempty NUL-free text")
        normalized[key] = raw.strip()
    return normalized


def _store_prepared_fulltext(
    run_dir: str,
    ref: dict,
    origin: str,
    text: str,
    *,
    preparation: dict,
    extraction_flags: list[str] | None,
    extraction_method: str | None,
    storage_provenance: dict | None = None,
    resolve_result: dict | None = None,
    source_metadata: dict | None = None,
    original_source_path: str | None = None,
    original_source_bytes: bytes | None = None,
    original_file_format: str | None = None,
    arxiv_version_get=None,
    **kwargs,
) -> dict:
    """Store verifier text and upgrade its cache row with preparation provenance.

    ``sources.store_text`` retains the established run-local manifest contract.
    The content store has the additional cross-run preparation contract, so it is
    deliberately updated immediately afterwards with the exact same text.
    """
    stored_kwargs = dict(kwargs)
    stored_kwargs.update(storage_provenance or {})
    stored_kwargs.pop("text_supplier", None)
    library_ref = _library_ref_for_resolution(ref, resolve_result)
    record_in_library = True
    library_skip_reason = None
    archived_item_id = None
    if stored_kwargs.get("accepted_identity_warnings"):
        # Later runs would reuse it as the cited work without the warnings.
        record_in_library, library_skip_reason = False, "identity_warning_accepted"
    # Without a stable identity no Library work can be keyed: store_text keeps
    # the text in this run only and records the reason on its row.
    elif _content_store._primary_identity(library_ref) is not None:
        try:
            archived_item_id = _record_fulltext_in_library(
                run_dir,
                library_ref,
                resolve_result,
                source_metadata=source_metadata,
                origin=origin,
                source_ref=stored_kwargs.get("source_ref"),
                original_source_path=original_source_path,
                original_source_bytes=original_source_bytes,
                file_format=original_file_format or stored_kwargs.get("file_format"),
                storage_provenance=stored_kwargs,
            )
        except LibraryIdentityConflict as exc:
            # The cross-run Library is an optional side effect: keep the accepted
            # text in this run, but never write the conflicting work into it.
            _log.warning(
                "Library write refused for %s: %s; the text is stored in this run only",
                ref.get("id"), exc,
            )
            # store_text records the refusal on the run's row.
            record_in_library = False
            library_skip_reason = "identity_conflict"
    library_item_id = archived_item_id or stored_kwargs.get("library_item_id")
    if library_item_id:
        stored_kwargs["library_item_id"] = library_item_id
    # Keep transport-only inputs out of the run-local source manifest writer.
    for key in (
        "original_source_path", "original_source_bytes", "original_file_format",
        "source_metadata",
    ):
        stored_kwargs.pop(key, None)
    if callable(arxiv_version_get):
        source_version = None
        analyzer = getattr(_sources, "_arxiv_version_for_source", None)
        if callable(analyzer):
            try:
                source_version = analyzer(
                    without_unreadable_url(ref),
                    stored_kwargs.get("source_ref"),
                    text,
                )
            except Exception:
                source_version = None
        if isinstance(source_version, dict):
            arxiv_id = source_version.get("arxiv_id")
            fetched_version = source_version.get("version")
            if (
                isinstance(arxiv_id, str)
                and _arxiv_id(arxiv_id) is not None
                and _arxiv_id(arxiv_id).casefold() == arxiv_id.casefold()
                and type(fetched_version) is int
                and fetched_version > 0
            ):
                latest = _arxiv_latest_version(arxiv_id, arxiv_version_get)
                if latest is not None and latest["version"] >= fetched_version:
                    stored_kwargs["arxiv_latest_version"] = latest["version"]
                    stored_kwargs["arxiv_latest_observation"] = latest["observation"]
    entry = _sources.store_text(
        run_dir, without_unreadable_url(ref), "fulltext", origin, text,
        extraction_flags=extraction_flags,
        extraction_method=extraction_method,
        library_ref=library_ref,
        preparation=preparation,
        record_in_library=record_in_library,
        library_skip_reason=library_skip_reason,
        **stored_kwargs,
    )
    return entry


# Strong schemes a Library ref may carry; the persisted export projects DOI only.
_LIBRARY_STRONG_SCHEMES = frozenset({"doi", "pmid", "pmcid", "isbn", "arxiv_id"})


def library_resolution(run_dir: str, ref_id: str, resolution: dict | None) -> dict | None:
    """``resolution`` with the strong identity its persisted typed trace confirmed.

    The run's persisted resolve export carries a strong ``identity`` for DOIs
    only, while the live result carries it for any strong scheme.  Callers that
    filter a Library ref against the persisted export get the same identity
    back from the same reference's typed trace, never from the declared ref and
    never from ``resolved_identifier`` alone (that may name a related record,
    such as a publisher-linked PDF relation).  It is added only when
    ``resolution`` is that persisted result (same status, via and resolved
    identifier) and carries no strong identity of its own.
    """
    if not isinstance(resolution, dict):
        return resolution
    identity = resolution.get("identity")
    if isinstance(identity, dict) and identity.get("is_strong") is True:
        return resolution
    if resolution.get("status") != "resolved":
        return resolution
    repo = RunRepository.open_readonly(run_dir)
    try:
        record = repo.get_resolve_result(ref_id)
    finally:
        repo.close()
    if (
        record is None
        or record.status != resolution.get("status")
        or record.via != resolution.get("via")
        or record.resolved_identifier != resolution.get("resolved_identifier")
    ):
        return resolution
    confirmed = _persisted_strong_identity_from_parts(
        record.status, record.via, record.resolution_basis, record.trace,
        schemes=_LIBRARY_STRONG_SCHEMES,
    )
    if confirmed is None:
        return resolution
    identity_state, identity = confirmed
    return {**resolution, "identity_state": identity_state, "identity": identity}


def _library_ref_for_resolution(ref: dict, resolution: dict | None) -> dict:
    """Build the storage-only ref copy for a resolved reference.

    For any resolved result (strong or weak identity) a declared strong
    identifier (doi, pmid, pmcid, isbn, arxiv_id) survives only when it equals
    the validated strong identity or the same scheme's provider-observed
    identifier; a declared value nothing verified (for example a mistyped PMID
    beside a correct DOI) is dropped so it cannot become a Library work column
    or alias.  arXiv ids compare without their version and the declared form is
    kept.  A declared URL is not an identity: it is filtered, and the strong
    identity value added, only when the identity itself is strong.  The
    caller's ref is never mutated.  A missing or unresolved resolution verified
    nothing, so every declared strong identifier is dropped from the copy
    (the url stays, as it is not a strong identity).
    """
    result = dict(ref)
    if not isinstance(resolution, dict) or resolution.get("status") != "resolved":
        for field in ("doi", "pmid", "pmcid", "isbn", "arxiv_id"):
            result.pop(field, None)
        return result
    identity = resolution.get("identity")
    identity = identity if isinstance(identity, dict) else {}
    strong = (
        identity.get("is_strong") is True
        and identity.get("class_") in {"global", "authority_local"}
    )
    from core.app.library import metadata as library_metadata

    def canonical(scheme: str, raw: object) -> str | None:
        if scheme == "url":
            return _content_store._canon_url(str(raw or "")) or None
        value = library_metadata._canonical(scheme, raw)
        if scheme == "arxiv_id" and value:
            value = re.sub(r"v\d+$", "", value)
        return value

    scheme = str(identity.get("scheme") or "").strip().casefold() if strong else ""
    value = str(identity.get("value") or "").strip() if strong else ""
    observed = resolution.get("identifiers")
    observed = observed if isinstance(observed, dict) else {}
    fields = ("doi", "pmid", "pmcid", "isbn", "arxiv_id") + (("url",) if strong else ())
    for field in fields:
        declared = canonical(field, result.get(field))
        verified = {canonical(field, observed.get(field))}
        if field == scheme:
            verified.add(canonical(field, value))
        verified.discard(None)
        if result.get(field) not in (None, "") and declared not in verified:
            del result[field]
    if scheme in fields and value:
        kept = canonical(scheme, result.get(scheme))
        if not (scheme == "arxiv_id" and kept is not None and kept == canonical(scheme, value)):
            result[scheme] = value
    return result


def _record_fulltext_in_library(
    run_dir: str,
    library_ref: dict,
    resolution: dict | None,
    *,
    source_metadata: dict | None,
    origin: str,
    source_ref: str | None,
    original_source_path: str | None,
    original_source_bytes: bytes | None,
    file_format: str | None,
    storage_provenance: dict,
) -> str | None:
    """Persist accepted full-text metadata and archive source bytes before text."""
    library_item_id = None
    from core.app.library import catalog, metadata as library_metadata

    if (
        source_metadata is not None
        and storage_provenance.get("mapping") == "controlled_task_answer"
    ):
        source_metadata = catalog.validate_source_metadata_identity(
            library_ref, resolution, source_metadata,
        ) or None

    source_path = original_source_path
    temporary_path = None
    if source_path is None and isinstance(original_source_bytes, bytes) and original_source_bytes:
        suffix = "." + str(file_format).lstrip(".") if file_format else ".bin"
        fd = None
        try:
            fd, temporary_path = tempfile.mkstemp(
                prefix=".library-source-", suffix=suffix, dir=run_dir,
            )
            with os.fdopen(fd, "wb") as handle:
                handle.write(original_source_bytes)
            fd = None
            source_path = temporary_path
        except Exception as exc:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                if temporary_path:
                    os.remove(temporary_path)
            except OSError:
                pass
            temporary_path = None
            raise RuntimeError(
                f"cannot stage original fetch source for Library archival: {exc}"
            ) from exc
    try:
        metadata = library_metadata.metadata_from_resolution(resolution)
        allowed_metadata = {
            "title", "subtitle", "authors", "editors", "year", "journal", "journal_abbrev", "volume",
            "issue", "pages", "page_start", "page_end", "article_number",
            "publication_date", "booktitle", "publisher", "publisher_place",
            "edition", "series", "chapter", "doi", "pmid", "pmcid",
            "arxiv_id", "isbn", "issn", "url", "website", "site_name",
            "access_date", "abstract", "language", "note", "type", "entry_type",
            "source_kind", "raw_entry",
        }
        if isinstance(source_metadata, dict):
            metadata.update({
                key: value for key, value in source_metadata.items()
                if key in allowed_metadata and value not in (None, "", [], {})
            })
        provenance = library_metadata.provenance_from_resolution(resolution)
        provenance.update({
            "kind": "fetch",
            "provider": origin,
            "method": "fetch_admission",
            "supplied_by": str(storage_provenance.get("supplied_by") or "script"),
            "supplied_via": str(storage_provenance.get("supplied_via") or f"fetch:{origin}"),
            "identity_status": str(storage_provenance.get("identity_status") or "accepted"),
        })
        if isinstance(source_ref, str) and source_ref.startswith(("http://", "https://")):
            provenance["source_url"] = library_metadata._safe_url(source_ref)
        for source, target in (
            ("signal", "match_signal"), ("score", "match_score"),
            ("identity_note", "identity_note"),
            ("content_version", "content_version"),
            ("provenance_relation", "provenance_relation"),
            ("extraction_method", "extraction_method"),
        ):
            value = storage_provenance.get(source)
            if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                provenance[target] = value
        if isinstance(original_source_bytes, bytes):
            provenance["content_sha256"] = hashlib.sha256(original_source_bytes).hexdigest()
        elif source_path and os.path.isfile(source_path):
            provenance["content_sha256"] = _content_store._sha256_file(source_path)
        archive_ref = dict(library_ref)
        if metadata.get("title"):
            archive_ref["title"] = metadata["title"]
        catalog.record_work(
            run_dir, library_ref, metadata=metadata,
            archive_ref=archive_ref if source_path else None,
            # Resolve owns durable cache snapshots; Fetch adds source metadata
            # and content without revalidating a possibly older DTO shape.
            resolution=None,
            provenance=provenance,
        )
        if source_path:
            archived = _content_store.archive_user_original(
                run_dir,
                source_path,
                ref=archive_ref,
                supplied_via=provenance["supplied_via"],
                supplied_by=provenance["supplied_by"],
                file_format=file_format,
                move=False,
                display_filename=_library_display_filename(
                    source_path, source_ref, archive_ref, file_format),
            )
            if not isinstance(archived, dict) or not archived.get("library_item_id"):
                raise RuntimeError("Library did not archive the accepted original source")
            library_item_id = archived["library_item_id"]
    finally:
        if temporary_path:
            try:
                os.remove(temporary_path)
            except OSError:
                pass
    return library_item_id
