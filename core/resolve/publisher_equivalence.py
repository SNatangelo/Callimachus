#!/usr/bin/env python3
# core/resolve/publisher_equivalence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which publisher names name the same publisher.

The equivalences are data, kept in ``providers/config/publisher_equivalences.json``:
groups of names under which one publisher registers or prints the same imprint
("Springer" / "Springer New York"). Only names listed in one group are
equivalent; any other pair must agree exactly after the title-key
normalisation (case, accents, punctuation).

A missing or malformed file is an error, never an empty list: the caller must
not read a silent absence of equivalences as evidence either way.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent / "providers" / "config" / "publisher_equivalences.json"


class PublisherEquivalenceError(RuntimeError):
    """The publisher equivalence data file is missing or malformed."""


def publisher_key(name: object) -> str:
    """A publisher name normalised for comparison (case, accents, punctuation).

    Nothing else is dropped: a legal form ("Inc.", "GmbH") is part of the name
    unless the data file lists both forms together.
    """
    from .matching.titles import _title_key

    return _title_key(name if isinstance(name, str) else "")


_key = publisher_key


def load_publisher_groups(path: Path = DEFAULT_PATH) -> tuple[frozenset[str], ...]:
    """The validated equivalence groups of ``path``, as normalised name keys."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PublisherEquivalenceError(f"cannot read publisher equivalences {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1:
        raise PublisherEquivalenceError(f"publisher equivalences {path}: expected an object with version 1")
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        raise PublisherEquivalenceError(f"publisher equivalences {path}: 'groups' must be a non-empty list")
    seen: dict[str, int] = {}
    result = []
    for index, group in enumerate(groups):
        if not isinstance(group, list) or len(group) < 2 or not all(
            isinstance(name, str) and _key(name) for name in group
        ):
            raise PublisherEquivalenceError(
                f"publisher equivalences {path}: group {index} must list at least two non-empty names"
            )
        keys = frozenset(_key(name) for name in group)
        for key in keys:
            if key in seen:
                raise PublisherEquivalenceError(
                    f"publisher equivalences {path}: {key!r} is in groups {seen[key]} and {index}"
                )
            seen[key] = index
        result.append(keys)
    return tuple(result)


@functools.lru_cache(maxsize=1)
def _default_groups() -> tuple[frozenset[str], ...]:
    return load_publisher_groups(DEFAULT_PATH)


def require_publisher_groups() -> None:
    """Load (and validate) the shipped equivalence data, raising if it is unusable."""
    _default_groups()


def equivalent_publisher_keys(name: str, groups: tuple[frozenset[str], ...] | None = None) -> frozenset[str]:
    """The normalised keys of every name equivalent to ``name``, itself included."""
    key = _key(name)
    if not key:
        return frozenset()
    for group in _default_groups() if groups is None else groups:
        if key in group:
            return group
    return frozenset({key})


def publishers_equivalent(
    left: str, right: str, groups: tuple[frozenset[str], ...] | None = None,
) -> bool:
    """Whether two publisher names are equal after normalisation or listed together."""
    left_key, right_key = _key(left), _key(right)
    return bool(left_key and right_key) and right_key in equivalent_publisher_keys(left, groups)
