# core/infra/tls.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Certificate authorities for the app's own HTTPS requests."""
from __future__ import annotations

import ssl

import certifi


def trusted_tls_context() -> ssl.SSLContext:
    """Trust the system authorities and the ones shipped with the app.

    A new Windows installation holds only a few authorities and downloads the
    others the first time a Windows program needs them. OpenSSL never triggers
    that download, so the system store alone refuses valid sites there. The
    system store stays in use for networks with an authority of their own.
    """
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    return context
