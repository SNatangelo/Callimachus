"""Drop weak-metadata abstracts that were invalidated before judgement.

Shared by the Markdown report and the Verify aggregator planner so that both
see the same resolve map and manifest when they rebuild a citation group.
"""
from __future__ import annotations

from typing import Any, Mapping

from core.resolve import sources as _sources


def without_invalidated_abstracts(
    references: list[Mapping[str, Any]],
    resolve_map: Mapping[str, Any],
    manifest: Mapping[str, Any],
    fetch_attempts_by_ref: Mapping[str, Any],
) -> tuple[frozenset[str], Mapping[str, Any], Mapping[str, Any]]:
    """Return the invalidated ref ids and the resolve map and manifest without them."""
    invalidated = frozenset(
        ref["id"]
        for ref in references
        if _sources.weak_metadata_abstract_invalidated(
            ref,
            resolve_map.get(ref["id"], {}),
            fetch_attempts_by_ref.get(ref["id"], []),
        )
    )
    if not invalidated:
        return invalidated, resolve_map, manifest
    resolve_map = dict(resolve_map)
    for ref_id in invalidated:
        resolve_map[ref_id] = {
            key: value
            for key, value in resolve_map.get(ref_id, {}).items()
            if key != "abstract"
        }
    manifest = dict(manifest)
    manifest["entries"] = [
        entry for entry in manifest.get("entries", [])
        if not (
            entry.get("ref_id") in invalidated
            and entry.get("tier") == "abstract"
            and entry.get("source_ref") == (
                resolve_map.get(entry.get("ref_id"), {}).get("url")
                or "resolve:" + str(
                    resolve_map.get(entry.get("ref_id"), {}).get("abstract_via")
                    or resolve_map.get(entry.get("ref_id"), {}).get("via")
                    or ""
                )
            )
        )
    ]
    return invalidated, resolve_map, manifest
