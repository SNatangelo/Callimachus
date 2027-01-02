"""Fail if an ONNX Runtime wheel or binary carries 1DS (cpp_client_telemetry) network telemetry.

ONNX Runtime 1.32 maps ``onnxruntime_USE_TELEMETRY=ON`` with the AUTO backend to 1DS, which
uploads events to a Microsoft collector. The Store recipe builds with telemetry OFF; this check
proves the shipped binaries agree. Exit 0 only when at least one binary was scanned and none
holds a marker; exit 1 otherwise. Usage: ``check_onnx_no_1ds.py PATH [PATH ...]`` where each PATH
is a ``.whl``, a binary, or a directory scanned recursively.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

# Strings that cpp_client_telemetry compiles in: the collector host and endpoint path, the
# MSVC RTTI namespace suffix of its classes, and its SQLite offline-storage class.
MARKERS = (
    b"events.data.microsoft.com",
    b"OneCollector",
    b"@Events@Applications@Microsoft@@",
    b"OfflineStorage_SQLite",
)
BINARY_SUFFIXES = (".pyd", ".dll", ".exe", ".so", ".dylib")


def markers_in(data: bytes) -> list[str]:
    found = []
    for marker in MARKERS:
        if marker in data or marker.decode("ascii").encode("utf-16-le") in data:
            found.append(marker.decode("ascii"))
    return found


def scan(paths: list[Path]) -> tuple[int, list[str]]:
    scanned = 0
    problems: list[str] = []

    def check(name: str, data: bytes) -> None:
        nonlocal scanned
        scanned += 1
        found = markers_in(data)
        if found:
            problems.append(f"{name}: {', '.join(found)}")

    for path in paths:
        if path.is_dir():
            files = sorted(p for p in path.rglob("*") if p.is_file())
        else:
            files = [path]
        for file in files:
            if file.suffix.lower() == ".whl":
                with zipfile.ZipFile(file) as wheel:
                    for member in wheel.namelist():
                        if member.lower().endswith(BINARY_SUFFIXES):
                            check(f"{file.name}!{member}", wheel.read(member))
            elif file.suffix.lower() in BINARY_SUFFIXES:
                check(str(file), file.read_bytes())
    return scanned, problems


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: check_onnx_no_1ds.py PATH [PATH ...]", file=sys.stderr)
        return 1
    paths = [Path(arg) for arg in argv]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        print(f"ONNX_1DS_CHECK=FAIL missing: {', '.join(missing)}", file=sys.stderr)
        return 1
    scanned, problems = scan(paths)
    if scanned == 0:
        print("ONNX_1DS_CHECK=FAIL no binary scanned", file=sys.stderr)
        return 1
    if problems:
        for problem in problems:
            print(f"ONNX_1DS_MARKER {problem}", file=sys.stderr)
        print(f"ONNX_1DS_CHECK=FAIL binaries={scanned} with_markers={len(problems)}", file=sys.stderr)
        return 1
    print(f"ONNX_1DS_CHECK=PASS binaries={scanned}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
