# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Transport and registration contracts independent of browser UI automation."""
from __future__ import annotations
import io
import json
import os
import struct
import pytest
from core.app.browser_capture import host, install

def _frame(value):
    body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    return struct.pack("<I", len(body)) + body

def test_native_wire_preserves_multiple_utf8_frames():
    class Service:
        def __init__(self): self.received = []
        def handle_message(self, message):
            self.received.append(message)
            return {"id": message["id"], "ok": True}
    service = Service()
    messages = [{"id": "prima", "title": "CittÃƒÂ "}, {"id": "seconda", "title": "Ã§Â§â€˜Ã¥Â­Â¦"}]
    output = io.BytesIO()
    assert host._serve(io.BytesIO(b"".join(_frame(value) for value in messages)), output, service) == 0
    assert service.received == messages
    output.seek(0)
    replies = []
    while header := output.read(4):
        replies.append(json.loads(output.read(struct.unpack("<I", header)[0])))
    assert replies == [{"id": "prima", "ok": True}, {"id": "seconda", "ok": True}]

@pytest.mark.parametrize("payload", [b"x", struct.pack("<I", 5)+b"ab", struct.pack("<I", 0), struct.pack("<I", 1024*1024+1)])
def test_native_wire_rejects_invalid_or_truncated_frames(payload):
    class Service:
        def handle_message(self, message): pytest.fail("invalid frame was dispatched")
    with pytest.raises(ValueError):
        host._serve(io.BytesIO(payload), io.BytesIO(), Service())

@pytest.mark.parametrize(
    ("body", "expected_id"),
    [
        (b'{"id":NaN}', None),
        (b'{"id":1e999}', None),
        (b'{"id":"\\ud800"}', None),
        (b'{"id":"known","echo":"\\ud800"}', "known"),
        (b"[" * 200_000 + b"]" * 200_000, None),
    ],
)
def test_native_wire_answers_a_message_it_cannot_echo_and_keeps_serving(body, expected_id):
    class Service:
        def handle_message(self, message):
            return {"id": message["id"], "ok": True, "echo": message.get("echo")}
    output = io.BytesIO()
    frames = struct.pack("<I", len(body)) + body + _frame({"id": "next"})
    assert host._serve(io.BytesIO(frames), output, Service()) == 0
    output.seek(0)
    replies = []
    while header := output.read(4):
        replies.append(json.loads(output.read(struct.unpack("<I", header)[0])))
    assert replies[0]["ok"] is False and replies[0]["id"] == expected_id
    assert replies[1] == {"id": "next", "ok": True, "echo": None}

def test_native_host_rejects_foreign_extension_before_dispatch(capsys):
    assert host.run_native_host(["chrome-extension://foreign/"]) == 2
    assert capsys.readouterr().out == ""

def test_source_host_launcher_quotes_paths_and_forwards_origin(monkeypatch, tmp_path):
    source = tmp_path / "source with spaces"
    (source / "packaging").mkdir(parents=True)
    (source / "packaging/browser_native_host.py").write_text("# host")
    monkeypatch.setattr(install, "resource_root", lambda: source)
    monkeypatch.setattr(install, "is_frozen", lambda: False)
    monkeypatch.setattr(install.sys, "platform", "win32")
    monkeypatch.setattr(install.sys, "executable", str(tmp_path / "Python folder/python.exe"))
    launcher = install._host_launcher(tmp_path / "state")
    script = launcher.read_text(encoding="utf-8")
    assert launcher.suffix == ".bat"
    assert '"' + str(source / "packaging/browser_native_host.py") + '"' in script
    assert '%*' in script and '-B' in script


@pytest.mark.parametrize(
    ("platform", "native_name"),
    [("win32", "windows"), ("darwin", "macos"), ("linux", "linux")],
)
@pytest.mark.parametrize("frozen", [False, True], ids=["source", "frozen"])
def test_native_host_launcher_binds_source_and_frozen_profiles(
    monkeypatch, tmp_path, platform, native_name, frozen,
):
    import importlib

    native = importlib.import_module("core.infra.platforms.browser_host." + native_name)
    monkeypatch.setattr(install, "_native_platform", lambda: native)
    monkeypatch.setattr(install.sys, "platform", platform)
    monkeypatch.setattr(install, "is_frozen", lambda: frozen)
    executable = tmp_path / "Callimachus package" / "Callimachus.exe"
    monkeypatch.setattr(install.sys, "executable", str(executable))
    root = tmp_path / "profile with spaces" / "100% data"
    resources = tmp_path / "source with spaces"
    host_script = resources / "packaging" / "browser_native_host.py"
    helper = executable.with_name("CallimachusBrowserHost.exe")
    if frozen:
        helper.parent.mkdir(parents=True)
        helper.write_bytes(b"helper")
        monkeypatch.setattr(native, "frozen_host_path", lambda _executable: helper)
        expected_executable, expected_script = str(helper.resolve()), None
    else:
        host_script.parent.mkdir(parents=True)
        host_script.write_text("# host", encoding="utf-8")
        monkeypatch.setattr(install, "resource_root", lambda: resources)
        expected_executable = str(executable)
        expected_script = str(host_script.resolve())

    launcher = install._host_launcher(root)

    if frozen:
        assert launcher == helper.resolve()
        assert launcher.read_bytes() == b"helper"
    else:
        expected_contents = native.launcher_contents(
            expected_executable, expected_script, str(root.resolve()),
        )
        assert launcher.read_bytes() == expected_contents.encode("utf-8")
        escaped_root = str(root.resolve()).replace("%", "%%") if platform == "win32" else str(root.resolve())
        assert "--profile" in expected_contents and escaped_root in expected_contents
        assert ("%*" in expected_contents) if platform == "win32" else expected_contents.rstrip().endswith('"$@"')
        assert "-B" in expected_contents


@pytest.mark.parametrize(
    ("platform", "native_name"),
    [("win32", "windows"), ("darwin", "macos"), ("linux", "linux")],
)
@pytest.mark.parametrize("frozen", [False, True], ids=["source", "frozen"])
def test_native_host_registration_is_bound_to_profile_and_read_only(
    monkeypatch, tmp_path, platform, native_name, frozen,
):
    import importlib
    import os
    from pathlib import Path

    native = importlib.import_module("core.infra.platforms.browser_host." + native_name)
    resources = tmp_path / "resources"
    host_script = resources / "packaging" / "browser_native_host.py"
    host_script.parent.mkdir(parents=True)
    host_script.write_text("# host", encoding="utf-8")
    monkeypatch.setattr(install, "resource_root", lambda: resources)
    monkeypatch.setattr(install, "_native_platform", lambda: native)
    monkeypatch.setattr(install.sys, "platform", platform)
    monkeypatch.setattr(install, "is_frozen", lambda: frozen)
    executable = tmp_path / "Callimachus package" / "Callimachus.exe"
    monkeypatch.setattr(install.sys, "executable", str(executable))

    registered_root = tmp_path / "registered profile"
    registered_root.mkdir()
    other_root = tmp_path / "other profile"
    other_manifest = tmp_path / "chrome config" / "native-host.json"
    registered_manifest = {"path": None}
    def manifest_path(root):
        return (
            Path(root) / "browser_capture" / "native-host.json"
            if platform == "win32" else other_manifest
        )
    monkeypatch.setattr(install, "_manifest_path", manifest_path)
    monkeypatch.setattr(
        install, "_registered_path",
        lambda root: registered_manifest["path"] if platform == "win32" else manifest_path(root),
    )
    if platform == "win32":
        monkeypatch.setattr(native, "register_manifest", lambda *_args: None)
    if frozen:
        helper = native.frozen_host_path(executable)
        helper.parent.mkdir(parents=True)
        helper.write_bytes(b"helper")
    else:
        monkeypatch.setattr(install, "resource_root", lambda: resources)

    install._register_host(registered_root)
    manifest_path_value = manifest_path(registered_root)
    if platform == "win32":
        registered_manifest["path"] = manifest_path_value
    launcher = install._host_launcher_spec(registered_root)[0]
    manifest_file = manifest_path_value
    assert manifest_file.exists()
    if frozen:
        binding_file = install._profile_binding_path(manifest_file)
        binding = json.loads(binding_file.read_text(encoding="utf-8"))
        assert set(binding) == install._PROFILE_BINDING_FIELDS
        assert binding == {
            "helper_path": str(helper.resolve()),
            "profile_root": str(registered_root.resolve()),
        }
        if os.name != "nt":
            assert binding_file.stat().st_mode & 0o077 == 0
    else:
        binding_file = None
    before = {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in (launcher, manifest_file, *([binding_file] if binding_file else []))
    }

    assert install.native_host_registered(registered_root) is True
    assert install.native_host_registered(other_root) is False
    assert not other_root.exists()
    if frozen:
        other_helper = tmp_path / "different package" / "CallimachusBrowserHost"
        other_helper.parent.mkdir(parents=True)
        other_helper.write_bytes(b"helper")
        monkeypatch.setattr(native, "frozen_host_path", lambda _executable: other_helper)
    else:
        monkeypatch.setattr(install.sys, "executable", str(tmp_path / "other python"))
    assert install.native_host_registered(registered_root) is False
    assert before == {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in (launcher, manifest_file, *([binding_file] if binding_file else []))
    }


@pytest.mark.parametrize("frozen", [False, True], ids=["source", "frozen"])
def test_refresh_registration_can_repair_owned_prior_profile(monkeypatch, tmp_path, frozen):
    from types import SimpleNamespace
    from core.app.browser_capture import library_writer
    from core.infra.platforms.browser_host import windows

    resources = tmp_path / "resources"
    host_script = resources / "packaging" / "browser_native_host.py"
    host_script.parent.mkdir(parents=True)
    host_script.write_text("# host", encoding="utf-8")
    monkeypatch.setattr(install, "resource_root", lambda: resources)
    monkeypatch.setattr(install, "_native_platform", lambda: windows)
    monkeypatch.setattr(install.sys, "platform", "win32")
    monkeypatch.setattr(install, "is_frozen", lambda: frozen)
    executable = tmp_path / "Callimachus package" / "Callimachus.exe"
    monkeypatch.setattr(install.sys, "executable", str(executable))

    previous_root = tmp_path / "previous profile"
    current_root = tmp_path / "current profile"
    previous_root.mkdir()
    if frozen:
        helper = windows.frozen_host_path(executable)
        helper.parent.mkdir(parents=True)
        helper.write_bytes(b"helper")
    launcher = install._host_launcher(previous_root)
    manifest_path = previous_root / "browser_capture" / "native-host.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps({
        "name": install.NATIVE_HOST_NAME,
        "type": "stdio",
        "allowed_origins": list(install.allowed_extension_origins()),
        "path": str(launcher.resolve()),
    }), encoding="utf-8")
    if frozen:
        install._write_profile_binding(manifest_path, launcher, previous_root)
    launcher.unlink()
    monkeypatch.setattr(install.sys, "executable", str(tmp_path / "updated package" / "Callimachus.exe"))
    if not frozen:
        updated_resources = tmp_path / "updated resources"
        updated_resources.mkdir()
        monkeypatch.setattr(install, "resource_root", lambda: updated_resources)
    monkeypatch.setattr(install, "_registered_path", lambda _root: manifest_path)
    monkeypatch.setattr(library_writer, "provision", lambda _service: None)
    registrations = []
    monkeypatch.setattr(install, "_register_host", lambda root: registrations.append(root))

    service = SimpleNamespace(state_root=current_root)
    assert install.native_host_registered(current_root) is False
    install.refresh_library_registration(service)

    assert registrations == [current_root]


def test_auto_registration_refuses_foreign_manifest_without_store_or_provision(
    monkeypatch, tmp_path,
):
    from core.app.browser_capture import library_writer
    import core.app.browser_capture as browser_capture

    root = tmp_path / "selected profile"
    root.mkdir()
    manifest_path = tmp_path / "Chrome config" / "native-host.json"
    manifest_path.parent.mkdir()
    foreign_manifest = {
        "name": "org.example.foreign_host",
        "type": "stdio",
        "allowed_origins": ["chrome-extension://foreign/"],
        "path": str(tmp_path / "foreign-host"),
    }
    manifest_path.write_text(json.dumps(foreign_manifest), encoding="utf-8")
    before = manifest_path.read_bytes()
    monkeypatch.setattr(install.sys, "platform", "linux")
    monkeypatch.setattr(install, "_manifest_path", lambda _root: manifest_path)
    monkeypatch.setattr(install, "extension_installed", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        library_writer, "provision",
        lambda _service: pytest.fail("foreign registration must not reach provisioning"),
    )
    monkeypatch.setattr(
        install, "_chrome_binary",
        lambda: pytest.fail("repair-only flow must not inspect or open the Store"),
    )

    result = browser_capture.install_extension(state_root=root, _repair_only=True)

    assert result["registered"] is False
    assert result["extension_installed"] is None
    assert result["install_reason"] == "registration_foreign"
    assert result["opened"] is False
    assert manifest_path.read_bytes() == before


def test_frozen_profile_binding_retries_and_rotates_owned_registration(monkeypatch, tmp_path):
    from core.infra.platforms.browser_host import linux

    profile_a = tmp_path / "profile A"
    profile_b = tmp_path / "profile B"
    profile_a.mkdir()
    profile_b.mkdir()
    manifest_path = tmp_path / "Chrome config" / "native-host.json"
    executable_a = tmp_path / "package A" / "Callimachus"
    helper_a = linux.frozen_host_path(executable_a)
    helper_a.parent.mkdir(parents=True)
    helper_a.write_bytes(b"helper A")
    manifest_path.parent.mkdir(parents=True)
    monkeypatch.setattr(install, "_native_platform", lambda: linux)
    monkeypatch.setattr(install.sys, "platform", "linux")
    monkeypatch.setattr(install, "is_frozen", lambda: True)
    monkeypatch.setattr(install.sys, "executable", str(executable_a))
    monkeypatch.setattr(install, "_manifest_path", lambda _root: manifest_path)

    install._write_profile_binding(manifest_path, helper_a, profile_a)
    install._register_host(profile_a)
    binding_path = install._profile_binding_path(manifest_path)
    assert install.native_host_registered(profile_a) is True

    helper_a.unlink()
    executable_b = tmp_path / "package B" / "Callimachus"
    helper_b = linux.frozen_host_path(executable_b)
    helper_b.parent.mkdir(parents=True)
    helper_b.write_bytes(b"helper B")
    monkeypatch.setattr(install.sys, "executable", str(executable_b))
    install._register_host(profile_b)
    assert install.native_host_registered(profile_b) is True

    resources = tmp_path / "source resources"
    host_script = resources / "packaging" / "browser_native_host.py"
    host_script.parent.mkdir(parents=True)
    host_script.write_text("# source helper", encoding="utf-8")
    monkeypatch.setattr(install, "resource_root", lambda: resources)
    monkeypatch.setattr(install, "is_frozen", lambda: False)
    monkeypatch.setattr(install.sys, "executable", str(tmp_path / "python" / "python.exe"))
    install._register_host(profile_b)
    assert install.native_host_registered(profile_b) is True

    executable_c = tmp_path / "package C" / "Callimachus"
    helper_c = linux.frozen_host_path(executable_c)
    helper_c.parent.mkdir(parents=True)
    helper_c.write_bytes(b"helper C")
    monkeypatch.setattr(install, "is_frozen", lambda: True)
    monkeypatch.setattr(install.sys, "executable", str(executable_c))
    install._register_host(profile_a)

    binding = json.loads(binding_path.read_text(encoding="utf-8"))
    assert binding == {
        "helper_path": str(helper_c.resolve()),
        "profile_root": str(profile_a.resolve()),
    }
    assert install.native_host_registered(profile_a) is True
    assert install.native_host_registered(profile_b) is False


@pytest.mark.parametrize(
    ("frozen", "prior_data_dir"),
    [(False, None), (False, "ambient"), (True, None), (True, "ambient")],
    ids=["source-absent", "source-preserved", "frozen-absent", "frozen-restored"],
)
def test_native_host_profile_scopes_frozen_settings_and_restores_environment(
    monkeypatch, tmp_path, frozen, prior_data_dir,
):
    import os
    from types import SimpleNamespace
    import core.app.browser_capture.service as service_module
    import core.app.runtime_paths as runtime_paths

    selected_profile = tmp_path / "selected profile"
    ambient_profile = tmp_path / "ambient profile"
    resources = tmp_path / "resources"
    selected_profile.mkdir()
    ambient_profile.mkdir()
    resources.mkdir()
    (selected_profile / "settings.conf").write_text(
        "CITATION_VERIFIER_STATE_DIR=selected-state\n", encoding="utf-8",
    )
    (ambient_profile / "settings.conf").write_bytes(b"\xff malformed unselected settings")
    (resources / ".env").write_text(
        "CITATION_VERIFIER_STATE_DIR=source-state\n", encoding="utf-8",
    )
    (resources / "settings.defaults").write_text("", encoding="utf-8")
    (resources / ".env.example").write_text("", encoding="utf-8")
    monkeypatch.setattr(host, "is_frozen", lambda: frozen, raising=False)
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: frozen)
    monkeypatch.setattr(service_module, "resource_root", lambda: resources)
    monkeypatch.setattr(host.sys, "platform", "linux")
    if prior_data_dir is None:
        monkeypatch.delenv("CALLIMACHUS_DATA_DIR", raising=False)
        prior_value = None
    else:
        prior_value = str(ambient_profile)
        monkeypatch.setenv("CALLIMACHUS_DATA_DIR", prior_value)

    real_service = service_module.BrowserCaptureService
    observed_data_dirs = []

    class ObservedService(real_service):
        def __init__(self, state_root=None, **kwargs):
            observed_data_dirs.append(os.environ.get("CALLIMACHUS_DATA_DIR"))
            super().__init__(state_root, **kwargs)

    monkeypatch.setattr(service_module, "BrowserCaptureService", ObservedService)
    input_buffer = io.BytesIO(_frame({"id": "hello", "version": 1, "type": "hello"}))
    output_buffer = io.BytesIO()
    monkeypatch.setattr(host.sys, "stdin", SimpleNamespace(buffer=input_buffer))
    monkeypatch.setattr(host.sys, "stdout", SimpleNamespace(buffer=output_buffer))

    result = host.run_native_host([
        "--profile", str(selected_profile),
        install.allowed_extension_origins()[-1] if frozen else install.EXTENSION_ORIGIN,
    ])

    assert result == 0
    assert observed_data_dirs == [str(selected_profile) if frozen else prior_value]
    assert os.environ.get("CALLIMACHUS_DATA_DIR") == prior_value
    assert (selected_profile / "browser_capture").is_dir()
    output_buffer.seek(0)
    length = struct.unpack("<I", output_buffer.read(4))[0]
    assert json.loads(output_buffer.read(length))["ok"] is True
    assert list(ambient_profile.iterdir()) == [ambient_profile / "settings.conf"]


def test_native_host_rejects_foreign_origin_before_profile_environment_binding(
    monkeypatch, tmp_path,
):
    import os

    ambient_profile = tmp_path / "ambient profile"
    monkeypatch.setattr(host, "is_frozen", lambda: True, raising=False)
    monkeypatch.setattr(install, "is_frozen", lambda: True)
    monkeypatch.setattr(host.sys, "platform", "linux")
    monkeypatch.setenv("CALLIMACHUS_DATA_DIR", str(ambient_profile))

    assert host.run_native_host(["chrome-extension://foreign/"]) == 2
    assert os.environ["CALLIMACHUS_DATA_DIR"] == str(ambient_profile)


@pytest.mark.parametrize("binding_state", ["missing", "wrong-helper", "foreign-origin"])
def test_frozen_native_host_rejects_invalid_registration_before_store_creation(
    monkeypatch, tmp_path, binding_state,
):
    import importlib
    import os
    import core.app.runtime_paths as runtime_paths

    native = importlib.import_module("core.infra.platforms.browser_host.linux")
    selected_profile = tmp_path / "selected profile"
    selected_profile.mkdir()
    executable = tmp_path / "Callimachus package" / "Callimachus"
    monkeypatch.setattr(host, "is_frozen", lambda: True, raising=False)
    monkeypatch.setattr(install, "is_frozen", lambda: True)
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: True)
    monkeypatch.setattr(host.sys, "platform", "linux")
    monkeypatch.setattr(install, "_native_platform", lambda: native)
    monkeypatch.setattr(install.sys, "executable", str(executable))
    helper = native.frozen_host_path(executable)
    helper.parent.mkdir(parents=True)
    helper.write_bytes(b"helper")
    other_helper = tmp_path / "other package" / "CallimachusBrowserHost"
    other_helper.parent.mkdir(parents=True)
    other_helper.write_bytes(b"other helper")
    manifest_path = tmp_path / "Chrome config" / "native-host.json"
    monkeypatch.setattr(install, "_manifest_path", lambda _root: manifest_path)
    install._register_host(selected_profile)
    monkeypatch.setattr(install.sys, "executable", str(helper))
    binding_path = install._profile_binding_path(manifest_path)
    if binding_state == "missing":
        binding_path.unlink()
    elif binding_state == "wrong-helper":
        binding = json.loads(binding_path.read_text(encoding="utf-8"))
        binding["helper_path"] = str(other_helper.resolve())
        binding_path.write_text(json.dumps(binding), encoding="utf-8")
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["allowed_origins"] = ["chrome-extension://foreign/"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    ambient_profile = tmp_path / "ambient profile"
    monkeypatch.setenv("CALLIMACHUS_DATA_DIR", str(ambient_profile))
    input_buffer = io.BytesIO()
    output_buffer = io.BytesIO()
    monkeypatch.setattr(host.sys, "stdin", type("Stream", (), {"buffer": input_buffer})())
    monkeypatch.setattr(host.sys, "stdout", type("Stream", (), {"buffer": output_buffer})())

    assert host.run_native_host([install.allowed_extension_origins()[-1]]) == 2
    assert not (selected_profile / "browser_capture").exists()
    assert not (ambient_profile / "browser_capture").exists()
    assert os.environ["CALLIMACHUS_DATA_DIR"] == str(ambient_profile)


@pytest.mark.parametrize(
    ("platform", "native_name"),
    [("win32", "windows"), ("darwin", "macos"), ("linux", "linux")],
)
def test_frozen_native_host_uses_registered_profile_for_chrome_invocation(
    monkeypatch, tmp_path, platform, native_name,
):
    import importlib
    import os
    from types import SimpleNamespace
    import core.app.browser_capture.service as service_module
    import core.app.runtime_paths as runtime_paths
    native = importlib.import_module("core.infra.platforms.browser_host." + native_name)

    selected_profile = tmp_path / "selected profile"
    ambient_profile = tmp_path / "ambient profile"
    resources = tmp_path / "resources"
    selected_profile.mkdir()
    ambient_profile.mkdir()
    resources.mkdir()
    (selected_profile / "settings.conf").write_text(
        "CITATION_VERIFIER_STATE_DIR=selected-state\n", encoding="utf-8",
    )
    (ambient_profile / "settings.conf").write_bytes(b"\xff malformed unselected settings")
    (resources / "settings.defaults").write_text("", encoding="utf-8")
    executable = tmp_path / "Callimachus package" / "Callimachus"
    helper = native.frozen_host_path(executable)
    helper.parent.mkdir(parents=True)
    helper.write_bytes(b"helper")
    manifest_path = tmp_path / "Chrome config" / "native-host.json"

    monkeypatch.setattr(host, "is_frozen", lambda: True, raising=False)
    monkeypatch.setattr(install, "is_frozen", lambda: True)
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: True)
    monkeypatch.setattr(host.sys, "platform", platform)
    monkeypatch.setattr(install, "_native_platform", lambda: native)
    monkeypatch.setattr(install.sys, "executable", str(executable))
    monkeypatch.setattr(install, "_manifest_path", lambda _root: manifest_path)
    monkeypatch.setattr(install, "_registered_path", lambda _root: manifest_path)
    if platform == "win32":
        monkeypatch.setattr(native, "register_manifest", lambda *_args: None)
        monkeypatch.setattr(native, "set_binary_stdio", lambda *_args: None)
    monkeypatch.setattr(service_module, "resource_root", lambda: resources)
    install._register_host(selected_profile)

    real_service = service_module.BrowserCaptureService
    observed_data_dirs = []

    class ObservedService(real_service):
        def __init__(self, state_root=None, **kwargs):
            observed_data_dirs.append(os.environ.get("CALLIMACHUS_DATA_DIR"))
            super().__init__(state_root, **kwargs)

    monkeypatch.setattr(service_module, "BrowserCaptureService", ObservedService)
    monkeypatch.setenv("CALLIMACHUS_DATA_DIR", str(ambient_profile))
    monkeypatch.setattr(install.sys, "executable", str(helper))
    input_buffer = io.BytesIO(_frame({"id": "hello", "version": 1, "type": "hello"}))
    output_buffer = io.BytesIO()
    monkeypatch.setattr(host.sys, "stdin", SimpleNamespace(buffer=input_buffer))
    monkeypatch.setattr(host.sys, "stdout", SimpleNamespace(buffer=output_buffer))

    assert host.run_native_host([install.allowed_extension_origins()[-1]]) == 0
    assert observed_data_dirs == [str(selected_profile)]
    assert os.environ["CALLIMACHUS_DATA_DIR"] == str(ambient_profile)
    assert (selected_profile / "browser_capture").is_dir()
    assert not (ambient_profile / "browser_capture").exists()
    output_buffer.seek(0)
    length = struct.unpack("<I", output_buffer.read(4))[0]
    assert json.loads(output_buffer.read(length))["ok"] is True

def test_windows_install_and_uninstall_use_only_the_chrome_hkcu_manifest(
    monkeypatch, tmp_path,
):
    from types import SimpleNamespace
    import sys
    from core.infra.platforms.browser_host import windows

    hive = object()
    entries = {"Software\\Other\\NativeHost": {"": "preserve.json"}}
    operations = []

    class RegistryKey:
        def __init__(self, path):
            self.path = path
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False

    def open_key(actual_hive, path):
        assert actual_hive is hive
        if path not in entries:
            raise FileNotFoundError(path)
        operations.append(("read", path))
        return RegistryKey(path)

    def create_key(actual_hive, path):
        assert actual_hive is hive
        operations.append(("create", path))
        entries.setdefault(path, {})
        return RegistryKey(path)

    def query_value(key, name):
        return entries[key.path][name], 1

    def set_value(key, name, reserved, value_type, value):
        assert reserved == 0 and value_type == 1
        operations.append(("write", key.path, name, value))
        entries[key.path][name] = value

    def delete_key(actual_hive, path):
        assert actual_hive is hive
        operations.append(("delete", path))
        if path not in entries:
            raise FileNotFoundError(path)
        del entries[path]

    fake_winreg = SimpleNamespace(
        HKEY_CURRENT_USER=hive,
        REG_SZ=1,
        OpenKey=open_key,
        CreateKey=create_key,
        QueryValueEx=query_value,
        SetValueEx=set_value,
        DeleteKey=delete_key,
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    monkeypatch.setattr(install.sys, "platform", "win32")
    monkeypatch.setattr(install, "is_frozen", lambda: False)
    monkeypatch.setattr(install.sys, "executable", str(tmp_path / "Python folder/python.exe"))
    monkeypatch.setattr(install, "_chrome_binary", lambda: str(tmp_path / "chrome.exe"))
    monkeypatch.setattr(install, "_chrome_extension_installation", lambda **_kwargs: None)
    store_requests = []
    monkeypatch.setattr(
        windows,
        "request_store_extension_install",
        lambda extension_id: store_requests.append(extension_id)
        or {"requested": False, "reason": "cancelled"},
    )
    resources = tmp_path / "resources"
    host_script = resources / "packaging" / "browser_native_host.py"
    host_script.parent.mkdir(parents=True)
    host_script.write_text("# synthetic host", encoding="utf-8")
    monkeypatch.setattr(install, "resource_root", lambda: resources)
    monkeypatch.setattr(
        install,
        "open_browser_url",
        lambda url, browser="chrome": (
            {"opened": False, "reason": "chrome_not_found"}
            if url == install.STORE_EXTENSION_URL and browser == "chrome"
            else pytest.fail("unexpected browser destination")
        ),
    )

    root = tmp_path / "profile"
    installed = install.install_extension(state_root=root)
    registry_key = (
        "Software\\Google\\Chrome\\NativeMessagingHosts\\"
        "com.callimachus.browser_capture"
    )
    manifest = root / "browser_capture" / "native-host.json"
    assert installed["registered"] is True
    assert installed["opened"] is False
    assert installed["install_requested"] is False
    assert installed["install_reason"] == "cancelled"
    assert store_requests == [install.STORE_EXTENSION_ID]
    assert entries[registry_key] == {"": str(manifest)}
    assert operations[-3:] == [
        ("create", registry_key),
        ("write", registry_key, "", str(manifest)),
        ("read", registry_key),
    ]
    registration = json.loads(manifest.read_text(encoding="utf-8"))
    assert set(registration["allowed_origins"]) == {
        "chrome-extension://pkknkdccpjkdangknpaanoanpdaenakl/",
        "chrome-extension://ihplplepapoplfahhebbagdinndnpobk/",
    }

    registration["allowed_origins"] = ["chrome-extension://pkknkdccpjkdangknpaanoanpdaenakl/"]
    manifest.write_text(json.dumps(registration), encoding="utf-8")
    assert install.native_host_registered(root) is False
    assert install.install_extension(state_root=root)["registered"] is True

    assert install.unregister_native_host(state_root=root) == {"registered": False}
    assert registry_key not in entries
    assert entries["Software\\Other\\NativeHost"] == {"": "preserve.json"}
    assert not manifest.exists()
    assert operations[-2:] == [("read", registry_key), ("delete", registry_key)]

@pytest.mark.parametrize("origin", [
    "chrome-extension://pkknkdccpjkdangknpaanoanpdaenakl/",
    "chrome-extension://ihplplepapoplfahhebbagdinndnpobk/",
], ids=["unpacked", "web-store"])
def test_windows_native_host_sets_binary_stdio_before_service_framing(monkeypatch, origin):
    from types import ModuleType, SimpleNamespace
    import sys
    from core.infra.platforms.browser_host import windows

    events = []
    input_buffer = io.BytesIO(_frame({"id": "binary"}))

    class RecordingOutput(io.BytesIO):
        def write(self, value):
            events.append(("write", bytes(value)))
            return super().write(value)
        def flush(self):
            events.append(("flush",))
            return super().flush()

    output_buffer = RecordingOutput()

    class Stream:
        def __init__(self, buffer, descriptor):
            self.buffer = buffer
            self.descriptor = descriptor
        def fileno(self):
            return self.descriptor

    stdin = Stream(input_buffer, 11)
    stdout = Stream(output_buffer, 12)
    binary_flag = 0x4000
    monkeypatch.setattr(windows.os, "O_BINARY", binary_flag, raising=False)
    monkeypatch.setattr(host.sys, "stdin", stdin)
    monkeypatch.setattr(host.sys, "stdout", stdout)
    monkeypatch.setattr(host.sys, "platform", "win32")
    monkeypatch.setitem(
        sys.modules,
        "msvcrt",
        SimpleNamespace(setmode=lambda descriptor, mode: events.append(
            ("setmode", descriptor, mode)
        )),
    )

    service_module = ModuleType("core.app.browser_capture.service")
    class Service:
        def __init__(self, profile, *, native_origin):
            events.append(("service", profile, native_origin))
            self.store = None
        def handle_message(self, message):
            events.append(("message", message))
            return {"id": message["id"], "ok": True}
        def close_guided_extension_link(self):
            events.append(("close_link",))
    service_module.BrowserCaptureService = Service
    monkeypatch.setitem(sys.modules, service_module.__name__, service_module)
    from core.app.browser_capture import retention, transfer
    monkeypatch.setattr(transfer, "clear_abandoned_uploads", lambda _store: None)
    monkeypatch.setattr(retention, "start_background_cleanup", lambda _service: None)

    assert host.run_native_host([origin]) == 0
    assert events[:4] == [
        ("setmode", 11, binary_flag),
        ("setmode", 12, binary_flag),
        ("service", None, origin),
        ("message", {"id": "binary"}),
    ]
    assert all(event[0] == "setmode" for event in events[:2])
    assert events[4][0] == "write" and events[5][0] == "write"
    assert events[6] == ("flush",)
    assert events[7] == ("close_link",)
    output_buffer.seek(0)
    length = struct.unpack("<I", output_buffer.read(4))[0]
    assert json.loads(output_buffer.read(length)) == {"id": "binary", "ok": True}

def test_installer_rejects_symlinked_state_before_writing(monkeypatch, tmp_path):
    actual = tmp_path / "actual"
    actual.mkdir()
    link = tmp_path / "linked"
    try:
        link.symlink_to(actual, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(ValueError, match="symbolic"):
        install._root(link)
    assert not list(actual.iterdir())


def test_profile_binding_follows_a_data_folder_moved_behind_a_link(tmp_path):
    actual = tmp_path / "moved data"
    actual.mkdir()
    linked = tmp_path / "data"
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(actual), str(linked))
        else:
            linked.symlink_to(actual, target_is_directory=True)
    except OSError:
        pytest.skip("directory link creation is unavailable")
    helper = tmp_path / "helper"
    helper.write_bytes(b"helper")
    manifest = tmp_path / "native-host.json"
    # As registered while the folder was still an ordinary one.
    binding = install._profile_binding_path(manifest)
    install._atomic_write_file(binding, json.dumps(
        {"helper_path": str(helper.resolve()), "profile_root": str(tmp_path.resolve() / "data")},
    ).encode("utf-8"), 0o600)
    try:
        assert install._read_profile_binding(manifest) == (helper.resolve(), actual.resolve())
    finally:
        os.rmdir(linked) if os.name == "nt" else linked.unlink()


def test_native_service_capabilities_are_versioned_and_closed(monkeypatch, tmp_path):
    from core.app.browser_capture.service import BrowserCaptureService
    monkeypatch.setattr(install, "native_host_registered", lambda state_root=None: False)
    service = BrowserCaptureService(tmp_path, environ={})
    greeting = service.handle_message({"id": "hello", "version": 1, "type": "hello"})
    assert greeting["ok"] is True
    assert ".txt" in greeting["result"]["capabilities"]["supported_extensions"]
    assert greeting["result"]["capabilities"]["chunk_bytes"] < 1024 * 1024
    for message in (
        {"id": "bad-version", "version": 2, "type": "hello"},
        {"id": "unexpected", "version": 1, "type": "hello", "identity_attested": True},
    ):
        rejected = service.handle_message(message)
        assert rejected["ok"] is False


@pytest.mark.parametrize(
    ("request_result", "requested", "reason"),
    [
        ({"requested": True, "reason": "restart_required"}, True, "restart_required"),
        ({"requested": False, "reason": "cancelled"}, False, "cancelled"),
    ],
    ids=["requested", "cancelled"],
)
@pytest.mark.parametrize(("platform", "native_name", "launch_fails"), [
    ("win32", "windows", False), ("darwin", "macos", False), ("linux", "linux", False),
    ("win32", "windows", True),
])
def test_store_install_uses_listing_without_bundled_extension_assets(
    monkeypatch, tmp_path, request_result, requested, reason, platform, native_name, launch_fails,
):
    import importlib

    native = importlib.import_module("core.infra.platforms.browser_host." + native_name)
    monkeypatch.setattr(install.sys, "platform", platform)
    monkeypatch.setattr(install, "_manifest_path", lambda root: root / "native-host.json")
    monkeypatch.setattr(install.sys, "executable", str(tmp_path / "Callimachus.exe"))
    monkeypatch.setattr(install, "is_frozen", lambda: False)
    resources = tmp_path / "resources"
    launcher_script = resources / "packaging" / "browser_native_host.py"
    launcher_script.parent.mkdir(parents=True)
    launcher_script.write_text("# synthetic host", encoding="utf-8")
    monkeypatch.setattr(install, "resource_root", lambda: resources)
    assert not (resources / "extensions").exists()
    monkeypatch.setattr(install, "_chrome_binary", lambda: str(tmp_path / "chrome.exe"))
    monkeypatch.setattr(install, "_chrome_extension_installation", lambda **_kwargs: None)
    monkeypatch.setattr(install, "extension_installed", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(install, "native_host_registered", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(native, "register_manifest", lambda *_args: None, raising=False)
    requests = []
    monkeypatch.setattr(
        native,
        "request_store_extension_install",
        lambda extension_id: requests.append(extension_id) or request_result,
    )
    destinations = []
    def launch_chrome(url, browser="chrome"):
        destinations.append((url, browser))
        if launch_fails:
            raise OSError("Chrome could not start")
        return {"opened": True, "url": url}
    monkeypatch.setattr(install, "open_browser_url", launch_chrome)

    result = install.install_extension(state_root=tmp_path / "profile")

    assert result["install_requested"] is requested
    assert result["install_reason"] == reason
    assert result["registered"] is True
    assert result["opened"] is (not launch_fails)
    assert result["url"] == install.STORE_EXTENSION_URL
    assert requests == [install.STORE_EXTENSION_ID]
    assert destinations == [(install.STORE_EXTENSION_URL, "chrome")]


def _fake_store_registry(monkeypatch, *, entries=None, deny_create=False):
    from types import SimpleNamespace
    import sys

    hive = object()
    registry_entries = {} if entries is None else entries
    operations = []

    class RegistryKey:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def open_key(actual_hive, path, reserved, access):
        assert actual_hive is hive
        assert reserved == 0
        operations.append(("open", path, access))
        if path not in registry_entries:
            raise FileNotFoundError(path)
        return RegistryKey(path)

    def create_key(actual_hive, path, reserved, access):
        assert actual_hive is hive
        assert reserved == 0
        operations.append(("create", path, access))
        if deny_create:
            raise PermissionError(13, "access denied", path)
        registry_entries.setdefault(path, {})
        return RegistryKey(path)

    def query_value(key, name):
        try:
            return registry_entries[key.path][name]
        except KeyError as error:
            raise FileNotFoundError(name) from error

    def set_value(key, name, reserved, value_type, value):
        assert reserved == 0
        operations.append(("write", key.path, name, value_type, value))
        registry_entries[key.path][name] = (value, value_type)

    fake_winreg = SimpleNamespace(
        HKEY_LOCAL_MACHINE=hive,
        KEY_QUERY_VALUE=0x0001,
        KEY_SET_VALUE=0x0002,
        REG_SZ=1,
        OpenKey=open_key,
        CreateKeyEx=create_key,
        QueryValueEx=query_value,
        SetValueEx=set_value,
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    return registry_entries, operations


class _FakeWinApiFunction:
    def __init__(self, function):
        self.function = function

    def __call__(self, *args):
        return self.function(*args)


def _fake_elevation_api(
    monkeypatch,
    *,
    shell_result=True,
    last_error=0,
    exit_code=0,
    on_launch=None,
):
    import ctypes
    from types import SimpleNamespace

    calls = []

    def get_system_directory(buffer, size):
        assert size >= 260
        buffer.value = r"C:\Windows\System32"
        return len(buffer.value)

    def shell_execute(info_pointer):
        info = info_pointer._obj
        assert info.cbSize == ctypes.sizeof(info)
        calls.append((
            "shell_execute",
            info.lpVerb,
            info.lpFile,
            info.lpParameters,
            info.fMask,
            info.nShow,
        ))
        if not shell_result:
            return False
        info.hProcess = 1234
        if on_launch is not None:
            on_launch()
        return True

    def wait_for_single_object(handle, timeout):
        calls.append(("wait", handle, timeout))
        return 0

    def get_exit_code(_handle, output):
        output._obj.value = exit_code
        return True

    def close_handle(handle):
        calls.append(("close", handle))
        return True

    shell32 = SimpleNamespace(ShellExecuteExW=_FakeWinApiFunction(shell_execute))
    kernel32 = SimpleNamespace(
        GetSystemDirectoryW=_FakeWinApiFunction(get_system_directory),
        WaitForSingleObject=_FakeWinApiFunction(wait_for_single_object),
        GetExitCodeProcess=_FakeWinApiFunction(get_exit_code),
        CloseHandle=_FakeWinApiFunction(close_handle),
    )
    monkeypatch.setattr(
        ctypes,
        "WinDLL",
        lambda name, use_last_error=True: {
            "shell32": shell32,
            "kernel32": kernel32,
        }[name],
        raising=False,
    )
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error, raising=False)
    return calls


def test_windows_store_install_writes_fixed_entry_in_32_bit_machine_view(monkeypatch):
    from core.infra.platforms.browser_host import windows

    entries, operations = _fake_store_registry(monkeypatch)
    monkeypatch.setattr(windows.sys, "platform", "win32")
    monkeypatch.setattr(
        windows,
        "_elevated_registry_add",
        lambda: pytest.fail("direct registry access should not prompt for elevation"),
    )

    result = windows.request_store_extension_install(install.STORE_EXTENSION_ID)

    registry_key = (
        "Software\\Google\\Chrome\\Extensions\\"
        "ihplplepapoplfahhebbagdinndnpobk"
    )
    assert result == {"requested": True, "reason": "restart_required"}
    assert entries[registry_key] == {
        "update_url": ("https://clients2.google.com/service/update2/crx", 1),
    }
    assert operations == [
        ("open", registry_key, 0x0201),
        ("create", registry_key, 0x0202),
        (
            "write",
            registry_key,
            "update_url",
            1,
            "https://clients2.google.com/service/update2/crx",
        ),
    ]


def test_windows_store_install_is_idempotent_for_matching_registration(monkeypatch):
    from core.infra.platforms.browser_host import windows

    registry_key = (
        "Software\\Google\\Chrome\\Extensions\\"
        "ihplplepapoplfahhebbagdinndnpobk"
    )
    entries, operations = _fake_store_registry(
        monkeypatch,
        entries={registry_key: {
            "update_url": ("https://clients2.google.com/service/update2/crx", 1),
        }},
    )
    monkeypatch.setattr(windows.sys, "platform", "win32")
    monkeypatch.setattr(
        windows,
        "_elevated_registry_add",
        lambda: pytest.fail("matching registration must not invoke UAC"),
    )

    result = windows.request_store_extension_install(install.STORE_EXTENSION_ID)

    assert result == {"requested": True, "reason": "restart_required"}
    assert operations == [("open", registry_key, 0x0201)]
    assert entries[registry_key]["update_url"][0] == (
        "https://clients2.google.com/service/update2/crx"
    )


def test_windows_store_install_rejects_any_other_extension_id(monkeypatch):
    from core.infra.platforms.browser_host import windows

    monkeypatch.setattr(windows.sys, "platform", "win32")
    monkeypatch.setattr(
        windows,
        "_store_extension_is_registered",
        lambda _winreg: pytest.fail("invalid IDs must not inspect the registry"),
    )
    monkeypatch.setattr(
        windows,
        "_elevated_registry_add",
        lambda: pytest.fail("invalid IDs must not reach the elevated helper"),
    )

    result = windows.request_store_extension_install(
        install.STORE_EXTENSION_ID + "; reg add HKLM\\Software\\Other"
    )

    assert result == {"requested": False, "reason": "invalid_extension_id"}


def test_windows_store_install_distinguishes_uac_cancellation(monkeypatch):
    from core.infra.platforms.browser_host import windows

    _fake_store_registry(monkeypatch, deny_create=True)
    monkeypatch.setattr(windows.sys, "platform", "win32")
    calls = _fake_elevation_api(monkeypatch, shell_result=False, last_error=1223)

    result = windows.request_store_extension_install(install.STORE_EXTENSION_ID)

    assert result == {"requested": False, "reason": "cancelled"}
    assert calls == [(
        "shell_execute",
        "runas",
        r"C:\Windows\System32\reg.exe",
        "add HKLM\\Software\\Google\\Chrome\\Extensions\\"
        "ihplplepapoplfahhebbagdinndnpobk"
        " /v update_url /t REG_SZ /d "
        "https://clients2.google.com/service/update2/crx /f /reg:32",
        0x540,
        0,
    )]


def test_windows_store_install_elevation_waits_verifies_and_closes_handle(monkeypatch):
    from core.infra.platforms.browser_host import windows

    registry_key = (
        "Software\\Google\\Chrome\\Extensions\\"
        "ihplplepapoplfahhebbagdinndnpobk"
    )
    entries, _operations = _fake_store_registry(monkeypatch, deny_create=True)
    monkeypatch.setattr(windows.sys, "platform", "win32")
    calls = _fake_elevation_api(
        monkeypatch,
        on_launch=lambda: entries.setdefault(registry_key, {}).update({
            "update_url": ("https://clients2.google.com/service/update2/crx", 1),
        }),
    )

    result = windows.request_store_extension_install(install.STORE_EXTENSION_ID)

    assert result == {"requested": True, "reason": "restart_required"}
    assert calls[0] == (
        "shell_execute",
        "runas",
        r"C:\Windows\System32\reg.exe",
        "add HKLM\\Software\\Google\\Chrome\\Extensions\\"
        "ihplplepapoplfahhebbagdinndnpobk"
        " /v update_url /t REG_SZ /d "
        "https://clients2.google.com/service/update2/crx /f /reg:32",
        0x540,
        0,
    )
    assert calls[1] == ("wait", 1234, 30_000)
    assert calls[2] == ("close", 1234)


def test_windows_store_install_reports_elevated_write_failure_and_closes_handle(
    monkeypatch,
):
    from core.infra.platforms.browser_host import windows

    _fake_store_registry(monkeypatch, deny_create=True)
    monkeypatch.setattr(windows.sys, "platform", "win32")
    calls = _fake_elevation_api(monkeypatch, exit_code=1)

    result = windows.request_store_extension_install(install.STORE_EXTENSION_ID)

    assert result == {"requested": False, "reason": "failed"}
    assert calls[-1] == ("close", 1234)


_PACKAGE_FAMILY = "Callimachus.Store_v6q936cew8pxt"


def test_packaged_host_alias_requires_a_readable_family_name(monkeypatch, tmp_path):
    from core.infra.platforms.browser_host import windows
    from core.infra.platforms.support import windows as support

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(support, "has_package_identity", lambda: False)
    monkeypatch.setattr(support, "package_family_name", lambda: _PACKAGE_FAMILY)
    assert windows.packaged_host_alias() is None

    monkeypatch.setattr(support, "has_package_identity", lambda: True)
    assert windows.packaged_host_alias() == (
        tmp_path / "local" / "Microsoft" / "WindowsApps" / _PACKAGE_FAMILY
        / "CallimachusBrowserHost.exe"
    )
    monkeypatch.setattr(support, "package_family_name", lambda: None)
    with pytest.raises(RuntimeError):
        windows.packaged_host_alias()


def test_packaged_registration_writes_real_hkcu_outside_the_package(monkeypatch, tmp_path):
    winreg = pytest.importorskip("winreg")
    from pathlib import Path
    from core.infra.platforms.browser_host import windows, windows_breakaway
    from core.infra.platforms.paths import windows as paths_windows

    def no_virtual_registry(*_args, **_kwargs):
        raise AssertionError("the package-private registry view must not be used")

    for name in ("CreateKey", "OpenKey", "DeleteKey"):
        monkeypatch.setattr(winreg, name, no_virtual_registry)
    monkeypatch.setattr(windows, "_has_package_identity", lambda: True)
    package_root = tmp_path / "Packages" / _PACKAGE_FAMILY
    monkeypatch.setattr(paths_windows, "package_data_root", lambda: package_root)
    manifest = Path(r"C:\Users\Zoë\AppData\Local\Packages") / _PACKAGE_FAMILY / "native-host.json"
    calls = []

    def fake_run_reg(arguments):
        calls.append(list(arguments))
        if arguments[0] == "export":
            escaped = str(manifest).replace("\\", "\\\\")
            Path(arguments[2]).write_text(
                "Windows Registry Editor Version 5.00\r\n\r\n"
                "[HKEY_CURRENT_USER\\" + install._REGISTRY + "]\r\n"
                '@="' + escaped + '"\r\n',
                encoding="utf-16",
            )
        return 0

    monkeypatch.setattr(windows_breakaway, "run_reg", fake_run_reg)
    windows.register_manifest(install._REGISTRY, "", manifest)
    assert windows.read_registered_manifest(install._REGISTRY, "") == manifest
    windows.unregister_manifest(install._REGISTRY)

    key = "HKCU\\" + install._REGISTRY
    assert calls[0] == ["add", key, "/ve", "/t", "REG_SZ", "/d", str(manifest), "/f"]
    assert calls[1][:2] == ["export", key] and calls[1][3] == "/y"
    assert Path(calls[1][2]).parent == package_root / "TempState"
    assert not list((package_root / "TempState").iterdir())
    assert calls[2] == ["delete", key, "/f"]

    monkeypatch.setattr(windows_breakaway, "run_reg", lambda _arguments: 1)
    with pytest.raises(OSError):
        windows.register_manifest(install._REGISTRY, "", manifest)
    with pytest.raises(FileNotFoundError):
        windows.read_registered_manifest(install._REGISTRY, "")
    with pytest.raises(OSError):
        windows.unregister_manifest(install._REGISTRY)


def test_breakaway_command_is_two_hop_and_rejects_unsafe_arguments():
    from core.infra.platforms.browser_host import windows_breakaway

    application, command = windows_breakaway._command_line(
        r"C:\Windows\system32", ["add", r"HKCU\Software\Key", "/d", r"C:\Users\A & B\x.json"],
    )
    assert application == r"C:\Windows\system32\cmd.exe"
    assert command == (
        r'"C:\Windows\system32\cmd.exe" /d /v:off /s /c ""C:\Windows\system32\reg.exe" '
        r'"add" "HKCU\Software\Key" "/d" "C:\Users\A & B\x.json""'
    )
    for unsafe in ('C:\\100%\\x.json', 'C:\\"x".json', "C:\\x\\", "", "a\nb"):
        with pytest.raises(OSError):
            windows_breakaway._command_line(r"C:\Windows\system32", ["add", unsafe])


def test_breakaway_export_parser_rejects_non_string_values():
    from core.infra.platforms.browser_host import windows_breakaway

    header = "[HKEY_CURRENT_USER\\Software\\Key]\r\n"
    assert windows_breakaway._default_string_value(
        header + '@="C:\\\\a \\"b\\".json"\r\n', "Software\\Key",
    ) == 'C:\\a "b".json'
    with pytest.raises(OSError):
        windows_breakaway._default_string_value(header + "@=hex(2):43,00\r\n", "Software\\Key")
    with pytest.raises(FileNotFoundError):
        windows_breakaway._default_string_value(
            "[HKEY_CURRENT_USER\\Software\\Other]\r\n@=\"x\"\r\n", "Software\\Key",
        )


def test_packaged_frozen_registration_uses_alias_and_host_accepts_it(monkeypatch, tmp_path):
    from core.infra.platforms.browser_host import windows

    monkeypatch.setattr(install, "_native_platform", lambda: windows)
    monkeypatch.setattr(install.sys, "platform", "win32")
    monkeypatch.setattr(install, "is_frozen", lambda: True)
    install_dir = tmp_path / "WindowsApps" / "Callimachus"
    monkeypatch.setattr(install.sys, "executable", str(install_dir / "Callimachus.exe"))
    installed_host = windows.frozen_host_path(install_dir / "Callimachus.exe")
    installed_host.parent.mkdir(parents=True)
    installed_host.write_bytes(b"helper")
    alias = tmp_path / "Microsoft" / "WindowsApps" / _PACKAGE_FAMILY / "CallimachusBrowserHost.exe"
    alias.parent.mkdir(parents=True)
    alias.write_bytes(b"alias")
    monkeypatch.setattr(windows, "packaged_host_alias", lambda: alias)
    real_hive = {}
    monkeypatch.setattr(
        windows, "register_manifest",
        lambda key, _name, path: real_hive.__setitem__(key, path),
    )

    def read_real_hive(key, _name):
        if key not in real_hive:
            raise FileNotFoundError(key)
        return real_hive[key]

    monkeypatch.setattr(windows, "read_registered_manifest", read_real_hive)
    root = tmp_path / "Packages" / _PACKAGE_FAMILY / "LocalCache" / "Local" / "Callimachus"
    root.mkdir(parents=True)
    assert install.native_host_registered(root) is False

    install._register_host(root)

    manifest_path = root / "browser_capture" / "native-host.json"
    assert real_hive == {install._REGISTRY: manifest_path}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["path"] == str(alias.resolve())
    assert install.native_host_registered(root) is True
    # Chrome starts the alias; the running image is the installed executable.
    monkeypatch.setattr(install.sys, "executable", str(installed_host))
    assert install._registered_native_host_profile() == root.resolve()

    monkeypatch.setattr(windows, "packaged_host_alias", lambda: None)
    assert install._registered_native_host_profile() is None

    def unreadable_family():
        raise RuntimeError("no family name")

    monkeypatch.setattr(windows, "packaged_host_alias", unreadable_family)
    assert install._registered_native_host_profile() is None
    assert install.native_host_registered(root) is False


def test_packaged_registration_records_the_physical_manifest_path(monkeypatch, tmp_path):
    from core.infra.platforms.browser_host import windows, windows_breakaway
    from core.infra.platforms.support import windows as support

    local = tmp_path / "local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(support, "has_package_identity", lambda: True)
    monkeypatch.setattr(support, "package_family_name", lambda: _PACKAGE_FAMILY)
    monkeypatch.setattr(windows, "_has_package_identity", lambda: True)
    root = local / "Callimachus"
    virtual = root / "browser_capture" / "native-host.json"
    physical = (
        local / "Packages" / _PACKAGE_FAMILY / "LocalCache" / "Local"
        / "Callimachus" / "browser_capture" / "native-host.json"
    )
    # Before MSIX has stored the manifest, nothing is translated by guess.
    assert windows.manifest_path(root) == virtual
    physical.parent.mkdir(parents=True)
    physical.write_text("{}", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        windows_breakaway, "run_reg", lambda arguments: calls.append(list(arguments)) or 0,
    )

    windows.register_manifest(install._REGISTRY, "", virtual)

    assert calls == [[
        "add", "HKCU\\" + install._REGISTRY, "/ve", "/t", "REG_SZ", "/d", str(physical), "/f",
    ]]
    # The compared path matches the physical value read back from the hive.
    assert windows.manifest_path(root) == physical
