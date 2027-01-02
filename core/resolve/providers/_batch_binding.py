# core/resolve/providers/_batch_binding.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared context manager for provider-local batch session bindings."""


class BatchBinding:
    def __init__(self, session, thread_local):
        self._session = session
        self._thread_local = thread_local
        self._previous = None

    def __enter__(self):
        self._previous = getattr(self._thread_local, "session", None)
        self._thread_local.session = self._session
        return self._session

    def __exit__(self, *_exc):
        self._thread_local.session = self._previous
