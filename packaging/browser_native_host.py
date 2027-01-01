#!/usr/bin/env python3
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Console entry point for Chrome Native Messaging (stdout is protocol only)."""
from __future__ import annotations
import sys
from pathlib import Path
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.app.platform_support import startup_compatibility_error
error = startup_compatibility_error()
if error:
    print(error, file=sys.stderr)
    raise SystemExit(2)
from core.app.browser_capture import run_native_host
if __name__ == "__main__":
    raise SystemExit(run_native_host())
