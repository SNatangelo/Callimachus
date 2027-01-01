# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bind Chrome Library writes to the storage and authority selected by the app."""
from __future__ import annotations

from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import subprocess
import sys

from core.app.runtime_paths import is_frozen, resource_root
from core.fetch.storage import content_store
from core.shared.child_window import child_window_flags
from .install import allowed_extension_origins
from .store import CaptureStore, MAX_NATIVE_MESSAGE_BYTES, _reject_link_components

_SOCKET = "CITATION_VERIFIER_INTEGRITY_SOCKET"
_STATE = content_store.ENV_STATE_DIR
_OPERATIONS = {"library_save", "library_bibliography_save"}
_BINDING = "library-writer.json"


def binding_environment(binding):
    return {_STATE: binding["state_dir"], _SOCKET: binding["socket"]}


def require_standalone_profile(runs_root):
    from core.infra.db.connection import connect_readonly
    from core.infra.db.execution_assurance_storage import read

    for database in runs_root.glob("*/run.sqlite"):
        connection = connect_readonly(str(database))
        try:
            if read(connection).protection == "agent_attested":
                raise ValueError("reconnect this protected profile with its configured integrity authority")
        finally:
            connection.close()


def load_binding(store):
    path = store.directory / _BINDING
    _reject_link_components(path)
    if not path.is_file():
        raise ValueError("Open a Chrome capture from Callimachus to reconnect this Library, then retry. Your capture is retained.")
    if os.name == "posix" and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
        raise ValueError("Chrome Library registration must be private to the current user")
    with path.open("rb") as stream:
        body = stream.read(16385)
    if len(body) > 16384:
        raise ValueError("Chrome Library registration is too large")
    value = json.loads(body)
    fields = {"mode", "profile", "runs_root", "store", "state_dir", "socket", "python", "runner"}
    if not isinstance(value, dict) or set(value) != fields or not all(isinstance(v, str) for v in value.values()):
        raise ValueError("invalid Chrome Library registration")
    profile = store.root.resolve()
    runs = profile / "runs"
    if value["profile"] != str(profile) or value["runs_root"] != str(runs):
        raise ValueError("Chrome Library registration belongs to a different profile")
    for key in ("state_dir", "socket", "python", "runner"):
        if value[key] and not Path(value[key]).is_absolute():
            raise ValueError("Chrome Library registration contains a relative path")
    storage = Path(content_store.storage_root(str(runs / ".desktop-cache-anchor"), binding_environment(value))).resolve()
    if str(storage) != value["store"]:
        raise ValueError("Chrome Library registration selects a different store")
    if value["mode"] == "standalone":
        if value["socket"] or value["runner"] or value["python"]:
            raise ValueError("invalid standalone Chrome Library registration")
    elif value["mode"] != "protected" or not all(value[k] for k in ("socket", "runner", "python")) or Path(value["runner"]).name != "run.py":
        raise ValueError("invalid protected Chrome Library registration")
    return value


def provision(service):
    """Only explicit app registration and desktop capture actions call this."""
    store = service.store
    profile = store.root.resolve()
    socket = str(service.environ.get(_SOCKET) or "").strip()
    state = str(service.environ.get(_STATE) or "").strip()
    storage = Path(content_store.storage_root(service.anchor_run, service.environ)).resolve()
    path = store.directory / _BINDING
    with store.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        previous = load_binding(store) if path.exists() else None
        if previous and previous["mode"] == "protected" and not socket:
            return
        if not socket:
            require_standalone_profile(service.runs_root)
        if socket and not Path(socket).is_absolute():
            raise ValueError("the Chrome Library authority socket must be an absolute path")
        if socket and is_frozen():
            if not previous or previous["mode"] != "protected":
                raise ValueError("register this protected profile with the installed official source runner")
            python, runner = previous["python"], previous["runner"]
        else:
            python = sys.executable if socket else ""
            runner = str(resource_root() / "run.py") if socket else ""
        value = {
            "mode": "protected" if socket else "standalone", "profile": str(profile),
            "runs_root": str(service.runs_root.resolve()), "store": str(storage),
            "state_dir": str(Path(state).resolve()) if state else "", "socket": socket,
            "python": python, "runner": runner,
        }
        if previous != value:
            store._write_managed_json(path, value)


def register_protected_profile(profile):
    from .service import BrowserCaptureService

    try:
        socket = os.environ.get(_SOCKET, "").strip()
        if is_frozen() or not Path(profile).is_absolute() or not socket:
            raise ValueError("registration requires the installed source runner, an absolute profile and its configured authority socket")
        service = BrowserCaptureService(profile, environ={_STATE: os.environ.get(_STATE, ""), _SOCKET: socket})
        provision(service)
        if load_binding(service.store)["mode"] != "protected":
            raise ValueError("the Chrome Library profile has no protected writer")
        return 0
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def submit_protected(store, binding, origin, message):
    if origin not in allowed_extension_origins() or message.get("type") not in _OPERATIONS:
        raise ValueError("unsupported Chrome Library writer request")
    runner = Path(binding["runner"])
    python = Path(binding["python"])
    if is_frozen():
        if sys.platform != "linux" or runner.name != "run.py" or not python.name.startswith("python"):
            raise ValueError("this packaged installation needs an official Linux source runner")
        # A frozen host must never execute a user-editable external launcher.
        for binary in (runner, python):
            for component in (binary.resolve(strict=True), *binary.resolve().parents, *binary.parents):
                if component.stat().st_uid != 0 or component.stat().st_mode & 0o022:
                    raise ValueError("the external source runner must be administrator-owned and immutable to the browser user")
    elif runner.resolve() != (resource_root() / "run.py").resolve() or python.resolve() != Path(sys.executable).resolve():
        raise ValueError("Chrome Library registration points outside the current official source installation")
    request = json.dumps({"origin": origin, "message": message}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(request) > MAX_NATIVE_MESSAGE_BYTES + 512:
        raise ValueError("Chrome Library writer input exceeds the supported limit")
    environment = {key: os.environ[key] for key in (
        "PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT", "WINDIR", "TMP", "TEMP",
    ) if key in os.environ}
    environment.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    try:
        completed = subprocess.run(
            [binding["python"], binding["runner"], "--browser-library-save", str(store.root.resolve())],
            input=request, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=environment, timeout=180, check=False,
            creationflags=child_window_flags(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Chrome Library writer timed out. Check the capture before retrying.") from exc
    if completed.returncode or len(completed.stdout) > MAX_NATIVE_MESSAGE_BYTES:
        raise RuntimeError("the official Chrome Library writer did not return a valid result")
    result = json.loads(completed.stdout)
    if not isinstance(result, dict) or result.get("id") != message["id"] or type(result.get("ok")) is not bool:
        raise ValueError("the official Chrome Library writer returned an invalid response")
    return result


def writer_main(profile):
    """Private stdio entry point of the official, independently attested run.py."""
    from .service import BrowserCaptureService

    message_id = None
    try:
        body = sys.stdin.buffer.read(MAX_NATIVE_MESSAGE_BYTES + 513)
        if len(body) > MAX_NATIVE_MESSAGE_BYTES + 512:
            raise ValueError("Chrome Library writer request is too large")
        request = json.loads(body)
        if not isinstance(request, dict) or set(request) != {"origin", "message"} or request["origin"] not in allowed_extension_origins():
            raise ValueError("Chrome Library writer origin is not allowed")
        message = request["message"]
        if not isinstance(message, dict) or message.get("type") not in _OPERATIONS:
            raise ValueError("unsupported Chrome Library writer operation")
        message_id = message.get("id")
        with redirect_stdout(sys.stderr):
            store = CaptureStore(profile)
            binding = load_binding(store)
            if (binding["mode"] != "protected" or is_frozen()
                    or Path(binding["runner"]).resolve() != Path(sys.argv[0]).resolve()
                    or Path(binding["python"]).resolve() != Path(sys.executable).resolve()):
                raise ValueError("the protected profile requires its registered official source runner")
            service = BrowserCaptureService(store.root, environ=binding_environment(binding))
            result = service.handle_message(message)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        result = {"id": message_id, "ok": False, "error": str(exc)[:1000]}
    response = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(response) > MAX_NATIVE_MESSAGE_BYTES:
        return 2
    sys.stdout.buffer.write(response)
    return 0
