#!/usr/bin/env python3
# core/resolve/sources_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Source manifest, text storage and materialization into the run.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import hashlib
import logging
import os
import re
import tempfile

try:
    from core.fetch.storage import content_store
    from core.fetch.storage.content_store_library import LibraryIdentityConflict
    from core.infra.db.connection import serialized_source_mutation
    from core.infra.db.fetch.source_text_store import record_library_skip_reason
    from .sources_constants import (
        ORIGINS,
        PARSED_SUBDIR,
        PROVENANCE_RELATIONS,
        PROVISIONAL_SOURCE_VERSIONS,
        TIERS,
        TIER_RANK,
        UNKNOWN_VERSION,
    )
    from .sources_arxiv import _arxiv_version_for_source
    from .sources_repo import (
        _ensure_reference,
        _now,
        _repo_open,
        _repo_require,
        _source_text_id,
        parsed_dir,
    )
    from .agent_page_note import with_version_note, without_agent_note
    from .sources_versions import non_record_identity_note
    from .sources_lookup import _sources_module
except ImportError:  # direct execution fallback
    import content_store
    from content_store_library import LibraryIdentityConflict
    from infra.db.connection import serialized_source_mutation
    from infra.db.fetch.source_text_store import record_library_skip_reason
    from resolve.sources_constants import (
        ORIGINS,
        PARSED_SUBDIR,
        PROVENANCE_RELATIONS,
        PROVISIONAL_SOURCE_VERSIONS,
        TIERS,
        TIER_RANK,
        UNKNOWN_VERSION,
    )
    from resolve.sources_arxiv import _arxiv_version_for_source
    from resolve.sources_repo import (
        _ensure_reference,
        _now,
        _repo_open,
        _repo_require,
        _source_text_id,
        parsed_dir,
    )
    from resolve.agent_page_note import with_version_note, without_agent_note
    from resolve.sources_versions import non_record_identity_note
    from resolve.sources_lookup import _sources_module


def load_manifest(run_dir: str) -> dict:
    repo = _repo_require(run_dir)
    try:
        return repo.source_manifest_payload()
    finally:
        repo.close()


@serialized_source_mutation
def save_manifest(run_dir: str, man: dict):
    if any(entry.get("accepted_identity_warnings") for entry in man.get("entries", [])):
        # This rewrite cannot record them; dropping them would erase the user's acceptance.
        raise ValueError("a manifest rewrite cannot keep accepted identity warnings")
    repo = _repo_require(run_dir)
    try:
        for entry in man.get("entries", []):
            repo.store_source_text(
                source_text_id=_source_text_id(entry),
                ref_id=entry["ref_id"],
                identity_key=f"path:{entry['stored_as']}",
                tier=entry["tier"],
                origin=entry["origin"],
                stored_path=os.path.join("sources", entry["stored_as"]).replace("\\", "/"),
                sha256=entry["sha256"],
                char_count=int(entry.get("char_count") or 0),
                source_ref=entry.get("source_ref"),
                mapping=entry.get("mapping"),
                match_signal=entry.get("match_signal"),
                match_score=entry.get("match_score"),
                identity_status=entry.get("identity_status"),
                identity_note=entry.get("identity_note"),
                content_version=entry.get("content_version"),
                provenance_relation=entry.get("provenance_relation"),
                supplied_by=entry.get("supplied_by"),
                supplied_via=entry.get("supplied_via"),
                file_format=entry.get("file_format"),
                extraction_flags=entry.get("extraction_flags"),
                extraction_method=entry.get("extraction_method"),
                arxiv_version=entry.get("arxiv_version"),
                library_checked_at=entry.get("library_checked_at"),
                library_skip_reason=entry.get("library_skip_reason"),
                library_user_supplied_at=entry.get("library_user_supplied_at"),
            )
    finally:
        repo.close()


def best_for(man: dict, ref_id: str):
    """The cleanest entry at the highest available tier for a reference."""
    cands = [e for e in man.get("entries", []) if e.get("ref_id") == ref_id]
    if not cands:
        return None
    return max(
        cands,
        key=lambda e: (
            TIER_RANK.get(e.get("tier"), -1),
            not bool(e.get("extraction_flags")),
        ),
    )


def best_by_tier(entries) -> dict:
    """Per tier, the entry ``best_for`` would select within that tier.

    The manifest lists the newest entry first, and ``best_for`` keeps the first
    of equally clean candidates; a consumer that summarises one entry per tier
    (gap list, report tier progression) must apply the same rule, or it
    describes a text Verify never reads.
    """
    out: dict = {}
    for entry in entries:
        tier = entry.get("tier")
        current = out.get(tier)
        if current is None or (
            current.get("extraction_flags") and not entry.get("extraction_flags")
        ):
            out[tier] = entry
    return out


def delete_text(
    run_dir: str,
    ref_id: str,
    *,
    tier: str | None = None,
    origin: str | None = None,
    source_ref: str | None = None,
) -> list[dict]:
    repo = _repo_require(run_dir)
    try:
        deleted = repo.delete_source_texts(
            ref_id,
            tier=tier,
            origin=origin,
            source_ref=source_ref,
        )
    finally:
        repo.close()
    removed = []
    for row in deleted:
        stored_path = str(row.stored_path or "").replace("/", os.sep)
        abs_path = os.path.join(run_dir, stored_path)
        try:
            if abs_path and os.path.exists(abs_path):
                os.unlink(abs_path)
        except OSError:
            pass
        removed.append({
            "ref_id": row.ref_id,
            "tier": row.tier,
            "origin": row.origin,
            "stored_path": row.stored_path,
            "source_ref": row.source_ref,
        })
    return removed


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)


def _stored_structure_flags(tier: str, text: str, supplied: list[str] | None) -> list[str]:
    """Compute flags on the exact text persisted for verification."""
    if tier != "fulltext":
        return sorted(set(supplied or []))
    try:
        from core.fetch.extraction.pdf import structure_flags
        return structure_flags(text)
    except (ImportError, ModuleNotFoundError):
        return sorted(set(supplied or []))


def reconcile_materialized_texts(run_dir: str) -> int:
    """Finish only assets that have a durable, typed materialization intent."""
    if not os.path.isfile(os.path.join(run_dir, "run.sqlite")):
        return 0
    return _reconcile_existing_materializations(run_dir)


@serialized_source_mutation
def _reconcile_existing_materializations(run_dir: str) -> int:
    repo = _repo_open(run_dir)
    if repo is None:
        return 0
    try:
        return repo.reconcile_source_text_materializations()
    finally:
        repo.close()


def _after_materialization_replace() -> None:
    """Narrow fault-injection seam for the publish-to-registration boundary."""
    return None


IDENTITY_WARNING_ACCEPTED = "identity_warning_accepted"


@serialized_source_mutation
def store_text(run_dir, ref, tier, origin, text, *, source_ref=None,
               mapping="manual", signal=None, score=None,
               identity_status=None, identity_note=None,
               content_version=None, provenance_relation=None, supplied_by=None,
               supplied_via=None, file_format=None,
               library_item_id=None, extraction_flags=None,
               extraction_method=None, arxiv_latest_version: int | None = None,
               arxiv_latest_observation: dict | None = None,
               library_ref: dict | None = None,
               preparation: dict | None = None,
               record_in_library: bool = True,
               library_checked_at: str | None = None,
               library_user_supplied_at: str | None = None,
               library_skip_reason: str | None = None,
               accepted_identity_warnings: tuple[str, ...] = ()) -> dict:
    """Writes the normalised .txt under sources/parsed/ and records/updates the entry
    in the manifest. Returns the entry. Dedup by (ref_id, tier, origin): last write wins.

    ``library_skip_reason`` is for a caller that kept the text out of the
    Library (``record_in_library=False``) because the Library refused it; the
    row records why. store_text records the reason itself when the Library ref
    has no stable identity or the Library refuses the text as a conflict.

    stored_as is kept relative to sources/ (e.g. 'parsed/3_fulltext_user.txt'), so the
    long-standing readers that do join(run_dir, 'sources', stored_as) resolve unchanged."""
    assert tier in TIERS, tier
    assert origin in ORIGINS, origin
    if library_ref is None:
        if record_in_library:
            # The Library keeps identifiers across runs, so its copy of the
            # reference is chosen by the caller from the Resolve outcome
            # (declared identifiers of an unresolved ref are dropped); the raw
            # parsed reference is never recorded by default.
            raise ValueError("a Library record needs an explicit library_ref")
        content_ref = ref
    elif isinstance(library_ref, dict):
        content_ref = library_ref
    else:
        raise ValueError("library_ref must be a reference dictionary or None")
    if content_ref.get("id") != ref.get("id"):
        raise ValueError("library_ref must refer to the same parsed reference")
    if library_skip_reason is not None and record_in_library:
        raise ValueError("a caller's Library skip reason needs record_in_library=False")
    if accepted_identity_warnings and library_skip_reason != IDENTITY_WARNING_ACCEPTED:
        # The Library reuses a text as the cited work in later runs, where
        # nobody would see the warnings the user accepted here.
        raise ValueError("a text with accepted identity warnings stays out of the Library")
    if record_in_library and content_store._primary_identity(content_ref) is None:
        # The Library keys every work by a stable identity alias
        # (identity_aliases_for_ref). A reference with none, for example one
        # whose declared identifiers Resolve did not verify and that has no
        # title with author and year, cannot be reused safely in another run:
        # this run keeps the text and its row records why the Library did not.
        library_skip_reason = "no_stable_identity"
        logging.getLogger(__name__).warning(
            "Library record skipped for %s: the reference has no stable "
            "identity; the text is stored in this run only", ref.get("id"),
        )
    pdir = parsed_dir(run_dir)
    refnum = ref.get("ref_number")
    base = f"{refnum}_{tier}_{origin}.txt" if refnum is not None \
        else f"{_safe(ref['id'])}_{tier}_{origin}.txt"
    stored_as = f"{PARSED_SUBDIR}/{base}"
    # A text the Library refused keeps the flags it would have had recorded.
    stored_flags = (
        _stored_structure_flags(tier, text, extraction_flags)
        if record_in_library or library_skip_reason is not None
        else sorted(set(extraction_flags or []))
    )
    entry = {
        "ref_id": ref["id"], "ref_number": refnum,
        "tier": tier, "origin": origin, "stored_as": stored_as,
        "source_ref": source_ref,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "char_count": len(text),
        "mapping": mapping, "match_signal": signal, "match_score": score,
        "recorded_at": _now(),
    }
    arxiv_version = _arxiv_version_for_source(
        ref,
        source_ref,
        text,
        latest_version=arxiv_latest_version,
        latest_observation=arxiv_latest_observation,
    )
    if arxiv_version is not None:
        entry["arxiv_version"] = arxiv_version
    if identity_status:
        entry["identity_status"] = identity_status
    if identity_note:
        entry["identity_note"] = identity_note
    if provenance_relation in PROVENANCE_RELATIONS:
        entry["provenance_relation"] = provenance_relation
    if supplied_by:
        entry["supplied_by"] = supplied_by
    if supplied_via:
        entry["supplied_via"] = supplied_via
    if file_format:
        entry["file_format"] = file_format
    if stored_flags:
        entry["extraction_flags"] = stored_flags
    if extraction_method:
        entry["extraction_method"] = extraction_method
    if library_checked_at is not None:
        # Typed marker of a text reused from the Library, with the Library
        # row's own last-verified instant; validated when the row is prepared.
        entry["library_reuse"] = True
        entry["library_checked_at"] = library_checked_at
        if library_user_supplied_at is not None:
            entry["library_user_supplied_at"] = library_user_supplied_at
    if library_skip_reason is not None:
        entry["library_skip_reason"] = library_skip_reason
    if accepted_identity_warnings:
        entry["accepted_identity_warnings"] = ",".join(accepted_identity_warnings)
    # A provisional source version (known non-record or unknown) is recorded as data,
    # never silently absorbed. Its note explains that the text does not establish the
    # version of record.
    if content_version in PROVISIONAL_SOURCE_VERSIONS:
        entry["content_version"] = content_version
        if content_version == UNKNOWN_VERSION:
            version_note = (
                "source version could not be determined; the retrieved text is not "
                "established as the version of record, so any verdict is provisional"
            )
        else:
            version_note = non_record_identity_note(
                content_version,
                provenance_relation=entry.get("provenance_relation"),
            )
        entry["identity_note"] = with_version_note(entry.get("identity_note"), version_note)
    stored_path = os.path.join("sources", stored_as).replace("\\", "/")
    repo = _repo_require(run_dir)
    try:
        _ensure_reference(repo, ref)
        intent_id = repo.prepare_source_text_materialization(
            source_text_id=_source_text_id(entry),
            ref_id=ref["id"],
            identity_key=f"path:{stored_as}",
            tier=tier,
            origin=origin,
            stored_path=stored_path,
            sha256=entry["sha256"],
            char_count=entry["char_count"],
            source_ref=source_ref,
            mapping=mapping,
            match_signal=signal,
            match_score=score,
            identity_status=identity_status,
            identity_note=entry.get("identity_note"),
            content_version=entry.get("content_version"),
            provenance_relation=entry.get("provenance_relation"),
            supplied_by=entry.get("supplied_by"),
            supplied_via=entry.get("supplied_via"),
            file_format=entry.get("file_format"),
            extraction_flags=entry.get("extraction_flags"),
            extraction_method=entry.get("extraction_method"),
            arxiv_version=entry.get("arxiv_version"),
            library_checked_at=library_checked_at,
            library_user_supplied_at=library_user_supplied_at,
            library_skip_reason=library_skip_reason,
            accepted_identity_warnings=entry.get("accepted_identity_warnings"),
        )
    finally:
        repo.close()
    os.makedirs(pdir, exist_ok=True)
    final_path = os.path.join(pdir, base)
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(prefix=f".{base}.", suffix=".tmp", dir=pdir)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, final_path)
        temp_path = None
        _sources_module()._after_materialization_replace()
        repo = _repo_require(run_dir)
        try:
            outcome = repo.finalize_source_text_materialization(intent_id)
        finally:
            repo.close()
        if outcome != "registered":
            raise RuntimeError(
                f"source text materialization did not register: {outcome}"
            )
    except Exception:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
        raise
    if record_in_library and library_skip_reason is None:
        try:
            content_store.record_parsed_text(
                run_dir,
                content_ref,
                tier,
                origin,
                text,
                source_ref=source_ref,
                mapping=mapping,
                signal=signal,
                score=score,
                identity_status=identity_status,
                identity_note=entry.get("identity_note"),
                content_version=entry.get("content_version"),
                provenance_relation=entry.get("provenance_relation"),
                supplied_by=supplied_by,
                supplied_via=supplied_via,
                file_format=file_format,
                library_item_id=library_item_id,
                extraction_method=entry.get("extraction_method"),
                extraction_flags=entry.get("extraction_flags"),
                preparation=preparation,
            )
        except LibraryIdentityConflict as exc:
            # The cross-run Library is an optional side effect: the run entry
            # is already registered; it keeps its text and records the refusal.
            logging.getLogger(__name__).warning(
                "Library write refused for %s: %s; the text is stored in this "
                "run only", ref.get("id"), exc,
            )
            repo = _repo_require(run_dir)
            try:
                record_library_skip_reason(repo, _source_text_id(entry), "identity_conflict")
            finally:
                repo.close()
            entry["library_skip_reason"] = "identity_conflict"
    return entry


def _usable_user_supply_instant(cached: dict) -> str | None:
    """The instant the user supplied a reused text, or None (never invented)."""
    from core.infra.db.value_contracts import _validate_library_checked_at

    if cached.get("supplied_by") != "user" or cached.get("user_supplied_at") is None:
        return None
    try:
        return _validate_library_checked_at(cached["user_supplied_at"], "user_supplied_at")
    except ValueError:
        return None


def materialize_cached_text(
    run_dir: str, ref: dict, cached: dict, *, user_supplied_via: str | None = None
) -> dict:
    """Write a verified catalogue hit from a materialization lookup into this run.

    ``user_supplied_via`` names the way the user supplied this text in this run
    (a manifest entry): the run row is then the user's own, fresh supply, without
    the Library-reuse marker, and the Library row is left as it is.
    """
    if "last_verified_at" not in cached:
        # A Library hit always carries its stored date; a hit without it must
        # not be recorded as if it were a fresh text.
        raise ValueError("Library text hit has no last_verified_at; refusing to reuse it")
    fresh = user_supplied_via is not None
    if fresh:
        cached = {**cached, "supplied_by": "user", "supplied_via": user_supplied_via}
    return _sources_module().store_text(
        run_dir, ref, cached["tier"], cached["origin"], cached["text"],
        source_ref=cached.get("source_ref") or cached.get("stored_relpath"),
        mapping=cached.get("mapping") or "content_store_reuse",
        signal=cached.get("match_signal"),
        score=cached.get("match_score"),
        identity_status=cached.get("identity_status"),
        identity_note=(without_agent_note(cached.get("identity_note")) if fresh
                       else cached.get("identity_note")),
        content_version=cached.get("content_version"),
        provenance_relation=cached.get("provenance_relation"),
        supplied_by=cached.get("supplied_by"),
        supplied_via=cached.get("supplied_via"),
        file_format=cached.get("file_format"),
        extraction_flags=cached.get("extraction_flags"),
        extraction_method=cached.get("extraction_method"),
        record_in_library=False,
        library_checked_at=None if fresh else cached["last_verified_at"],
        library_user_supplied_at=None if fresh else _usable_user_supply_instant(cached),
    )
