# core/app/commands/desktop.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Launch the Callimachus desktop application."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sys
from collections.abc import Mapping, Sequence
from typing import Any, Callable

from core.app.runtime_paths import (
    application_argv,
    clear_loaded_environment,
    environment_file,
    is_frozen,
    load_environment_file,
    process_environment_without_dotenv,
    refresh_loaded_environment,
    resource_root,
    settings_template_file,
    show_startup_error,
    user_data_root,
)
from core.app.runtime.run_takeover import close_driver, driver_in_charge
from core.app.settings.credentials import (
    is_secret_setting,
    load_secret_values,
    secret_names_in_file,
    secret_names_from_template,
    update_secret_values,
)

from core.app.cache_maintenance import clear_temporary_copies, deactivate_reusable_texts, mutate_library
from core.app.library.importer import LibraryImporter
from core.app.commands.configure import (
    default_key_path,
    generate_key,
    write_env_updates,
)
from core.app.desktop import (
    discover_run_briefs,
    discover_run_summaries,
    load_cache_inventory,
    load_cache_page,
    load_history_page,
    load_latest_run_hint,
    load_latest_run_brief,
    load_run_brief,
    load_run_overview,
    load_run_snapshot,
    load_run_summary,
    load_claim_results,
    load_source_detail,
    load_source_page,
)
from core.app.desktop_verification_records import partial_outcome_names
from core.app.settings.config import (
    _dotenv_values,
    available_verify_backend_options,
    discover_verify_backend_options,
    effective_environment,
    gui_engine_defaults,
    load_gui_settings_inventory,
    preview_verify_configuration,
    selected_verify_environment,
)
from core.app.source_service_checks import (
    SOURCE_SERVICE_KEY_NAMES,
    check_source_service_key,
    source_contact_state,
)
from core.app.settings.backup import transfer_settings
from core.app.providers.discovery import (
    catalog_verify_preview,
    check_provider,
    discover_local_providers,
)
from core.app.providers.readiness import check_verify_startup
from core.gui.guided_fetch_viewmodel import GuidedFetchViewModel
from core.app.guided_fetch import pending_ocr_count, source_display_title
from core.infra.db import RunRepository
from core.report.markdown.existence_labels import shown_verdict
from core.report.human.public_export import export_public_html
from core.gui.report_export.signing_scope import (
    desktop_signing_scope,
    set_signing_environment_provider,
)


def _export_desktop_report(run_dir, output, **kwargs):
    """Human-requested historical redaction does not require the old signing key."""
    if kwargs.get("historical", False):
        return export_public_html(
            run_dir, output, allow_unverified_signature=True, **kwargs,
        )
    # A current export verifies the HMAC with the key the run was signed with.
    with desktop_signing_scope():
        return export_public_html(
            run_dir, output, allow_unverified_signature=False, **kwargs,
        )



def _root() -> Path:
    return resource_root()


def _new_run_dir(runs_root: Path, manuscript: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(manuscript).stem).strip(".-")
    # Cap the name so deep run artefacts stay well inside MAX_PATH; the
    # timestamp and the suffix loop below keep truncated names unique.
    stem = stem[:40].rstrip("._-")
    base = runs_root / f"{stamp}-{stem or 'paper'}"
    candidate = base
    suffix = 2
    while candidate.exists():
        candidate = runs_root / f"{base.name}-{suffix}"
        suffix += 1
    return candidate


def _cache_anchor(runs_root: Path, current_run: str | None) -> str:
    """Select the run-root-local cache before a desktop run exists."""
    if current_run:
        return current_run
    return str(runs_root / ".desktop-cache-anchor")


def _reference_rows(
    snapshot: dict[str, Any], *, include_details: bool = True,
    appearance_offset: int = 0,
) -> list[dict[str, Any]]:
    guided_rows = {
        row.ref_id: row
        for row in GuidedFetchViewModel({
            "references": snapshot.get("source_inventory") or [],
        }, env={}).rows()
    }
    pair_by_ref: dict[str, list[dict[str, Any]]] = {}
    for pair in snapshot.get("verification_pairs") or ():
        pair_by_ref.setdefault(str(pair.get("ref_id") or ""), []).append(pair)
    rows = []
    active_phase = snapshot.get("phase")
    parse_review_refs = frozenset(snapshot.get("parse_review_ref_ids") or ())
    for appearance_order, reference in enumerate(
        snapshot.get("source_inventory") or (), start=appearance_offset + 1
    ):
        ref_id = str(reference.get("ref_id") or "")
        parsed = reference.get("parsed") or {}
        source_number = appearance_order
        for candidate in (reference.get("ref_number"), parsed.get("ref_number")):
            if isinstance(candidate, bool):
                continue
            if isinstance(candidate, int) and candidate > 0:
                source_number = candidate
                break
            if (
                isinstance(candidate, float)
                and math.isfinite(candidate)
                and candidate > 0
                and candidate.is_integer()
            ):
                source_number = int(candidate)
                break
        resolved = reference.get("resolve") or {}
        fetched = reference.get("fetch") or {}
        pairs = pair_by_ref.get(ref_id, [])
        guided = guided_rows.get(ref_id)
        terminal = [pair for pair in pairs if pair.get("status") != "open"]
        open_pairs = [pair for pair in pairs if pair.get("status") == "open"]
        if open_pairs or terminal:
            phase = "verify"
            status = (
                "in_corso"
                if any(pair.get("in_progress") is True for pair in open_pairs)
                else "in_attesa" if open_pairs else "completato"
            )
        elif fetched.get("pending_tasks"):
            phase, status = "fetch", "richiede_intervento"
        elif fetched.get("tier"):
            phase, status = "fetch", "completato"
        elif resolved:
            phase, status = "resolve", "completato"
        else:
            phase = "parse"
            status = "in_corso" if active_phase == "parse" else "in_attesa"
        # A Supports that does not credit the claim, and any verdict Jury 2 failed
        # to check or was not sure enough about, are unconfirmed.
        outcomes = sorted({
            "uncertain" if pair.get("terminal_cause") in {"jury2_technical", "jury2_provider_uncertain"}
            or (pair.get("terminal_outcome") == "supports" and pair.get("crediting") is not True)
            else str(pair.get("terminal_outcome"))
            for pair in terminal if pair.get("terminal_outcome")
        })
        jury1_outcomes = sorted({
            str(pair.get("jury1_outcome"))
            for pair in pairs
            if pair.get("status") == "accepted"
            and pair.get("terminal_cause") == "jury2_accepted"
            and pair.get("winner_call_id")
            and pair.get("jury1_outcome")
        })
        result = ", ".join([f"Jury1: {outcome}" for outcome in jury1_outcomes]
                           + [outcome for outcome in outcomes if outcome not in jury1_outcomes])
        row = {
            "ref_id": ref_id,
            "ref_number": source_number,
            "title": source_display_title(
                parsed, ref_number=source_number, ref_id=ref_id,
            ),
            "phase": phase,
            "status": status,
            "verification_in_progress": any(pair.get("in_progress") is True for pair in open_pairs),
            "verification_pending": bool(open_pairs),
            "verification_closed_pairs": len(terminal),
            "availability": fetched.get("tier") or "none",
            "risk_signal": guided.risk_label if guided is not None else "",
            "risk_tooltip": guided.risk_tooltip if guided is not None else "",
            "review_labels": guided.review_label if guided is not None else "",
            "review_tooltip": guided.review_tooltip if guided is not None else "",
            "parse_review_pending": ref_id in parse_review_refs,
            "resolve_status": resolved.get("status"),
            "bibliographic_verdict": shown_verdict(
                resolved, reference=parsed, concern=reference.get("bibliographic_concern"),
                review_labels=reference.get("bibliographic_review_labels") or (),
            ),
            "fetch_task_pending": bool(fetched.get("pending_tasks")),
            "text_availability": fetched.get("current_text_availability"),
            "result": result,
            "partial_names": partial_outcome_names(pairs),
        }
        if include_details:
            row["details"] = {
                "parsed": parsed,
                "resolved": resolved,
                "fetch": fetched,
                "verification_pairs": pairs,
            }
        else:
            row["outcomes"] = outcomes
            row["jury1_outcomes"] = jury1_outcomes
            row["technical_errors"] = any(
                pair.get("terminal_cause") in {"jury1_technical", "jury2_technical"}
                for pair in pairs
            )
        rows.append(row)
    return rows


def _history_rows(runs_root: Path) -> list[dict[str, Any]]:
    rows = []
    for summary in discover_run_summaries(str(runs_root)):
        if not summary.get("available"):
            rows.append({
                **summary,
                "paper": Path(summary["run_dir"]).name,
            })
            continue
        rows.append({
            **summary,
            "paper": (summary.get("input") or {}).get("label") or summary["run_id"],
        })
    return rows


def _history_brief_row(brief: dict[str, Any]) -> dict[str, Any]:
    return {
        **brief,
        "paper": (brief.get("input") or {}).get("label")
        or brief.get("run_id")
        or Path(str(brief["run_dir"])).name,
        "summary_pending": brief.get("available") is True,
    }


def _history_brief_rows(runs_root: Path) -> list[dict[str, Any]]:
    return [_history_brief_row(brief) for brief in discover_run_briefs(str(runs_root))]


def _history_page_rows(
    runs_root: Path, *, offset: int, limit: int,
) -> dict[str, Any]:
    page = load_history_page(str(runs_root), offset=offset, limit=limit)
    rows = [_history_brief_row(brief) for brief in page["rows"]]
    return {**page, "rows": rows}


def _cache_page_rows(
    run_dir: str | None, environ: dict[str, str], *, offset: int, limit: int,
    query: str = "", tier: str = "",
) -> dict[str, Any]:
    page = load_cache_page(
        run_dir, environ=environ, offset=offset, limit=limit,
        query=query, tier=tier,
    )
    rows = [
        {
            **item,
            "tier": item.get("availability") or "none",
            "updated_at": max(
                (
                    str(content.get("updated_at") or "")
                    for content in item.get("contents") or ()
                ),
                default="",
            ),
        }
        for item in page["rows"]
    ]
    return {**page, "rows": rows}


def _history_detail_row(run_dir: str) -> dict[str, Any]:
    summary = load_run_summary(run_dir)
    return {
        **summary,
        "paper": (summary.get("input") or {}).get("label")
        or summary.get("run_id")
        or Path(run_dir).name,
    }


def _capture_owned_driver_session(run_dir: str, pid: int) -> tuple[str, int, str] | None:
    """Capture a running GUI-owned driver's exact durable identity."""
    if not run_dir or pid <= 0:
        return None
    host = socket.gethostname()
    repo = RunRepository.open_readonly(run_dir)
    try:
        session = repo.get_active_session()
        if session is None or session.pid != pid or session.host != host:
            return None
        return session.session_id, pid, host
    finally:
        repo.close()


def _mark_exited_owned_driver_interrupted(
    run_dir: str, identity: tuple[str, int, str],
) -> bool:
    """Call only after the GUI confirms its captured QProcess has exited."""
    session_id, pid, host = identity
    repo = RunRepository.open(run_dir)
    try:
        return repo.mark_exited_driver_interrupted(session_id=session_id, pid=pid, host=host)
    finally:
        repo.close()


def _delete_history_rows(
    runs_root: Path,
    rows: list[dict[str, Any]],
    *,
    protected_run_dir: str | None = None,
) -> None:
    """Delete only inactive direct-child historical run directories.

    The GUI confirmation is deliberately not trusted as an authority boundary:
    each requested path is re-derived against the current run inventory before
    the irreversible deletion takes place.
    """
    root = runs_root.resolve()
    protected = Path(protected_run_dir).resolve() if protected_run_dir else None
    current = {
        str(Path(str(summary.get("run_dir") or "")).resolve()): summary
        for summary in discover_run_briefs(str(root))
        if summary.get("run_dir")
    }
    targets: list[Path] = []
    seen: set[Path] = set()
    for row in rows:
        run_dir = str(row.get("run_dir") or "")
        if not run_dir:
            raise ValueError("a selected historical run has no run directory")
        candidate = Path(run_dir).resolve()
        summary = current.get(str(candidate))
        protected_active = bool(
            candidate == protected
            and isinstance(summary, dict)
            and summary.get("run_status") == "active"
        )
        if (
            candidate == root
            or candidate.parent != root
            or not candidate.is_dir()
        ):
            raise ValueError("selected run is not a direct run directory")
        if protected_active:
            raise ValueError("selected run is still active in the desktop")
        if candidate in seen:
            continue
        if (
            summary is None
            or summary.get("run_status") == "active"
        ):
            raise ValueError("selected run is no longer an inactive historical run")
        seen.add(candidate)
        targets.append(candidate)
    for target in targets:
        shutil.rmtree(target)


def _cache_rows(run_dir: str | None, environ: dict[str, str]) -> list[dict[str, Any]]:
    inventory = load_cache_inventory(run_dir, environ=environ)
    return [
        {
            **item,
            "tier": item.get("availability") or "none",
            "updated_at": max(
                (
                    str(content.get("updated_at") or "")
                    for content in item.get("contents") or ()
                ),
                default="",
            ),
        }
        for item in inventory.get("items") or ()
    ]


def _maintenance_run(runs_root: Path) -> str:
    for row in discover_run_briefs(str(runs_root)):
        if row.get("available") and row.get("run_status") != "active":
            return str(row["run_dir"])
    raise RuntimeError(
        "cache maintenance requires at least one inactive run for its audit boundary"
    )


def _docs_library(root: Path, language: str) -> dict[str, str]:
    """Load the selected-language desktop guide and privacy page."""
    if language not in {"en", "it"}:
        raise ValueError(f"unsupported documentation language: {language!r}")
    docs_root = root / "docs"
    desktop_guide = docs_root / "user" / language
    documents: dict[str, str] = {}
    guide_names = (
        "README.md",
        "01-quickstart.md",
        "02-analysis.md",
        "03-settings.md",
        "04-reviews-and-sources.md",
        "05-results-and-history.md",
        "06-library-and-cache.md",
        "07-capabilities-and-limits.md",
        "08-troubleshooting.md",
    )
    privacy_name = "privacy-it.md" if language == "it" else "privacy.md"
    document_paths = {name: desktop_guide / name for name in guide_names}
    document_paths[privacy_name] = docs_root / "legal" / language / "privacy.md"
    for key, path in document_paths.items():
        try:
            documents[key] = path.read_text(encoding="utf-8")
        except OSError:
            continue
    notice_document = _third_party_notice_document(root)
    if notice_document:
        documents["Third-party notices.md"] = notice_document
    return documents


def _third_party_notice_document(root: Path) -> str | None:
    """Summarize the bundled notice index and point to its full local files."""
    candidates: list[Path] = []
    if is_frozen():
        executable_dir = Path(sys.executable).resolve().parent
        for parent in (executable_dir, *list(executable_dir.parents)[:4]):
            candidates.append(parent / "THIRD-PARTY-NOTICES")
    candidates.append(root / "THIRD-PARTY-NOTICES")

    notice_dir = next(
        (path for path in dict.fromkeys(candidates) if (path / "index.json").is_file()),
        None,
    )
    if notice_dir is None:
        return None
    try:
        inventory = json.loads((notice_dir / "index.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(inventory, list):
        return None

    rows = []
    for item in inventory:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        name = str(item["name"]).replace("|", "\\|")
        version = str(item.get("version") or "").replace("|", "\\|")
        license_name = str(item.get("license") or "See included notice files")
        license_name = license_name.replace("|", "\\|").replace("\n", " ")
        rows.append(f"| {name} | {version} | {license_name} |")

    if not rows:
        return None
    relative_location = "THIRD-PARTY-NOTICES/"
    return "\n".join((
        "# Third-party notices",
        "",
        "Callimachus includes third-party components with their own license terms. "
        "The full license and notice texts are kept outside the application window "
        "so this page stays quick to open.",
        "",
        f"Open `{relative_location}` and its `index.json` for each component's "
        "version and notice-file path. The notice files are in the component's "
        "subfolder.",
        "",
        "| Component | Version | License metadata |",
        "| --- | --- | --- |",
        *rows,
        "",
        "This inventory is informational and is not a legal opinion.",
    ))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=("it", "en"), default=None)
    parser.add_argument("--runs-root", default=None)
    args = parser.parse_args(argv)
    root = _root()
    state_root = user_data_root(source_root=root)
    runs_root = Path(args.runs_root or state_root / "runs").resolve()
    env_path = environment_file(source_root=root)
    template_path = settings_template_file(source_root=root)
    template_names = frozenset(_dotenv_values(template_path))
    run_environment_defaults = gui_engine_defaults(template_path)
    gui_replaced_environment_names: set[str] = set()
    if is_frozen():
        try:
            state_root.mkdir(parents=True, exist_ok=True)
            runs_root.mkdir(parents=True, exist_ok=True)
        except OSError:
            show_startup_error(
                "Callimachus could not create its per-user data folder. "
                "Check your account's folder permissions and try again."
            )
            return 2
    def gui_process_environment() -> dict[str, str]:
        values = process_environment_without_dotenv()
        for name in gui_replaced_environment_names:
            values.pop(name, None)
        return values

    def environment() -> dict[str, str]:
        values = effective_environment(
            env_path=env_path, environ=gui_process_environment(),
        )
        values.update(run_environment_defaults)
        return values

    def local_catalog_environment() -> dict[str, str]:
        """Resolve only the non-secret setting used to locate the local store."""
        state_dir = "CITATION_VERIFIER_STATE_DIR"
        values = {
            state_dir: value
            for name, value in _dotenv_values(env_path).items()
            if name == state_dir
        }
        process = gui_process_environment()
        if state_dir in process:
            values[state_dir] = process[state_dir]
        if state_dir in run_environment_defaults:
            values[state_dir] = run_environment_defaults[state_dir]
        values.setdefault(state_dir, "")
        return values

    def source_service_check_callback(
        name: str, updates: dict[str, object],
    ) -> dict[str, object]:
        return check_source_service_key(
            name, updates, environ=environment(),
        )

    def save_settings(updates: dict[str, str]) -> Path:
        updates = {
            name: value.strip(" \t\r\n") if name in SOURCE_SERVICE_KEY_NAMES else value
            for name, value in updates.items()
        }
        external = gui_process_environment()
        shadowed = sorted(name for name in updates if name in external)
        if shadowed:
            raise ValueError(
                "These settings are controlled by the process environment: "
                + ", ".join(shadowed)
                + ". Remove those overrides before editing them here."
            )
        if is_frozen():
            secret_updates = {
                name: value for name, value in updates.items()
                if is_secret_setting(name)
            }
            nonsecret_updates = {
                name: value for name, value in updates.items()
                if not is_secret_setting(name)
            }
            secret_names = secret_names_from_template(template_path)
            secret_names.update(secret_names_in_file(env_path))
            with update_secret_values(secret_updates):
                saved_path = write_env_updates(
                    env_path,
                    {
                        **nonsecret_updates,
                        **{name: "" for name in secret_names},
                    },
                    template_path=template_path,
                )
        else:
            saved_path = write_env_updates(
                env_path, updates, template_path=template_path,
            )
        refresh_loaded_environment(updates)
        load_environment_file(env_path)
        return Path(saved_path)

    settings_loader = lambda: load_gui_settings_inventory(
        env_path=env_path,
        template_path=template_path,
        environ=gui_process_environment(),
    )

    def settings_transfer_callback(
        action: str, payload: dict[str, object],
    ) -> dict[str, object]:
        result = transfer_settings(
            action,
            payload,
            env_path=env_path,
            template_path=template_path,
            inventory_loader=settings_loader,
            environment_loader=environment,
        )
        if result.get("ok") and action in {"import", "reset"}:
            names = result.get("environment_names")
            if isinstance(names, list):
                gui_replaced_environment_names.update(
                    name for name in names if isinstance(name, str)
                )
                if is_frozen():
                    clear_loaded_environment(
                        name for name in names if isinstance(name, str)
                    )
            refresh_loaded_environment(
                environment() if is_frozen() else _dotenv_values(env_path)
            )
            load_environment_file(env_path)
        return result

    try:
        from core.gui.desktop import (
            _load_language_preference,
            _load_settings_environment_preferences,
            read_llm_role_preferences,
            run_desktop,
        )
    except ModuleNotFoundError as exc:
        if exc.name == "PySide6":
            if is_frozen():
                show_startup_error(
                    "The desktop interface is missing from this Callimachus release. "
                    "Repair or reinstall the current release and try again."
                )
                return 2
            parser.error(
                "PySide6 is required; install requirements-gui.txt and retry"
            )
        raise

    gui_replaced_environment_names.update(
        name for name in _load_settings_environment_preferences()
        if name in template_names
    )

    current_run: dict[str, str | None] = {"value": None}

    def library_store_recovery_callback(
        action: str, *, expected=None, destination_parent=None,
    ):
        from core.app.library_recovery import (
            inspect_library_store, recover_legacy_library_store,
        )

        values = environment()
        anchor = _cache_anchor(runs_root, current_run["value"])
        if action == "inspect":
            return inspect_library_store(anchor, environ=values)
        return recover_legacy_library_store(
            anchor, action, environ=values, expected=expected,
            destination_parent=destination_parent,
        )

    def llm_available() -> bool:
        current_environment = environment()
        return bool(
            preview_verify_configuration(
                current_environment,
                jury2_level=str(
                    current_environment.get(
                        "CITATION_VERIFIER_VERIFY_JURY2_LEVEL", "medium"
                    )
                ),
            ).get("available")
        )

    def snapshot_loader(run_dir: str) -> dict[str, Any]:
        current_run["value"] = run_dir
        snapshot = load_run_snapshot(run_dir, include_fetch_attempts=False)
        rows = _reference_rows(snapshot, include_details=False)
        return {
            **{
                key: value for key, value in snapshot.items()
                if key not in {"source_inventory", "verification_pairs", "verification_rows"}
            },
            "fetch_paused": (
                snapshot.get("fetch_paused")
                or (
                    snapshot.get("phase") == "fetch"
                    and snapshot.get("action_required")
                )
            ),
            "references": rows,
            "llm_available": llm_available(),
        }

    def overview_loader(run_dir: str) -> dict[str, Any]:
        current_run["value"] = run_dir
        return {
            **load_run_overview(run_dir),
            "llm_available": llm_available(),
        }

    def source_page_loader(run_dir: str, offset: int, limit: int) -> dict[str, Any]:
        page = load_source_page(run_dir, offset=offset, limit=limit)
        return {
            "total": page["total"],
            "references": _reference_rows(
                page, include_details=False, appearance_offset=offset,
            ),
        }

    def command_builder(paper: str, mode: str, level: str) -> dict[str, Any]:
        run_dir = _new_run_dir(runs_root, paper)
        preview = preview_verify_configuration(environment(), jury2_level=level)
        command = application_argv(
            "--input",
            paper,
            "--run",
            str(run_dir),
            "--accuracy",
            mode,
            "--proceed",
            source_root=root,
        )
        if not preview.get("available"):
            command.append("--references-only")
        return {
            "command": command,
            "run_dir": str(run_dir),
            "environment": {
                "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": level,
            },
        }

    def resume_builder(run_dir: str) -> list[str] | dict[str, Any]:
        snapshot = load_run_brief(run_dir)
        if snapshot.get("run_status") == "completed":
            raise ValueError("a completed run cannot be resumed; use History to start an explicit new run")
        return application_argv(
            "--run",
            run_dir,
            "--resume",
            "--proceed",
            source_root=root,
        )

    def correction_target(run_dir: str, ref_id: str) -> dict[str, Any]:
        repo = RunRepository.open_readonly(run_dir)
        try:
            run = repo.get_run()
            return {**repo.source_correction_target(ref_id),
                    "run_id": run.run_id, "run_status": run.status}
        finally:
            repo.close()

    def correction_command(run_dir: str, completed: bool) -> dict[str, Any]:
        # The run may have finished while its correction editor was open.
        completed = completed or load_run_brief(run_dir).get("run_status") == "completed"
        if completed:
            child = _new_run_dir(runs_root, f"{Path(run_dir).name}-source-revision")
            command = application_argv(
                "--run", str(child), "--fork-completed-source-correction", run_dir,
                "--proceed", source_root=root,
            )
            return {"command": command, "run_dir": str(child), "environment": {}}
        command = list(resume_builder(run_dir))
        command.append("--await-source-correction")
        return {"command": command, "run_dir": run_dir, "environment": {}}

    def correction_receipt(run_dir: str, parent_run_id: str, request: Mapping[str, Any]) -> dict[str, Any] | None:
        from core.app.source_corrections.receipts import read_source_correction_receipt
        return read_source_correction_receipt(run_dir, parent_run_id, request, environment=environment())

    def skip_manual_tasks(run_dir: str) -> int:
        """Apply only explicit negative manual decisions selected in the GUI."""
        repo = RunRepository.open_readonly(run_dir)
        try:
            pending = repo.list_pending_tasks()
        finally:
            repo.close()
        manual = [
            task for task in pending
            if task.task_kind in {"fetch", "browser_challenge", "source_identity_attestation"}
        ]
        unsupported = sorted(
            task.task_id for task in pending
            if task.task_kind not in {
                "fetch", "browser_challenge", "source_identity_attestation", "claim_evidence",
                "web_research",
            }
        )
        if unsupported:
            raise ValueError(
                "automatic manual-task skip cannot handle these tasks: "
                + ", ".join(unsupported)
            )
        ocr_count = pending_ocr_count(run_dir) if not manual else 0
        if not manual and not ocr_count:
            return 0
        from core.app.commands.tasks import cmd_guided_proceed, cmd_skip_identity

        args = argparse.Namespace(
            run=run_dir,
            agent_identity=None,
            debug_override_artifact_integrity=False,
            debug_override_reason=None,
            reason=(
                "Operator selected automatic completion in the desktop GUI; "
                "source identity was not manually reviewed and remains unverified."
            ),
        )
        try:
            if ocr_count or any(task.task_kind in {"fetch", "browser_challenge"} for task in manual):
                cmd_guided_proceed(args)
            if any(task.task_kind == "source_identity_attestation" for task in manual):
                cmd_skip_identity(args)
        except SystemExit as exc:
            raise ValueError(str(exc) or "manual-task skip was refused") from exc
        return len(manual) + ocr_count

    def report_command(row: dict[str, Any]) -> list[str]:
        if row.get("preview_unverified") is True:
            return application_argv(
                "report-html",
                "--run",
                str(row["run_dir"]),
                "--preview-unverified",
                source_root=root,
            )
        return application_argv(
            "report",
            "--run",
            str(row["run_dir"]),
            source_root=root,
        )

    def verify_fork_options() -> list[dict[str, object]]:
        current_environment = environment()
        return available_verify_backend_options(
            current_environment,
            jury2_level=str(
                current_environment.get("CITATION_VERIFIER_VERIFY_JURY2_LEVEL")
                or "medium"
            ),
        )

    def jury_catalog_preview(
        catalogs: Mapping[str, Mapping[str, Any]],
        selected: Mapping[str, Sequence[str]],
        level: str | None = None,
    ) -> dict[str, object]:
        values = environment()
        if level is None:
            level = str(values.get("CITATION_VERIFIER_VERIFY_JURY2_LEVEL") or "medium")
        try:
            remembered = read_llm_role_preferences()
        except (ModuleNotFoundError, ValueError):
            remembered = None
        return catalog_verify_preview(
            values, catalogs, selected, jury2_level=level,
            remembered_selectors=set().union(*(remembered or {}).values()),
        )

    def verify_fork_command(
        row: dict[str, Any],
        selected_roles: Mapping[str, Sequence[str]],
        catalogs: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any]:
        preview = jury_catalog_preview(catalogs, selected_roles)
        if not preview.get("available"):
            raise ValueError(
                "the selected Verify backends do not form a valid policy: "
                f"{preview.get('reason') or 'configuration unavailable'}"
            )
        overlay = dict(preview["overlay"])
        parent_run = str(row.get("run_dir") or "")
        if not parent_run:
            raise ValueError("the selected historical run has no run directory")
        label = str(row.get("paper") or row.get("run_id") or "run")
        references_only = bool(row.get("references_only"))
        run_dir = _new_run_dir(
            runs_root, f"{label}-{'fetch-verify' if references_only else 'verify'}"
        )
        return {
            "command": application_argv(
                "--run",
                str(run_dir),
                "--fork-reference-only-fetch" if references_only else "--fork-completed-verify",
                parent_run,
                "--proceed",
                source_root=root,
            ),
            "run_dir": str(run_dir),
            "environment": overlay,
        }

    def library_anchor(values: dict[str, str]) -> str:
        if str(values.get("CITATION_VERIFIER_INTEGRITY_SOCKET") or "").strip():
            return _maintenance_run(runs_root)
        return _cache_anchor(runs_root, current_run["value"])

    def delete_cache(rows: list[dict[str, Any]]) -> dict[str, Any]:
        from core.app.library import catalog
        values = environment()
        anchor = library_anchor(values)
        identifiers = [str(row["work_id"]) for row in rows if row.get("work_id")]
        return mutate_library(anchor, lambda: catalog.delete_works(
            anchor, identifiers, environ=values), environ=values)

    def clear_cache() -> dict[str, Any]:
        from core.app.library import catalog
        values = environment()
        anchor = library_anchor(values)
        return mutate_library(anchor, lambda: catalog.delete_originals(
            anchor, environ=values), environ=values)

    def library_service(*, identify: bool = False) -> LibraryImporter:
        values = environment()
        anchor = _cache_anchor(runs_root, current_run["value"])
        references = []
        if identify:
            references = list(load_cache_inventory(anchor, environ=values).get("items") or ())
            selected = current_run["value"]
            if selected and (Path(selected) / "run.sqlite").is_file():
                from core.resolve.user_sources import identity_view

                repo = RunRepository.open_readonly(selected)
                try:
                    resolved = repo.resolve_payload_map()
                    references.extend(
                        identity_view(ref, resolved.get(ref.get("id")))
                        for ref in repo.effective_parse_payload().get("references", [])
                    )
                finally:
                    repo.close()
        return LibraryImporter(anchor, values, references=references)

    def import_library(
        paths: list[str],
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[dict[str, Any]]:
        return library_service(identify=True).inspect(
            paths, progress_callback=progress_callback
        )

    def save_library(
        rows: list[dict[str, Any]],
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[dict[str, Any]]:
        # Standalone catalogue imports have no run to mutate. When a worker
        # authority is configured, coordinate its shared-store boundary using
        # the same inactive-run mechanism as cache maintenance.
        from core.app.cache_maintenance import _environment_gate, give_up_transition

        values = environment()
        gate = None
        lease = None
        run_dir = None
        if str(values.get("CITATION_VERIFIER_INTEGRITY_SOCKET") or "").strip():
            run_dir = _maintenance_run(runs_root)
            gate = _environment_gate(run_dir, environ=values)
            lease = gate.begin_pipeline_transition(
                run_dir, checkpoint_kind="external_input", mutates_content_store=True,
            )
        try:
            result = library_service().save(rows, progress_callback=progress_callback)
            if gate is not None:
                gate.commit_pipeline_transition(run_dir, lease)
        except BaseException:
            if gate is not None:
                give_up_transition(gate, run_dir, lease, reason="library save did not complete")
            raise
        return result

    def review_library_identity(
        row: dict[str, Any],
        scheme: str = "",
        identifier: str = "",
    ) -> dict[str, Any]:
        request = dict(row)
        operator_attested = request.pop("_operator_attested", False)
        return library_service().review_identity(
            request, scheme, identifier, operator_attested=operator_attested,
        )

    def transfer_library(
        action: str, path: str, work_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        from core.app.library import backup as library_backup, bibliography
        from core.app.cache_maintenance import _environment_gate, give_up_transition

        anchor = _cache_anchor(runs_root, current_run["value"])
        if action == "bibliography_export":
            selection = {} if work_ids is None else {"work_ids": list(work_ids)}
            return bibliography.export_file(
                path, anchor, environ=local_catalog_environment(), **selection,
            )
        values = environment()
        if action == "folder":
            from core.fetch.storage.content_store import user_library_dir
            folder = user_library_dir(anchor, environ=values)
            Path(folder).mkdir(parents=True, exist_ok=True)
            return {"path": str(folder)}
        if action == "bibliography_import":
            from core.app.cache_maintenance import _inactive_run_required
            maintenance = library_anchor(values)
            bibliography_gate = None
            bibliography_lease = None

            def begin_bibliography() -> None:
                nonlocal bibliography_gate, bibliography_lease
                if (Path(maintenance) / "run.sqlite").is_file():
                    _inactive_run_required(maintenance)
                bibliography_gate = _environment_gate(maintenance, environ=values)
                if bibliography_gate is not None:
                    bibliography_lease = bibliography_gate.begin_pipeline_transition(
                        maintenance, checkpoint_kind="external_input", mutates_content_store=True,
                    )

            def finish_bibliography() -> None:
                if bibliography_gate is not None:
                    bibliography_gate.commit_pipeline_transition(maintenance, bibliography_lease)

            try:
                return bibliography.import_file(path, anchor, environ=values,
                    before_mutation=begin_bibliography, after_mutation=finish_bibliography)
            except BaseException:
                if bibliography_lease is not None:
                    give_up_transition(bibliography_gate, maintenance, bibliography_lease,
                                       reason="bibliography import did not complete")
                raise
        if action == "export":
            return library_backup.export_library(path, run_dir=anchor, environ=values)
        if action != "import":
            raise ValueError("unsupported library transfer action")
        gate = None
        lease = None
        run_dir = None

        def begin_restore() -> None:
            nonlocal gate, lease, run_dir
            if str(values.get("CITATION_VERIFIER_INTEGRITY_SOCKET") or "").strip():
                run_dir = _maintenance_run(runs_root)
                gate = _environment_gate(run_dir, environ=values)
                lease = gate.begin_pipeline_transition(
                    run_dir, checkpoint_kind="external_input", mutates_content_store=True,
                )

        # Validate and stage the entire archive before opening an integrity
        # transition. Once mutation starts, leave interruptions recoverable.
        try:
            result = library_backup.import_library(
                path, run_dir=anchor, environ=values, before_mutation=begin_restore,
            )
            if gate is not None:
                gate.commit_pipeline_transition(run_dir, lease)
        except BaseException:
            if lease is not None:
                give_up_transition(gate, run_dir, lease, reason="library import did not complete")
            raise
        return result

    def generate_signing_key(*, regenerate: bool = False) -> dict[str, object]:
        """Create or retain a protected key; regenerate only after explicit confirmation."""
        if is_frozen():
            name = "CITATION_VERIFIER_SIGNING_KEY"
            if name in gui_process_environment():
                if regenerate:
                    raise RuntimeError(
                        "The signing key is controlled by the process environment "
                        "and cannot be regenerated here."
                    )
                return {"path": "", "created": False, "storage": "environment"}
            existing = load_secret_values({name}).get(name)
            if existing and not regenerate:
                return {"path": "", "created": False, "storage": "keyring"}
            save_settings({name: secrets.token_hex(32)})
            return {
                "path": "", "created": True, "storage": "keyring",
                "regenerated": bool(existing),
            }

        configured_path = environment().get("CITATION_VERIFIER_SIGNING_KEY_FILE")
        requested_path = str(configured_path or default_key_path())
        existed = Path(requested_path).exists()
        key_path = generate_key(requested_path, overwrite=regenerate)
        if "CITATION_VERIFIER_SIGNING_KEY_FILE" not in gui_process_environment():
            save_settings({"CITATION_VERIFIER_SIGNING_KEY_FILE": key_path})
        if regenerate:
            return {
                "path": key_path, "created": True, "regenerated": existed,
            }
        return {"path": key_path, "created": not existed}

    from core.app.settings.credentials import (
        macos_credential_recovery_state, recover_macos_credentials,
    )

    def recover_saved_credentials():
        result = recover_macos_credentials()
        load_environment_file(env_path)
        return result

    def cli_setup_factory(provider: str, model: str, updates: dict[str, str]):
        from core.app.providers.cli_setup import create_session
        return create_session(
            provider, model, updates, environ=environment(),
        )

    set_signing_environment_provider(environment)
    try:
        effective_language = args.language or _load_language_preference() or "en"
        return run_desktop(
            language=effective_language,
            command_builder=command_builder,
            resume_command_builder=resume_builder,
            snapshot_loader=snapshot_loader,
            stop_session_capture=_capture_owned_driver_session,
            stop_session_finalize=_mark_exited_owned_driver_interrupted,
            run_driver_loader=driver_in_charge,
            run_driver_closer=close_driver,
            overview_loader=overview_loader,
            source_page_loader=source_page_loader,
            latest_loader=lambda: load_latest_run_hint(str(runs_root)),
            latest_resume_loader=lambda: load_latest_run_brief(str(runs_root)),
            source_detail_loader=load_source_detail,
            source_correction_target_loader=correction_target,
            source_correction_command_builder=correction_command,
            source_correction_receipt_loader=correction_receipt,
            claim_results_loader=load_claim_results,
            history_loader=lambda: _history_rows(runs_root),
            history_brief_loader=lambda: _history_brief_rows(runs_root),
            history_page_loader=lambda offset, limit: _history_page_rows(
                runs_root, offset=offset, limit=limit,
            ),
            history_detail_loader=_history_detail_row,
            cache_loader=lambda: _cache_rows(
                _cache_anchor(runs_root, current_run["value"]), local_catalog_environment()
            ),
            cache_page_loader=lambda offset, limit, query="", tier="": _cache_page_rows(
                _cache_anchor(runs_root, current_run["value"]), local_catalog_environment(),
                offset=offset, limit=limit, query=query, tier=tier,
            ),
            settings_loader=settings_loader,
            credential_recovery_state_loader=macos_credential_recovery_state,
            credential_recovery_callback=recover_saved_credentials,
            source_contact_loader=lambda: source_contact_state(environment()),
            source_service_check_callback=source_service_check_callback,
            run_environment_defaults=run_environment_defaults,
            verify_preview_loader=lambda level: preview_verify_configuration(
                environment(), jury2_level=level
            ),
            verify_candidates_loader=lambda: discover_verify_backend_options(environment()),
            verify_selection_preview_loader=lambda selected, level: selected_verify_environment(
                environment(), selected, jury2_level=level
            ),
            llm_preflight_loader=lambda: discover_local_providers(environment()),
            jury_startup_callback=lambda delta: check_verify_startup(
                {**environment(), **delta}
            ),
            provider_check_callback=lambda provider, updates: check_provider(
                provider, {**environment(), **updates}
            ),
            cli_setup_factory=cli_setup_factory,
            verify_catalog_preview_loader=jury_catalog_preview,
            settings_saver=save_settings,
            settings_transfer_callback=settings_transfer_callback,
            signing_key_generator=generate_signing_key,
            docs_loader=lambda: _docs_library(root, effective_language),
            report_callback=report_command,
            export_report_callback=_export_desktop_report,
            skip_manual_callback=skip_manual_tasks,
            ocr_pending_count_loader=pending_ocr_count,
            verify_fork_options_loader=verify_fork_options,
            verify_fork_command_builder=verify_fork_command,
            delete_cache_callback=delete_cache,
            clear_cache_callback=clear_cache,
            clear_temporary_copies_callback=lambda: clear_temporary_copies(
                library_anchor(environment()), environ=environment()),
            library_import_callback=import_library,
            library_save_callback=save_library,
            library_identity_callback=review_library_identity,
            library_pending_loader=lambda: library_service().pending_rows(),
            library_transfer_callback=transfer_library,
            library_store_recovery_callback=library_store_recovery_callback,
            delete_history_callback=lambda rows: _delete_history_rows(
                runs_root,
                list(rows),
                protected_run_dir=current_run["value"],
            ),
        )
    except ModuleNotFoundError as exc:
        if exc.name == "PySide6":
            parser.error(
                "PySide6 is required; install requirements-gui.txt and retry"
            )
        raise
    finally:
        set_signing_environment_provider(None)


if __name__ == "__main__":
    raise SystemExit(main())
