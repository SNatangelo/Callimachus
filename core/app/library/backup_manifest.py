# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Manifest identity, metadata and validation for the library backup."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from core.app.library import catalog_metadata
from core.app.library.backup_files import LibraryBackupError
from core.fetch.storage import content_store
from core.fetch.storage.content_store_reuse import require_aware_timestamp


_VERIFIED_CLOCK_SKEW = timedelta(minutes=5)
_SHA = re.compile(r"^[0-9a-f]{64}$")
_WORK_FIELDS = ("doi", "pmid", "pmcid", "arxiv_id", "isbn", "issn", "url", "title", "year", "first_author_surname", "raw_entry", "source_kind", "booktitle", "edition")
_EXT_FORMAT = {
    ".pdf": "pdf", ".docx": "docx", ".tex": "latex", ".txt": "txt",
    ".md": "markdown", ".markdown": "markdown",
    ".html": "html", ".htm": "html", ".xhtml": "html",
}
_FORMAT_EXT = {
    "pdf": ".pdf", "docx": ".docx", "latex": ".tex", "txt": ".txt",
    "markdown": ".md", "html": ".html",
}


def _work_ref(row: sqlite3.Row) -> dict[str, Any]:
    result = {key: row[key] for key in _WORK_FIELDS if key != "raw_entry" and row[key] is not None}
    if row["normalized_raw_entry"]:
        result["raw_entry"] = row["normalized_raw_entry"]
    return result


def _portable_metadata(conn, work):
    metadata = catalog_metadata._read_metadata(conn, work)
    metadata.pop("first_author", None)
    metadata.pop("first_author_surname", None)
    _portable_ref(metadata)
    return metadata


def _validate_metadata(value, ref):
    if not isinstance(value, dict):
        raise LibraryBackupError("bibliographic metadata must be an object")
    for role in ("authors", "editors"):
        people = value.get(role, [])
        if not isinstance(people, list) or len(people) > 10000:
            raise LibraryBackupError("bibliographic people are malformed")
        for person in people:
            if (not isinstance(person, dict) or set(person) - set(catalog_metadata._AUTHOR_FIELDS)
                    or any(v is not None and not isinstance(v, str) for v in person.values())
                    or not any(person.get(k) for k in ("name", "literal", "family", "given"))):
                raise LibraryBackupError("bibliographic person is malformed")
    try:
        normalized = catalog_metadata._normalize_metadata(value, ref)
        _portable_ref(normalized)
    except (TypeError, ValueError) as exc:
        raise LibraryBackupError("invalid bibliographic metadata") from exc
    return normalized


def _portable_ref(ref: dict[str, Any]) -> dict[str, Any]:
    raw_entry = str(ref.get("raw_entry") or "")
    # Ignore only web scheme delimiters; paths elsewhere remain subject to the guard.
    raw_entry_paths = re.sub(r"(https?)://", r"\1 //", raw_entry, flags=re.IGNORECASE)
    if re.search(r"(?:[A-Za-z]:[\\/]|\\\\[^\\]+\\[^\\]+|/(?:Users|home|var)/)", raw_entry_paths):
        raise LibraryBackupError("library metadata contains a local file path")
    url = str(ref.get("url") or "")
    if url:
        try:
            parts = urlsplit(url)
        except ValueError as exc:
            raise LibraryBackupError("library metadata contains an invalid URL") from exc
        sensitive = {"token", "access_token", "api_key", "apikey", "key", "password", "passwd", "auth", "authorization", "signature", "sig"}
        if parts.scheme.casefold() == "file" or parts.username or parts.password or parts.fragment or any(k.casefold() in sensitive for k, _ in parse_qsl(parts.query, keep_blank_values=True)):
            raise LibraryBackupError("library metadata contains an authenticated or local URL")
    return ref


def _json_object(data: bytes) -> dict[str, Any]:
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise LibraryBackupError("library manifest contains duplicate JSON keys")
            result[key] = value
        return result
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LibraryBackupError("library manifest is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise LibraryBackupError("library manifest must be an object")
    return value


def _validate_manifest(
    manifest: dict[str, Any], names: set[str], *, format_name: str, version: int,
    max_originals: int, max_texts: int, max_members: int, max_total: int,
) -> dict[str, Any]:
    if set(manifest) != {"format", "version", "works", "aliases", "originals", "texts", "blobs"}:
        raise LibraryBackupError("library manifest has unsupported fields")
    if manifest["format"] != format_name:
        raise LibraryBackupError("unsupported library backup format")
    if type(manifest["version"]) is not int or manifest["version"] != version:
        # Version 2 archives (never released) carry no text provenance: refused, not upgraded.
        raise LibraryBackupError(
            f"unsupported library backup version {manifest['version']!r}: "
            f"this release restores only version {version} backups"
        )
    works, aliases = manifest["works"], manifest["aliases"]
    originals, texts, blobs = manifest["originals"], manifest["texts"], manifest["blobs"]
    if not isinstance(works, dict) or not isinstance(aliases, list) or not isinstance(originals, list) or not isinstance(texts, list) or not isinstance(blobs, list):
        raise LibraryBackupError("library manifest collections are malformed")
    if len(originals) > max_originals or len(texts) > max_texts or len(blobs) > max_members:
        raise LibraryBackupError("library backup contains too many entries")
    expected_blobs = set()
    original_refs: set[tuple[str, str, str, str]] = set()
    for key, entry in works.items():
        if not isinstance(key, str) or not isinstance(entry, dict) or set(entry) != {"identity", "scheme", "key", "metadata", "metadata_only"} or not isinstance(entry["identity"], dict):
            raise LibraryBackupError("library work metadata is malformed")
        if type(entry["metadata_only"]) is not bool:
            raise LibraryBackupError("library metadata-only flag is invalid")
        ref = entry["identity"]
        if set(ref) - set(_WORK_FIELDS) or not ref or any(
            (field == "year" and value is not None and (not isinstance(value, (str, int)) or isinstance(value, bool))
             or (field != "year" and not isinstance(value, str))
            ) for field, value in ref.items()
        ):
            raise LibraryBackupError("library work identity contains unsupported values")
        ref = _portable_ref(ref)
        _validate_metadata(entry["metadata"], ref)
        aliases_for_ref = content_store.identity_aliases_for_ref(ref)
        if not isinstance(entry["scheme"], str) or not isinstance(entry["key"], str) or entry["key"] != key or (entry["scheme"], key) not in aliases_for_ref:
            raise LibraryBackupError("library work identity does not match its canonical key")
    for kind, entries in (("original", originals), ("text", texts)):
        allowed = ({"work", "sha256", "blob", "size", "filename", "format"} if kind == "original" else {"work", "sha256", "blob", "size", "tier", "format", "content_version", "original", "last_verified_at", "origin", "acquisition_mode", "supplied_by", "supplied_via"})
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != allowed or not isinstance(entry.get("work"), str) or entry["work"] not in works or not isinstance(entry.get("sha256"), str) or not _SHA.fullmatch(entry["sha256"]) or not isinstance(entry.get("blob"), str) or not _SHA.fullmatch(entry["blob"]):
                raise LibraryBackupError(f"library {kind} metadata is malformed")
            if not isinstance(entry["size"], int) or isinstance(entry["size"], bool) or entry["size"] < 0:
                raise LibraryBackupError(f"library {kind} size is invalid")
            if kind == "original":
                if not isinstance(entry["filename"], str) or not entry["filename"] or Path(entry["filename"]).name != entry["filename"] or not isinstance(entry["format"], str) or entry["format"] not in _FORMAT_EXT:
                    raise LibraryBackupError("library original filename or format is invalid")
                original_refs.add((entry["work"], entry["sha256"], entry["format"], entry["filename"]))
            else:
                if not isinstance(entry["tier"], str) or entry["tier"] not in content_store.TIERS or entry["format"] is not None and (not isinstance(entry["format"], str) or len(entry["format"]) > 64) or entry["content_version"] is not None and (not isinstance(entry["content_version"], str) or len(entry["content_version"]) > 256):
                    raise LibraryBackupError("parsed text metadata is invalid")
                try:
                    verified_at = datetime.fromisoformat(
                        require_aware_timestamp(entry["last_verified_at"], "last_verified_at")
                    )
                except ValueError as exc:
                    raise LibraryBackupError("parsed text last-verified date is invalid") from exc
                if verified_at > datetime.now(timezone.utc) + _VERIFIED_CLOCK_SKEW:
                    # A date in the future would make the restored text look freshly verified.
                    raise LibraryBackupError("parsed text last-verified date is in the future")
                # Who acquired the text (see the restore below).
                if any(
                    not isinstance(entry[field], str) or not entry[field].strip() or len(entry[field]) > 512
                    for field in ("origin", "acquisition_mode", "supplied_by", "supplied_via")
                ):
                    raise LibraryBackupError("parsed text provenance is invalid")
                original = entry["original"]
                if original is not None:
                    if (
                        not isinstance(original, dict)
                        or set(original) != {"sha256", "format", "filename"}
                        or not isinstance(original["sha256"], str)
                        or not _SHA.fullmatch(original["sha256"])
                        or not isinstance(original["format"], str)
                        or original["format"] not in _FORMAT_EXT
                        or not isinstance(original["filename"], str)
                        or not original["filename"]
                        or Path(original["filename"]).name != original["filename"]
                        or "/" in original["filename"]
                        or "\\" in original["filename"]
                        or (entry["work"], original["sha256"], original["format"], original["filename"]) not in original_refs
                    ):
                        raise LibraryBackupError("parsed text original reference is invalid")
            if kind == "original" and entry["sha256"] != entry["blob"]:
                raise LibraryBackupError("original content digest is inconsistent")
            expected_blobs.add(entry["blob"])
    if sum(entry["size"] for entry in originals + texts) > max_total:
        raise LibraryBackupError("library entries exceed the total restore size limit")
    if not isinstance(blobs, list) or any(not isinstance(x, str) or not _SHA.fullmatch(x) for x in blobs) or len(blobs) != len(set(blobs)) or set(blobs) != expected_blobs:
        raise LibraryBackupError("library blob list is inconsistent")
    allowed_names = {"manifest.json", *(f"blobs/{digest}" for digest in blobs)}
    if not names <= allowed_names:
        raise LibraryBackupError("library archive contains missing or unexpected members")
    if len(aliases) != len(works) or {entry.get("work") for entry in aliases if isinstance(entry, dict)} != set(works):
        raise LibraryBackupError("library aliases are incomplete")
    for entry in aliases:
        if not isinstance(entry, dict) or set(entry) != {"work", "items"} or not isinstance(entry.get("work"), str) or entry["work"] not in works or not isinstance(entry["items"], list):
            raise LibraryBackupError("library aliases are malformed")
        expected = [[alias, scheme] for scheme, alias in content_store.identity_aliases_for_ref(works[entry["work"]]["identity"])]
        if entry["items"] != expected:
            raise LibraryBackupError("library aliases do not match the work identity")
    return manifest
