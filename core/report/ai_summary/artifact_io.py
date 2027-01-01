# core/report/ai_summary/artifact_io.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail-closed file and JSON primitives for AI summary artifacts."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

_MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
_HEX_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class SummaryGenerationError(RuntimeError):
    """Optional summary generation or validation failed safely."""


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SummaryGenerationError("summary data is not canonical JSON") from exc


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_reparse(info: os.stat_result) -> bool:
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & flag)


def _directory(path: Path, *, create: bool = False) -> None:
    try:
        if create:
            path.mkdir(exist_ok=True)
        info = os.lstat(path)
    except OSError as exc:
        raise SummaryGenerationError("AI summary artifact directory is unavailable") from exc
    if _is_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise SummaryGenerationError("AI summary artifact directory is not a real directory")


def _root(run_dir: str | os.PathLike[str]) -> Path:
    path = Path(os.path.abspath(os.fspath(run_dir)))
    _directory(path)
    return path


def _read_file(path: Path, maximum: int = _MAX_ARTIFACT_BYTES) -> bytes:
    try:
        before = os.lstat(path)
    except OSError as exc:
        raise SummaryGenerationError("AI summary artifact is unavailable") from exc
    if _is_reparse(before) or not stat.S_ISREG(before.st_mode):
        raise SummaryGenerationError("AI summary artifact is not a regular file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise SummaryGenerationError("AI summary artifact changed while opening")
            data = stream.read(maximum + 1)
    except SummaryGenerationError:
        raise
    except OSError as exc:
        raise SummaryGenerationError("AI summary artifact cannot be read") from exc
    if len(data) > maximum:
        raise SummaryGenerationError("AI summary artifact is too large")
    return data


def _strict_json(raw: bytes) -> Any:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise SummaryGenerationError("AI summary artifact has duplicate JSON keys")
            result[key] = value
        return result

    def reject_constant(_value):
        raise SummaryGenerationError("AI summary artifact contains a non-finite number")

    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant)
    except SummaryGenerationError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise SummaryGenerationError("AI summary artifact is not valid JSON") from exc
