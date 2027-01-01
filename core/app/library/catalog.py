"""Typed persistent bibliographic catalogue and content lifecycle APIs."""
from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Mapping
from typing import Any

from core.app.library import catalog_resolution
# Public API: these names stay reachable as ``catalog.<name>``.
from core.app.library.catalog_files import (  # noqa: F401
    _readonly_connection,
    delete_originals,
    delete_works,
    inventory,
)
from core.app.library.catalog_metadata import (
    COORDINATE_IDENTITY_PROOF_FIELD,
    _IDENTIFIER_FIELDS,
    _PROVENANCE_RANK,
    _clean_text,
    _identity_ref,
    _metadata_rank,
    _normalize_metadata,
    _provenance_row,
    _read_metadata,
    _read_provenance,
    _surname,
    _title_compatible,
    _write_metadata,
    _write_provenance,
    validate_source_metadata_identity,  # noqa: F401
)
from core.app.library.catalog_resolution import (
    RESOLUTION_CACHE_VERSION_KEY,  # noqa: F401
    _normalize_resolution,
    _read_resolution,
    _write_resolution,
)
from core.fetch.storage import content_store
from core.fetch.storage.coordinate_identity_cache import (
    StaleCachedCoordinateIdentityProof,
    read_cached_coordinate_identity_proof,
)

_IDENTITY_LOOKUP_SCHEMES = {"doi", "pmid", "arxiv_id", "pmcid", "isbn", "url"}


def record_work(
    run_dir: str,
    ref: dict,
    *,
    metadata: dict | None = None,
    resolution: dict | None = None,
    provenance: dict | None = None,
    archive_ref: dict | None = None,
    environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Persist a work, ordered author metadata, source observations, and valid Resolve evidence.

    ``archive_ref`` is the reference the caller archives an original under right
    after. When the Library would refuse it for an identity conflict, that
    conflict is raised here and nothing is written, so no empty work is left.
    """
    if not isinstance(ref, dict):
        raise ValueError("ref must be an object")
    normalized = _normalize_metadata(metadata, ref)
    provenance_row = _provenance_row(provenance)
    source_rank, source = _metadata_rank(provenance)
    identity = _identity_ref(ref, normalized)
    resolved = _normalize_resolution(resolution, reference=ref) if resolution is not None else None
    if resolved:
        scheme = resolved["identity_scheme"]
        resolved_value = resolved["identity_value"]
        field = scheme if scheme in _IDENTIFIER_FIELDS else "url" if scheme == "url" else None
        if field:
            current = identity.get(field)
            if current not in (None, "") and str(current).casefold() != resolved_value.casefold():
                resolved = None
            else:
                identity[field] = resolved_value
    conn = content_store._connect(run_dir, environ)
    try:
        conn.execute("BEGIN IMMEDIATE")
        work_id, identity_key = content_store._upsert_work(
            conn,
            identity,
            metadata=normalized,
            index_weak_aliases=source_rank >= _PROVENANCE_RANK["user_library_review"],
        )
        _write_metadata(
            conn, work_id, normalized, source_rank, source,
            first_author_surname=(
                _clean_text(identity.get("ay_surname") or identity.get("first_author_surname"))
            ),
        )
        _write_provenance(conn, work_id, provenance_row)
        if archive_ref is not None and content_store._primary_identity(archive_ref) is not None:
            conn.execute("SAVEPOINT archive_check")
            content_store._upsert_work(conn, archive_ref)
            conn.execute("ROLLBACK TO SAVEPOINT archive_check")
            conn.execute("RELEASE SAVEPOINT archive_check")
        if resolution is not None:
            if resolved is None:
                conn.execute("DELETE FROM work_resolution_cache WHERE work_id=?", (work_id,))
            else:
                _write_resolution(conn, work_id, resolved, reference=ref)
        conn.commit()
        row = conn.execute("SELECT * FROM works WHERE work_id=?", (work_id,)).fetchone()
        result = dict(row)
        result["metadata"] = _read_metadata(conn, row)
        result["provenance"] = _read_provenance(conn, work_id)
        result["identity_key"] = identity_key
        result["resolution_cached"] = resolved is not None
        return result
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def _title_compatible_with_aliases(
    left: Any,
    right: Any,
    matched_title_aliases: list[dict[str, Any]] | None,
) -> bool:
    if _title_compatible(left, right):
        return True
    return any(
        isinstance(alias, dict)
        and isinstance(alias.get("title"), str)
        and _title_compatible(left, alias["title"])
        for alias in matched_title_aliases or ()
    )


def _incoming_surname_key(ref: dict) -> str | None:
    for field in ("ay_surname", "first_author_surname", "surname"):
        explicit = _clean_text(ref.get(field))
        if explicit:
            return content_store._norm_text(explicit)
    surname = content_store._surname(ref)
    return content_store._norm_text(surname) if surname else None


def _compatible_work(
    ref: dict,
    row: sqlite3.Row,
    *,
    matched_title_aliases: list[dict[str, Any]] | None = None,
    check_title: bool = True,
) -> bool:
    incoming = content_store._work_snapshot(ref)
    for field in _IDENTIFIER_FIELDS:
        left, right = incoming.get(field), row[field]
        if left and right and str(left).casefold() != str(right).casefold():
            return False
    old_kind = str(row["source_kind"] or "").casefold()
    new_kind = str(ref.get("source_kind") or "").casefold()
    chapters = {"chapter", "chapter_like", "book_chapter"}
    if old_kind and new_kind and ((old_kind in chapters) != (new_kind in chapters)):
        return False
    for field in ("edition",):
        left, right = ref.get(field), row[field]
        if left and right and str(left).casefold() != str(right).casefold():
            return False
    incoming_title = ref.get("title")
    if (
        check_title and incoming_title and row["title"]
        and not _title_compatible_with_aliases(
            incoming_title, row["title"], matched_title_aliases,
        )
    ):
        return False
    incoming_year = content_store._year_int(ref.get("year") or ref.get("ay_year"))
    if incoming_year and row["year"] and abs(incoming_year - int(row["year"])) > 1:
        return False
    # Catalog author rows retain full surnames; authorless works carry the
    # canonical weak-key surname from content_store instead.
    incoming_author = (
        _incoming_surname_key(ref)
        if row["first_author_name"]
        else content_store._norm_text(content_store._surname(ref) or "")
    )
    stored_author = content_store._norm_text(str(row["first_author_surname"] or ""))
    if incoming_author and stored_author and incoming_author != stored_author:
        return False
    return True


# The schemes _upsert_work may write an entry onto another work through.
_CONFLICT_SCHEMES = frozenset({"doi", "pmid", "pmcid", "arxiv_id", "isbn", "url"})


def _titles_agree(left: Any, right: Any) -> bool:
    if _title_compatible(left, right):
        return True
    # A catalogue title may carry a subtitle the incoming record leaves out, or the reverse.
    short, long = sorted((content_store._norm_text(str(left)), content_store._norm_text(str(right))), key=len)
    return bool(short) and long.startswith(short)


def conflicting_identifier(conn: sqlite3.Connection, ref: dict, *, write_ignores_edition: bool = False) -> str | None:
    """Return the identifier of ``ref`` under which storing it would rewrite a different work.

    It follows the work ``content_store._upsert_work`` writes onto: the one its
    primary identifier names (where any differing identifier, edition or
    chapter/book kind is a conflict, reported by the differing field), else the
    first one reached by an identifier whose other identifiers agree. A work
    with another DOI is never a target, so papers sharing a proceedings ISBN
    stay separate works. On the target, a title that neither matches nor
    extends the stored one is another work; when a title is missing, a year
    more than one apart or another first author is. A PMID, PMCID or arXiv id
    of any other work it reaches is checked the same way (an ISBN is not: a
    volume's papers share it). ``write_ignores_edition`` mirrors a write that
    passes no edition: the edition then does not steer the target, but a
    target of another edition is still refused.
    """
    aliases = [(scheme, key) for scheme, key in content_store.identity_aliases_for_ref(ref) if scheme in _CONFLICT_SCHEMES]
    if not aliases:
        return None
    matches = {str(row["alias_key"]): row for row in conn.execute(
        f"""SELECT wa.alias_key, w.* FROM work_aliases wa JOIN works w ON w.work_id = wa.work_id
            WHERE wa.alias_key IN ({','.join('?' for _ in aliases)})""",
        [key for _scheme, key in aliases],
    )}
    snapshot, own = content_store._work_snapshot(ref), dict(aliases)
    chapters = {"chapter", "chapter_like", "book_chapter"}

    def differing(row: sqlite3.Row, *, edition: bool = True) -> str | None:
        for scheme in ("doi", "pmid", "arxiv_id", "pmcid", "isbn"):
            left, right = snapshot.get(scheme), row[scheme]
            if left and right and str(left).casefold() != str(right).casefold():
                return scheme
        kinds = (str(ref.get("source_kind") or "").casefold(), str(row["source_kind"] or "").casefold())
        if all(kinds) and (kinds[0] in chapters) != (kinds[1] in chapters):
            return "kind"
        left, right = ref.get("edition"), row["edition"]
        return "edition" if edition and left and right and str(left).casefold() != str(right).casefold() else None

    primary = content_store._primary_identity(ref)
    reached = primary[1] if primary and primary[1] in matches else next(
        (key for _scheme, key in aliases
         if key in matches and differing(matches[key], edition=not write_ignores_edition) is None), None)

    def same_work(row: sqlite3.Row) -> bool:
        if ref.get("title") and row["title"]:
            return _titles_agree(ref["title"], row["title"])
        return _compatible_work(ref, row, check_title=False)

    target = matches[reached] if reached is not None else None
    if target is not None:
        difference = differing(target)
        if difference is not None:
            return own.get(difference, reached)
        if not same_work(target):
            return reached
    for scheme, key in aliases:
        row = matches.get(key)
        if scheme in {"pmid", "pmcid", "arxiv_id"} and row is not None and (
                target is None or row["work_id"] != target["work_id"]) and not same_work(row):
            return key
    return None


def identity_guard(ref: dict, error: Callable[[], Exception]) -> Callable[[sqlite3.Connection], None]:
    """A check for ``archive_user_original``'s write transaction: raise ``error()`` on a conflict."""
    def guard(conn: sqlite3.Connection) -> None:
        if conflicting_identifier(conn, ref, write_ignores_edition=True) is not None:
            raise error()
    return guard


def _compatible_resolution(
    ref: dict,
    result: dict[str, Any],
    *,
    matched_title_aliases: list[dict[str, Any]] | None = None,
    allow_coordinate_identity_title_mismatch: bool = False,
) -> bool:
    title = ref.get("title")
    if (
        title and result.get("matched_title")
        and not allow_coordinate_identity_title_mismatch
        and not _title_compatible_with_aliases(
            title, result["matched_title"], matched_title_aliases,
        )
    ):
        return False
    year = content_store._year_int(ref.get("year") or ref.get("ay_year"))
    resolved_year = result.get("matched_year")
    if year and resolved_year and abs(year - int(resolved_year)) > 1:
        return False
    author = _incoming_surname_key(ref)
    matched_authors = result.get("matched_authors") or []
    matched_surname = _surname(matched_authors[0]) if matched_authors else None
    matched_key = content_store._norm_text(matched_surname or "")
    if author and matched_key and author != matched_key:
        return False
    return True


def _matching_work(
    conn: sqlite3.Connection,
    ref: dict,
    *,
    proof_reference: Mapping[str, Any] | None = None,
) -> tuple[sqlite3.Row | None, tuple[str, str] | None]:
    aliases = content_store.identity_aliases_for_ref(ref)
    if not aliases:
        return None, None
    tay = content_store._title_author_year_key(ref)
    raw = content_store._raw_entry_key(ref)
    url = content_store._canon_url(ref.get("url"))
    for scheme, _alias_key in aliases:
        if scheme == "title_author_year" and tay:
            count = conn.execute("SELECT COUNT(*) FROM works WHERE normalized_author_year=?", (tay,)).fetchone()[0]
        elif scheme == "raw_entry" and raw:
            count = conn.execute("SELECT COUNT(*) FROM works WHERE normalized_raw_entry=?", (raw,)).fetchone()[0]
        elif scheme == "url" and url:
            count = conn.execute("SELECT COUNT(*) FROM works WHERE url=?", (url,)).fetchone()[0]
        else:
            continue
        if int(count) > 1:
            return None, None
    placeholders = ",".join("?" for _ in aliases)
    rows = conn.execute(
        f"SELECT wa.alias_key,wa.alias_scheme,w.* FROM work_aliases wa JOIN works w ON w.work_id=wa.work_id WHERE wa.alias_key IN ({placeholders})",
        [alias for _scheme, alias in aliases],
    ).fetchall()
    if len({row["work_id"] for row in rows}) != 1:
        return None, None
    row = rows[0]
    rank = {"doi": 0, "pmid": 1, "arxiv_id": 2, "pmcid": 3, "isbn": 4, "url": 5, "title_author_year": 6, "raw_entry": 7}
    basis = min({(entry["alias_scheme"], entry["alias_key"]) for entry in rows}, key=lambda item: rank.get(item[0], 99))
    proof_replayed = False
    if basis[0] not in _IDENTITY_LOOKUP_SCHEMES:
        cached = conn.execute(
            """SELECT coordinate_identity_proof_present,resolved_identifier_type,
                      resolved_identifier_value,resolved_identifier_via
               FROM work_resolution_cache WHERE work_id=?""",
            (row["work_id"],),
        ).fetchone()
        if cached is not None and cached["coordinate_identity_proof_present"] == 1:
            selected_identifier = (
                None if cached["resolved_identifier_type"] is None else {
                    "type": cached["resolved_identifier_type"],
                    "value": cached["resolved_identifier_value"],
                    "validated_via": cached["resolved_identifier_via"],
                }
            )
            try:
                proof, _roles = read_cached_coordinate_identity_proof(
                    conn, row["work_id"],
                    present=cached["coordinate_identity_proof_present"],
                    reference=proof_reference if proof_reference is not None else ref,
                    selected_identifier=selected_identifier,
                )
            except StaleCachedCoordinateIdentityProof:
                return None, None
            proof_replayed = proof is not None
    if not _compatible_work(
        ref,
        row,
        check_title=(
            basis[0] not in _IDENTITY_LOOKUP_SCHEMES
            and not proof_replayed
        ),
    ):
        return None, None
    return row, basis


def _discard_invalid_resolution(
    run_dir: str,
    environ: dict[str, str] | None,
    work_id: str,
    reference: Mapping[str, Any],
) -> None:
    """Delete a cache row that still fails strict validation inside the write transaction."""
    conn = content_store._connect(run_dir, environ)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _read_resolution(conn, work_id, reference=reference)
        except StaleCachedCoordinateIdentityProof:
            conn.rollback()
        except ValueError:
            conn.execute("DELETE FROM work_resolution_cache WHERE work_id=?", (work_id,))
            conn.commit()
        else:
            conn.rollback()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def lookup_resolution(
    run_dir: str,
    ref: dict,
    *,
    environ: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Read-only lookup of a validated strong resolution through one exact work match."""
    if not isinstance(ref, dict):
        return None
    lookup_ref = _identity_ref(ref, _normalize_metadata(None, ref))
    conn = _readonly_connection(run_dir, environ)
    if conn is None:
        return None
    try:
        # One read transaction: the version stamp and every row read below come
        # from the same WAL snapshot, so a concurrent write by another app
        # version can never be mixed into this lookup.
        conn.execute("BEGIN")
        if catalog_resolution._resolution_cache_version(conn) != catalog_resolution._app_version():
            # Written by another app version (or by none): resolved afresh.
            return None
        work, basis = _matching_work(conn, lookup_ref, proof_reference=ref)
        if work is None or basis is None:
            return None
        try:
            result = _read_resolution(
                conn, work["work_id"], reference=ref,
            )
        except StaleCachedCoordinateIdentityProof:
            return None
        except ValueError as exc:
            # An unreadable or digest-mismatched row is never reused. It is a
            # cache: the reference is resolved afresh, and the row is removed
            # so it does not warn again when that result is not recorded.
            logging.getLogger(__name__).warning(
                "cached resolution for work %s is not reusable and is discarded: %s",
                work["work_id"], exc,
            )
            # The write lock is taken on another connection: end this read
            # snapshot first. Discarding is best-effort; a row that cannot be
            # removed now is still never reused (this lookup returns None).
            conn.rollback()
            try:
                _discard_invalid_resolution(run_dir, environ, work["work_id"], ref)
            except (sqlite3.Error, OSError, ValueError) as discard_exc:
                logging.getLogger(__name__).warning(
                    "cached resolution for work %s could not be discarded and stays "
                    "unused until the next write: %s", work["work_id"], discard_exc,
                )
            return None
        if result is None:
            return None
        result.pop("_selected_metadata_receipt_qualified", None)
        cached_title_discrepancy = result.pop("title_discrepancy", None)
        # Library storage keeps the complete typed author records.  The Run
        # repository wire DTO accepts author names only, so expose that
        # projection only when it is lossless for the stored record.
        evidence = result.get("evidence_payload")
        if isinstance(evidence, dict):
            for key in ("fulltext_links", "auxiliary_fulltext_links"):
                links = evidence.get(key)
                if not isinstance(links, list):
                    continue
                for link in links:
                    if not isinstance(link, dict):
                        continue
                    context = link.get("identity_context")
                    if not isinstance(context, dict) or "authors" not in context:
                        continue
                    authors = context["authors"]
                    if not isinstance(authors, list):
                        return None
                    names = []
                    for author in authors:
                        if not isinstance(author, dict) or not isinstance(author.get("name"), str):
                            return None
                        if any(
                            value not in (None, "")
                            for field, value in author.items() if field != "name"
                        ):
                            return None
                        names.append(author["name"])
                    context["authors"] = names
        proof_replayed = result.pop("_coordinate_identity_proof_replayed", False) is True
        replayed_proof = result.pop("_coordinate_identity_proof", None)
        result.pop("_coordinate_identity_proof_roles", None)
        matched_title_aliases = (
            result.get("matched_title_aliases", [])
            if basis[0] in _IDENTITY_LOOKUP_SCHEMES else []
        )
        if not _compatible_work(
            lookup_ref,
            work,
            matched_title_aliases=matched_title_aliases,
            check_title=not proof_replayed,
        ):
            return None
        if not _compatible_resolution(
            lookup_ref,
            result,
            matched_title_aliases=matched_title_aliases,
            allow_coordinate_identity_title_mismatch=proof_replayed,
        ):
            return None
        field = result["identity"]["scheme"]
        if field in _IDENTIFIER_FIELDS and lookup_ref.get(field) not in (None, ""):
            current = content_store._work_snapshot(lookup_ref).get(field)
            resolved = content_store._work_snapshot({field: result["identity"]["value"]}).get(field)
            if current and resolved and current != resolved:
                return None
        if field in content_store.IDENTITY_SCHEMES:
            resolved_aliases = set(content_store.identity_aliases_for_ref({field: result["identity"]["value"], **({"source_kind": lookup_ref.get("source_kind")} if lookup_ref.get("source_kind") else {})}))
            if not any(
                (alias["alias_scheme"], alias["alias_key"]) in resolved_aliases
                for alias in conn.execute(
                    "SELECT alias_scheme,alias_key FROM work_aliases WHERE work_id=?",
                    (work["work_id"],),
                ).fetchall()
            ):
                return None
        if cached_title_discrepancy is not None:
            from core.resolve.evidence.title_language import title_discrepancy_matches

            if title_discrepancy_matches(
                cached_title_discrepancy, ref, result,
            ) is True:
                result["title_discrepancy"] = cached_title_discrepancy
        if (
            proof_replayed
            and COORDINATE_IDENTITY_PROOF_FIELD not in result
            and COORDINATE_IDENTITY_PROOF_FIELD not in result["evidence_payload"]
        ):
            result[COORDINATE_IDENTITY_PROOF_FIELD] = replayed_proof
        result["work_id"] = work["work_id"]
        result["match_basis"] = {"scheme": basis[0], "key": basis[1]}
        result["metadata"] = _read_metadata(conn, work)
        return result
    finally:
        conn.close()


def lookup_library_content(
    run_dir: str | None,
    metadata: dict[str, Any],
    *,
    environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Read exact-work Library content availability and a guarded replacement revision."""
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be an object")
    normalized = _normalize_metadata(metadata, {})
    reference = _identity_ref(dict(metadata), normalized)
    if not content_store.identity_aliases_for_ref(reference):
        return {"availability": "none"}
    conn = _readonly_connection(run_dir, environ)
    if conn is None:
        return {"availability": "none"}
    try:
        work, _basis = _matching_work(conn, reference, proof_reference=reference)
        if work is None:
            return {"availability": "none"}
        fulltext_rows, revision = content_store.active_fulltext_snapshot(
            conn, str(work["work_id"]),
        )
        root = content_store.storage_root(run_dir, environ)
        has_fulltext = any(
            content_store.parsed_text_file_is_usable(root, row)
            for row in fulltext_rows
        )
        if not has_fulltext:
            abstract_rows = conn.execute(
                "SELECT * FROM parsed_texts WHERE work_id=? AND tier='abstract' "
                "AND active=1 AND missing=0 ORDER BY parsed_text_id",
                (work["work_id"],),
            ).fetchall()
            has_abstract = any(
                content_store.parsed_text_file_is_usable(root, row)
                for row in abstract_rows
            )
            availability = "abstract" if has_abstract else "bibliography"
        else:
            availability = "fulltext"
        stored = _read_metadata(conn, work)
        record = {
            "title": stored.get("title"),
            "first_author": stored.get("first_author", {}).get("name") or work["first_author_surname"],
            "year": stored.get("year"),
        }
        result: dict[str, Any] = {
            "availability": availability,
            "record": {field: value for field, value in record.items() if value not in (None, "")},
        }
        if has_fulltext:
            result["replacement"] = {
                "work_id": str(work["work_id"]),
                "revision": revision,
            }
        return result
    finally:
        conn.close()
