# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Library inspection plus capture and request-bibliography metadata persistence."""
from __future__ import annotations

import sqlite3
from typing import Any

from core.app.browser_capture.store import BIB_TEXT_FIELDS, MAX_NATIVE_MESSAGE_BYTES
from core.app.browser_capture.validation import (
    BrowserCaptureError,
    _AUTHOR_KEYS,
    _IMPORT_CHECKPOINT_PENDING,
    _safe_file,
    _safe_metadata_url,
    _sha256_file,
    _text,
    _uuid,
)


def _importer(service, capture: dict[str, Any]):
    from core.app.library.importer import LibraryImporter

    source_url = capture.get("source_url")
    importer = LibraryImporter(
        service.anchor_run,
        service.environ,
        capture_source_url=source_url,
        capture_source_sha256=(capture.get("expected_sha256") if source_url else None),
    )
    importer.session_id = capture["importer_session_id"]
    return importer


def _capture_row(service, capture_id: str) -> dict[str, Any]:
    with service.store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM captures WHERE capture_id=?", (capture_id,),
        ).fetchone()
    if row is None:
        raise BrowserCaptureError("capture is missing")
    return dict(row)


def _ensure_library_inspection(
    service, capture: dict[str, Any], *, include_preview: bool = False,
) -> tuple[Any, dict[str, Any]]:
    if capture["mode"] != "library":
        raise BrowserCaptureError("capture is not a standalone Library item")
    path = _safe_file(capture["file_path"], service.store.files_dir)
    if _sha256_file(path) != capture["expected_sha256"]:
        raise BrowserCaptureError("captured file changed after transfer")
    importer = service._importer(capture)
    row = importer.pending_row(capture["expected_sha256"], include_preview=include_preview)
    if row is None:
        inspected = importer.inspect([str(path)], include_preview=include_preview)
        row = next((item for item in inspected if item.get("_file_id") == capture["expected_sha256"]), None)
    if row is None:
        raise BrowserCaptureError("LibraryImporter did not return a review row")
    return importer, row


def _library_finalization_pending(service, capture: dict[str, Any]) -> bool:
    if capture["mode"] != "library" or capture["status"] != "library_reviewed":
        return False
    if all(capture.get(key) for key in ("library_work_id", "library_item_id", "parsed_text_id")):
        return True
    return service._recover_saved_library_receipt(capture, service._importer(capture)) is not None


def _library_inspect(service, message: dict[str, Any]) -> dict[str, Any]:
    capture_id = _uuid(message.get("capture_id"), "capture_id")
    capture = service._capture_row(capture_id)
    if capture["status"] not in {"library_review", "library_reviewed"}:
        raise BrowserCaptureError("capture is not available for Library review")
    if capture["role"] != "main":
        raise BrowserCaptureError("supplements cannot enter Library document review or reusable full text")
    if capture.get("last_error") == _IMPORT_CHECKPOINT_PENDING or service._library_finalization_pending(capture):
        return {
            "capture": service._capture_view(capture),
            "inspection": {},
            "metadata": service._load_capture_metadata(capture_id),
            "preview_text": "",
            "identity_requires_explicit_review": False,
        }
    metadata = service._load_capture_metadata(capture_id)
    _importer, row = service._ensure_library_inspection(capture, include_preview=not metadata)
    preview = row.get("_inspection_preview") or {}
    if not metadata:
        suggestions = service._metadata_suggestions(row, preview.get("metadata", {}), capture)
        normalized = service._normalize_metadata(suggestions)
        service._save_capture_metadata(capture_id, normalized)
        metadata = normalized
    visible_row = {
        key: row.get(key) for key in (
            "file", "source_extension", "content_family", "extraction_format",
            "extraction_method", "sha256", "status", "title", "doi", "pmid",
            "pmcid", "arxiv_id", "isbn", "year", "authors", "source_kind",
            "booktitle", "edition", "method", "reason",
            "reason_code", "reason_params", "score", "ref_id",
        )
    }
    return {
        "capture": service._capture_view(capture),
        "inspection": visible_row,
        "metadata": metadata,
        "preview_text": preview.get("text", ""),
        "identity_requires_explicit_review": True,
    }


def _metadata_suggestions(row: dict[str, Any], extracted: dict[str, Any], capture: dict[str, Any]) -> dict[str, Any]:
    fields = set(BIB_TEXT_FIELDS) | {"year"}
    result: dict[str, Any] = {}
    for field in fields:
        value = extracted.get(field)
        if value in (None, "", [], {}):
            value = row.get(field)
        if value not in (None, "", [], {}):
            result[field] = value
    for field in ("title", "doi", "pmid", "pmcid", "arxiv_id", "isbn", "year", "authors"):
        value = row.get(field)
        if value not in (None, "", [], {}):
            result[field] = value
    result.setdefault("url", capture.get("source_url"))
    if capture.get("role") == "supplement":
        result.setdefault("source_kind", "supplement")
    return result


def _normalize_metadata(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise BrowserCaptureError("bibliographic metadata must be an object")
    from core.app.library import catalog_metadata

    if any(not isinstance(key, str) for key in raw):
        raise BrowserCaptureError("bibliographic metadata field names must be text")

    raw_for_catalog = dict(raw)
    year = raw.get("year")
    if year not in (None, ""):
        if type(year) is int:
            normalized_year = year
        elif isinstance(year, str):
            cleaned_year = year.strip()
            if not cleaned_year:
                normalized_year = None
            elif cleaned_year.isdecimal():
                normalized_year = int(cleaned_year)
            else:
                raise BrowserCaptureError("year must be an integer")
        else:
            raise BrowserCaptureError("year must be an integer")
        if normalized_year is not None and not 1 <= normalized_year <= 9999:
            raise BrowserCaptureError("year must be between 1 and 9999")
        raw_for_catalog["year"] = normalized_year

    text_fields = catalog_metadata._METADATA_ALLOWED - {
        "authors", "author_names", "editors", "year",
    }
    for field in sorted(text_fields):
        value = raw.get(field)
        if value is not None:
            _text(value, f"metadata field {field}", limit=MAX_NATIVE_MESSAGE_BYTES)
    raw_url = raw.get("url")
    if isinstance(raw_url, str) and any(
        ord(char) < 32 or ord(char) == 127 for char in raw_url
    ):
        raise BrowserCaptureError("bibliographic URL contains a control character")

    def validate_people(field: str) -> None:
        if field not in raw:
            return
        people = raw[field]
        if people is None:
            return
        if isinstance(people, str):
            # Keep the catalog's established BibTeX/RIS aggregate forms.
            _text(people, field, limit=MAX_NATIVE_MESSAGE_BYTES)
            return
        if not isinstance(people, list):
            raise BrowserCaptureError(f"{field} must be text or a list of person records")
        for index, person in enumerate(people):
            label = f"{field}[{index}]"
            if isinstance(person, str):
                _text(person, label, limit=MAX_NATIVE_MESSAGE_BYTES, allow_empty=False)
                continue
            if not isinstance(person, dict):
                raise BrowserCaptureError(f"{label} must be text or a person record")
            if any(not isinstance(key, str) for key in person):
                raise BrowserCaptureError(f"{label} field names must be text")
            if set(person) - _AUTHOR_KEYS:
                raise BrowserCaptureError(f"{label} contains unsupported fields")
            has_name = False
            for key, value in person.items():
                if value is None:
                    continue
                cleaned = _text(
                    value, f"{label}.{key}", limit=MAX_NATIVE_MESSAGE_BYTES,
                )
                if key in {"name", "given", "family", "particle", "literal"} and cleaned:
                    has_name = True
            if not has_name:
                raise BrowserCaptureError(f"{label} must contain a name or name parts")

    for field in ("authors", "author_names", "editors"):
        validate_people(field)

    try:
        result = catalog_metadata._normalize_metadata(raw_for_catalog, {})
    except (TypeError, ValueError) as exc:
        raise BrowserCaptureError(str(exc)) from None
    result["url"] = _safe_metadata_url(result.get("url"))
    for field, limit in (("source_kind", 80), ("edition", 200)):
        value = result.get(field)
        if value is not None and len(value) > limit:
            raise BrowserCaptureError(
                f"metadata field {field} must be no longer than {limit} characters"
            )
    return result


def _save_capture_metadata(service, capture_id: str, metadata: dict[str, Any]) -> None:
    values = {field: metadata.get(field) for field in BIB_TEXT_FIELDS}
    year = metadata.get("year")
    with service.store.connect() as connection:
        connection.execute(
            "INSERT INTO capture_metadata(capture_id,year," + ",".join(f'"{field}"' for field in BIB_TEXT_FIELDS) + ") VALUES(" + ",".join("?" for _ in range(len(BIB_TEXT_FIELDS) + 2)) + ") "
            "ON CONFLICT(capture_id) DO UPDATE SET "
            + ",".join(f'"{field}"=excluded."{field}"' for field in BIB_TEXT_FIELDS)
            + ",year=excluded.year",
            (capture_id, year, *(values[field] for field in BIB_TEXT_FIELDS)),
        )
        connection.execute("DELETE FROM capture_people WHERE capture_id=?", (capture_id,))
        for role, key in (("author", "authors"), ("editor", "editors")):
            for ordinal, person in enumerate(metadata.get(key) or []):
                connection.execute(
                    "INSERT INTO capture_people(capture_id,role,ordinal,name,given,family,particle,suffix,literal,orcid) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        capture_id, role, ordinal, person["name"], person.get("given"),
                        person.get("family"), person.get("particle"), person.get("suffix"),
                        person.get("literal"), person.get("orcid"),
                    ),
                )


def _load_capture_metadata(service, capture_id: str) -> dict[str, Any]:
    with service.store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM capture_metadata WHERE capture_id=?", (capture_id,),
        ).fetchone()
        people = connection.execute(
            "SELECT * FROM capture_people WHERE capture_id=? ORDER BY role,ordinal",
            (capture_id,),
        ).fetchall()
    if row is None:
        return {}
    value = {field: row[field] for field in BIB_TEXT_FIELDS if row[field] is not None}
    if row["year"] is not None:
        value["year"] = row["year"]
    value["authors"] = []
    value["editors"] = []
    for person in people:
        key = "authors" if person["role"] == "author" else "editors"
        value[key].append({
            field: person[field]
            for field in ("name", "given", "family", "particle", "suffix", "literal", "orcid")
            if person[field] is not None
        })
    return value


def _save_request_bibliography(
    service, connection: sqlite3.Connection, request_id: str,
    metadata: dict[str, Any],
) -> None:
    connection.execute(
        "INSERT INTO capture_request_bibliography(request_id,year,"
        + ",".join(f'"{field}"' for field in BIB_TEXT_FIELDS)
        + ") VALUES(" + ",".join("?" for _ in range(len(BIB_TEXT_FIELDS) + 2)) + ")",
        (request_id, metadata.get("year"), *(metadata.get(field) for field in BIB_TEXT_FIELDS)),
    )
    for role, field in (("author", "authors"), ("editor", "editors")):
        for ordinal, person in enumerate(metadata.get(field) or []):
            connection.execute(
                "INSERT INTO capture_request_people(request_id,role,ordinal,name,given,family,particle,suffix,literal,orcid) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    request_id, role, ordinal, person["name"], person.get("given"),
                    person.get("family"), person.get("particle"), person.get("suffix"),
                    person.get("literal"), person.get("orcid"),
                ),
            )


def _load_request_bibliography(service, request_id: str) -> dict[str, Any] | None:
    with service.store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM capture_request_bibliography WHERE request_id=?",
            (request_id,),
        ).fetchone()
        people = connection.execute(
            "SELECT * FROM capture_request_people WHERE request_id=? ORDER BY role,ordinal",
            (request_id,),
        ).fetchall()
    if row is None:
        return None
    metadata = {field: row[field] for field in BIB_TEXT_FIELDS}
    metadata["year"] = row["year"]
    metadata["authors"] = []
    metadata["editors"] = []
    for person in people:
        key = "authors" if person["role"] == "author" else "editors"
        metadata[key].append({
            field: person[field]
            for field in _AUTHOR_KEYS
            if person[field] is not None
        })
    return metadata
