# packaging/archive_desktop.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Package the native distribution and produce a SHA-256 sidecar."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import shutil
import subprocess
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path


# Keep direct script execution and isolated file imports on the same security gate.
_audit_spec = importlib.util.spec_from_file_location(
    "_callimachus_dependency_audit", Path(__file__).with_name("dependency_audit.py"),
)
if _audit_spec is None or _audit_spec.loader is None:
    raise RuntimeError("the dependency security gate is missing")
_dependency_audit = importlib.util.module_from_spec(_audit_spec)
_audit_spec.loader.exec_module(_dependency_audit)
verify_frozen_dependencies = _dependency_audit.verify_frozen_dependencies


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "build" / "desktop" / "dist"
ARTIFACTS = ROOT / "build" / "desktop" / "artifacts"
PLATFORMS = ("windows-x64", "linux-x64", "macos-arm64", "macos-x64")
DISK_IMAGE_ASSETS = ROOT / "packaging" / "macos" / "disk-image"
EXTERNAL_WINDOWS_RUNTIME = frozenset({"msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"})


def _create_disk_image(application: Path, result: Path) -> None:
    """Build the installation window: the app, an arrow and Applications.

    Finder saved the window layout once, in ``layout.DS_Store``. It refers to
    the volume and file names below, so they must stay as they are.
    """
    with tempfile.TemporaryDirectory(prefix="callimachus-dmg-", dir=result.parent) as folder:
        stage = Path(folder)
        subprocess.run(["ditto", str(application), str(stage / "Callimachus.app")], check=True)
        (stage / "Applications").symlink_to("/Applications", target_is_directory=True)
        (stage / ".background").mkdir()
        shutil.copyfile(DISK_IMAGE_ASSETS / "background.tiff", stage / ".background" / "background.tiff")
        shutil.copyfile(DISK_IMAGE_ASSETS / "layout.DS_Store", stage / ".DS_Store")
        command = [
            "hdiutil", "create", "-volname", "Callimachus", "-fs", "HFS+",
            "-format", "ULFO", "-ov", "-srcfolder", str(stage), str(result),
        ]
        for attempt in range(3):
            # Indexing can hold the temporary volume and make hdiutil fail once.
            if subprocess.run(command, check=False).returncode == 0:
                break
            if attempt == 2:
                raise RuntimeError("hdiutil could not create the macOS disk image")
            time.sleep(5)
    subprocess.run(["hdiutil", "verify", str(result)], check=True)


def archive(platform: str) -> Path:
    if platform not in PLATFORMS:
        raise ValueError(f"unsupported platform: {platform}")
    executable = DIST / "Callimachus" / ("Callimachus.exe" if platform.startswith("windows") else "Callimachus")
    if platform.startswith("macos"):
        executable = DIST / "Callimachus.app" / "Contents" / "MacOS" / "Callimachus"
    if not executable.is_file():
        raise RuntimeError(f"built executable is missing: {executable}")
    if platform.startswith("windows"):
        bundled_runtime = sorted(
            str(path.relative_to(DIST)) for path in DIST.rglob("*")
            if path.is_file() and (
                path.name.lower() in EXTERNAL_WINDOWS_RUNTIME
                or path.name.lower().startswith(("vc_redist", "vcredist"))
                and path.suffix.lower() == ".exe"
            )
        )
        if bundled_runtime:
            raise RuntimeError(f"Windows runtime files must not be bundled: {bundled_runtime}")
    verify_frozen_dependencies(ROOT, DIST)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    suffix = {"windows": ".zip", "macos": ".dmg"}.get(platform.partition("-")[0], ".tar.gz")
    result = ARTIFACTS / f"Callimachus-{platform}{suffix}"
    entries = sorted(DIST.iterdir())
    if suffix == ".dmg":
        _create_disk_image(DIST / "Callimachus.app", result)
    elif suffix == ".zip":
        with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as target:
            for entry in entries:
                if entry.is_dir():
                    for child in sorted(entry.rglob("*")):
                        if child.is_file():
                            target.write(child, child.relative_to(DIST))
                else:
                    target.write(entry, entry.relative_to(DIST))
    else:
        with tarfile.open(result, "w:gz", format=tarfile.PAX_FORMAT) as target:
            for entry in entries:
                target.add(entry, arcname=entry.name, recursive=True)
    with result.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    result.with_name(result.name + ".sha256").write_bytes(
        f"{digest}  {result.name}\n".encode("utf-8")
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=PLATFORMS)
    args = parser.parse_args()
    print(archive(args.platform))


if __name__ == "__main__":
    main()
