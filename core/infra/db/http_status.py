# core/infra/db/http_status.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The status codes a server can send that the run database cannot hold.

The HTTP library passes any code from 100 to 999 (LinkedIn answers 999), while
the CHECKs of the run database stop at 599. Such a code is a refused answer like
any other: it must not stop the run.
"""
from __future__ import annotations

from typing import Any


def beyond_http_range(status: Any) -> bool:
    return type(status) is int and 600 <= status <= 999


def storable_http_status(status: Any) -> Any:
    """The value for a column limited to 100-599: none for a code beyond it."""
    return None if beyond_http_range(status) else status
