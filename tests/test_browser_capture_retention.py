# tests/test_browser_capture_retention.py
"""Files of captures dealt with long ago are removed; anything in doubt stays."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import io
import os
from pathlib import Path
import struct
import threading
import time
from types import SimpleNamespace
import uuid

import pytest

from core.app.browser_capture import queue_library_capture
from core.app.browser_capture import host, retention
from core.app.browser_capture import service as service_module
from core.app.browser_capture.install import EXTENSION_ORIGIN
from tests.test_browser_capture import _connection, _message, _service, _upload, work_area  # noqa: F401

BODY = (
    "<!doctype html><html><head><title>A Kept Research Page</title></head>"
    "<body><main><article><h1>A Kept Research Page</h1><p>"
    + "This page contains enough readable text for explicit review and storage. " * 25
    + "</p></article></main></body></html>"
).encode("utf-8")


def _later(days: int = 31) -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=days)


def _saved(service) -> tuple[str, str, Path]:
    request = queue_library_capture(service=service)
    capture_id = _upload(
        service, BODY, request_id=request["request_id"], file_name="page.html",
    )["capture_id"]
    inspected = service.handle_message(_message("library_inspect", capture_id=capture_id))
    assert inspected["ok"], inspected
    for kind, fields in (
        ("library_review", {
            "operator_attested": True, "reason": "Checked the page.",
            "metadata": inspected["result"]["metadata"],
        }),
        ("library_save", {}),
    ):
        reply = service.handle_message(_message(kind, capture_id=capture_id, **fields))
        assert reply["ok"], reply
    return capture_id, request["request_id"], service.store.files_dir / f"{capture_id}.html"


def _row(service, tmp: Path, status: str, *, error=None, run_copy=True, age=40,
         request_status="completed", updated_at=None) -> Path:
    """A task capture in the given state, with the run copy staging would make."""
    capture_id, request_id = str(uuid.uuid4()), str(uuid.uuid4())
    body = f"source {capture_id}".encode("utf-8")
    service.store.prepare()
    path = service.store.files_dir / f"{capture_id}.txt"
    path.write_bytes(body)
    run_dir = tmp / "runs" / capture_id
    if run_copy:
        stage = run_dir / "sources" / "guided_fetch_stages" / "ref"
        stage.mkdir(parents=True)
        (stage / "00000001-source.txt").write_bytes(body)
    stamp = updated_at or (datetime.now(timezone.utc) - timedelta(days=age)).isoformat()
    with _connection(service.store) as connection:
        connection.execute(
            "INSERT INTO capture_requests(request_id,mode,status,run_dir,created_at,updated_at)"
            " VALUES(?,'task',?,?,?,?)",
            (request_id, request_status, str(run_dir), stamp, stamp),
        )
        connection.execute(
            "INSERT INTO captures(capture_id,request_id,mode,status,file_name,extension,"
            "content_type,role,expected_sha256,byte_count,file_path,importer_session_id,"
            "last_error,created_at,updated_at) VALUES(?,?,'task',?,'source.txt','.txt',"
            "'text/plain','main',?,?,?,'session',?,?,?)",
            (capture_id, request_id, status, hashlib.sha256(body).hexdigest(), len(body),
             str(path), error, stamp, stamp),
        )
    return path


def _wait_for_cleanup() -> None:
    for thread in threading.enumerate():
        if thread.name == "callimachus-capture-cleanup":
            thread.join(timeout=30)
            assert not thread.is_alive()


def test_saved_capture_file_goes_after_30_days_and_its_history_stays(work_area):
    service = _service(work_area)
    capture_id, request_id, path = _saved(service)

    retention.clear_dealt_with_captures(service, now=_later(29))
    assert path.is_file()
    retention.clear_dealt_with_captures(service, now=_later())
    assert not path.exists()

    status = service.handle_message(_message("status", capture_id=capture_id))
    assert status["ok"] and status["result"]["status"] == "saved", status
    again = service.handle_message(_message("library_save", capture_id=capture_id))
    assert again["ok"], again
    begin = service.handle_message(_message(
        "begin", capture_id=capture_id, request_id=request_id, file_name="page.html",
        content_type="text/html;charset=utf-8", source_url="https://example.test/source",
        role="main", size=len(BODY), sha256=hashlib.sha256(BODY).hexdigest(),
    ))
    assert begin["ok"] and begin["result"]["status"] == "saved", begin


def test_saved_capture_file_stays_when_the_library_copy_is_gone(work_area):
    from core.fetch.storage import content_store

    service = _service(work_area)
    _capture_id, _request_id, path = _saved(service)
    root = Path(content_store.storage_root(service.anchor_run, service.environ))
    [original] = [
        item for item in root.rglob("*.html") if item.read_bytes() == BODY
    ]
    original.unlink()

    retention.clear_dealt_with_captures(service, now=_later())

    assert path.is_file()


def test_an_applied_capture_goes_only_when_the_run_has_the_copy(work_area):
    service = _service(work_area)
    held = _row(service, work_area, "applied")
    only_copy = _row(service, work_area, "applied", run_copy=False)
    recent = _row(service, work_area, "applied", age=29)

    retention.clear_dealt_with_captures(service)

    assert not held.exists()
    assert only_copy.is_file() and recent.is_file()


@pytest.mark.parametrize("error", [retention.DISCARDED_BY_USER, retention.REPLACED_BY_USER])
def test_a_capture_the_user_gave_up_goes_after_30_days_without_a_second_copy(work_area, error):
    service = _service(work_area)
    held = _row(service, work_area, "rejected", error=error)
    only_copy = _row(service, work_area, "rejected", error=error, run_copy=False)
    recent = _row(service, work_area, "rejected", error=error, run_copy=False, age=29)
    still_open = _row(
        service, work_area, "rejected", error=error, run_copy=False, request_status="queued",
    )
    undated = _row(
        service, work_area, "rejected", error=error, run_copy=False, updated_at="unknown",
    )
    changed = _row(service, work_area, "rejected", error=error)
    changed.write_bytes(b"other bytes")

    retention.clear_dealt_with_captures(service)

    assert not held.exists() and not only_copy.exists()
    assert all(path.is_file() for path in (recent, still_open, undated, changed))


@pytest.mark.parametrize("status,options", [
    ("pending_review", {}), ("awaiting_desktop_stage", {}), ("staged", {}),
    ("answered", {}), ("library_review", {}), ("library_reviewed", {}),
    ("library_reviewed", {"error": "Library save failed"}),  # can be retried
    ("rejected", {"error": "capture is bound to a different run", "request_status": "queued"}),
    ("rejected", {"error": "capture is bound to a different run", "updated_at": "unknown"}),
    ("applied", {"request_status": "answer_pending"}),
    ("applied", {"updated_at": "unknown"}),
    ("applied", {"updated_at": "2026-01-01T00:00:00"}),
])
def test_waiting_open_and_ambiguous_captures_are_kept(work_area, status, options):
    service = _service(work_area)
    path = _row(service, work_area, status, age=400, **options)

    retention.clear_dealt_with_captures(service)

    assert path.is_file()


@pytest.mark.parametrize("error", [
    "the bound Guided Fetch task no longer accepts this capture",
    "the bound run task or generation is no longer current",
    "another source mutation is already queued for this reference",
    "",  # str() of a bare TimeoutError()
    None,
])
def test_a_capture_the_app_rejected_goes_after_30_days_without_a_second_copy(work_area, error):
    service = _service(work_area)
    old = _row(service, work_area, "rejected", error=error, run_copy=False, age=31)
    recent = _row(service, work_area, "rejected", error=error, run_copy=False, age=29)

    retention.clear_dealt_with_captures(service)

    assert not old.exists() and recent.is_file()
    with _connection(service.store) as connection:
        assert connection.execute("SELECT COUNT(*) FROM captures").fetchone()[0] == 2


def test_a_rejected_file_that_is_missing_or_changed_is_left_alone(work_area):
    service = _service(work_area)
    error = "the bound Fetch task or generation is no longer pending"
    missing = _row(service, work_area, "rejected", error=error, run_copy=False)
    missing.unlink()
    changed = _row(service, work_area, "rejected", error=error, run_copy=False)
    changed.write_bytes(b"other bytes")

    retention.clear_dealt_with_captures(service)

    assert not missing.exists() and changed.is_file()


def test_a_recorded_path_outside_the_store_is_never_followed(work_area):
    service = _service(work_area)
    inside = _row(service, work_area, "applied")
    outside = work_area / inside.name
    outside.write_bytes(inside.read_bytes())
    with _connection(service.store) as connection:
        connection.execute("UPDATE captures SET file_path=?", (str(outside),))

    retention.clear_dealt_with_captures(service)

    assert outside.is_file() and inside.is_file()


def test_abandoned_and_rejected_part_files_are_already_cleared_at_host_start(work_area):
    from core.app.browser_capture.transfer import clear_abandoned_uploads

    service = _service(work_area)
    service.store.prepare()
    part = service.store.uploads_dir / f"{uuid.uuid4()}.part"
    part.write_bytes(b"left over")
    old = time.time() - 31 * 86400
    os.utime(part, (old, old))

    clear_abandoned_uploads(service.store)

    assert not part.exists()


def _run_host(service, monkeypatch) -> bytes:
    """One Chrome start that hangs up at once; returns what it wrote to Chrome."""
    monkeypatch.setattr(service_module, "BrowserCaptureService", lambda *a, **k: service)
    monkeypatch.setattr(host.sys, "stdin", SimpleNamespace(buffer=io.BytesIO()))
    output = io.BytesIO()
    monkeypatch.setattr(host.sys, "stdout", SimpleNamespace(buffer=output))
    if host.sys.platform == "win32":
        from core.infra.platforms.browser_host import windows

        monkeypatch.setattr(windows, "set_binary_stdio", lambda *_streams: None)
    assert host.run_native_host([EXTENSION_ORIGIN]) == 0
    return output.getvalue()


@pytest.mark.parametrize("broken", [False, True], ids=["works", "fails"])
def test_host_start_clears_old_files_and_survives_a_failure(work_area, monkeypatch, broken):
    service = _service(work_area)
    path = _row(service, work_area, "applied")
    logged = []
    if broken:
        monkeypatch.setattr(
            retention, "_run_holds_copy", lambda row: (_ for _ in ()).throw(OSError("locked")),
        )
    monkeypatch.setattr(retention, "record_startup_diagnostic", logged.append)

    written = _run_host(service, monkeypatch)
    _wait_for_cleanup()

    assert written == b""
    assert path.is_file() is broken
    assert bool(logged) is broken


def test_host_serves_chrome_without_waiting_for_the_cleanup(work_area, monkeypatch):
    service = _service(work_area)
    path = _row(service, work_area, "applied")
    release = threading.Event()
    held = retention._run_holds_copy

    def slow(row):
        release.wait(10)
        return held(row)

    monkeypatch.setattr(retention, "_run_holds_copy", slow)

    _run_host(service, monkeypatch)
    still_there = path.is_file()
    release.set()
    _wait_for_cleanup()

    assert still_there and not path.exists()


def test_files_that_must_stay_do_not_keep_later_ones_from_being_reached(work_area, monkeypatch):
    service = _service(work_area)
    stuck = [_row(service, work_area, "applied", run_copy=False, age=60) for _ in range(5)]
    deletable = _row(service, work_area, "applied", age=35)
    clock = [0.0]
    held = retention._run_holds_copy

    def slow(row):
        clock[0] += 10.0  # a run on a slow share
        return held(row)

    monkeypatch.setattr(retention, "_run_holds_copy", slow)
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    retention.clear_dealt_with_captures(service)

    assert not deletable.exists() and all(path.is_file() for path in stuck)


def test_a_start_cut_short_does_not_always_begin_with_the_same_capture(work_area, monkeypatch):
    service = _service(work_area)
    for _ in range(6):
        _row(service, work_area, "applied", run_copy=False)
    first = set()

    def cut_short(row):
        first.add(row["run_dir"])
        raise KeyboardInterrupt

    monkeypatch.setattr(retention, "_run_holds_copy", cut_short)
    for _ in range(40):
        with pytest.raises(KeyboardInterrupt):
            retention.clear_dealt_with_captures(service)

    assert len(first) > 1


def test_desktop_start_clears_old_files_off_the_calling_thread(work_area, monkeypatch):
    service = _service(work_area)
    path = _row(service, work_area, "applied")
    monkeypatch.setattr(service_module, "user_data_root", lambda: service.state_root)

    worker = retention.start_background_cleanup()

    assert worker is not None and worker.daemon
    worker.join(timeout=30)
    assert not path.exists()


def test_desktop_start_creates_no_queue_and_logs_a_failure(work_area, monkeypatch):
    logged = []
    monkeypatch.setattr(retention, "record_startup_diagnostic", logged.append)
    monkeypatch.setattr(service_module, "user_data_root", lambda: work_area / "unused")
    assert retention.start_background_cleanup() is None
    assert not (work_area / "unused").exists() and not logged

    service = _service(work_area)
    service.store.prepare()
    monkeypatch.setattr(service_module, "user_data_root", lambda: service.state_root)
    monkeypatch.setattr(
        retention, "clear_dealt_with_captures",
        lambda _service: (_ for _ in ()).throw(OSError("locked")),
    )
    retention.start_background_cleanup().join(timeout=30)
    assert len(logged) == 1 and "locked" in logged[0]


def test_desktop_start_leaves_an_empty_queue_file_alone(work_area, monkeypatch):
    database = work_area / "empty" / "browser_capture" / "queue.sqlite3"
    database.parent.mkdir(parents=True)
    database.write_bytes(b"")
    monkeypatch.setattr(service_module, "user_data_root", lambda: work_area / "empty")

    worker = retention.start_background_cleanup()
    _wait_for_cleanup()

    assert worker is None and database.stat().st_size == 0
    assert os.listdir(database.parent) == ["queue.sqlite3"]


def test_desktop_start_also_removes_abandoned_transfers(work_area, monkeypatch):
    service = _service(work_area)
    service.store.prepare()
    old, fresh = (service.store.uploads_dir / f"{uuid.uuid4()}.part" for _ in range(2))
    for part in (old, fresh):
        part.write_bytes(b"left over")
    stamp = time.time() - 2 * 86400
    os.utime(old, (stamp, stamp))
    monkeypatch.setattr(service_module, "user_data_root", lambda: service.state_root)

    retention.start_background_cleanup().join(timeout=30)

    assert not old.exists() and fresh.is_file()
