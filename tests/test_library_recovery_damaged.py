# tests/test_library_recovery_damaged.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A damaged Library, or one of a newer program, can be moved or deleted, and no other."""
from __future__ import annotations

import errno
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

import core.app.library_recovery as recovery
from core.fetch.storage import content_store, content_store_connection

FILES = {
    "user_library/fulltext/original.pdf": b"original document",
    "parsed_cache/fulltext/article.txt": b"extracted text",
    "quarantine/kept.txt": b"kept aside",
    "external_cache/provider/item.bin": b"provider cache",
    "journal-authority/catalog.bin": b"journal catalog",
}


def _drop_index(connection):
    name = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL ORDER BY name"
    ).fetchone()[0]
    connection.execute(f'DROP INDEX "{name}"')


def _orphan_row(connection):
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute(
        "INSERT INTO work_aliases(alias_key, work_id, alias_scheme, created_at) "
        "VALUES('doi:10.1/x', 'missing', 'doi', '2026-12-20T00:00:00+00:00')"
    )


DAMAGE = {
    "missing index": _drop_index,
    "missing table": lambda connection: connection.execute("DROP TABLE parsed_text_extraction_flags"),
    "orphan row": _orphan_row,
}


class Store:
    """A Library in a temporary folder, as the program itself creates it (WAL mode)."""

    def __init__(self, folder: Path):
        self.environ = {content_store.ENV_STATE_DIR: str(folder / "state")}
        content_store.preflight(None, environ=self.environ)
        self.root = Path(content_store.storage_root(None, self.environ))
        assert self.root.is_relative_to(folder)
        self.database = self.root / content_store.DB_FILENAME
        for relative, contents in FILES.items():
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
        self.destination = folder / "destination"
        self.destination.mkdir()

    def change(self, action):
        connection = sqlite3.connect(self.database)
        try:
            action(connection)
            connection.commit()
        finally:
            connection.close()
        content_store_connection._VERIFIED_STORE_FILES.clear()  # as after a restart

    def set_version(self, version):
        self.change(lambda connection: connection.execute(
            "UPDATE meta SET value=? WHERE key='schema_version'", (version,),
        ))

    def corrupt_pages(self):
        """Overwrite everything after the first page, leaving the SQLite header."""
        self.change(lambda connection: connection.execute("PRAGMA wal_checkpoint(TRUNCATE)"))
        size = self.database.stat().st_size
        with self.database.open("r+b") as handle:
            handle.seek(4096)
            handle.write(b"\xa5" * (size - 4096))

    def inspect(self):
        return recovery.inspect_library_store(None, environ=self.environ)

    def recover(self, action, expected, **options):
        if action == "move":
            options.setdefault("destination_parent", self.destination)
        return recovery.recover_legacy_library_store(
            None, action, environ=self.environ, expected=expected, **options,
        )

    def tree(self, root=None):
        """Every file except what SQLite creates to read: its index and an empty journal."""
        root = root or self.root
        contents = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file() and not path.name.endswith("-shm")
        }
        if not contents.get(f"{content_store.DB_FILENAME}-wal"):
            contents.pop(f"{content_store.DB_FILENAME}-wal", None)
        return contents

    def assert_fresh_and_usable(self):
        content_store_connection._VERIFIED_STORE_FILES.clear()
        assert self.inspect().state == "current"
        content_store.preflight(None, environ=self.environ)
        assert not (self.root / "user_library").exists()
        assert not (self.root / "parsed_cache").exists()

    def assert_never_offered(self):
        status = self.inspect()
        before = self.tree()
        assert status._opaque_recovery is False
        for action in ("move", "delete"):
            with pytest.raises(ValueError, match="no longer an eligible legacy store"):
                self.recover(action, status)
        assert self.tree() == before
        assert list(self.destination.iterdir()) == []
        return status


@pytest.fixture
def store(tmp_path):
    content_store_connection._VERIFIED_STORE_FILES.clear()
    yield Store(tmp_path)
    content_store_connection._VERIFIED_STORE_FILES.clear()


@pytest.mark.parametrize("damage", [*DAMAGE, "overwritten pages"])
@pytest.mark.parametrize("action", ["move", "delete"])
def test_a_damaged_current_library_can_be_moved_or_deleted(store, damage, action):
    if damage in DAMAGE:
        store.change(DAMAGE[damage])
    else:
        store.corrupt_pages()
    status = store.inspect()
    assert status.state == "blocked"
    assert status._opaque_recovery is True
    before = store.tree()

    archive = store.recover(action, status)

    if action == "move":
        assert archive.parent == store.destination
        assert store.tree(archive / store.root.name) == before
    else:
        assert archive is None
        assert list(store.destination.iterdir()) == []
        assert [path.name for path in store.root.parent.iterdir()] == [store.root.name]
    store.assert_fresh_and_usable()


@pytest.mark.parametrize("same_volume", [True, False])
def test_a_move_keeps_the_journal_of_a_library_left_open_by_a_crash(store, same_volume, monkeypatch):
    connection = sqlite3.connect(store.database)
    connection.execute("PRAGMA wal_autocheckpoint = 0")
    _drop_index(connection)
    connection.commit()
    copies = store.root.parent / "crash"
    copies.mkdir()
    for path in store.root.glob(f"{content_store.DB_FILENAME}*"):
        shutil.copyfile(path, copies / path.name)
    connection.close()
    for path in copies.iterdir():
        os.replace(path, store.root / path.name)
    copies.rmdir()
    content_store_connection._VERIFIED_STORE_FILES.clear()
    journal = f"{content_store.DB_FILENAME}-wal"
    assert (store.root / journal).stat().st_size > 0
    monkeypatch.setattr(recovery, "_same_volume", lambda *_args: same_volume)

    status = store.inspect()
    before = store.tree()
    assert before[journal]
    archive = store.recover("move", status)

    assert store.tree(archive / store.root.name) == before
    store.assert_fresh_and_usable()


def test_a_damaged_library_needs_the_confirmation_and_cannot_be_renamed_in_place(store):
    store.change(_drop_index)
    status = store.inspect()
    before = store.tree()
    for action in ("move", "delete"):
        with pytest.raises(ValueError, match="requires confirmation"):
            store.recover(action, None)
    with pytest.raises(ValueError, match="only be explicitly moved or deleted"):
        store.recover("backup", status)
    assert store.tree() == before


@pytest.mark.parametrize("action", ["move", "delete"])
@pytest.mark.parametrize("newer", [False, True])
@pytest.mark.parametrize("change", ["file", "database", "repaired"])
def test_a_library_that_changed_after_the_dialog_is_refused(store, action, change, newer, tmp_path):
    intact = tmp_path / "intact.sqlite"
    shutil.copyfile(store.database, intact)
    if newer:
        store.set_version("10")
    else:
        store.change(_drop_index)
    status = store.inspect()
    assert status._opaque_recovery is True
    if change == "file":
        (store.root / "parsed_cache/fulltext/later.txt").write_bytes(b"added later")
    elif change == "database":
        store.change(lambda connection: connection.execute(
            "INSERT INTO meta(key, value) VALUES('later', 'x')",
        ))
    else:
        for suffix in ("-wal", "-shm"):
            Path(f"{store.database}{suffix}").unlink(missing_ok=True)
        os.replace(intact, store.database)
    before = store.tree()
    with pytest.raises(ValueError, match="changed after|no longer an eligible") as failure:
        store.recover(action, status)
    assert failure.value.reason_code == "changed"
    assert store.tree() == before
    assert list(store.destination.iterdir()) == []


def test_a_healthy_library_is_never_offered(store):
    assert store.assert_never_offered().state == "current"


@pytest.mark.parametrize("damage", [None, *DAMAGE])
@pytest.mark.parametrize("version", ["10", "11"])
@pytest.mark.parametrize("action", ["move", "delete"])
def test_a_library_of_a_newer_program_can_be_moved_or_deleted(store, version, damage, action):
    if damage is not None:
        store.change(DAMAGE[damage])
    store.set_version(version)
    status = store.inspect()
    assert (status.state, status.schema_version) == ("blocked", version)
    assert status._opaque_recovery is True
    assert status.reason_code == "newer_version"
    before = store.tree()
    with pytest.raises(ValueError, match="requires confirmation"):
        store.recover(action, None)
    with pytest.raises(ValueError, match="only be explicitly moved or deleted"):
        store.recover("backup", status)
    assert store.tree() == before

    archive = store.recover(action, status)

    if action == "move":
        assert store.tree(archive / store.root.name) == before
    else:
        assert archive is None
    store.assert_fresh_and_usable()


def test_a_newer_library_with_broken_pages_is_not_described_as_whole(store):
    store.set_version("10")
    store.change(lambda connection: connection.executescript(
        "CREATE TABLE later(value TEXT);"
        "INSERT INTO later SELECT hex(randomblob(2000)) FROM works "
        "UNION ALL SELECT hex(randomblob(2000));"
        "PRAGMA wal_checkpoint(TRUNCATE);"
    ))
    connection = sqlite3.connect(store.database)
    page = connection.execute("SELECT rootpage FROM sqlite_master WHERE name='later'").fetchone()[0]
    size = connection.execute("PRAGMA page_size").fetchone()[0]
    connection.close()
    with store.database.open("r+b") as handle:
        handle.seek((page - 1) * size)
        handle.write(b"\xa5" * size)
    status = store.inspect()
    assert status.reason_code == "newer_version_damaged"
    assert status._opaque_recovery is True
    assert store.recover("move", status).is_dir()
    store.assert_fresh_and_usable()


def test_a_newer_library_with_files_this_version_does_not_know_is_not_offered(store):
    store.set_version("10")
    (store.root / "later_feature").mkdir()
    assert store.assert_never_offered().reason_code == "newer_version"


@pytest.mark.parametrize("version", ["09", "009"])
def test_the_current_version_in_another_spelling_is_not_an_older_library(store, version):
    store.set_version(version)
    status = store.inspect()
    before = store.tree()
    assert (status.state, status.schema_version) == ("blocked", version)
    assert status.reason_code is None
    assert "newer or unsupported" in status.reason
    with pytest.raises(ValueError, match="only be explicitly moved or deleted"):
        store.recover("backup", status)
    assert store.tree() == before


@pytest.mark.parametrize("statement", [
    "CREATE TABLE later_feature (id INTEGER PRIMARY KEY)",
    "CREATE INDEX later_index ON works(created_at)",
    "ALTER TABLE works ADD COLUMN later_column TEXT",
])
@pytest.mark.parametrize("damaged", [False, True])
def test_a_library_with_unknown_contents_is_not_taken_for_a_damaged_one(store, statement, damaged):
    """An additive change of a later program may keep the version number."""
    if damaged:
        store.change(_orphan_row)
    store.change(lambda connection: connection.execute(statement))
    status = store.assert_never_offered()
    assert status.state == "blocked"
    assert "the version that made it" in status.reason


@pytest.mark.parametrize("kind", ["healthy", "damaged", "newer"])
def test_a_locked_library_is_never_offered(store, kind, monkeypatch):
    if kind == "damaged":
        store.change(_drop_index)
    elif kind == "newer":
        store.set_version("10")
    real_connect = sqlite3.connect
    holder = real_connect(store.database)
    try:
        holder.execute("PRAGMA locking_mode = EXCLUSIVE")
        holder.execute("BEGIN EXCLUSIVE")
        holder.execute("INSERT INTO meta(key, value) VALUES('busy', 'x')")
        monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: real_connect(
            *args, **{**kwargs, "timeout": 0},
        ))
        status = store.inspect()
        assert status.state == "blocked"
        assert "in use by another operation" in status.reason
        assert status._opaque_recovery is False
        with pytest.raises(ValueError, match="no longer an eligible legacy store"):
            store.recover("delete", status)
    finally:
        holder.rollback()
        holder.close()
    assert store.inspect()._opaque_recovery is (kind != "healthy")


def _sqlite_error(code):
    error = sqlite3.OperationalError("synthetic")
    error.sqlite_errorcode = code
    return error


@pytest.mark.parametrize("newer", [False, True])
@pytest.mark.parametrize("when", ["version", "full check"])
@pytest.mark.parametrize("error", [
    _sqlite_error(sqlite3.SQLITE_IOERR),
    _sqlite_error(sqlite3.SQLITE_IOERR_READ),
    _sqlite_error(sqlite3.SQLITE_CANTOPEN),
    _sqlite_error(sqlite3.SQLITE_READONLY),
    OSError("the device is not ready"),
], ids=["io", "io_read", "cannot_open", "readonly", "os"])
def test_a_library_on_an_unreachable_disk_is_never_offered(store, error, when, newer, monkeypatch):
    """The disk is back by the time its files are listed: that must not matter."""
    if newer:
        store.set_version("10")
    real_connect = sqlite3.connect

    class Failing(sqlite3.Connection):
        def execute(self, sql, *args):
            if ("schema_version" if when == "version" else "integrity_check") in sql:
                raise error
            return super().execute(sql, *args)

    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: real_connect(
        *args, **{**kwargs, "factory": Failing},
    ))
    status = store.assert_never_offered()
    assert status.state == "blocked"
    assert "could not be read" in status.reason
    assert status.reason_code == "unreachable"
    monkeypatch.undo()
    assert store.inspect().state == ("blocked" if newer else "current")
    assert store.inspect()._opaque_recovery is newer


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to rename an open file")
@pytest.mark.parametrize("action", ["move", "delete"])
@pytest.mark.parametrize("same_volume", [True, False])
def test_a_library_still_open_elsewhere_stays_where_it_is(store, action, same_volume, monkeypatch):
    store.change(_drop_index)
    monkeypatch.setattr(recovery, "_same_volume", lambda *_args: same_volume)
    status = store.inspect()
    before = store.tree()
    with (store.root / "parsed_cache/fulltext/article.txt").open("rb"):
        with pytest.raises(PermissionError):
            store.recover(action, status)
    assert store.tree() == before
    assert list(store.destination.iterdir()) == []


def _record_forced(monkeypatch, fail_at=None):
    """Note what is forced to disk, and optionally refuse one file."""
    forced = []
    real_force = recovery._force_to_disk

    def force(descriptor):
        info = os.fstat(descriptor)
        forced.append((info.st_dev, info.st_ino))
        if fail_at is not None and len(forced) == fail_at:
            raise OSError(errno.EIO, "simulated disk failure")
        real_force(descriptor)

    monkeypatch.setattr(recovery, "_force_to_disk", force)
    return forced


def test_a_move_to_another_disk_forces_the_whole_copy_before_removing_the_original(store, monkeypatch):
    store.change(_drop_index)
    read_only = store.root / "user_library/fulltext/original.pdf"
    read_only.chmod(0o444)
    status = store.inspect()
    forced = _record_forced(monkeypatch)
    monkeypatch.setattr(recovery, "_same_volume", lambda *_args: False)
    real_rename = Path.rename
    checked = []

    def rename(path, target):
        if path == store.root:
            archive = next(store.destination.iterdir())
            wanted = [item for item in archive.rglob("*") if item.is_file()]
            if os.name != "nt":  # Windows cannot force a folder
                wanted += [item for item in archive.rglob("*") if item.is_dir()]
                wanted += [archive, store.destination]
            assert len(wanted) > len(FILES)
            assert {(i.stat().st_dev, i.stat().st_ino) for i in wanted} <= set(forced)
            checked.append(path)
        return real_rename(path, target)

    monkeypatch.setattr(Path, "rename", rename)
    # Windows does not delete a read-only file: only the order of the steps matters here.
    monkeypatch.setattr(recovery.shutil, "rmtree", lambda _path: None)
    archive = store.recover("move", status)
    assert checked == [store.root]
    copied = archive / store.root.name / "user_library/fulltext/original.pdf"
    assert not copied.stat().st_mode & 0o200
    for path in store.root.parent.parent.rglob("original.pdf"):
        path.chmod(0o644)  # let the temporary folder be removed


@pytest.mark.parametrize("newer", [False, True])
@pytest.mark.parametrize("fail_at", [1, 3])
def test_a_copy_that_cannot_be_forced_to_disk_keeps_the_original(store, fail_at, newer, monkeypatch):
    if newer:
        store.set_version("10")
    else:
        store.change(_drop_index)
    status = store.inspect()
    before = store.tree()
    monkeypatch.setattr(recovery, "_same_volume", lambda *_args: False)
    with monkeypatch.context() as patch:
        forced = _record_forced(patch, fail_at)
        with pytest.raises(RuntimeError, match="the original was kept") as failure:
            store.recover("move", status)
    assert len(forced) == fail_at  # stops at the first failure
    assert failure.value.reason_code == "copy_failed"
    assert "simulated disk failure" in failure.value.reason_params["detail"]
    assert store.tree() == before
    assert list(store.destination.iterdir()) == []
    assert store.recover("move", store.inspect()).is_dir()  # it can be tried again


def test_a_source_that_cannot_be_read_is_not_blamed_on_the_destination(store, monkeypatch):
    from core.gui.desktop import load_translations
    from core.gui.reviews.library_reasons import library_recovery_reason_text

    store.change(_drop_index)
    status = store.inspect()
    before = store.tree()

    def unreadable(_source, _destination):
        raise OSError(errno.EIO, "simulated read failure")

    monkeypatch.setattr(recovery, "_same_volume", lambda *_args: False)
    monkeypatch.setattr(recovery.shutil, "copy2", unreadable)
    with pytest.raises(RuntimeError, match="the original was kept") as failure:
        store.recover("move", status)
    assert failure.value.reason_code == "copy_failed"
    messages = [str(failure.value)] + [
        library_recovery_reason_text(load_translations(language), failure.value, "")
        for language in ("en", "it")
    ]
    for message in messages:
        assert "simulated read failure" in message
        assert "destin" not in message.lower()
    assert store.tree() == before
    assert list(store.destination.iterdir()) == []


def test_a_folder_that_cannot_be_forced_to_disk_keeps_the_original(store, monkeypatch):
    store.change(_drop_index)
    status = store.inspect()
    before = store.tree()

    def refuse(_folder):
        raise OSError(errno.EIO, "simulated folder failure")

    monkeypatch.setattr(recovery, "_same_volume", lambda *_args: False)
    monkeypatch.setattr(recovery, "_force_folder_to_disk", refuse)
    with pytest.raises(RuntimeError, match="the original was kept"):
        store.recover("move", status)
    assert store.tree() == before
    assert list(store.destination.iterdir()) == []


def test_reasons_carry_a_stable_code(store, tmp_path):
    store.change(_drop_index)
    status = store.inspect()
    for destination in (store.root, tmp_path / "absent"):
        with pytest.raises(ValueError) as failure:
            store.recover("move", status, destination_parent=destination)
        assert failure.value.reason_code == "destination"
    (store.root / "parsed_cache/new.txt").write_bytes(b"new")
    with pytest.raises(ValueError, match="changed after") as failure:
        store.recover("delete", status)
    assert failure.value.reason_code == "changed"
    (store.root / "unknown.bin").write_bytes(b"not of the program")
    blocked = store.inspect()
    assert (blocked.reason_code, blocked.reason_params) == ("damaged", {"path": store.root})
    assert blocked._opaque_recovery is False


def test_every_reason_code_has_an_italian_and_an_english_text():
    import ast
    import inspect
    from core.gui.desktop import load_translations
    from core.gui.reviews.library_reasons import library_recovery_reason_text

    codes = {
        call.args[1].value for call in ast.walk(ast.parse(inspect.getsource(recovery)))
        if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "_coded"
        and isinstance(call.args[1], ast.Constant)
    }
    codes |= {"in_use", "unreachable", "damaged", "protected", "file_error"}
    prefix = "library_recovery_reason_"
    params = {name: "X" for name in ("path", "detail", "archive", "original")}
    texts = {language: load_translations(language) for language in ("en", "it")}
    for text in texts.values():
        assert {key[len(prefix):] for key in text if key.startswith(prefix)} == codes
        for code in codes:
            error = {"reason_code": code, "reason_params": params}
            assert library_recovery_reason_text(text, error, "raw") not in ("", "raw")
        for unknown in ({"reason_code": "other"}, {"reason_code": None}, ValueError("raw")):
            assert library_recovery_reason_text(text, unknown, "raw") == "raw"
    assert all(texts["en"][prefix + code] != texts["it"][prefix + code] for code in codes)


class Killed(BaseException):
    """The process ends here: no handler of the program runs."""


@pytest.mark.parametrize("same_volume,where", [
    (True, "new library"), (False, "copy"), (False, "new library"), (False, "cleanup"),
])
def test_an_interrupted_move_always_leaves_one_whole_copy(store, same_volume, where, monkeypatch):
    store.change(_drop_index)
    status = store.inspect()
    before = store.tree()

    def killed(path, *args, **_kwargs):
        if where == "copy":
            Path(args[0]).mkdir()
            (Path(args[0]) / "partial.bin").write_bytes(b"partial")
        elif where == "cleanup":
            (Path(path) / content_store.DB_FILENAME).unlink()
        raise Killed

    monkeypatch.setattr(recovery, "_same_volume", lambda *_args: same_volume)
    owner, name = {
        "new library": (recovery.content_store, "preflight"),
        "copy": (recovery.shutil, "copytree"),
        "cleanup": (recovery.shutil, "rmtree"),
    }[where]
    with monkeypatch.context() as patch:
        patch.setattr(owner, name, killed)
        with pytest.raises(Killed):
            store.recover("move", status)

    archived = next(store.destination.iterdir()) / store.root.name
    if where == "copy":
        assert store.tree() == before
        assert store.inspect()._opaque_recovery is True
    else:
        assert store.tree(archived) == before
        content_store.preflight(None, environ=store.environ)  # the next start
        store.assert_fresh_and_usable()


def test_a_rename_that_reports_an_error_after_moving_never_removes_the_archive(store, monkeypatch):
    """A network folder can lose the answer after the move was done."""
    store.change(_drop_index)
    status = store.inspect()
    before = store.tree()
    real_rename = Path.rename

    def rename(path, target):
        real_rename(path, target)
        raise OSError("the network answer was lost")

    monkeypatch.setattr(recovery, "_same_volume", lambda *_args: True)
    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(OSError, match="answer was lost"):
        store.recover("move", status)
    assert store.tree(next(store.destination.iterdir()) / store.root.name) == before


def _link(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def _linked(tmp_path):
    store = Store(tmp_path / "real")
    _link(tmp_path / "linked", tmp_path / "real")
    environ = {content_store.ENV_STATE_DIR: str(tmp_path / "linked" / "state")}
    return store, environ


def test_a_healthy_library_reached_through_a_link_is_current(tmp_path):
    _store, environ = _linked(tmp_path)

    assert recovery.inspect_library_store(None, environ=environ).state == "current"


@pytest.mark.parametrize("damage", ["version", "index"])
def test_nothing_reached_through_a_link_is_offered_for_recovery(tmp_path, damage):
    store, environ = _linked(tmp_path)
    store.set_version("4") if damage == "version" else store.change(_drop_index)

    status = recovery.inspect_library_store(None, environ=environ)

    assert (status.state, status.reason_code) == ("blocked", "unsafe_location")
    assert not status._opaque_recovery
    with pytest.raises(ValueError):
        recovery.recover_legacy_library_store(None, "delete", environ=environ, expected=status)
    assert store.database.is_file()


def test_a_library_being_created_is_in_use_not_damaged(tmp_path, monkeypatch):
    environ = {content_store.ENV_STATE_DIR: str(tmp_path / "state")}
    create = content_store._bootstrap_schema
    seen = []

    def half_way(connection):
        connection.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
        connection.commit()
        seen.append(recovery.inspect_library_store(None, environ=environ))
        connection.execute("DROP TABLE meta")
        create(connection)

    monkeypatch.setattr(content_store, "_bootstrap_schema", half_way)
    content_store.preflight(None, environ=environ)

    [status] = seen
    assert (status.state, status.reason_code) == ("blocked", "in_use")
    assert not status._opaque_recovery
    assert recovery.inspect_library_store(None, environ=environ).state == "current"


def test_a_library_whose_creation_was_cut_off_can_still_be_deleted(tmp_path, monkeypatch):
    environ = {content_store.ENV_STATE_DIR: str(tmp_path / "state")}

    def cut_off(connection):
        connection.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
        connection.commit()
        raise KeyboardInterrupt

    monkeypatch.setattr(content_store, "_bootstrap_schema", cut_off)
    with pytest.raises(KeyboardInterrupt):
        content_store.preflight(None, environ=environ)

    status = recovery.inspect_library_store(None, environ=environ)
    assert status.state == "blocked" and status._opaque_recovery


@pytest.mark.parametrize("code", [
    "newer_version", "unknown_contents", "protected", "in_use", "unreachable",
])
def test_a_link_does_not_hide_why_a_library_that_is_never_moved_cannot_be_used(
    tmp_path, monkeypatch, code,
):
    store, environ = _linked(tmp_path)
    if code == "newer_version":
        store.set_version("999")
    elif code == "unknown_contents":
        store.change(lambda connection: connection.execute("CREATE TABLE from_later (x)"))
    elif code == "protected":
        store.set_version("4")
        monkeypatch.setattr(recovery, "_is_protected", lambda _environ: True)
    else:
        error = sqlite3.OperationalError("database is locked")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        failure = error if code == "in_use" else OSError("no disk")

        def fail(_database):
            raise failure

        monkeypatch.setattr(recovery, "_read_schema_version", fail)

    status = recovery.inspect_library_store(None, environ=environ)

    assert (status.state, status.reason_code) == ("blocked", code)
    assert not status._opaque_recovery
    with pytest.raises(ValueError):
        recovery.recover_legacy_library_store(None, "delete", environ=environ, expected=status)
    assert store.database.exists()
