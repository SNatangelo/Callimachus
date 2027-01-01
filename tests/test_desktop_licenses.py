# tests/test_desktop_licenses.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Release notices must be copied from the actual installed distributions."""
from __future__ import annotations

import importlib.metadata as metadata
import importlib.util
import hashlib
import io
import json
import tarfile
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("collect_notices", ROOT / "packaging" / "collect_notices.py")
assert SPEC is not None and SPEC.loader is not None
NOTICES = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(NOTICES)


def test_optional_and_build_only_requirements_are_not_in_release_inventory(monkeypatch):
    packages = {
        "runtime": SimpleNamespace(requires=["needed>=1", "pytest>=8; extra == 'test'"]),
        "needed": SimpleNamespace(requires=[]),
        "pyinstaller": SimpleNamespace(requires=["setuptools>=42"]),
    }
    monkeypatch.setattr(NOTICES, "DIRECT", ("runtime", "pyinstaller"))
    monkeypatch.setattr(NOTICES.metadata, "distribution", lambda name: packages[name.lower()])
    assert set(NOTICES._distributions()) == set(packages) - {"pytest"}


@pytest.mark.parametrize("distribution,expected", [
    ("pypdfium2", "build_licenses/pdfium.txt"),
    ("onnxruntime", "thirdpartynotices.txt"),
    ("lingua-language-detector", "licenses/license"),
])
def test_critical_wheels_have_real_notice_files(distribution, expected):
    installed = metadata.distribution(distribution)
    files = [relative.as_posix().lower() for relative, _ in NOTICES._notice_files(installed)]
    assert any(expected in file for file in files)


def test_collect_copies_notices_and_records_versions(monkeypatch, tmp_path):
    packages = {}
    notice_files = {}
    for name, version, relative_names in (
        ("pypdfium2", "5.0.0.93", ("build_licenses/pdfium.txt", "licenses/LICENSE.txt")),
        ("onnxruntime", "1.32.0", ("ThirdPartyNotices.txt", "LICENSE.txt")),
    ):
        distribution = SimpleNamespace(
            version=version, metadata={"Name": name, "License": "MIT"}, files=[],
        )
        packages[name] = distribution
        notice_files[name] = []
        for relative_name in relative_names:
            source = tmp_path / "wheel-files" / name / relative_name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text("notice text", encoding="utf-8")
            notice_files[name].append((Path(relative_name), source))
    for name, version in (
        ("PySide6", "6.12.1"), ("PySide6_Essentials", "6.12.1"),
        ("PySide6_Addons", "6.12.1"), ("shiboken6", "6.12.1"),
        ("PySide6_Pdf", "6.12.1.140"), ("PySide6_WebEngine", "6.12.1.140"),
    ):
        normalized = NOTICES._normalize(name)
        packages[normalized] = SimpleNamespace(
            version=version,
            metadata={"Name": name, "License": "LGPL-3.0-only"},
            files=[],
        )
        notice_files[name] = []
    monkeypatch.setattr(NOTICES, "_distributions", lambda: packages)
    monkeypatch.setattr(
        NOTICES, "_notice_files",
        lambda distribution: notice_files[distribution.metadata["Name"]],
    )
    license_body = b"license text\n" * 200
    monkeypatch.setattr(NOTICES, "QT_TERMS", {"LGPL-3.0-only.txt": hashlib.sha256(license_body).hexdigest()})
    monkeypatch.setattr(NOTICES.urllib.request, "urlopen", lambda *_args, **_kwargs: io.BytesIO(license_body))
    destination = NOTICES.collect(tmp_path / "notices")
    inventory = json.loads((destination / "index.json").read_text(encoding="utf-8"))
    assert {NOTICES._normalize(str(item["name"])) for item in inventory} == set(packages)
    assert (destination / "Qt-PySide6" / "LGPL-3.0-only.txt").is_file()
    for name, version in (
        ("PySide6_Pdf", "6.12.1.140"), ("PySide6_WebEngine", "6.12.1.140"),
    ):
        assert (destination / f"{NOTICES._normalize(name)}-{version}" / "LGPL-3.0-only.txt").is_file()
    assert list(destination.rglob("*pdfium.txt"))
    assert list(destination.rglob("ThirdPartyNotices.txt"))


def test_missing_pdfium_notices_fails_closed(monkeypatch, tmp_path):
    packages = {
        name: SimpleNamespace(
            version="1.0", metadata={"Name": name, "License": "MIT"}, files=[],
        )
        for name in ("onnxruntime",)
    }
    monkeypatch.setattr(NOTICES, "_distributions", lambda: packages)
    with pytest.raises(RuntimeError, match="pdfium"):
        NOTICES.collect(tmp_path / "notices")


def test_authors_file_alone_does_not_satisfy_license_requirement(monkeypatch, tmp_path):
    fake = SimpleNamespace(version="1.0", metadata={"Name": "fake"}, files=[])
    packages = {}
    notice_inventory = {}
    for name in ("pypdfium2", "onnxruntime"):
        packages[name] = SimpleNamespace(
            version="1.0", metadata={"Name": name, "License": "MIT"}, files=[],
        )
        notice_inventory[name] = []
        relative_names = (
            ("build_licenses/pdfium.txt", "LICENSE.txt") if name == "pypdfium2"
            else ("ThirdPartyNotices.txt", "LICENSE.txt")
        )
        for relative_name in relative_names:
            source = tmp_path / "wheel-files" / name / relative_name
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text("notice text", encoding="utf-8")
            notice_inventory[name].append((Path(relative_name), source))
    packages["fake"] = fake
    notice_inventory["fake"] = []
    authors = tmp_path / "AUTHORS"
    authors.write_text("Contributors\n", encoding="utf-8")

    def notice_files(distribution):
        if distribution is fake:
            return [(Path("fake-1.0.dist-info/AUTHORS"), authors)]
        return notice_inventory[distribution.metadata["Name"]]

    monkeypatch.setattr(NOTICES, "_distributions", lambda: packages)
    monkeypatch.setattr(NOTICES, "_notice_files", notice_files)
    monkeypatch.setattr(NOTICES, "QT_TERMS", {})
    with pytest.raises(RuntimeError, match="no license text"):
        NOTICES.collect(tmp_path / "notices")


def test_native_notices_include_python_and_bundled_system_library(monkeypatch, tmp_path):
    source = tmp_path / "libexample.so"
    source.write_bytes(b"binary")
    copyright_file = tmp_path / "copyright"
    copyright_file.write_text("Example license\n", encoding="utf-8")
    analysis = tmp_path / "Analysis-00.toc"
    analysis.write_text(repr([[("libexample.so", str(source), "BINARY")]]), encoding="utf-8")
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))
    monkeypatch.setattr(NOTICES, "_debian_copyright", lambda _source: ("example", "1.0", copyright_file))
    monkeypatch.setattr(NOTICES, "_debian_source_package", lambda _name: ("example-source", "1.0"))
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: [("libexample.so", source)])
    monkeypatch.setattr(NOTICES.sys, "platform", "linux")
    monkeypatch.setattr(NOTICES, "_is_debian_system_library", lambda _source: True)

    NOTICES.add_native_notices(notices, analysis)

    inventory = json.loads((notices / "index.json").read_text(encoding="utf-8"))
    assert any(item["name"] == "CPython" and item["files"] == ["LICENSE.txt"] for item in inventory)
    assert any(item["name"] == "example" and item["binaries"] == ["libexample.so"] for item in inventory)
    assert any(item.get("source_package") == "example-source" for item in inventory)
    assert (notices / "system-packages" / "example-1.0" / "copyright").read_text() == "Example license\n"


def test_wheel_binary_requires_a_matching_indexed_distribution(monkeypatch, tmp_path):
    site = tmp_path / "site-packages"
    site.mkdir()
    source = site / "native.so"
    source.write_bytes(b"binary")
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: [("native.so", source)])
    with pytest.raises(RuntimeError, match="bundled wheel binary has no indexed notice"):
        NOTICES.add_native_notices(notices, tmp_path / "Analysis-00.toc")


def test_wheel_binary_owner_uses_installed_file_inventory(monkeypatch, tmp_path):
    site = tmp_path / "site-packages"
    source = site / "example" / "native.so"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"binary")
    distribution = SimpleNamespace(
        files=[Path("example/native.so")], locate_file=lambda relative: site / relative,
    )
    monkeypatch.setattr(NOTICES.metadata, "distribution", lambda _name: distribution)
    assert NOTICES._wheel_binary_owners([{"name": "example", "version": "1"}], {source.resolve()}) == {
        source.resolve(): "example",
    }


def test_extensionless_fake_runtime_node_is_attributed_to_wheel(monkeypatch, tmp_path):
    site = tmp_path / "site-packages"
    source = site / "fake_runtime" / "driver" / "node"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"binary")
    distribution = SimpleNamespace(
        files=[Path("fake_runtime/driver/node")], locate_file=lambda relative: site / relative,
    )
    monkeypatch.setattr(NOTICES.metadata, "distribution", lambda _name: distribution)
    assert NOTICES._wheel_binary_owners([{"name": "fake_runtime", "version": "1"}], {source.resolve()}) == {
        source.resolve(): "fake_runtime",
    }


def test_non_python_library_in_python_prefix_is_not_attributed_to_cpython(monkeypatch, tmp_path):
    python_root = tmp_path / "python"
    python_root.mkdir()
    source = python_root / "libssl.so"
    source.write_bytes(b"binary")
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES.sys, "base_prefix", str(python_root))
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: [("libssl.so", source)])
    with pytest.raises(RuntimeError, match="unidentified bundled native binary"):
        NOTICES.add_native_notices(notices, tmp_path / "Analysis-00.toc")


def test_versioned_macos_python_framework_binary_is_cpython(monkeypatch, tmp_path):
    python_root = tmp_path / "Python.framework" / "Versions" / "3.13"
    source = python_root / "Python"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"interpreter")
    monkeypatch.setattr(NOTICES.sys, "platform", "darwin")
    assert NOTICES._is_cpython_binary(source, python_root)
    other = python_root / "Other"
    other.write_bytes(b"different library")
    assert not NOTICES._is_cpython_binary(other, python_root)


def test_macos_installer_ncurses_gets_its_own_notice(monkeypatch, tmp_path):
    python_root = tmp_path / "Python.framework" / "Versions" / "3.13"
    source = python_root / "lib" / "libncurses.6.dylib"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"native")
    monkeypatch.setattr(NOTICES.sys, "platform", "darwin")
    assert NOTICES._is_mac_installer_ncurses(source, python_root)
    assert not NOTICES._is_mac_installer_ncurses(source.with_name("other.dylib"), python_root)

    installer_license = tmp_path / "License.rtf"
    installer_license.write_bytes(b"Python installer includes NCurses 6.5")
    body = io.BytesIO()
    license_text = b"Copyright (c) NCurses authors. Permission to use.\n"
    with tarfile.open(fileobj=body, mode="w:gz") as archive:
        info = tarfile.TarInfo("ncurses-6.5/COPYING")
        info.size = len(license_text)
        archive.addfile(info, io.BytesIO(license_text))
    monkeypatch.setattr(NOTICES, "_download_checked", lambda _url, _sha: body.getvalue())
    result = NOTICES._add_mac_ncurses_notice(tmp_path, ["libncurses.6.dylib"], installer_license)
    assert result["binaries"] == ["libncurses.6.dylib"]
    assert (tmp_path / result["directory"] / "NCurses-COPYING.txt").read_bytes() == license_text


def test_macos_installer_openssl_gets_its_own_notice(monkeypatch, tmp_path):
    python_root = tmp_path / "Python.framework" / "Versions" / "3.13"
    source = python_root / "lib" / "libcrypto.3.dylib"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"native")
    monkeypatch.setattr(NOTICES.sys, "platform", "darwin")
    assert NOTICES._is_mac_installer_openssl(source, python_root)

    installer_license = tmp_path / "License.rtf"
    installer_license.write_bytes(b"Python installer includes OpenSSL 3.0.21")
    body = io.BytesIO()
    license_text = b"Apache License Version 2.0\n"
    with tarfile.open(fileobj=body, mode="w:gz") as archive:
        info = tarfile.TarInfo("openssl-3.0.21/LICENSE.txt")
        info.size = len(license_text)
        archive.addfile(info, io.BytesIO(license_text))
    monkeypatch.setattr(NOTICES, "_download_checked", lambda _url, _sha: body.getvalue())
    result = NOTICES._add_mac_openssl_notice(tmp_path, ["libcrypto.3.dylib"], installer_license)
    assert result["binaries"] == ["libcrypto.3.dylib"]
    assert (tmp_path / result["directory"] / "OpenSSL-LICENSE.txt").read_bytes() == license_text


def test_windows_named_folder_does_not_exempt_a_bundled_dll(monkeypatch, tmp_path):
    source = tmp_path / "windows" / "custom.dll"
    source.parent.mkdir()
    source.write_bytes(b"binary")
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES.sys, "platform", "win32")
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: [("custom.dll", source)])
    with pytest.raises(RuntimeError, match="unidentified bundled native binary"):
        NOTICES.add_native_notices(notices, tmp_path / "Analysis-00.toc")


def test_native_windows_python_build_binaries_are_scoped(monkeypatch, tmp_path):
    python_root = tmp_path / "Python313"
    native_build = python_root / "PCbuild" / "amd64"
    native_build.mkdir(parents=True)
    monkeypatch.setattr(NOTICES.sys, "platform", "win32")

    assert NOTICES._is_cpython_binary(native_build / "_ssl.pyd", python_root)
    assert NOTICES._windows_python_component(native_build / "libcrypto-3.dll", python_root) == "OpenSSL"
    assert not NOTICES._is_cpython_binary(
        python_root / "PCbuild" / "amd64-copy" / "_ssl.pyd", python_root,
    )
    assert NOTICES._windows_python_component(
        python_root / "PCbuild" / "amd64-copy" / "libcrypto-3.dll", python_root,
    ) is None
    assert not NOTICES._is_cpython_binary(
        tmp_path / "outside" / "PCbuild" / "amd64" / "_ssl.pyd", python_root,
    )
    assert NOTICES._windows_python_component(
        tmp_path / "outside" / "PCbuild" / "amd64" / "libcrypto-3.dll", python_root,
    ) is None
    assert NOTICES._windows_python_component(native_build / "custom.dll", python_root) is None

    monkeypatch.setattr(NOTICES.sys, "platform", "linux")
    assert not NOTICES._is_cpython_binary(native_build / "_ssl.pyd", python_root)
    assert NOTICES._windows_python_component(native_build / "libcrypto-3.dll", python_root) is None


def test_unknown_native_windows_python_build_dll_is_rejected(monkeypatch, tmp_path):
    python_root = tmp_path / "Python313"
    source = python_root / "PCbuild" / "amd64" / "custom.dll"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"unknown native binary")
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES.sys, "platform", "win32")
    monkeypatch.setattr(NOTICES.sys, "base_prefix", str(python_root))
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: [(source.name, source)])

    with pytest.raises(RuntimeError, match="unidentified bundled native binary"):
        NOTICES.add_native_notices(notices, tmp_path / "Analysis-00.toc")


def test_external_windows_runtime_is_not_licensed_as_bundled_code(monkeypatch, tmp_path):
    python_root = tmp_path / "python"
    python_root.mkdir()
    runtime = python_root / "vcruntime140.dll"
    runtime.write_bytes(b"native")
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES.sys, "platform", "win32")
    monkeypatch.setattr(NOTICES.sys, "base_prefix", str(python_root))
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: [(runtime.name, runtime)])

    NOTICES.add_native_notices(
        notices, tmp_path / "Analysis-00.toc", frozenset({runtime.name}),
    )

    inventory = json.loads((notices / "index.json").read_text(encoding="utf-8"))
    assert [item["name"] for item in inventory] == ["CPython"]


def test_external_pyside_runtime_copy_is_omitted_from_native_notices(monkeypatch, tmp_path):
    python_root = tmp_path / "python"
    wheel = python_root / "Lib" / "site-packages" / "PySide6"
    wheel.mkdir(parents=True)
    runtime = wheel / "msvcp140.dll"
    runtime.write_bytes(b"native")
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES.sys, "platform", "win32")
    monkeypatch.setattr(NOTICES.sys, "base_prefix", str(python_root))
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))
    destination = "PySide6\\MSVCP140.dll"
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: [(destination, runtime)])

    NOTICES.add_native_notices(
        notices, tmp_path / "Analysis-00.toc", frozenset({destination.lower()}),
    )

    inventory = json.loads((notices / "index.json").read_text(encoding="utf-8"))
    assert [item["name"] for item in inventory] == ["CPython"]


@pytest.mark.parametrize("relative_dir", ["DLLs", "PCbuild/amd64"])
def test_windows_python_installer_libraries_get_separate_notices(monkeypatch, tmp_path, relative_dir):
    python_root = tmp_path / "Python313"
    dlls = python_root / Path(relative_dir)
    dlls.mkdir(parents=True)
    monkeypatch.setattr(NOTICES.sys, "platform", "win32")
    assert NOTICES._is_cpython_binary(dlls / "_ssl.pyd", python_root)
    assert NOTICES._windows_python_component(dlls / "libcrypto-3.dll", python_root) == "OpenSSL"
    assert NOTICES._windows_python_component(dlls / "libssl-3.dll", python_root) == "OpenSSL"
    assert NOTICES._windows_python_component(dlls / "libffi-8.dll", python_root) == "libffi"
    assert NOTICES._windows_python_component(dlls / "sqlite3.dll", python_root) == "SQLite"
    assert NOTICES._windows_python_component(dlls / "zlib1.dll", python_root) == "zlib"
    assert NOTICES._windows_python_component(dlls / "custom.dll", python_root) is None
    assert NOTICES._windows_python_component(tmp_path / "other" / "sqlite3.dll", python_root) is None

    def archive_for(url, _sha):
        if "openssl" in url:
            name = "openssl-3.0.21/LICENSE.txt"
            content = b"Apache License Version 2.0\n"
        elif "zlib" in url:
            name = "zlib-1.3.1/LICENSE"
            content = b"Copyright (C) 1995-2024 Jean-loup Gailly and Mark Adler\n"
        else:
            name = "libffi-3.4.4/LICENSE"
            content = b"Copyright libffi contributors\n"
        body = io.BytesIO()
        with tarfile.open(fileobj=body, mode="w:gz") as archive:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        return body.getvalue()

    monkeypatch.setattr(NOTICES, "_download_checked", archive_for)
    inventory = NOTICES._windows_python_notices(tmp_path, {
        "OpenSSL": ["libcrypto-3.dll", "libssl-3.dll"],
        "libffi": ["libffi-8.dll"],
        "SQLite": ["sqlite3.dll"],
        "zlib": ["zlib1.dll"],
    })
    assert len(inventory) == 4
    assert {item["name"] for item in inventory} == {
        "Windows Python installer OpenSSL", "Windows Python installer libffi",
        "Windows Python installer SQLite",
        "Windows Python installer zlib",
    }
    assert all(item["sha256"] for item in inventory)
    assert (tmp_path / "windows-python-openssl-3.0.21" / "LICENSE.txt").read_bytes().startswith(b"Apache")
    assert (tmp_path / "windows-python-libffi-3.4.4" / "LICENSE.txt").read_bytes().startswith(b"Copyright")
    assert "sqlite.org/copyright.html" in (
        tmp_path / "windows-python-sqlite-3.50.4" / "PUBLIC-DOMAIN.txt"
    ).read_text(encoding="utf-8")
    assert (tmp_path / "windows-python-zlib-1.3.1" / "LICENSE.txt").is_file()


def test_debian_copyright_reference_includes_full_common_license(tmp_path):
    copyright_file = tmp_path / "copyright"
    copyright_file.write_text(
        "The full text is in /usr/share/common-licenses/GPL-3.\n", encoding="utf-8",
    )
    common_root = tmp_path / "common-licenses"
    common_root.mkdir()
    license_file = common_root / "GPL-3"
    license_file.write_text("GNU GPL version 3", encoding="utf-8")
    assert NOTICES._debian_common_licenses(copyright_file, common_root) == [license_file]


def test_debian_common_license_version_aliases_use_canonical_files(tmp_path):
    copyright_file = tmp_path / "copyright"
    copyright_file.write_text(
        "See /usr/share/common-licenses/GPL-2.0 and /usr/share/common-licenses/GPL-3.0.\n",
        encoding="utf-8",
    )
    common_root = tmp_path / "common-licenses"
    common_root.mkdir()
    (common_root / "GPL-2").write_text("GPL version 2", encoding="utf-8")
    (common_root / "GPL-3").write_text("GPL version 3", encoding="utf-8")
    assert NOTICES._debian_common_licenses(copyright_file, common_root) == [
        common_root / "GPL-2", common_root / "GPL-3",
    ]


def test_ubuntu_usrmerge_library_tries_legacy_dpkg_path():
    source = Path("/usr/lib/x86_64-linux-gnu/libbz2.so.1.0.4")
    assert Path("/lib/x86_64-linux-gnu/libbz2.so.1.0.4") in NOTICES._dpkg_paths(source)


def test_unidentified_native_binary_fails_closed(monkeypatch, tmp_path):
    source = tmp_path / "libunknown.so"
    source.write_bytes(b"binary")
    analysis = tmp_path / "Analysis-00.toc"
    analysis.write_text(repr([[("libunknown.so", str(source), "BINARY")]]), encoding="utf-8")
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))

    with pytest.raises(RuntimeError, match="unidentified bundled native binary"):
        NOTICES.add_native_notices(notices, analysis)


def test_pyinstaller_analysis_binary_inventory_is_not_empty(tmp_path):
    source = tmp_path / "native.so"
    source.write_bytes(b"binary")
    analysis = tmp_path / "Analysis-00.toc"
    analysis.write_text(
        repr((["run.py"], [[("native.so", str(source), "BINARY")]], [])),
        encoding="utf-8",
    )
    assert NOTICES._bundled_binaries(analysis) == [("native.so", source.resolve())]


@pytest.mark.parametrize(("platform", "version", "accepted"), [
    ("win32", "6.12.1", True), ("win32", "6.11.3", False),
    ("linux", "6.12.1", True), ("linux", "6.11.3", False),
    ("darwin", "6.12.1", True), ("darwin", "6.11.3", False),
])
def test_qt_documents_use_pinned_series_and_reject_wrong_version(
    monkeypatch, platform, version, accepted,
):
    monkeypatch.setattr(NOTICES.sys, "platform", platform)
    requested = []
    body = f"<h1>Qt {version}</h1>".encode()

    def fetch(url, **_kwargs):
        requested.append(url)
        return io.BytesIO(body)

    monkeypatch.setattr(NOTICES.urllib.request, "urlopen", fetch)
    if accepted:
        assert NOTICES._fetch_qt_document("licenses-used-in-qt.html") == body
    else:
        with pytest.raises(RuntimeError, match=f"not for {NOTICES._qt_version()}"):
            NOTICES._fetch_qt_document("licenses-used-in-qt.html")
    assert requested == [NOTICES._qt_doc_source() + "licenses-used-in-qt.html"]
    assert NOTICES._qt_source().endswith(f"v{NOTICES._qt_version()}/LICENSES/")
    assert NOTICES._qt_gfdl_source().endswith(
        f"v{NOTICES._qt_version()}/LICENSES/GFDL-1.3-no-invariants-only.txt"
    )


class _CutShort(io.BytesIO):
    def read(self, *_args):
        raise TimeoutError("The read operation timed out")


def _http_error(code):
    return urllib.error.HTTPError("https://example.test/notice", code, "error", None, None)


def _serve(monkeypatch, answers):
    """Let each request meet the next answer; return the pauses between them."""
    pauses = []

    def fetch(_url, **_kwargs):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(NOTICES.urllib.request, "urlopen", fetch)
    monkeypatch.setattr(NOTICES.time, "sleep", pauses.append)
    return pauses


def test_a_notice_is_asked_again_when_the_connection_fails(monkeypatch):
    answers = [
        _CutShort(), ConnectionResetError(104, "Connection reset by peer"),
        urllib.error.URLError("no route"), _http_error(503), io.BytesIO(b"licence"),
    ]
    pauses = _serve(monkeypatch, answers)
    assert NOTICES._download("https://example.test/notice") == b"licence"
    assert pauses == list(NOTICES.DOWNLOAD_PAUSES)
    assert not answers


def test_a_notice_that_never_arrives_stops_the_build(monkeypatch):
    pauses = _serve(monkeypatch, [_CutShort() for _ in range(5)])
    with pytest.raises(TimeoutError):
        NOTICES._download("https://example.test/notice")
    assert pauses == list(NOTICES.DOWNLOAD_PAUSES)


def test_a_missing_notice_is_not_asked_again(monkeypatch):
    pauses = _serve(monkeypatch, [_http_error(404)])
    with pytest.raises(urllib.error.HTTPError):
        NOTICES._download("https://example.test/notice")
    assert pauses == []


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_qt_attributions_include_component_license_pages(monkeypatch, tmp_path, platform):
    monkeypatch.setattr(NOTICES.sys, "platform", platform)
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    analysis = tmp_path / "Analysis-00.toc"
    analysis.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(
        NOTICES.metadata, "distribution",
        lambda _name: SimpleNamespace(version=NOTICES._qt_version()),
    )
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: [
        ("PySide6/Qt/lib/libQt6Core.so.6", tmp_path / "libQt6Core.so.6"),
    ])
    index = (
        f'<h1>Qt {NOTICES._qt_version()}</h1><h2 id="qt-core">Qt Core</h2>'.encode()
        + b'<div class="table"><table class="annotated">'
        + b'<a href="qtcore-attribution-zlib.html">zlib</a></table>'
    )
    documents = {
        "licenses-used-in-qt.html": index,
        "qtcore-attribution-zlib.html": f"<h1>Qt {NOTICES._qt_version()} zlib license text</h1>".encode(),
    }
    monkeypatch.setattr(NOTICES, "_fetch_qt_document", documents.__getitem__)
    monkeypatch.setattr(NOTICES.urllib.request, "urlopen", lambda *_args, **_kwargs: io.BytesIO(b"GNU Free Documentation License"))

    NOTICES.add_qt_attributions(notices, analysis)

    inventory = json.loads((notices / "index.json").read_text(encoding="utf-8"))
    assert inventory[-1]["name"] == "Qt third-party attributions"
    assert inventory[-1]["version"] == NOTICES._qt_version()
    assert "qtcore-attribution-zlib.html" in inventory[-1]["files"]
    assert (notices / "Qt-PySide6" / "attributions" / "qtcore-attribution-zlib.html").is_file()


def test_qt_attributions_reject_a_pyside_version_for_another_platform(
    monkeypatch, tmp_path,
):
    monkeypatch.setattr(NOTICES.sys, "platform", "darwin")
    monkeypatch.setattr(
        NOTICES.metadata, "distribution",
        lambda _name: SimpleNamespace(version="6.11.3"),
    )
    with pytest.raises(RuntimeError, match="PySide6 version changed"):
        NOTICES.add_qt_attributions(tmp_path / "notices", tmp_path / "Analysis-00.toc")


def test_unreviewed_qt_module_fails_closed(tmp_path):
    with pytest.raises(RuntimeError, match="Qt modules need attribution review"):
        NOTICES._qt_sections([("libQt6Unknown.so.6", tmp_path / "unknown")])


def test_linux_qt_6121_eglfs_gbm_support_needs_no_separate_notice(tmp_path):
    # Qt 6.12.1 Linux wheels add this qtbase-internal eglfs KMS/GBM library.
    sections = NOTICES._qt_sections([
        ("libQt6Core.so.6", tmp_path / "core"),
        ("libQt6EglFsKmsGbmSupport.so.6", tmp_path / "gbm"),
    ])
    assert sections == {"qt-core"}


def test_macos_qt_framework_names_select_component_notices(tmp_path):
    sections = NOTICES._qt_sections([
        ("PySide6/Qt/lib/QtCore.framework/Versions/A/QtCore", tmp_path / "QtCore"),
        ("PySide6/Qt/lib/QtGui.framework/Versions/A/QtGui", tmp_path / "QtGui"),
    ])
    assert sections == {"qt-core", "qt-gui"}


def test_indexed_notice_must_exist_and_be_nonempty(tmp_path):
    notices = tmp_path / "notices"
    component = notices / "component-1.0"
    component.mkdir(parents=True)
    (notices / "index.json").write_text(
        json.dumps([{"name": "component", "version": "1.0", "files": ["LICENSE.txt"]}]),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="missing or empty"):
        NOTICES.verify_notice_inventory(notices)
    license_file = component / "LICENSE.txt"
    license_file.write_text("Real notice text", encoding="utf-8")
    NOTICES.verify_notice_inventory(notices)

def _openssl_archive(version, content=b"Apache License Version 2.0\n"):
    body = io.BytesIO()
    with tarfile.open(fileobj=body, mode="w:gz") as archive:
        info = tarfile.TarInfo(f"openssl-{version}/LICENSE.txt")
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))
    return body.getvalue()


def _static_openssl_build(monkeypatch, tmp_path, names):
    python_root = tmp_path / "Python313"
    native_build = python_root / "PCbuild" / "amd64"
    native_build.mkdir(parents=True)
    sources = []
    for name in names:
        (native_build / name).write_bytes(b"native")
        sources.append((name, native_build / name))
    notices = tmp_path / "notices"
    notices.mkdir()
    (notices / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(NOTICES.sys, "platform", "win32")
    monkeypatch.setattr(NOTICES.sys, "base_prefix", str(python_root))
    monkeypatch.setattr(NOTICES, "_python_license", lambda: (b"PYTHON SOFTWARE FOUNDATION LICENSE", "test"))
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: sources)
    return notices


def test_statically_linked_windows_openssl_keeps_its_notice(monkeypatch, tmp_path):
    # The Store build links OpenSSL 3.5.10 into _ssl/_hashlib and ships no OpenSSL DLL.
    notices = _static_openssl_build(monkeypatch, tmp_path, ["_ssl.pyd", "_hashlib.pyd"])
    monkeypatch.setattr(NOTICES, "_running_openssl_version", lambda: "3.5.10")
    requested = []

    def archive_for(url, sha):
        requested.append((url, sha))
        return _openssl_archive("3.5.10")

    monkeypatch.setattr(NOTICES, "_download_checked", archive_for)
    NOTICES.add_native_notices(notices, tmp_path / "Analysis-00.toc")

    inventory = json.loads((notices / "index.json").read_text(encoding="utf-8"))
    openssl = [item for item in inventory if item["name"] == "Windows Python static OpenSSL"]
    assert len(openssl) == 1
    assert openssl[0]["version"] == "3.5.10"
    assert openssl[0]["binaries"] == ["_hashlib.pyd", "_ssl.pyd"]
    assert requested == [NOTICES.WINDOWS_STATIC_OPENSSL_SOURCES["3.5.10"]]
    assert requested[0][1] == "809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03"
    assert (notices / "windows-python-openssl-3.5.10" / "LICENSE.txt").read_bytes().startswith(b"Apache")
    NOTICES.verify_notice_inventory(notices)


def test_statically_linked_windows_openssl_without_a_pinned_source_is_refused(monkeypatch, tmp_path):
    notices = _static_openssl_build(monkeypatch, tmp_path, ["_ssl.pyd"])
    monkeypatch.setattr(NOTICES, "_running_openssl_version", lambda: "4.0.2")
    monkeypatch.setattr(NOTICES, "_download_checked", lambda _url, _sha: pytest.fail("no download expected"))

    with pytest.raises(RuntimeError, match="OpenSSL 4.0.2 has no pinned notice source"):
        NOTICES.add_native_notices(notices, tmp_path / "Analysis-00.toc")


def test_installer_openssl_dlls_keep_the_installer_notice_only(monkeypatch, tmp_path):
    notices = _static_openssl_build(monkeypatch, tmp_path, ["_ssl.pyd", "libcrypto-3.dll", "libssl-3.dll"])
    monkeypatch.setattr(NOTICES, "_running_openssl_version", lambda: pytest.fail("static path not expected"))
    monkeypatch.setattr(NOTICES, "_download_checked", lambda _url, _sha: _openssl_archive("3.0.21"))
    NOTICES.add_native_notices(notices, tmp_path / "Analysis-00.toc")

    names = [item["name"] for item in json.loads((notices / "index.json").read_text(encoding="utf-8"))]
    assert names == ["CPython", "Windows Python installer OpenSSL"]


def test_store_runtime_gets_one_openssl_notice_per_static_version(monkeypatch, tmp_path):
    # CPython links OpenSSL 3.5.10; the cryptography Rust extension links OpenSSL 4.1.1.
    notices = _static_openssl_build(monkeypatch, tmp_path, ["_ssl.pyd"])
    python_root = tmp_path / "Python313"
    rust = python_root / "Lib" / "site-packages" / "cryptography" / "hazmat" / "bindings" / "_rust.pyd"
    rust.parent.mkdir(parents=True)
    rust.write_bytes(b"native")
    bundled = [("_ssl.pyd", python_root / "PCbuild" / "amd64" / "_ssl.pyd"),
               ("cryptography\\hazmat\\bindings\\_rust.pyd", rust)]
    monkeypatch.setattr(NOTICES, "_bundled_binaries", lambda _toc: bundled)
    monkeypatch.setattr(NOTICES, "_wheel_binary_owners", lambda _inventory, sources: set(sources))
    monkeypatch.setattr(NOTICES, "_running_openssl_version", lambda: "3.5.10")
    monkeypatch.setattr(NOTICES, "_cryptography_openssl_version", lambda: "4.1.1")
    hashes = {}

    def archive_for(url, sha):
        version = url.rsplit("openssl-", 1)[1].removesuffix(".tar.gz")
        hashes[version] = sha
        return _openssl_archive(version)

    monkeypatch.setattr(NOTICES, "_download_checked", archive_for)
    NOTICES.add_native_notices(notices, tmp_path / "Analysis-00.toc")

    inventory = json.loads((notices / "index.json").read_text(encoding="utf-8"))
    entries = {item["name"]: item for item in inventory if "OpenSSL" in item["name"]}
    assert set(entries) == {"Windows Python static OpenSSL", "cryptography static OpenSSL"}
    assert entries["Windows Python static OpenSSL"]["version"] == "3.5.10"
    assert entries["cryptography static OpenSSL"]["version"] == "4.1.1"
    assert entries["cryptography static OpenSSL"]["directory"] == "cryptography-openssl-4.1.1"
    assert hashes == {
        "3.5.10": "809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03",
        "4.1.1": "cb6a1080edd2f71fd0cf785d57df479fe67998aa166151f407cb50e50db8fc62",
    }
    assert (notices / "cryptography-openssl-4.1.1" / "LICENSE.txt").is_file()
    assert (notices / "windows-python-openssl-3.5.10" / "LICENSE.txt").is_file()
    NOTICES.verify_notice_inventory(notices)


def test_cryptography_openssl_version_is_parsed_strictly(monkeypatch):
    import types
    backend = types.SimpleNamespace(openssl_version_text=lambda: "OpenSSL 4.1.1 1 Dec 2026")
    module = types.ModuleType("cryptography.hazmat.backends.openssl")
    module.backend = backend
    monkeypatch.setitem(__import__("sys").modules, "cryptography.hazmat.backends.openssl", module)
    assert NOTICES._cryptography_openssl_version() == "4.1.1"
    backend.openssl_version_text = lambda: "LibreSSL 4.1.1"
    with pytest.raises(RuntimeError, match="unrecognised OpenSSL version"):
        NOTICES._cryptography_openssl_version()


@pytest.mark.parametrize(
    ("text", "info", "expected"),
    [
        ("OpenSSL 3.5.10 1 Dec 2026", (3, 5, 0, 10, 0), "3.5.10"),
        ("OpenSSL 3.0.21 9 Jun 2026", (3, 0, 0, 21, 0), "3.0.21"),
        ("OpenSSL 4.1.1 1 Dec 2026", (4, 1, 0, 1, 0), "4.1.1"),
    ],
)
def test_running_openssl_version_reads_the_release_from_the_version_text(
    monkeypatch, text, info, expected
):
    # OPENSSL_VERSION_INFO uses the pre-3.0 layout, so its third field is not the patch.
    import ssl

    monkeypatch.setattr(ssl, "OPENSSL_VERSION", text)
    monkeypatch.setattr(ssl, "OPENSSL_VERSION_INFO", info)
    assert NOTICES._running_openssl_version() == expected


@pytest.mark.parametrize(
    "text", ["OpenSSL 1.1.1w  11 Sep 2023", "LibreSSL 3.8.2", "OpenSSL 3.5", ""],
)
def test_running_openssl_version_refuses_unrecognised_text(monkeypatch, text):
    import ssl

    monkeypatch.setattr(ssl, "OPENSSL_VERSION", text)
    with pytest.raises(RuntimeError, match="unrecognised OpenSSL version"):
        NOTICES._running_openssl_version()


def test_running_openssl_version_matches_the_live_interpreter():
    import ssl

    version = NOTICES._running_openssl_version()
    assert ssl.OPENSSL_VERSION.startswith(f"OpenSSL {version} ")
