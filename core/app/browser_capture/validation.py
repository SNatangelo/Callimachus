# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed-protocol field tables and capture input validation helpers."""
from __future__ import annotations

import hashlib
from importlib import import_module
import os
import re
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from core.app.browser_capture.store import BIB_TEXT_FIELDS
from core.shared.filesystem_paths import io_path, is_within, logical_path


_HEX_256 = re.compile(r"[0-9a-f]{64}\Z")
_UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z"
)
_IDENTITY_FIELDS = (
    "title", "doi", "pmid", "pmcid", "arxiv_id", "isbn", "year", "authors",
    "source_kind", "booktitle", "edition",
)
_AUTHOR_KEYS = {"name", "given", "family", "particle", "suffix", "literal", "orcid"}
_SENSITIVE_QUERY_KEYS = {
    "access_token", "api_key", "apikey", "auth", "authorization", "key", "password",
    "session", "signature", "sig", "token",
}
PROTOCOL_VERSION = 1
_IMPORT_CHECKPOINT_PENDING = "Library import is awaiting its integrity checkpoint."
_MESSAGE_FIELDS = {
    "hello": {"id", "version", "type"},
    "capabilities": {"id", "version", "type"},
    "pending": {"id", "version", "type", "request_id"},
    "guided_sources": {"id", "version", "type"},
    "guided_session": {"id", "version", "type"},
    "guided_session_ack": {"id", "version", "type", "session_id"},
    "guided_attach": {
        "id", "version", "type", "session_id", "ref_id", "replace_existing",
    },
    "begin": {
        "id", "version", "type", "capture_id", "request_id", "file_name",
        "content_type", "source_url", "role", "size", "sha256",
    },
    "chunk": {"id", "version", "type", "capture_id", "sequence", "data"},
    "commit": {"id", "version", "type", "capture_id"},
    "status": {"id", "version", "type", "capture_id", "request_id"},
    "task_confirm": {
        "id", "version", "type", "request_id", "capture_id", "source_tier",
        "reason", "metadata", "confirmed_page_doi",
    },
    "library_inspect": {"id", "version", "type", "capture_id"},
    "library_review": {
        "id", "version", "type", "capture_id", "operator_attested", "reason",
        "metadata", "source_tier",
    },
    "library_lookup": {"id", "version", "type", "metadata"},
    "library_save": {"id", "version", "type", "capture_id", "replacement"},
    "library_bibliography_save": {
        "id", "version", "type", "submission_id", "request_id", "operator_attested", "reason",
        "metadata",
    },
    "identity_decision": {
        "id", "version", "type", "request_id", "target_sha256", "action", "reason",
    },
    "download_import": {
        "id", "version", "type", "capture_id", "request_id", "download_id",
        "profile_path", "file_path", "source_url", "role",
    },
}



class BrowserCaptureError(ValueError):
    """A protocol request failed closed at its owner boundary."""


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    service_datetime = import_module("core.app.browser_capture.service").datetime
    try:
        parsed = service_datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _safe_url(value: Any, *, required: bool = False) -> str | None:
    if value in (None, "") and not required:
        return None
    if not isinstance(value, str) or len(value) > 8192:
        raise BrowserCaptureError("source URL must be an HTTP or HTTPS URL")
    try:
        parsed = urllib.parse.urlsplit(value.strip())
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError
        if parsed.username is not None or parsed.password is not None:
            raise ValueError
        port = parsed.port
        host = parsed.hostname.encode("idna").decode("ascii").lower()
        netloc = host if port is None else f"{host}:{port}"
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        clean_query = urllib.parse.urlencode([
            (key, "[redacted]" if key.casefold() in _SENSITIVE_QUERY_KEYS else item)
            for key, item in query
        ])
        return urllib.parse.urlunsplit((parsed.scheme.lower(), netloc, parsed.path, clean_query, ""))
    except (ValueError, UnicodeError):
        raise BrowserCaptureError("source URL must be an HTTP or HTTPS URL") from None


def _safe_metadata_url(value: Any) -> str | None:
    """Validate a bibliographic URL while retaining safe citation fragments."""
    if value in (None, ""):
        return None
    if not isinstance(value, str) or len(value) > 8192:
        raise BrowserCaptureError("bibliographic URL must be an HTTP or HTTPS URL")
    raw = value.strip()
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise BrowserCaptureError("bibliographic URL contains a control character")
    try:
        parsed = urllib.parse.urlsplit(raw)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError
        if parsed.username is not None or parsed.password is not None:
            raise ValueError
        port = parsed.port
        host = parsed.hostname
        if ":" in host:
            if not parsed.netloc.startswith("["):
                raise ValueError
            host = f"[{host.lower()}]"
        else:
            host = host.encode("idna").decode("ascii").lower()
        netloc = host if port is None else f"{host}:{port}"
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        clean_query = urllib.parse.urlencode([
            (key, "[redacted]" if key.casefold() in _SENSITIVE_QUERY_KEYS else item)
            for key, item in query
        ])

        # OAuth-style fragments are query-like too. Redact only sensitive pair
        # values, keeping ordinary anchors and the other fragment text intact.
        fragment = parsed.fragment
        query_start = fragment.find("?")
        fragment_prefix = fragment[:query_start + 1] if query_start >= 0 else ""
        fragment_query = fragment[query_start + 1:] if query_start >= 0 else fragment
        if "=" in fragment_query:
            clean_pairs = []
            for pair in fragment_query.split("&"):
                key, separator, item = pair.partition("=")
                sensitive_key = urllib.parse.unquote_plus(key).casefold()
                if separator and sensitive_key in _SENSITIVE_QUERY_KEYS:
                    clean_pairs.append(f"{key}=%5Bredacted%5D")
                else:
                    clean_pairs.append(pair)
            fragment = fragment_prefix + "&".join(clean_pairs)
        return urllib.parse.urlunsplit((
            parsed.scheme.lower(), netloc, parsed.path, clean_query, fragment,
        ))
    except (ValueError, UnicodeError):
        raise BrowserCaptureError("bibliographic URL must be an HTTP or HTTPS URL") from None


def _uuid(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise BrowserCaptureError(f"{label} must be a canonical UUID")
    return value


def _text(value: Any, label: str, *, limit: int = 2000, allow_empty: bool = True) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise BrowserCaptureError(f"{label} must be text no longer than {limit} characters")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise BrowserCaptureError(f"{label} must not be empty")
    if any(ord(char) < 32 and char not in "\t\n\r" for char in cleaned):
        raise BrowserCaptureError(f"{label} contains a control character")
    return cleaned


def _safe_filename(value: Any, extension: str) -> str:
    raw = _text(value, "file name", limit=240, allow_empty=False).replace("\\", "/")
    name = PurePosixPath(raw).name
    if not name or name in {".", ".."} or name.startswith("."):
        raise BrowserCaptureError("file name is invalid")
    suffix = Path(name).suffix.casefold()
    if suffix != extension:
        name = f"{name}{extension}" if not suffix else f"{Path(name).stem}{extension}"
    if any(ord(char) < 32 for char in name) or len(name) > 240:
        raise BrowserCaptureError("file name is invalid")
    return name


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(io_path(path), "rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_file(path: str | os.PathLike[str], allowed_root: Path) -> Path:
    supplied = Path(path)
    # A queued row may still spell the data folder through the user's link to it;
    # keep the name, but take the file from the real managed directory.
    if logical_path(supplied.parent) == logical_path(allowed_root):
        supplied = allowed_root / supplied.name
    for candidate in (Path(os.path.abspath(supplied)), Path(os.path.abspath(allowed_root))):
        for component in (candidate, *candidate.parents):
            if component.is_symlink():
                raise BrowserCaptureError("managed capture path cannot contain a symbolic link")
    resolved = logical_path(supplied, strict=True)
    if not is_within(resolved, allowed_root) or not os.path.isfile(io_path(resolved)):
        raise BrowserCaptureError("capture file escaped its managed directory")
    return resolved


def _extension_set() -> set[str]:
    from core.parse import extract

    return {str(item).casefold() for item in extract.supported_extensions()}


def _metadata_payload(row: dict[str, Any]) -> dict[str, Any]:
    result = {field: row.get(field) for field in BIB_TEXT_FIELDS}
    result["year"] = row.get("year")
    with_people = {"authors": [], "editors": []}
    for item in row.get("people", []):
        role = item.get("role")
        if role == "author":
            with_people["authors"].append({key: item[key] for key in _AUTHOR_KEYS if item.get(key)})
        elif role == "editor":
            with_people["editors"].append({key: item[key] for key in _AUTHOR_KEYS if item.get(key)})
    result.update(with_people)
    return result
