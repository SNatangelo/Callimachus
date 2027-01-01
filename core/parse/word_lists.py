# core/parse/word_lists.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read the lists of words, names and single cases kept in JSON files.

These lists change with languages, fields and publishers, so they are edited
without touching the code. A missing or malformed list stops the program with
the name of the file and of the list: a rule never runs on an empty one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

PARSE_LISTS = Path(__file__).resolve().parent / "config"


@lru_cache(maxsize=None)
def _read(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError(f"{path}: not a valid JSON file ({error})") from error
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: must be an object of named lists")
    return raw


def word_list(file: str, key: str, folder: Path = PARSE_LISTS) -> tuple[str, ...]:
    """The words of one list, in the order they are written."""
    path = folder / f"{file}.json"
    words = _read(path).get(key)
    if not isinstance(words, list) or not words or not all(
            isinstance(word, str) and word and word == word.strip() for word in words):
        raise ValueError(f"{path}: {key} must be a list of words")
    return tuple(words)


def record_list(file: str, key: str, required: Iterable[str], folder: Path = PARSE_LISTS) -> tuple[dict, ...]:
    """The records of one list, each with every required field; "_comment" fields are dropped
    and lists of values come back as tuples."""
    path = folder / f"{file}.json"
    records = _read(path).get(key)
    if not isinstance(records, list) or not records or not all(
            isinstance(record, dict) and all(record.get(field) for field in required) for record in records):
        raise ValueError(f"{path}: {key} must be a list of records with {', '.join(required)}")
    return tuple({field: tuple(value) if isinstance(value, list) else value
                  for field, value in record.items() if field != "_comment"} for record in records)


def any_of(words: Iterable[str], blank: str = r"\s+") -> str:
    """The words as alternatives of a pattern, in the same order; ``blank`` stands between two words."""
    return "|".join(blank.join(map(re.escape, word.split())) for word in words)
