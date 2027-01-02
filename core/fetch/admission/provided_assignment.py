#!/usr/bin/env python3
# core/fetch/admission/provided_assignment.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Ask, without admitting anything, which folder files belong to a reference.

The rules are those Resume applies: ``provided_fulltext.ingest_directory`` for full
texts, ``user_sources.ingest_directory`` for abstracts.
"""

from __future__ import annotations

from pathlib import Path
import time

from core.fetch.admission import provided_fulltext
from core.parse import extract as parse_extract
from core.resolve import sources, user_sources
from core.shared.url_text import without_unreadable_url

# Reading a folder of ordinary PDFs takes minutes; the person is waiting.
TIME_LIMIT_SECONDS = 5.0


def files_assigned_to(
    directory: str,
    ref_by_id: dict[str, dict],
    resolve_map: dict[str, dict],
    ref_ids: tuple[str, ...],
    likely_names: tuple[str, ...] = (),
) -> tuple[list[str], bool]:
    """Files of the folder that ``ingest_directory`` would hand to ``ref_ids``.

    Read-only: nothing is created, renamed or stored. Names are relative to the folder.
    Also says whether every file was looked at: unlisted files are read until
    ``TIME_LIMIT_SECONDS`` have passed, those named like ``likely_names`` first.
    """
    deadline = time.monotonic() + TIME_LIMIT_SECONDS
    root = Path(directory).resolve()
    if not root.is_dir():
        return [], True
    allowed = {str(extension).lower() for extension in parse_extract.supported_extensions()}
    entries, mentioned = [], set()
    # Reading a missing index would create it. Anything else there is read as
    # Resume reads it, and fails the same way.
    if (root / provided_fulltext.INDEX_FILENAME).exists():
        entries, _errors, mentioned = provided_fulltext._read_manifest(directory, allowed)
    found = []
    for entry in entries:
        matches = provided_fulltext._manifest_matches(entry, ref_by_id, resolve_map)
        if len(matches) == 1 and matches[0][0].get("id") in ref_ids:
            found.append(entry.relative_name)
    likely = {name.casefold() for name in likely_names}
    unlisted = sorted(
        provided_fulltext._unlisted_files(directory, allowed, mentioned),
        key=lambda item: (item.name.casefold() not in likely, item.stat().st_size),
    )
    complete = True
    for path in unlisted:
        if time.monotonic() >= deadline:
            complete = False
            break
        parsed = provided_fulltext._automatic_read(path)
        if parsed.get("outcome") != "ok":
            continue
        match, _refusal = provided_fulltext._automatic_match(parsed, path, ref_by_id, resolve_map)
        if match is not None and match[2].get("id") in ref_ids:
            found.append(path.resolve().relative_to(root).as_posix())
    return sorted(set(found), key=str.casefold), complete


def abstracts_assigned_to(
    directory: str,
    ref_by_id: dict[str, dict],
    resolve_map: dict[str, dict],
    ref_ids: tuple[str, ...],
    likely_names: tuple[str, ...] = (),
) -> tuple[list[str], bool]:
    """The abstracts-folder counterpart of ``files_assigned_to``, with the same bound."""
    deadline = time.monotonic() + TIME_LIMIT_SECONDS
    if not Path(directory).is_dir():
        return [], True
    refs = [
        without_unreadable_url(user_sources.identity_view(ref, resolve_map.get(ref_id)))
        for ref_id, ref in ref_by_id.items()
    ]
    likely = {name.casefold() for name in likely_names}
    paths = sorted(
        user_sources.directory_files(directory, tier="abstract"),
        key=lambda path: (Path(path).name.casefold() not in likely, Path(path).stat().st_size),
    )
    found = []
    complete = True
    for path in paths:
        if time.monotonic() >= deadline:
            complete = False
            break
        parsed = user_sources.read_user_source(path, tier="abstract")
        if parsed.get("outcome") != "ok":
            continue
        candidates, _failures = user_sources.scored_refs(refs, parsed)
        ref = user_sources.automatic_ref(candidates, sources.AUTO_THRESHOLD)
        if ref is not None and ref.get("id") in ref_ids:
            found.append(Path(path).name)
    return sorted(found, key=str.casefold), complete
