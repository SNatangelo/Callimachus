# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import gc
import hashlib
import io
import json
import os
import sqlite3
import shutil
import struct
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app.browser_capture import (
    BrowserCaptureService,
    queue_identity_review,
    queue_library_capture,
    queue_task_capture,
)
from core.app.browser_capture.host import _serve, run_native_host
from core.app.browser_capture.install import EXTENSION_ID, EXTENSION_ORIGIN, NATIVE_HOST_NAME
from core.app.browser_capture.store import CaptureStore, utc_now
from tests._parse_fixtures import stored_references


@pytest.fixture
def work_area():
    workspace = Path(__file__).resolve().parents[1]
    path = workspace / "tests" / f".browser-capture-{uuid.uuid4().hex}"
    if not path.resolve().is_relative_to(workspace.resolve()):
        raise RuntimeError("browser-capture test directory escaped the workspace")
    path.mkdir()
    try:
        yield path
    finally:
        gc.collect()
        resolved = path.resolve()
        if resolved.is_relative_to(workspace.resolve()) and path.name.startswith(".browser-capture-"):
            shutil.rmtree(resolved)


def _service(work_area: Path) -> BrowserCaptureService:
    state_root = work_area / "appdata"
    storage_root = work_area / "library-storage"
    return BrowserCaptureService(
        state_root,
        environ={"CITATION_VERIFIER_STATE_DIR": str(storage_root)},
    )


@pytest.mark.parametrize("process_override", [False, True], ids=["saved-storage", "process-storage"])
def test_capture_starts_with_locked_credentials_and_keeps_storage_settings(work_area, monkeypatch, process_override):
    from core.app import runtime_paths
    from core.app.browser_capture import service as service_module
    from core.app.settings.credentials import CredentialStoreError

    profile = work_area / "profile"
    profile.mkdir()
    selected_state = work_area / ("process-state" if process_override else "saved-state")
    settings = profile / ".env"
    settings.write_text(
        f"CITATION_VERIFIER_STATE_DIR={work_area / 'saved-state'}\n"
        f"CITATION_VERIFIER_INTEGRITY_SOCKET={work_area / 'authority.sock'}\n",
        encoding="utf-8",
    )
    template = work_area / ".env.example"
    template.write_text("", encoding="utf-8")

    def locked_vault(**kwargs):
        raise CredentialStoreError("operating system credential store is locked")

    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: True)
    monkeypatch.setattr(runtime_paths, "saved_secret_values", locked_vault)
    monkeypatch.setattr(service_module, "resource_root", lambda: work_area)
    monkeypatch.setattr(service_module, "environment_file", lambda **kwargs: settings)
    monkeypatch.setattr(service_module, "settings_template_file", lambda **kwargs: template)
    monkeypatch.setattr(service_module, "process_environment_without_dotenv", lambda: (
        {"CITATION_VERIFIER_STATE_DIR": str(selected_state)} if process_override else {}
    ))

    service = BrowserCaptureService(profile)
    assert service.environ["CITATION_VERIFIER_STATE_DIR"] == str(selected_state)
    assert service.environ["CITATION_VERIFIER_INTEGRITY_SOCKET"] == str(work_area / "authority.sock")
    response = service.handle_message(_message("pending"))
    assert response["ok"], response


@pytest.mark.parametrize("posture", ["standalone", "attested", "missing"])
def test_standalone_registration_reads_only_validated_assurance(work_area, posture):
    from core.app.browser_capture.library_writer import require_standalone_profile
    from core.infra.db import ExecutionAssuranceRecord
    from core.infra.db.execution_assurance_storage import EXECUTION_ASSURANCE_DDL, insert

    runs = work_area / "runs"
    database = runs / "assurance-only" / "run.sqlite"
    database.parent.mkdir(parents=True)
    # This guard consumes the assurance format, independently of pipeline tables.
    with sqlite3.connect(database) as connection:
        connection.executescript(EXECUTION_ASSURANCE_DDL)
        if posture != "missing":
            insert(connection, (
                ExecutionAssuranceRecord("agent", "agent_attested", agent_identity="codex")
                if posture == "attested"
                else ExecutionAssuranceRecord("standalone", "standalone_unattested")
            ))
    before = database.read_bytes()
    if posture == "attested":
        with pytest.raises(ValueError, match="protected profile"):
            require_standalone_profile(runs)
    elif posture == "missing":
        with pytest.raises(RuntimeError, match="execution assurance singleton missing"):
            require_standalone_profile(runs)
    else:
        require_standalone_profile(runs)
    assert database.read_bytes() == before


def test_handoff_removal_closes_directory_descriptor_after_sync_error(work_area, monkeypatch):
    from core.app.browser_capture import store as store_module

    store = _service(work_area).store
    activation_token = str(uuid.uuid4())
    receipt = store.handoffs_dir / f"{activation_token}.json"
    receipt.write_text("{}", encoding="utf-8")
    descriptor = 42
    closed = []

    def open_directory(path, flags):
        assert path == store.handoffs_dir
        assert not receipt.exists()
        assert flags == os.O_RDONLY
        return descriptor

    def fail_sync(fd):
        assert fd == descriptor
        raise OSError("directory sync unsupported")

    # Exercise the POSIX branch without changing the OS seen by pathlib or pytest.
    monkeypatch.setattr(store_module, "os", SimpleNamespace(
        name="posix", path=os.path, open=open_directory, O_RDONLY=os.O_RDONLY,
        fsync=fail_sync, close=closed.append,
    ))
    store.clear_guided_handoff(activation_token)

    assert not receipt.exists()
    assert closed == [descriptor]


@pytest.mark.parametrize("extension_id", [
    EXTENSION_ID, "ihplplepapoplfahhebbagdinndnpobk",
], ids=["unpacked", "web-store"])
def test_chrome_installation_and_live_extension_contact_are_separate(work_area, monkeypatch, extension_id):
    from core.app.browser_capture import install
    from core.infra.platforms.browser_host import windows

    service = _service(work_area)
    home = work_area / "profile-home"
    profile = home / "AppData/Local/Google/Chrome/User Data/Default"
    profile.mkdir(parents=True)
    (profile / "Secure Preferences").write_text(json.dumps({
        "extensions": {"settings": {extension_id: {"path": str(work_area / "extension")}}},
    }), encoding="utf-8")
    monkeypatch.setattr(install, "_native_platform", lambda: windows)
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: home))
    monkeypatch.setenv("LOCALAPPDATA", str(work_area / "package-overlay"))

    def registered(state_root=None):
        assert Path(state_root) == service.state_root
        return True

    monkeypatch.setattr(install, "native_host_registered", registered)

    status = service.extension_status()
    assert status["extension_installed"] is True
    assert status["status"] == "disconnected"
    service.store.mark_seen()
    connected = service.extension_status()
    assert connected["status"] == "connected"
    assert connected["guided_fetch"] is None
    monkeypatch.setattr(install, "native_host_registered", lambda _root: False)
    status = service.extension_status()
    assert status["status"] == "connected"
    assert status["reason"] is None

    future = datetime.now(timezone.utc) + timedelta(minutes=1)
    with service.store.connect() as conn:
        conn.execute("UPDATE extension_state SET last_seen=?", (future.isoformat(),))
    status = service.extension_status()
    assert status["extension_installed"] is True
    assert status["status"] == "disconnected"


def test_guided_fetch_status_requires_an_authenticated_current_session_echo(work_area, monkeypatch):
    from core.app import guided_fetch as guided_fetch_module
    from core.app.browser_capture import install
    from core.infra.db.repository import RunRepository

    state = {"phase": "fetch", "status": "paused", "active_session": None}
    class ReadOnlyRun:
        def get_run(self):
            return SimpleNamespace(phase=state["phase"], status=state["status"])

        def get_active_session(self):
            return state["active_session"]

        def close(self):
            pass

    monkeypatch.setattr(
        RunRepository, "open_readonly",
        classmethod(lambda _cls, _path: ReadOnlyRun()),
    )
    monkeypatch.setattr(
        guided_fetch_module, "build_source_inventory",
        lambda _run_dir, **_kwargs: {"references": [], "staged_sources": []},
    )
    monkeypatch.setattr(install, "native_host_registered", lambda _root: True)
    monkeypatch.setattr(
        install, "extension_installed",
        lambda _browser, *, state_root: True,
    )

    service = BrowserCaptureService(
        work_area / "appdata", environ={}, native_origin=EXTENSION_ORIGIN,
    )
    run_dir = work_area / "guided-link-run"
    run_dir.mkdir()
    session_id = str(uuid.uuid4())
    assert service.store.refresh_active_guided_session(session_id, run_dir)
    service.store.mark_seen()

    connected = service.extension_status()
    assert connected["status"] == "connected"
    assert connected["guided_fetch"] == {
        "session_id": session_id, "run_dir": str(run_dir.resolve()), "linked": False,
    }

    sources = service.handle_message(_message("guided_sources"))
    assert sources["ok"], sources
    assert sources["result"] == {"session_id": session_id, "sources": []}
    assert service.extension_status()["guided_fetch"]["linked"] is False

    wrong_session = service.handle_message(_message(
        "guided_session_ack", session_id=str(uuid.uuid4()),
    ))
    assert not wrong_session["ok"]
    wrong_origin = BrowserCaptureService(
        service.state_root, environ={}, native_origin="chrome-extension://untrusted/",
    ).handle_message(_message("guided_session_ack", session_id=session_id))
    assert not wrong_origin["ok"]
    unexpected_field = service.handle_message(_message(
        "guided_session_ack", session_id=session_id, owner_token="forged",
    ))
    assert not unexpected_field["ok"]
    assert service.extension_status()["guided_fetch"]["linked"] is False

    acknowledged = service.handle_message(_message(
        "guided_session_ack", session_id=sources["result"]["session_id"],
    ))
    assert acknowledged["ok"], acknowledged
    assert acknowledged["result"] == {
        "session_id": session_id, "linked": True,
    }
    receipt_list = service.store.guided_extension_links()
    assert len(receipt_list) == 1
    receipt = receipt_list[0]
    assert receipt["session_id"] == session_id
    assert receipt["run_dir"] == str(run_dir.resolve())
    assert receipt["native_origin"] == EXTENSION_ORIGIN
    owner_token = receipt["owner_token"]
    if os.name != "nt":
        assert service.store.guided_extension_link_file.stat().st_mode & 0o777 == 0o600
    assert service.extension_status()["guided_fetch"]["linked"] is True

    # A same-owner renewal can replace the receipt immediately before the
    # reader opens it. Compare its timestamp with a clock sampled afterwards.
    from core.app.browser_capture import service as service_module

    clock = [datetime.now(timezone.utc)]
    read_receipts = service.store.guided_extension_links
    writer = CaptureStore(service.state_root)

    class RenewalClock(datetime):
        @staticmethod
        def now(tz):
            return clock[0].astimezone(tz)

    def renew_then_read():
        clock[0] += timedelta(milliseconds=2)
        writer.record_guided_extension_link(
            session_id=session_id, run_dir=run_dir,
            observed_at=clock[0].isoformat(), native_origin=EXTENSION_ORIGIN,
            owner_token=owner_token,
        )
        return read_receipts()

    with monkeypatch.context() as race:
        race.setattr(service_module, "datetime", RenewalClock)
        race.setattr(service.store, "guided_extension_links", renew_then_read)
        assert service.extension_status()["guided_fetch"]["linked"] is True
    assert len(read_receipts()) == 1

    writer.record_guided_extension_link(
        session_id=session_id, run_dir=run_dir,
        observed_at=(datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
        native_origin=EXTENSION_ORIGIN, owner_token=owner_token,
    )
    assert service.extension_status()["guided_fetch"]["linked"] is False
    assert service.handle_message(_message(
        "guided_session_ack", session_id=session_id,
    ))["ok"]

    service.store.record_guided_extension_link(
        session_id=str(uuid.uuid4()), run_dir=run_dir, observed_at=utc_now(),
        native_origin=EXTENSION_ORIGIN, owner_token=owner_token,
    )
    assert service.extension_status()["guided_fetch"]["linked"] is False
    assert service.handle_message(_message(
        "guided_session_ack", session_id=session_id,
    ))["ok"]
    service.store.record_guided_extension_link(
        session_id=session_id, run_dir=run_dir, observed_at=utc_now(),
        native_origin="chrome-extension://untrusted/", owner_token=owner_token,
    )
    assert service.extension_status()["guided_fetch"]["linked"] is False
    assert service.handle_message(_message(
        "guided_session_ack", session_id=session_id,
    ))["ok"]
    service.store.record_guided_extension_link(
        session_id=session_id, run_dir=work_area / "other-guided-run",
        observed_at=utc_now(), native_origin=EXTENSION_ORIGIN,
        owner_token=owner_token,
    )
    assert service.extension_status()["guided_fetch"]["linked"] is False
    assert service.handle_message(_message(
        "guided_session_ack", session_id=session_id,
    ))["ok"]

    second_owner = BrowserCaptureService(
        service.state_root, environ={}, native_origin=EXTENSION_ORIGIN,
    )
    second_ack = second_owner.handle_message(_message(
        "guided_session_ack", session_id=session_id,
    ))
    assert second_ack["ok"], second_ack
    assert len(service.store.guided_extension_links()) == 2
    assert second_owner.close_guided_extension_link() is True
    remaining = service.store.guided_extension_links()
    assert [item["owner_token"] for item in remaining] == [owner_token]
    assert service.extension_status()["guided_fetch"]["linked"] is True

    old_observation = (datetime.now(timezone.utc) - timedelta(seconds=46)).isoformat()
    service.store.record_guided_extension_link(
        session_id=session_id, run_dir=run_dir, observed_at=old_observation,
        native_origin=EXTENSION_ORIGIN, owner_token=owner_token,
    )
    assert service.extension_status()["guided_fetch"]["linked"] is False

    service.store.record_guided_extension_link(
        session_id=session_id, run_dir=run_dir, observed_at=utc_now(),
        native_origin=EXTENSION_ORIGIN, owner_token=owner_token,
    )
    service.store.guided_extension_link_file.write_text("{malformed", encoding="utf-8")
    assert service.extension_status()["guided_fetch"]["linked"] is False

    current_ack = service.handle_message(_message(
        "guided_session_ack", session_id=session_id,
    ))
    assert current_ack["ok"]
    assert service.extension_status()["guided_fetch"]["linked"] is True
    service.store.clear_active_guided_session(session_id)
    replacement_id = str(uuid.uuid4())
    assert service.store.refresh_active_guided_session(replacement_id, run_dir)
    assert service.extension_status()["guided_fetch"] == {
        "session_id": replacement_id, "run_dir": str(run_dir.resolve()), "linked": False,
    }

    state["status"] = "running"
    assert service.extension_status()["guided_fetch"] is None
    assert not service.handle_message(_message(
        "guided_session_ack", session_id=replacement_id,
    ))["ok"]
    state["status"] = "paused"
    state["phase"] = "parse"
    assert service.extension_status()["guided_fetch"] is None
    state["phase"] = "fetch"
    state["active_session"] = SimpleNamespace(session_id="run-session")
    assert service.extension_status()["guided_fetch"] is None

    state["active_session"] = None
    expired = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    service.store.guided_session_file.write_text(json.dumps({
        "session_id": replacement_id,
        "run_dir": str(run_dir.resolve()),
        "heartbeat_at": expired,
    }), encoding="utf-8")
    assert service.extension_status()["guided_fetch"] is None


def test_guided_extension_link_aggregate_is_strictly_bounded(work_area):
    from core.app.browser_capture import store as store_module

    service = _service(work_area)
    store = service.store
    run_dir = work_area / "bounded-guided-link-run"
    run_dir.mkdir()
    session_id = str(uuid.uuid4())
    base = {
        "session_id": session_id,
        "run_dir": str(run_dir.resolve()),
        "observed_at": utc_now(),
        "native_origin": EXTENSION_ORIGIN,
        "owner_token": "a" * 32,
    }

    # The former single-receipt shape is intentionally not read as an aggregate.
    store.guided_extension_link_file.write_text(json.dumps(base), encoding="utf-8")
    assert store.guided_extension_links() == []

    over_count = [
        {**base, "owner_token": f"{owner:032x}"}
        for owner in range(store_module.GUIDED_EXTENSION_LINK_MAX_OWNERS + 1)
    ]
    store.guided_extension_link_file.write_text(
        json.dumps({"receipts": over_count}), encoding="utf-8",
    )
    assert store.guided_extension_links() == []

    store.guided_extension_link_file.write_text(
        " " * (store_module.GUIDED_EXTENSION_LINK_MAX_BYTES + 1), encoding="utf-8",
    )
    assert store.guided_extension_links() == []

    store.guided_extension_link_file.unlink()
    for owner in range(store_module.GUIDED_EXTENSION_LINK_MAX_OWNERS):
        store.record_guided_extension_link(
            session_id=session_id, run_dir=run_dir, observed_at=utc_now(),
            native_origin=EXTENSION_ORIGIN, owner_token=f"{owner:032x}",
        )
    assert len(store.guided_extension_links()) == store_module.GUIDED_EXTENSION_LINK_MAX_OWNERS
    assert store.guided_extension_link_file.stat().st_size <= store_module.GUIDED_EXTENSION_LINK_MAX_BYTES
    with pytest.raises(ValueError, match="too many active"):
        store.record_guided_extension_link(
            session_id=session_id, run_dir=run_dir, observed_at=utc_now(),
            native_origin=EXTENSION_ORIGIN, owner_token="f" * 32,
        )


def test_native_host_close_clears_only_its_owner_and_preserves_another_active_link(work_area, monkeypatch):
    from core.app.browser_capture import host as host_module, service as service_module
    from core.infra.db.repository import RunRepository
    from core.infra.platforms.browser_host import windows

    class ReadOnlyRun:
        def get_run(self):
            return SimpleNamespace(phase="fetch", status="paused")

        def get_active_session(self):
            return None

        def close(self):
            pass

    monkeypatch.setattr(
        RunRepository, "open_readonly",
        classmethod(lambda _cls, _path: ReadOnlyRun()),
    )
    state_root = work_area / "appdata"
    run_dir = work_area / "guided-link-run"
    run_dir.mkdir()
    session_id = str(uuid.uuid4())
    old_service = BrowserCaptureService(
        state_root, environ={}, native_origin=EXTENSION_ORIGIN,
    )
    assert old_service.store.refresh_active_guided_session(session_id, run_dir)
    assert old_service.handle_message(_message(
        "guided_session_ack", session_id=session_id,
    ))["ok"]
    old_owner = old_service.store.guided_extension_links()[0]["owner_token"]

    current_service = BrowserCaptureService(
        state_root, environ={}, native_origin=EXTENSION_ORIGIN,
    )
    assert current_service.handle_message(_message(
        "guided_session_ack", session_id=session_id,
    ))["ok"]
    current_receipts = current_service.store.guided_extension_links()
    assert len(current_receipts) == 2
    current_owner = next(
        receipt["owner_token"] for receipt in current_receipts
        if receipt["owner_token"] != old_owner
    )
    assert old_owner != current_owner

    message = _message("guided_session_ack", session_id=session_id)
    body = json.dumps(message).encode("utf-8")
    framed = struct.pack("<I", len(body)) + body
    input_buffer = io.BytesIO(framed)
    output_buffer = io.BytesIO()
    monkeypatch.setattr(host_module.sys, "stdin", SimpleNamespace(buffer=input_buffer))
    monkeypatch.setattr(host_module.sys, "stdout", SimpleNamespace(buffer=output_buffer))
    monkeypatch.setattr(host_module, "is_frozen", lambda: False)
    monkeypatch.setattr(windows, "set_binary_stdio", lambda *_args: None)
    monkeypatch.setattr(
        service_module, "BrowserCaptureService",
        lambda *_args, **_kwargs: current_service,
    )

    assert run_native_host([
        "--profile", str(work_area.resolve()), EXTENSION_ORIGIN,
    ]) == 0
    assert _wire_frames(output_buffer.getvalue())[0]["ok"] is True
    remaining = current_service.store.guided_extension_links()
    assert [receipt["owner_token"] for receipt in remaining] == [old_owner]
    assert current_service._guided_fetch_status()["linked"] is True
    assert old_service.close_guided_extension_link() is True
    assert current_service.store.guided_extension_links() == []
    assert current_service._guided_fetch_status()["linked"] is False
    assert current_service.close_guided_extension_link() is False


def test_delayed_ack_for_previous_session_preserves_current_owner_link(work_area, monkeypatch):
    from core.infra.db.repository import RunRepository

    class ReadOnlyRun:
        def get_run(self):
            return SimpleNamespace(phase="fetch", status="paused")

        def get_active_session(self):
            return None

        def close(self):
            pass

    monkeypatch.setattr(
        RunRepository, "open_readonly",
        classmethod(lambda _cls, _path: ReadOnlyRun()),
    )
    state_root = work_area / "delayed-ack-state"
    run_a = work_area / "run-a"
    run_b = work_area / "run-b"
    run_a.mkdir()
    run_b.mkdir()
    session_a, session_b = str(uuid.uuid4()), str(uuid.uuid4())
    service_a = BrowserCaptureService(state_root, environ={}, native_origin=EXTENSION_ORIGIN)
    assert service_a.store.refresh_active_guided_session(session_a, run_a)
    original_record = service_a.store.record_guided_extension_link
    delayed = []
    monkeypatch.setattr(
        service_a.store, "record_guided_extension_link",
        lambda **receipt: delayed.append(receipt),
    )
    assert service_a.handle_message(_message(
        "guided_session_ack", session_id=session_a,
    ))["ok"]
    assert service_a.extension_status()["guided_fetch"]["linked"] is False
    service_a.store.clear_active_guided_session(session_a)

    service_b = BrowserCaptureService(state_root, environ={}, native_origin=EXTENSION_ORIGIN)
    assert service_b.store.refresh_active_guided_session(session_b, run_b)
    assert service_b.handle_message(_message(
        "guided_session_ack", session_id=session_b,
    ))["ok"]
    assert service_b.extension_status()["guided_fetch"]["linked"] is True

    original_record(**delayed[0])
    assert service_b.extension_status()["guided_fetch"]["linked"] is True
    receipts = service_b.store.guided_extension_links()
    assert len(receipts) == 2
    assert any(item["session_id"] == session_a for item in receipts)
    assert any(item["session_id"] == session_b for item in receipts)


def test_store_connection_context_closes_and_preserves_transactions(work_area):
    store = CaptureStore(work_area / "connection-lifecycle")
    store.prepare()

    committed = store.connect()
    with committed as connection:
        connection.execute("CREATE TABLE connection_lifecycle (value TEXT NOT NULL)")
        connection.execute(
            "INSERT INTO connection_lifecycle(value) VALUES(?)", ("committed",),
        )
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        committed.execute("SELECT 1")

    rolled_back = store.connect()
    with pytest.raises(RuntimeError, match="rollback marker"):
        with rolled_back as connection:
            connection.execute(
                "INSERT INTO connection_lifecycle(value) VALUES(?)", ("rolled back",),
            )
            raise RuntimeError("rollback marker")
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        rolled_back.execute("SELECT 1")

    verification = store.connect()
    with verification as connection:
        values = connection.execute(
            "SELECT value FROM connection_lifecycle ORDER BY value"
        ).fetchall()
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        verification.execute("SELECT 1")
    assert [row["value"] for row in values] == ["committed"]

    store.database.unlink()
    assert not store.database.exists()


@contextmanager
def _connection(store):
    connection = store.connect()
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _message(kind: str, **fields):
    return {"id": str(uuid.uuid4()), "version": 1, "type": kind, **fields}


def _upload(
    service: BrowserCaptureService,
    body: bytes,
    *,
    request_id: str | None = None,
    capture_id: str | None = None,
    role="main",
    file_name="source.txt",
    source_url="https://example.test/source",
) -> dict:
    capture_id = capture_id or str(uuid.uuid4())
    begin = service.handle_message(_message(
        "begin",
        capture_id=capture_id,
        request_id=request_id,
        file_name=file_name,
        content_type=(
            "application/pdf"
            if str(file_name).casefold().endswith(".pdf")
            else "text/html;charset=utf-8"
            if str(file_name).casefold().endswith((".html", ".htm", ".xhtml"))
            else "text/plain;charset=utf-8"
        ),
        source_url=source_url,
        role=role,
        size=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    ))
    assert begin["ok"], begin
    chunk = service.handle_message(_message(
        "chunk", capture_id=capture_id, sequence=0,
        data=base64.b64encode(body).decode("ascii"),
    ))
    assert chunk["ok"], chunk
    committed = service.handle_message(_message("commit", capture_id=capture_id))
    assert committed["ok"], committed
    return committed["result"]


def _wire_frames(output: bytes) -> list[dict]:
    frames = []
    offset = 0
    while offset < len(output):
        length = struct.unpack_from("<I", output, offset)[0]
        offset += 4
        frames.append(json.loads(output[offset:offset + length].decode("utf-8")))
        offset += length
    return frames


def test_native_host_uses_closed_little_endian_wire_and_durable_capture(work_area):
    service = _service(work_area)
    body = "Full source with paragraphs.\n\nA second paragraph.".encode("utf-8")
    capture_id = str(uuid.uuid4())
    wire_messages = [
        _message("hello"),
        _message(
            "begin", capture_id=capture_id, request_id=None,
            file_name="captured.txt", content_type="text/plain;charset=utf-8",
            source_url="https://example.test/paper", role="main", size=len(body),
            sha256=hashlib.sha256(body).hexdigest(),
        ),
        _message("chunk", capture_id=capture_id, sequence=0, data=base64.b64encode(body).decode("ascii")),
        _message("commit", capture_id=capture_id),
    ]
    framed = b"".join(
        struct.pack("<I", len(encoded)) + encoded
        for encoded in (json.dumps(item, ensure_ascii=False).encode("utf-8") for item in wire_messages)
    )
    output = io.BytesIO()

    assert _serve(io.BytesIO(framed), output, service) == 0
    responses = _wire_frames(output.getvalue())
    assert [item["ok"] for item in responses] == [True, True, True, True]
    assert responses[-1]["result"]["capture_id"] == capture_id
    assert responses[-1]["result"]["status"] == "library_review"
    stored = service.store.files_dir / f"{capture_id}.txt"
    assert stored.read_bytes() == body


def test_native_host_rejects_an_unapproved_origin_before_service_construction(monkeypatch, capsys):
    from core.app.browser_capture import service as service_module

    monkeypatch.setattr(service_module, "BrowserCaptureService", lambda *a, **k: pytest.fail("service must not start"))
    assert run_native_host(["chrome-extension://untrusted-extension/"]) == 2
    assert "origin is not allowed" in capsys.readouterr().err
    assert EXTENSION_ORIGIN == f"chrome-extension://{EXTENSION_ID}/"
    assert NATIVE_HOST_NAME == "com.callimachus.browser_capture"


def test_native_library_save_requires_positive_registration(work_area):
    from core.infra.db import ExecutionAssuranceRecord, RunRepository
    profile = work_area / "standalone"
    host = BrowserCaptureService(profile, environ={"CITATION_VERIFIER_STATE_DIR": ""}, native_origin=EXTENSION_ORIGIN)
    message = _message(
        "library_bibliography_save", submission_id=str(uuid.uuid4()), operator_attested=True,
        reason="Checked the source.", metadata={"doi": "10.1000/closed-gui", "title": "Closed GUI"},
    )
    refused = host.handle_message(message)
    assert not refused["ok"] and "reconnect" in refused["error"]
    assert not (profile / "storage").exists()
    from core.app.browser_capture.library_writer import provision
    provision(BrowserCaptureService(profile, environ={"CITATION_VERIFIER_STATE_DIR": ""}))
    saved = host.handle_message(message)
    assert saved["ok"] and saved["result"]["status"] == "saved", saved
    run = RunRepository.create(
        str(profile / "runs" / "protected"), run_id="protected", input_path="paper.pdf", input_sha256="b" * 64,
        accuracy="standard", style=None, model_id=None, http_profile="default", challenge_mode="off",
        fixture_fingerprint="fixture", execution_assurance=ExecutionAssuranceRecord("agent", "agent_attested", agent_identity="codex"),
    )
    run.close()
    refused = host.handle_message({**message, "submission_id": str(uuid.uuid4())})
    assert not refused["ok"] and "protected profile" in refused["error"]


@pytest.mark.skipif(not Path("/proc/self/stat").is_file(), reason="official process attestation requires Linux")
def test_closed_gui_protected_library_writer(work_area):
    import socketserver
    import subprocess
    import sys
    import threading
    from core.app.browser_capture.library_writer import provision
    from core.fetch.storage import content_store
    from core.infra.db import ExecutionAssuranceRecord, RunRepository
    from core.infra.integrity import FileAuthority, RunIntegrityGate
    from core.infra.integrity.client import AUTHORITY_PROTOCOL_VERSION, receive_frame, send_frame
    from core.infra.integrity.service import WorkerCapabilityRegistry, _peer_credentials, dispatch_request
    from tests.infra.integrity.test_gate import _DirectClient

    profile = work_area / "profile"
    run = str(profile / "runs" / "first-protected")
    for location, assurance in (
        (run, ExecutionAssuranceRecord("agent", "agent_attested", agent_identity="codex")),
        (str(profile / "runs" / "newer-standalone"), None),
    ):
        repo = RunRepository.create(
            location, run_id=Path(location).name, input_path="paper.pdf", input_sha256="a" * 64,
            accuracy="standard", style=None, model_id=None, http_profile="default",
            challenge_mode="off", fixture_fingerprint="fixture", execution_assurance=assurance,
        )
        try:
            repo.update_run_status("paused")
        finally:
            repo.close()
    # Keep sockaddr_un within its length limit even in a deeply nested checkout.
    address = f"/proc/self/cwd/.chrome-authority-{uuid.uuid4().hex}.sock"
    settings = {"CITATION_VERIFIER_STATE_DIR": str(work_area / "state"), "CITATION_VERIFIER_INTEGRITY_SOCKET": address}
    desktop = BrowserCaptureService(profile, environ=settings)
    runner = Path(__file__).resolve().parents[1] / "run.py"
    registration = subprocess.run(
        [sys.executable, str(runner), "--register-browser-library", str(profile)],
        env={**os.environ, **settings}, capture_output=True, timeout=30,
    )
    assert registration.returncode == 0, registration.stderr
    provision(BrowserCaptureService(profile, environ={"CITATION_VERIFIER_STATE_DIR": ""}))
    host = BrowserCaptureService(profile, environ={"CITATION_VERIFIER_STATE_DIR": ""}, native_origin=EXTENSION_ORIGIN)
    content_store.preflight(run, settings)
    authority_root = work_area / "authority"
    authority_root.mkdir()
    key = authority_root / "key"
    key.write_text("a" * 64, encoding="ascii")
    key.chmod(0o600)
    authority = FileAuthority(
        authority_root=str(authority_root), key_file=str(key), protected_root=str(profile),
        content_store_root=content_store.storage_root(run, settings), authority_id="chrome-test",
        enforce_permissions=False,
    )
    gate = RunIntegrityGate(_DirectClient(authority))
    gate.client.enroll_content_store()
    gate.enroll(run)
    before = gate.preflight_content_store(run)["checkpoint"]["checkpoint_id"]
    metadata = {"title": "Closed GUI article", "doi": "10.1234/closed-gui", "year": 2024,
                "authors": [{"name": "Jane Doe"}]}
    text = ("Closed GUI article\nJane Doe\n2024\nhttps://doi.org/10.1234/closed-gui\n\n"
            + "This reviewed scientific paper contains the findings and conclusions. " * 18)
    capture = _upload(host, text.encode())
    reviewed = host.handle_message(_message(
        "library_review", capture_id=capture["capture_id"], operator_attested=True, source_tier="fulltext",
        reason="Checked the title and identifier against the article.", metadata=metadata,
    ))
    assert reviewed["ok"], reviewed
    save = _message("library_save", capture_id=capture["capture_id"])
    from core.app.browser_capture.install import _host_launcher
    launcher = _host_launcher(profile)

    def native_save(message):
        body = json.dumps(message).encode()
        completed = subprocess.run(
            [str(launcher), EXTENSION_ORIGIN], input=struct.pack("<I", len(body)) + body,
            capture_output=True, timeout=60, env={k: v for k, v in os.environ.items() if k not in settings},
        )
        assert completed.returncode == 0, completed.stderr
        response, = _wire_frames(completed.stdout)
        return response

    refused = native_save(save)
    assert not refused["ok"] and "authority" in refused["error"], refused
    assert gate.preflight_content_store(run)["checkpoint"]["checkpoint_id"] == before

    # Exercise the real transport, peer credentials and official process attestor.
    # OS service-account separation is qualified separately in deployment.
    capabilities = WorkerCapabilityRegistry()
    fail_commit = False

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            pid, uid, _ = _peer_credentials(self.request)
            request = receive_frame(self.request)
            try:
                if fail_commit and request["operation"] == "content_store_commit_transition":
                    raise RuntimeError("interrupted store checkpoint")
                result = dispatch_request(authority, request, peer_uid=uid, peer_pid=pid,
                                          trusted_writer_uids=frozenset({os.getuid()}), worker_capabilities=capabilities)
                response = {"ok": True, "result": result}
            except Exception as exc:
                response = {"ok": False, "message": str(exc)}
            send_frame(self.request, {"version": AUTHORITY_PROTOCOL_VERSION, **response})

    try:
        with socketserver.UnixStreamServer(address, Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                def recover():
                    recovered = authority.recover_pipeline_transition(
                        run, caller_role="trusted_writer", authenticated_caller=f"uid:{os.getuid()}",
                        authenticated_process="process:test-recovery",
                    )
                    assert recovered["status"] == "recovered"

                fail_commit = True
                partial = native_save(save)
                assert not partial["ok"] and "checkpoint" in partial["error"], partial
                assert host._capture_row(capture["capture_id"])["library_item_id"] is None
                recover()
                assert content_store.find_reusable_parsed_text(run, metadata, tiers=("fulltext",), environ=settings) is None
                fail_commit = False
                inspected = native_save(_message("library_inspect", capture_id=capture["capture_id"]))
                assert inspected["ok"] and inspected["result"]["metadata"]["title"] == metadata["title"], inspected
                rechecked = native_save(_message(
                    "library_review", capture_id=capture["capture_id"], operator_attested=True, source_tier="abstract",
                    reason="Panel retry after interrupted checkpoint.", metadata={**metadata, "title": "Changed on retry"},
                ))
                assert rechecked["ok"] and rechecked["result"]["status"] == "library_reviewed", rechecked
                assert rechecked["result"]["source_tier"] == "fulltext"
                assert rechecked["result"]["metadata"]["title"] == metadata["title"]
                assert not rechecked["result"].get("finalizing_saved_content")
                saved = native_save(save)
                assert saved["ok"] and saved["result"]["status"] == "saved", saved
                assert host.handle_message(save)["result"]["capture_id"] == capture["capture_id"]
                assert gate.preflight_content_store(run)["status"] == "clean"
                bib = _message("library_bibliography_save", submission_id=str(uuid.uuid4()), operator_attested=True,
                               reason="Checked the bibliography.", metadata={"title": "Separate title", "doi": "10.1000/other"})
                fail_commit = True
                uncommitted = host.handle_message(bib)
                assert not uncommitted["ok"], uncommitted
                assert host._bibliography_submission(bib["submission_id"])["status"] == "saving"
                fail_commit = False
                recover()
                retried = host.handle_message(bib)
                assert retried["ok"] and retried["result"]["status"] == "saved", retried
                assert gate.preflight(run)["status"] == gate.preflight_content_store(run)["status"] == "clean"
                assert content_store.find_reusable_parsed_text(run, metadata, tiers=("fulltext",), environ=settings)
            finally:
                server.shutdown()
                worker.join()
    finally:
        Path(address).unlink(missing_ok=True)


def test_protocol_requires_exact_version_and_rejects_unknown_identity_fields(work_area):
    service = _service(work_area)
    wrong_version = service.handle_message({"id": "x", "version": True, "type": "hello"})
    extra_identity = service.handle_message(_message(
        "identity_decision", request_id=str(uuid.uuid4()),
        target_sha256="0" * 64, action="attest_identity", reason="checked",
        override_verified=True,
    ))
    invalid_digest = service.handle_message(_message(
        "identity_decision", request_id=str(uuid.uuid4()),
        target_sha256=123, action="attest_identity", reason="checked",
    ))
    assert not wrong_version["ok"] and "version" in wrong_version["error"]
    assert not extra_identity["ok"] and "unsupported fields" in extra_identity["error"]
    assert not invalid_digest["ok"] and "SHA-256" in invalid_digest["error"]


def test_app_open_persists_one_active_handoff_without_putting_job_data_in_the_url(work_area, monkeypatch):
    service = _service(work_area)
    from core.app.browser_capture import install
    from core.infra.platforms.browser_host import windows

    opened_commands = []
    handoffs_at_launch = []
    store_id = "ihplplepapoplfahhebbagdinndnpobk"
    profile_base = work_area / "chrome"
    profile = profile_base / "Profile 2"
    profile.mkdir(parents=True)
    (profile / "Secure Preferences").write_text(json.dumps({
        "extensions": {"settings": {store_id: {"path": f"{store_id}/1.0.0_0"}}},
    }), encoding="utf-8")
    monkeypatch.setattr(install, "_native_platform", lambda: windows)
    monkeypatch.setattr(windows, "profile_base", lambda: profile_base)
    monkeypatch.setattr(install, "_chrome_binary", lambda: "chrome-test")

    def record_launch(command, **_kwargs):
        pending = service.handle_message(_message("pending"))
        handoffs_at_launch.append(pending["result"]["active_handoff"])
        opened_commands.append(command)

    monkeypatch.setattr(install.subprocess, "Popen", record_launch)

    library_request = queue_library_capture(service=service)
    library_open = service.open_in_browser(library_request["request_id"])
    assert library_open["opened"] is True
    assert opened_commands[-1] == [
        "chrome-test", "--profile-directory=Profile 2",
        f"chrome-extension://{store_id}/panel.html",
    ]
    first_token = library_open["activation_token"]
    first_pending = service.handle_message(_message("pending"))
    assert first_pending["ok"]
    first_handoff = first_pending["result"]["active_handoff"]
    assert first_handoff == {
        "active_request_id": library_request["request_id"],
        "activation_token": first_token,
        "activated_at": library_open["activated_at"],
    }

    task_request_id = str(uuid.uuid4())
    now = utc_now()
    with _connection(service.store) as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,run_dir,ref_id,task_id,task_generation,task_kind,open_url,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (task_request_id, "task", "queued", str(work_area / "run"), "ref-1", "task-1", 1, "fetch", "https://example.test/paper?access_token=secret", now, now),
        )
    task_open = service.open_task_source(task_request_id)
    assert task_open["opened"] is True
    assert opened_commands[-1] == [
        "chrome-test", "--profile-directory=Profile 2", "--new-tab",
        "https://example.test/paper",
    ]
    assert all(task_request_id not in arg for arg in opened_commands[-1])
    assert all(task_open["activation_token"] not in arg for arg in opened_commands[-1])
    assert all(EXTENSION_ORIGIN not in arg for arg in opened_commands[-1])
    assert handoffs_at_launch[-1]["active_request_id"] == task_request_id
    assert handoffs_at_launch[-1]["activation_token"] == task_open["activation_token"]
    assert task_open["activation_token"] != first_token
    current = service.handle_message(_message("pending"))["result"]["active_handoff"]
    assert current["active_request_id"] == task_request_id
    assert current["activation_token"] == task_open["activation_token"]


def test_failed_browser_launch_clears_the_activation_handoff(work_area, monkeypatch):
    service = _service(work_area)
    from core.app.browser_capture import install

    request = queue_library_capture(service=service)
    monkeypatch.setattr(install, "open_browser_url", lambda *_args, **_kwargs: {"opened": False, "reason": "chrome_not_found"})
    with pytest.raises(ValueError, match="Google Chrome could not be opened"):
        service.open_in_browser(request["request_id"])
    pending = service.handle_message(_message("pending"))
    assert pending["ok"]
    assert pending["result"]["active_handoff"] is None


def test_parallel_guided_launch_receipts_survive_another_launch_failure(work_area, monkeypatch):
    service = _service(work_area)
    from core.app.browser_capture import install
    from core.app.browser_capture import service as service_module

    request_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    raw_urls = [
        "https://publisher.example/one?article=1&access_token=first-secret#page=2",
        "https://publisher.example/two?article=2&access_token=second-secret#page=3",
    ]
    now = utc_now()
    with _connection(service.store) as connection:
        for index, (request_id, raw_url) in enumerate(zip(request_ids, raw_urls), start=1):
            connection.execute(
                "INSERT INTO capture_requests(request_id,mode,status,run_dir,ref_id,task_id,task_generation,task_kind,open_url,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    request_id, "task", "queued", str(work_area / "run"),
                    f"ref-{index}", f"fetch:{index}", 1, "fetch", raw_url, now, now,
                ),
            )
            monkeypatch.setitem(service_module._ACTIVE_NAVIGATION_URLS, request_id, raw_url)

    receipts_during_launch = []
    opened_urls = []

    def open_url(url, **_kwargs):
        opened_urls.append(url)
        response = service.handle_message(_message("pending"))
        assert response["ok"]
        receipts_during_launch.append(response["result"]["guided_handoffs"])
        if url == raw_urls[1]:
            return {"opened": False, "reason": "chrome_not_found"}
        return {"opened": True}

    monkeypatch.setattr(install, "open_browser_url", open_url)
    first = service.open_task_source(request_ids[0])
    with pytest.raises(ValueError, match="Google Chrome could not be opened"):
        service.open_task_source(request_ids[1])

    assert len(receipts_during_launch[0]) == 1
    assert {item["active_request_id"] for item in receipts_during_launch[1]} == set(request_ids)
    assert len(receipts_during_launch[1]) == 2
    assert all(request_id not in url for request_id in request_ids for url in opened_urls)
    launch_tokens = {
        item["activation_token"]
        for launch_receipts in receipts_during_launch
        for item in launch_receipts
    }
    assert all(token not in url for token in launch_tokens for url in opened_urls)

    pending = service.handle_message(_message("pending"))
    assert pending["ok"]
    receipts = pending["result"]["guided_handoffs"]
    assert len(receipts) == 1
    receipt = receipts[0]
    assert receipt["active_request_id"] == request_ids[0]
    assert receipt["activation_token"] == first["activation_token"]
    assert len(receipt["activated_at"].split(".", 1)[1].split("+", 1)[0]) == 6
    assert receipt["navigation_url"] == (
        "https://publisher.example/one?article=1&access_token=%5Bredacted%5D"
    )
    assert "first-secret" not in json.dumps(receipts)
    assert "second-secret" not in json.dumps(receipts)

    with _connection(service.store) as connection:
        connection.execute(
            "UPDATE capture_requests SET status='completed' WHERE request_id=?",
            (request_ids[0],),
        )
    assert service.handle_message(_message("pending"))["result"]["guided_handoffs"] == []
    assert service.store.guided_handoffs() == []


def test_reopening_a_guided_request_keeps_only_the_newest_launch_receipt(work_area, monkeypatch):
    # A second "Open in Chrome" for one request (e.g. after the browser was
    # closed) must not leave two same-URL receipts: the extension cannot pick
    # between them and the reopened tab would fall back to the Library.
    service = _service(work_area)
    from core.app.browser_capture import install
    from core.app.browser_capture import service as service_module

    request_id = str(uuid.uuid4())
    raw_url = "https://publisher.example/article/1"
    now = utc_now()
    with _connection(service.store) as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,run_dir,ref_id,task_id,task_generation,task_kind,open_url,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (request_id, "task", "queued", str(work_area / "run"), "ref-1", "fetch:1", 1, "fetch", raw_url, now, now),
        )
    monkeypatch.setitem(service_module._ACTIVE_NAVIGATION_URLS, request_id, raw_url)
    monkeypatch.setattr(install, "open_browser_url", lambda *_args, **_kwargs: {"opened": True})

    first = service.open_task_source(request_id)
    second = service.open_task_source(request_id)

    receipts = service.handle_message(_message("pending"))["result"]["guided_handoffs"]
    assert [item["activation_token"] for item in receipts] == [second["activation_token"]]
    assert first["activation_token"] != second["activation_token"]


def test_identity_rejection_rolls_back_if_handoff_cleanup_aborts(work_area):
    service = _service(work_area)
    request_id = str(uuid.uuid4())
    decision_id = str(uuid.uuid4())
    activation_token = str(uuid.uuid4())
    now = utc_now()
    with _connection(service.store) as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,created_at,updated_at) "
            "VALUES(?,'identity','decision_pending',?,?)",
            (request_id, now, now),
        )
    service.store.activate_request(
        request_id, activation_token, now,
        navigation_url="https://publisher.example/paper",
    )
    with _connection(service.store) as connection:
        connection.execute(
            "INSERT INTO identity_decisions(decision_id,request_id,ref_id,task_id,task_generation,"
            "target_sha256,action,reason,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                decision_id, request_id, "r1", "identity:r1", 1, "0" * 64,
                "attest_identity", "test rejection", "pending", now, now,
            ),
        )
        connection.execute(
            "CREATE TRIGGER abort_active_handoff_delete "
            "BEFORE DELETE ON active_capture_handoff "
            "BEGIN SELECT RAISE(ABORT, 'blocked handoff cleanup'); END",
        )

    with _connection(service.store) as connection:
        before = (
            tuple(connection.execute(
                "SELECT status,updated_at FROM capture_requests WHERE request_id=?", (request_id,),
            ).fetchone()),
            tuple(connection.execute(
                "SELECT status,result_reason,updated_at FROM identity_decisions WHERE decision_id=?",
                (decision_id,),
            ).fetchone()),
            tuple(connection.execute(
                "SELECT active_request_id,activation_token,activated_at "
                "FROM active_capture_handoff WHERE singleton=1",
            ).fetchone()),
        )
    receipts_before = service.store.guided_handoffs()

    with pytest.raises(sqlite3.IntegrityError, match="blocked handoff cleanup"):
        service.ack_identity_decision(decision_id, "rejected")

    with _connection(service.store) as connection:
        after = (
            tuple(connection.execute(
                "SELECT status,updated_at FROM capture_requests WHERE request_id=?", (request_id,),
            ).fetchone()),
            tuple(connection.execute(
                "SELECT status,result_reason,updated_at FROM identity_decisions WHERE decision_id=?",
                (decision_id,),
            ).fetchone()),
            tuple(connection.execute(
                "SELECT active_request_id,activation_token,activated_at "
                "FROM active_capture_handoff WHERE singleton=1",
            ).fetchone()),
        )
    assert after == before
    assert service.store.guided_handoffs() == receipts_before


def test_guided_sources_and_attach_require_current_paused_session_and_explicit_replacement(
    work_area, monkeypatch,
):
    from types import SimpleNamespace

    from core.app import guided_fetch as guided_fetch_module
    from core.app.browser_capture import service as service_module
    from core.infra.db.repository import RunRepository

    service = _service(work_area)
    session_id = str(uuid.uuid4())
    run_dir = work_area / "guided-attach-run"
    inventory = {
        "run": {"phase": "fetch", "status": "paused"},
        "staged_sources": [{"ref_id": "r2", "display_name": "draft.pdf"}],
        "references": [
            {
                "ref_id": "r1", "ref_number": 1,
                "parsed": {
                    "title": "", "raw_entry": "Lovelace A (2020) A stored citation.",
                    "authors": [{"given": "Ada", "family": "Lovelace"}],
                    "year": 2020, "doi": None,
                },
                "resolve": {
                    "resolved_identifier": {"type": "doi", "value": "10.5555/resolved"},
                },
                "fetch": {"tier": "fulltext", "tasks": [], "pending_tasks": []},
            },
            {
                "ref_id": "r2", "ref_number": 2,
                "parsed": {"title": "Challenge source", "authors": [], "year": None},
                "resolve": {},
                "fetch": {
                    "tier": None, "tasks": [],
                    "pending_tasks": [{"task_id": "fetch:r2", "task_kind": "fetch"}],
                },
            },
            {
                "ref_id": "r3", "ref_number": 3,
                "parsed": {"title": "Refuted no-text source", "raw_entry": "Smith J (2020) Refuted source."},
                "resolve": {"reference_status_tag": "suspected_fabricated", "fabrication_risk": "high"},
                "bibliographic_concern": {"level": "reference_refuted"},
                "fabrication_suspicion": {"suspected": True, "fabrication_risk": "high"},
                "fetch": {"tier": None, "tasks": [], "pending_tasks": []},
            },
        ],
    }
    run_state = {"status": "paused", "active_session": None}

    class ReadOnlyRun:
        def get_run(self):
            return SimpleNamespace(phase="fetch", status=run_state["status"])

        def get_active_session(self):
            return run_state["active_session"]

        def close(self):
            pass

    monkeypatch.setattr(
        RunRepository, "open_readonly",
        classmethod(lambda _cls, _path: ReadOnlyRun()),
    )
    monkeypatch.setattr(
        guided_fetch_module, "build_source_inventory",
        lambda _run_dir, **_kwargs: inventory,
    )
    assert service.store.refresh_active_guided_session(session_id, run_dir)
    assert not service.store.refresh_active_guided_session(
        str(uuid.uuid4()), work_area / "other-guided-run",
    )
    assert service.store.active_guided_session()["session_id"] == session_id

    listed = service.handle_message(_message("guided_sources"))
    assert listed["ok"], listed
    result = listed["result"]
    assert result["session_id"] == session_id
    by_ref = {source["ref_id"]: source for source in result["sources"]}
    assert by_ref["r1"] == {
        "ref_id": "r1", "title": "Lovelace A (2020) A stored citation.",
        "authors": ["Ada Lovelace"], "year": 2020, "doi": "10.5555/resolved",
        "tier": "fulltext", "can_select": True, "requires_replacement": True,
    }
    assert by_ref["r2"]["can_select"] is True
    assert by_ref["r2"]["tier"] == "none"
    assert by_ref["r2"]["requires_replacement"] is True
    assert by_ref["r3"]["can_select"] is True
    assert by_ref["r3"]["tier"] == "none"
    assert by_ref["r3"]["requires_replacement"] is False

    queued_request_ids = {
        "r1": str(uuid.uuid4()), "r2": str(uuid.uuid4()), "r3": str(uuid.uuid4()),
    }
    queued_task_ids = {
        "r1": "fetch:r1-replacement", "r2": "fetch:r2", "r3": "fetch:r3-manual",
    }
    queue_calls = []

    def queue(run_path, ref_id, *, service):
        queue_calls.append((run_path, ref_id))
        return {
            "status": "queued", "mode": "task", "request_id": queued_request_ids[ref_id],
            "ref_id": ref_id, "task_id": queued_task_ids[ref_id],
        }

    task_requests = []
    flagged_task_requests = []

    def request_fulltext(
        run_path, ref_id, *, replace_existing=False, allow_flagged_no_text=False,
    ):
        task_requests.append((run_path, ref_id, replace_existing))
        if allow_flagged_no_text:
            flagged_task_requests.append((run_path, ref_id))
            return "fetch:r3-manual"
        return "fetch:r1-replacement"

    monkeypatch.setattr(service_module, "queue_task_capture", queue)
    monkeypatch.setattr(
        "core.app.commands.tasks.request_guided_fulltext", request_fulltext,
    )

    no_replacement = service.handle_message(_message(
        "guided_attach", session_id=session_id, ref_id="r2", replace_existing=False,
    ))
    assert not no_replacement["ok"]
    assert "replacement intent" in no_replacement["error"]
    assert queue_calls == [] and task_requests == []

    wrong_session = service.handle_message(_message(
        "guided_attach", session_id=str(uuid.uuid4()), ref_id="r2", replace_existing=True,
    ))
    assert not wrong_session["ok"]
    assert "session" in wrong_session["error"]
    assert queue_calls == [] and task_requests == []

    path_supplied = service.handle_message(_message(
        "guided_attach", session_id=session_id, ref_id="r2",
        replace_existing=True, file_path=str(work_area / "untrusted.pdf"),
    ))
    assert not path_supplied["ok"]
    assert "unsupported fields" in path_supplied["error"]
    assert queue_calls == [] and task_requests == []

    run_state["status"] = "running"
    assert service.handle_message(_message("guided_sources"))["result"] == {
        "session_id": None, "sources": [],
    }
    not_paused = service.handle_message(_message(
        "guided_attach", session_id=session_id, ref_id="r2", replace_existing=True,
    ))
    assert not not_paused["ok"]
    assert queue_calls == [] and task_requests == []
    run_state["status"] = "paused"

    staged_pending_task = service.handle_message(_message(
        "guided_attach", session_id=session_id, ref_id="r2", replace_existing=True,
    ))
    assert staged_pending_task["ok"], staged_pending_task
    assert staged_pending_task["result"]["request"]["task_id"] == "fetch:r2"
    assert queue_calls == [(str(run_dir.resolve()), "r2")]
    assert task_requests == []

    replacement = service.handle_message(_message(
        "guided_attach", session_id=session_id, ref_id="r1", replace_existing=True,
    ))
    assert replacement["ok"], replacement
    assert replacement["result"]["request"]["task_id"] == "fetch:r1-replacement"
    assert task_requests == [(str(run_dir.resolve()), "r1", True)]
    assert queue_calls[-1] == (str(run_dir.resolve()), "r1")

    flagged_manual = service.handle_message(_message(
        "guided_attach", session_id=session_id, ref_id="r3", replace_existing=False,
    ))
    assert flagged_manual["ok"], flagged_manual
    assert flagged_manual["result"]["request"]["task_id"] == "fetch:r3-manual"
    assert flagged_task_requests == [(str(run_dir.resolve()), "r3")]
    assert queue_calls[-1] == (str(run_dir.resolve()), "r3")

    run_state["active_session"] = SimpleNamespace(session_id="run-session")
    assert service.handle_message(_message("guided_sources"))["result"] == {
        "session_id": None, "sources": [],
    }
    service.store.clear_active_guided_session(session_id)
    assert service.handle_message(_message("guided_sources"))["result"] == {
        "session_id": None, "sources": [],
    }


@pytest.mark.parametrize("race", ["phase", "session"], ids=["run-resumes", "lease-replaced"])
def test_guided_sources_revalidate_run_after_inventory_load(work_area, monkeypatch, race):
    from core.app import guided_fetch as guided_fetch_module
    from core.infra.db import RunRepository

    run_dir = work_area / "guided-inventory-race"
    repo = RunRepository.create(
        str(run_dir), run_id="guided-inventory-race", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="guided-inventory-race",
    )
    repo.replace_parse_payload(claims=[], references=[], citations=[])
    repo.update_run_phase("fetch")
    repo.update_run_status("paused")
    repo.close()

    service = _service(work_area)
    session_id = str(uuid.uuid4())
    assert service.store.refresh_active_guided_session(session_id, run_dir)
    replacement_id = str(uuid.uuid4())
    original_build = guided_fetch_module.build_source_inventory
    inventory_calls = []

    def build_then_race(run_path, **kwargs):
        inventory_calls.append(str(Path(run_path).resolve()))
        inventory = original_build(run_path, **kwargs)
        if race == "phase":
            changed = RunRepository.open(run_path)
            try:
                changed.update_run_status("running")
            finally:
                changed.close()
        else:
            service.store.clear_active_guided_session(session_id)
            assert service.store.refresh_active_guided_session(replacement_id, run_dir)
        return inventory

    monkeypatch.setattr(guided_fetch_module, "build_source_inventory", build_then_race)
    response = service.handle_message(_message("guided_sources"))

    assert response["ok"], response
    assert response["result"] == {"session_id": None, "sources": []}
    assert inventory_calls == [str(run_dir.resolve())]


def test_guided_session_links_a_run_whose_source_list_exceeds_the_message_limit(work_area, monkeypatch):
    from core.app import guided_fetch as guided_fetch_module
    from core.infra.db import RunRepository

    run_dir = work_area / "guided-many-sources"
    repo = RunRepository.create(
        str(run_dir), run_id="guided-many-sources", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="guided-many-sources",
    )
    repo.replace_parse_payload(claims=[], citations=[], references=[
        {
            "id": f"r{number}", "ref_number": number, "raw_entry": f"Doe J. Source {number}. 2020.",
            "title": f"Source {number} " + "of a very long title " * 100, "source_type": "article",
        }
        for number in range(1, 601)
    ])
    repo.update_run_phase("fetch")
    repo.update_run_status("paused")
    repo.close()
    service = BrowserCaptureService(
        work_area / "appdata", environ={}, native_origin=EXTENSION_ORIGIN,
    )
    session_id = str(uuid.uuid4())
    inventories = []
    build_inventory = guided_fetch_module.build_source_inventory
    monkeypatch.setattr(
        guided_fetch_module, "build_source_inventory",
        lambda *args, **kwargs: inventories.append(args) or build_inventory(*args, **kwargs),
    )

    def ask(operation, **fields):
        body = json.dumps(_message(operation, **fields)).encode()
        output = io.BytesIO()
        assert _serve(io.BytesIO(struct.pack("<I", len(body)) + body), output, service) == 0
        [reply] = _wire_frames(output.getvalue())
        return reply

    assert ask("guided_session")["result"] == {"session_id": None}, "no Fetch window"
    assert service.store.refresh_active_guided_session(session_id, run_dir)
    assert service.store.last_seen() is not None

    assert ask("guided_session")["result"] == {"session_id": session_id}
    assert service._guided_fetch_status()["linked"] is False, "only the acknowledgement links"
    assert ask("guided_session_ack", session_id=session_id)["ok"]
    assert service._guided_fetch_status()["linked"] is True
    assert inventories == []
    refused = ask("guided_sources")
    assert not refused["ok"]
    assert "exceeds" in refused["error"]
    assert len(inventories) == 1

    unexpected = ask("guided_session", session_id=session_id)
    assert not unexpected["ok"]
    assert "unsupported fields" in unexpected["error"]
    repo = RunRepository.open(str(run_dir))
    repo.update_run_status("active")
    repo.close()
    assert ask("guided_session")["result"] == {"session_id": None}, "the run goes on"
    service.store.clear_active_guided_session(session_id)
    assert ask("guided_session")["result"] == {"session_id": None}


def test_guided_session_lease_expires_after_heartbeat_stops(work_area):
    service = _service(work_area)
    session_id = str(uuid.uuid4())
    expired = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    service.store.guided_session_file.write_text(json.dumps({
        "session_id": session_id,
        "run_dir": str((work_area / "paused-run").resolve()),
        "heartbeat_at": expired,
    }), encoding="utf-8")
    assert service.store.active_guided_session() is None


def test_chunk_retry_repairs_body_when_sqlite_update_rolls_back(work_area):
    service = _service(work_area)
    body = b"retry-safe source bytes"
    capture_id = str(uuid.uuid4())
    begin = service.handle_message(_message(
        "begin", capture_id=capture_id, request_id=None,
        file_name="retry.txt", content_type="text/plain", source_url=None,
        role="main", size=len(body), sha256=hashlib.sha256(body).hexdigest(),
    ))
    assert begin["ok"]
    chunk = _message("chunk", capture_id=capture_id, sequence=0, data=base64.b64encode(body).decode("ascii"))
    with _connection(service.store) as connection:
        connection.execute(
            "CREATE TRIGGER injected_chunk_failure BEFORE UPDATE OF next_sequence ON capture_uploads "
            "BEGIN SELECT RAISE(ABORT,'injected chunk failure'); END"
        )
    failed = service.handle_message(chunk)
    assert not failed["ok"] and "injected chunk failure" in failed["error"]
    with _connection(service.store) as connection:
        connection.execute("DROP TRIGGER injected_chunk_failure")
    retried = service.handle_message(chunk)
    assert retried["ok"], retried
    assert retried["result"]["bytes_received"] == len(body)
    part = service.store.uploads_dir / f"{capture_id}.part"
    assert part.read_bytes() == body


def test_commit_retry_recovers_file_moved_before_sqlite_insert(work_area):
    service = _service(work_area)
    body = b"commit recovery source"
    capture_id = str(uuid.uuid4())
    _upload_without_commit(service, capture_id, body)
    with _connection(service.store) as connection:
        connection.execute(
            "CREATE TRIGGER injected_commit_failure BEFORE INSERT ON captures "
            "BEGIN SELECT RAISE(ABORT,'injected commit failure'); END"
        )
    commit = _message("commit", capture_id=capture_id)
    failed = service.handle_message(commit)
    assert not failed["ok"] and "injected commit failure" in failed["error"]
    final = service.store.files_dir / f"{capture_id}.txt"
    assert final.read_bytes() == body
    with _connection(service.store) as connection:
        connection.execute("DROP TRIGGER injected_commit_failure")
    recovered = service.handle_message(commit)
    assert recovered["ok"], recovered
    assert recovered["result"]["status"] == "library_review"
    assert service.handle_message(commit)["result"] == recovered["result"]
    with _connection(service.store) as connection:
        assert connection.execute("SELECT COUNT(*) FROM captures WHERE capture_id=?", (capture_id,)).fetchone()[0] == 1


def _upload_without_commit(service: BrowserCaptureService, capture_id: str, body: bytes):
    begin = service.handle_message(_message(
        "begin", capture_id=capture_id, request_id=None,
        file_name="recover.txt", content_type="text/plain", source_url=None,
        role="main", size=len(body), sha256=hashlib.sha256(body).hexdigest(),
    ))
    assert begin["ok"]
    chunk = service.handle_message(_message("chunk", capture_id=capture_id, sequence=0, data=base64.b64encode(body).decode("ascii")))
    assert chunk["ok"]


def _directory_link(link: Path, target: Path) -> None:
    """A junction on Windows (no privilege needed), a symlink elsewhere."""
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory link creation unavailable: {exc}")


def _remove_directory_link(link: Path) -> None:
    os.rmdir(link) if os.name == "nt" else link.unlink()


@pytest.mark.parametrize("below", [".", "data"], ids=["data-folder-is-link", "parent-is-link"])
def test_store_follows_the_users_link_to_the_data_folder(work_area, below):
    real = work_area / "real-root"
    (real / below).mkdir(parents=True, exist_ok=True)
    linked = work_area / "linked-root"
    _directory_link(linked, real)
    try:
        store = CaptureStore(linked / below)
        store.prepare()
        assert store.root == (real / below).resolve()
        assert store.database.is_file()
    finally:
        _remove_directory_link(linked)


@pytest.mark.parametrize("planted", ["browser_capture", "browser_capture/uploads"])
def test_store_rejects_a_link_planted_below_the_data_folder(work_area, planted):
    root = work_area / "data"
    outside = work_area / "outside"
    outside.mkdir()
    link = root / planted
    link.parent.mkdir(parents=True)
    _directory_link(link, outside)
    try:
        with pytest.raises(ValueError, match="symbolic link or junction"):
            CaptureStore(root).prepare()
    finally:
        _remove_directory_link(link)


def test_capture_queued_before_the_data_folder_moved_behind_a_link_is_readable(work_area):
    from core.app.browser_capture.validation import _safe_file

    real = work_area / "real-root"
    files = real / "browser_capture" / "files"
    files.mkdir(parents=True)
    (files / "a.txt").write_bytes(b"body")
    linked = work_area / "linked-root"
    _directory_link(linked, real)
    try:
        stored = linked / "browser_capture" / "files" / "a.txt"
        assert _safe_file(stored, files.resolve()) == (files / "a.txt").resolve()
    finally:
        _remove_directory_link(linked)


def test_refused_upload_leaves_no_part_file(work_area):
    service = _service(work_area)
    capture_id = str(uuid.uuid4())
    assert service.handle_message(_message(
        "begin", capture_id=capture_id, request_id=None, file_name="a.txt",
        content_type="text/plain", source_url=None, role="main", size=3,
        sha256=hashlib.sha256(b"abc").hexdigest(),
    ))["ok"]
    assert service.handle_message(_message(
        "chunk", capture_id=capture_id, sequence=0, data=base64.b64encode(b"xyz").decode(),
    ))["ok"]
    commit = _message("commit", capture_id=capture_id)

    assert "digest" in service.handle_message(commit)["error"]

    assert not list(service.store.uploads_dir.iterdir())
    with _connection(service.store) as connection:
        assert connection.execute("SELECT status FROM capture_uploads").fetchone()[0] == "rejected"
    assert not service.handle_message(commit)["ok"]


def test_host_start_clears_only_abandoned_uploads(work_area):
    from core.app.browser_capture.transfer import clear_abandoned_uploads

    service = _service(work_area)
    old, live, moved, done = (str(uuid.uuid4()) for _ in range(4))
    for capture_id in (old, live, moved, done):
        _upload_without_commit(service, capture_id, capture_id.encode())
    assert service.handle_message(_message("commit", capture_id=done))["ok"]
    uploads, files = service.store.uploads_dir, service.store.files_dir
    orphan = uploads / f"{uuid.uuid4()}.part"
    orphan.write_bytes(b"left behind")
    # Stopped between moving the body and recording the capture.
    shutil.copy(uploads / f"{moved}.part", files / f"{moved}.txt")
    long_ago = time.time() - 2 * 24 * 60 * 60
    for path in (uploads / f"{old}.part", uploads / f"{moved}.part", orphan, files / f"{done}.txt"):
        os.utime(path, (long_ago, long_ago))

    clear_abandoned_uploads(service.store)

    assert [path.name for path in uploads.iterdir()] == [f"{live}.part"]
    assert (files / f"{done}.txt").is_file()
    with _connection(service.store) as connection:
        rows = {row[0] for row in connection.execute("SELECT capture_id FROM capture_uploads")}
    assert rows == {live, moved}
    assert service.handle_message(_message("commit", capture_id=moved))["ok"]


def test_clearing_uploads_keeps_refusals_and_survives_an_interruption(work_area, monkeypatch):
    from core.app.browser_capture.transfer import clear_abandoned_uploads

    service = _service(work_area)
    refused, first, second = (str(uuid.uuid4()) for _ in range(3))
    for capture_id in (refused, first, second):
        _upload_without_commit(service, capture_id, capture_id.encode())
    uploads = service.store.uploads_dir
    with _connection(service.store) as connection:
        connection.execute("UPDATE capture_uploads SET status='rejected' WHERE capture_id=?", (refused,))
        connection.commit()
    long_ago = time.time() - 2 * 24 * 60 * 60
    for path in uploads.iterdir():
        os.utime(path, (long_ago, long_ago))
    unlink, seen = Path.unlink, []

    def killed(path, *args, **kwargs):
        if seen:
            raise KeyboardInterrupt
        seen.append(path)
        unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", killed)
        with pytest.raises(KeyboardInterrupt):
            clear_abandoned_uploads(service.store)
    clear_abandoned_uploads(service.store)

    assert list(uploads.iterdir()) == []
    with _connection(service.store) as connection:
        rows = connection.execute("SELECT capture_id,status FROM capture_uploads").fetchall()
    assert [tuple(row) for row in rows] == [(refused, "rejected")]


def test_native_host_that_cannot_start_answers_chrome_and_logs(work_area, monkeypatch):
    from core.app.browser_capture import host

    (work_area / "data").mkdir()
    (work_area / "data" / "browser_capture").write_bytes(b"not a folder")
    logged = []
    monkeypatch.setattr(host, "record_startup_diagnostic", logged.append)
    monkeypatch.setattr(host.sys, "platform", "linux")
    body = json.dumps(_message("hello")).encode()
    output = io.BytesIO()
    monkeypatch.setattr(host.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(struct.pack("<I", len(body)) + body)))
    monkeypatch.setattr(host.sys, "stdout", SimpleNamespace(buffer=output))

    assert host.run_native_host(["--profile", str(work_area / "data"), EXTENSION_ORIGIN]) == 2

    [reply] = _wire_frames(output.getvalue())
    assert reply["ok"] is False and reply["id"] == json.loads(body)["id"]
    assert "could not start" in reply["error"]
    assert logged == [reply["error"]]


def test_native_host_logs_a_repeated_start_failure_once(work_area, monkeypatch):
    from core.app import runtime_paths
    from core.app.browser_capture import host

    monkeypatch.setattr(runtime_paths, "user_data_root", lambda: work_area / "data")
    log = work_area / "data" / "logs" / "startup.log"
    body = json.dumps(_message("guided_session")).encode()

    def fail(reason):
        output = io.BytesIO()
        host._report_start_failure(reason, io.BytesIO(struct.pack("<I", len(body)) + body), output)
        [reply] = _wire_frames(output.getvalue())
        assert reply["ok"] is False and reason in reply["error"], "Chrome is always answered"

    def reasons():
        return [
            line.partition("host: ")[2]
            for line in log.read_text(encoding="utf-8").splitlines() if "host: " in line
        ]

    for reason in ("disk è full", "disk è full", "full", "two\nlines", "two\nlines", "disk è full"):
        fail(reason)
    assert reasons() == ["disk è full", "full", "two", "disk è full"]

    host.record_startup_diagnostic("Another message")
    fail("disk è full")
    assert reasons()[-2:] == ["disk è full", "disk è full"], "a failure after other news is written"


def test_task_confirmation_persists_reviewed_bibliography_in_typed_queue(work_area, monkeypatch):
    service = _service(work_area)
    request_id = str(uuid.uuid4())
    run_dir = str((work_area / "run").resolve())
    now = utc_now()
    with _connection(service.store) as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,run_dir,ref_id,task_id,task_generation,task_kind,open_url,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                request_id, "task", "queued", run_dir, "ref-1", "task-1", 1, "fetch",
                "https://publisher.example/paper.pdf", now, now,
            ),
        )
    body = b"Browser staged task source."
    capture = _upload(service, body, request_id=request_id)
    metadata = {
        "title": "Captured task title", "doi": "10.1234/capture.task", "year": 2025,
        "journal": "Review Journal", "volume": "8", "issue": "2", "pages": "11-19",
        "authors": [{"name": "Ada Lovelace", "given": "Ada", "family": "Lovelace", "orcid": "0000-0000-0000-0000"}],
        "editors": [{"name": "Grace Hopper", "given": "Grace", "family": "Hopper"}],
    }
    confirmed = service.handle_message(_message(
        "task_confirm", request_id=request_id, capture_id=capture["capture_id"],
        source_tier="fulltext", reason="This is the selected paper source.", metadata=metadata,
    ))
    assert confirmed["ok"], confirmed
    assert confirmed["result"]["capture"]["status"] == "awaiting_desktop_stage"
    queued = service.pending_task_captures(run_dir=run_dir)
    assert len(queued) == 1
    assert queued[0]["metadata"]["journal"] == "Review Journal"
    assert queued[0]["metadata"]["pages"] == "11-19"
    assert queued[0]["metadata"]["authors"] == metadata["authors"]
    assert queued[0]["metadata"]["editors"] == metadata["editors"]
    assert queued[0]["operator_confirmed"] is True

    from core.app.browser_capture import install
    monkeypatch.setattr(install, "open_browser_url", lambda *_args, **_kwargs: {"opened": True})
    service.open_task_source(request_id)
    service.ack_task_capture(capture["capture_id"], "staged")
    with pytest.raises(ValueError, match="status is invalid"):
        service.ack_task_capture(capture["capture_id"], "applied")
    assert service.pending_task_captures(run_dir=run_dir)[0]["status"] == "staged"
    pending_after_apply = service.handle_message(_message("pending"))
    assert pending_after_apply["ok"]
    assert any(item["request_id"] == request_id for item in pending_after_apply["result"]["requests"])


def test_rejected_task_capture_and_same_second_retry_keep_submission_order(work_area, monkeypatch):
    from core.app.browser_capture import service as capture_service

    service = _service(work_area)
    request_id = str(uuid.uuid4())
    run_dir = str((work_area / "run").resolve())
    timestamp = "2026-11-23T19:45:00+00:00"
    monkeypatch.setattr(capture_service, "utc_now", lambda: timestamp)
    with _connection(service.store) as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,run_dir,ref_id,task_id,"
            "task_generation,task_kind,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (request_id, "task", "queued", run_dir, "r1", "fetch:r1", 0, "fetch", timestamp, timestamp),
        )
    previous_id = "f0000000-0000-4000-a000-000000000001"
    retry_id = "10000000-0000-4000-a000-000000000002"

    def submit(capture_id):
        _upload(service, b"The selected source.", request_id=request_id, capture_id=capture_id)
        result = service.handle_message(_message(
            "task_confirm", request_id=request_id, capture_id=capture_id,
            source_tier="fulltext", reason="User selected this capture.",
        ))
        assert result["ok"], result

    submit(previous_id)
    service.ack_task_capture(previous_id, "rejected", reason="Desktop operator declined.")
    submit(retry_id)

    for command in ("pending", "status"):
        reply = service.handle_message(_message(command, request_id=request_id))
        assert reply["ok"], reply
        assert [(capture["capture_id"], capture["status"]) for capture in reply["result"]["captures"]] == [
            (previous_id, "rejected"), (retry_id, "awaiting_desktop_stage"),
        ]


@pytest.mark.parametrize(
    ("source_tier", "upgrade_abstract", "flagged_manual_source"),
    [
        ("fulltext", False, False),
        ("abstract", False, False),
        ("fulltext", True, False),
        ("fulltext", False, True),
    ],
    ids=("fulltext", "abstract", "upgrade-abstract", "flagged-manual-source"),
)
def test_applied_capture_status_comes_from_run_repository_after_gui_proceeds(
    work_area, monkeypatch, source_tier, upgrade_abstract, flagged_manual_source,
):
    from core.app.browser_capture import install
    from core.app.commands.tasks import request_guided_fulltext
    from core.app.guided_fetch import GuidedFetchController, build_source_inventory, source_payload
    from core.infra.db.repository import RunRepository
    from core.infra.db.task_storage import _FETCH_REFERENCE_FIELDS
    from core.parse.parsing_common import _make_reference

    service = _service(work_area)
    run_dir = work_area / f"task-lifecycle-run-{source_tier}"
    repo = RunRepository.create(
        str(run_dir), run_id=f"browser-capture-lifecycle-{source_tier}", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint=f"browser-capture-lifecycle-{source_tier}-{flagged_manual_source}",
    )
    reference = _make_reference(1, "Smith J (2020) A captured study. Journal of Tests 8(2): 11-19.")
    reference["id"] = "r1"
    reference["url"] = "https://publisher.example/paper.pdf?access_token=secret-token&signature=secret-signature"
    repo.replace_parse_payload(claims=[], references=[reference], citations=[])
    repo.upsert_resolve_result("r1", {
        "status": "unverified", "via": "fixture",
        "reference_status_tag": (
            "suspected_fabricated" if flagged_manual_source else "unverified"
        ),
        "fabrication_risk": "high" if flagged_manual_source else "unknown",
        "tag_reason": "fixture refutation remains recorded" if flagged_manual_source else None,
        "attempts": [],
    })
    if flagged_manual_source:
        repo.update_run_phase("fetch")
        repo.update_run_status("paused")
    if upgrade_abstract:
        repo.update_run_phase("fetch")
        repo.update_run_status("paused")
        abstract = b"An abstract is already available for the cited article."
        abstract_path = run_dir / "sources" / "parsed" / "initial-abstract.txt"
        abstract_path.parent.mkdir(parents=True, exist_ok=True)
        abstract_path.write_bytes(abstract)
        repo.store_source_text(
            source_text_id="original-abstract", ref_id="r1",
            identity_key="test:abstract-upgrade", tier="abstract", origin="user",
            stored_path="sources/parsed/initial-abstract.txt",
            sha256=hashlib.sha256(abstract).hexdigest(), char_count=len(abstract),
            source_ref="https://publisher.example/paper",
            identity_status="confirmed",
        )
    elif not flagged_manual_source:
        stored_reference = repo.get_reference("r1")
        resolved = repo.get_resolve_result("r1")
        repo.create_task(
            task_id="fetch:r1", slot="fetch", ref_id="r1",
            task_payload={
                "kind": "fetch", "status": "pending", "answer": None,
                "ref_id": "r1", "ref_number": 1,
                "reference": {
                    key: getattr(stored_reference, key) for key in _FETCH_REFERENCE_FIELDS
                },
                "source_identity": {
                    "reference_status_tag": resolved.reference_status_tag,
                    "fabrication_risk": resolved.fabrication_risk,
                    "tag_reason": resolved.tag_reason,
                    "matched_title": resolved.matched_title,
                    "metadata_match": None,
                },
                "instructions": "Supply a source.",
            },
        )
    repo.close()

    task_id = "fetch:r1"
    if flagged_manual_source:
        with pytest.raises(ValueError, match="eligible for full-text retrieval"):
            request_guided_fulltext(str(run_dir), "r1")
        task_id = request_guided_fulltext(
            str(run_dir), "r1", allow_flagged_no_text=True,
        )
        pending = build_source_inventory(
            str(run_dir), focus_ref_id="r1",
        )["references"][0]["fetch"]["pending_tasks"]
        assert len(pending) == 1 and pending[0]["task_id"] == task_id
    if upgrade_abstract:
        before = build_source_inventory(str(run_dir), focus_ref_id="r1")["references"][0]["fetch"]
        assert before["tier"] == "abstract" and before["pending_tasks"] == []
        task_id = request_guided_fulltext(str(run_dir), "r1")
        assert request_guided_fulltext(str(run_dir), "r1") == task_id
        after = build_source_inventory(str(run_dir), focus_ref_id="r1")["references"][0]["fetch"]
        assert [task["task_id"] for task in after["pending_tasks"]] == [task_id]
        assert after["tier"] == "abstract"

    queued = queue_task_capture(str(run_dir), "r1", service=service)
    request_id = queued["request_id"]
    assert queued["task_id"] == task_id
    assert type(queued["task_generation"]) is int
    assert queued["original_citation"]["url"] == "https://publisher.example/paper.pdf?access_token=%5Bredacted%5D&signature=%5Bredacted%5D"
    with _connection(service.store) as connection:
        durable_request = connection.execute(
            "SELECT open_url,citation_url FROM capture_requests WHERE request_id=?",
            (request_id,),
        ).fetchone()
    assert durable_request[0] == "https://publisher.example/paper.pdf"
    assert "secret-token" not in str(tuple(durable_request))
    assert "secret-signature" not in str(tuple(durable_request))
    from core.app.browser_capture import install
    opened_urls = []
    monkeypatch.setattr(
        install, "open_browser_url",
        lambda url, browser="chrome", *, guided=False: opened_urls.append(url) or {"opened": True},
    )
    service.open_task_source(request_id)
    assert opened_urls[-1] == "https://publisher.example/paper.pdf?access_token=secret-token&signature=secret-signature"
    body = b"Captured paper source contents.\n"
    capture = _upload(service, body, request_id=request_id)
    confirmed = service.handle_message(_message(
        "task_confirm", request_id=request_id, capture_id=capture["capture_id"],
        source_tier=source_tier, reason="Selected as the cited paper.", metadata={},
    ))
    assert confirmed["ok"], confirmed
    staged_capture = service.pending_task_captures(run_dir=str(run_dir))[0]
    assert staged_capture["status"] == "awaiting_desktop_stage"

    monkeypatch.setattr(install, "open_browser_url", lambda *_args, **_kwargs: {"opened": True})
    service.open_task_source(request_id)
    controller = GuidedFetchController(
        str(run_dir),
        admit=lambda target_run, task_id, payload, **_kwargs: _submit_run_answer(
            target_run, task_id, payload
        ),
    )
    controller.stage_source(
        "r1", source_payload(
            file_path=staged_capture["file_path"],
            tier=staged_capture["source_tier"],
            source_ref=capture["source_url"],
        ),
        expected_task_id=staged_capture["task_id"],
        expected_task_generation=staged_capture["task_generation"],
    )
    service.ack_task_capture(capture["capture_id"], "staged")
    assert controller.proceed()["proceeded"] is True
    assert service.ack_task_capture(capture["capture_id"], "answered")["status"] == "answered"

    # The Guided Fetch window is now closed. The run record owns the later state change.
    status_answered = service.handle_message(_message("status", request_id=request_id))
    assert status_answered["ok"], status_answered
    assert status_answered["result"]["captures"][0]["status"] == "answered"
    assert service.pending_task_captures(run_dir=str(run_dir))[0]["status"] == "answered"

    repo = RunRepository.open(str(run_dir))
    try:
        assert repo.get_task(task_id).status == "answered"
        if flagged_manual_source:
            assert repo.get_task(task_id).generation == queued["task_generation"]
        if upgrade_abstract:
            assert repo.list_source_texts("r1")[0].source_text_id == "original-abstract"
            with pytest.raises(ValueError, match="eligible for full-text"):
                request_guided_fulltext(str(run_dir), "r1")
        repo.apply_task(task_id)
        if flagged_manual_source:
            assert repo.get_resolve_result("r1").reference_status_tag == "suspected_fabricated"
    finally:
        repo.close()

    status_applied = service.handle_message(_message("status", request_id=request_id))
    assert status_applied["ok"], status_applied
    assert status_applied["result"]["request"]["status"] == "completed"
    assert status_applied["result"]["captures"][0]["status"] == "applied"
    assert service.pending_task_captures(run_dir=str(run_dir)) == []
    pending = service.handle_message(_message("pending"))
    assert pending["ok"] and pending["result"]["active_handoff"] is None
    assert all(item["request_id"] != request_id for item in pending["result"]["requests"])


@pytest.mark.parametrize(
    "answer_kind", ["waiver", "different-source", "different-tier", "ocr-skip"],
    ids=("waiver", "different-source", "different-tier", "ocr-skip"),
)
def test_task_capture_receipt_requires_exact_answer_for_its_staged_source(
    work_area, answer_kind,
):
    from core.app.guided_fetch import GuidedFetchController, source_payload
    from core.infra.db.repository import RunRepository
    from core.infra.db.task_storage import _FETCH_REFERENCE_FIELDS
    from core.parse.parsing_common import _make_reference

    service = _service(work_area)
    run_dir = work_area / f"{answer_kind}-run"
    repo = RunRepository.create(
        str(run_dir), run_id="browser-capture-negative-lifecycle", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="browser-capture-negative-lifecycle",
    )
    reference = _make_reference(1, "Smith J (2020) A captured study. Journal of Tests 8(2): 11-19.")
    reference["id"] = "r1"
    repo.replace_parse_payload(claims=[], references=[reference], citations=[])
    repo.upsert_resolve_result("r1", {
        "status": "unverified", "via": "fixture",
        "reference_status_tag": "unverified", "fabrication_risk": "unknown",
        "attempts": [],
    })
    stored_reference = repo.get_reference("r1")
    resolved = repo.get_resolve_result("r1")
    repo.create_task(
        task_id="fetch:r1", slot="fetch", ref_id="r1",
        task_payload={
            "kind": "fetch", "status": "pending", "answer": None,
            "ref_id": "r1", "ref_number": 1,
            "reference": {
                key: getattr(stored_reference, key) for key in _FETCH_REFERENCE_FIELDS
            },
            "source_identity": {
                "reference_status_tag": resolved.reference_status_tag,
                "fabrication_risk": resolved.fabrication_risk,
                "tag_reason": resolved.tag_reason,
                "matched_title": resolved.matched_title,
                "metadata_match": None,
            },
            "instructions": "Supply a source.",
        },
    )
    repo.close()

    request = queue_task_capture(str(run_dir), "r1", service=service)
    if answer_kind == "ocr-skip":
        pdf = Path(__file__).parent / "fixtures" / "parse_golden" / "inputs" / "pdf_scanned_ocr_stub.pdf"
        capture_body = pdf.read_bytes()
        file_name = "captured-scan.pdf"
    else:
        capture_body = b"Browser source that must not be falsely marked applied."
        file_name = "candidate.txt"
    capture = _upload(
        service, capture_body, request_id=request["request_id"], file_name=file_name,
    )
    confirmed = service.handle_message(_message(
        "task_confirm", request_id=request["request_id"], capture_id=capture["capture_id"],
        source_tier="fulltext", reason="Selected browser candidate.", metadata={},
    ))
    assert confirmed["ok"], confirmed
    controller = GuidedFetchController(
        str(run_dir),
        admit=lambda target_run, task_id, payload, **_kwargs: _submit_run_answer(
            target_run, task_id, payload
        ),
    )
    pending_capture = service.pending_task_captures(run_dir=str(run_dir))[0]
    if answer_kind == "different-source":
        other_source = work_area / "different-source.txt"
        other_source.write_bytes(b"A different operator-selected source.")
        controller.stage_source(
            "r1", source_payload(file_path=str(other_source), tier="fulltext"),
            expected_task_id=request["task_id"],
            expected_task_generation=request["task_generation"],
        )
    elif answer_kind == "different-tier":
        controller.stage_source(
            "r1", source_payload(
                file_path=pending_capture["file_path"], tier="abstract",
                source_ref=capture["source_url"],
            ), expected_task_id=request["task_id"],
            expected_task_generation=request["task_generation"],
        )
    elif answer_kind == "ocr-skip":
        controller.stage_source(
            "r1", source_payload(
                file_path=pending_capture["file_path"], tier="fulltext",
                source_ref=capture["source_url"],
            ), expected_task_id=request["task_id"],
            expected_task_generation=request["task_generation"],
        )
    service.ack_task_capture(capture["capture_id"], "staged")
    controller.proceed()

    if answer_kind == "ocr-skip":
        repo = RunRepository.open_readonly(str(run_dir))
        try:
            answer = repo.get_latest_task_answer("fetch:r1")
            assert answer is not None and answer.accepted_for_processing is True
            assert answer.raw_payload["found"] is False
            assert str(answer.raw_payload["url"]).startswith(
                "urn:callimachus:guided-ocr-skip:sha256:"
            )
        finally:
            repo.close()

    result = service.handle_message(_message("status", request_id=request["request_id"]))
    assert result["ok"], result
    assert result["result"]["captures"][0]["status"] == "rejected"
    assert "does not match" in result["result"]["captures"][0]["reason"]
    assert result["result"]["request"]["status"] == "completed"


@pytest.mark.parametrize("ocr_identity_attested", [True, False], ids=("attested", "unattested"))
def test_browser_pdf_ocr_receipt_remains_bound_to_the_confirmed_scan(
    work_area, monkeypatch, ocr_identity_attested,
):
    from core.app import guided_fetch as guided_fetch_module
    from core.app.browser_capture import install
    from core.app.commands import tasks as task_app
    from core.app.guided_fetch import GuidedFetchController, source_payload
    from core.fetch.admission import provided_fulltext
    from core.infra.db.repository import RunRepository
    from core.infra.db.task_storage import _FETCH_REFERENCE_FIELDS
    from core.parse.parsing_common import _make_reference
    from core.shared.filesystem_paths import logical_path
    from types import SimpleNamespace
    from urllib.parse import unquote

    service = _service(work_area)
    run_dir = work_area / "task-ocr-capture-run"
    repo = RunRepository.create(
        str(run_dir), run_id="browser-capture-ocr-lifecycle", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="browser-capture-ocr-lifecycle",
    )
    reference = _make_reference(1, "Smith J (2020) A captured study. Journal of Tests 8(2): 11-19.")
    reference["id"] = "r1"
    repo.replace_parse_payload(claims=[], references=[reference], citations=[])
    repo.upsert_resolve_result("r1", {
        "status": "unverified", "via": "fixture",
        "reference_status_tag": "unverified", "fabrication_risk": "unknown",
        "attempts": [],
    })
    stored_reference = repo.get_reference("r1")
    resolved = repo.get_resolve_result("r1")
    repo.create_task(
        task_id="fetch:r1", slot="fetch", ref_id="r1",
        task_payload={
            "kind": "fetch", "status": "pending", "answer": None,
            "ref_id": "r1", "ref_number": 1,
            "reference": {
                key: getattr(stored_reference, key) for key in _FETCH_REFERENCE_FIELDS
            },
            "source_identity": {
                "reference_status_tag": resolved.reference_status_tag,
                "fabrication_risk": resolved.fabrication_risk,
                "tag_reason": resolved.tag_reason,
                "matched_title": resolved.matched_title,
                "metadata_match": None,
            },
            "instructions": "Supply a source.",
        },
    )
    assurance = repo.get_execution_assurance()
    repo.close()

    request = queue_task_capture(str(run_dir), "r1", service=service)
    pdf = Path(__file__).parent / "fixtures" / "parse_golden" / "inputs" / "pdf_scanned_ocr_stub.pdf"
    capture = _upload(
        service, pdf.read_bytes(), request_id=request["request_id"],
        file_name="captured-source.pdf",
    )
    confirmed = service.handle_message(_message(
        "task_confirm", request_id=request["request_id"], capture_id=capture["capture_id"],
        source_tier="fulltext", reason="Selected the scanned source PDF.", metadata={},
    ))
    assert confirmed["ok"], confirmed

    monkeypatch.setattr(install, "open_browser_url", lambda *_args, **_kwargs: {"opened": True})
    service.open_task_source(request["request_id"])
    staged_capture = service.pending_task_captures(run_dir=str(run_dir))[0]
    controller = GuidedFetchController(
        str(run_dir),
        admit=lambda target_run, task_id, payload, **_kwargs: _submit_run_answer(
            target_run, task_id, payload
        ),
    )
    controller.stage_source(
        "r1", source_payload(
            file_path=staged_capture["file_path"], tier="fulltext",
            source_ref=capture["source_url"],
        ), expected_task_id=request["task_id"],
        expected_task_generation=request["task_generation"],
    )
    service.ack_task_capture(capture["capture_id"], "staged")
    monkeypatch.setattr(
        task_app, "_answer_gate",
        lambda _args: SimpleNamespace(gate=None, assurance=assurance),
    )
    if ocr_identity_attested:
        monkeypatch.setattr(
            guided_fetch_module.fetch_ocr, "ocr_pdf",
            lambda *_args, **_kwargs: (
                "A captured study with enough valid text for the deterministic OCR quality gate. " * 30,
                "fixture",
            ),
        )
        scan_id = None
    else:
        scan_sha256 = hashlib.sha256(pdf.read_bytes()).hexdigest()
        scan_token = f"staged:{logical_path(Path(staged_capture['file_path']))}"
        scan_id = provided_fulltext.ocr_scan_id("r1", scan_token, scan_sha256)
        task_app.store_guided_ocr_artifact(
            str(run_dir), scan_id=scan_id, ref_id="r1", ref_number=1,
            scan_path=str(staged_capture["file_path"]), scan_sha256=scan_sha256,
            scan_token=scan_token, source_ref=capture["source_url"],
            display_name="captured-source.pdf", status="done",
            text="A captured study with enough valid text for the deterministic OCR quality gate. " * 30,
            method="fixture", identity_attested=False,
        )
        controller = GuidedFetchController(
            str(run_dir),
            admit=lambda target_run, task_id, payload, **_kwargs: _submit_run_answer(
                target_run, task_id, payload
            ),
        )
    assert controller.run_ocr([{"ref_id": "r1", "scan_id": scan_id}])[0]["status"] == "done"
    assert controller.proceed()["proceeded"] is True
    answer = RunRepository.open_readonly(str(run_dir))
    try:
        task_answer = answer.get_latest_task_answer("fetch:r1")
        assert task_answer is not None and task_answer.accepted_for_processing is True
        assert task_answer.raw_payload.get("identity_attested", False) is ocr_identity_attested
        assert Path(task_answer.raw_payload["file_path"]).suffix.lower() == ".txt"
        url_prefix, separator, encoded_scan_path = task_answer.raw_payload["url"].partition(
            "#callimachus-scan-attachment="
        )
        assert separator and url_prefix.startswith("urn:callimachus:ocr-scan:sha256:")
        assert Path(unquote(encoded_scan_path)).read_bytes() == pdf.read_bytes()
    finally:
        answer.close()

    service.ack_task_capture(capture["capture_id"], "answered")
    status = service.handle_message(_message("pending", request_id=request["request_id"]))
    assert status["ok"], status
    assert status["result"]["captures"][0]["status"] == "answered"

    reads = []
    load_stages = task_app.load_guided_fetch_stage_artifacts

    def track_stage_read(path):
        reads.append(path)
        return load_stages(path)

    monkeypatch.setattr(task_app, "load_guided_fetch_stage_artifacts", track_stage_read)
    assert service.pending_task_captures(run_dir=run_dir)[0]["status"] == "answered"
    assert service.pending_identity_decisions(run_dir=run_dir) == []
    assert reads == [str(run_dir.resolve())]
    assert status["result"]["includes_request_status"] is True

    repo = RunRepository.open(str(run_dir))
    try:
        task = repo.get_task("fetch:r1")
        repo.reopen_task("fetch:r1", task_payload=dict(task.task_payload))
        assert repo.get_task("fetch:r1").generation == request["task_generation"] + 1
    finally:
        repo.close()
    assert service.pending_task_captures(run_dir=run_dir) == []
    fresh = service.handle_message(_message("pending", request_id=request["request_id"]))
    assert fresh["ok"], fresh
    assert fresh["result"]["captures"][0]["status"] == "rejected"
    assert "generation" in fresh["result"]["captures"][0]["reason"]


@pytest.mark.parametrize("other_item_only", [True, False], ids=("other-group-item-only", "exact-group-item"))
def test_browser_challenge_receipt_uses_the_requested_reference_answer(
    work_area, other_item_only,
):
    from core.app.guided_fetch import GuidedFetchController, source_payload
    from core.infra.db.repository import RunRepository
    from core.parse.parsing_common import _make_reference

    service = _service(work_area)
    run_dir = work_area / "browser-challenge-run"
    repo = RunRepository.create(
        str(run_dir), run_id="browser-capture-group-answer", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="browser-capture-group-answer",
    )
    references = []
    for number, ref_id in enumerate(("r1", "r2"), start=1):
        reference = _make_reference(
            number, f"Smith J (2020) A captured study {number}. Journal of Tests 8(2): 11-19."
        )
        reference["id"] = ref_id
        references.append(reference)
    repo.replace_parse_payload(claims=[], references=references, citations=[])
    repo.upsert_resolve_result("r2", {
        "status": "resolved",
        "via": "crossref",
        "matched_title": "Authoritative title for the second study",
        "resolved_identifier": {
            "type": "doi", "value": "10.1234/study-two", "validated_via": "crossref",
        },
        "attempts": [],
    })
    repo.create_task(
        task_id="browser:group", slot="fetch", task_payload={
            "kind": "browser_challenge", "status": "pending", "answer": None,
            "domain": "example.test", "instructions": "Open the sources.",
            "candidate_urls": ["https://example.test/source"],
            "references": [
                {
                    "ref_id": ref["id"], "ref_number": ref["ref_number"],
                    "raw_entry": ref["raw_entry"], "doi": ref.get("doi"),
                    "url": ref.get("url"),
                    "candidate_urls": [f"https://example.test/{ref['id']}"],
                }
                for ref in references
            ],
        },
    )
    repo.close()

    request = queue_task_capture(str(run_dir), "r1", service=service)
    assert request["bibliography_ready"] is False
    resolved_request = queue_task_capture(str(run_dir), "r2", service=service)
    assert resolved_request["bibliography_ready"] is True
    assert resolved_request["bibliography"]["title"] == "Authoritative title for the second study"
    capture = _upload(
        service, b"The queued candidate for reference one.",
        request_id=request["request_id"],
    )
    confirmed = service.handle_message(_message(
        "task_confirm", request_id=request["request_id"], capture_id=capture["capture_id"],
        source_tier="fulltext", reason="Selected browser candidate.", metadata={},
    ))
    assert confirmed["ok"], confirmed
    controller = GuidedFetchController(str(run_dir))
    pending_capture = service.pending_task_captures(run_dir=str(run_dir))[0]
    controller.stage_source(
        "r1", source_payload(
            file_path=pending_capture["file_path"], tier="fulltext",
            source_ref=capture["source_url"],
        ), expected_task_id=request["task_id"],
        expected_task_generation=request["task_generation"],
    )
    other = work_area / "other-group-source.txt"
    other.write_bytes(b"The source for the other grouped reference.")
    service.ack_task_capture(capture["capture_id"], "staged")
    if other_item_only:
        repo = RunRepository.open(str(run_dir))
        try:
            repo.submit_task_answer(
                task_id=request["task_id"], actor_type="user",
                raw_payload={"items": [
                    {
                        "ref_id": "r1", "found": False,
                        "disposition": "user_waived", "guided_fetch": True,
                    },
                    {
                        "ref_id": "r2", "found": True, "guided_fetch": True,
                        "identity_attested": True, "source_tier": "fulltext",
                        "file_path": str(other), "url": "https://example.test/r2",
                    },
                ]},
            )
        finally:
            repo.close()
    else:
        controller.stage_source(
            "r2", source_payload(
                file_path=str(other), tier="fulltext", source_ref="https://example.test/r2",
            ), expected_task_id=request["task_id"],
            expected_task_generation=request["task_generation"],
        )
        controller.proceed()

    status = service.handle_message(_message("status", request_id=request["request_id"]))
    assert status["ok"], status
    expected_status = "rejected" if other_item_only else "answered"
    assert status["result"]["captures"][0]["status"] == expected_status


def _submit_run_answer(run_dir: str, task_id: str, payload: dict):
    from core.infra.db.repository import RunRepository

    repo = RunRepository.open(run_dir)
    try:
        answer_id = repo.submit_task_answer(
            task_id=task_id, actor_type="user", raw_payload=payload,
        )
        return {"answer_id": answer_id}
    finally:
        repo.close()


def test_identity_review_shows_exact_stored_target_and_forwards_hash_bound_decision(work_area, monkeypatch):
    import hashlib as hash_module

    from core.infra.db.repository import RunRepository
    from core.infra.db.task_storage import (
        _source_identity_attestation_sha,
        _source_identity_attestation_snapshot,
    )
    from core.app.browser_capture.service import BrowserCaptureError

    service = _service(work_area)
    run_dir = work_area / "identity-run"
    source_body = b"Exact existing source bytes for identity review.\n"
    source_path = run_dir / "sources" / "source.txt"
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source_body)
    repo = RunRepository.create(
        str(run_dir), run_id="identity-review", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="browser-capture-test",
    )
    try:
        repo.replace_parse_payload(
            claims=[{"claim_id": "c1", "sentence": "A claim."}],
            references=stored_references([{
                "ref_id": "r1", "ref_number": 1, "title": "A cited study",
                "raw_entry": "Smith. A cited study. 2020.", "year": 2020,
                "authors": [{"name": "Jane Smith"}],
            }]),
            citations=[{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}],
        )
        source_sha = hash_module.sha256(source_body).hexdigest()
        repo.store_source_text(
            source_text_id="source-1", ref_id="r1", identity_key="source:r1",
            tier="fulltext", origin="user", stored_path="sources/source.txt",
            sha256=source_sha, char_count=len(source_body.decode("utf-8")),
            mapping="user_manifest", match_signal="title", match_score=0.5,
            identity_status="unverified", identity_note="needs review",
            content_version="version_of_record", supplied_by="user",
            supplied_via="user_manifest",
        )
        repo.upsert_resolve_result("r1", {
            "ref_id": "r1", "status": "unverified", "reason": "inconclusive",
            "matched_title": "A cited study", "reference_status_tag": "unverified",
            "fabrication_risk": "low",
        })
        snapshot = _source_identity_attestation_snapshot(repo._conn, "r1", "source-1")
        target_sha = _source_identity_attestation_sha(snapshot)
        repo.create_task(
            task_id="identity-review-task", slot="fetch", ref_id="r1",
            task_payload={
                "kind": "source_identity_attestation", "status": "pending",
                "answer": None, **snapshot, "target_sha256": target_sha,
                "instructions": "Review this exact source.",
            },
        )
    finally:
        repo.close()

    with pytest.raises(BrowserCaptureError, match="navigation URL"):
        queue_identity_review(
            str(run_dir), "r1", service=service, navigation_url="javascript:alert(1)",
        )
    navigation_url = "https://publisher.example/resolved-source.html?token=identity-secret"
    queued = queue_identity_review(
        str(run_dir), "r1", service=service, navigation_url=navigation_url,
    )
    request_id = queued["request_id"]
    from core.app.browser_capture import install
    opened_urls = []
    monkeypatch.setattr(
        install, "open_browser_url",
        lambda url, browser="chrome", *, guided=False: opened_urls.append(url) or {"opened": True},
    )
    service.open_task_source(request_id)
    assert opened_urls == [navigation_url]
    with _connection(service.store) as connection:
        durable_navigation = connection.execute(
            "SELECT open_url FROM capture_requests WHERE request_id=?", (request_id,),
        ).fetchone()[0]
    assert durable_navigation == "https://publisher.example/resolved-source.html"
    assert "identity-secret" not in durable_navigation
    pending = service.handle_message(_message("pending", request_id=request_id))
    assert pending["ok"], pending
    evidence = pending["result"]["request"]["identity_review"]
    assert evidence["target_sha256"] == target_sha
    assert evidence["source"]["sha256"] == source_sha
    assert evidence["source_preview"] == source_body.decode("utf-8")
    assert evidence["reference"]["title"] == "A cited study"
    assert evidence["resolve"]["status"] == "unverified"

    decision = service.handle_message(_message(
        "identity_decision", request_id=request_id, target_sha256=target_sha,
        action="keep_unverified", reason="I inspected the exact stored source preview.",
    ))
    assert decision["ok"], decision
    pending_decisions = service.pending_identity_decisions(run_dir=str(run_dir))
    assert len(pending_decisions) == 1
    assert pending_decisions[0]["target_sha256"] == target_sha
    assert pending_decisions[0]["identity_review"]["source_preview"] == source_body.decode("utf-8")
    with pytest.raises(ValueError, match="status is invalid"):
        service.ack_identity_decision(decision["result"]["decision_id"], "applied")

    from core.app.guided_fetch import GuidedFetchController
    controller = GuidedFetchController(str(run_dir))
    controller.submit_identity_decision(
        "r1", "keep_unverified", target_sha,
        "I inspected the exact stored source preview.",
        expected_task_id="identity-review-task", expected_task_generation=0,
    )
    acknowledged = service.ack_identity_decision(decision["result"]["decision_id"], "answered")
    assert acknowledged["status"] in {"answered", "applied"}
    assert service.pending_identity_decisions(run_dir=str(run_dir)) == []
    assert all(
        item["request_id"] != request_id
        for item in service.handle_message(_message("pending"))["result"]["requests"]
    )

    repo = RunRepository.open(str(run_dir))
    try:
        assert repo.get_task("identity-review-task").status == "answered"
        repo.apply_source_identity_attestation("identity-review-task")
    finally:
        repo.close()
    applied = service.handle_message(_message("status", request_id=request_id))
    assert applied["ok"], applied
    assert applied["result"]["request"]["status"] == "decision_applied"
    assert service.pending_identity_decisions(run_dir=str(run_dir)) == []


def test_supplement_cannot_enter_the_reusable_capture_queue(work_area):
    service = _service(work_area)
    rejected = service.handle_message(_message(
        "begin", capture_id=str(uuid.uuid4()), request_id=None,
        file_name="appendix.txt", content_type="text/plain", source_url=None,
        role="supplement", size=1, sha256=hashlib.sha256(b"x").hexdigest(),
    ))
    assert not rejected["ok"] and "supplements can be saved as a copy" in rejected["error"]
    with _connection(service.store) as connection:
        assert connection.execute("SELECT COUNT(*) FROM capture_uploads").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM captures").fetchone()[0] == 0


def test_bibliography_only_catalogue_record_creates_no_resolution_or_document(work_area):
    service = _service(work_area)
    from core.app.library import catalog
    from core.fetch.storage import content_store

    first = {
        "title": "A metadata-only browser record — édition & <preuve>",
        "doi": "10.1234/metadata.only", "year": " 2026 ",
        "journal": "Revue d’Évidence & 文学", "volume": "1", "issue": "1", "pages": "1-5",
        "source_kind": "article", "edition": "Revised & expanded",
        "note": "Literal <tag> & punctuation.",
        "url": (
            "https://[2001:db8::1]/record?access_token=query-secret&lang=fr"
            "#section-2?token=fragment-secret&state=keep"
        ),
        "authors": [{
            "name": "Ada <&> Lovelace", "given": "Ada", "family": "Lovelace",
            "literal": "Ada <&> Lovelace", "suffix": None,
        }],
        "editors": [{"name": "Grace Hopper", "given": "Grace", "family": "Hopper"}],
    }
    saved = service.handle_message(_message(
        "library_bibliography_save", submission_id=str(uuid.uuid4()), operator_attested=True,
        reason="I checked the bibliography record.", metadata=first,
    ))
    assert saved["ok"], saved
    assert saved["result"]["has_document"] is False
    assert saved["result"]["resolution_added"] is False
    assert saved["result"]["fetch_text_added"] is False
    inventory = catalog.inventory(service.anchor_run, environ=service.environ)
    assert inventory["total"] == 1
    assert inventory["items"][0]["contents"] == []
    assert inventory["items"][0]["originals"] == []
    saved_metadata = inventory["items"][0]["metadata"]
    assert saved_metadata["title"] == first["title"]
    assert saved_metadata["year"] == 2026
    assert saved_metadata["journal"] == first["journal"]
    assert saved_metadata["note"] == first["note"]
    assert saved_metadata["authors"][0]["literal"] == "Ada <&> Lovelace"

    connection = content_store._connect(service.anchor_run, service.environ)
    try:
        assert connection.execute("SELECT COUNT(*) FROM works").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM parsed_texts").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM work_resolution_cache").fetchone()[0] == 0
    finally:
        connection.close()

    second = {**first, "journal": "Updated Journal", "pages": "6-10"}
    duplicate = service.handle_message(_message(
        "library_bibliography_save", submission_id=str(uuid.uuid4()), operator_attested=True,
        reason="I checked the updated bibliography fields.", metadata=second,
    ))
    assert duplicate["ok"], duplicate
    inventory = catalog.inventory(service.anchor_run, environ=service.environ)
    assert inventory["total"] == 1
    assert inventory["items"][0]["metadata"]["journal"] == "Updated Journal"
    assert inventory["items"][0]["contents"] == []
    assert inventory["items"][0]["originals"] == []

    invalid_metadata = (
        ("fractional year", {"year": 2026.5}),
        ("boolean year", {"year": True}),
        ("control character", {"title": "Unsafe\x01title"}),
        ("non-text metadata", {"publisher": {"name": "unexpected"}}),
        ("invalid author field type", {"authors": [{"name": "Ada", "given": 42}]}),
        ("invalid author item type", {"authors": [None]}),
        ("non-list editors", {"editors": {"name": "Grace Hopper"}}),
        ("source kind over importer bound", {"source_kind": "s" * 81}),
        ("edition over importer bound", {"edition": "e" * 201}),
        ("unsafe URL scheme", {"url": "javascript:alert(1)"}),
    )
    rejected_submissions = []
    invalid_responses = []
    for label, changes in invalid_metadata:
        submission_id = str(uuid.uuid4())
        rejected_submissions.append(submission_id)
        rejected = service.handle_message(_message(
            "library_bibliography_save", submission_id=submission_id,
            operator_attested=True, reason=f"Rejected invalid {label}.",
            metadata={**second, "journal": "Must not overwrite", **changes},
        ))
        invalid_responses.append((label, rejected))

    accepted_invalid = [label for label, response in invalid_responses if response["ok"]]
    assert not accepted_invalid, accepted_invalid
    assert saved_metadata["url"] == (
        "https://[2001:db8::1]/record?access_token=%5Bredacted%5D&lang=fr"
        "#section-2?token=%5Bredacted%5D&state=keep"
    )
    assert "query-secret" not in repr(saved_metadata)
    assert "fragment-secret" not in repr(saved_metadata)

    inventory = catalog.inventory(service.anchor_run, environ=service.environ)
    assert inventory["total"] == 1
    assert inventory["items"][0]["metadata"]["journal"] == "Updated Journal"
    assert inventory["items"][0]["metadata"]["pages"] == "6-10"
    with _connection(service.store) as connection:
        for submission_id in rejected_submissions:
            assert connection.execute(
                "SELECT COUNT(*) FROM library_bibliography_submissions WHERE submission_id=?",
                (submission_id,),
            ).fetchone()[0] == 0


def test_bibliography_save_retry_normalizes_null_fields_and_recovers_lost_receipt(work_area):
    service = _service(work_area)
    from core.app.library import catalog

    submission_id = str(uuid.uuid4())
    metadata = {
        "title": "A browser bibliography retry", "doi": "10.1234/browser.retry",
        "year": 2026,
        "authors": [{"name": "Ada Lovelace", "given": "Ada", "family": "Lovelace"}],
        "editors": [],
    }
    with _connection(service.store) as connection:
        connection.execute(
            "CREATE TRIGGER fail_bibliography_receipt BEFORE UPDATE OF status "
            "ON library_bibliography_submissions WHEN NEW.status='saved' "
            "BEGIN SELECT RAISE(ABORT,'injected lost bibliography receipt'); END"
        )

    failed = service.handle_message(_message(
        "library_bibliography_save", submission_id=submission_id,
        operator_attested=True, reason="I checked this bibliography record.",
        metadata=metadata,
    ))
    assert not failed["ok"]
    assert "injected lost bibliography receipt" in failed["error"]
    assert catalog.inventory(service.anchor_run, environ=service.environ)["total"] == 1

    with _connection(service.store) as connection:
        connection.execute("DROP TRIGGER fail_bibliography_receipt")
    recovered = service.handle_message(_message(
        "library_bibliography_save", submission_id=submission_id,
        operator_attested=True, reason="I checked this bibliography record.",
        metadata=metadata,
    ))
    assert recovered["ok"], recovered
    assert recovered["result"]["status"] == "saved"
    replayed = service.handle_message(_message(
        "library_bibliography_save", submission_id=submission_id,
        operator_attested=True, reason="I checked this bibliography record.",
        metadata=metadata,
    ))
    assert replayed["ok"], replayed
    assert replayed["result"] == recovered["result"]
    assert catalog.inventory(service.anchor_run, environ=service.environ)["total"] == 1

    changed = service.handle_message(_message(
        "library_bibliography_save", submission_id=submission_id,
        operator_attested=True, reason="A changed review reason.",
        metadata=metadata,
    ))
    assert not changed["ok"]
    assert "different bibliography data" in changed["error"]
    changed_metadata = {**metadata, "title": "A different work"}
    changed = service.handle_message(_message(
        "library_bibliography_save", submission_id=submission_id,
        operator_attested=True, reason="I checked this bibliography record.",
        metadata=changed_metadata,
    ))
    assert not changed["ok"]
    assert "different bibliography data" in changed["error"]


def test_task_request_persists_rich_resolved_bibliography_without_rewriting_citation(work_area, monkeypatch):
    from core.app.browser_capture.service import BrowserCaptureError
    from core.app.library import catalog
    from core.infra.db.repository import RunRepository
    from core.infra.db.task_storage import _FETCH_REFERENCE_FIELDS
    from core.parse.parsing_common import _make_reference

    service = _service(work_area)
    run_dir = work_area / "rich-bibliography-run"
    repo = RunRepository.create(
        str(run_dir), run_id="browser-capture-rich-bibliography", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="browser-capture-rich-bibliography",
    )
    reference = _make_reference(
        1, "Rao K (1998) Misparsed display title. Incorrect Journal 1(2): 3-4. "
        "https://doi.org/10.5555/declared-wrong"
    )
    reference["id"] = "r1"
    repo.replace_parse_payload(claims=[], references=[reference], citations=[])
    repo.upsert_resolve_result("r1", {
        "status": "resolved", "via": "crossref", "matched_title": "Canonical resolved book chapter",
        "work_type": "book-chapter", "resolution_basis": "doi",
        "existence_confidence": "high", "reference_status_tag": "verified",
        "resolved_identifier": {
            "type": "doi", "value": "10.5555/canonical.2022",
            "validated_via": "crossref:unique_same_work_correction",
        },
        "attempts": [],
    })
    stored_reference = repo.get_reference("r1")
    resolved = repo.get_resolve_result("r1")
    repo.create_task(
        task_id="fetch:r1", slot="fetch", ref_id="r1",
        task_payload={
            "kind": "fetch", "status": "pending", "answer": None,
            "ref_id": "r1", "ref_number": 1,
            "reference": {
                key: getattr(stored_reference, key) for key in _FETCH_REFERENCE_FIELDS
            },
            "source_identity": {
                "reference_status_tag": resolved.reference_status_tag,
                "fabrication_risk": resolved.fabrication_risk,
                "tag_reason": resolved.tag_reason,
                "matched_title": resolved.matched_title,
                "metadata_match": None,
            },
            "instructions": "Supply a source.",
        },
    )
    repo.close()

    canonical_reference = {
        "title": "Canonical resolved book chapter", "doi": "10.5555/canonical.2022",
        "year": 2022, "authors": [{"name": "K. Rao", "given": "K.", "family": "Rao"}],
        "source_kind": "chapter",
        "url": "https://publisher.example/chapter?access_token=secret-catalog-token",
    }
    catalog.record_work(
        str(run_dir), canonical_reference,
        metadata={
            **canonical_reference, "booktitle": "The Canonical Collected Works",
            "chapter": "3", "edition": "2", "publisher": "Known Press",
            "publisher_place": "London", "series": "Studies in Evidence",
            "editors": [{"name": "Grace Hopper", "given": "Grace", "family": "Hopper"}],
            "journal": "Canonical Journal", "volume": "14", "issue": "1",
            "pages": "21-39",
        },
        resolution={
            "status": "resolved", "identity_state": "resolved_strong_discovered",
            "identity": {"scheme": "doi", "value": "10.5555/canonical.2022", "is_strong": True, "class_": "global"},
            "resolution_basis": "doi", "checked_at": "2026-11-03T12:00:00Z",
            "matched_title": "Canonical resolved book chapter",
            "matched_authors": [{"name": "K. Rao", "given": "K.", "family": "Rao"}],
            "matched_year": 2022, "identifiers": {"doi": "10.5555/canonical.2022"},
            "via": "crossref",
            "evidence_payload": {
                "fulltext_links": [], "auxiliary_fulltext_links": [],
                "oa_status": "unknown", "fulltext_exists": "unknown",
                "abstract": None, "matched_title": "Canonical resolved book chapter",
                "work_type": "book-chapter", "via": "crossref",
            },
        },
        environ=service.environ,
    )

    with pytest.raises(BrowserCaptureError, match="navigation URL"):
        queue_task_capture(
            str(run_dir), "r1", service=service, navigation_url="chrome://settings",
        )
    navigation_url = (
        "https://publisher.example/resolved-chapter.pdf?token=resolved-secret"
        "&signature=resolved-signature"
    )
    queued = queue_task_capture(
        str(run_dir), "r1", service=service, navigation_url=navigation_url,
    )
    assert queued["original_citation"]["title"] == reference["title"]
    assert queued["original_citation"]["doi"] == reference["doi"]
    from core.app.browser_capture import install
    opened_urls = []
    monkeypatch.setattr(
        install, "open_browser_url",
        lambda url, browser="chrome", *, guided=False: opened_urls.append(url) or {"opened": True},
    )
    service.open_task_source(queued["request_id"])
    assert opened_urls == [navigation_url]
    with _connection(service.store) as connection:
        durable_navigation = connection.execute(
            "SELECT open_url FROM capture_requests WHERE request_id=?",
            (queued["request_id"],),
        ).fetchone()[0]
    assert durable_navigation == "https://publisher.example/resolved-chapter.pdf"
    assert "resolved-secret" not in durable_navigation
    assert "resolved-signature" not in durable_navigation
    bibliography = queued["bibliography"]
    assert bibliography["title"] == "Canonical resolved book chapter"
    assert bibliography["doi"] == "10.5555/canonical.2022"
    assert bibliography["year"] == 2022
    assert bibliography["booktitle"] == "The Canonical Collected Works"
    assert bibliography["chapter"] == "3"
    assert bibliography["edition"] == "2"
    assert bibliography["publisher_place"] == "London"
    assert bibliography["url"] == "https://publisher.example/chapter?access_token=%5Bredacted%5D"
    assert "secret-catalog-token" not in repr(bibliography)
    assert bibliography["journal"] == "Canonical Journal"
    assert bibliography["authors"][0]["family"] == "Rao"
    assert bibliography["editors"][0]["family"] == "Hopper"

    service_after_restart = BrowserCaptureService(
        service.state_root, environ=service.environ,
    )
    pending = service_after_restart.handle_message(_message("pending", request_id=queued["request_id"]))
    status = service_after_restart.handle_message(_message("status", request_id=queued["request_id"]))
    assert pending["ok"] and status["ok"]
    assert pending["result"]["request"]["bibliography"] == bibliography
    assert status["result"]["request"]["bibliography"] == bibliography


def test_task_request_uses_admitted_resolve_year_and_authors_without_catalog(work_area):
    from core.infra.db.repository import RunRepository
    from core.infra.db.task_storage import _FETCH_REFERENCE_FIELDS
    from core.parse.parsing_common import _make_reference

    service = _service(work_area)
    run_dir = work_area / "resolve-bibliography-run"
    repo = RunRepository.create(
        str(run_dir), run_id="browser-capture-resolve-bibliography", input_path="paper.pdf",
        input_sha256="input-sha", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="browser-capture-resolve-bibliography",
    )
    reference = _make_reference(
        1, "Wrong Person (1990) Misparsed display title. Wrong Collection."
    )
    reference.update({
        "id": "r1", "title": "Misparsed display title", "year": 1990,
        "authors": [{"name": "Wrong Person", "given": "Wrong", "family": "Person"}],
        "doi": "10.5555/incorrect-citation-doi", "source_kind": "chapter",
        "booktitle": "Wrong Collection", "edition": "1",
    })
    repo.replace_parse_payload(claims=[], references=stored_references([reference]), citations=[])
    canonical_title = "Canonical resolved book chapter"
    metadata_match = {"title_overlap": 1.0, "matched_year": 2022}
    resolve_attempt = {
        "status": "resolved", "via": "crossref", "reason": None,
        "matched_title": canonical_title, "matched_authors": ["Ada Lovelace", "Grace Hopper"],
        "metadata_match": metadata_match,
    }
    try:
        repo.upsert_resolve_result("r1", {
            "status": "resolved", "via": "crossref", "matched_title": canonical_title,
            "work_type": "book-chapter", "resolution_basis": "doi",
            "existence_confidence": "high", "reference_status_tag": "verified",
            "resolved_identifier": {
                "type": "doi", "value": "10.5555/canonical.2022",
                "validated_via": "crossref:unique_same_work_correction",
            },
            "evidence_profile": {
                "has_identifier": True, "has_searchable_title": True, "has_author": True,
                "has_year": True, "has_venue": False, "source_kind": "chapter_like",
                "source_type_confidence": "high", "source_type_evidence": [],
                "indexability": "high", "checks_completed": ["crossref"],
                "minimum_checks_completed": True,
                "synthetic_reference_risk": {"score": 0, "band": "none", "signals": []},
                "best_candidate": {
                    "source": "crossref", "title": canonical_title, "title_overlap": 1.0,
                    "metadata_match": metadata_match, "status": "resolved", "reason": None,
                    "authors": resolve_attempt["matched_authors"],
                },
                "resolution_basis": "doi", "existence_confidence": "high",
                "title_overlap": 1.0, "metadata_match": metadata_match,
                "identifier_fallback": None,
            },
            "attempts": [resolve_attempt],
        })
    except Exception:
        repo.close()
        raise
    stored_reference = repo.get_reference("r1")
    resolved = repo.get_resolve_result("r1")
    repo.create_task(
        task_id="fetch:r1", slot="fetch", ref_id="r1",
        task_payload={
            "kind": "fetch", "status": "pending", "answer": None,
            "ref_id": "r1", "ref_number": 1,
            "reference": {
                key: getattr(stored_reference, key) for key in _FETCH_REFERENCE_FIELDS
            },
            "source_identity": {
                "reference_status_tag": resolved.reference_status_tag,
                "fabrication_risk": resolved.fabrication_risk,
                "tag_reason": resolved.tag_reason,
                "matched_title": resolved.matched_title,
                "metadata_match": resolved.evidence_profile["metadata_match"],
            },
            "instructions": "Supply a source.",
        },
    )
    repo.close()

    queued = queue_task_capture(str(run_dir), "r1", service=service)

    bibliography = queued["bibliography"]
    assert bibliography["title"] == canonical_title
    assert bibliography["year"] == 2022
    assert [person["name"] for person in bibliography["authors"]] == [
        "Ada Lovelace", "Grace Hopper",
    ]
    assert bibliography["source_kind"] == "chapter"


def test_local_resolve_identity_recovers_exact_bibliography_from_catalog(work_area):
    from core.app.library import catalog
    from core.infra.db.repository import RunRepository
    from core.infra.db.task_storage import _FETCH_REFERENCE_FIELDS
    from core.parse.parsing_common import _make_reference

    service = _service(work_area)
    run_dir = work_area / "local-identity-bibliography-run"
    repo = RunRepository.create(
        str(run_dir), run_id="browser-capture-local-identity-bibliography",
        input_path="paper.pdf", input_sha256="input-sha", accuracy="standard",
        style=None, model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="browser-capture-local-identity-bibliography",
    )
    reference = _make_reference(
        1, "Wrong Person (1990) Misparsed chapter title. Wrong Collection."
    )
    reference.update({
        "id": "r1", "title": "Misparsed chapter title", "year": 1990,
        "authors": [{"name": "Wrong Person", "given": "Wrong", "family": "Person"}],
        "source_kind": "article_like",
    })
    repo.replace_parse_payload(claims=[], references=stored_references([reference]), citations=[])
    canonical_title = "Canonical resolved chapter"
    metadata_match = {"title_overlap": 1.0, "matched_year": 2022}
    attempt = {
        "status": "resolved", "via": "authority", "reason": None,
        "matched_title": canonical_title, "matched_authors": ["Ada Lovelace"],
        "metadata_match": metadata_match,
    }
    try:
        repo.upsert_resolve_result("r1", {
            "status": "resolved", "via": "authority", "matched_title": canonical_title,
            "work_type": "article", "resolution_basis": "metadata_search",
            "existence_confidence": "high", "reference_status_tag": "verified",
            "resolved_identifier": {
                "type": "acl_id", "value": "authority:record-42",
                "validated_via": "authority:exact-record",
            },
            "evidence_profile": {
                "has_identifier": True, "has_searchable_title": True, "has_author": True,
                "has_year": True, "has_venue": False, "source_kind": "article_like",
                "source_type_confidence": "high", "source_type_evidence": [],
                "indexability": "high", "checks_completed": ["authority"],
                "minimum_checks_completed": True,
                "synthetic_reference_risk": {"score": 0, "band": "none", "signals": []},
                "best_candidate": {
                    "source": "authority", "title": canonical_title, "title_overlap": 1.0,
                    "metadata_match": metadata_match, "status": "resolved", "reason": None,
                    "authors": ["Ada Lovelace"],
                },
                "resolution_basis": "metadata_search", "existence_confidence": "high",
                "title_overlap": 1.0, "metadata_match": metadata_match,
                "identifier_fallback": None,
            },
            "attempts": [attempt],
        })
        stored_reference = repo.get_reference("r1")
        resolved = repo.get_resolve_result("r1")
        repo.create_task(
            task_id="fetch:r1", slot="fetch", ref_id="r1",
            task_payload={
                "kind": "fetch", "status": "pending", "answer": None,
                "ref_id": "r1", "ref_number": 1,
                "reference": {
                    key: getattr(stored_reference, key) for key in _FETCH_REFERENCE_FIELDS
                },
                "source_identity": {
                    "reference_status_tag": resolved.reference_status_tag,
                    "fabrication_risk": resolved.fabrication_risk,
                    "tag_reason": resolved.tag_reason,
                    "matched_title": resolved.matched_title,
                    "metadata_match": resolved.evidence_profile["metadata_match"],
                },
                "instructions": "Supply a source.",
            },
        )
    finally:
        repo.close()

    catalog.record_work(
        str(run_dir),
        {
            "title": canonical_title, "year": 2022,
            "authors": [{"name": "Ada Lovelace", "given": "Ada", "family": "Lovelace"}],
            "source_kind": "article",
        },
        metadata={
            "title": canonical_title, "year": 2022,
            "authors": [{"name": "Ada Lovelace", "given": "Ada", "family": "Lovelace"}],
            "source_kind": "article",
            "publisher": "Example Press",
        },
        resolution={
            "status": "resolved", "identity_state": "resolved_strong_discovered",
            "identity": {
                "scheme": "acl_id", "value": "authority:record-42",
                "is_strong": True, "class_": "authority_local",
            },
            "resolution_basis": "metadata_search", "checked_at": "2026-11-03T12:00:00Z",
            "matched_title": canonical_title,
            "matched_authors": [{"name": "Ada Lovelace", "given": "Ada", "family": "Lovelace"}],
            "matched_year": 2022, "via": "authority",
            "evidence_payload": {
                "fulltext_links": [], "auxiliary_fulltext_links": [],
                "oa_status": "unknown", "fulltext_exists": "unknown", "abstract": None,
                "matched_title": canonical_title, "work_type": "article", "via": "authority",
            },
        },
        environ=service.environ,
    )

    queued = queue_task_capture(str(run_dir), "r1", service=service)
    bibliography = queued["bibliography"]
    assert bibliography["title"] == canonical_title
    assert bibliography["year"] == 2022
    assert bibliography["authors"][0]["family"] == "Lovelace"
    assert bibliography["source_kind"] == "article"
    assert bibliography["publisher"] == "Example Press"
    assert "acl_id" not in bibliography

@pytest.mark.parametrize("source_tier", ["fulltext", "abstract"])
def test_library_save_retries_after_importer_receipt_and_catalog_failures(
    work_area, monkeypatch, source_tier,
):
    from core.app.library.importer import LibraryImporter

    service = _service(work_area)
    unrelated = LibraryImporter(service.anchor_run, service.environ)
    unrelated_review = unrelated.import_root / unrelated.session_id / "review.json"
    unrelated_review.parent.mkdir(parents=True)
    unrelated_review.write_text("{truncated", encoding="utf-8")
    prefix = (
        "Browser capture recovery manuscript\nJane Doe\n2024\n"
        "https://doi.org/10.1234/browser-recovery\n\n"
    )
    if source_tier == "abstract":
        body = (
            prefix + "Abstract\nA reviewed abstract with a durable retry receipt.\n\n"
            "Introduction\n"
            + "The article body has enough readable scholarly text for deterministic identity review. " * 12
        ).encode("utf-8")
    else:
        body = (
            prefix
            + "The article body has enough readable scholarly text for deterministic identity review. " * 12
        ).encode("utf-8")
    capture = _upload(service, body)
    inspected = service.handle_message(_message("library_inspect", capture_id=capture["capture_id"]))
    assert inspected["ok"], inspected
    metadata = {
        "title": "Browser capture recovery manuscript", "doi": "10.1234/browser-recovery",
        "year": 2024, "authors": [{"name": "Jane Doe", "given": "Jane", "family": "Doe"}],
        "journal": "Recovery Journal", "volume": "7", "issue": "3", "pages": "20-31",
        "abstract": "Reviewed abstract retained through retry.",
    }
    reviewed = service.handle_message(_message(
        "library_review", capture_id=capture["capture_id"], operator_attested=True,
        source_tier=source_tier,
        reason="The source identity was checked against the visible article details.", metadata=metadata,
    ))
    assert reviewed["ok"], reviewed
    assert not reviewed["result"].get("finalizing_saved_content")

    with _connection(service.store) as connection:
        connection.execute(
            "CREATE TRIGGER fail_receipt_checkpoint BEFORE UPDATE OF library_work_id ON captures "
            "WHEN NEW.library_work_id IS NOT NULL BEGIN SELECT RAISE(ABORT,'injected receipt checkpoint failure'); END"
        )
    failed_checkpoint = service.handle_message(_message("library_save", capture_id=capture["capture_id"]))
    assert not failed_checkpoint["ok"]
    assert "injected receipt checkpoint failure" in failed_checkpoint["error"]
    with _connection(service.store) as connection:
        connection.execute("DROP TRIGGER fail_receipt_checkpoint")
    with _connection(service.store) as connection:
        capture_row = connection.execute("SELECT * FROM captures WHERE capture_id=?", (capture["capture_id"],)).fetchone()
    assert capture_row["status"] == "library_reviewed"
    assert capture_row["library_work_id"] is None

    edited_tier = "abstract" if source_tier == "fulltext" else "fulltext"
    retry_review = _message(
        "library_review", capture_id=capture["capture_id"], operator_attested=True,
        source_tier=edited_tier, reason="A new confirmation after the failed save.",
        metadata={**metadata, "title": "An edited publication title"},
    )
    rechecked = service.handle_message(retry_review)
    assert rechecked["ok"], rechecked
    assert rechecked["result"]["finalizing_saved_content"] is True
    assert rechecked["result"]["source_tier"] == source_tier
    assert rechecked["result"]["metadata"]["title"] == metadata["title"]

    from core.app.library import catalog
    real_record_work = catalog.record_work
    should_fail = True

    def fail_once(*args, **kwargs):
        nonlocal should_fail
        if should_fail:
            should_fail = False
            raise RuntimeError("injected catalog metadata failure")
        return real_record_work(*args, **kwargs)

    monkeypatch.setattr(catalog, "record_work", fail_once)
    recovered = service.handle_message(_message("library_save", capture_id=capture["capture_id"]))
    assert recovered["ok"]
    assert recovered["result"]["status"] == "needs_review"
    assert "injected catalog metadata failure" in recovered["result"]["reason"]
    with _connection(service.store) as connection:
        checkpoint = connection.execute("SELECT * FROM captures WHERE capture_id=?", (capture["capture_id"],)).fetchone()
    assert checkpoint["library_work_id"]
    assert checkpoint["library_item_id"]
    assert checkpoint["parsed_text_id"]

    inspected = service.handle_message(_message("library_inspect", capture_id=capture["capture_id"]))
    assert inspected["ok"], inspected
    assert inspected["result"]["identity_requires_explicit_review"] is False
    rechecked = service.handle_message(retry_review)
    assert rechecked["ok"], rechecked
    assert rechecked["result"]["finalizing_saved_content"] is True
    assert rechecked["result"]["source_tier"] == source_tier
    assert rechecked["result"]["metadata"]["title"] == metadata["title"]

    saved = service.handle_message(_message("library_save", capture_id=capture["capture_id"]))
    assert saved["ok"]
    assert saved["result"]["status"] == "saved"
    assert saved["result"]["source_tier"] == source_tier
    inventory = catalog.inventory(service.anchor_run, environ=service.environ)
    assert inventory["total"] == 1
    item = inventory["items"][0]
    assert item["metadata"]["journal"] == "Recovery Journal"
    assert item["metadata"]["abstract"] == "Reviewed abstract retained through retry."
    assert len(item["originals"]) == 1 and item["originals"][0]["available"] is True
    assert len(item["contents"]) == 1 and item["contents"][0]["reusable"] is True
    assert item["contents"][0]["tier"] == source_tier
    from core.fetch.storage import content_store
    reference = {"doi": "10.1234/browser-recovery", "title": "Browser capture recovery manuscript"}
    assert content_store.find_reusable_parsed_text(
        service.anchor_run, reference, tiers=(source_tier,), environ=service.environ,
    ) is not None
    other_tier = "abstract" if source_tier == "fulltext" else "fulltext"
    assert content_store.find_reusable_parsed_text(
        service.anchor_run, reference, tiers=(other_tier,), environ=service.environ,
    ) is None


def test_library_lookup_and_explicit_fulltext_replacement(work_area, monkeypatch):
    from core.app.library import catalog
    from core.fetch.storage import content_store

    service = _service(work_area)
    title = "Browser capture replacement manuscript"
    doi = "10.1234/browser-replacement"
    metadata = {
        "title": title, "doi": doi, "year": 2024,
        "authors": [{"name": "Jane Doe", "given": "Jane", "family": "Doe"}],
    }

    def call(operation, **fields):
        response = service.handle_message(_message(operation, **fields))
        assert response["ok"], response
        return response["result"]

    def review(marker, source_tier="fulltext"):
        capture = _upload(service, (
            f"{title}\nJane Doe\n2024\nhttps://doi.org/{doi}\n\n"
            "Abstract\nThe abstract records the reviewed methodology and main result.\n\n"
            f"Introduction\n{marker}\n"
            + "The main body contains enough readable scholarly text for Library review. " * 12
        ).encode("utf-8"))
        capture_id = capture["capture_id"]
        call("library_inspect", capture_id=capture_id)
        result = call(
            "library_review", capture_id=capture_id, operator_attested=True,
            source_tier=source_tier, reason="Verified the document identity.", metadata=metadata,
        )
        assert result["status"] == "library_reviewed", result
        return capture_id

    assert call("library_lookup", metadata=metadata) == {"availability": "none"}
    assert call(
        "library_bibliography_save", submission_id=str(uuid.uuid4()),
        operator_attested=True, reason="Verified the bibliography.", metadata=metadata,
    )["status"] == "saved"
    record = {"title": title, "first_author": "Jane Doe", "year": 2024}
    assert call("library_lookup", metadata={"doi": doi}) == {
        "availability": "bibliography", "record": record,
    }

    assert call("library_save", capture_id=review("Abstract context.", "abstract"))["status"] == "saved"
    assert call("library_lookup", metadata=metadata) == {"availability": "abstract", "record": record}
    assert call("library_save", capture_id=review("Original full text."))["status"] == "saved"
    match = call("library_lookup", metadata=metadata)
    assert match["availability"] == "fulltext"
    assert match["record"] == record

    def originals():
        item = catalog.inventory(service.anchor_run, environ=service.environ)["items"][0]
        return {original["library_item_id"] for original in item["originals"]}

    previous_originals = originals()
    new_capture_id = review("Replacement full text.")
    refused = call("library_save", capture_id=new_capture_id)
    assert refused["status"] == "needs_review"
    assert "full text" in refused["reason"].casefold()
    assert call("library_lookup", metadata=metadata) == match
    assert originals() == previous_originals

    def fail_to_publish(*args, **kwargs):
        raise OSError("injected parsed publication failure")

    with monkeypatch.context() as patch:
        patch.setattr(content_store, "record_parsed_text", fail_to_publish)
        interrupted = call("library_save", capture_id=new_capture_id, replacement=match["replacement"])
    assert interrupted["status"] == "needs_review"
    assert "injected parsed publication failure" in interrupted["reason"]
    assert call("library_lookup", metadata=metadata) == match
    assert originals() == previous_originals

    saved = call("library_save", capture_id=new_capture_id, replacement=match["replacement"])
    assert saved["status"] == "saved", saved
    assert saved["replaced"] is True
    assert call("library_save", capture_id=new_capture_id)["replaced"] is True
    current = call("library_lookup", metadata=metadata)
    assert current["availability"] == "fulltext"
    assert current["replacement"]["work_id"] == match["replacement"]["work_id"]
    assert current["replacement"]["revision"] != match["replacement"]["revision"]
    current_originals = originals()
    assert previous_originals < current_originals
    assert len(current_originals) == len(previous_originals) + 1

    stale = call("library_save", capture_id=review("Competing full text."), replacement=match["replacement"])
    assert stale["status"] == "needs_review"
    assert call("library_lookup", metadata=metadata) == current
    assert originals() == current_originals

    root = Path(content_store.storage_root(service.anchor_run, service.environ))
    connection = content_store._connect(service.anchor_run, service.environ)
    try:
        rows = connection.execute(
            "SELECT tier,active,stored_relpath FROM parsed_texts WHERE work_id=?",
            (current["replacement"]["work_id"],),
        ).fetchall()
    finally:
        connection.close()
    documents = {
        (row["tier"], row["active"]): (root / row["stored_relpath"]).read_text(encoding="utf-8")
        for row in rows
    }
    assert len(rows) == 3
    assert "Original full text." in documents[("fulltext", 0)]
    assert "Replacement full text." in documents[("fulltext", 1)]
    assert "The abstract records" in documents[("abstract", 1)]


@pytest.mark.parametrize("lose_receipt", [False, True], ids=["save", "retry"])
def test_repeated_chrome_pdf_reuses_original_and_parsed_text(work_area, monkeypatch, lose_receipt):
    import pymupdf

    from core.app.browser_capture import install
    from core.app.library import catalog

    service = _service(work_area)
    downloads = work_area / "downloads"
    downloads.mkdir()
    monkeypatch.setattr(install, "allowed_download_roots", lambda **_: [str(downloads)])
    title = "A reproducible browser capture"
    doi = "10.1234/repeated-browser-pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((72, 80), title, fontsize=16)
        page.insert_text((72, 105), "Jane Doe, 2024", fontsize=11)
        page.insert_text((72, 125), f"https://doi.org/{doi}", fontsize=10)
        page.insert_text((72, 160), "Abstract", fontsize=12)
        page.insert_textbox((72, 185, 520, 275), "We observed the same result after repeated captures.", fontsize=10)
        page.insert_text((72, 295), "Introduction", fontsize=12)
        page.insert_textbox(
            (72, 320, 520, 690),
            "This article contains readable text for reviewing a downloaded publication. " * 12,
            fontsize=10,
        )
        pdf = document.tobytes()

    def reviewed_download(number, tier):
        path = downloads / f"article-{number}.pdf"
        path.write_bytes(pdf)
        capture_id = str(uuid.uuid4())
        imported = service.handle_message(_message(
            "download_import", capture_id=capture_id, download_id=number,
            file_path=str(path), source_url="https://example.test/article.pdf", role="main",
        ))
        assert imported["ok"] and imported["result"]["status"] == "library_review", imported
        review = service.handle_message(_message(
            "library_review", capture_id=capture_id, operator_attested=True, source_tier=tier,
            reason="I confirmed this PDF and its bibliography.",
            metadata={"title": title, "doi": doi, "year": 2024, "authors": [{"name": "Jane Doe"}]},
        ))
        assert review["ok"] and review["result"]["status"] == "library_reviewed", review
        return capture_id

    first = reviewed_download(1, "fulltext")
    saved = service.handle_message(_message("library_save", capture_id=first))
    assert saved["ok"] and saved["result"]["status"] == "saved", saved
    assert not saved["result"].get("already_in_library")

    duplicate = reviewed_download(2, "fulltext")
    if lose_receipt:
        with _connection(service.store) as connection:
            connection.execute(
                "CREATE TRIGGER fail_duplicate_receipt BEFORE UPDATE OF library_work_id ON captures "
                "BEGIN SELECT RAISE(ABORT,'injected duplicate receipt failure'); END"
            )
        failed = service.handle_message(_message("library_save", capture_id=duplicate))
        assert not failed["ok"] and "injected duplicate receipt failure" in failed["error"]
        with _connection(service.store) as connection:
            connection.execute("DROP TRIGGER fail_duplicate_receipt")
    saved_duplicate = service.handle_message(_message("library_save", capture_id=duplicate))
    assert saved_duplicate["ok"] and saved_duplicate["result"]["status"] == "saved", saved_duplicate

    inventory = catalog.inventory(service.anchor_run, environ=service.environ)
    assert inventory["total"] == 1
    item = inventory["items"][0]
    assert len(item["originals"]) == 1
    assert [content["tier"] for content in item["contents"]] == ["fulltext"]
    assert saved_duplicate["result"].get("already_in_library") is True
    # The answer comes from the saved receipt, not from the captured file.
    (service.store.files_dir / f"{duplicate}.pdf").unlink()
    replayed = service.handle_message(_message("library_save", capture_id=duplicate))
    assert replayed["ok"] and replayed["result"].get("already_in_library") is True, replayed

    if not lose_receipt:
        abstract = reviewed_download(3, "abstract")
        saved_abstract = service.handle_message(_message("library_save", capture_id=abstract))
        assert saved_abstract["ok"] and saved_abstract["result"]["status"] == "saved", saved_abstract
        assert not saved_abstract["result"].get("already_in_library")
        item = catalog.inventory(service.anchor_run, environ=service.environ)["items"][0]
        assert len(item["originals"]) == 1
        assert sorted(content["tier"] for content in item["contents"]) == ["abstract", "fulltext"]


def test_standalone_browser_page_without_author_or_year_saves_original_and_parsed_text(
    work_area, monkeypatch,
):
    service = _service(work_area)
    from core.app.library import catalog
    from core.fetch.storage import content_store
    from core.parse import extract

    extracted_files = []
    extract_text = extract.extract_text

    def track_extraction(path, *args, **kwargs):
        extracted_files.append(path)
        return extract_text(path, *args, **kwargs)

    monkeypatch.setattr(extract, "extract_text", track_extraction)

    source_url = "https://publisher.example/research/standalone-page"
    body = (
        "<!doctype html><html><head><title>A Standalone Research Page</title></head>"
        "<body><main><article><h1>A Standalone Research Page</h1><p>"
        + "This page contains enough readable text for explicit user review and full-text storage. " * 25
        + "</p></article></main></body></html>"
    ).encode("utf-8")
    request = queue_library_capture(service=service)
    capture = _upload(
        service,
        body,
        request_id=request["request_id"],
        file_name="standalone.html",
        source_url=source_url,
    )
    inspected = service.handle_message(_message(
        "library_inspect", capture_id=capture["capture_id"],
    ))
    assert inspected["ok"], inspected
    metadata = inspected["result"]["metadata"]
    assert metadata["title"] == "A Standalone Research Page"
    assert metadata["url"] == source_url
    assert not metadata.get("authors")
    assert not metadata.get("year")
    assert "This page contains enough readable text" in inspected["result"]["preview_text"]
    assert len(inspected["result"]["preview_text"]) == 1600
    assert len(extracted_files) == 1
    reviewed = service.handle_message(_message(
        "library_review",
        capture_id=capture["capture_id"],
        operator_attested=True,
        reason="I checked the visible publisher page.",
        metadata=metadata,
    ))
    assert reviewed["ok"], reviewed
    saved = service.handle_message(_message(
        "library_save", capture_id=capture["capture_id"],
    ))
    assert saved["ok"], saved
    assert saved["result"]["status"] == "saved"

    inventory = catalog.inventory(service.anchor_run, environ=service.environ)
    assert inventory["total"] == 1
    item = inventory["items"][0]
    assert item["url"] == source_url
    assert len(item["originals"]) == 1 and item["originals"][0]["available"] is True
    assert len(item["contents"]) == 1 and item["contents"][0]["reusable"] is True
    connection = content_store._connect(service.anchor_run, service.environ)
    try:
        assert connection.execute("SELECT COUNT(*) FROM work_resolution_cache").fetchone()[0] == 0
    finally:
        connection.close()


@pytest.mark.parametrize("file_name", [
    "standalone.html", "standalone.txt", "standalone.pdf",
    "abstract_only.html", "abstract_only.txt", "abstract_only.pdf",
])
def test_standalone_abstract_capture_stores_only_abstract_tier(work_area, file_name):
    service = _service(work_area)
    from core.fetch.storage import content_store

    title = "Standalone Abstract Capture"
    doi = "10.1234/standalone-abstract"
    abstract = "ABSTRACT_ONLY_SENTINEL The captured source reports a safe result."
    body_marker = "BODY_MUST_NOT_BE_STORED"
    abstract_only = file_name.startswith("abstract_only")
    if file_name.endswith(".html"):
        html_body = (
            "<!doctype html><html><head>"
            f"<meta name='citation_doi' content='{doi}'>"
            f"<meta name='citation_title' content='{title}'>"
            f"<meta name='citation_abstract' content='{abstract}'>"
        )
        if abstract_only:
            html_body += "</head></html>"
        else:
            html_body += (
                "</head><body><main><h1>"
                f"{title}</h1><p>{body_marker} "
                + "The main article body contains enough readable text for library review. " * 12
                + "</p></main></body></html>"
            )
        body = html_body.encode("utf-8")
    elif file_name.endswith(".txt"):
        text_body = f"{title}\nJane Doe\n2024\nDOI: {doi}\n\nAbstract\n{abstract}\n"
        if not abstract_only:
            text_body += (
                f"\nIntroduction\n{body_marker} "
                + "The main article body contains enough readable text for library review. " * 12
                + "\n"
            )
        body = text_body.encode("utf-8")
    else:
        import fitz

        document = fitz.open()
        page = document.new_page()
        page.insert_text((72, 80), title, fontsize=16)
        page.insert_text((72, 105), "Jane Doe", fontsize=11)
        page.insert_text((72, 125), "2024", fontsize=11)
        page.insert_text((72, 145), f"https://doi.org/{doi}", fontsize=10)
        page.insert_text((72, 185), "Abstract", fontsize=12)
        page.insert_textbox((72, 205, 520, 300), abstract, fontsize=10)
        if not abstract_only:
            page.insert_text((72, 330), "Introduction", fontsize=12)
            page.insert_textbox(
                (72, 350, 520, 700),
                body_marker + " " + "The main article body contains enough readable text for library review. " * 12,
                fontsize=10,
            )
        body = document.tobytes()
        document.close()

    request = queue_library_capture(service=service)
    capture = _upload(
        service, body, request_id=request["request_id"], file_name=file_name,
        source_url="https://publisher.example/abstract",
    )
    inspected = service.handle_message(_message(
        "library_inspect", capture_id=capture["capture_id"],
    ))
    assert inspected["ok"], inspected
    metadata = {
        "title": title,
        "doi": doi,
        "year": 2024,
        "authors": [{"name": "Jane Doe", "given": "Jane", "family": "Doe"}],
    }
    reviewed = service.handle_message(_message(
        "library_review", capture_id=capture["capture_id"],
        operator_attested=True, source_tier="abstract",
        reason="I checked the source identity and selected its abstract.",
        metadata=metadata,
    ))
    assert reviewed["ok"], reviewed
    assert reviewed["result"]["status"] == "library_reviewed", reviewed
    assert reviewed["result"]["source_tier"] == "abstract"

    with _connection(service.store) as connection:
        tier = connection.execute(
            "SELECT task_source_tier FROM captures WHERE capture_id=?",
            (capture["capture_id"],),
        ).fetchone()[0]
    assert tier == "abstract"

    saved = service.handle_message(_message(
        "library_save", capture_id=capture["capture_id"],
    ))
    assert saved["ok"], saved
    assert saved["result"]["status"] == "saved"
    assert saved["result"]["source_tier"] == "abstract"

    ref = {"doi": doi, "title": title}
    fulltext = content_store.find_reusable_parsed_text(
        service.anchor_run, ref, tiers=("fulltext",), environ=service.environ,
    )
    abstract_text = content_store.find_reusable_parsed_text(
        service.anchor_run, ref, tiers=("abstract",), environ=service.environ,
    )
    assert fulltext is None
    assert abstract_text is not None
    assert abstract_text["tier"] == "abstract"
    stored_text = Path(abstract_text["stored_path"]).read_text(encoding="utf-8")
    assert "ABSTRACT_ONLY_SENTINEL" in stored_text
    assert body_marker not in stored_text


def test_standalone_abstract_without_explicit_section_stops_before_archiving(work_area):
    service = _service(work_area)
    from core.app.library import catalog

    body = b"Standalone Abstract Capture\nJane Doe\n2024\nNo abstract heading here."
    capture = _upload(service, body, file_name="no-abstract.txt")
    inspected = service.handle_message(_message(
        "library_inspect", capture_id=capture["capture_id"],
    ))
    assert inspected["ok"], inspected
    reviewed = service.handle_message(_message(
        "library_review", capture_id=capture["capture_id"],
        operator_attested=True, source_tier="abstract",
        reason="I checked the source identity.",
        metadata={
            "title": "Standalone Abstract Capture",
            "doi": "10.1234/missing-abstract",
            "year": 2024,
            "authors": [{"name": "Jane Doe", "given": "Jane", "family": "Doe"}],
        },
    ))
    assert reviewed["ok"], reviewed
    assert reviewed["result"]["status"] == "needs_review"
    assert "explicitly headed abstract section" in reviewed["result"]["inspection"]["reason"]
    assert catalog.inventory(service.anchor_run, environ=service.environ)["total"] == 0


def test_frozen_build_rejects_the_development_extension_origin(monkeypatch, capsys):
    from core.app.browser_capture import host as host_module, install

    store_origin = f"chrome-extension://{install.STORE_EXTENSION_ID}/"
    monkeypatch.setattr(install, "is_frozen", lambda: True)
    monkeypatch.setattr(host_module, "is_frozen", lambda: True)
    assert run_native_host([EXTENSION_ORIGIN]) == 2
    assert "origin is not allowed" in capsys.readouterr().err
    assert install.allowed_extension_origins() == (store_origin,)

    monkeypatch.setattr(install, "is_frozen", lambda: False)
    assert install.allowed_extension_origins() == (EXTENSION_ORIGIN, store_origin)


def _msix_long_path_root(tmp_path, monkeypatch):
    """Simulate an MSIX root whose physical spelling needs the extended namespace.

    A short virtual junction maps to a long physical root, and an unprefixed
    final path of 260 characters or more fails as with LongPathsEnabled=0.
    """
    if os.name != "nt":
        pytest.skip("MSIX long-path resolution is Windows-specific")
    import _winapi
    import ntpath
    from core.shared.filesystem_paths import io_path

    base = tmp_path / "LocalCache"
    physical = base / ("p" * max(1, 200 - len(str(base)) - 1))
    os.makedirs(io_path(physical))
    virtual = tmp_path / "v"
    _winapi.CreateJunction(str(physical), str(virtual))
    real = ntpath._getfinalpathname

    def limited(path):
        if not str(path).startswith("\\\\?\\") and len(str(path)) >= 260:
            raise OSError(0, "The filename or extension is too long", str(path), 206)
        return real(path)

    monkeypatch.setattr(ntpath, "_getfinalpathname", limited)
    return virtual, physical


def test_safe_file_accepts_an_msix_long_physical_path(tmp_path, monkeypatch):
    from core.app.browser_capture.validation import _safe_file

    virtual, physical = _msix_long_path_root(tmp_path, monkeypatch)
    files = virtual / "files"
    files.mkdir()
    child = files / ("c" * 80 + ".pdf")
    child.write_bytes(b"%PDF-1.4 long path")
    naive_child = child.resolve(strict=True)
    assert str(naive_child).startswith("\\\\?\\")
    assert not naive_child.is_relative_to(files.resolve(strict=True))

    resolved = _safe_file(child, files)

    assert resolved == physical / "files" / child.name
    assert not str(resolved).startswith("\\\\?\\")


def test_current_capture_stage_binds_an_msix_long_physical_path(tmp_path, monkeypatch):
    from core.app.browser_capture.task_match import _current_capture_stage
    from core.app.commands import tasks as task_commands
    from core.app.commands.tasks_stage_validation import guided_fetch_stage_key

    virtual, physical = _msix_long_path_root(tmp_path, monkeypatch)
    ref_key = guided_fetch_stage_key("r1")
    stage_dir = virtual / "sources" / "guided_fetch_stages" / ref_key
    stage_dir.mkdir(parents=True)
    staged = stage_dir / ("00000001-" + "a" * 12 + "-source-" + "s" * 40 + ".pdf")
    staged.write_bytes(b"%PDF-1.4 staged")
    digest = hashlib.sha256(b"%PDF-1.4 staged").hexdigest()
    record = {
        "action": "stage", "task_id": "fetch:r1", "task_kind": "fetch",
        "task_generation": 1, "ref_id": "r1", "identity_attested": True,
        "source_tier": "fulltext", "sha256": digest,
    }
    payload = {
        "found": True, "guided_fetch": True, "identity_attested": True,
        "source_tier": "fulltext", "file_path": str(staged),
    }
    monkeypatch.setattr(
        task_commands, "load_guided_fetch_stage_artifacts",
        lambda _run: {"issues": {}, "latest": {ref_key: {"record": record, "payload": payload}}},
    )
    request = {
        "request_id": "q1", "run_dir": str(virtual), "ref_id": "r1",
        "task_id": "fetch:r1", "task_kind": "fetch", "task_generation": 1,
    }
    capture = {
        "request_id": "q1", "mode": "task", "role": "main", "operator_confirmed": 1,
        "status": "staged", "task_source_tier": "fulltext", "expected_sha256": digest,
    }
    assert not staged.resolve(strict=True).is_relative_to(virtual.resolve(strict=True))

    stage = _current_capture_stage(request, capture)

    assert stage is not None
    assert stage["file_path"] == physical / staged.relative_to(virtual)
    assert not str(stage["file_path"]).startswith("\\\\?\\")


def test_queue_creation_yields_to_a_process_that_created_it_first(work_area):
    from core.app.browser_capture.schema import SCHEMA_VERSION, ensure_schema

    other = CaptureStore(work_area)
    lock_requests = []

    class SlowerConnection(sqlite3.Connection):
        """Let another process create the queue just before this one locks it."""

        def execute(self, sql, *parameters):
            if sql == "BEGIN IMMEDIATE":
                lock_requests.append(sql)
                other.prepare()
            return super().execute(sql, *parameters)

    other.directory.mkdir(parents=True)
    connection = sqlite3.connect(other.database, factory=SlowerConnection)
    try:
        ensure_schema(connection)
        assert lock_requests == ["BEGIN IMMEDIATE"]
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert not connection.in_transaction
    finally:
        connection.close()
    other.mark_seen()
    assert other.last_seen()


def test_failed_queue_creation_leaves_no_partial_schema(work_area, monkeypatch):
    from core.app.browser_capture import schema

    store = CaptureStore(work_area)
    tables, version = schema._schema().split("PRAGMA user_version")
    broken = f"{tables}CREATE TABLE capture_requests (x);\nPRAGMA user_version{version}"
    monkeypatch.setattr(schema, "_schema", lambda: broken)
    with pytest.raises(sqlite3.OperationalError, match="already exists"):
        store.prepare()
    with store.connect() as connection:
        assert connection.execute("SELECT name FROM sqlite_master").fetchall() == []
    monkeypatch.undo()
    store.prepare()
    store.mark_seen()
    assert store.last_seen()


def test_wal_switch_waits_for_a_busy_database_but_raises_other_errors(monkeypatch):
    from core.app.browser_capture import schema

    def failure(code):
        error = sqlite3.OperationalError("simulated")
        error.sqlite_errorcode = code
        return error

    class Connection:
        def __init__(self, *errors):
            self.errors = list(errors)

        def execute(self, _sql):
            if self.errors:
                raise self.errors.pop(0)

    monkeypatch.setattr(schema.time, "sleep", lambda _seconds: None)
    busy = Connection(failure(sqlite3.SQLITE_BUSY), failure(sqlite3.SQLITE_BUSY))
    schema.use_wal(busy)
    assert not busy.errors
    with pytest.raises(sqlite3.OperationalError):
        schema.use_wal(Connection(failure(sqlite3.SQLITE_READONLY)))
    monkeypatch.setattr(schema, "BUSY_TIMEOUT_SECONDS", 0.0)
    with pytest.raises(sqlite3.OperationalError):
        schema.use_wal(Connection(failure(sqlite3.SQLITE_BUSY)))
