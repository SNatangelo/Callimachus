#!/usr/bin/env python3
# core/app/run.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Callimachus pipeline runtime driver."""
from __future__ import annotations

import _thread
import atexit
import concurrent.futures
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from core.app.runtime_paths import (
    application_argv,
    environment_file,
    is_frozen,
    load_environment_file,
    read_build_metadata,
    resource_root,
    show_startup_error,
    user_data_root,
)
from core.app.settings.credentials import CredentialStoreError
from core.invocation import run_command

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


_ACTIVE_RUN_DIR: str | None = None
_ACTIVE_DRIVER_SESSION: tuple[str, str] | None = None
_ACTIVE_HEARTBEAT_STOP: threading.Event | None = None
_SOURCE_CORRECTION_INBOX = None
_DESKTOP_CONTROL_KEY: str | None = None


def _record_network_permission(event: dict) -> None:
    """Record an operator decision before an exceptional network connection."""
    if not _ACTIVE_RUN_DIR:
        raise RuntimeError("network permission requires an active run")
    from core.infra.db import RunRepository
    repo = RunRepository.open(_ACTIVE_RUN_DIR)
    try:
        session_id = _ACTIVE_DRIVER_SESSION[1] if _ACTIVE_DRIVER_SESSION else None
        repo.append_network_permission(event, session_id=session_id)
    finally:
        repo.close()


def _desktop_control_reader(stream, interrupt=_thread.interrupt_main, *, key=None, inbox=None) -> None:
    """Accept authenticated network decisions and the desktop's explicit STOP."""
    from core.fetch.transport import network_consent
    while True:
        try:
            line = stream.readline()
        except (OSError, ValueError):
            network_consent.cancel_pending()
            return
        if not line:
            network_consent.cancel_pending()
            return
        if line.rstrip("\r\n") == "STOP":
            network_consent.cancel_pending()
            interrupt()
            return
        if key and inbox is not None:
            payload = network_consent.decode_message(key, line)
            if isinstance(payload, dict) and payload.get("type") == "source_correction_part":
                inbox.accept(payload)
                continue
        network_consent.handle_control_line(line)


def _start_desktop_control_reader() -> None:
    """Enable the one-shot control pipe only for the opt-in desktop child."""
    global _SOURCE_CORRECTION_INBOX, _DESKTOP_CONTROL_KEY
    from core.fetch.transport import network_consent
    from core.app.source_corrections.control import SourceCorrectionInbox
    key = os.environ.pop(network_consent.CONTROL_ENV, "")
    if os.environ.pop("CALLIMACHUS_DESKTOP_CONTROL", "") != "1":
        return
    stream = getattr(sys, "stdin", None)
    if stream is None:
        return
    _DESKTOP_CONTROL_KEY = key
    _SOURCE_CORRECTION_INBOX = SourceCorrectionInbox()
    network_consent.configure(key, getattr(sys, "stderr", None), _record_network_permission)
    threading.Thread(
        target=_desktop_control_reader, args=(stream,), daemon=True,
        kwargs={"key": key, "inbox": _SOURCE_CORRECTION_INBOX},
        name="callimachus-desktop-control",
    ).start()


def _resume_paused_run(
    st: dict,
    *,
    agent_identity: str | None = None,
    resume_runner=subprocess.run,
) -> int:
    root = resource_root()
    command = application_argv(
        "--run", st["run_dir"], "--resume", source_root=root,
    )
    if agent_identity is not None:
        command.extend(("--agent-identity", agent_identity))
    runner_options = {"check": False}
    if is_frozen():
        runner_options["cwd"] = str(user_data_root())
    completed = resume_runner(command, **runner_options)
    return completed.returncode


def _cleanup_interrupted_driver() -> None:
    """Release the active session if Ctrl+C arrives outside the driver finally."""
    global _ACTIVE_DRIVER_SESSION, _ACTIVE_HEARTBEAT_STOP
    if _ACTIVE_HEARTBEAT_STOP is not None:
        try:
            _ACTIVE_HEARTBEAT_STOP.set()
        except BaseException:
            pass
        _ACTIVE_HEARTBEAT_STOP = None
    if _ACTIVE_DRIVER_SESSION is not None:
        run_dir, session_id = _ACTIVE_DRIVER_SESSION
        try:
            _end_driver_session(run_dir, session_id, status="interrupted")
        except BaseException:
            pass
        _ACTIVE_DRIVER_SESSION = None


def _load_dotenv(path: str | None = None) -> None:
    """Load source dotenv or frozen settings without Verify side effects."""
    try:
        if is_frozen():
            # Installed builds have one fresh settings file and never inspect a
            # legacy bundled or user .env for fallback or conversion.
            path = str(environment_file())
        elif path is None:
            root = resource_root()
            configured_data_root = os.environ.get("CALLIMACHUS_DATA_DIR", "").strip()
            directories = (
                (user_data_root(),)
                if configured_data_root
                else (root / "core" / "verify", root / "core", root)
            )
            for directory in directories:
                for name in (".env", ".env.local"):
                    candidate = directory / name
                    if candidate.is_file():
                        path = str(candidate)
                        break
                if path is not None:
                    break
        if path is None:
            return
        load_environment_file(path)
    except CredentialStoreError as exc:
        if is_frozen():
            show_startup_error(str(exc))
            raise SystemExit(2) from None
        raise
    except Exception:
        pass


# Load the current settings at import time so all startup checks see the values.
_load_dotenv()

if __package__:
    from core.fetch.storage import content_store
    from core.fetch.diagnostics import fetch_audit as _fetch_audit
    from core.app import pipeline as _pipeline
    from core.parse import parse_manuscript
    from core.resolve import service as _resolve
    from core.parse.extract import extract_text
    from core.fetch.extraction.pdf import check_deps as _check_pdf_deps
    from core.verify import verify_run
    from core.resolve import sources as _sources
    from core.infra.db import RunRepository
    from core.fetch import service as _fetch
    from core.fetch.fallbacks import fetch_modes as _fetch_modes
    from core.fetch.storage.fetch_store import origin_for_method
    from core.infra import startup_preflight as _startup_preflight
    from core.style import detect as _style_detect
    from core.fetch.transport.http_headers import (
        DEFAULT_HTTP_PROFILE,
        ENV_HTTP_PROFILE,
        HTTP_PROFILE_CHOICES,
    )
    from core.infra.integrity import signing as _signing
    from core.infra import perf as _perf
else:  # direct execution
    import content_store
    import fetch_audit as _fetch_audit
    import pipeline as _pipeline
    import parse_manuscript
    import resolve as _resolve
    from extract import extract_text
    from pdf import check_deps as _check_pdf_deps
    import sources as _sources
    import verify_run
    from db import RunRepository
    import fetch as _fetch
    import fetch_modes as _fetch_modes
    from fetch_store import origin_for_method
    import startup_preflight as _startup_preflight
    from style import detect as _style_detect
    from http_headers import (
        DEFAULT_HTTP_PROFILE,
        ENV_HTTP_PROFILE,
        HTTP_PROFILE_CHOICES,
    )
    import signing as _signing
    import perf as _perf

from core.app.runtime.settings import (
    _MODEL_SUGGESTIONS, ACCURACY_CHOICES, ACTION_REQUIRED, CHALLENGE_MODE_CHOICES,
    DEFAULT_ACCURACY, DEFAULT_CHALLENGE_MODE, DEFAULT_FETCH_WORKERS, DEFAULT_OCR_LANG,
    DRIVER_LEASE_STALE_SECONDS as _DRIVER_LEASE_STALE_SECONDS,
    ENV_ACCURACY, ENV_CHALLENGE_MODE, ENV_DEBUG_RUN, ENV_FETCH_WORKERS, ENV_GBOOKS,
    ENV_MAILTO, ENV_OCR_LANG, ENV_REPORT_HTML, ENV_RESOLVE_WORKERS, GATE_FAILED,
    PHASES, PKG_DIR, PROVIDER_RATE_LIMITED, RUN_LOCKED, RUN_TAKEN_OVER, _config_issues,
    _debug_directives_from_parse, _debug_mode_enabled, _fetch_worker_count,
    _gbooks_config_status, _model_suggestions_for, _module, _print_signing_status,
    _print_startup_check, _progress, _progress_phase, _resolve_worker_count,
)
from core.app.runtime.repository import (
    RUNTIME_SETTING_KEYS, _configure_debug_mode, _fixture_fingerprint, _fresh_start_seed,
    _load_parse_payload, _load_resolve_map, _load_run_refs, _now, _repo_mark_phase,
    _repo_open, _repo_record_resolution_trace, _repo_sync_parse, _repo_sync_resolve_result,
    _run_ref_by_id, _runtime_state_from_repo, _save_state, _sha256_file,
)
from core.app.runtime.sources import (
    ABSTRACT_FALLBACK_SCOPE, ABSTRACT_ONLY_SCOPE, ABSTRACT_SCOPES, TIER_TO_SCOPE,
    _fetch_evidence_payload, _load_manifest_payload, _load_unreadable_payload,
    _materialize_resolve_abstracts, _provide_identity_for_origin,
    _ref_has_materialized_source, _ref_has_source_tier, _register_run_source_text,
    _repair_abstract_payload, _resolve_abstract_origin, _resolve_abstract_source_ref,
    _resolve_map, _scope_for_source, _store_resolve_abstract_if_needed,
    _suppress_repair_abstract_entries,
)
from core.app.runtime.fetch_audit import _record_fetch_attempts
from core.app.runtime.resolve_failures import (
    _exception_payload, _repair_exception_result, _repair_failed_result, _resolve_exception_result,
)
from core.app.runtime.credentials import _print_phase_credential_warnings
from core.infra.credential_catalog import capture_credential_inventory
from core.app.runtime.tasks import (
    STATUS_SLOTS, _answered_tasks, _create_task, _pause, _pending_tasks, _reopen_task_with_error,
    _submit_task_answer, _task_ingest_error, _task_store_mode, _update_task, print_status, status_snapshot,
)
from core.infra.integrity import (
    DEBUG_INTEGRITY_LABEL,
    IntegrityGateError,
    IntegrityInUse,
    RunIntegrityGate,
)
from core.infra.integrity.execution_assurance import (
    derived_child_assurance,
    downgrade_after_authority_failure,
    new_assurance,
    resolve_existing,
)
from core.verify.claim_evidence import ClaimEvidenceRuntime, ConfigError, resolve_context_settings

from core.app.phases.resolve import _resolve_reference_pipeline  # noqa: E402
from core.app.phases.verify import (  # noqa: E402
    _emit_verify_tasks,
    _sync_verify_runtime_setting,
    _verify_pairs,
)
from core.app.runtime.driver_control import (  # noqa: E402,F401
    _PipelineTransition,
    _acquire_run_lock,
    _preflight_content_store,
    _rebase_parent_correction_request,
    _release_run_lock,
    _report_interruption,
)
from core.app.phases.wrappers import (  # noqa: E402,F401
    _route_reference_only_report,
    phase_fetch,
    phase_gaps,
    phase_report,
    phase_resolve,
    phase_style,
    phase_web_research,
)
from core.app.runtime.guided_launch import _maybe_run_guided_fetch  # noqa: E402,F401
from core.app.runtime.driver_loop import (  # noqa: E402,F401
    _abort_preserving_exception,
    _drive,
    _source_correction_ack,
    _source_correction_checkpoint,
)
from core.app.runtime.driver_session import (  # noqa: E402,F401
    _claim_driver_session,
    _end_driver_session,
    _ensure_resume_verification_integrity,
    _recover_unless_driver_live,
    _start_driver_heartbeat,
)
from core.app.runtime.code_identity import (  # noqa: E402,F401
    _code_identity,
    _code_revision,
    _debug_code_snapshot_identity,
)
from core.app.runtime.frozen_fetch.fork import (  # noqa: E402,F401
    _fork_completed_source_correction,
    _fork_completed_verify,
    _fork_frozen_fetch_verify,
    _fork_reference_only_fetch,
)
from core.app.runtime.main_flow import _main  # noqa: E402,F401
from core.app.runtime.run_ownership import leave_lost_run, run_is_lost  # noqa: E402

# --------------------------------------------------------------------------- #
#  Phase: parse                                                                #
# --------------------------------------------------------------------------- #

def phase_parse(st):
    from core.app.phases.parse import phase_parse as _phase_parse
    return _phase_parse(st, _progress=_progress,
                        _configure_debug_mode=_configure_debug_mode,
                        _repo_open=_repo_open, _save_state=_save_state)


# --------------------------------------------------------------------------- #
#  Phase: resolve (existence + abstract retrieval, deterministic + web)        #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
#  Phase: fetch (LLM/agent web tools — opt pause for missing full text)        #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
#  Phase: gaps + style                                                         #
# --------------------------------------------------------------------------- #


def _prepare_verify_backend(st, *, ask=input):
    """Select a per-run backend or explicitly switch to a partial report."""
    env_name = "CITATION_VERIFIER_VERIFY_BACKENDS"
    configured = (os.environ.get(env_name) or st.get("verify_backends") or "").strip()
    if configured:
        os.environ[env_name] = configured
        return "verify"

    if not _stdin_is_interactive():
        print(
            "Verify needs an LLM backend. Set CITATION_VERIFIER_VERIFY_BACKENDS "
            "and resume, or resume with --references-only for a partial "
            "reference-check report.",
            file=sys.stderr,
        )
        return None

    from core.verify.backends import _registry
    import core.verify.backends  # noqa: F401 - registers backend specifications

    known = set(_registry.all_names())
    while True:
        try:
            answer = ask(
                "No LLM backend is configured. Enter backend name(s) as CSV, "
                "type 'report' for a reference-check-only report, or press "
                "Enter to stop: "
            ).strip()
        except (EOFError, KeyboardInterrupt):
            return None

        if not answer:
            print(f"Run paused. Resume with: {_resume_command(st['run_dir'])}")
            return None
        if answer.lower() in {"report", "references", "references-only"}:
            st["references_only"] = True
            _save_state(st)
            return "report"

        selected = tuple(item.strip().lower() for item in answer.split(",") if item.strip())
        unknown = sorted(set(selected) - known)
        if not selected or unknown:
            suffix = f": {', '.join(unknown)}" if unknown else ""
            print(f"Unknown LLM backend{suffix}. Available: {', '.join(sorted(known))}")
            continue

        configured = ",".join(selected)
        os.environ[env_name] = configured
        st["verify_backends"] = configured
        _save_state(st)
        print(f"Verify backend(s) selected for this run: {configured}")
        return "verify"


def phase_verify(st):
    from core.app.phases.verify import phase_verify as _phase_verify

    if _route_reference_only_report(st):
        return "report"
    decision = _prepare_verify_backend(st)
    if decision == "report":
        return "report"
    if decision is None:
        return ACTION_REQUIRED
    return _phase_verify(st)


# Char budget for full-context composition: when the combined full texts of a claim's
# sources fit, the composer sees them whole; otherwise it falls back to the union of the
# already-verified spans. Sized to stay comfortably within a single model context.
_COMPOSE_FULLCTX_BUDGET = 120_000


# --------------------------------------------------------------------------- #
#  Phase: report + gate                                                        #
# --------------------------------------------------------------------------- #


PHASE_FN = {
    "parse": phase_parse, "resolve": phase_resolve,
    "fetch": phase_fetch,
    "gaps": phase_gaps, "style": phase_style, "verify": phase_verify,
    "web_research": phase_web_research,
    "report": phase_report,
}


# --------------------------------------------------------------------------- #
#  Driver loop                                                                 #
# --------------------------------------------------------------------------- #

# Resolve records works in the Library and refreshes the journal and retraction
# lists: outside a signed transition the authority would read that as tampering.
_CONTENT_STORE_MUTATING_PHASES = frozenset({"resolve", "fetch", "verify"})


def drive(st, *, integrity_gate: RunIntegrityGate | None = None):
    """Advance through phases until a PAUSE, DONE, or error.

    Whatever a driver was doing when another process took its run over, and
    whatever it made of the refusal, the result is `RUN_TAKEN_OVER`.
    """
    run_dir = st["run_dir"]
    try:
        with RunRepository.session(run_dir):
            result = _drive(st, integrity_gate=integrity_gate)
    except (Exception, SystemExit) as exc:
        if not run_is_lost(run_dir):
            if isinstance(exc, IntegrityInUse):
                print(f"[integrity] {exc}", file=sys.stderr)
                return exc.exit_code
            raise
    else:
        if not run_is_lost(run_dir):
            return result
    leave_lost_run(run_dir)
    return RUN_TAKEN_OVER


#  Run-dir lock — prevents two concurrent driver invocations on the same run   #
# --------------------------------------------------------------------------- #
_DRIVER_HEARTBEAT_SECONDS = 15


_CODE_SNAPSHOT_PATHS = ("core", "run.py", "schema")


from core.app.runtime.startup import (  # noqa: E402,F401
    _print_startup_pause_summary,
    _prompt,
    _resolve_config,
    _resolved_max_source_chars_record,
    _startup_proceed_command,
    _stdin_is_interactive,
    _store_verify_runtime_setting,
    _verify_table_citations_requested,
)
from core.app.runtime.guided_offer import (  # noqa: E402,F401
    _apply_resume_table_verification,
    _guided_fetch_command,
    _guided_fetch_offer_available,
    _guided_fetch_pause_eligible,
    _resume_command,
)


from core.app.runtime.frozen_fetch.tables import (  # noqa: E402,F401
    _COMPLETED_PARSE_ADJUDICATION_COPY_TABLES,
    _COMPLETED_REMEDIATION_RUN_ORIGIN,
    _COMPLETED_SOURCE_IDENTITY_ATTESTATION_COPY_TABLES,
    _COMPLETED_VERIFY_RUN_ORIGIN,
    _FROZEN_FETCH_COPY_SINGLETON_TABLES,
    _FROZEN_FETCH_COPY_TABLES,
    _FROZEN_FETCH_DEBUG_LABEL,
    _FROZEN_FETCH_RUN_ORIGIN,
    _FROZEN_FETCH_SETTING_KEYS,
    _REFERENCE_ONLY_FETCH_RUN_ORIGIN,
    _completed_parse_adjudication_select_sql,
    _completed_source_identity_attestation_select_sql,
)
from core.app.runtime.frozen_fetch.files import (  # noqa: E402,F401
    _copy_frozen_fetch_files,
    _all_task_provenance_files,
    _completed_parse_adjudication_files,
    _completed_source_identity_attestation_files,
    _operator_source_answer_files,
    _rebase_carried_fetch_answer_paths,
    _prior_source_revision_reports,
    _regular_file_sha256,
    _run_relative_asset,
)
from core.app.runtime.frozen_fetch.snapshots import (  # noqa: E402,F401
    _completed_parse_adjudication_snapshot,
    _completed_remediation_seed,
    _completed_review_snapshot,
    _completed_source_identity_attestation_snapshot,
    _frozen_source_inventory,
    _operator_source_answer_snapshot,
    _source_correction_parent_snapshot,
    _source_correction_parse_sha256,
)
from core.app.runtime.frozen_fetch.metadata import (  # noqa: E402,F401
    _copy_frozen_fetch_metadata,
    _copy_source_correction_history,
)


def main():
    """Run the pipeline, translating Ctrl+C into an operator-safe exit."""
    global _ACTIVE_RUN_DIR, _ACTIVE_DRIVER_SESSION, _ACTIVE_HEARTBEAT_STOP
    _ACTIVE_RUN_DIR = None
    _ACTIVE_DRIVER_SESSION = None
    _ACTIVE_HEARTBEAT_STOP = None
    _start_desktop_control_reader()
    try:
        return _main()
    except KeyboardInterrupt:
        _cleanup_interrupted_driver()
        return _report_interruption(_ACTIVE_RUN_DIR)
    except (Exception, SystemExit) as exc:
        # Before the driver loop starts or after it ends: startup turns many
        # errors into a usage error, which would hide the reason.
        if _ACTIVE_RUN_DIR is None or not run_is_lost(_ACTIVE_RUN_DIR):
            if isinstance(exc, IntegrityInUse):
                print(f"[integrity] {exc}", file=sys.stderr)
                raise SystemExit(exc.exit_code) from None
            raise
        leave_lost_run(_ACTIVE_RUN_DIR)
        raise SystemExit(RUN_TAKEN_OVER) from None


if __name__ == "__main__":
    sys.modules.setdefault("core.app.run", sys.modules[__name__])
    main()
