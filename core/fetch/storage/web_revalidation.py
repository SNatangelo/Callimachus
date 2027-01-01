# core/fetch/storage/web_revalidation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Ask a cited web page whether it changed since the Library's copy.

A reference known only by its web address is requested again on every run. When
the site gave an ETag or a Last-Modified date with the copy the Library holds,
the request carries it back, and a 304 answer lets the stored original stand in
for the body the site did not send again. The record kept here never holds the
body, and holds the addresses only as digests, so no secret in one is stored.
Any problem with a record or with the original means a plain full request.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.shared.filesystem_paths import io_path

from . import content_store
from .content_store_paths import _EXTERNAL_CACHE_SUBDIR, _managed_text_path
from .content_store_reuse import (
    _SCHOLARLY_ID_SCHEMES,
    _work_is_web_only,
    require_aware_timestamp,
)
from .response_disk_cache import _SENSITIVE_RESPONSE_HEADERS

STRATEGY = "reference_url"
# Typed fact of the attempt that stored the text of a page confirmed unchanged.
UNCHANGED = "page_unchanged"
SUBDIR = "web-revalidation"
_SCHEMA_VERSION = 1
_MAX_VALIDATOR_CHARS = 500
_TEXT_FIELDS = ("body_sha256", "final_url_sha256", "content_type")
_LOG = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


def _header(headers: Any, name: str) -> str:
    return next((
        str(value) for key, value in (headers or {}).items() if str(key).lower() == name
    ), "")


def _validators(headers: Any) -> dict[str, str]:
    """Return the usable ETag and Last-Modified values, exactly as received."""
    found = {}
    for field, name in (("etag", "etag"), ("last_modified", "last-modified")):
        value = _header(headers, name)
        # The response snapshot shortens long values; a cut one is no validator.
        if value.strip() and len(value) <= _MAX_VALIDATOR_CHARS and value.isascii() and value.isprintable():
            found[field] = value
    return found


def _record_path(run_dir: str, key: tuple) -> str:
    return os.path.join(
        content_store.storage_root(run_dir), _EXTERNAL_CACHE_SUBDIR, SUBDIR,
        f"{_digest(repr(key))}.json",
    )


def _read_record(path: str, key: tuple) -> dict | None:
    try:
        with open(io_path(path), encoding="utf-8") as handle:
            record = json.load(handle)
        if (
            not isinstance(record, dict)
            or record.get("schema_version") != _SCHEMA_VERSION
            or record.get("request_sha256") != _digest(repr(key))
            or not isinstance(record.get("headers"), dict)
            or any(not isinstance(record.get(field), str) for field in _TEXT_FIELDS)
        ):
            return None
        require_aware_timestamp(record.get("downloaded_at"), "downloaded_at")
        return record if _validators(record["headers"]) else None
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return None


def _write_record(path: str, record: dict) -> None:
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(io_path(os.path.dirname(path)), exist_ok=True)
        with open(io_path(tmp), "w", encoding="utf-8") as handle:
            json.dump(record, handle, separators=(",", ":"))
        os.replace(io_path(tmp), io_path(path))
    except OSError as exc:
        _LOG.debug("web page record not written: %s", type(exc).__name__)
        _remove(tmp)


def _remove(path: str) -> None:
    try:
        os.unlink(io_path(path))
    except OSError:
        pass


def _stored_original(run_dir: str, sha256: str, *, web_only: bool = False) -> bytes | None:
    """Return the archived original with exactly these bytes, or ``None``.

    ``web_only`` accepts only an original of a work known by its web address alone.
    """
    database = content_store.db_path(run_dir)
    if not os.path.isfile(io_path(database)):
        return None
    conn = sqlite3.connect(Path(database).absolute().as_uri() + "?mode=ro", uri=True)
    try:
        relpaths = [
            relpath for relpath, work_id in conn.execute(
                "SELECT stored_relpath, work_id FROM library_items "
                "WHERE sha256 = ? AND bytes_present = 1 AND active = 1 ORDER BY library_item_id",
                (sha256,),
            ).fetchall()
            if not web_only or _work_is_web_only(conn, work_id)
        ]
    finally:
        conn.close()
    root = content_store.storage_root(run_dir)
    for relpath in relpaths:
        path = _managed_text_path(root, relpath)
        if path is None or not os.path.isfile(io_path(path)):
            continue
        with open(io_path(path), "rb") as handle:
            body = handle.read()
        if hashlib.sha256(body).hexdigest() == sha256:
            return body
    return None


def _usable_copy(run_dir: str, key: tuple) -> tuple[dict, bytes] | None:
    path = _record_path(run_dir, key)
    if not os.path.isfile(io_path(path)):
        return None
    record = _read_record(path, key)
    try:
        body = _stored_original(run_dir, record["body_sha256"]) if record else None
    except (OSError, sqlite3.Error) as exc:
        # The Library cannot be read now; that says nothing about the record.
        _LOG.debug("stored web page not read: %s", type(exc).__name__)
        return None
    if record is None or body is None:
        # Damaged, or its source is gone from the Library: of no further use.
        _remove(path)
        return None
    return record, body


def conditional(fetch_fn: Callable, key: tuple, run_dir: str | None) -> Callable:
    """Wrap ``fetch_fn`` so that a page with a stored copy is asked for its changes.

    Without a usable copy the request is the same as without this wrapper.
    """
    def fetch(url: str, *, headers_extra: dict[str, str] | None = None, **options):
        copy = _usable_copy(run_dir, key) if run_dir and not headers_extra else None
        if copy is not None:
            record, body = copy
            validators = _validators(record["headers"])
            asked = {
                name: validators[field]
                for field, name in (("etag", "If-None-Match"), ("last_modified", "If-Modified-Since"))
                if field in validators
            }
            answer = fetch_fn(url, headers_extra=asked, **options)
            if not isinstance(answer, dict) or answer.get("status") != 304:
                return _dated(answer)
            if _digest(str(answer.get("url") or "")) == record["final_url_sha256"]:
                return _rebuilt(answer, record, body)
            # Another address answered: its "not changed" is about another page.
        return _dated(fetch_fn(url, headers_extra=headers_extra, **options))

    return fetch


def _dated(result):
    """Note when a page that may be recorded was downloaded; a resumed run keeps it."""
    if isinstance(result, dict) and result.get("status") == 200 and _validators(result.get("headers")):
        return {**result, "received_at": _now()}
    return result


def _rebuilt(answer: dict, record: dict, body: bytes) -> dict:
    """Return the response the site would have sent had it repeated the body."""
    from core.fetch.transport.http import _result_dict

    return {
        **_result_dict(
            200, body, record["content_type"], answer["url"], record["headers"],
            redirect_chain=answer.get("redirect_chain"),
        ),
        "revalidated": {"confirmed_at": _now(), "downloaded_at": record["downloaded_at"]},
    }


def _may_be_recorded(ref: dict, request: Any, fetched: dict) -> bool:
    from .fetch_cache import _signed_url_expiry

    schemes = {scheme for scheme, _key in content_store.identity_aliases_for_ref(ref)}
    if "url" not in schemes or schemes & _SCHOLARLY_ID_SCHEMES:
        return False
    if request.options.get("headers_extra") or fetched.get("content_decoding_error"):
        return False
    if fetched.get("status") != 200 or fetched.get("challenge_markers") or not fetched.get("body"):
        return False
    headers = fetched.get("headers")
    if _header(headers, "content-range") or "no-store" in {
        part.strip().lower() for part in _header(headers, "cache-control").split(",")
    }:
        return False
    return all(
        _signed_url_expiry(url) is None and "@" not in urllib.parse.urlsplit(url).netloc
        for url in (request.url, fetched["url"])
    )


def after_candidate(
    run_dir: str, ref: dict, prepare_request: Callable[[], Any], fetched: Any,
    handled: dict,
) -> dict:
    """Record an accepted page, and say in its attempt when the site confirmed the copy."""
    attempt = handled.get("attempt", {})
    if not isinstance(fetched, dict):
        return attempt
    confirmed = fetched.get("revalidated")
    downloaded_at = confirmed["downloaded_at"] if confirmed else fetched.get("received_at")
    if not downloaded_at:
        return attempt
    stored = (handled.get("return") or {}).get("status") == "stored"
    if stored:
        try:
            _record_page(run_dir, ref, prepare_request(), fetched, downloaded_at,
                         confirmed["confirmed_at"] if confirmed else downloaded_at)
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
            _LOG.debug("web page not recorded: %s", type(exc).__name__)
    if not confirmed:
        return attempt
    note = (
        "the site confirmed the page has not changed since the stored copy of "
        f"{datetime.fromisoformat(downloaded_at).astimezone(timezone.utc).date().isoformat()}"
    )
    reason = attempt.get("reason")
    return {
        **attempt, "reason": f"{reason}; {note}" if reason else note,
        **({"reason_code": UNCHANGED} if stored else {}),
    }


def _record_page(
    run_dir: str, ref: dict, request: Any, fetched: dict, downloaded_at: str, confirmed_at: str,
) -> None:
    if request is None or not _may_be_recorded(ref, request, fetched):
        return
    body_sha256 = hashlib.sha256(fetched["body"]).hexdigest()
    # Written only for bytes the Library archived: they are the only copy.
    if _stored_original(run_dir, body_sha256, web_only=True) is None:
        return
    key = request.identity()
    _write_record(_record_path(run_dir, key), {
        "schema_version": _SCHEMA_VERSION,
        "request_sha256": _digest(repr(key)),
        "final_url_sha256": _digest(fetched["url"]),
        "status": 200,
        "content_type": fetched.get("content_type") or "",
        "headers": {
            name: value for name, value in fetched["headers"].items()
            if str(name).lower() not in _SENSITIVE_RESPONSE_HEADERS
        },
        "body_sha256": body_sha256,
        "downloaded_at": downloaded_at,
        "confirmed_at": confirmed_at,
    })
