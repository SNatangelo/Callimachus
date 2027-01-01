# core/app/library_recovery.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit recovery for a library store from an older schema."""
from __future__ import annotations

import errno
import hashlib
import os
import shutil
import sqlite3
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, TypeVar

from core.fetch.storage import content_store, content_store_connection


StoreState = Literal["fresh", "current", "legacy", "blocked"]


_TRANSIENT_SQLITE_CODES = frozenset({
    sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_PROTOCOL,
})
# The disk, the permissions or the machine failed: this says nothing about the store.
_ACCESS_SQLITE_CODES = frozenset({
    sqlite3.SQLITE_PERM, sqlite3.SQLITE_NOMEM, sqlite3.SQLITE_READONLY,
    sqlite3.SQLITE_INTERRUPT, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL,
    sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_NOLFS, sqlite3.SQLITE_AUTH,
})


_ErrorT = TypeVar("_ErrorT", bound=Exception)


def _coded(error: _ErrorT, code: str, **params: Any) -> _ErrorT:
    """Give an error the stable code that the window translates."""
    error.reason_code = code
    error.reason_params = params
    return error


class _OtherProgramStore(ValueError):
    """The store has this version's number but holds data of another program version."""


@dataclass(frozen=True)
class LibraryStoreStatus:
    state: StoreState
    root: Path
    schema_version: str | None = None
    reason: str | None = None
    _opaque_recovery: bool = False
    _recovery_signature: str | None = None
    reason_code: str | None = None
    reason_params: Mapping[str, Any] = field(default_factory=dict)


def _absolute_store_root(
    run_dir: str | None, environ: dict[str, str], *, through_links: bool = False,
) -> Path:
    root = Path(os.path.abspath(content_store.storage_root(run_dir, environ)))
    anchor = Path(os.path.abspath(run_dir)) if run_dir else None
    if root.name not in {content_store.STORE_SUBDIR, "storage"}:
        raise _coded(
            ValueError("selected content store has an unexpected root name"), "unsafe_location",
        )
    if root.parent == root or root.parent == Path(root.anchor):
        raise _coded(
            ValueError("selected content store is too close to a filesystem root"), "unsafe_location",
        )
    if anchor is not None and (root == anchor or root in anchor.parents):
        raise _coded(
            ValueError("selected content store would include its cache anchor"), "unsafe_location",
        )
    for candidate in () if through_links else (root, *root.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if _is_link_or_reparse(candidate, info):
            raise _coded(
                ValueError("selected content store is inside a link or junction"), "unsafe_location",
            )
    return root


def _is_link_or_reparse(path: Path, info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or os.path.islink(path) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _absolute_destination_parent(path: str | Path, *, source: Path) -> Path:
    parent = Path(os.path.abspath(os.fspath(path)))
    if parent == source or source in parent.parents:
        raise _coded(
            ValueError("destination folder is inside the selected content store"), "destination",
        )
    for candidate in (parent, *parent.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError as exc:
            raise _coded(
                ValueError("destination folder does not exist"), "destination",
            ) from exc
        if _is_link_or_reparse(candidate, info):
            raise _coded(
                ValueError("destination folder is inside a link or junction"), "destination",
            )
        try:
            if os.path.samefile(candidate, source):
                raise _coded(
                    ValueError("destination folder is inside the selected content store"), "destination",
                )
        except OSError as exc:
            raise _coded(
                ValueError("destination folder could not be safely verified"), "destination",
            ) from exc
        if candidate == parent and not stat.S_ISDIR(info.st_mode):
            raise _coded(
                ValueError("destination folder is not a directory"), "destination",
            )
    return parent


def _validate_store_tree(root: Path, *, hash_files: bool) -> dict[str, tuple[str, str]]:
    """Reject unsafe entries and optionally describe every file for copy verification."""
    manifest: dict[str, tuple[str, str]] = {}

    def raise_walk_error(error: OSError) -> None:
        raise error

    for current, directories, files in os.walk(
        root, topdown=True, followlinks=False, onerror=raise_walk_error,
    ):
        current_path = Path(current)
        for name in directories:
            path = current_path / name
            info = path.lstat()
            if _is_link_or_reparse(path, info) or not stat.S_ISDIR(info.st_mode):
                raise _coded(
                    ValueError("selected content store contains an unsafe link or entry"),
                    "unsafe_location",
                )
            manifest[path.relative_to(root).as_posix()] = ("directory", "")
        for name in files:
            path = current_path / name
            info = path.lstat()
            if _is_link_or_reparse(path, info) or not stat.S_ISREG(info.st_mode):
                raise _coded(
                    ValueError("selected content store contains an unsafe link or entry"),
                    "unsafe_location",
                )
            digest = ""
            if hash_files:
                value = hashlib.sha256()
                with path.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        value.update(chunk)
                digest = value.hexdigest()
            manifest[path.relative_to(root).as_posix()] = ("file", digest)
    return manifest


def _reserve_archive_child(parent: Path, root: Path, schema_version: str) -> Path:
    base = parent / f"{root.name}.legacy-v{schema_version}-moved-{_utc_stamp()}"
    candidate = base
    suffix = 2
    while True:
        try:
            candidate.mkdir()
        except FileExistsError:
            candidate = base.with_name(f"{base.name}-{suffix}")
            suffix += 1
        else:
            return candidate


def _same_volume(source: Path, destination_parent: Path) -> bool:
    return source.stat().st_dev == destination_parent.stat().st_dev


def _force_to_disk(descriptor: int) -> None:
    try:
        import fcntl
        full_sync = fcntl.F_FULLFSYNC  # macOS: fsync alone stops at the drive's cache
    except (ImportError, AttributeError):
        os.fsync(descriptor)
        return
    try:
        fcntl.fcntl(descriptor, full_sync)
    except OSError:
        os.fsync(descriptor)  # some volumes do not know the stronger request


def _force_folder_to_disk(folder: Path) -> None:
    """Make the names in a folder durable; Windows cannot open a folder for this."""
    if os.name == "nt":
        return
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        _force_to_disk(descriptor)
    except OSError as exc:
        if exc.errno not in {errno.EINVAL, errno.ENOTSUP, errno.ENOSYS, errno.EBADF}:
            raise  # any other answer is a failure, not a missing feature
    finally:
        os.close(descriptor)


def _copy_failed(error: OSError) -> RuntimeError:
    # Not an OSError: copytree would collect it and go on with the other files.
    return _coded(
        RuntimeError(
            f"the copy could not be completed; the original was kept: {error}"
        ),
        "copy_failed", detail=str(error),
    )


def _copy_file_to_disk(source: str, destination: str) -> str:
    """Copy one file and wait until the disk holds it."""
    try:
        shutil.copy2(source, destination)
        mode = os.stat(destination).st_mode
        read_only = not mode & stat.S_IWRITE
        if read_only:  # Windows forces only a file opened for writing
            os.chmod(destination, mode | stat.S_IWRITE)
        with open(destination, "r+b") as handle:
            _force_to_disk(handle.fileno())
        if read_only:
            os.chmod(destination, mode)
    except OSError as exc:
        raise _copy_failed(exc) from exc
    return destination


def _copy_legacy_store(
    source: Path,
    destination: Path,
) -> None:
    before = _validate_store_tree(source, hash_files=True)
    # The original is deleted later: a power cut must find the copy whole on the disk.
    try:
        shutil.copytree(source, destination, copy_function=_copy_file_to_disk)
        for folder, _directories, _files in os.walk(destination):
            _force_folder_to_disk(Path(folder))
        _force_folder_to_disk(destination.parent)
        _force_folder_to_disk(destination.parent.parent)
    except OSError as exc:
        raise _copy_failed(exc) from exc
    after_source = _validate_store_tree(source, hash_files=True)
    after_destination = _validate_store_tree(destination, hash_files=True)
    if before != after_source or before != after_destination:
        raise _coded(
            ValueError("copied content store did not match the selected store"), "copy_mismatch",
        )


def _remove_reserved_archive(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise _coded(
            RuntimeError(f"incomplete destination is preserved at {path}"),
            "partial_copy", path=path,
        ) from exc


def _undamaged_reason(error: BaseException | None) -> tuple[str, str] | None:
    """Give the code and text of an error caused by a lock or an unreachable file, not by the store."""
    while error is not None:
        code = getattr(error, "sqlite_errorcode", None)
        primary = code & 0xFF if isinstance(code, int) else None
        if primary in _TRANSIENT_SQLITE_CODES:
            return (
                "in_use",
                "the Library is in use by another operation; try again in a moment",
            )
        if primary in _ACCESS_SQLITE_CODES or isinstance(error, OSError):
            return (
                "unreachable",
                "the Library files could not be read; check that their disk is "
                "connected and that you can open the folder, then try again",
            )
        error = error.__cause__
    return None


def _read_schema_version(path: Path) -> str:
    """Read the version before any check, so a newer store is recognized even if damaged."""
    uri = path.resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        connection.execute("PRAGMA query_only = ON")
        row = connection.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None or not isinstance(row[0], str):
            raise ValueError("content store schema version is unreadable")
        return row[0]
    except sqlite3.DatabaseError as exc:
        raise ValueError("content store is unreadable") from exc
    finally:
        connection.close()


def _require_integrity(path: Path) -> None:
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if connection.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("content store integrity check failed")
    except sqlite3.DatabaseError as exc:
        raise ValueError("content store is unreadable") from exc
    finally:
        connection.close()


def _newer_version_error(path: Path) -> ValueError:
    """Describe a store of a newer program, or raise if it cannot be read at this moment."""
    try:
        _require_integrity(path)
    except ValueError as exc:
        if _undamaged_reason(exc) is not None:
            raise
        return _coded(ValueError(
            "the Library was made by a newer version of the program and is damaged"
        ), "newer_version_damaged")
    return _coded(ValueError(
        "the Library was made by a newer version of the program; "
        "update the program to use it"
    ), "newer_version")


def _has_unknown_schema(path: Path) -> bool:
    """Return whether a store of this version holds tables or indexes it never creates.

    Damage removes them or makes them unreadable; an unknown or different one comes
    from another version of the program that kept the version number.
    """
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        found = content_store_connection._schema_signature(connection)
    finally:
        connection.close()
    expected = content_store_connection._expected_current_schema_signature()
    return not found.items() <= expected.items()


def _is_protected(environ: dict[str, str]) -> bool:
    return bool(str(environ.get("CITATION_VERIFIER_INTEGRITY_SOCKET") or "").strip())


def _opaque_recovery_signature(
    run_dir: str | None,
    root: Path,
    environ: dict[str, str],
) -> str | None:
    """Recognize a whole app-owned store without trusting its SQLite contents."""
    if _is_protected(environ):
        return None
    try:
        if _absolute_store_root(run_dir, environ) != root:
            return None
        root_info = root.lstat()
        if _is_link_or_reparse(root, root_info) or not stat.S_ISDIR(root_info.st_mode):
            return None

        database = root / content_store.DB_FILENAME
        try:
            database_info = database.lstat()
        except FileNotFoundError:
            database_missing = True
            header = b""
        else:
            database_missing = False
            if _is_link_or_reparse(database, database_info) or not stat.S_ISREG(database_info.st_mode):
                return None
            with database.open("rb") as handle:
                header = handle.read(16)
                if header != b"SQLite format 3\x00":
                    return None

        allowed_files = {
            content_store.DB_FILENAME,
            *(
                f"{content_store.DB_FILENAME}{suffix}"
                for suffix in ("-wal", "-shm", "-journal")
            ),
            ".content-store-bootstrap.lock",
            *content_store._DOCUMENTED_CATALOG_SIBLING_FILES,
        }
        allowed_dirs = {
            content_store._EXTERNAL_CACHE_SUBDIR,
            content_store.USER_LIBRARY_SUBDIR,
            content_store.PARSED_CACHE_SUBDIR,
            content_store.QUARANTINE_SUBDIR,
            *content_store._DOCUMENTED_CATALOG_SIBLING_DIRS,
        }
        try:
            from core.fetch.transport.host_backoff_store import FILENAME as host_backoff_filename
        except ImportError:
            host_backoff_filename = "host_backoff.sqlite"
        allowed_files.update({
            host_backoff_filename,
            *(
                f"{host_backoff_filename}{suffix}"
                for suffix in ("-wal", "-shm", "-journal")
            ),
        })
        user_data_dirs = {
            content_store.USER_LIBRARY_SUBDIR,
            content_store.PARSED_CACHE_SUBDIR,
            content_store.QUARANTINE_SUBDIR,
        }
        has_documented_user_data = False
        for entry in root.iterdir():
            info = entry.lstat()
            if _is_link_or_reparse(entry, info):
                return None
            if entry.name in allowed_dirs:
                if not stat.S_ISDIR(info.st_mode):
                    return None
                if entry.name in user_data_dirs:
                    has_documented_user_data = True
            elif entry.name in allowed_files:
                if not stat.S_ISREG(info.st_mode):
                    return None
            else:
                return None
        if database_missing:
            if not has_documented_user_data:
                return None
            try:
                database.lstat()
            except FileNotFoundError:
                pass
            else:
                return None

        records: list[tuple[str, int, int, int, int, int]] = [(
            ".", root_info.st_mode, root_info.st_dev, root_info.st_ino,
            root_info.st_size, root_info.st_mtime_ns,
        )]

        shared_memory = root / f"{content_store.DB_FILENAME}-shm"

        def raise_walk_error(error: OSError) -> None:
            raise error

        for current, directories, files in os.walk(
            root, topdown=True, followlinks=False, onerror=raise_walk_error,
        ):
            current_path = Path(current)
            for name in directories:
                path = current_path / name
                info = path.lstat()
                if _is_link_or_reparse(path, info):
                    return None
                if not stat.S_ISDIR(info.st_mode):
                    return None
                records.append((
                    path.relative_to(root).as_posix(), info.st_mode,
                    info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
                ))
            for name in files:
                path = current_path / name
                info = path.lstat()
                if _is_link_or_reparse(path, info) or not stat.S_ISREG(info.st_mode):
                    return None
                # SQLite rewrites this index of the journal, which holds no data,
                # each time the store is inspected: only its identity counts.
                rewritten = path == shared_memory
                records.append((
                    path.relative_to(root).as_posix(), info.st_mode,
                    info.st_dev, info.st_ino,
                    0 if rewritten else info.st_size,
                    0 if rewritten else info.st_mtime_ns,
                ))
        digest = hashlib.sha256()
        for record in sorted(records):
            digest.update(repr(record).encode("utf-8", "surrogatepass"))
            digest.update(b"\0")
        digest.update(
            b"missing-content-store-database-v1\0"
            if database_missing else b"sqlite-content-store-header-v1\0"
        )
        digest.update(header)
        return digest.hexdigest()
    except (OSError, sqlite3.DatabaseError, ValueError):
        return None


def _same_recovery_status(left: LibraryStoreStatus, right: LibraryStoreStatus) -> bool:
    if (
        left.state != right.state
        or left.root != right.root
        or left.schema_version != right.schema_version
    ):
        return False
    if right.state == "blocked":
        return (
            left._opaque_recovery
            and right._opaque_recovery
            and left._recovery_signature == right._recovery_signature
        )
    return right.state == "legacy"


def _revalidate_recovery_status(
    run_dir: str | None,
    environ: dict[str, str],
    expected: LibraryStoreStatus,
) -> None:
    latest = inspect_library_store(run_dir, environ=environ)
    if not _same_recovery_status(expected, latest):
        # A store that can still be recovered was refused only because it changed.
        code = None if latest._opaque_recovery else latest.reason_code
        raise _coded(
            ValueError("selected store is no longer eligible for recovery"),
            code or "changed", **latest.reason_params,
        )


def _has_unowned_store_entries(root: Path) -> bool:
    allowed_files = {
        ".content-store-bootstrap.lock",
        *content_store._DOCUMENTED_CATALOG_SIBLING_FILES,
    }
    allowed_dirs = {
        content_store._EXTERNAL_CACHE_SUBDIR,
        *content_store._DOCUMENTED_CATALOG_SIBLING_DIRS,
    }
    return any(
        entry.name not in allowed_files
        and entry.name not in allowed_dirs
        for entry in root.iterdir()
    )


def inspect_library_store(
    run_dir: str | None = None,
    *,
    environ: dict[str, str] | None = None,
) -> LibraryStoreStatus:
    """Classify the effective store without creating or modifying it."""
    values = os.environ if environ is None else environ
    status = _status_through_links(run_dir, values)
    if status.state == "blocked" and status.reason_code not in {"in_use", "unreachable"}:
        # A store another program is writing now is not a damaged one.
        if content_store_connection.store_being_created(status.root):
            return LibraryStoreStatus(
                "blocked", status.root, status.schema_version,
                "the Library is in use by another operation; try again in a moment",
                reason_code="in_use",
            )
        status = _status_through_links(run_dir, values)  # its creation may have just ended
    if status.state not in {"fresh", "current"} and status.reason_code not in {
        "in_use", "unreachable", "newer_version", "unknown_contents", "protected",  # never moved
    }:
        try:  # what is reached through a link is used, never moved or deleted
            _absolute_store_root(run_dir, values)
        except (OSError, ValueError) as exc:
            code, reason = _undamaged_reason(exc) or (getattr(exc, "reason_code", None), str(exc))
            return LibraryStoreStatus("blocked", Path("."), None, reason, reason_code=code)
    return status


def _status_through_links(run_dir: str | None, values: dict[str, str]) -> LibraryStoreStatus:
    version = None
    try:
        root = _absolute_store_root(run_dir, values, through_links=True)
        if not root.exists():
            return LibraryStoreStatus("fresh", root)
        if not root.is_dir():
            raise ValueError("selected content store root is not a directory")
        database = root / content_store.DB_FILENAME
        if not database.exists():
            if _has_unowned_store_entries(root):
                raise ValueError("content store database is missing")
            return LibraryStoreStatus("fresh", root)
        if not database.is_file() or database.is_symlink():
            raise ValueError("content store database is not a regular file")
        version = _read_schema_version(database)
        if (
            version.isascii() and version.isdecimal()
            and int(version) > content_store.SCHEMA_VERSION
        ):
            raise _newer_version_error(database)
        current = version == str(content_store.SCHEMA_VERSION)
        if current and _has_unknown_schema(database):
            raise _coded(_OtherProgramStore(
                "the Library holds data that this version of the program does not "
                "know; open it with the version that made it"
            ), "unknown_contents")
        _require_integrity(database)
        if current:
            content_store_connection._inspect_existing_store_once(str(database))
            return LibraryStoreStatus("current", root, version)
        if not version.isascii() or not version.isdecimal() or int(version) < 1:
            raise ValueError("content store schema version is unknown")
        if int(version) >= content_store.SCHEMA_VERSION:
            # The current number in another spelling ("09"): no program writes it.
            raise ValueError("content store schema version is newer or unsupported")
        connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        try:
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("legacy content store foreign key check failed")
        finally:
            connection.close()
        if _is_protected(values):
            raise _coded(
                ValueError("protected stores require their integrity authority"), "protected",
            )
        return LibraryStoreStatus("legacy", root, version)
    except (OSError, sqlite3.DatabaseError, ValueError) as exc:
        root = locals().get("root", Path("."))
        code, reason = _undamaged_reason(exc) or (
            getattr(exc, "reason_code", None), str(exc),
        )
        if code in {"in_use", "unreachable"} or isinstance(exc, _OtherProgramStore):
            # Only a store known to be damaged may be moved or deleted.
            return LibraryStoreStatus("blocked", root, version, reason, reason_code=code)
        signature = _opaque_recovery_signature(run_dir, root, values)
        if code is None and signature is None:
            code = "protected" if _is_protected(values) else "damaged"
        return LibraryStoreStatus(
            "blocked", root, version, str(exc),
            _opaque_recovery=signature is not None,
            _recovery_signature=signature,
            reason_code=code,
            reason_params={"path": root} if code == "damaged" else {},
        )


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _unique_sibling(root: Path, label: str) -> Path:
    base = root.with_name(f"{root.name}.legacy-{label}-{_utc_stamp()}")
    candidate = base
    suffix = 2
    while os.path.lexists(candidate):
        candidate = base.with_name(f"{base.name}-{suffix}")
        suffix += 1
    return candidate


def recover_legacy_library_store(
    run_dir: str | None,
    action: Literal["backup", "delete", "move"],
    *,
    environ: dict[str, str] | None = None,
    expected: LibraryStoreStatus | None = None,
    destination_parent: str | Path | None = None,
) -> Path | None:
    """Back up, move, or explicitly delete one selected legacy store."""
    values = os.environ if environ is None else environ
    status = inspect_library_store(run_dir, environ=values)
    opaque_recovery = status.state == "blocked" and status._opaque_recovery
    if status.state != "legacy" and not opaque_recovery:
        raise _coded(ValueError(
            "selected store is no longer an eligible legacy store"
            + (f": {status.reason}" if status.reason else "")
        ), status.reason_code or "changed", **status.reason_params)
    if opaque_recovery and expected is None:
        raise ValueError("opaque recovery requires confirmation of the inspected store")
    if expected is not None and not _same_recovery_status(expected, status):
        raise _coded(
            ValueError("selected content store changed after the recovery choice appeared"),
            "changed",
        )
    if action not in {"backup", "delete", "move"}:
        raise ValueError("unsupported legacy library recovery action")
    if opaque_recovery and action == "backup":
        raise ValueError("unreadable stores can only be explicitly moved or deleted")
    selected_destination = None
    if action == "move":
        if destination_parent is None:
            raise ValueError("a destination folder is required to move the library")
        selected_destination = _absolute_destination_parent(
            destination_parent, source=status.root,
        )
    elif destination_parent is not None:
        raise ValueError("a destination folder is only valid for a move")

    root = _absolute_store_root(run_dir, values)
    if root != status.root or not root.is_dir():
        raise _coded(
            ValueError("selected content store path changed during recovery"), "changed",
        )
    # Recheck eligibility and the selected store signature immediately before mutation.
    _revalidate_recovery_status(run_dir, values, status)

    if action == "move":
        if selected_destination is None:
            raise ValueError("a destination folder is required to move the library")
        destination = _absolute_destination_parent(selected_destination, source=root)
        if destination != selected_destination:
            raise _coded(
                ValueError("destination folder changed during recovery"), "destination",
            )
        archive = _reserve_archive_child(destination, root, status.schema_version or "unknown")
        archived_store = archive / root.name
        moved_source = False
        staged_source: Path | None = None
        try:
            same_volume = _same_volume(root, destination)
            if os.path.lexists(archived_store):
                raise FileExistsError(archived_store)
            if same_volume:
                _validate_store_tree(root, hash_files=False)
                _revalidate_recovery_status(run_dir, values, status)
                _absolute_destination_parent(destination, source=root)
                root.rename(archived_store)
                moved_source = True
            else:
                _copy_legacy_store(root, archived_store)
                _revalidate_recovery_status(run_dir, values, status)
                if _absolute_destination_parent(destination, source=root) != destination:
                    raise _coded(
                        ValueError("destination folder changed during recovery"), "destination",
                    )
                staged_source = _unique_sibling(
                    root, f"v{status.schema_version or 'unknown'}-move-source",
                )
                root.rename(staged_source)
                moved_source = True
            try:
                content_store.preflight(run_dir, environ=values)
            except Exception as exc:
                if moved_source and not os.path.lexists(root):
                    restore_from = staged_source if staged_source is not None else archived_store
                    try:
                        restore_from.rename(root)
                    except OSError as restore_error:
                        raise _coded(RuntimeError(
                            f"new library setup failed; the original store is preserved at "
                            f"{restore_from} and the verified move archive is at {archive}"
                        ), "setup_failed", original=restore_from) from restore_error
                    if staged_source is None:
                        archive.rmdir()
                elif moved_source:
                    restore_from = staged_source if staged_source is not None else archived_store
                    raise _coded(RuntimeError(
                        f"new library setup failed; the original store is preserved at "
                        f"{restore_from} and the verified move archive is at {archive}; "
                        f"the new store at {root} was left untouched"
                    ), "setup_failed", original=restore_from) from exc
                raise
            if staged_source is not None:
                try:
                    shutil.rmtree(staged_source)
                except OSError as exc:
                    raise _coded(RuntimeError(
                        f"the verified library move is at {archive}; original cleanup "
                        f"is incomplete at {staged_source}"
                    ), "cleanup_incomplete", archive=archive, original=staged_source) from exc
            return archive
        except Exception:
            # A rename can report an error after moving: the archive is then the only copy.
            if not moved_source and os.path.lexists(root):
                _remove_reserved_archive(archive)
            raise

    if action == "backup":
        _revalidate_recovery_status(run_dir, values, status)
        backup = _unique_sibling(root, f"v{status.schema_version}-backup")
        root.rename(backup)
        content_store.preflight(run_dir, environ=values)
        return backup

    _revalidate_recovery_status(run_dir, values, status)
    staged = _unique_sibling(root, f"v{status.schema_version or 'unknown'}-delete")
    root.rename(staged)
    try:
        shutil.rmtree(staged)
    except OSError as exc:
        raise _coded(RuntimeError(
            f"legacy store deletion failed; remaining files are preserved at {staged}"
        ), "delete_incomplete", path=staged) from exc
    content_store.preflight(run_dir, environ=values)
    return None
