# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bibliography-only library saves and browser download import."""
from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any

from core.app.browser_capture.store import BIB_TEXT_FIELDS, CHUNK_BYTES, MAX_CAPTURE_BYTES
from core.shared.filesystem_paths import io_path, is_within, logical_path
from core.app.browser_capture.validation import (
    BrowserCaptureError,
    _extension_set,
    _safe_url,
    _sha256_file,
    _text,
    _uuid,
)


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


def _library_bibliography_save(service, message: dict[str, Any]) -> dict[str, Any]:
    submission_id = _uuid(message.get("submission_id"), "submission_id")
    request_value = message.get("request_id")
    request_id = None if request_value is None else _uuid(request_value, "request_id")
    request_view = None if request_id is None else service._request(request_id)
    if request_view is not None and request_view["mode"] != "library":
        raise BrowserCaptureError("bibliography-only submissions belong to the standalone Library")
    if message.get("operator_attested") is not True:
        raise BrowserCaptureError("explicit bibliography review is required")
    reason = _text(message.get("reason"), "bibliography review reason", limit=1000, allow_empty=False)
    metadata = service._normalize_metadata(message.get("metadata"))
    from core.app.library import catalog, catalog_metadata
    from core.fetch.storage import content_store

    reference = catalog_metadata._identity_ref({}, metadata)
    if not content_store.identity_aliases_for_ref(reference):
        raise BrowserCaptureError("bibliography needs a valid DOI, PMID, ISBN, URL, or title-author-year alias")
    source_url = _safe_url(metadata.get("url"))
    existing = service._bibliography_submission(submission_id)
    if request_view is not None and request_view["status"] == "completed" and not (
        existing is not None and existing["status"] == "saved"
    ):
        raise BrowserCaptureError("Library capture request is already complete")
    if existing is not None:
        prior_metadata = service._normalize_metadata(existing["metadata"])
        if existing["reason"] != reason or prior_metadata != metadata or existing["request_id"] != request_id:
            raise BrowserCaptureError("submission id was already used for different bibliography data")
        if existing["status"] == "saved":
            service._complete_request(request_id)
            return {
                "submission_id": submission_id,
                "status": "saved",
                "work_id": existing["work_id"],
                "identity_key": existing["identity_key"],
                "has_document": False,
                "resolution_added": False,
                "fetch_text_added": False,
            }
    else:
        now = _service_module().utc_now()
        columns = ["submission_id", "request_id", "status", "source_url", "operator_reason", "created_at", "updated_at", "year", *BIB_TEXT_FIELDS]
        values = [submission_id, request_id, "saving", source_url, reason, now, now, metadata.get("year"), *(metadata.get(field) for field in BIB_TEXT_FIELDS)]
        with service.store.connect() as connection:
            connection.execute(
                "INSERT INTO library_bibliography_submissions(" + ",".join(f'"{item}"' for item in columns) + ") VALUES(" + ",".join("?" for _ in columns) + ")",
                values,
            )
            for role, field in (("author", "authors"), ("editor", "editors")):
                for ordinal, person in enumerate(metadata.get(field) or []):
                    connection.execute(
                        "INSERT INTO library_bibliography_people(submission_id,role,ordinal,name,given,family,particle,suffix,literal,orcid) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (
                            submission_id, role, ordinal, person["name"], person.get("given"),
                            person.get("family"), person.get("particle"), person.get("suffix"),
                            person.get("literal"), person.get("orcid"),
                        ),
                    )
    reference = catalog_metadata._identity_ref({}, metadata)
    provenance = {
        "kind": "browser_import",
        "provider": "browser_capture",
        "method": "operator_reviewed_bibliographic_record",
        "status": "accepted",
        "identity_state": "user_supplied",
        "identity_status": "user_bibliography_recorded",
        "identity_note": reason,
        "source_url": source_url,
        "origin": "browser_capture",
        "supplied_by": "user",
        "supplied_via": "browser_capture",
    }
    result = service._library_mutation(lambda: catalog.record_work(
        service.anchor_run, reference, metadata=metadata, provenance=provenance,
        environ=service.environ,
    ))
    with service.store.connect() as connection:
        connection.execute(
            "UPDATE library_bibliography_submissions SET status='saved',work_id=?,identity_key=?,updated_at=? WHERE submission_id=?",
            (result["work_id"], result["identity_key"], _service_module().utc_now(), submission_id),
        )
    service._complete_request(request_id)
    return {
        "submission_id": submission_id,
        "status": "saved",
        "work_id": result["work_id"],
        "identity_key": result["identity_key"],
        "has_document": False,
        "resolution_added": False,
        "fetch_text_added": False,
    }


def _bibliography_submission(service, submission_id: str) -> dict[str, Any] | None:
    with service.store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM library_bibliography_submissions WHERE submission_id=?",
            (submission_id,),
        ).fetchone()
        people = connection.execute(
            "SELECT * FROM library_bibliography_people WHERE submission_id=? ORDER BY role,ordinal",
            (submission_id,),
        ).fetchall()
    if row is None:
        return None
    metadata = {field: row[field] for field in BIB_TEXT_FIELDS if row[field] is not None}
    if row["year"] is not None:
        metadata["year"] = row["year"]
    metadata["authors"] = []
    metadata["editors"] = []
    for person in people:
        key = "authors" if person["role"] == "author" else "editors"
        metadata[key].append({
            field: person[field]
            for field in ("name", "given", "family", "particle", "suffix", "literal", "orcid")
            if person[field] is not None
        })
    return {
        "status": row["status"], "reason": row["operator_reason"],
        "request_id": row["request_id"],
        "metadata": metadata, "work_id": row["work_id"],
        "identity_key": row["identity_key"],
    }


def _download_import(service, message: dict[str, Any]) -> dict[str, Any]:
    from core.app.browser_capture.install import allowed_download_roots

    capture_id = _uuid(message.get("capture_id"), "capture_id")
    download_id = message.get("download_id")
    if type(download_id) is not int or download_id < 0:
        raise BrowserCaptureError("download id must be a non-negative integer")
    raw_profile_path = message.get("profile_path")
    profile_path = None if raw_profile_path in (None, "") else _text(raw_profile_path, "Chrome profile path", limit=4096, allow_empty=False)
    file_path = Path(_text(message.get("file_path"), "download path", limit=8192, allow_empty=False)).expanduser()
    raw_roots = allowed_download_roots(profile_path=profile_path, browser="chrome")
    roots = [logical_path(Path(item).expanduser(), strict=True) for item in raw_roots]
    candidate = Path(os.path.abspath(file_path))
    for component in (candidate, *candidate.parents):
        if component.is_symlink():
            raise BrowserCaptureError("completed Chrome download cannot contain a symbolic link")
    resolved = logical_path(file_path, strict=True)
    if not os.path.isfile(io_path(resolved)) or not any(is_within(resolved, root) for root in roots):
        raise BrowserCaptureError("download is outside the selected Chrome profile download directory")
    extension = resolved.suffix.casefold()
    if extension not in _extension_set():
        raise BrowserCaptureError("completed download format is not supported by the current parser")
    size = os.stat(io_path(resolved)).st_size
    if size < 1 or size > MAX_CAPTURE_BYTES:
        raise BrowserCaptureError("completed download size is outside the supported range")
    digest = _sha256_file(resolved)
    request_value = message.get("request_id")
    request_id = None if request_value is None else _uuid(request_value, "request_id")
    source_url = _safe_url(message.get("source_url"))
    role = message.get("role", "main")
    if role not in {"main", "supplement"}:
        raise BrowserCaptureError("capture role must be main or supplement")
    if role == "supplement":
        raise BrowserCaptureError("supplement downloads can be saved as a copy, but cannot enter the reusable full-text queue")
    import mimetypes

    begin = service._begin({
        "capture_id": capture_id, "request_id": request_id,
        "file_name": resolved.name, "content_type": mimetypes.guess_type(resolved.name)[0] or "application/octet-stream",
        "source_url": source_url, "role": role, "size": size, "sha256": digest,
    })
    if begin["status"] != "uploading":
        return begin
    sequence = int(begin.get("next_sequence", 0))
    offset = int(begin.get("bytes_received", 0))
    with open(io_path(resolved), "rb") as source:
        source.seek(offset)
        while block := source.read(CHUNK_BYTES):
            service._chunk({
                "capture_id": capture_id, "sequence": sequence,
                "data": base64.b64encode(block).decode("ascii"),
            })
            sequence += 1
    return service._commit({"capture_id": capture_id})
