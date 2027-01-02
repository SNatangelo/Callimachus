# core/report/ai_summary/publish.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Give a finished run a new report whose page carries a new AI summary.

The verified results do not change: the new report has the same report.md and a
new page. The report it replaces is kept beside it.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import Any, Mapping

from core.infra.db.connection import run_source_mutation_lock
from core.infra.integrity import signing
from core.report.ai_summary.artifact_io import SummaryGenerationError, _root
from core.report.ai_summary.config import (
    SummaryConfigError, load_run_summary_config, validate_summary_config,
)
from core.report.ai_summary.embedded import page_summary, summary_inputs
from core.report.ai_summary.engine import request_summary
from core.report.ai_summary.recheck import require_unchanged
from core.report.ai_summary.selection import page_has_summary


def generate_summary(
    run_dir: str | os.PathLike[str],
    config: Mapping[str, Any] | None = None,
    *,
    regenerate: bool = False,
) -> dict[str, Any] | None:
    """Publish a new report with a summary; nothing is written when the model fails."""
    root = _root(run_dir)
    saved = load_run_summary_config(root)
    selected = saved if config is None else validate_summary_config(dict(config))
    if config is not None and any(
        selected[key] != saved[key] for key in ("enabled", "backend", "model")
    ):
        raise SummaryConfigError("summary retry cannot change the frozen backend or model")
    if not selected["enabled"]:
        return None
    if type(regenerate) is not bool:
        raise SummaryConfigError("summary regeneration flag must be boolean")
    if not regenerate:
        current = verified_page_summary(root)
        if current is not None:
            return current

    snapshot = _finished_report(root)
    _integrity_gate(root)  # a run that cannot be updated costs no model call
    summary, metadata = request_summary(root, snapshot, selected)

    from core.report.human.render import render_human_report

    rendered = render_human_report(
        snapshot["human_projection"], locale=snapshot["locale"], theme=snapshot["theme"],
        ai_summary=summary, ai_summary_metadata=metadata,
    )
    gate = _integrity_gate(root)
    with run_source_mutation_lock(str(root)):  # refuses a driver that lost the run
        # A model call can take minutes. Refuse to publish its answer if the
        # report or the results changed while it was running.
        require_unchanged(snapshot)
        path = _publish(root, snapshot, rendered, gate)
    return {"summary": summary, "metadata": metadata, "html_path": path}


def verified_page_summary(root: Path) -> dict[str, Any] | None:
    """The summary inside the current report, when both pass today's verification."""
    from core.report.human.sealing import verify_html_artifact
    from core.report.publication import report_location

    directory = report_location(str(root))["directory"]
    if directory is None or not page_has_summary(os.path.join(directory, "report.html")):
        return None
    result, artifact = verify_html_artifact(str(root), require_signature=signing.key_present())
    if artifact is None or result.get("ai_summary_refused"):
        return None
    found = page_summary(artifact[1].decode("utf-8"))
    if found is None:
        return None
    return {"summary": found[0], "metadata": found[1], "html_path": str(artifact[0])}


def _finished_report(root: Path) -> dict[str, Any]:
    """The verified current report of a completed run, with the inputs of a summary."""
    from core.infra.db import RunRepository
    from core.report.human.projection import build_human_report_projection
    from core.report.io import load_run_projection
    from core.report.publication import current as current_publication
    from core.verify import verify_run

    try:
        repo = RunRepository.open_readonly(str(root))
        try:
            run = repo.get_run()
        finally:
            repo.close()
    except Exception as exc:
        raise SummaryGenerationError("summary requires an available completed run") from exc
    if run.phase != "done" or run.status != "completed":
        raise SummaryGenerationError("summary requires a completed run")
    try:
        publication = current_publication(str(root), capture_files=True)
    except Exception as exc:
        raise SummaryGenerationError("sealed report publication is unavailable") from exc
    if publication.get("pending") is not False:
        raise SummaryGenerationError("report publication is not settled")
    files = publication["files"]
    if not isinstance(files.get("report.md"), bytes):
        raise SummaryGenerationError("sealed report publication has no report.md")
    try:
        result = verify_run.verify(
            str(root), require_signature=signing.key_present(),
            _report_dir=publication["directory"], _report_files=files,
        )
    except Exception as exc:
        raise SummaryGenerationError("canonical report verification failed") from exc
    if not result.get("ok"):
        raise SummaryGenerationError("canonical report is not verified")
    try:
        run_projection = load_run_projection(str(root))
        human_projection = build_human_report_projection(run_projection)
    except Exception as exc:
        raise SummaryGenerationError("deterministic report projection is unavailable") from exc
    locale, theme = _page_look(files.get("report.html"))
    return {
        **summary_inputs(run_projection, human_projection, files["report.md"]),
        "root": root, "publication": publication, "human_projection": human_projection,
        "locale": locale, "theme": theme,
    }


def _page_look(report_html: bytes | None) -> tuple[str | None, str | None]:
    """The language and theme of the page that is replaced; the defaults without one."""
    from core.report.human.assets import load_asset_catalog
    from core.report.human.sealing import parse_html_seal

    try:
        meta = parse_html_seal((report_html or b"").decode("utf-8"))
    except ValueError:
        return None, None
    catalog = load_asset_catalog()
    return (
        meta["locale"] if meta["locale"] in catalog.locales else None,
        meta["theme"] if meta["theme"] in catalog.themes else None,
    )


def _integrity_gate(root: Path) -> Any:
    from core.infra.integrity import IntegrityGateError, IntegrityInUse
    from core.infra.integrity.execution_assurance import resolve_existing

    try:
        return resolve_existing(
            str(root), None, mirror_audit_records=False, allow_local_downgrade=False,
        ).gate
    except IntegrityInUse as exc:
        raise SummaryGenerationError("another process is using this run") from exc
    except (IntegrityGateError, RuntimeError) as exc:
        raise SummaryGenerationError("the integrity record of this run is unavailable") from exc


def _publish(root: Path, snapshot: Mapping[str, Any], rendered: Any, gate: Any) -> str:
    """Write one new report and make it the current one, or leave everything as it was."""
    from core.infra.integrity import IntegrityGateError, IntegrityInUse
    from core.report.human.sealing import write_html_report
    from core.report.publication import POINTER_NAME, new_revision, stage_manifest, stage_pointer

    pointer_path = root / POINTER_NAME
    previous = pointer_path.read_bytes() if pointer_path.exists() else None
    directory = lease = None
    try:
        if gate is not None:
            lease = gate.begin_pipeline_transition(
                str(root), checkpoint_kind="report", mutates_content_store=False,
            )
        publication_id, directory = new_revision(str(root))
        files = dict(snapshot["publication"]["files"])
        files.pop("report.html", None)
        status = Path(snapshot["publication"]["directory"], "report.signature_status.md")
        if status.is_file():
            files.setdefault(status.name, status.read_bytes())
        for name, data in files.items():
            with open(os.path.join(directory, name), "xb") as stream:
                stream.write(data)
        path = write_html_report(str(root), rendered=rendered, _report_dir=directory)
        stage_pointer(str(root), stage_manifest(publication_id, directory))
        if gate is not None:
            gate.commit_pipeline_transition(str(root), lease)
        return path
    except BaseException as exc:
        try:
            _undo(pointer_path, previous, directory)
        finally:
            if lease is not None:
                gate.abort_pipeline_transition(
                    str(root), lease, reason=f"AI summary report raised {type(exc).__name__}",
                )
        if isinstance(exc, IntegrityInUse):
            raise SummaryGenerationError("another process is using this run") from exc
        if isinstance(exc, IntegrityGateError):
            raise SummaryGenerationError("the integrity record of this run is unavailable") from exc
        if isinstance(exc, (OSError, ValueError)):
            raise SummaryGenerationError("the report with the AI summary could not be written") from exc
        raise


def _undo(pointer_path: Path, previous: bytes | None, directory: str | None) -> None:
    from core.report.publication import parse_pointer, stage_pointer

    if previous is None:
        pointer_path.unlink(missing_ok=True)
    elif pointer_path.read_bytes() != previous:
        stage_pointer(str(pointer_path.parent), parse_pointer(previous))
    if directory is not None:
        shutil.rmtree(directory, ignore_errors=True)
