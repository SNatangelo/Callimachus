#!/usr/bin/env python3
# core/fetch/storage/content_store_reuse.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reusable parsed-text lookup and store debug snapshot."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
from datetime import datetime
from core.infra.db.tasks.answer_withdrawal_store import withdrawn_text_sha256s
from core.shared.filesystem_paths import io_path
from core.shared.url_text import is_readable_url
from typing import Any
from urllib.parse import urlparse
from .content_store_paths import (
    TIERS,
    _managed_text_path,
    _now,
    db_path,
)
from .content_store_identity import (
    _canon_doi,
    _canon_url,
    identity_aliases_for_ref,
)
from importlib import import_module


def _store():
    """Return the public content_store module so patched names resolve at call time."""
    return import_module("core.fetch.storage.content_store")


def _tier_case(column: str = "pt.tier") -> str:
    return (
        f"CASE {column} "
        "WHEN 'fulltext' THEN 3 "
        "WHEN 'abstract' THEN 2 "
        "WHEN 'web' THEN 1 "
        "ELSE 0 END"
    )


def _mark_missing(conn: sqlite3.Connection, parsed_text_id: str) -> None:
    with conn:
        conn.execute(
            """
            UPDATE parsed_texts
            SET active = 0, missing = 1, updated_at = ?, last_verified_at = ?
            WHERE parsed_text_id = ?
            """,
            (_now(), _now(), parsed_text_id),
        )


def _mark_stale_preparation(conn: sqlite3.Connection, parsed_text_id: str) -> None:
    """Stop reusing full text not produced by the current preparation contract."""
    with conn:
        conn.execute(
            """
            UPDATE parsed_texts
            SET active = 0, updated_at = ?, last_verified_at = ?
            WHERE parsed_text_id = ?
            """,
            (_now(), _now(), parsed_text_id),
        )


def _stored_flags(conn: sqlite3.Connection, table: str, parsed_text_id: str) -> list[str]:
    return [
        row[0] for row in conn.execute(
            f"SELECT flag FROM {table} WHERE parsed_text_id = ? ORDER BY flag",
            (parsed_text_id,),
        )
    ]


def _current_preparation_version() -> str | None:
    try:
        from core.parse.source_text import PREPARATION_VERSION
        version = str(PREPARATION_VERSION or "").strip()
        return version or None
    except (ImportError, ModuleNotFoundError):  # pragma: no cover - direct execution
        return None


def _cached_fulltext_quality_status(text: str) -> str:
    """Recheck the exact cached verifier text before cross-run reuse."""
    try:
        from core.fetch.extraction.pdf import _quality
    except ImportError:
        return "unavailable"
    return "ok" if _quality(text) else "bad_quality"


def _source_ref_matches_strong_identifier(
    ref: dict,
    source_ref: str | None,
    mapping: str | None = None,
    identity_status: str | None = None,
) -> bool:
    source = str(source_ref or "").lower()
    doi = _canon_doi(ref.get("doi"))
    if doi and doi.startswith("10.48550/arxiv."):
        arxiv_id = doi.split("arxiv.", 1)[1]
        if arxiv_id and arxiv_id in source:
            return True
    cited_url = _canon_url(ref.get("url")) if is_readable_url(ref.get("url")) else None
    source_url = _canon_url(source_ref)
    if cited_url and source_url:
        cited_host = (urlparse(cited_url).hostname or "").lower()
        if cited_host not in {"doi.org", "dx.doi.org"}:
            cited_route = cited_url.split("://", 1)[-1]
            source_route = source_url.split("://", 1)[-1]
            cited_url_status = bool(
                mapping == "cited_url"
                and identity_status == "cited_url_reachable"
            )
            # Only the same canonical route is the cited route; a stored URL
            # that merely ends in the same path segment is another page.
            if cited_url_status and cited_route == source_route:
                return True
    return False


def _reusable_fulltext_identity_ok(
    ref: dict,
    text: str,
    source_ref: str | None = None,
    mapping: str | None = None,
    identity_status: str | None = None,
    match_signal: str | None = None,
    match_score: float | None = None,
) -> bool:
    if _source_ref_matches_strong_identifier(
        ref, source_ref, mapping, identity_status
    ):
        return True
    try:
        from core.resolve import sources as _sources
    except ImportError:
        import sources as _sources
    try:
        from core.resolve.providers import openai_reports
        if openai_reports.known_document_identity(ref, source_ref, text):
            return True
    except ImportError:
        pass
    probe = _sources.document_identity_probe(ref, text, None)
    if probe.get("ok") and probe.get("author_ok") is not False:
        return True
    try:
        score = float(match_score)
    except (TypeError, ValueError):
        score = 0.0
    return bool(
        identity_status == "externally_corroborated_text"
        and mapping == "web"
        and match_signal == "title"
        and score >= 0.95
        and probe.get("decision") != "rejected"
        and float(probe.get("title_overlap") or 0.0) >= 0.9
        and probe.get("author_ok") is True
    )


def _alias_titles(alias_keys) -> set[str]:
    """The work titles named by title/author/year and chapter-identity aliases."""
    titles = set()
    for key in alias_keys:
        scheme, _, value = key.partition(":")
        parts = value.split("|")
        if scheme == "title_author_year" and parts[0]:
            titles.add(parts[0])
        elif scheme == "chapter_identity" and len(parts) > 1 and parts[1]:
            titles.add(parts[1])
    return titles


def _same_title_read_twice(title: str, other: str, raw_entry_key: str) -> bool:
    """True when one title holds the other and the entry prints both."""
    entry = f" {raw_entry_key.partition(':')[2]} "
    return (
        (f" {title} " in f" {other} " or f" {other} " in f" {title} ")
        and f" {title} " in entry and f" {other} " in entry
    )


def _work_is_only_this_reference(conn: sqlite3.Connection, work_id, ref: dict) -> bool:
    """True when the work names ``ref`` and no other titled work.

    Every alias of ``ref`` must already name the work.  Aliases accumulate on
    a work, though: a second chapter sharing the book's ISBN adds its own
    citation (title, raw entry) to the same work, and an alias key belongs to
    one work only, so either may be the trace left.  A title the reference
    does not carry, or a raw entry that does not contain its title, means the
    work also stands for another chapter: an attestation given for one is not
    carried to the other, and the row goes through the text identity check.

    When the work has the reference's DOI, PMID, arXiv id or PMCID, only the
    aliases that name the citation itself (title, chapter, raw entry) must be
    there: the Library records verified identifiers alone, so not the printed
    link (``https://doi.org/...``) nor an identifier nothing confirmed.  A
    reference without any of them keeps the full requirement.  When, besides,
    the work was only ever cited by this same raw entry, a second title that
    holds the reference's, or is held by it, is another version's reading of
    the entry ("... Publication JAMA") and not another work.
    """
    by_scheme = identity_aliases_for_ref(ref)
    aliases = {alias_key for _scheme, alias_key in by_scheme}
    if not aliases:
        return False
    rows = conn.execute(
        "SELECT alias_key FROM work_aliases WHERE work_id = ?", (work_id,)
    ).fetchall()
    work_aliases = {row[0] for row in rows}
    work_titles = _alias_titles(work_aliases)
    titles = _alias_titles(aliases) or work_titles
    required = aliases
    citation = {key for scheme, key in by_scheme if scheme in _CITATION_ALIAS_SCHEMES}
    if citation and any(
        scheme in _STRONG_ALIAS_SCHEMES and key in work_aliases for scheme, key in by_scheme
    ):
        required = citation
        entry = next((key for scheme, key in by_scheme if scheme == "raw_entry"), None)
        traces = {
            key for key in work_aliases if key.startswith(("raw_entry:", "chapter_identity:"))
        }
        if len(titles) == 1 and traces == {entry}:
            required = {entry}
            (title,) = titles
            work_titles = {
                other for other in work_titles if not _same_title_read_twice(title, other, entry)
            }
    if not required <= work_aliases:
        return False
    if len(titles) > 1 or not work_titles <= titles:
        return False
    raw_entries = [
        key.partition(":")[2] for key in work_aliases if key.startswith("raw_entry:")
    ]
    if not titles:
        return len(raw_entries) <= 1
    (title,) = titles
    return all(f" {title} " in f" {raw} " for raw in raw_entries)


_STRONG_ALIAS_SCHEMES = frozenset({"doi", "pmid", "arxiv_id", "pmcid"})
# Aliases taken from the words of the citation, not from an identifier or link.
_CITATION_ALIAS_SCHEMES = frozenset({"title_author_year", "chapter_identity", "raw_entry"})
# Identifiers that make a citation more than a web page (D9).  ISSN names a
# journal, not a work, so it does not count.
_SCHOLARLY_ID_SCHEMES = _STRONG_ALIAS_SCHEMES | {"isbn", "acl_id", "openalex_id", "s2_id"}


def _work_is_web_only(conn: sqlite3.Connection, work_id) -> bool:
    """True when the stored work is known by a URL alias and no scholarly work identifier."""
    marks = ",".join("?" for _ in _SCHOLARLY_ID_SCHEMES)
    schemes = {
        row[0] for row in conn.execute(
            f"SELECT DISTINCT alias_scheme FROM work_aliases WHERE work_id = ? "
            f"AND alias_scheme IN ('url', {marks})",
            (work_id, *sorted(_SCHOLARLY_ID_SCHEMES)),
        )
    }
    return "url" in schemes and not (schemes & _SCHOLARLY_ID_SCHEMES)


def require_aware_timestamp(value: object, name: str) -> str:
    """Return ``value`` when it is a timezone-aware ISO-8601 timestamp, else raise ValueError.

    The report prints the UTC date of a reused text's last verification, so a
    naive, empty or unparseable instant is refused rather than invented.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be an ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError(f"{name} is not an ISO-8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{name} must carry a timezone offset: {value!r}")
    return value.strip()


def supplied_by_operator(row: sqlite3.Row) -> bool:
    """True for a text the operator supplied: an upload, or the OCR of a scan the operator provided.

    OCR of a scan the tool fetched itself is tool-fetched; so is OCR whose queue
    entry recorded no origin (``ocr_queue:unknown:``): neither is guessed to be the operator's.
    """
    return row["supplied_by"] == "user" or (
        row["supplied_by"] == "ocr"
        and str(row["supplied_via"] or "").startswith("ocr_queue:operator:")
    )


def _work_carries_foreign_identifier(conn: sqlite3.Connection, work_id, ref: dict) -> bool:
    """True when the stored work names, in a scheme the citation also names, only others.

    A preprint and its journal article, or two versions of a Cochrane review,
    share title, first author and year; their DOIs tell them apart.  A
    citation's DOI that the stored work does not carry, where that work
    carries a DOI of its own, names another work.
    """
    wanted: dict[str, set[str]] = {}
    for scheme, alias_key in identity_aliases_for_ref(ref):
        if scheme in _STRONG_ALIAS_SCHEMES:
            wanted.setdefault(scheme, set()).add(alias_key)
    if not wanted:
        return False
    held: dict[str, set[str]] = {}
    for row in conn.execute(
        "SELECT alias_scheme, alias_key FROM work_aliases WHERE work_id = ?", (work_id,)
    ).fetchall():
        held.setdefault(row[0], set()).add(row[1])
    return any(held.get(scheme) and not (held[scheme] & keys) for scheme, keys in wanted.items())


def _reusable_fulltext_material_ok(
    source_ref: str | None,
    path: str | None = None,
    ref: dict | None = None,
) -> bool:
    """Reject deterministic record-only and ancillary source routes."""
    try:
        from core.fetch.extraction import fetch_html
        from core.fetch.extraction.ancillary_documents import is_ancillary_document_url
    except ImportError:  # pragma: no cover - direct execution
        from extraction import fetch_html
        from extraction.ancillary_documents import is_ancillary_document_url
    source = str(source_ref or "")
    route_ok = bool(
        source
        and not is_ancillary_document_url(source)
        and fetch_html.metadata_record_kind(source) is None
    )
    if not route_ok or not path:
        return route_ok
    return True


def _reusable_fulltext_relation_probe(text: str, ref: dict) -> dict:
    try:
        from core.fetch.extraction.document_relation import document_relation_probe
    except ImportError:  # pragma: no cover - direct execution
        from extraction.document_relation import document_relation_probe
    return document_relation_probe(ref, text)


def _resolve_has_hard_identity_conflict(resolve_result: dict | None) -> bool:
    if not isinstance(resolve_result, dict):
        return False
    evidence = resolve_result.get("evidence_profile") or {}
    profiles = [
        resolve_result.get("metadata_match"),
        evidence.get("metadata_match"),
        (evidence.get("best_candidate") or {}).get("metadata_match"),
    ]
    if resolve_result.get("identity_conflict") or resolve_result.get("metadata_conflict"):
        return True
    for profile in profiles:
        if not isinstance(profile, dict):
            continue
        hard_conflicts = set(profile.get("hard_conflicts") or [])
        if (
            profile.get("metadata_conflict")
            or profile.get("author_conflict")
            or profile.get("venue_conflict")
            or hard_conflicts.intersection({"author", "venue"})
            or len(hard_conflicts.intersection({"author", "year", "venue"})) >= 2
        ):
            return True
    return False


def _verified_catalog_text(data: bytes, expected_digest: str, char_count: int) -> str | None:
    if hashlib.sha256(data).hexdigest() != expected_digest:
        # Older Windows writers expanded every LF, including LF in CRLF pairs.
        if b"\r\n" not in data:
            return None
        data = data.replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != expected_digest:
            return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if len(text) == char_count else None


def find_reusable_parsed_text(
    run_dir: str,
    ref: dict,
    *,
    tiers: tuple[str, ...] | list[str] | None = None,
    resolve_result: dict | None = None,
    environ: dict[str, str] | None = None,
    for_materialization: bool = False,
) -> dict | None:
    """Find an eligible catalogue entry.

    Materialization returns the verified text and leaves catalogue rows unchanged.
    Other callers retain the lookup's existing stale-row maintenance behavior.
    """
    aliases = identity_aliases_for_ref(ref)
    # A page known only by its URL changes without notice: what an earlier run
    # fetched is not the page now cited, so it is fetched again. An operator's
    # file for the reference stays reusable (D9).
    web_only = any(scheme == "url" for scheme, _key in aliases) and not any(
        scheme in _SCHOLARLY_ID_SCHEMES for scheme, _key in aliases
    )
    if str(ref.get("source_kind") or "").casefold() == "chapter_like":
        # An ISBN identifies the containing book/edition, not a chapter within it.
        # Title/raw-entry aliases can also collapse onto a whole-book catalogue row
        # when the parser retained the container title.  Reuse therefore requires a
        # chapter-specific DOI/PMID/URL; weak and container aliases remain ineligible.
        aliases = [alias for alias in aliases if alias[0] in {"doi", "pmid", "url"}]
    if not aliases:
        return None
    conn = _store()._connect(run_dir, environ)
    try:
        placeholders = ",".join("?" for _ in aliases)
        params = [alias_key for _scheme, alias_key in aliases]
        where = ""
        if tiers:
            allowed = [t for t in tiers if t in TIERS]
            if not allowed:
                return None
            where = "AND pt.tier IN (" + ",".join("?" for _ in allowed) + ")"
            params.extend(allowed)
        rows = conn.execute(
            f"""
            SELECT pt.*, w.canonical_identity_key
            FROM work_aliases wa
            JOIN parsed_texts pt ON pt.work_id = wa.work_id
            JOIN works w ON w.work_id = pt.work_id
            WHERE wa.alias_key IN ({placeholders})
              AND pt.active = 1
              AND pt.missing = 0
              {where}
            ORDER BY {_tier_case('pt.tier')} DESC,
                     CASE COALESCE(pt.content_version, 'published')
                       WHEN 'published' THEN 1 ELSE 0 END DESC,
                     CASE pt.supplied_by WHEN 'user' THEN 1 ELSE 0 END DESC,
                     pt.updated_at DESC,
                     pt.parsed_text_id DESC
            """,
            params,
        ).fetchall()
        root = _store().storage_root(run_dir, environ)
        web_only_work: dict[str, bool] = {}
        # The Library keeps its copy of a source the user took back in this run.
        # Every path from the Library into a run comes through here, so none can
        # undo that; another text of the same work stays available.
        withdrawn = withdrawn_text_sha256s(run_dir, ref.get("id")) if rows else set()
        for row in rows:
            if row["sha256"] in withdrawn:
                continue
            try:
                require_aware_timestamp(row["last_verified_at"], "last_verified_at")
            except ValueError as exc:
                # Materialization records this date as the text's Library check
                # date; a row without a valid one is not reused, never repaired.
                logging.getLogger(__name__).warning(
                    "Stored text %s not reused: %s", row["parsed_text_id"], exc,
                )
                continue
            if not supplied_by_operator(row):
                if web_only:
                    logging.getLogger(__name__).debug(
                        "Stored text %s not reused: the citation is identified by "
                        "its web URL alone; fetching again", row["parsed_text_id"],
                    )
                    continue
                # The stored work decides too: a citation of the same page that
                # omits its URL does not make a tool-fetched page reusable.
                if row["work_id"] not in web_only_work:
                    web_only_work[row["work_id"]] = _work_is_web_only(conn, row["work_id"])
                if web_only_work[row["work_id"]]:
                    logging.getLogger(__name__).debug(
                        "Stored text %s not reused: its work is known by a web URL "
                        "and no scholarly work identifier; fetching again",
                        row["parsed_text_id"],
                    )
                    continue
            if _work_carries_foreign_identifier(conn, row["work_id"], ref):
                # Matched on a weak alias only; the row stays valid for its own work.
                continue
            expected_digest = row["sha256"]
            # The supported schema has the digest column. Missing or malformed
            # per-row values are corrupt records, never an unverified legacy hit.
            if not isinstance(expected_digest, str) or not re.fullmatch(
                r"[0-9a-f]{64}", expected_digest
            ):
                if not for_materialization:
                    _mark_stale_preparation(conn, row["parsed_text_id"])
                continue
            abs_path = _managed_text_path(root, row["stored_relpath"])
            if abs_path is None:
                continue
            if not os.path.isfile(io_path(abs_path)):
                if not for_materialization:
                    _mark_missing(conn, row["parsed_text_id"])
                continue
            try:
                with open(io_path(abs_path), "rb") as handle:
                    data = handle.read()
            except OSError:
                if not for_materialization:
                    _mark_missing(conn, row["parsed_text_id"])
                continue
            text = _verified_catalog_text(data, expected_digest, row["char_count"])
            if text is None:
                if not for_materialization:
                    _mark_stale_preparation(conn, row["parsed_text_id"])
                continue
            if row["tier"] == "fulltext":
                # Keep the former universal-newline view for eligibility
                # probes without changing the digest-bound run copy.
                probe_text = text.replace("\r\n", "\n").replace("\r", "\n")
                relation = _reusable_fulltext_relation_probe(probe_text, ref)
                if relation["decision"] == "incompatible":
                    if not for_materialization:
                        _mark_stale_preparation(conn, row["parsed_text_id"])
                    continue
            if (
                row["tier"] == "fulltext"
                and row["supplied_by"] != "user"
                and not _reusable_fulltext_material_ok(row["source_ref"], abs_path, ref)
            ):
                if not for_materialization:
                    _mark_stale_preparation(conn, row["parsed_text_id"])
                continue
            # A user-supplied row passes this gate too: the operator attested the
            # file for the reference it was supplied for, and an alias shared with
            # another reference (a book's ISBN or DOI shared by its chapters) does
            # not carry that attestation over.  Without the text check, the row
            # is reused only while the stored work names this citation and no
            # other: the attested reference itself.
            if (
                row["tier"] == "fulltext"
                and not _store()._reusable_fulltext_identity_ok(
                    ref,
                    probe_text,
                    row["source_ref"],
                    row["mapping"],
                    row["identity_status"],
                    row["match_signal"],
                    row["match_score"],
                )
                and not (
                    row["supplied_by"] == "user"
                    and _work_is_only_this_reference(conn, row["work_id"], ref)
                )
            ):
                # A conflict may be specific to this citation. A citation-only
                # probe can establish identity, but otherwise leave the row alone.
                # The operator's file stays valid for the reference it was given for.
                if (
                    not for_materialization
                    and row["supplied_by"] != "user"
                    and not _resolve_has_hard_identity_conflict(resolve_result)
                ):
                    _mark_missing(conn, row["parsed_text_id"])
                continue
            if (
                row["tier"] == "fulltext"
                and row["supplied_by"] != "user"
            ):
                quality_status = _store()._cached_fulltext_quality_status(probe_text)
                if quality_status == "bad_quality":
                    if not for_materialization:
                        _mark_stale_preparation(conn, row["parsed_text_id"])
                    continue
                if quality_status == "unavailable":
                    continue
            if row["tier"] == "fulltext" and row["supplied_by"] != "user":
                current_preparation_version = _store()._current_preparation_version()
                if current_preparation_version is None:
                    continue
                if row["preparation_version"] != current_preparation_version:
                    # Only text produced by the current deterministic preparation
                    # contract is reusable across runs. Invalidate incomplete or
                    # differently versioned rows and let fetch rebuild from source.
                    if not for_materialization:
                        _mark_stale_preparation(conn, row["parsed_text_id"])
                    continue
            reusable = {
                "parsed_text_id": row["parsed_text_id"],
                "work_id": row["work_id"],
                "tier": row["tier"],
                "origin": row["origin"],
                "supplied_by": row["supplied_by"],
                "supplied_via": row["supplied_via"],
                "file_format": row["file_format"],
                "source_ref": row["source_ref"],
                "stored_relpath": row["stored_relpath"],
                "stored_path": abs_path,
                "sha256": row["sha256"],
                "char_count": row["char_count"],
                "content_version": row["content_version"],
                "provenance_relation": row["provenance_relation"],
                "extraction_method": row["extraction_method"],
                "extraction_flags": _stored_flags(
                    conn, "parsed_text_extraction_flags", row["parsed_text_id"]
                ),
                "preparation_version": row["preparation_version"],
                "preparation_flags": _stored_flags(
                    conn, "parsed_text_preparation_flags", row["parsed_text_id"]
                ),
                "preparation_before_chars": row["preparation_before_chars"],
                "preparation_after_chars": row["preparation_after_chars"],
                "mapping": row["mapping"],
                "match_signal": row["match_signal"],
                "match_score": row["match_score"],
                "identity_status": row["identity_status"],
                "identity_note": row["identity_note"],
                "identity_key": row["canonical_identity_key"],
                # When the Library last stored/verified this text: the date the
                # report shows for a text reused in a later run.
                "last_verified_at": row["last_verified_at"],
                # When the user supplied the text: created_at is kept while the
                # same supplier stores the same content (see record_parsed_text).
                "user_supplied_at": (
                    row["created_at"] if row["supplied_by"] == "user" else None
                ),
            }
            if row["tier"] == "fulltext":
                reusable["document_relation"] = relation
            if for_materialization:
                reusable["text"] = text
            return reusable
        return None
    finally:
        conn.close()


def debug_snapshot(run_dir: str) -> dict[str, Any]:
    conn = _store()._connect(run_dir)
    try:
        tables = {}
        for name in (
            "works", "work_aliases", "work_resolution_cache", "library_items", "parsed_texts",
            "parsed_text_extraction_flags", "parsed_text_preparation_flags",
        ):
            rows = conn.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()
            tables[name] = [dict(row) for row in rows]
        title_aliases = conn.execute(
            "SELECT * FROM work_resolution_title_aliases ORDER BY work_id,ordinal"
        ).fetchall()
        if title_aliases:
            tables["work_resolution_title_aliases"] = [dict(row) for row in title_aliases]
        return {
            "storage_root": _store().storage_root(run_dir),
            "db_path": db_path(run_dir),
            "tables": tables,
        }
    finally:
        conn.close()
