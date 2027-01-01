# core/app/guided_fetch_validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Staged-source validation and Proceed payload shaping for guided Fetch."""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path

from core.app.guided_fetch_ocr_artifacts import _sha256_path
from core.app.guided_fetch_payloads import waived_payload
from core.fetch.admission import provided_fulltext
from core.shared.filesystem_paths import io_path


def _task_ref_ids(task: dict) -> list[str]:
    if task.get("kind") in {"fetch", "source_identity_attestation"}:
        ref_id = task.get("ref_id")
        return [ref_id] if isinstance(ref_id, str) and ref_id else []
    if task.get("kind") == "browser_challenge":
        references = task.get("references")
        if not isinstance(references, list):
            return []
        return [
            item["ref_id"] for item in references
            if isinstance(item, dict) and isinstance(item.get("ref_id"), str)
            and item["ref_id"]
        ]
    return []


def _validate_staged_source(
    ref_id: str, payload: dict, *, allow_ocr_scan: bool = False,
) -> None:
    if not isinstance(ref_id, str) or not ref_id:
        raise ValueError("guided Fetch ref_id must be non-empty")
    if not isinstance(payload, dict):
        raise ValueError("guided Fetch source payload must be an object")
    allowed = {
        "found", "guided_fetch", "identity_attested", "source_tier", "file_path", "url",
        "ocr_scan_file_path", "source_metadata", "accepted_identity_warnings",
    }
    if set(payload) - allowed or payload.get("found") is not True:
        raise ValueError("guided Fetch staged source has an invalid shape")
    if (
        payload.get("guided_fetch") is not True
        or (
            payload.get("identity_attested") is not True
            and not (
                allow_ocr_scan
                and "ocr_scan_file_path" in payload
                and payload.get("identity_attested") is False
            )
        )
        or "text" in payload
    ):
        raise ValueError("guided Fetch staged source must be file-only")
    if not isinstance(payload.get("file_path"), str) or not payload["file_path"].strip():
        raise ValueError("guided Fetch staged source requires file_path")
    if payload.get("source_tier", "fulltext") not in {"fulltext", "abstract"}:
        raise ValueError("guided Fetch staged source tier is invalid")
    if "url" in payload and (
        not isinstance(payload["url"], str) or not payload["url"].strip()
    ):
        raise ValueError("guided Fetch source_ref must be non-empty")
    if "source_metadata" in payload and (
        not isinstance(payload["source_metadata"], dict)
        # An abstract carries at most the DOI of the page the user accepted.
        or (payload.get("source_tier", "fulltext") != "fulltext"
            and set(payload["source_metadata"]) - {"doi"})
    ):
        raise ValueError("guided Fetch source metadata requires a full-text file object")
    if "accepted_identity_warnings" in payload:
        from core.fetch.admission import identity_warnings

        accepted = payload["accepted_identity_warnings"]
        try:
            canonical = identity_warnings.validated(accepted)
        except ValueError:
            canonical = ()
        if (
            not canonical or list(canonical) != list(accepted)
            or payload.get("identity_attested") is not True
        ):
            raise ValueError("guided Fetch accepted identity warnings are invalid")
    if "ocr_scan_file_path" in payload:
        if not allow_ocr_scan:
            raise ValueError("guided OCR evidence can only be staged by the OCR action")
        if (
            payload.get("source_tier", "fulltext") != "fulltext"
            or Path(payload["file_path"]).suffix.lower() != ".txt"
            or not isinstance(payload.get("ocr_scan_file_path"), str)
            or Path(payload["ocr_scan_file_path"]).suffix.lower() != ".pdf"
        ):
            raise ValueError("guided OCR source requires text and its original PDF")
        source_ref = payload.get("url")
        if not isinstance(source_ref, str) or not re.fullmatch(
            r"urn:callimachus:ocr-scan:sha256:[0-9a-f]{64}", source_ref,
        ):
            raise ValueError("guided OCR source requires a hash-bound scan reference")
        expected = source_ref.rsplit(":", 1)[-1]
        if _sha256_path(Path(payload["ocr_scan_file_path"])) != expected:
            raise ValueError("guided OCR source PDF hash does not match its reference")


def _proceed_payload(
    ref_id: str, payload: dict, run_dir: str | None = None,
) -> tuple[dict, bool]:
    """Turn an unprocessed scanned PDF into an explicit waiver with its PDF."""
    if (
        payload.get("found") is True
        and "ocr_scan_file_path" not in payload
        and isinstance(payload.get("file_path"), str)
        and Path(payload["file_path"]).suffix.lower() == ".pdf"
        and Path(io_path(payload["file_path"])).is_file()
        and provided_fulltext.pdf_requires_ocr(
            io_path(payload["file_path"]), run_dir=run_dir,
        )
    ):
        return ({
            **waived_payload(),
            "ocr_scan_file_path": payload["file_path"],
        }, True)
    return deepcopy(payload), False
