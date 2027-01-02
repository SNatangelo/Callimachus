# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable local queue for browser captures and explicit operator decisions."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from core.app.browser_capture.schema import (
    BIB_TEXT_FIELDS,
    BUSY_TIMEOUT_SECONDS,
    ensure_schema,
    use_wal,
)
from core.shared.filesystem_paths import logical_path


class _ClosingConnection(sqlite3.Connection):
    """Close the SQLite handle after its transaction context completes."""

    def __exit__(self, exc_type, exc_value, traceback):
        # sqlite3.Connection.__exit__ commits or rolls back but does not close.
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


CHUNK_BYTES = 256 * 1024
MAX_CAPTURE_BYTES = 100 * 1024 * 1024
MAX_NATIVE_MESSAGE_BYTES = 1024 * 1024
GUIDED_SESSION_LEASE_SECONDS = 6.0
GUIDED_EXTENSION_LINK_SECONDS = 45.0
GUIDED_EXTENSION_LINK_MAX_OWNERS = 64
GUIDED_EXTENSION_LINK_MAX_BYTES = 1024 * 1024
GUIDED_EXTENSION_LINK_MAX_RUN_DIR_CHARS = 4096

_GUIDED_EXTENSION_LINK_RECEIPT_FIELDS = frozenset({
    "session_id", "run_dir", "observed_at", "native_origin", "owner_token",
})

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def utc_now_precise() -> str:
    """Return a UTC timestamp precise enough to order separate browser opens."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _delete_active_handoff_for_request(
    connection: sqlite3.Connection, request_id: str,
) -> None:
    connection.execute(
        "DELETE FROM active_capture_handoff WHERE singleton=1 AND active_request_id=?",
        (request_id,),
    )


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        pass


def _has_filesystem_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    try:
        return bool(is_junction()) if callable(is_junction) else False
    except OSError:
        return True


def _reject_link_components(path: Path) -> None:
    absolute = Path(os.path.abspath(path))
    for component in (absolute, *absolute.parents):
        if _has_filesystem_link(component):
            raise ValueError("browser capture managed path cannot contain a symbolic link or junction")


class CaptureStore:
    """Store protocol state under one managed application-data root.

    Capture bodies remain individual files. All queue state and editable catalog
    fields use typed columns; the database contains no serialized payload blobs.
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = logical_path(Path(root).expanduser())  # follow the user's link once
        self.directory = self.root / "browser_capture"
        self.files_dir = self.directory / "files"
        self.uploads_dir = self.directory / "uploads"
        self.handoffs_dir = self.directory / "guided_handoffs"
        self.guided_session_file = self.directory / "active_guided_session.json"
        self.guided_extension_link_file = self.directory / "guided_extension_link.json"
        self.database = self.directory / "queue.sqlite3"

    def prepare(self) -> None:
        _reject_link_components(self.root)
        for directory in (self.directory, self.files_dir, self.uploads_dir, self.handoffs_dir):
            directory.mkdir(parents=True, exist_ok=True)
            _reject_link_components(directory)
            if os.name != "nt":
                try:
                    directory.chmod(0o700)
                except OSError:
                    pass
        if _has_filesystem_link(self.database):
            raise ValueError("browser capture database cannot be a symlink")
        with self.connect() as connection:
            ensure_schema(connection)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database, timeout=BUSY_TIMEOUT_SECONDS, factory=_ClosingConnection,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=15000")
            use_wal(connection)
        except BaseException:
            connection.close()
            raise
        return connection

    def new_request_id(self) -> str:
        return str(uuid.uuid4())

    def new_capture_id(self) -> str:
        return str(uuid.uuid4())

    @staticmethod
    def row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return None if row is None else dict(row)

    def mark_seen(self) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO extension_state(singleton,last_seen) VALUES(1,?) "
                "ON CONFLICT(singleton) DO UPDATE SET last_seen=excluded.last_seen",
                (now,),
            )

    def last_seen(self) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT last_seen FROM extension_state WHERE singleton=1"
            ).fetchone()
        return None if row is None else str(row["last_seen"])

    def record_guided_extension_link(
        self, *, session_id: str, run_dir: str | os.PathLike[str],
        observed_at: str, native_origin: str, owner_token: str,
    ) -> None:
        try:
            if str(uuid.UUID(session_id)) != session_id:
                raise ValueError
            normalized_run_dir = str(logical_path(Path(run_dir).expanduser()))
            observed = datetime.fromisoformat(observed_at)
            if observed.tzinfo is None or len(normalized_run_dir) > GUIDED_EXTENSION_LINK_MAX_RUN_DIR_CHARS:
                raise ValueError
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("guided extension link receipt fields are invalid") from exc
        if (
            not isinstance(native_origin, str) or not native_origin
            or len(native_origin) > 256 or "\n" in native_origin or "\r" in native_origin
            or not isinstance(owner_token, str)
            or re.fullmatch(r"[0-9a-f]{32}", owner_token) is None
        ):
            raise ValueError("guided extension link receipt fields are invalid")
        receipt = {
            "session_id": session_id,
            "run_dir": normalized_run_dir,
            "observed_at": observed_at,
            "native_origin": native_origin,
            "owner_token": owner_token,
        }
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            now = datetime.now(timezone.utc)
            receipts = [
                current for current in self.guided_extension_links()
                if current["owner_token"] != owner_token
                and self._guided_extension_link_is_fresh(current, now)
            ]
            if len(receipts) >= GUIDED_EXTENSION_LINK_MAX_OWNERS:
                raise ValueError("too many active Guided Fetch extension connections")
            receipts.append(receipt)
            aggregate = {"receipts": receipts}
            encoded = json.dumps(
                aggregate, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")
            if len(encoded) + 1 > GUIDED_EXTENSION_LINK_MAX_BYTES:
                raise ValueError("guided extension link aggregate exceeds its size limit")
            self._write_managed_json(self.guided_extension_link_file, aggregate)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _guided_extension_link_is_fresh(
        receipt: dict[str, str], now: datetime | None = None,
    ) -> bool:
        try:
            observed = datetime.fromisoformat(receipt["observed_at"])
            if observed.tzinfo is None:
                return False
            current = now or datetime.now(timezone.utc)
            age = (current - observed.astimezone(timezone.utc)).total_seconds()
            return 0 <= age <= GUIDED_EXTENSION_LINK_SECONDS
        except (KeyError, ValueError, TypeError):
            return False

    @staticmethod
    def _validated_guided_extension_link_receipt(value: Any) -> dict[str, str] | None:
        if not isinstance(value, dict) or set(value) != _GUIDED_EXTENSION_LINK_RECEIPT_FIELDS:
            return None
        session_id = value.get("session_id")
        run_dir = value.get("run_dir")
        observed_at = value.get("observed_at")
        native_origin = value.get("native_origin")
        owner_token = value.get("owner_token")
        try:
            if (
                not isinstance(session_id, str) or str(uuid.UUID(session_id)) != session_id
                or not isinstance(run_dir, str) or not Path(run_dir).is_absolute()
                or len(run_dir) > GUIDED_EXTENSION_LINK_MAX_RUN_DIR_CHARS
                or str(logical_path(Path(run_dir).expanduser())) != run_dir
                or not isinstance(observed_at, str)
                or datetime.fromisoformat(observed_at).tzinfo is None
            ):
                return None
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
            return None
        if (
            not isinstance(native_origin, str) or not native_origin
            or len(native_origin) > 256 or "\n" in native_origin or "\r" in native_origin
            or not isinstance(owner_token, str)
            or re.fullmatch(r"[0-9a-f]{32}", owner_token) is None
        ):
            return None
        return {
            "session_id": session_id,
            "run_dir": run_dir,
            "observed_at": observed_at,
            "native_origin": native_origin,
            "owner_token": owner_token,
        }

    def guided_extension_links(self) -> list[dict[str, str]]:
        path = self.guided_extension_link_file
        try:
            _reject_link_components(path)
            if _has_filesystem_link(path) or not path.is_file():
                return []
            with path.open("rb") as handle:
                raw = handle.read(GUIDED_EXTENSION_LINK_MAX_BYTES + 1)
            if len(raw) > GUIDED_EXTENSION_LINK_MAX_BYTES:
                return []
            value = json.loads(raw.decode("utf-8"))
            if not isinstance(value, dict) or set(value) != {"receipts"}:
                return []
            entries = value.get("receipts")
            if (
                not isinstance(entries, list)
                or len(entries) > GUIDED_EXTENSION_LINK_MAX_OWNERS
            ):
                return []
            receipts: list[dict[str, str]] = []
            owners: set[str] = set()
            for entry in entries:
                receipt = self._validated_guided_extension_link_receipt(entry)
                if receipt is None or receipt["owner_token"] in owners:
                    return []
                owners.add(receipt["owner_token"])
                receipts.append(receipt)
            return receipts
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError, json.JSONDecodeError):
            return []

    def clear_guided_extension_link_for_owner(self, owner_token: str) -> bool:
        """Remove one owner's receipt."""
        if (
            not isinstance(owner_token, str)
            or re.fullmatch(r"[0-9a-f]{32}", owner_token) is None
        ):
            return False
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            receipts = self.guided_extension_links()
            remaining = [
                receipt for receipt in receipts
                if receipt["owner_token"] != owner_token
            ]
            if len(remaining) == len(receipts):
                connection.rollback()
                return False
            _reject_link_components(self.guided_extension_link_file)
            if _has_filesystem_link(self.guided_extension_link_file):
                connection.rollback()
                return False
            if remaining:
                self._write_managed_json(
                    self.guided_extension_link_file, {"receipts": remaining},
                )
            else:
                try:
                    self.guided_extension_link_file.unlink()
                except FileNotFoundError:
                    connection.rollback()
                    return False
                _sync_directory(self.directory)
            connection.commit()
            return True
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def activate_request(
        self, request_id: str, activation_token: str, activated_at: str,
        navigation_url: str | None = None,
        *, record_guided_handoff: bool = True,
    ) -> None:
        receipt = {
            "active_request_id": request_id,
            "activation_token": activation_token,
            "activated_at": activated_at,
        }
        if navigation_url is not None:
            receipt["navigation_url"] = navigation_url
        if record_guided_handoff:
            # One live launch per request: an earlier receipt for the same
            # request and URL makes the extension's tab claim ambiguous, so a
            # reopened browser would fall back to the Library.
            self.clear_guided_handoffs_for_request(request_id)
            receipt_path = self.handoffs_dir / f"{activation_token}.json"
            self._write_managed_json(receipt_path, receipt, replace=False)
        try:
            with self.connect() as connection:
                exists = connection.execute(
                    "SELECT 1 FROM capture_requests WHERE request_id=?", (request_id,),
                ).fetchone()
                if exists is None:
                    raise ValueError("browser capture request is missing")
                connection.execute(
                    "INSERT INTO active_capture_handoff(singleton,active_request_id,activation_token,activated_at) "
                    "VALUES(1,?,?,?) ON CONFLICT(singleton) DO UPDATE SET "
                    "active_request_id=excluded.active_request_id,activation_token=excluded.activation_token,"
                    "activated_at=excluded.activated_at",
                    (request_id, activation_token, activated_at),
                )
        except BaseException:
            if record_guided_handoff:
                self.clear_guided_handoff(activation_token)
            raise

    def guided_handoffs(self) -> list[dict[str, Any]]:
        """Read atomic per-open receipts without following managed-path links."""
        try:
            _reject_link_components(self.handoffs_dir)
        except ValueError:
            return []
        if not self.handoffs_dir.is_dir():
            return []
        receipts: list[dict[str, Any]] = []
        for path in sorted(self.handoffs_dir.glob("*.json"), key=lambda item: item.name):
            try:
                if _has_filesystem_link(path) or not path.is_file():
                    continue
                with path.open("r", encoding="utf-8") as handle:
                    value = json.load(handle)
                if not isinstance(value, dict):
                    continue
                request_id = value.get("active_request_id")
                token = value.get("activation_token")
                activated_at = value.get("activated_at")
                if (
                    not isinstance(request_id, str)
                    or not isinstance(token, str)
                    or path.stem != token
                    or not isinstance(activated_at, str)
                ):
                    continue
                try:
                    if str(uuid.UUID(request_id)) != request_id or str(uuid.UUID(token)) != token:
                        continue
                    datetime.fromisoformat(activated_at)
                except (ValueError, TypeError):
                    continue
                receipt = {
                    "active_request_id": request_id,
                    "activation_token": token,
                    "activated_at": activated_at,
                }
                navigation_url = value.get("navigation_url")
                if isinstance(navigation_url, str) and len(navigation_url) <= 8192:
                    receipt["navigation_url"] = navigation_url
                receipts.append(receipt)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                continue
        receipts.sort(key=lambda item: (item["activated_at"], item["activation_token"]))
        return receipts

    def clear_guided_handoff(self, activation_token: str) -> None:
        try:
            if str(uuid.UUID(activation_token)) != activation_token:
                return
        except (ValueError, TypeError):
            return
        path = self.handoffs_dir / f"{activation_token}.json"
        try:
            _reject_link_components(path)
        except ValueError:
            return
        try:
            path.unlink()
        except FileNotFoundError:
            return
        _sync_directory(self.handoffs_dir)

    def clear_guided_handoffs_for_request(self, request_id: str) -> None:
        for receipt in self.guided_handoffs():
            if receipt["active_request_id"] == request_id:
                self.clear_guided_handoff(receipt["activation_token"])

    def refresh_active_guided_session(
        self, session_id: str, run_dir: str | os.PathLike[str],
    ) -> bool:
        """Refresh the sole live desktop Guided Fetch session lease."""
        try:
            if str(uuid.UUID(session_id)) != session_id:
                return False
        except (ValueError, TypeError):
            return False
        normalized_run_dir = str(Path(run_dir).expanduser().resolve())
        now = utc_now_precise()
        current = self._read_guided_session_lease()
        if current is not None and self._guided_lease_is_live(current):
            if current["session_id"] != session_id or current["run_dir"] != normalized_run_dir:
                return False
        self._write_managed_json(self.guided_session_file, {
            "session_id": session_id,
            "run_dir": normalized_run_dir,
            "heartbeat_at": now,
        })
        return True

    def active_guided_session(self) -> dict[str, str] | None:
        value = self._read_guided_session_lease()
        if value is None or not self._guided_lease_is_live(value):
            return None
        return value

    def clear_active_guided_session(self, session_id: str) -> None:
        value = self._read_guided_session_lease()
        if value is None or value.get("session_id") != session_id:
            return
        try:
            _reject_link_components(self.guided_session_file)
        except ValueError:
            return
        try:
            self.guided_session_file.unlink()
        except FileNotFoundError:
            return
        _sync_directory(self.directory)

    def _read_guided_session_lease(self) -> dict[str, str] | None:
        path = self.guided_session_file
        try:
            _reject_link_components(path)
        except ValueError:
            return None
        if not path.is_file():
            return None
        try:
            with path.open("r", encoding="utf-8") as handle:
                value = json.load(handle)
            session_id = value.get("session_id") if isinstance(value, dict) else None
            run_dir = value.get("run_dir") if isinstance(value, dict) else None
            heartbeat_at = value.get("heartbeat_at") if isinstance(value, dict) else None
            if not all(isinstance(item, str) and item for item in (session_id, run_dir, heartbeat_at)):
                return None
            if str(uuid.UUID(session_id)) != session_id:
                return None
            datetime.fromisoformat(heartbeat_at)
            if not Path(run_dir).is_absolute():
                return None
            return {"session_id": session_id, "run_dir": run_dir, "heartbeat_at": heartbeat_at}
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None

    @staticmethod
    def _guided_lease_is_live(value: dict[str, str]) -> bool:
        try:
            heartbeat = datetime.fromisoformat(value["heartbeat_at"])
            if heartbeat.tzinfo is None:
                heartbeat = heartbeat.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - heartbeat.astimezone(timezone.utc)).total_seconds()
            return 0 <= age <= GUIDED_SESSION_LEASE_SECONDS
        except (KeyError, ValueError, TypeError):
            return False

    def _write_managed_json(
        self, path: Path, value: dict[str, Any], *, replace: bool = True,
    ) -> None:
        _reject_link_components(path)
        if _has_filesystem_link(path):
            raise ValueError("browser capture managed receipt cannot be a symlink")
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                if os.name != "nt":
                    os.chmod(temporary, 0o600)
                json.dump(value, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            _reject_link_components(temporary)
            if not replace and path.exists():
                raise FileExistsError(path)
            os.replace(temporary, path)
            _sync_directory(path.parent)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def active_request(self) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT active_request_id,activation_token,activated_at "
                "FROM active_capture_handoff WHERE singleton=1"
            ).fetchone()
        return None if row is None else dict(row)

    def clear_active_request(self, request_id: str, activation_token: str | None = None) -> None:
        with self.connect() as connection:
            if activation_token is None:
                _delete_active_handoff_for_request(connection, request_id)
            else:
                connection.execute(
                    "DELETE FROM active_capture_handoff WHERE singleton=1 "
                    "AND active_request_id=? AND activation_token=?",
                    (request_id, activation_token),
                )


__all__ = [
    "BIB_TEXT_FIELDS", "CHUNK_BYTES", "CaptureStore", "GUIDED_SESSION_LEASE_SECONDS",
    "MAX_CAPTURE_BYTES", "MAX_NATIVE_MESSAGE_BYTES", "utc_now", "utc_now_precise",
]
