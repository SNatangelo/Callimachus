# core/app/guided_fetch_admission.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Late-bound app admission, stage-journal and skip-intent wrappers for guided Fetch."""

from __future__ import annotations


def _admit_fetch_payload(*args, **kwargs) -> dict:
    """Late import keeps the app payload module independent from CLI parsing."""
    from core.app.commands.tasks import admit_fetch_payload
    try:
        return admit_fetch_payload(*args, **kwargs)
    except SystemExit as exc:
        message = str(exc) or "guided Fetch answer admission failed"
        raise ValueError(message) from exc


def _admit_identity_review(*args, **kwargs) -> dict:
    """Late import keeps the GUI controller independent from CLI parsing."""
    from core.app.commands.tasks import admit_source_identity_review
    return admit_source_identity_review(*args, **kwargs)


def _store_guided_fetch_stage(*args, **kwargs) -> dict:
    from core.app.commands.tasks import store_guided_fetch_stage_artifact
    return store_guided_fetch_stage_artifact(*args, **kwargs)


def _discard_guided_fetch_stage(*args, **kwargs) -> dict:
    from core.app.commands.tasks import discard_guided_fetch_stage_artifact
    return discard_guided_fetch_stage_artifact(*args, **kwargs)


def _record_guided_fetch_identity_skip_intent(*args, **kwargs) -> dict:
    from core.app.commands.tasks import record_guided_fetch_identity_skip_intent
    return record_guided_fetch_identity_skip_intent(*args, **kwargs)


def _load_guided_fetch_stages(run_dir: str) -> dict:
    from core.app.commands.tasks import load_guided_fetch_stage_artifacts
    return load_guided_fetch_stage_artifacts(run_dir)
