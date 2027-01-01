# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Immutable report revisions and their committed publication pointer."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import uuid
from pathlib import Path

from core.infra.db.connection import serialized_source_mutation

POINTER_NAME = "report-publication.json"
VERSION = "callimachus.report-publication.v1"
REVISION_ROOT = "report-revisions"
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[0-9a-f]{32}\Z")


def _reparse(path: Path) -> bool:
    info = os.lstat(path)
    return bool(stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    ))


def _directory(path: Path) -> None:
    if (_reparse(path) or not path.is_dir()
            or os.path.normcase(os.path.realpath(path)) != os.path.normcase(os.path.abspath(path))):
        raise ValueError(f"report publication directory is not a real directory: {path}")


def _bytes(path: Path) -> bytes:
    if _reparse(path) or not path.is_file():
        raise ValueError(f"report publication file is unavailable: {path}")
    return path.read_bytes()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json(data: bytes) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("report publication has duplicate fields")
            result[key] = value
        return result
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("report publication JSON is invalid") from exc
    if type(value) is not dict:
        raise ValueError("report publication must be an object")
    return value


def parse_pointer(data: bytes) -> dict:
    pointer = _json(data)
    if (set(pointer) != {"version", "publication_id", "manifest_sha256"}
            or pointer["version"] != VERSION
            or type(pointer["publication_id"]) is not str
            or _ID.fullmatch(pointer["publication_id"]) is None
            or type(pointer["manifest_sha256"]) is not str
            or _HASH.fullmatch(pointer["manifest_sha256"]) is None):
        raise ValueError("report publication pointer is invalid")
    return pointer


def manifest_path(publication_id: str) -> str:
    if type(publication_id) is not str or _ID.fullmatch(publication_id) is None:
        raise ValueError("report publication identity is invalid")
    return f"{REVISION_ROOT}/{publication_id}/manifest.json"


def validate_manifest(data: bytes, pointer: dict) -> dict:
    manifest = _json(data)
    if (set(manifest) != {"version", "publication_id", "files"}
            or manifest["version"] != VERSION
            or manifest["publication_id"] != pointer["publication_id"]
            or _digest(data) != pointer["manifest_sha256"]
            or type(manifest["files"]) is not dict):
        raise ValueError("report publication manifest is invalid")
    files = manifest["files"]
    if (not {"report.md", "report.journal.md"}.issubset(files)
            or set(files) - {"report.md", "report.journal.md", "report.html", "report.signature_status.md"}):
        raise ValueError("report publication files are invalid")
    if any(type(value) is not str or _HASH.fullmatch(value) is None for value in files.values()):
        raise ValueError("report publication file hash is invalid")
    return manifest


def _encoded(value: dict) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


@serialized_source_mutation
def new_revision(run_dir: str) -> tuple[str, str]:
    publication_id = uuid.uuid4().hex
    root = Path(os.path.abspath(run_dir))
    _directory(root)
    revisions = root / REVISION_ROOT
    revisions.mkdir(exist_ok=True)
    _directory(revisions)
    directory = revisions / publication_id
    directory.mkdir(exist_ok=False)
    _directory(directory)
    return publication_id, str(directory)


def stage_manifest(publication_id: str, directory: str) -> dict:
    root = Path(os.path.abspath(directory))
    if root.name != publication_id or root.parent.name != REVISION_ROOT:
        raise ValueError("report publication revision directory is invalid")
    _directory(root.parent.parent)
    _directory(root.parent)
    _directory(root)
    files = {}
    for name in ("report.md", "report.journal.md", "report.html", "report.signature_status.md"):
        path = root / name
        if path.exists():
            files[name] = _digest(_bytes(path))
    if not {"report.md", "report.journal.md"}.issubset(files):
        raise ValueError("report publication is missing required files")
    manifest = {"version": VERSION, "publication_id": publication_id, "files": files}
    payload = _encoded(manifest)
    with open(root / "manifest.json", "xb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return {"version": VERSION, "publication_id": publication_id,
            "manifest_sha256": _digest(payload)}


@serialized_source_mutation
def stage_pointer(run_dir: str, pointer: dict) -> None:
    _directory(Path(os.path.abspath(run_dir)))
    payload = _encoded(pointer)
    parse_pointer(payload)
    fd, temporary = tempfile.mkstemp(prefix=".report-publication-", dir=run_dir)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, os.path.join(run_dir, POINTER_NAME))
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def validate_files(run_dir: str, pointer: dict, *, snapshot: dict[str, bytes] | None = None) -> str:
    root = Path(os.path.abspath(run_dir))
    directory = root / REVISION_ROOT / pointer["publication_id"]
    _directory(root)
    _directory(directory.parent)
    _directory(directory)
    manifest = validate_manifest(_bytes(directory / "manifest.json"), pointer)
    for name, expected in manifest["files"].items():
        data = _bytes(directory / name)
        if _digest(data) != expected:
            raise ValueError(f"report publication file changed: {name}")
        if snapshot is not None:
            snapshot[name] = data
    return str(directory)


def current(run_dir: str, *, capture_files: bool = False) -> dict:
    """Resolve the committed publication and optionally capture its validated bytes."""
    from core.infra.db import RunRepository

    repo = RunRepository.open_readonly(run_dir)
    try:
        protection = repo.get_execution_assurance().protection
        correction_work = repo.source_correction_work()
        corrected = bool(repo._conn.execute(
            "SELECT 1 FROM source_correction_revisions UNION ALL "
            "SELECT 1 FROM source_correction_parent_imports LIMIT 1"
        ).fetchone())
    finally:
        repo.close()
    if protection == "agent_attested":
        from core.infra.integrity.gate import RunIntegrityGate
        gate = RunIntegrityGate.from_environment()
        result = gate.client.request("committed_report_publication", run_dir=run_dir)
        pointer = result["publication"]
        authority = True
        pending = bool(result["pending"])
    else:
        path = Path(run_dir) / POINTER_NAME
        pointer = parse_pointer(_bytes(path)) if path.exists() else None
        authority = False
        pending = False
    files = {} if capture_files else None
    if pointer is None:
        if corrected:
            # Only an authority-validated baseline remains selectable while a
            # first correction is still in flight. A published correction (or
            # an imported child) requires its committed revision manifest.
            prior_signed_report = (authority and correction_work and all(
                row["state"] in {"pending", "scheduled"} for row in correction_work
            ))
            if not prior_signed_report:
                raise ValueError("source correction report publication is unavailable")
            pending = True
        directory = os.path.abspath(run_dir)
        if files is not None:
            for name in ("report.md", "report.journal.md", "report.html"):
                try:
                    files[name] = (Path(directory) / name).read_bytes()
                except FileNotFoundError:
                    pass
    else:
        parse_pointer(_encoded(pointer))
        directory = validate_files(run_dir, pointer, snapshot=files)
    result = {"directory": directory, "publication": pointer,
              "authority_bound": authority, "pending": pending}
    if files is not None:
        result["files"] = files
    return result


def report_location(run_dir: str) -> dict:
    """Where the current report lives, for operator-facing messages.

    ``directory`` is ``None`` (with ``error``) when no publication can be
    selected; ``superseded_root_report`` names an earlier root report that a
    published revision replaced, so it is never presented as current. A
    revision follows a source correction or a new AI summary.
    """
    try:
        publication = current(run_dir)
    except (RuntimeError, OSError, ValueError) as exc:
        return {"directory": None, "revision": None, "error": str(exc),
                "superseded_root_report": None}
    directory = publication["directory"]
    root_report = os.path.join(os.path.abspath(run_dir), "report.md")
    superseded = (
        root_report
        if publication["publication"] is not None and os.path.exists(root_report)
        else None
    )
    revision = (publication["publication"] or {}).get("publication_id")
    return {"directory": directory, "revision": revision, "error": None,
            "superseded_root_report": superseded}


def previous_journal_for_revision(run_dir: str) -> str | None:
    """Identify writer-only history without presenting an old root as current."""
    try:
        return os.path.join(current(run_dir)["directory"], "report.journal.md")
    except ValueError as exc:
        if str(exc) != "source correction report publication is unavailable":
            raise

    from core.infra.db import RunRepository
    from core.report.sealing import parse_report_journal

    repo = RunRepository.open_readonly(run_dir)
    try:
        run = repo.get_run()
        run_id = run.run_id
        work = repo.source_correction_work()
        imported = repo._conn.execute(
            """SELECT * FROM source_correction_parent_imports WHERE parent_run_id=?
               ORDER BY created_at DESC,import_id DESC LIMIT 1""", (run.parent_run_id,),
        ).fetchone() if run.parent_run_id else None
        own = [] if imported is None else list(repo._conn.execute(
            """SELECT w.state FROM source_correction_requests r
               JOIN source_correction_work w ON w.correction_id=r.correction_id
               WHERE r.parent_import_id=?""", (imported["import_id"],),
        ))
        if imported is not None and len(own) == 1 and own[0]["state"] in {"pending", "scheduled"}:
            root = Path(os.path.abspath(run_dir))
            archive = root / "source-revisions" / imported["import_id"]
            for path in (root, archive.parent, archive):
                _directory(path)
            for name, expected in (("report.md", imported["parent_report_sha256"]),
                                   ("report.journal.md", imported["parent_journal_sha256"])):
                if _digest(_bytes(archive / name)) != expected:
                    raise ValueError("source correction parent report archive changed")
            # The parent journal remains a separate, receipt-bound historical
            # artifact; a fresh child report starts its own journal.
            return None
        if (repo.get_execution_assurance().protection == "agent_attested" or not work
                or any(row["state"] not in {"pending", "scheduled"} for row in work)):
            raise ValueError("source correction report publication is unavailable")
    finally:
        repo.close()

    root = Path(os.path.abspath(run_dir))
    _directory(root)
    journal, report = root / "report.journal.md", root / "report.md"
    if not os.path.lexists(journal) and not os.path.lexists(report):
        return None
    # Match the universal-newline reads used by the report writer and gate.
    journal_text = _bytes(journal).decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    report_text = _bytes(report).decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    try:
        entries = parse_report_journal(journal_text, run_id=run_id)
    except ValueError as exc:
        raise ValueError("historical source correction report journal is invalid") from exc
    if entries[-1]["body"] != report_text:
        raise ValueError("historical source correction report journal is invalid")
    return str(journal)
