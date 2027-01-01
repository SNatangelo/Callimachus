# core/app/runtime/driver_loop.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Phase driver loop and source-correction checkpoints."""

from __future__ import annotations

import hashlib
import os
import sys
from importlib import import_module

from core.app.runtime.repository import _runtime_settings
from core.infra.db.task_storage_identity import SourceAssetIntegrityError


def _abort_preserving_exception(
    transition: _PipelineTransition, *, reason: str, original: BaseException
) -> None:
    """Best-effort abort that cannot hide the exception that triggered it."""
    try:
        transition.abort(reason=reason)
    except BaseException as abort_exc:
        diagnostic = (
            "integrity transition abort failed while handling "
            f"{type(original).__name__}: {type(abort_exc).__name__}: {abort_exc}"
        )
        add_note = getattr(original, "add_note", None)
        if callable(add_note):
            try:
                add_note(diagnostic)
                return
            except BaseException:
                pass
        print(f"[integrity] {diagnostic}", file=sys.stderr)


def _source_correction_ack(result: dict) -> None:
    """Return a signed acknowledgement only after the enclosing lease commits."""
    _r = import_module("core.app.run")
    if not _r._DESKTOP_CONTROL_KEY:
        return
    from core.fetch.transport.network_consent import encode_message
    frame = encode_message(_r._DESKTOP_CONTROL_KEY, {"type": "source_correction_ack", **result})
    try:
        sys.stderr.write("\n" + frame + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        # A disconnected desktop can retry the same id after reconnecting.
        pass


def _source_correction_checkpoint(st: dict, gate: RunIntegrityGate | None) -> bool:
    """Admit queued corrections only between completed phase transitions."""
    _r = import_module("core.app.run")
    queued = []
    if _r._SOURCE_CORRECTION_INBOX is not None:
        while (item := _r._SOURCE_CORRECTION_INBOX.pop()) is not None:
            queued.append(item)
    repo = _r._repo_open(st["run_dir"])
    if repo is None:
        raise RuntimeError("source correction run is unavailable")
    try:
        if not queued and not repo.list_source_correction_requests(status="pending") and not repo.source_correction_work(state="pending"):
            return False
    finally:
        repo.close()
    transition = _r._PipelineTransition(st, gate, checkpoint_kind="external_input", mutates_content_store=False)
    acknowledgements = []
    restarted = False
    try:
        transition.begin()
        repo = _r._repo_open(st["run_dir"])
        if repo is None:
            raise RuntimeError("source correction run is unavailable")
        try:
            run_id = repo.get_run().run_id
            submitted = {}
            for requested_run, request in queued:
                request_id = request["request_id"]
                try:
                    parent_binding = {}
                    if requested_run != run_id:
                        request, parent_binding = _r._rebase_parent_correction_request(repo, requested_run, request)
                    channel = hashlib.sha256(bytes.fromhex(_r._DESKTOP_CONTROL_KEY or "")).hexdigest()
                    record = repo.create_source_correction_request(
                        **request, channel_id=channel,
                        producer_class="local_operator_unattested", producer_identity="desktop-control",
                        **parent_binding,
                    )
                except ValueError as exc:
                    acknowledgements.append({"request_id": request_id, "status": "failed", "error": str(exc)})
                    continue
                submitted[request_id] = record
            results = {}
            for request in repo.list_source_correction_requests(status="pending"):
                results[request["request_id"]] = repo.apply_source_correction_request(request["request_id"])
            pending_work = repo.source_correction_work(state="pending")
            if pending_work:
                if st.get("phase") != "parse":
                    st["phase"] = "resolve"
                    st["fetch_paused"] = False
                    restarted = True
                _r._save_state(st)
                if restarted:
                    _r._repo_mark_phase(st["run_dir"], "resolve", session_id=st.get("db_session_id"), status="active", event_type="enter")
                for work in pending_work:
                    if not repo.set_source_correction_work_state(work["correction_id"], expected="pending", state="scheduled"):
                        raise RuntimeError("source correction scheduling changed concurrently")
            for request_id, record in submitted.items():
                result = results.get(request_id, record)
                acknowledgements.append({
                    "request_id": request_id, "status": result["status"],
                    **({"error": result["error"]} if result.get("error") else {}),
                })
        finally:
            repo.close()
        transition.commit()
    except BaseException as exc:
        _r._abort_preserving_exception(transition, reason="source correction checkpoint failed", original=exc)
        raise
    for result in acknowledgements:
        _r._source_correction_ack(result)
    return restarted


def _drive(st, *, integrity_gate: RunIntegrityGate | None = None):
    """Advance through phases while the run repository session is pinned."""
    _r = import_module("core.app.run")
    if integrity_gate is not None:
        st["_execution_integrity_gate"] = integrity_gate
    else:
        st.pop("_execution_integrity_gate", None)

    if st.pop("_await_source_correction", False):
        if _r._SOURCE_CORRECTION_INBOX is None or not _r._DESKTOP_CONTROL_KEY:
            print("[source correction] authenticated desktop channel is unavailable", file=sys.stderr)
            return 2
        pending = _r._SOURCE_CORRECTION_INBOX.wait(timeout=30.0)
        if pending is None:
            print("[source correction] no request arrived before the checkpoint", file=sys.stderr)
            return 2
        _r._SOURCE_CORRECTION_INBOX.put_back(pending)

    try:
        _r._source_correction_checkpoint(st, integrity_gate)
    except _r.IntegrityGateError as exc:
        print(f"[integrity] {exc}", file=sys.stderr)
        return 2

    if (
        st["phase"] == "fetch"
        and st.get("fetch_paused")
        and not st.get("references_only")
    ):
        from core.app.fetch import answers as _fetch_answers

        transition = _r._PipelineTransition(
            st,
            integrity_gate,
            checkpoint_kind="external_input",
            mutates_content_store=True,
        )
        try:
            transition.begin()
            transition.install_unit_callback()
            with _r._progress_phase("fetch"):
                _fetch_answers._ingest_fetch_answers(st)
            transition.commit()
        except _r.IntegrityGateError as exc:
            print(f"[integrity] {exc}", file=sys.stderr)
            return 2
        except BaseException as exc:
            _r._abort_preserving_exception(
                transition,
                reason=f"fetch answer ingestion raised {type(exc).__name__}",
                original=exc,
            )
            raise
        finally:
            transition.remove_unit_callback()
        try:
            _r._source_correction_checkpoint(st, integrity_gate)
        except _r.IntegrityGateError as exc:
            print(f"[integrity] {exc}", file=sys.stderr)
            return 2

    while True:
        phase = st["phase"]
        if phase == "done":
            transition = _r._PipelineTransition(
                st,
                integrity_gate,
                checkpoint_kind="phase_boundary",
                mutates_content_store=False,
            )
            try:
                transition.begin()
                _r._repo_mark_phase(
                    st["run_dir"],
                    "done",
                    session_id=st.get("db_session_id"),
                    status="completed",
                    event_type="done",
                )
                _r._perf.persist_summary(st["run_dir"], st.get("db_session_id"))
                transition.commit()
            except _r.IntegrityGateError as exc:
                print(f"[integrity] {exc}", file=sys.stderr)
                return 2
            except BaseException as exc:
                _r._abort_preserving_exception(
                    transition,
                    reason=f"run completion raised {type(exc).__name__}",
                    original=exc,
                )
                raise
            if _r._perf.is_enabled():
                print(_r._perf.format_table())
            if st.get("references_only"):
                print(f"\nDONE · report: {os.path.join(st['run_dir'], 'report.preview.html')}")
                return 0
            from core.report.publication import report_location
            location = report_location(st["run_dir"])
            if location["directory"] is None:
                print(f"\nDONE · report: unavailable ({location['error']})")
                return 0
            print(f"\nDONE · report: {os.path.join(location['directory'], 'report.md')}")
            if location["superseded_root_report"]:
                print(
                    f"        {location['superseded_root_report']} is an earlier "
                    "report; do not use it."
                )
            return 0

        fn = _r.PHASE_FN.get(phase)
        if fn is None:
            print(f"unknown phase {phase}", file=sys.stderr)
            return 2
        transition = _r._PipelineTransition(
            st,
            integrity_gate,
            checkpoint_kind="report" if phase == "report" else "phase_boundary",
            mutates_content_store=phase in _r._CONTENT_STORE_MUTATING_PHASES,
        )
        try:
            transition.begin()
            transition.install_unit_callback()
        except _r.IntegrityGateError as exc:
            print(f"[integrity] {exc}", file=sys.stderr)
            return 2

        try:
            with _r._progress_phase(phase), _r._perf.span("phase", phase):
                nxt = fn(st)
        except BaseException as exc:
            try:
                _r._abort_preserving_exception(
                    transition,
                    reason=f"phase {phase} raised {type(exc).__name__}",
                    original=exc,
                )
            finally:
                transition.remove_unit_callback()
            if isinstance(exc, SourceAssetIntegrityError):
                raise SystemExit(f"Run stopped: {exc}") from None
            raise
        freeze_ready = False
        if nxt == "error":
            _r._repo_mark_phase(
                st["run_dir"],
                phase,
                session_id=st.get("db_session_id"),
                status="failed",
                event_type="fail",
            )
            result_code = 2
        elif nxt == "_gate_failed":
            _r._repo_mark_phase(
                st["run_dir"],
                phase,
                session_id=st.get("db_session_id"),
                status="failed",
                event_type="fail",
                payload={"reason": "gate_failed"},
            )
            result_code = _r.GATE_FAILED
        elif nxt == _r.ACTION_REQUIRED:
            _r._repo_mark_phase(st["run_dir"], phase, status="paused")
            result_code = _r.ACTION_REQUIRED
        elif nxt == _r.PROVIDER_RATE_LIMITED and phase == "verify":
            # Orderly stop: completed pairs are committed, open pairs stay
            # pending, and the interrupted run is resumable as it stands.
            _r._repo_mark_phase(st["run_dir"], phase, status="interrupted")
            result_code = _r.PROVIDER_RATE_LIMITED
        else:
            st["phase"] = nxt
            # One transaction: a kill can never leave the new phase without
            # its enter event, or without the state the previous phase left.
            _r._repo_mark_phase(
                st["run_dir"],
                nxt,
                session_id=st.get("db_session_id"),
                status="active",
                event_type="enter",
                settings=_runtime_settings(st),
            )
            freeze_ready = phase == "fetch" and bool(st.get("freeze_after_fetch"))
            if freeze_ready:
                _r._repo_mark_phase(st["run_dir"], nxt, status="paused")
                result_code = _r.ACTION_REQUIRED
            else:
                result_code = None

        try:
            if result_code == _r.ACTION_REQUIRED:
                _r._perf.persist_summary(st["run_dir"], st.get("db_session_id"))
            if phase == "report" and result_code is None:
                repo = _r._repo_open(st["run_dir"])
                if repo is not None:
                    try:
                        for work in repo.source_correction_work(state="scheduled"):
                            repo.set_source_correction_work_state(work["correction_id"], expected="scheduled", state="published")
                    finally:
                        repo.close()
            transition.commit()
        except _r.IntegrityGateError as exc:
            print(f"[integrity] {exc}", file=sys.stderr)
            return 2
        except BaseException as exc:
            _r._abort_preserving_exception(
                transition,
                reason=f"phase {phase} checkpoint raised {type(exc).__name__}",
                original=exc,
            )
            raise
        finally:
            transition.remove_unit_callback()
        if result_code in (None, _r.ACTION_REQUIRED):
            try:
                if _r._source_correction_checkpoint(st, integrity_gate):
                    result_code = None
            except _r.IntegrityGateError as exc:
                print(f"[integrity] {exc}", file=sys.stderr)
                return 2
        if freeze_ready:
            with _r._progress_phase("fetch"):
                _r._progress("Fetch complete; frozen post-fetch baseline is ready for --fork-frozen-fetch-verify.")
        if result_code is not None:
            return result_code
