# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Library review, guarded mutation, save and receipt recovery."""
from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path
from typing import Any

from core.app.browser_capture.validation import (
    BrowserCaptureError,
    _IDENTITY_FIELDS,
    _IMPORT_CHECKPOINT_PENDING,
    _sha256_file,
    _text,
    _uuid,
)
from core.shared.filesystem_paths import io_path


def _service_module():
    """Resolve the service module at call time so patched names stay effective."""
    from core.app.browser_capture import service
    return service


def _library_review(service, message: dict[str, Any], *, revalidate_after_rollback: bool = False) -> dict[str, Any]:
    capture_id = _uuid(message.get("capture_id"), "capture_id")
    operator_attested = message.get("operator_attested")
    if operator_attested is not True:
        raise BrowserCaptureError("explicit Library identity confirmation is required")
    source_tier = message.get("source_tier", "fulltext")
    if source_tier not in {"fulltext", "abstract"}:
        raise BrowserCaptureError("source tier must be fulltext or abstract")
    reason = _text(message.get("reason"), "Library identity reason", limit=1000, allow_empty=False)
    metadata = service._normalize_metadata(message.get("metadata"))
    capture = service._capture_row(capture_id)
    if capture["status"] not in {"library_review", "library_reviewed"}:
        raise BrowserCaptureError("capture is not available for Library review")
    if capture["role"] != "main":
        raise BrowserCaptureError("supplements cannot be saved as reusable Library full text")
    if (not revalidate_after_rollback and capture["status"] == "library_reviewed"
            and capture["operator_confirmed"] and capture.get("last_error") == _IMPORT_CHECKPOINT_PENDING):
        # The authority has not acknowledged the import. Keep the consent
        # and let the next Save submit its full replacement intent.
        return {
            "status": "library_reviewed", "source_tier": capture["task_source_tier"],
            "metadata": service._load_capture_metadata(capture_id),
        }
    if service._library_finalization_pending(capture):
        return {
            "status": "library_reviewed",
            "source_tier": capture["task_source_tier"],
            "metadata": service._load_capture_metadata(capture_id),
            "finalizing_saved_content": True,
        }
    importer, row = service._ensure_library_inspection(capture)
    for field in _IDENTITY_FIELDS:
        if field in metadata:
            row[field] = metadata[field]
    authors = metadata.get("authors") or []
    row["authors"] = "; ".join(
        str(person.get("name") or "").strip()
        for person in authors if str(person.get("name") or "").strip()
    )
    try:
        reviewed = importer.review_identity(
            row, operator_attested=True, source_tier=source_tier,
        )
    except Exception as exc:
        raise BrowserCaptureError(f"Library identity review failed: {exc}") from None
    if reviewed.get("status") != "identified":
        return {
            "status": "needs_review",
            "inspection": {
            key: reviewed.get(key) for key in ("title", "doi", "pmid", "pmcid", "arxiv_id", "isbn", "year", "authors", "source_kind", "booktitle", "edition", "reason", "reason_code")
            },
        }
    service._save_capture_metadata(capture_id, metadata)
    with service.store.connect() as connection:
        connection.execute(
            "UPDATE captures SET status='library_reviewed',task_source_tier=?,operator_confirmed=1,operator_reason=?,updated_at=?,last_error=NULL WHERE capture_id=?",
            (source_tier, reason, _service_module().utc_now(), capture_id),
        )
    return {
        "status": "library_reviewed",
        "source_tier": source_tier,
        "inspection": {
            key: reviewed.get(key) for key in ("title", "doi", "pmid", "pmcid", "arxiv_id", "isbn", "year", "authors", "source_kind", "booktitle", "edition")
        },
        "metadata": service._load_capture_metadata(capture_id),
    }


def _library_mutation(service, operation):
    if not service.environ.get("CITATION_VERIFIER_INTEGRITY_SOCKET"):
        return operation()
    from core.app.cache_maintenance import mutate_library
    from core.app.desktop import discover_run_briefs
    from core.infra.db import RunRepository
    from core.infra.db.connection import run_source_mutation_lock

    for row in discover_run_briefs(str(service.runs_root)):
        if not row.get("available") or row["run_status"] == "active":
            continue
        run_dir = row["run_dir"]
        repo = RunRepository.open_readonly(run_dir)
        try:
            protected = repo.get_execution_assurance().protection == "agent_attested"
        finally:
            repo.close()
        if protected:
            with run_source_mutation_lock(run_dir):
                return mutate_library(run_dir, operation, environ=service.environ)
    raise BrowserCaptureError("protected Chrome Library saving requires an inactive authority-enrolled run")


def _library_save(service, message: dict[str, Any]) -> dict[str, Any]:
    capture_id = _uuid(message.get("capture_id"), "capture_id")
    capture = service._capture_row(capture_id)
    source_tier = capture.get("task_source_tier") or "fulltext"
    if source_tier not in {"fulltext", "abstract"}:
        raise BrowserCaptureError("capture source tier is invalid")
    replacement = message.get("replacement")
    if replacement is not None and (
        source_tier != "fulltext"
        or not isinstance(replacement, dict)
        or set(replacement) != {"work_id", "revision"}
        or not isinstance(replacement["work_id"], str)
        or not re.fullmatch(r"work-[0-9a-f]{20}", replacement["work_id"])
        or not isinstance(replacement["revision"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", replacement["revision"])
    ):
        raise BrowserCaptureError("invalid full-text replacement confirmation")
    if capture["status"] == "saved":
        service._complete_request(capture.get("request_id"))
        return {
            **service._capture_view(capture),
            **service._saved_library_outcome(capture),
        }
    if capture["mode"] != "library" or capture["status"] != "library_reviewed":
        raise BrowserCaptureError("complete and confirm Library review before saving")
    saved = None
    if capture.get("library_work_id") and capture.get("library_item_id") and capture.get("parsed_text_id"):
        saved = service._recover_saved_library_receipt(capture, service._importer(capture))
        if saved is None or any(
            saved[key] != capture[column] for key, column in (
                ("work_id", "library_work_id"), ("library_item_id", "library_item_id"),
                ("parsed_text_id", "parsed_text_id"),
            )
        ):
            raise BrowserCaptureError("saved Library receipt no longer matches the original and parsed text")
        outcome = service._saved_library_outcome(capture)
    else:
        def import_document():
            importer = service._importer(capture)
            row = importer.pending_row(capture["expected_sha256"])
            if row is None:
                prior = service._recover_saved_library_receipt(capture, importer)
                if prior is not None:
                    return prior
                if not (service.environ.get("CITATION_VERIFIER_INTEGRITY_SOCKET")
                        and capture.get("last_error") == _IMPORT_CHECKPOINT_PENDING and capture["operator_confirmed"]):
                    raise BrowserCaptureError("Library review row is missing and no durable saved receipt matches")
                # The gate admitted a new transition on a clean store, but the
                # interrupted import's external session survived its rollback.
                # Check the captured bytes and repeat the original review in a
                # fresh session. The old session remains available for audit.
                with service.store.connect() as connection:
                    connection.execute("UPDATE captures SET importer_session_id=? WHERE capture_id=?",
                                       (str(uuid.uuid4()), capture_id))
                review = service._library_review({
                    "capture_id": capture_id, "operator_attested": True, "source_tier": source_tier,
                    "reason": capture["operator_reason"], "metadata": service._load_capture_metadata(capture_id),
                }, revalidate_after_rollback=True)
                if review["status"] != "library_reviewed":
                    raise BrowserCaptureError("recovered Library source requires a new identity review")
                importer = service._importer(service._capture_row(capture_id))
                row = importer.pending_row(capture["expected_sha256"])
                if row is None:
                    raise BrowserCaptureError("recovered Library source could not be revalidated")
            if service.environ.get("CITATION_VERIFIER_INTEGRITY_SOCKET"):
                with service.store.connect() as connection:
                    connection.execute("UPDATE captures SET last_error=? WHERE capture_id=?",
                                       (_IMPORT_CHECKPOINT_PENDING, capture_id))
            result = importer.save(
                [row], source_tier=source_tier, replacement=replacement,
                protect_existing_fulltext=source_tier == "fulltext",
            )
            stored = next((item for item in result if item.get("status") == "stored"), None)
            if stored is None:
                reason = next((item.get("reason") for item in result if item.get("reason")), "Library save failed")
                # A failure may follow archiving the original. Leave the lease open.
                raise BrowserCaptureError(str(reason))
            return stored

        try:
            saved = service._library_mutation(import_document)
        except BrowserCaptureError as exc:
            reason = str(exc)[:1000]
            with service.store.connect() as connection:
                connection.execute("UPDATE captures SET last_error=?,updated_at=? WHERE capture_id=?",
                                   (reason, _service_module().utc_now(), capture_id))
            return {"status": "needs_review", "reason": reason}
        outcome = {
            "already_in_library": bool(saved.get("already_in_library")),
            "replaced": bool(saved.get("replaced")),
        }
        # The importer has already admitted the original and parsed text.
        # Persist its exact receipt before the later editable catalog update
        # so a metadata failure can be retried without reimporting the file.
        with service.store.connect() as connection:
            connection.execute(
                "UPDATE captures SET library_work_id=?,library_item_id=?,parsed_text_id=?,updated_at=?,last_error=NULL WHERE capture_id=?",
                (saved.get("work_id"), saved.get("library_item_id"), saved.get("parsed_text_id"), _service_module().utc_now(), capture_id),
            )
    metadata = service._load_capture_metadata(capture_id)
    try:
        from core.app.library import catalog

        ref = {
            field: saved.get(field)
            for field in (
                "title", "year", "doi", "pmid", "pmcid", "arxiv_id", "isbn",
                "source_kind", "booktitle", "edition",
            )
            if saved.get(field) not in (None, "")
        }
        for field in ("source_kind", "booktitle", "edition"):
            if ref.get(field) in (None, "") and metadata.get(field) not in (None, ""):
                ref[field] = metadata[field]
        ref["authors"] = [
            {"name": part.strip()}
            for part in str(saved.get("authors") or "").split(";") if part.strip()
        ]
        trusted_source_url = saved.get("url") or capture.get("source_url")
        if trusted_source_url:
            ref["url"] = trusted_source_url
        provenance = {
            "kind": "user_library_review",
            "provider": "browser_capture",
            "method": (
                "operator_reviewed_browser_capture"
                if source_tier == "fulltext"
                else "operator_reviewed_browser_capture_abstract"
            ),
            "status": "accepted",
            "identity_state": "user_reviewed",
            "identity_status": "user_library_reviewed",
            "identity_note": _text(capture.get("operator_reason"), "Library identity reason", limit=1000, allow_empty=False),
            "source_url": capture.get("source_url"),
            "origin": capture.get("file_name"),
            "import_filename": capture.get("file_name"),
            "content_sha256": capture["expected_sha256"],
            "supplied_by": "user",
            "supplied_via": "browser_capture",
        }
        def record_metadata():
            result = catalog.record_work(
                service.anchor_run, ref, metadata=metadata, provenance=provenance,
                environ=service.environ,
            )
            if result.get("work_id") != saved.get("work_id"):
                raise BrowserCaptureError("edited catalog metadata resolved to a different work")

        service._library_mutation(record_metadata)
    except Exception as exc:
        with service.store.connect() as connection:
            connection.execute(
                "UPDATE captures SET last_error=?,updated_at=? WHERE capture_id=?",
                (f"catalog metadata update failed: {exc}"[:1000], _service_module().utc_now(), capture_id),
            )
        return {"status": "needs_review", "reason": str(exc)[:1000]}
    with service.store.connect() as connection:
        connection.execute(
            "UPDATE captures SET status='saved',library_work_id=?,library_item_id=?,parsed_text_id=?,updated_at=?,last_error=NULL WHERE capture_id=?",
            (
                saved.get("work_id"), saved.get("library_item_id"),
                saved.get("parsed_text_id"), _service_module().utc_now(), capture_id,
            ),
        )
    service._complete_request(capture.get("request_id"))
    return {
        **service._capture_view(service._capture_row(capture_id)),
        **outcome,
    }


def _saved_library_outcome(service, capture: dict[str, Any]) -> dict[str, bool]:
    """Read the durable importer receipt for an idempotent Library response."""
    try:
        importer = service._importer(capture)
        session = importer._load_session(str(capture["importer_session_id"]))
        record = session["files"].get(str(capture["expected_sha256"]))
    except Exception:
        record = None
    saved = record if isinstance(record, dict) and record.get("saved") is True else {}
    return {
        "already_in_library": saved.get("saved_already_in_library") is True,
        "replaced": saved.get("saved_replaced") is True,
    }


def _recover_saved_library_receipt(service, capture: dict[str, Any], importer: Any) -> dict[str, Any] | None:
    """Recover only the exact importer receipt bound to this capture's bytes and path."""
    try:
        session = importer._load_session(str(capture["importer_session_id"]))
        record = session["files"].get(str(capture["expected_sha256"]))
    except Exception:
        return None
    if not isinstance(record, dict) or record.get("saved") is not True:
        return None
    source_tier = capture.get("task_source_tier") or "fulltext"
    if (
        source_tier not in {"fulltext", "abstract"}
        or record.get("saved_source_tier", "fulltext") != source_tier
    ):
        return None
    source_ref = str(record.get("source_path") or "")
    if not source_ref or Path(source_ref).resolve() != Path(capture["file_path"]).resolve():
        return None
    from core.fetch.storage import content_store

    from core.infra.db.connection import connect_readonly

    database = content_store.db_path(service.anchor_run, service.environ)
    if not Path(database).is_file():
        return None
    connection = connect_readonly(database)
    try:
        saved_work_id = str(record.get("saved_work_id") or "")
        saved_item_id = str(record.get("saved_library_item_id") or "")
        saved_text_id = str(record.get("saved_parsed_text_id") or "")
        saved_text_sha256 = str(record.get("saved_parsed_text_sha256") or "")
        saved_text_chars = record.get("saved_parsed_text_char_count")
        if (
            saved_work_id and saved_item_id and saved_text_id
            and re.fullmatch(r"[0-9a-f]{64}", saved_text_sha256)
            and type(saved_text_chars) is int
        ):
            rows = connection.execute(
                "SELECT li.work_id,li.library_item_id,pt.parsed_text_id,"
                "li.stored_relpath AS original_relpath,pt.stored_relpath AS text_relpath,"
                "pt.sha256 AS text_sha256,pt.char_count AS text_char_count "
                "FROM library_items li JOIN parsed_texts pt "
                "ON pt.library_item_id=li.library_item_id AND pt.work_id=li.work_id "
                "WHERE li.work_id=? AND li.library_item_id=? AND li.sha256=? "
                "AND li.active=1 AND li.bytes_present=1 AND pt.parsed_text_id=? "
                "AND pt.tier=? AND pt.active=1 AND pt.missing=0 "
                "AND pt.sha256=? AND pt.char_count=? AND pt.content_version IS ? "
                "AND pt.supplied_via='user_library_review'",
                (
                    saved_work_id, saved_item_id, capture["expected_sha256"],
                    saved_text_id, source_tier, saved_text_sha256, saved_text_chars,
                    record.get("saved_content_version"),
                ),
            ).fetchall()
        else:
            # Older import sessions did not persist the exact saved IDs.
            rows = connection.execute(
                "SELECT li.work_id,li.library_item_id,pt.parsed_text_id,"
                "li.stored_relpath AS original_relpath,pt.stored_relpath AS text_relpath,"
                "pt.sha256 AS text_sha256,pt.char_count AS text_char_count "
                "FROM library_items li JOIN parsed_texts pt "
                "ON pt.library_item_id=li.library_item_id AND pt.work_id=li.work_id "
                "WHERE li.sha256=? AND li.active=1 AND li.bytes_present=1 "
                "AND pt.source_ref=? AND pt.tier=? AND pt.active=1 AND pt.missing=0 "
                "AND pt.supplied_via='user_library_review'",
                (capture["expected_sha256"], source_ref, source_tier),
            ).fetchall()
    finally:
        connection.close()
    if len(rows) != 1:
        return None
    try:
        from core.app.library import catalog_files

        root = Path(content_store.storage_root(service.anchor_run, service.environ)).resolve()
        original_path = catalog_files._store_path(root, rows[0]["original_relpath"])
        text_path = catalog_files._store_path(root, rows[0]["text_relpath"])
        if _sha256_file(Path(io_path(original_path))) != capture["expected_sha256"]:
            return None
        with open(io_path(text_path), "r", encoding="utf-8") as handle:
            saved_text = handle.read()
        if (
            len(saved_text) != int(rows[0]["text_char_count"])
            or hashlib.sha256(saved_text.encode("utf-8")).hexdigest() != rows[0]["text_sha256"]
        ):
            return None
    except (OSError, UnicodeError, ValueError):
        return None
    return {
        "work_id": rows[0]["work_id"],
        "library_item_id": rows[0]["library_item_id"],
        "parsed_text_id": rows[0]["parsed_text_id"],
        "already_in_library": bool(record.get("saved_already_in_library")),
        "replaced": record.get("saved_replaced") is True,
    }
