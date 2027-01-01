# core/resolve/retraction_watch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
retraction_watch.py — deterministic retraction lookup via the Retraction Watch
Database, downloaded as a public CSV and cached on disk.

The Retraction Watch Database is the most comprehensive registry of retracted
publications. It is made available by The Center for Scientific Integrity and
published by Crossref, updated every working day, at:

  https://gitlab.com/crossref/retraction-watch-data

The former Crossref Labs endpoint (api.labs.crossref.org/data/retractionwatch)
is a discontinued experiment that serves out-of-date data, so it is not used.

The CSV is cached locally (one file, refreshed at most once a day) and loaded
into a set of normalised DOIs for O(1) lookup.  A download replaces the cache only after it
parses as a complete Retraction Watch export (atomic replace); a failed or
invalid refresh keeps the previous cache.  ``status()`` says whether usable
data is loaded: a cache older than ``MAX_STALE_DAYS`` still flags the papers it
lists but no longer counts as a completed check.

Besides the retracted set, the same pass collects two informational sets:
the DOIs of retraction notices that are not themselves retracted
(``is_retraction_notice``) and the DOIs whose retractions were lifted by a
reinstatement (``is_reinstated``). They never change a retraction verdict.

Usage:
    from core.resolve.retraction_watch import is_retracted, load

    retracted_set = load("user@example.com")
    if is_retracted("10.1000/abcd.1234", retracted_set):
        print("retracted")
"""
from __future__ import annotations

import csv
import http.client
import io
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

try:
    from core.fetch.storage import content_store as _content_store
    from core.fetch.transport.http_headers import configured_user_agent, open_request, request_headers
    from core.resolve.retraction_signals import normalise_doi as _normalise
except ImportError:  # direct execution
    import content_store as _content_store
    from http_headers import configured_user_agent, open_request, request_headers
    from retraction_signals import normalise_doi as _normalise

CACHE_DIR = Path(_content_store.storage_root()) / "external_cache"
CACHE_FILE = CACHE_DIR / "retraction_watch.csv"
CACHE_TTL_DAYS = 1
# A temporary file older than this was left by a process that was interrupted.
ABANDONED_TMP_SECONDS = 3600
# A cache kept after failed refreshes stops counting as a completed check.
MAX_STALE_DAYS = 30
# After a failed refresh the in-memory set is kept and retried this much later.
RETRY_AFTER_SECONDS = 3600
# A download listing fewer retracted papers than this share of the current
# cache is treated as truncated and discarded.
MIN_RETAINED_FRACTION = 0.5
# A downloaded export with fewer data rows than this is discarded whatever the
# previous cache held. The real export has about 74,800 rows and only grows, so
# this absolute floor rejects a near-empty or truncated file even when no
# previous cache exists to compare against.
MIN_EXPORT_ROWS = 40_000
RW_URL = "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
TIMEOUT = 15  # seconds

_UA = configured_user_agent()
_loaded_set: set[str] | None = None
_loaded_at: float = 0.0
_loaded_data_mtime: float | None = None
# Everything scanned from the export that produced ``_loaded_set``; valid only
# while its ``retracted`` is that very set object (see ``_current_export``).
_loaded_export: _Export | None = None
_load_lock = threading.Lock()


class _Export(NamedTuple):
    """What one pass over a complete export yields."""

    retracted: set[str]
    notices: frozenset[str]  # retraction-notice DOIs that are not retracted themselves
    reinstated: frozenset[str]  # DOIs whose retractions a reinstatement lifted
    rows: int  # non-blank data rows, whatever their RetractionNature


# ---- cache helpers --------------------------------------------------------

def _cache_stale() -> bool:
    """True if the cache file is missing or older than CACHE_TTL_DAYS."""
    if not CACHE_FILE.is_file():
        return True
    age = time.time() - CACHE_FILE.stat().st_mtime
    return age > CACHE_TTL_DAYS * 86400


def _download_csv(mailto: str) -> _Export | None:
    """Download the Retraction Watch CSV from Crossref's GitLab export to the cache file.

    GitLab has no polite pool, so *mailto* is not sent and does not key the
    in-memory set in ``load``. Returns the export parsed from the download when
    it replaced the cache, else None (the previous cache, if any, is kept).
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    url = RW_URL
    headers = request_headers(url=url, accept="text/csv", profile="api")
    headers["User-Agent"] = _UA
    req = urllib.request.Request(url, headers=headers)
    try:
        from core.resolve import transport_telemetry

        started = time.monotonic()
        with transport_telemetry.physical_request(method="GET", url=url):
            try:
                with open_request(req, timeout=TIMEOUT) as r:
                    body = r.read()
                    transport_telemetry.record_attempt(
                        method="GET",
                        url=url,
                        attempt_number=1,
                        started=started,
                        status=r.status,
                    )
            except Exception as error:
                transport_telemetry.record_attempt(
                    method="GET",
                    url=url,
                    attempt_number=1,
                    started=started,
                    status=getattr(error, "code", None),
                    error=error,
                )
                raise
        return _replace_cache_if_valid(body)
    except (http.client.IncompleteRead, urllib.error.URLError, OSError, ValueError):
        # Network failure: if a stale cache exists, keep using it.
        # If no cache at all, the set stays empty (no false positives).
        return None


def _replace_cache_if_valid(body: bytes) -> _Export | None:
    """Atomically replace the cache with *body* if it is a complete export.

    Rejected: HTML or other non-CSV pages, a header without the required
    columns, a truncated final row, no retraction row, fewer than
    ``MIN_EXPORT_ROWS`` data rows, or far fewer retracted papers than the set
    already loaded (or, when none is loaded, than the cache it would replace).
    Bytes are decoded as the cache is read back, so a stray invalid byte
    cannot block every refresh. Returns the export parsed from *body* when it
    replaced the cache, else None.
    """
    downloaded = _validated_export(io.StringIO(body.decode("utf-8", errors="replace")))
    if downloaded is None or downloaded.rows < MIN_EXPORT_ROWS:
        return None
    if _loaded_set is not None:
        previous = _loaded_set
    else:
        cached = _read_cached_export(CACHE_FILE)
        previous = cached.retracted if cached is not None else None
    if previous and len(downloaded.retracted) < len(previous) * MIN_RETAINED_FRACTION:
        return None
    _remove_abandoned_downloads()
    tmp = CACHE_FILE.with_name(f"{CACHE_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(body)
        os.replace(tmp, CACHE_FILE)
    finally:
        if tmp.exists():
            tmp.unlink()
    return downloaded


def _remove_abandoned_downloads() -> None:
    """Delete the temporary files of interrupted refreshes, so that only one export is kept."""
    for left in CACHE_FILE.parent.glob(f"{CACHE_FILE.name}.*.tmp"):
        try:
            if time.time() - left.stat().st_mtime > ABANDONED_TMP_SECONDS:
                left.unlink()
        except OSError:
            continue  # gone meanwhile, or in use: the next refresh tries again


def _read_cached_export(path: Path) -> _Export | None:
    """The cached export when it is complete and has at least ``MIN_EXPORT_ROWS`` rows.

    The same floor as a download: a near-empty cache (e.g. written by an older
    build) is not usable, so it reads like a missing one. The file is kept.
    """
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as handle:
            export = _validated_export(handle)
    except OSError:
        return None
    return export if export is not None and export.rows >= MIN_EXPORT_ROWS else None


def _validated_export(lines: Iterable[str]) -> _Export | None:
    """Stream-parse a complete export in one pass; None when it is not one (fail closed).

    *lines* is any iterable of text lines (an open file or ``io.StringIO``).
    """
    try:
        export = _scan_export(csv.reader(lines))
    except csv.Error:
        return None
    return export if export is not None and export.retracted else None


def _validated_set(lines: Iterable[str]) -> set[str] | None:
    """The retracted set of a complete export; None when it is not one."""
    export = _validated_export(lines)
    return export.retracted if export is not None else None


ORIGINAL_DOI_COLUMN = "originalpaperdoi"
NATURE_COLUMN = "retractionnature"
DATE_COLUMN = "retractiondate"
NOTICE_DOI_COLUMN = "retractiondoi"
_RETRACTION = "retraction"
_REINSTATEMENT = "reinstatement"
# Natures whose RetractionDOI is a retraction-type notice for another work (the
# notice types of retraction_signals); a correction's own DOI is a work in its
# own right, so a retracted correction keeps its title marker.
_NOTICE_NATURES = frozenset({_RETRACTION, "expression of concern", _REINSTATEMENT})


def _notice_date(raw: str) -> tuple[int, int, int] | None:
    """Parse the CSV's ``M/D/YYYY H:MM`` notice date; None when unreadable."""
    head = (raw or "").strip().split(" ", 1)[0]
    parts = head.split("/")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return None
    month, day, year = (int(part) for part in parts)
    return (year, month, day)


def _scan_export(reader) -> _Export | None:
    """One pass over *reader*: validate the export and collect its DOI sets.

    The join key is the ``OriginalPaperDOI`` column, never ``RetractionDOI``
    (the notice's own DOI). Only rows whose ``RetractionNature`` is
    ``Retraction`` mark a paper: corrections, expressions of concern and
    reinstatement notices do not. A retraction is lifted only by a
    ``Reinstatement`` row dated strictly after every retraction row of the
    same paper; unreadable dates keep the retraction (fail closed).
    Cells that do not normalise to a ``10.`` DOI (e.g. ``unavailable``) are
    skipped.

    Two informational sets come from the same pass. ``notices`` holds the
    ``RetractionDOI`` of every Retraction, Expression of concern and
    Reinstatement row (never a Correction's), except a notice equal to its own
    row's original DOI and any DOI that is itself retracted.
    ``reinstated`` holds the papers with a dated ``Reinstatement`` row that
    are not retracted (the reinstatement lifted their retractions, or there
    was no retraction row); an undated reinstatement never counts.

    None when the header lacks the required columns, there is no row after
    the header, or the last non-blank row is shorter or longer than the
    header (truncated export).
    """
    header = next(reader, None)
    if not header:
        return None
    columns = {col.strip().lower(): i for i, col in enumerate(header)}
    doi_col = columns.get(ORIGINAL_DOI_COLUMN)
    nature_col = columns.get(NATURE_COLUMN)
    date_col = columns.get(DATE_COLUMN)
    notice_col = columns.get(NOTICE_DOI_COLUMN)
    if doi_col is None or nature_col is None:
        return None

    last_row: list[str] | None = None
    rows = 0
    latest_retraction: dict[str, tuple[int, int, int] | None] = {}
    latest_reinstatement: dict[str, tuple[int, int, int]] = {}
    notices: set[str] = set()
    for row in reader:
        if not any(cell.strip() for cell in row):
            continue
        last_row = row
        rows += 1
        if max(doi_col, nature_col) >= len(row):
            continue
        doi = _normalise(row[doi_col] or "")
        nature = (row[nature_col] or "").strip().lower()
        if notice_col is not None and notice_col < len(row) and nature in _NOTICE_NATURES:
            notice = _normalise(row[notice_col] or "")
            if notice.startswith("10.") and notice != doi:
                notices.add(notice)
        if not doi.startswith("10."):
            continue
        date = _notice_date(row[date_col]) if date_col is not None and date_col < len(row) else None
        if nature == _RETRACTION:
            previous = latest_retraction.get(doi, (0, 0, 0))
            # An undated retraction can never be shown to precede a reinstatement.
            latest_retraction[doi] = None if date is None or previous is None else max(previous, date)
        elif nature == _REINSTATEMENT and date is not None:
            latest_reinstatement[doi] = max(latest_reinstatement.get(doi, date), date)
    if last_row is None or len(last_row) != len(header):
        return None
    retracted = {
        doi for doi, retracted_on in latest_retraction.items()
        if retracted_on is None
        or doi not in latest_reinstatement
        or latest_reinstatement[doi] <= retracted_on
    }
    return _Export(
        retracted,
        frozenset(notices - retracted),
        frozenset(set(latest_reinstatement) - retracted),
        rows,
    )


def _load_csv(data: str) -> set[str]:
    """The set of retracted original DOIs in *data*; empty when it is not a complete export."""
    return _validated_set(io.StringIO(data)) or set()


# ---- public API -----------------------------------------------------------

def load(mailto: str = "user@example.com") -> set[str]:
    """Return the cached set of retracted DOIs.

    The CSV is downloaded at most once per ``CACHE_TTL_DAYS`` days.  *mailto*
    is not used for the lookup and does not key the in-memory set.  The
    result is kept in memory so repeated calls within the same session are
    free (and return the *same* set object) until it is ``CACHE_TTL_DAYS``
    old; a long-lived process then refreshes it.

    If the download fails and no valid cache exists, an empty set is returned
    so the caller never blocks on a transient network error; ``status()``
    then reports the registry as unavailable.
    """
    global _loaded_set, _loaded_at, _loaded_data_mtime, _loaded_export

    # Keep the established hot path lock-free. The guarded check below is the
    # one that closes the cold/stale check-to-download race.
    if _loaded_set is not None and not _memory_expired():
        return _loaded_set

    # Resolve workers can arrive concurrently before the in-memory result is
    # published. Hold one process-local flight across cache recheck, download,
    # parse, and publication so they observe one complete set object.
    with _load_lock:
        if _loaded_set is not None and not _memory_expired():
            return _loaded_set

        cached = None
        refresh_failed = False
        if not _cache_stale():
            cached = _read_cached_export(CACHE_FILE)
        if cached is None:
            # Stale, missing or unreadable cache: refresh, then read what is
            # on disk (the new export, or the previous one if it was kept).
            cached = _download_csv(mailto)
            if cached is None and CACHE_FILE.is_file():
                cached = _read_cached_export(CACHE_FILE)
            # The file on disk is still the old export: the refresh failed.
            try:
                refresh_failed = time.time() - CACHE_FILE.stat().st_mtime > CACHE_TTL_DAYS * 86400
            except OSError:
                refresh_failed = True
        now = time.time()
        if cached is not None:
            # Published together under the lock; readers match the export to
            # the set by identity, so they never pair one with the other's.
            _loaded_export = cached
            _loaded_set = cached.retracted
            try:
                _loaded_data_mtime = CACHE_FILE.stat().st_mtime
            except OSError:
                _loaded_data_mtime = None
            # A kept stale export is retried soon, not after a full TTL.
            _loaded_at = now - CACHE_TTL_DAYS * 86400 + RETRY_AFTER_SECONDS if refresh_failed else now
        elif _loaded_set is not None:
            # Failed refresh: keep the data already loaded, retry later.
            _loaded_at = now - CACHE_TTL_DAYS * 86400 + RETRY_AFTER_SECONDS
        else:
            _loaded_export = None
            _loaded_set = set()
            _loaded_data_mtime = None
            _loaded_at = now - CACHE_TTL_DAYS * 86400 + RETRY_AFTER_SECONDS
        return _loaded_set


def _memory_expired() -> bool:
    return time.time() - _loaded_at > CACHE_TTL_DAYS * 86400


def status() -> dict:
    """Whether Retraction Watch data usable as a completed check is loaded.

    ``available`` is True only for a validated export at most
    ``MAX_STALE_DAYS`` old; ``cache_date`` is the export's UTC date.
    """
    data_mtime = _loaded_data_mtime if _loaded_set is not None else None
    if data_mtime is None:
        return {"available": False, "cache_date": None}
    age = time.time() - data_mtime
    return {
        "available": age <= MAX_STALE_DAYS * 86400,
        "cache_date": time.strftime("%Y-%m-%d", time.gmtime(data_mtime)),
    }


def _current_set() -> set[str]:
    """The retracted set, refreshed through ``load()`` once the memory copy expired."""
    current = _loaded_set
    if current is not None and not _memory_expired():
        return current
    # Lazy load (or TTL refresh): attempt with the env var, fall back to the kept set.
    return load(os.environ.get("CITATION_VERIFIER_MAILTO", ""))


def _current_export() -> _Export | None:
    """The scanned export matching the current set; None when the pairing is not certain."""
    current = _current_set()
    export = _loaded_export
    return export if export is not None and export.retracted is current else None


def is_retracted(doi: str, retracted_set: set[str] | None = None) -> bool:
    """Return True if *doi* is in the Retraction Watch database.

    If *retracted_set* is None, the cached set is loaded on demand (requires
    a prior call to ``load()`` or a ``CITATION_VERIFIER_MAILTO`` env var) and
    refreshed through ``load()`` once the in-memory copy is older than the TTL.

    The DOI is normalised before lookup (lowercased, URL prefix stripped), so
    the caller does not need to pre-process.
    """
    if retracted_set is not None:
        return _normalise(doi) in retracted_set
    return _normalise(doi) in _current_set()


def is_retraction_notice(doi: str) -> bool:
    """True if *doi* is a retraction notice's own DOI (positive-only).

    A DOI that is itself retracted is never "just a notice". False when no
    export is loaded or Retraction Watch is unavailable.
    """
    export = _current_export()
    return export is not None and _normalise(doi) in export.notices


def is_reinstated(doi: str) -> bool:
    """True if Retraction Watch lists *doi* as reinstated (positive-only).

    Informational only: a reinstated paper that a registry still marks
    retracted stays retracted. False when no export is loaded.
    """
    export = _current_export()
    return export is not None and _normalise(doi) in export.reinstated
