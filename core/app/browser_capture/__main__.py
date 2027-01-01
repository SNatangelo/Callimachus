"""Command-line entry point for the Chrome Native Messaging host."""

from __future__ import annotations

from .host import run_native_host


def main(argv: list[str] | None = None) -> int:
    return run_native_host(argv)


if __name__ == "__main__":
    raise SystemExit(main())
