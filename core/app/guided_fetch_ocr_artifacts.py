# core/app/guided_fetch_ocr_artifacts.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Hash-validated guided OCR sidecar loading and OCR payload helpers."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

from core.fetch.admission import provided_fulltext
from core.shared.filesystem_paths import io_path, logical_path


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(io_path(path)).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_live_ocr_draft(artifact: dict, superseded: set[str]) -> bool:
    return (
        artifact.get("status") == "done" and not artifact.get("discarded")
        and artifact.get("scan_id") not in superseded
    )


def _ocr_artifact_payload(artifact: dict[str, Any]) -> dict:
    text_path = artifact.get("text_file_path")
    scan_path = artifact.get("scan_path")
    digest = artifact.get("scan_sha256")
    if (
        not isinstance(text_path, str)
        or not isinstance(scan_path, str)
        or not isinstance(digest, str)
    ):
        raise ValueError("completed OCR artifact is incomplete")
    if _sha256_path(Path(scan_path)) != digest:
        raise ValueError("completed OCR artifact scan hash changed")
    return {
        "found": True,
        "guided_fetch": True,
        "identity_attested": artifact["identity_attested"],
        "source_tier": "fulltext",
        "file_path": text_path,
        "url": provided_fulltext.ocr_scan_source_ref(digest),
        "ocr_scan_file_path": scan_path,
    }


def _load_guided_ocr_artifacts(run_dir: str) -> dict[str, dict[str, Any]]:
    """Load only hash-validated, run-contained Guided Fetch OCR sidecars."""
    root = logical_path(run_dir)
    sources_dir = root / "sources"
    artifact_dir = sources_dir / "guided_ocr"
    sources_dir_io = Path(io_path(sources_dir))
    artifact_dir_io = Path(io_path(artifact_dir))
    if (
        not artifact_dir_io.exists()
        or sources_dir_io.is_symlink()
        or artifact_dir_io.is_symlink()
        or not artifact_dir_io.is_dir()
    ):
        return {}
    output: dict[str, dict[str, Any]] = {}
    for metadata_path_io in artifact_dir_io.glob("*.json"):
        if metadata_path_io.is_symlink():
            continue
        try:
            metadata = json.loads(metadata_path_io.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                continue
            scan_id = metadata.get("scan_id")
            ref_id = metadata.get("ref_id")
            scan_token = metadata.get("scan_token")
            scan_sha256 = metadata.get("scan_sha256")
            status = metadata.get("status")
            if (
                not isinstance(scan_id, str)
                or not re.fullmatch(r"[0-9a-f]{64}", scan_id)
                or not isinstance(ref_id, str)
                or not ref_id
                or not isinstance(scan_token, str)
                or not isinstance(scan_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", scan_sha256)
                or provided_fulltext.ocr_scan_id(ref_id, scan_token, scan_sha256) != scan_id
                or status not in {"pending", "failed", "done"}
                or metadata_path_io.stem != scan_id
            ):
                continue
            scan_path = artifact_dir / f"{scan_id}.pdf"
            scan_path_io = Path(io_path(scan_path))
            if scan_path_io.is_symlink() or not scan_path_io.is_file():
                continue
            resolved_scan = logical_path(scan_path, strict=True)
            resolved_scan.relative_to(root)
            if _sha256_path(resolved_scan) != scan_sha256:
                continue
            display_name = metadata.get("display_name")
            source_ref = metadata.get("source_ref")
            reason = metadata.get("reason")
            ref_number = metadata.get("ref_number")
            if (
                not isinstance(display_name, str)
                or Path(display_name).name != display_name
                or not isinstance(source_ref, str)
                or (reason is not None and not isinstance(reason, str))
                or (ref_number is not None and type(ref_number) is not int)
                or type(metadata.get("discarded", False)) is not bool
                or type(metadata.get("identity_attested")) is not bool
            ):
                continue
            text_path: Path | None = None
            if status == "done":
                relative = metadata.get("text_path")
                text_sha256 = metadata.get("text_sha256")
                method = metadata.get("ocr_method")
                if (
                    not isinstance(relative, str)
                    or not re.fullmatch(
                        rf"sources/guided_ocr/{re.escape(scan_id)}-[0-9a-f]{{64}}\.txt",
                        relative,
                    )
                    or not isinstance(text_sha256, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", text_sha256)
                    or not isinstance(method, str)
                    or not method
                ):
                    continue
                text_path = root / Path(*PurePosixPath(relative).parts)
                text_path_io = Path(io_path(text_path))
                if text_path_io.is_symlink() or not text_path_io.is_file():
                    continue
                resolved_text = logical_path(text_path, strict=True)
                resolved_text.relative_to(root)
                if _sha256_path(text_path) != text_sha256:
                    continue
                metadata["text_file_path"] = str(resolved_text)
            elif (
                metadata.get("text_path") is not None
                or metadata.get("text_sha256") is not None
                or metadata.get("ocr_method") is not None
            ):
                continue
            metadata["scan_path"] = str(resolved_scan)
            metadata["path"] = str(resolved_scan)
            metadata["sha256"] = scan_sha256
            output[scan_id] = metadata
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return output


def _ocr_failure_reason(exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return "The selected PDF is unavailable. Replace it and retry OCR."
    if isinstance(exc, ValueError) and "quality gate" in str(exc):
        return "OCR did not produce text that passed the quality check. Replace the PDF or provide readable text."
    if isinstance(exc, RuntimeError) and str(exc).startswith("no OCR backend available"):
        return "No OCR engine is available. Install the OCR components for this Callimachus runtime, then retry this PDF."
    if isinstance(exc, RuntimeError):
        return "The OCR backend could not process this PDF. Check OCR availability or replace the scan."
    return f"OCR failed ({type(exc).__name__}). Replace the PDF or retry."
