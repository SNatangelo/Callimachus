# core/report/ai_summary/config.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Frozen per-run configuration for optional AI summaries."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, Mapping

from core.infra.integrity import signing


ENV_CONFIG = "CALLIMACHUS_AI_SUMMARY_CONFIG"
CONFIG_FILENAME = "ai-summary-config.json"
CONFIG_SCHEMA = "callimachus.ai-summary-config.v1"
_MAX_CONFIG_BYTES = 16_384
_BACKEND = re.compile(r"[a-z][a-z0-9_.-]{0,79}\Z")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-\[\]()]{0,199}\Z")
_HEX_SHA256 = re.compile(r"[0-9a-f]{64}\Z")

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "backend": None,
    "model": None,
    "language": "it",
}


class SummaryConfigError(ValueError):
    """Summary configuration is invalid or its frozen file cannot be trusted."""


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SummaryConfigError("AI summary JSON contains a duplicate key")
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise SummaryConfigError("AI summary JSON contains a non-finite number")


def _strict_json(raw: bytes | str) -> Any:
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(
            raw,
            object_pairs_hook=_unique_pairs,
            parse_constant=_reject_constant,
        )
    except SummaryConfigError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise SummaryConfigError("AI summary configuration is not valid JSON") from exc


def validate_summary_config(value: object) -> dict[str, Any]:
    if type(value) is not dict or set(value) != {"enabled", "backend", "model", "language"}:
        raise SummaryConfigError("AI summary configuration has an invalid shape")
    enabled = value["enabled"]
    backend = value["backend"]
    model = value["model"]
    language = value["language"]
    if type(enabled) is not bool or type(language) is not str or language not in {"it", "en"}:
        raise SummaryConfigError("AI summary enabled or language value is invalid")
    if (backend is None) != (model is None):
        raise SummaryConfigError("AI summary backend and model must be selected together")
    if backend is not None:
        if (
            type(backend) is not str
            or not _BACKEND.fullmatch(backend)
            or type(model) is not str
            or not _MODEL.fullmatch(model)
        ):
            raise SummaryConfigError("AI summary backend or model is invalid")
        # TypeSafe is a probability-only Verify backend, not a prose generator.
        if backend == "typesafe":
            raise SummaryConfigError("TypeSafe cannot be selected for AI summaries")
    if enabled and (backend is None or model is None):
        raise SummaryConfigError("enabled AI summaries require one backend and model")
    return {
        "enabled": enabled,
        "backend": backend,
        "model": model,
        "language": language,
    }


def summary_config_from_environment(
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    environment = os.environ if environ is None else environ
    raw = environment.get(ENV_CONFIG)
    if raw is None or not str(raw).strip():
        return dict(DEFAULT_CONFIG)
    value = _strict_json(str(raw))
    return validate_summary_config(value)


def _run_root(run_dir: str | os.PathLike[str]) -> Path:
    root = Path(os.path.abspath(os.fspath(run_dir)))
    try:
        info = os.lstat(root)
    except OSError as exc:
        raise SummaryConfigError("AI summary run directory is unavailable") from exc
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & reparse)
            or not stat.S_ISDIR(info.st_mode)):
        raise SummaryConfigError("AI summary run directory must be a real directory")
    return root


def _read_regular_file(path: Path, maximum: int) -> bytes:
    try:
        before = os.lstat(path)
    except OSError as exc:
        raise SummaryConfigError("AI summary configuration cannot be read") from exc
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if (stat.S_ISLNK(before.st_mode)
            or bool(getattr(before, "st_file_attributes", 0) & reparse)
            or not stat.S_ISREG(before.st_mode)):
        raise SummaryConfigError("AI summary configuration must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise SummaryConfigError("AI summary configuration changed while opening")
            data = stream.read(maximum + 1)
    except SummaryConfigError:
        raise
    except OSError as exc:
        raise SummaryConfigError("AI summary configuration cannot be read") from exc
    if len(data) > maximum:
        raise SummaryConfigError("AI summary configuration is too large")
    return data


def _config_payload(config: dict[str, Any], created_at: str) -> dict[str, Any]:
    return {"schema": CONFIG_SCHEMA, "created_at": created_at, "config": config}


def write_run_summary_config(
    run_dir: str | os.PathLike[str], config: object,
) -> dict[str, Any]:
    """Create the frozen configuration once, before the run integrity enrollment."""
    root = _run_root(run_dir)
    normalized = validate_summary_config(config)
    payload = _config_payload(normalized, datetime.now(timezone.utc).isoformat())
    seal = signing.sign(signing.canonical(payload))
    encoded = json.dumps(
        {"payload": payload, "seal": seal},
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8") + b"\n"
    destination = root / CONFIG_FILENAME
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(destination, flags, 0o600)
    except FileExistsError:
        raise SummaryConfigError("AI summary configuration is already frozen") from None
    except OSError as exc:
        raise SummaryConfigError("AI summary configuration could not be created") from exc
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            directory_fd = os.open(root, os.O_RDONLY | getattr(os, "O_BINARY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
        return normalized
    except OSError as exc:
        raise SummaryConfigError("AI summary configuration could not be written") from exc


def load_run_summary_config(run_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """Return the immutable per-run setting; legacy runs are explicitly disabled."""
    root = _run_root(run_dir)
    path = root / CONFIG_FILENAME
    if not os.path.lexists(path):
        return dict(DEFAULT_CONFIG)
    envelope = _strict_json(_read_regular_file(path, _MAX_CONFIG_BYTES))
    if type(envelope) is not dict or set(envelope) != {"payload", "seal"}:
        raise SummaryConfigError("AI summary configuration envelope is invalid")
    payload = envelope["payload"]
    seal = envelope["seal"]
    if (
        type(payload) is not dict
        or set(payload) != {"schema", "created_at", "config"}
        or payload.get("schema") != CONFIG_SCHEMA
        or type(payload.get("created_at")) is not str
        or not payload["created_at"]
        or type(seal) is not dict
        or set(seal) != {"alg", "sig"}
        or type(seal.get("alg")) is not str
        or seal.get("alg") != ("hmac-sha256" if signing.key_present() else "sha256")
        or type(seal.get("sig")) is not str
        or not _HEX_SHA256.fullmatch(seal["sig"])
        or not signing.verify(signing.canonical(payload), seal["alg"], seal["sig"])
    ):
        raise SummaryConfigError("AI summary configuration seal is invalid")
    return validate_summary_config(payload["config"])
