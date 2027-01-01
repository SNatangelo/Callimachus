# core/report/source_availability.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail-closed physical availability checks for persisted source text."""

from __future__ import annotations

import codecs
import hashlib
import re
from pathlib import Path, PurePosixPath, PureWindowsPath


_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def is_verifiable_source_entry(entry: dict) -> bool:
    """True only for source-attributed text admissible to citation Verify."""
    return entry.get("tier") in {"fulltext", "abstract"} or (
        entry.get("tier") == "web" and entry.get("origin") == "googlebooks"
    )


def dropped_text_note(dropped: dict) -> str:
    """Say which stored text a resume discarded, and why."""
    tier = {"fulltext": "full text", "web": "web text"}.get(dropped["tier"], dropped["tier"])
    cause = "was missing" if dropped["reason"] == "file_missing" else "had changed"
    return (f"the {tier} saved for this source was discarded on resume, "
            f"because its file {cause}; nothing has replaced it")


def library_skip_note(reason: str) -> str:
    """Say why a text obtained in this run was not saved to the Library."""
    cause = {
        "no_stable_identity": "this reference has no confirmed identifier, web address "
                              "or complete enough details to file it under",
        "identity_conflict": "its details contradict a work already in your Library",
        "identity_warning_accepted": "you accepted identity warnings for it; a later run "
                                     "would have reused it as the cited work without showing them",
    }[reason]
    return f"not saved to your Library, only kept in this run, because {cause}"


def usable_source_refs(run_dir, manifest, *, cancel_check=None):
    """Return usable ref IDs and deterministic diagnostics for bad source entries.

    The manifest is a ledger projection, not proof that the referenced bytes
    remain available.  Validate every entry against its stored path, digest,
    and character count before treating its reference as evidence-bearing.
    """
    entries = manifest.get("entries", ()) if isinstance(manifest, dict) else ()
    run_root = Path(run_dir).resolve()
    sources_root = run_root / "sources"
    usable = set()
    unavailable = []
    for entry in entries:
        if cancel_check is not None:
            cancel_check()
        if not isinstance(entry, dict):
            unavailable.append("source manifest entry is malformed")
            continue
        ref_id = entry.get("ref_id")
        source_id = entry.get("source_text_id")
        label = str(source_id or ref_id or "unknown")
        stored_as = entry.get("stored_as")
        expected_sha256 = entry.get("sha256")
        expected_char_count = entry.get("char_count")
        if (
            not isinstance(ref_id, str) or not ref_id
            or not isinstance(stored_as, str) or not stored_as
            or "\\" in stored_as
            or PurePosixPath(stored_as).is_absolute()
            or PureWindowsPath(stored_as).is_absolute()
            or ".." in PurePosixPath(stored_as).parts
            or not isinstance(expected_sha256, str)
            or not _SHA256_RE.fullmatch(expected_sha256)
            or isinstance(expected_char_count, bool)
            or not isinstance(expected_char_count, int)
            or expected_char_count < 0
        ):
            unavailable.append(f"source {label} has an invalid persisted ledger entry")
            continue
        try:
            source_path = (sources_root / Path(*PurePosixPath(stored_as).parts)).resolve(
                strict=True
            )
            source_path.relative_to(sources_root.resolve(strict=True))
            if not source_path.is_file():
                raise OSError("not a regular file")
            digest = hashlib.sha256()
            decoder = codecs.getincrementaldecoder("utf-8")()
            char_count = 0
            with source_path.open("rb") as stream:
                while True:
                    if cancel_check is not None:
                        cancel_check()
                    chunk = stream.read(64 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    char_count += len(decoder.decode(chunk))
                char_count += len(decoder.decode(b"", final=True))
        except (OSError, UnicodeError, ValueError):
            unavailable.append(f"source {label} is unavailable")
            continue
        if digest.hexdigest() != expected_sha256:
            unavailable.append(f"source {label} hash mismatch")
            continue
        if char_count != expected_char_count:
            unavailable.append(f"source {label} length mismatch")
            continue
        usable.add(ref_id)
    return frozenset(usable), tuple(unavailable)


def usable_verification_source_refs(run_dir, manifest, *, cancel_check=None):
    """Physical availability limited to evidence that can support a citation verdict."""
    entries = manifest.get("entries", ()) if isinstance(manifest, dict) else ()
    def verification_entries():
        for entry in entries:
            if cancel_check is not None:
                cancel_check()
            if isinstance(entry, dict) and is_verifiable_source_entry(entry):
                yield entry

    return usable_source_refs(
        run_dir,
        {"entries": verification_entries()},
        cancel_check=cancel_check,
    )


def fetch_completed_reference_ids(rows, reference_ids=None):
    """Return reference IDs with a consecutive, identity-valid Fetch completion."""
    allowed = None if reference_ids is None else set(reference_ids)
    completion_counts = {}
    completed = set()
    for row in rows or ():
        payload = row.get("payload") if isinstance(row, dict) else None
        ref_id = payload.get("ref_id") if isinstance(payload, dict) else None
        unit_id = row.get("unit_id") if isinstance(row, dict) else None
        if not isinstance(ref_id, str) or not ref_id or not isinstance(unit_id, str):
            continue
        prior_count = completion_counts.get(ref_id, 0)
        expected_unit_id = ref_id if prior_count == 0 else f"{ref_id}#{prior_count + 1}"
        if unit_id != expected_unit_id:
            continue
        completion_counts[ref_id] = prior_count + 1
        if allowed is None or ref_id in allowed:
            completed.add(ref_id)
    return frozenset(completed)
