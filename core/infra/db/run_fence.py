# core/infra/db/run_fence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Stop a driver that lost its run from writing to it.

A driver whose session went stale can be replaced and still be alive (a long
sleep, a run directory shared with another computer). From then on the run
belongs to the new driver. Every connection to a run database therefore checks,
as the last statement before a commit, that the session of this process is
still the active one. SQLite allows one writer at a time, so nobody can take
the run over between that check and the commit.

Only a process that called `own` is checked. The desktop app, task answers and
corrections hold no driver session and write as they always did.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import sqlite3

from core.shared.filesystem_paths import logical_path


_LIVE_SESSION_SQL = (
    "SELECT 1 FROM main.run_sessions "
    "WHERE session_id = ? AND status = 'active' AND ended_at IS NULL"
)


class RunTakenOver(RuntimeError):
    """This process no longer owns the run and must write nothing more to it."""

    def __init__(self) -> None:
        super().__init__("another process has taken over this run")


@dataclass
class _Ownership:
    session_id: str
    lost: bool = False
    # Set while the owner closes its own session: the commit that ends it must
    # not be refused because the session is no longer active.
    ending: bool = False


# Shared by all threads of the process: worker threads write for the driver.
_OWNED: dict[str, _Ownership] = {}


def run_key(run_dir: str | os.PathLike[str]) -> str:
    """The one spelling of a run directory, through links, case and prefixes.

    Two spellings of one directory would silently turn the check off.
    """
    return os.path.normcase(str(logical_path(run_dir)))


def own(run_dir: str, session_id: str) -> None:
    """Record that this process drives the run with this session."""
    _OWNED[run_key(run_dir)] = _Ownership(session_id)


def disown(run_dir: str) -> None:
    """Forget the session, after it was closed or before a new claim."""
    _OWNED.pop(run_key(run_dir), None)


def owned_session(run_dir: str) -> str | None:
    owner = _OWNED.get(run_key(run_dir)) if _OWNED else None
    return None if owner is None else owner.session_id


def is_lost(run_dir: str) -> bool:
    """Whether this process drove the run and another one has taken it over."""
    owner = _OWNED.get(run_key(run_dir)) if _OWNED else None
    return owner is not None and owner.lost


def mark_lost(run_dir: str, session_id: str) -> None:
    """Record that `session_id` is closed; final until this process claims again."""
    owner = _OWNED.get(run_key(run_dir)) if _OWNED else None
    if owner is not None and owner.session_id == session_id and not owner.ending:
        owner.lost = True


def set_ending(run_dir: str, session_id: str, ending: bool) -> None:
    owner = _OWNED.get(run_key(run_dir)) if _OWNED else None
    if owner is not None and owner.session_id == session_id:
        owner.ending = ending


def require_owner(run_dir: str) -> None:
    """Raise `RunTakenOver` when this process drove the run and lost it."""
    owner = _OWNED.get(run_key(run_dir)) if _OWNED else None
    if owner is None:
        return
    if not owner.lost and not owner.ending:
        from core.infra.db.connection import connect_readonly, db_path

        connection = connect_readonly(db_path(run_dir))
        try:
            _check(connection, owner)
        finally:
            connection.close()
    if owner.lost:
        raise RunTakenOver


def _check(connection: sqlite3.Connection, owner: _Ownership) -> None:
    row = sqlite3.Connection.cursor(connection).execute(
        _LIVE_SESSION_SQL, (owner.session_id,)
    ).fetchone()
    if row is None and not owner.ending:
        owner.lost = True


class RunConnection(sqlite3.Connection):
    """A writable connection to a run database that commits only for its owner.

    The check runs in `commit` and at the end of a `with connection` block, so a
    write must go through one of them. SQL that commits by itself is not used on
    run connections; tests/test_run_fencing.py forbids it.
    """

    # Set by the functions that open a run database.
    run_dir: str | None = None
    _key: str | None = None

    def _owner(self) -> _Ownership | None:
        if not _OWNED or self.run_dir is None:
            return None
        if self._key is None:
            self._key = run_key(self.run_dir)
        return _OWNED.get(self._key)

    def _refuse_if_known_lost(self) -> None:
        owner = self._owner()
        if owner is not None and owner.lost:
            raise RunTakenOver

    # Once lost, the phase that is running stops at its next statement. The
    # inherited `execute*` methods do not go through an overridden `cursor`.
    def cursor(self, *args, **kwargs):
        self._refuse_if_known_lost()
        return super().cursor(*args, **kwargs)

    def execute(self, *args):
        self._refuse_if_known_lost()
        return super().execute(*args)

    def executemany(self, *args):
        self._refuse_if_known_lost()
        return super().executemany(*args)

    def executescript(self, *args):
        self._refuse_if_known_lost()
        return super().executescript(*args)

    def _refuse_if_lost(self) -> None:
        owner = self._owner()
        if owner is None or not self.in_transaction:
            return
        try:
            if not owner.lost:
                _check(self, owner)
            if owner.lost:
                raise RunTakenOver
        except BaseException:
            self.rollback()
            raise

    def commit(self) -> None:
        self._refuse_if_lost()
        super().commit()

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:  # the inherited method does not call `commit`
            self._refuse_if_lost()
        return super().__exit__(exc_type, exc, traceback)
