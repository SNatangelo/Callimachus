# core/resolve/answer_cache.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Answers of the bibliographic archives, kept between verifications.

Only what an archive answered is stored, never a verdict. An answer that found
something is reused for seven days, one that found nothing for a day; refusals,
errors and timeouts are never stored. Requests are stored without API keys or
the contact email, and an answer that repeats one of them is not stored.

An answer counts as *saved* for a run when it was obtained before the run was
created: a resumed run therefore keeps trusting what it asked itself. One that
another run obtained in the meantime is asked again: it is neither. The
resolve phase asks again, live, for a reference that saved answers would leave
unconfirmed or in doubt (see ``needs_live_answers``).

With ``CITATION_VERIFIER_RESOLVE_ANSWER_CACHE_DIR`` the answers live in that
folder and never expire, and nothing is asked twice: this is for repeating a
measurement on the same answers.
"""

from __future__ import annotations

import contextlib
import email.message
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import zlib
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from . import transport_telemetry as _transport_telemetry

ENV_ENABLED = "CITATION_VERIFIER_RESOLVE_ANSWER_CACHE"
ENV_FIXED_DIR = "CITATION_VERIFIER_RESOLVE_ANSWER_CACHE_DIR"
DB_FILENAME = "resolve_answers.sqlite"
FOUND_SECONDS = 7 * 24 * 3600
NOTHING_FOUND_SECONDS = 24 * 3600
MAX_BODY_BYTES = 8 * 1024 * 1024
# A shorter plain text is a notice ("Rate exceeded"), not an archive's answer.
_SHORTEST_PLAIN_TEXT = 1000
_USES_KEPT_SECONDS = 90 * 24 * 3600
_NOT_FOUND_STATUSES = frozenset({404, 410})
_SECRET_PARAMETERS = frozenset({
    "access_token", "api_key", "api-key", "apikey", "email", "insttoken", "key",
    "mailto", "token", "tool",
})
_SECRET_ENV_NAME = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD|MAILTO|EMAIL)(?:_\d+)?$")
_ERROR_FIELDS = ("error", "errors", "ERROR", "service-error")
_COUNT_FIELDS = ("count", "hitCount", "numFound", "total", "totalItems", "total-results", "@total")
_ROW_FIELDS = ("results", "items", "docs", "data", "bindings", "records")
_XML_NOTHING = re.compile(
    r"<[\w:.-]*(?:totalResults|numberOfRecords|Count|hitCount)\b[^>]*>\s*0\s*<", re.I,
)
_XML_ERROR = re.compile(r"<(?:\w+:)?ERROR\b|arxiv\.org/api/errors", re.I)
# Whole indexes that a provider keeps in memory once read. They would still be
# there when a reference is asked again live, so each run reads them itself.
_INDEXES_KEPT_IN_MEMORY = re.compile(
    r"GET https://(?:api\.github\.com|raw\.githubusercontent\.com|www\.jmlr\.org"
    r"|proceedings\.mlr\.press|sparql\.dblp\.org|cdn\.ncbi\.nlm\.nih\.gov)/")
_LOG = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS answers(
  request_key TEXT PRIMARY KEY, request TEXT NOT NULL, status INTEGER NOT NULL,
  body BLOB NOT NULL, is_text INTEGER NOT NULL, final_url TEXT,
  nothing_found INTEGER NOT NULL, stored_at REAL NOT NULL, run TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS saved_answer_uses(
  run TEXT NOT NULL, ref_id TEXT NOT NULL, oldest REAL NOT NULL, used_at REAL NOT NULL,
  PRIMARY KEY(run, ref_id));
CREATE TABLE IF NOT EXISTS runs_without_saved_answers(
  run TEXT PRIMARY KEY, chosen_at REAL NOT NULL);
"""

_open_lock = threading.Lock()
_open_caches: dict[str, "AnswerCache"] = {}


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    value = str((os.environ if environ is None else environ).get(ENV_ENABLED) or "").strip().lower()
    return value not in {"0", "false", "no", "off"}


def _run_key(run_dir: str) -> str:
    return os.path.normcase(os.path.abspath(run_dir))


class AnswerCache:
    """The stored answers as one run may use them."""

    def __init__(self, path: str, run_dir: str, run_started: float, *,
                 never_expires: bool = False, ignore_saved: bool = False) -> None:
        self._run = _run_key(run_dir)
        self._run_started = run_started
        self.never_expires = never_expires
        self._lock = threading.RLock()
        self._live_refs: set[str] = set()
        self._forgotten_uses: set[str] = set()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._conn: sqlite3.Connection | None = sqlite3.connect(
            path, timeout=5.0, check_same_thread=False, isolation_level=None,
        )
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            if not never_expires:
                self._drop_expired()
            if ignore_saved:
                self._conn.execute(
                    "INSERT OR REPLACE INTO runs_without_saved_answers VALUES(?, ?)",
                    (self._run, time.time()))
            # The choice belongs to the run, so a resumed run keeps it.
            self._ignore_saved = self._conn.execute(
                "SELECT 1 FROM runs_without_saved_answers WHERE run = ?", (self._run,)
            ).fetchone() is not None
            # "" stands for the whole run: some answers serve several references.
            self._oldest_used: dict[str, float] = dict(self._conn.execute(
                "SELECT ref_id, oldest FROM saved_answer_uses WHERE run = ?", (self._run,)))
        except BaseException:
            self._conn.close()
            raise

    def _drop_expired(self) -> None:
        now = time.time()
        self._conn.execute(
            "DELETE FROM answers WHERE stored_at < CASE nothing_found WHEN 1 THEN ? ELSE ? END",
            (now - NOTHING_FOUND_SECONDS, now - FOUND_SECONDS))
        self._conn.execute(
            "DELETE FROM saved_answer_uses WHERE used_at < ?", (now - _USES_KEPT_SECONDS,))
        self._conn.execute(
            "DELETE FROM runs_without_saved_answers WHERE chosen_at < ?",
            (now - _USES_KEPT_SECONDS,))

    @property
    def ignores_saved(self) -> bool:
        """Whether this run asks everything again, a choice kept when it is resumed."""
        return self._ignore_saved

    @property
    def usable(self) -> bool:
        """Whether answers can still be read and stored."""
        return self._conn is not None

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _storage_failed(self, error: Exception) -> None:
        """Ask the archives directly from now on; what was used stays on record."""
        _LOG.warning("Saved archive answers are unavailable (%s)", type(error).__name__)
        self.close()

    def _may_use(self, stored_at: float, stored_by: str, nothing_found: bool, request: str,
                 ref_ids: tuple[str, ...]) -> bool:
        obtained_by_this_run = stored_by == self._run and stored_at >= self._run_started
        if self._ignore_saved and not obtained_by_this_run:
            return False
        if self.never_expires:
            return True
        if not obtained_by_this_run and (
            stored_at >= self._run_started
            or self._live_refs.intersection(ref_ids) or _INDEXES_KEPT_IN_MEMORY.match(request)
        ):
            return False
        age = time.time() - stored_at
        return 0 <= age < (NOTHING_FOUND_SECONDS if nothing_found else FOUND_SECONDS)

    def lookup(self, key: str, request: str, ref_ids: tuple[str, ...]):
        """The usable answer as ``(status, body, final_url)``, else ``None``."""
        with self._lock:
            if self._conn is None:
                return None
            try:
                row = self._conn.execute(
                    "SELECT status, body, is_text, final_url, nothing_found, stored_at, run "
                    "FROM answers WHERE request_key = ?", (key,)).fetchone()
                if row is None or not self._may_use(
                    row[5], row[6], bool(row[4]), request, ref_ids,
                ):
                    return None
                body: str | bytes = zlib.decompress(row[1])
                if row[2]:
                    body = body.decode("utf-8")
                if row[5] < self._run_started:
                    self._record_use(row[5], ref_ids)
            except (sqlite3.Error, zlib.error, UnicodeDecodeError) as error:
                self._storage_failed(error)
                return None
        return row[0], body, row[3]

    def _record_use(self, stored_at: float, ref_ids: tuple[str, ...]) -> None:
        for ref_id in ("", *ref_ids):
            if stored_at >= self._oldest_used.get(ref_id, float("inf")):
                continue
            self._oldest_used[ref_id] = stored_at
            self._conn.execute(
                "INSERT OR REPLACE INTO saved_answer_uses VALUES(?, ?, ?, ?)",
                (self._run, ref_id, stored_at, time.time()))

    def store(self, key: str, request: str, status: int, body: str | bytes,
              final_url: str | None, *, nothing_found: bool) -> None:
        is_text = isinstance(body, str)
        packed = zlib.compress(body.encode("utf-8") if is_text else body)
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO answers VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (key, request, status, packed, int(is_text), final_url,
                     int(nothing_found), time.time(), self._run))
            except sqlite3.Error as error:
                self._storage_failed(error)

    def needs_live_answers(self, ref_id: str) -> bool:
        """Whether saved answers may have shaped this reference's result."""
        with self._lock:
            return (
                not self.never_expires and ref_id not in self._live_refs
                and "" in self._oldest_used
            )

    def asks_live(self, ref_id: str) -> bool:
        with self._lock:
            return ref_id in self._live_refs

    def require_live_answers(self, ref_id: str, *, forget_uses: bool) -> None:
        """From now on this reference only gets answers obtained by this run."""
        with self._lock:
            if self.never_expires:
                return
            self._live_refs.add(ref_id)
            if forget_uses:
                # Only here, not on disk: a run interrupted before the new
                # result is stored starts again from the old answers.
                if self._oldest_used.pop(ref_id, None) is not None:
                    self._forgotten_uses.add(ref_id)

    def result_stored(self, ref_id: str) -> None:
        """The stored result rests on live answers alone if its uses were forgotten."""
        with self._lock:
            if self._conn is None or ref_id not in self._forgotten_uses:
                return
            self._forgotten_uses.discard(ref_id)
            try:
                self._conn.execute(
                    "DELETE FROM saved_answer_uses WHERE run = ? AND ref_id = ?",
                    (self._run, ref_id))
            except sqlite3.Error as error:
                self._storage_failed(error)

    def oldest_answer_used(self, ref_id: str) -> str | None:
        """When the oldest saved answer behind this reference was obtained."""
        with self._lock:
            oldest = self._oldest_used.get(ref_id)
        return None if oldest is None else datetime.fromtimestamp(oldest, timezone.utc).isoformat()


@contextlib.contextmanager
def answers_kept(run_dir: str, run_created_at: str | None, *, ignore_saved: bool = False):
    """Let one run's Resolve phase reuse and store archive answers."""
    from core.fetch.storage import content_store

    cache = None
    if run_created_at is not None and enabled():
        fixed_dir = (os.environ.get(ENV_FIXED_DIR) or "").strip()
        if not fixed_dir and (os.environ.get("CITATION_VERIFIER_INTEGRITY_SOCKET") or "").strip():
            # The authority signs every file of the shared store by its bytes;
            # saved answers are only an accelerator and stay out of it.
            _LOG.info("Archive answers are not saved while an integrity authority protects the store")
            yield None
            return
        folder = fixed_dir or os.path.join(content_store.storage_root(run_dir), "external_cache")
        try:
            cache = AnswerCache(
                os.path.join(os.path.abspath(folder), DB_FILENAME), run_dir,
                datetime.fromisoformat(run_created_at).timestamp(),
                never_expires=bool(fixed_dir), ignore_saved=ignore_saved,
            )
        except (sqlite3.Error, OSError) as error:
            _LOG.warning("Saved archive answers are unavailable (%s)", type(error).__name__)
    if cache is None:
        yield None
        return
    key = _run_key(run_dir)
    with _open_lock:
        _open_caches[key] = cache
    try:
        yield cache
    finally:
        with _open_lock:
            _open_caches.pop(key, None)
        cache.close()


def cache_for(run_dir: str | None) -> AnswerCache | None:
    if not run_dir or not _open_caches:
        return None
    with _open_lock:
        return _open_caches.get(_run_key(run_dir))


def active() -> bool:
    """Whether the request about to be sent can use stored answers.

    Shorter-lived memories step aside while this is true: they do not know
    which of their answers are old.
    """
    cache = cache_for(_transport_telemetry.current_run_dir())
    return cache is not None and cache.usable


def answer_for(
    *, method: str, url: str, accept: str, headers_extra: Mapping[str, str] | None,
    shape: str, contact: str | None, send: Callable[[], tuple], body: bytes = b"",
) -> tuple:
    """The stored answer to this request, or ``send()``'s, stored when it may be.

    ``shape`` tells apart callers that receive the same page in another form.
    A stored "not found" is raised as the ``HTTPError`` it was.
    """
    cache = cache_for(_transport_telemetry.current_run_dir())
    if cache is None:
        return send()
    request = f"{method} {_without_secrets(url)}"
    key = hashlib.sha256(json.dumps([
        request, accept, sorted(name.lower() for name in headers_extra or {}), shape,
        hashlib.sha256(body).hexdigest(),
    ]).encode("utf-8")).hexdigest()
    ref_ids = _transport_telemetry.current_ref_ids()
    saved = cache.lookup(key, request, ref_ids)
    if saved is not None:
        status, saved_body, final_url = saved
        if status in _NOT_FOUND_STATUSES:
            raise urllib.error.HTTPError(
                url, status, "Not Found", email.message.Message(), io.BytesIO(b""))
        return (status, saved_body) if final_url is None else (status, saved_body, final_url)
    secrets = _secret_values(headers_extra, contact)
    try:
        answer = send()
    except urllib.error.HTTPError as error:
        if error.code in _NOT_FOUND_STATUSES and not _mentions(secrets, request):
            cache.store(key, request, error.code, b"", None, nothing_found=True)
        raise
    status, received = answer[0], answer[1]
    final_url = answer[2] if len(answer) > 2 else None
    nothing_found = _nothing_found(status, received, accept, url)
    if nothing_found is not None and not _mentions(secrets, request, received, final_url):
        cache.store(key, request, status, received, final_url, nothing_found=nothing_found)
    return answer


def _without_secrets(url: str) -> str:
    parts = urllib.parse.urlsplit(str(url))
    query = [
        (name, value) for name, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if name.lower() not in _SECRET_PARAMETERS
    ]
    host = parts.netloc.rsplit("@", 1)[-1].lower()
    return urllib.parse.urlunsplit(
        (parts.scheme, host, parts.path, urllib.parse.urlencode(query), ""))


def _secret_values(headers_extra: Mapping[str, str] | None, contact: str | None) -> set[str]:
    values = {value for name, value in os.environ.items() if _SECRET_ENV_NAME.search(name.upper())}
    values.update(
        str(value).rsplit(" ", 1)[-1] for name, value in (headers_extra or {}).items()
        if name.lower() not in {"user-agent", "accept", "content-type"}
    )
    values.add(contact or "")
    return {value.strip() for value in values if len(value.strip()) >= 6}


def _mentions(secrets: set[str], *texts: str | bytes | None) -> bool:
    for text in filter(None, texts):
        if isinstance(text, bytes):
            text = text.decode("utf-8", errors="ignore")
        if any(secret in text or urllib.parse.quote(secret, safe="") in text for secret in secrets):
            return True
    return False


def _nothing_found(status: Any, body: str | bytes, accept: str, url: str) -> bool | None:
    """Whether a storable answer found nothing; ``None`` when it must not be stored."""
    if type(status) is not int or not 200 <= status < 300 or not body:
        return None
    if len(body) > MAX_BODY_BYTES or (isinstance(body, bytes) and body.startswith(b"%PDF")):
        return None
    text = body if isinstance(body, str) else body.decode("utf-8", errors="ignore")
    head = text.lstrip("\ufeff \t\r\n")
    if head[:1] in {"{", "["}:
        try:
            data = json.loads(head)
        except ValueError:
            return None
        if _reports_error(data):
            return None
        return _json_found_nothing(data)
    if not head or ("json" in accept and "html" not in accept and "*" not in accept):
        return None
    if head.startswith("<"):
        if _XML_ERROR.search(text) or not head.rstrip().endswith(">"):
            return None
        if "<html" in head[:2000].lower():
            from core.fetch.extraction.fetch_html import is_challenge_html

            if is_challenge_html(text):
                return None
        elif not _XML_NOTHING.search(text):
            return False
        else:
            return True
    elif len(head) < _SHORTEST_PLAIN_TEXT:
        return None
    # A web page or plain text does not say in a readable way that a search
    # found nothing, so the answer to a query gets the shorter life.
    return bool(urllib.parse.urlsplit(str(url)).query)


def _reports_error(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    search = data.get("esearchresult")
    return (
        any(data.get(name) for name in _ERROR_FIELDS)
        or str(data.get("status") or "").lower() in {"error", "failed"}
        or (isinstance(search, dict) and bool(search.get("ERROR")))
    )


def _json_found_nothing(data: Any) -> bool:
    if isinstance(data, list):
        # A batch answer marks each unknown record with null.
        return not data or any(item is None for item in data)
    if not isinstance(data, dict) or not data:
        return True
    if data.get("responseCode") == 100:  # doi.org: handle not found
        return True
    envelopes = [data]
    for name in ("message", "meta", "esearchresult", "result", "results", "hits", "resultList"):
        inner = data.get(name)
        if isinstance(inner, dict):
            envelopes.append(inner)
            if isinstance(inner.get("hits"), dict):
                envelopes.append(inner["hits"])
    for envelope in envelopes:
        if any(name in envelope and str(envelope[name]) == "0" for name in _COUNT_FIELDS):
            return True
        if any(envelope.get(name) == [] for name in _ROW_FIELDS):
            return True
        if any(
            isinstance(row, dict) and "errmsg" in row
            for row in envelope.get("records") or () if isinstance(envelope.get("records"), list)
        ):
            return True
    return False
