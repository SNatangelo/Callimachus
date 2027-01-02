# core/verify/aggregate/__init__.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure multi-source aggregation of partial supports within one citation group.

Phase 1 contains only deterministic code: activation and row admission, the
neutral payload, the response contract, the fingerprint and the per-group
badge effect. Nothing here calls a model, reads a database or renders a report.
"""
