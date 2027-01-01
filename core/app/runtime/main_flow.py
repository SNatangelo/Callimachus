# core/app/runtime/main_flow.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Command-line orchestration for one pipeline process."""

from __future__ import annotations

from datetime import datetime, timezone
import atexit
import json
import os
import sys
from importlib import import_module


def _main():
    _r = import_module("core.app.run")
    from core.app.cli import build_parser
    from core.app.runtime.child_run_options import (
        fork_option_violations, refuse_rerun_without_keys, remediation_option_violations,
    )
    from core.app.runtime.settings import unsupported_accuracy_message
    from core.search.keys import require_web_search_key_for

    ap = build_parser(
        accuracy_choices=_r.ACCURACY_CHOICES,
        env_accuracy=_r.ENV_ACCURACY,
        default_accuracy=_r.DEFAULT_ACCURACY,
        http_profile_choices=_r.HTTP_PROFILE_CHOICES,
        env_http_profile=_r.ENV_HTTP_PROFILE,
        default_http_profile=_r.DEFAULT_HTTP_PROFILE,
        challenge_mode_choices=_r.CHALLENGE_MODE_CHOICES,
        env_challenge_mode=_r.ENV_CHALLENGE_MODE,
        default_challenge_mode=_r.DEFAULT_CHALLENGE_MODE,
        env_ocr_lang=_r.ENV_OCR_LANG,
        default_ocr_lang=_r.DEFAULT_OCR_LANG,
    )
    args = ap.parse_args()
    if args.ai_summary:
        if (
            not args.run or args.input or args.resume or args.status or args.json_only
            or args.fresh_start or args.remediate_completed
            or args.fork_frozen_fetch_verify or args.fork_completed_verify
            or args.fork_completed_source_correction or args.fork_reference_only_fetch
        ):
            ap.error("--ai-summary requires only --run <run-dir> and summary options")
        try:
            from core.report.ai_summary import (
                SummaryConfigError,
                SummaryGenerationError,
                generate_summary,
                load_run_summary_config,
            )

            frozen = load_run_summary_config(args.run)
            selected = None
            if args.ai_summary_language is not None:
                frozen["language"] = args.ai_summary_language
                selected = frozen
            summary = generate_summary(
                args.run,
                config=selected,
                regenerate=args.ai_summary_regenerate,
            )
        except (SummaryConfigError, SummaryGenerationError, OSError, ValueError) as exc:
            ap.error(f"AI summary could not be generated: {exc}")
        if summary is None:
            ap.error("AI summaries are disabled for this run")
        print(f"AI summary ready: {summary['html_path']}")
        raise SystemExit(0)
    if args.ai_summary_regenerate or args.ai_summary_language is not None:
        ap.error("--ai-summary-regenerate/--ai-summary-language require --ai-summary")
    # This is deliberately before configuration/preflight can quarantine a key:
    # it records only what was non-blank in the environment at process start.
    credential_inventory_at_start = _r.capture_credential_inventory(os.environ)
    manual_review_ref_numbers = sorted(set(args.manual_review_ref_number or []))
    if any(number <= 0 for number in manual_review_ref_numbers):
        ap.error("--manual-review-ref-number must be a positive integer")
    if manual_review_ref_numbers:
        args.manual_review = True

    if args.guided_fetch and (not args.run or not args.resume):
        ap.error("--guided-fetch requires --run <run-dir> --resume")
    if args.guided_fetch and args.autonomous:
        ap.error("--guided-fetch cannot be combined with --autonomous")
    if args.remediate_completed and (args.status or args.json_only):
        ap.error("--remediate-completed cannot be combined with --status/--json-only")
    if args.status:
        if not args.run:
            ap.error("--status requires --run")
        snap = _r.status_snapshot(args.run)
        if args.json_only:
            print(json.dumps(snap, ensure_ascii=False, indent=2))
        else:
            _r.print_status(snap)
        sys.exit(0)
    if args.json_only:
        ap.error("--json-only requires --status")
    summary_config_for_new_run = None
    new_run_requested = bool(
        (args.input and not args.resume) or args.fresh_start or args.remediate_completed
        or args.fork_frozen_fetch_verify or args.fork_completed_verify
        or args.fork_completed_source_correction or args.fork_reference_only_fetch
    )
    if new_run_requested:
        try:
            from core.report.ai_summary.config import summary_config_from_environment

            summary_config_for_new_run = summary_config_from_environment()
        except ValueError as exc:
            ap.error(str(exc))
    if args.debug_override_artifact_integrity and not (
        args.debug_override_reason and args.debug_override_reason.strip()
    ):
        ap.error(
            "--debug-override-artifact-integrity requires --debug-override-reason"
        )
    if args.debug_override_reason and not args.debug_override_artifact_integrity:
        ap.error(
            "--debug-override-reason requires --debug-override-artifact-integrity"
        )
    integrity_gate: RunIntegrityGate | None = None
    derived_resolution = None

    activated_integrity_runs: set[str] = set()

    def activate_integrity_worker(run_dir: str) -> None:
        if integrity_gate is None:
            return
        canonical = os.path.realpath(os.path.abspath(run_dir))
        if canonical in activated_integrity_runs:
            return
        try:
            integrity_gate.activate_worker(run_dir)
        except _r.IntegrityGateError:
            raise
        activated_integrity_runs.add(canonical)

    def integrity_preflight(run_dir: str) -> dict:
        if integrity_gate is None:
            return {}
        activate_integrity_worker(run_dir)
        integrity_gate.preflight(
            run_dir,
            debug_override=args.debug_override_artifact_integrity,
            override_reason=args.debug_override_reason,
        )
        return integrity_gate.preflight_content_store(
            run_dir,
            debug_override=args.debug_override_artifact_integrity,
            override_reason=args.debug_override_reason,
        )

    if args.fresh_start and not args.run:
        ap.error("--fresh-start requires --run")
    if args.fresh_start and args.resume:
        ap.error("--fresh-start cannot be combined with --resume")
    completed_remediation_seed = None
    if args.remediate_completed:
        if not args.run:
            ap.error("--remediate-completed requires --run <new-run-dir>")
        refused_remediation_options = remediation_option_violations(ap, sys.argv[1:])
        if refused_remediation_options:
            ap.error(
                "--remediate-completed accepts only --run, optional --agent-identity, "
                "and optional --manual-review/--manual-review-ref-number controls "
                f"(refused: {', '.join(refused_remediation_options)})"
            )
        try:
            derived_resolution = _r.derived_child_assurance(
                args.remediate_completed,
                args.agent_identity,
                mirror_audit_records=False,
            )
            integrity_gate = derived_resolution.gate
            completed_remediation_seed = _r._completed_remediation_seed(
                args.remediate_completed, args.run,
            )
        except _r.IntegrityInUse:
            raise  # `main` reports it with its own exit code
        except (_r.IntegrityGateError, ValueError, RuntimeError) as exc:
            ap.error(str(exc))
    fork_flags = (
        args.fork_frozen_fetch_verify,
        args.fork_completed_verify,
        args.fork_completed_source_correction,
        args.fork_reference_only_fetch,
    )
    if sum(bool(value) for value in fork_flags) > 1:
        ap.error(
            "--fork-frozen-fetch-verify, --fork-completed-verify, --fork-completed-source-correction, and "
            "--fork-reference-only-fetch are mutually exclusive"
        )
    verify_fork_source = (
        args.fork_completed_source_correction or args.fork_completed_verify or args.fork_frozen_fetch_verify
    )
    fork_source = args.fork_reference_only_fetch or verify_fork_source
    if fork_source:
        if args.fork_reference_only_fetch:
            verify_fork_flag = "--fork-reference-only-fetch"
            fork_builder = _r._fork_reference_only_fetch
        elif args.fork_completed_source_correction:
            verify_fork_flag = "--fork-completed-source-correction"
            fork_builder = _r._fork_completed_source_correction
        elif args.fork_completed_verify:
            verify_fork_flag = "--fork-completed-verify"
            fork_builder = _r._fork_completed_verify
        else:
            verify_fork_flag = "--fork-frozen-fetch-verify"
            fork_builder = _r._fork_frozen_fetch_verify
        if args.freeze_after_fetch:
            ap.error(
                f"--freeze-after-fetch cannot be combined with {verify_fork_flag}"
            )
        if not args.run:
            ap.error(f"{verify_fork_flag} requires --run <new-run-dir>")
        if args.resume or args.fresh_start or args.input:
            ap.error(
                f"{verify_fork_flag} cannot be combined with --resume, "
                "--fresh-start, or --input"
            )
        if args.fork_reference_only_fetch and (
            args.no_fetch or args.references_only
        ):
            ap.error(
                "--fork-reference-only-fetch cannot be combined with "
                "--no-fetch or --references-only"
            )
        refused_fork_options = fork_option_violations(
            ap, sys.argv[1:], verify_child=not args.fork_reference_only_fetch,
        )
        if refused_fork_options:
            ap.error(
                f"{verify_fork_flag} inherits the parent's policy and cannot be "
                f"combined with {', '.join(refused_fork_options)}"
            )
        refuse_rerun_without_keys(args)
        pending_correction = None
        if args.fork_completed_source_correction:
            if _r._SOURCE_CORRECTION_INBOX is None or not _r._DESKTOP_CONTROL_KEY:
                ap.error("--fork-completed-source-correction requires the authenticated desktop control channel")
            pending_correction = _r._SOURCE_CORRECTION_INBOX.wait(timeout=30.0)
            if pending_correction is None:
                ap.error("no authenticated source-correction request was received")
            requested_run, request = pending_correction
            parent = _r.RunRepository.open_readonly(fork_source)
            try:
                target = parent.source_correction_target(request["target_ref_id"])
                if requested_run != parent.get_run().run_id or request["base_sha256"] != target["base_sha256"]:
                    raise ValueError("The completed source changed; reopen the source.")
            except ValueError as exc:
                _r._source_correction_ack({"request_id": request["request_id"], "status": "failed", "error": str(exc)})
                ap.error(str(exc))
            finally:
                parent.close()
        try:
            derived_resolution = _r.derived_child_assurance(
                fork_source,
                args.agent_identity,
                debug_override=args.debug_override_artifact_integrity,
                override_reason=args.debug_override_reason,
            )
            integrity_gate = derived_resolution.gate
            fork = fork_builder(
                fork_source,
                args.run,
                credential_inventory_at_start=list(credential_inventory_at_start),
                execution_assurance=derived_resolution.assurance,
            )
        except (_r.IntegrityGateError, ValueError, RuntimeError, SystemExit) as exc:
            # A bare SystemExit carries an exit code (or None), not a message.
            message = (
                str(exc) if not isinstance(exc, SystemExit) or isinstance(exc.code, str)
                else "the child run could not be created"
            )
            if pending_correction is not None:
                _r._source_correction_ack({"request_id": pending_correction[1]["request_id"], "status": "failed", "error": message})
            if isinstance(exc, _r.IntegrityInUse):
                raise
            ap.error(message)
        try:
            from core.report.ai_summary import write_run_summary_config

            write_run_summary_config(fork["run_dir"], summary_config_for_new_run)
        except (ValueError, OSError) as exc:
            ap.error(str(exc))
        try:
            activate_integrity_worker(fork["run_dir"])
            if integrity_gate is not None:
                integrity_gate.enroll(fork["run_dir"])
        except _r.IntegrityGateError as exc:
            try:
                derived_resolution = _r.downgrade_after_authority_failure(
                    fork["run_dir"], derived_resolution.assurance, exc
                )
            except _r.IntegrityGateError as confirmation_exc:
                ap.error(str(confirmation_exc))
            integrity_gate = derived_resolution.gate
        if pending_correction is not None:
            _r._SOURCE_CORRECTION_INBOX.put_back(pending_correction)
        if args.fork_reference_only_fetch:
            _r._progress(
                "forked references-only evidence into Fetch child "
                f"{fork['run_dir']}"
            )
        else:
            _r._progress(
                "forked source evidence into verify child "
                f"{fork['run_dir']} ({fork['verify_tasks_created']} task(s))"
            )
        # Continue through the standard resume path so session ownership,
        # debug tracing, and autonomous/manual verification remain identical
        # to every other official run.
        args.resume = True

    parent_run_id = None
    parent_run_dir = None
    run_origin = "fresh"

    if completed_remediation_seed is not None:
        args.input = completed_remediation_seed["input"]
        args.accuracy = completed_remediation_seed["accuracy"]
        args.style = completed_remediation_seed["style"]
        args.mailto = completed_remediation_seed["mailto"]
        args.model = completed_remediation_seed["model"]
        args.max_retries = completed_remediation_seed["max_retries"]
        args.no_fetch = completed_remediation_seed["no_fetch"]
        args.autonomous = completed_remediation_seed["autonomous"]
        args.http_profile = completed_remediation_seed["http_profile"]
        args.challenge_mode = completed_remediation_seed["challenge_mode"]
        args.ocr_lang = completed_remediation_seed["ocr_lang"]
        args.verify_table_citations = completed_remediation_seed["verify_table_citations"]
        parent_run_id = completed_remediation_seed["parent_run_id"]
        parent_run_dir = completed_remediation_seed["parent_run_dir"]
        run_origin = completed_remediation_seed["run_origin"]

    if args.fresh_start:
        try:
            derived_resolution = _r.derived_child_assurance(
                args.run,
                args.agent_identity,
                debug_override=args.debug_override_artifact_integrity,
                override_reason=args.debug_override_reason,
            )
        except _r.IntegrityGateError as exc:
            ap.error(str(exc))
        integrity_gate = derived_resolution.gate
        seed = _r._fresh_start_seed(args.run)
        if not args.input:
            args.input = seed["input"]
        if args.accuracy is None:
            if seed["accuracy"] not in _r.ACCURACY_CHOICES:
                ap.error(unsupported_accuracy_message(seed["accuracy"]))
            args.accuracy = seed["accuracy"]
        if args.style is None:
            args.style = seed["style"]
        if args.mailto is None:
            args.mailto = seed["mailto"]
        if args.model is None:
            args.model = seed["model"]
        if args.max_retries == 2:
            args.max_retries = seed["max_retries"]
        if not args.no_fetch:
            args.no_fetch = seed["no_fetch"]
        if not args.references_only:
            args.references_only = seed["references_only"]
        if not args.autonomous:
            args.autonomous = seed["autonomous"]
        if args.http_profile is None:
            args.http_profile = seed["http_profile"]
        if args.challenge_mode is None:
            args.challenge_mode = seed["challenge_mode"]
        if args.ocr_lang is None:
            args.ocr_lang = seed["ocr_lang"]
        parent_run_id = seed["parent_run_id"]
        parent_run_dir = seed["parent_run_dir"]
        run_origin = seed["run_origin"]

    resuming_existing = bool(args.resume or (args.run and not args.input))
    _run_lock_fh = None
    crash_recovered = False
    configure_debug_on_resume = False
    if resuming_existing:
        if not args.run:
            ap.error("--resume requires --run")
        resume_run_dir = os.path.abspath(args.run)
        _run_lock_fh = _r._acquire_run_lock(resume_run_dir)
        atexit.register(_r._release_run_lock, _run_lock_fh)
        try:
            resolved_assurance = _r.resolve_existing(
                resume_run_dir, args.agent_identity,
                debug_override=args.debug_override_artifact_integrity,
                override_reason=args.debug_override_reason,
                activation_only=True,
            )
        except _r.IntegrityGateError as exc:
            ap.error(str(exc))
        integrity_gate = resolved_assurance.gate
        if integrity_gate is not None:
            activated_integrity_runs.add(
                os.path.realpath(os.path.abspath(resume_run_dir))
            )
        if integrity_gate is not None:
            try:
                recovery = _r._recover_unless_driver_live(integrity_gate, resume_run_dir)
            except _r.IntegrityInUse:
                # The override in the preflight below may free a run whose owner
                # cannot be verified; it is refused while that owner is alive.
                if not args.debug_override_artifact_integrity:
                    raise
                recovery = {"status": "none", "recoveries": []}
            except _r.IntegrityGateError as exc:
                try:
                    resolved_assurance = _r.downgrade_after_authority_failure(
                        resume_run_dir, resolved_assurance.assurance, exc
                    )
                except _r.IntegrityGateError as confirmation_exc:
                    ap.error(str(confirmation_exc))
                integrity_gate = resolved_assurance.gate
                recovery = {"status": "none", "recoveries": []}
            crash_recovered = recovery.get("status") == "recovered"
        try:
            integrity_preflight(resume_run_dir)
        except _r.IntegrityGateError as exc:
            try:
                resolved_assurance = _r.downgrade_after_authority_failure(
                    resume_run_dir, resolved_assurance.assurance, exc
                )
            except _r.IntegrityGateError as confirmation_exc:
                ap.error(str(confirmation_exc))
            integrity_gate = resolved_assurance.gate
        st = _r._runtime_state_from_repo(resume_run_dir)
        if not st:
            ap.error(f"no sqlite run database found in {resume_run_dir}")
        if st["accuracy"] not in _r.ACCURACY_CHOICES:
            ap.error(unsupported_accuracy_message(st["accuracy"]))
        if st.get("phase") != "done":  # finished runs stay viewable without a key
            require_web_search_key_for(st["accuracy"])
        _r._ACTIVE_RUN_DIR = st["run_dir"]
        # Resume normally restores the frozen run policy from SQLite.  An
        # explicit --no-fetch is a monotonic safety override for this resume
        # and must take effect before Fetch can replay any frozen candidate.
        if (args.no_fetch or args.references_only) and st.get("phase") == "done":
            ap.error("completed run is immutable: --no-fetch/--references-only cannot change it")
        if args.no_fetch:
            st["no_fetch"] = True
        if args.references_only:
            st["references_only"] = True
        if args.manual_review and not manual_review_ref_numbers and (
            st.get("phase") != "parse" or not st.get("parse_review_paused")
        ):
            ap.error("--manual-review may be resumed only while Parse review is paused")
        if manual_review_ref_numbers:
            if st.get("phase") != "parse" or not st.get("parse_review_paused"):
                ap.error("--manual-review-ref-number may be added only while Parse review is paused")
            st["manual_review"] = True
            st["manual_review_ref_numbers"] = sorted(set(
                (st.get("manual_review_ref_numbers") or []) + manual_review_ref_numbers
            ))
        if st.get("phase") in {"parse", "resolve", "fetch"}:
            try:
                _r._preflight_content_store(st["run_dir"])
            except RuntimeError as exc:
                ap.error(str(exc))
        # A paused run may have been created before debug was enabled.  Honor
        # the current debug directive on resume as well, so API tracing and
        # phase events are captured when reusing a frozen run baseline.
        if not st.get("debug_mode") and _r._debug_directives_from_parse()[0]:
            # Updating debug settings mutates the run database; defer it until
            # the signed startup mutation lease is open below.
            configure_debug_on_resume = True
        try:
            _r._apply_resume_table_verification(
                st, _r._verify_table_citations_requested(args)
            )
        except RuntimeError as exc:
            ap.error(str(exc))
    else:
        if not args.input:
            ap.error("provide --input <manuscript> to start, or --run --resume")
        if completed_remediation_seed is None:
            accuracy, mailto, gbooks, http_profile, challenge_mode, ocr_lang = _r._resolve_config(args)
        else:
            accuracy = completed_remediation_seed["accuracy"]
            require_web_search_key_for(accuracy)
            mailto = completed_remediation_seed["mailto"]
            gbooks = completed_remediation_seed["config_snapshot"]["google_books_key_present"]
            http_profile = completed_remediation_seed["http_profile"]
            challenge_mode = completed_remediation_seed["challenge_mode"]
            ocr_lang = completed_remediation_seed["ocr_lang"]
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        run_dir = os.path.abspath(
            args.run if (args.run and not args.fresh_start) else os.path.join("runs", ts)
        )
        try:
            _r._preflight_content_store(run_dir)
        except RuntimeError as exc:
            ap.error(str(exc))
        try:
            resolved_assurance = (
                derived_resolution
                if derived_resolution is not None
                else _r.new_assurance(run_dir, args.agent_identity)
            )
        except _r.IntegrityGateError as exc:
            ap.error(str(exc))
        integrity_gate = resolved_assurance.gate
        if completed_remediation_seed is not None:
            try:
                final_seed = _r._completed_remediation_seed(
                    completed_remediation_seed["parent_run_dir"], run_dir,
                )
            except (ValueError, RuntimeError) as exc:
                ap.error(str(exc))
            immutable_seed_keys = (
                "input", "input_sha256", "accuracy", "style", "mailto", "model",
                "max_retries", "fetch_workers", "ocr_lang", "http_profile",
                "challenge_mode", "no_fetch", "autonomous", "verify_table_citations",
                "config_snapshot", "parent_run_id", "parent_report_sha256",
                "parent_journal_sha256", "source_inventory_sha256",
            )
            if any(final_seed[key] != completed_remediation_seed[key] for key in immutable_seed_keys):
                ap.error("completed remediation parent changed before child creation")
        child_input_sha256 = _r._sha256_file(os.path.abspath(args.input))
        if (
            completed_remediation_seed is not None
            and child_input_sha256 != completed_remediation_seed["input_sha256"]
        ):
            ap.error("completed remediation parent input changed before child creation")
        # DB-native run: SQLite is the system of record. Only `sources/` holds real
        # files on disk (parsed source .txt + provided originals); resolve results,
        # the verdict ledger and tasks all live in the database, no JSON scaffolding.
        if completed_remediation_seed is not None:
            try:
                # Keep the last target-collision check atomic: no concurrent
                # creator can be mistaken for this child before its DB exists.
                os.makedirs(run_dir, exist_ok=False)
                os.mkdir(os.path.join(run_dir, "sources"))
            except FileExistsError:
                ap.error(f"completed remediation target already exists: {run_dir}")
        else:
            os.makedirs(os.path.join(run_dir, "sources"), exist_ok=True)
        try:
            from core.report.ai_summary import write_run_summary_config

            write_run_summary_config(run_dir, summary_config_for_new_run)
        except (ValueError, OSError) as exc:
            ap.error(str(exc))
        st = {
            "run_dir": run_dir, "input": os.path.abspath(args.input),
            "accuracy": accuracy, "style": args.style, "mailto": mailto,
            "model": args.model, "max_retries": args.max_retries,
            "fetch_workers": (
                completed_remediation_seed["fetch_workers"]
                if completed_remediation_seed is not None
                else (seed.get("fetch_workers") if args.fresh_start else (
                    _r._fetch_worker_count()
                    if (os.environ.get(_r.ENV_FETCH_WORKERS) or "").strip() else None
                ))
            ),
            "http_profile": http_profile, "challenge_mode": challenge_mode,
            # Full-text retrieval is deterministic (Unpaywall/OA + the web-search provider),
            # so it runs in autonomous mode too — the model only judges retrieved text. Only
            # an explicit --no-fetch skips it.
            "no_fetch": args.no_fetch,
            "references_only": args.references_only,
            "verify_backends": (
                os.environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or None
            ),
            "ocr_lang": ocr_lang,
            # Off by default: a citation inside a benchmark row has no assertion to
            # check against its source. It is still counted for reference coverage
            # and reported — dropped from verification, never from the record.
            "verify_table_citations": (
                completed_remediation_seed["verify_table_citations"]
                if completed_remediation_seed is not None
                else _r._verify_table_citations_requested(args)
            ),
            "manual_review": bool(args.manual_review),
            "parse_review_paused": False,
            "manual_review_ref_numbers": manual_review_ref_numbers,
            "autonomous": args.autonomous, "phase": "parse", "created_at": _r._now(),
            "debug_mode": bool(args.debug_override_artifact_integrity),
            "debug_labels": (
                [_r.DEBUG_INTEGRITY_LABEL]
                if args.debug_override_artifact_integrity
                else []
            ),
        }
        config_snapshot = {
            "accuracy": accuracy,
            "style": args.style,
            "mailto_provided": bool(mailto),
            "google_books_key_present": gbooks,
            "http_profile": http_profile,
            "challenge_mode": challenge_mode,
            "fetch_workers": st["fetch_workers"],
            "autonomous": args.autonomous,
            "ocr_lang": ocr_lang,
            "model": args.model,
            "verify_table_citations": st["verify_table_citations"],
            "fresh_start_from": parent_run_dir,
        }
        if completed_remediation_seed is not None:
            # A remediation child is deliberately not reconfigured from the
            # ambient environment: its immutable configuration is the parent
            # snapshot that was just authenticated with the completed run.
            config_snapshot = completed_remediation_seed["config_snapshot"]
        repo = _r.RunRepository.create(
            run_dir,
            run_id=os.path.basename(run_dir),
            input_path=os.path.abspath(args.input),
            input_sha256=child_input_sha256,
            accuracy=accuracy,
            style=args.style,
            model_id=args.model,
            http_profile=http_profile,
            challenge_mode=challenge_mode,
            fixture_fingerprint=_r._fixture_fingerprint(),
            parent_run_id=parent_run_id,
            run_origin=run_origin,
            execution_assurance=resolved_assurance.assurance,
        )
        _r._ACTIVE_RUN_DIR = st["run_dir"]
        repo.write_credential_inventory(list(credential_inventory_at_start))
        if completed_remediation_seed is not None:
            repo.write_completed_remediation_provenance({
                "parent_run_id": completed_remediation_seed["parent_run_id"],
                "parent_input_sha256": completed_remediation_seed["input_sha256"],
                "parent_report_sha256": completed_remediation_seed["parent_report_sha256"],
                "parent_journal_sha256": completed_remediation_seed["parent_journal_sha256"],
                "source_inventory_sha256": completed_remediation_seed["source_inventory_sha256"],
                "created_at": _r._now(),
            })
        repo.update_run_settings({
            "mailto": mailto,
            "max_retries": args.max_retries,
            "fetch_workers": st["fetch_workers"],
            "no_fetch": args.no_fetch,
            "references_only": args.references_only,
            "verify_backends": (
                os.environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or None
            ),
            "autonomous": args.autonomous,
            "ocr_lang": ocr_lang,
            "fetch_paused": False,
            "manual_review": bool(args.manual_review),
            "parse_review_paused": False,
            "manual_review_ref_numbers": manual_review_ref_numbers,
            "auto_fetch_attempted": False,
            "config_snapshot": config_snapshot,
        })
        repo.close()
        _r._save_state(st)
        content_integrity = {}
        if integrity_gate is not None:
            try:
                activate_integrity_worker(st["run_dir"])
                integrity_gate.enroll(st["run_dir"])
                content_integrity = integrity_gate.preflight_content_store(
                    st["run_dir"],
                    debug_override=args.debug_override_artifact_integrity,
                    override_reason=args.debug_override_reason,
                )
            except _r.IntegrityGateError as exc:
                try:
                    resolved_assurance = _r.downgrade_after_authority_failure(
                        st["run_dir"], resolved_assurance.assurance, exc
                    )
                except _r.IntegrityGateError as confirmation_exc:
                    ap.error(str(confirmation_exc))
                integrity_gate = resolved_assurance.gate
        if content_integrity.get("debug_mode"):
            refreshed = _r._runtime_state_from_repo(st["run_dir"])
            st["debug_mode"] = bool(refreshed and refreshed.get("debug_mode"))
            st["debug_labels"] = (
                refreshed.get("debug_labels") if refreshed else []
            )

    # Guard against two concurrent driver invocations (start or --resume) processing
    # the same run dir at once — exits with RUN_LOCKED if another process already
    # holds it. Released automatically at process exit (atexit) even on sys.exit()
    # from deeper in main(), e.g. the --autonomous branch below.
    st.update(freeze_after_fetch=args.freeze_after_fetch, ignore_saved_answers=args.ignore_saved_answers)
    if not resuming_existing:
        _run_lock_fh = _r._acquire_run_lock(st["run_dir"])
        atexit.register(_r._release_run_lock, _run_lock_fh)

    startup_integrity_lease = None
    startup_integrity_pending = {"open": False}
    if integrity_gate is not None:
        try:
            startup_integrity_lease = integrity_gate.begin_transition(
                st["run_dir"], checkpoint_kind="phase_boundary"
            )
            startup_integrity_pending["open"] = True
        except _r.IntegrityGateError as exc:
            try:
                resolved_assurance = _r.downgrade_after_authority_failure(
                    st["run_dir"], resolved_assurance.assurance, exc
                )
            except _r.IntegrityGateError as confirmation_exc:
                ap.error(str(confirmation_exc))
            integrity_gate = resolved_assurance.gate

    def _abort_unfinished_startup_transition() -> None:
        if not startup_integrity_pending["open"] or _r.run_is_lost(st["run_dir"]):
            return
        try:
            assert integrity_gate is not None
            integrity_gate.abort_transition(
                st["run_dir"],
                startup_integrity_lease,
                reason="driver startup exited before checkpoint",
            )
        except _r.IntegrityGateError:
            pass

    atexit.register(_abort_unfinished_startup_transition)

    if configure_debug_on_resume:
        _r._configure_debug_mode(st)

    # The filesystem lock protects normal same-host execution.  Claim the
    # durable lease only *after* that lock succeeds, so a rejected concurrent
    # resume cannot create an apparently-live DB session.  The DB lease also
    # protects us if a client deletes/recreates the lock path by mistake.
    st["db_session_id"] = _r._claim_driver_session(
        st,
        resumed=resuming_existing,
        crash_recovered=crash_recovered,
    )
    _r._ACTIVE_DRIVER_SESSION = (st["run_dir"], st["db_session_id"])
    _r._save_state(st)
    if resuming_existing:
        try:
            _r._ensure_resume_verification_integrity(st["run_dir"])
        except RuntimeError as exc:
            # The integrity diagnosis runs after ownership is acquired, but
            # before the heartbeat/finalizer exists.  Release that lease
            # explicitly so an immediate safe retry is not reported RUN_LOCKED.
            _r._end_driver_session(
                st["run_dir"], st.get("db_session_id"), status="interrupted"
            )
            st.pop("db_session_id", None)
            _r._save_state(st)
            if integrity_gate is not None:
                try:
                    integrity_gate.commit_transition(
                        st["run_dir"], startup_integrity_lease
                    )
                    startup_integrity_pending["open"] = False
                except _r.IntegrityGateError as integrity_exc:
                    ap.error(str(integrity_exc))
            ap.error(str(exc))
    _heartbeat_stop = _r._start_driver_heartbeat(
        st["run_dir"],
        st["db_session_id"],
        state=st,
        integrity_gate=integrity_gate,
    )
    _r._ACTIVE_HEARTBEAT_STOP = _heartbeat_stop

    os.environ[_r.ENV_HTTP_PROFILE] = st.get("http_profile") or _r.DEFAULT_HTTP_PROFILE
    os.environ[_r.ENV_CHALLENGE_MODE] = st.get("challenge_mode") or _r.DEFAULT_CHALLENGE_MODE
    persisted_verify_backends = (st.get("verify_backends") or "").strip()
    if persisted_verify_backends and not (
        os.environ.get("CITATION_VERIFIER_VERIFY_BACKENDS") or ""
    ).strip():
        os.environ["CITATION_VERIFIER_VERIFY_BACKENDS"] = persisted_verify_backends

    autonomous = args.autonomous or st.get("autonomous")
    repo = _r._repo_open(st["run_dir"])
    semantic_contract = _r.ClaimEvidenceRuntime.contract_id
    if repo is not None:
        try:
            persisted_semantic_contract = repo.get_run_setting("verify_semantic_contract")
            try:
                semantic_contract = _r.ClaimEvidenceRuntime.select_contract(
                    persisted_semantic_contract, os.environ
                )
            except ValueError as exc:
                ap.error(f"invalid verify semantic contract: {exc}")
            if persisted_semantic_contract is None:
                repo.set_run_setting("verify_semantic_contract", semantic_contract)
            try:
                max_source_chars_record = _r._resolved_max_source_chars_record(os.environ)
            except _r.ConfigError as exc:
                ap.error(f"invalid Verify configuration: {exc}")
            # Process-local: Verify refuses to judge with a runtime that
            # differs from the frozen one (never persisted with the state).
            st["_verify_runtime_mismatch"] = _r._store_verify_runtime_setting(repo, {
                **_r._code_identity(debug_enabled=bool(st.get("debug_mode"))),
                "backend": os.environ.get("CITATION_VERIFIER_VERIFY_BACKENDS"),
                "model": st.get("model") or os.environ.get("CITATION_VERIFIER_MODEL"),
                "reasoning": os.environ.get("CITATION_VERIFIER_REASONING"),
                "reasoning_effort": os.environ.get("CITATION_VERIFIER_REASONING_EFFORT"),
                "context_profile": os.environ.get("CITATION_VERIFIER_CONTEXT_PROFILE") or "large",
                "max_source_chars": max_source_chars_record,
                "require_fulltext": (os.environ.get("CITATION_VERIFIER_REQUIRE_FULLTEXT") or "").strip().lower()
                    in ("1", "true", "yes", "on"),
                "semantic_contract": semantic_contract,
            })
        finally:
            repo.close()

    if integrity_gate is not None:
        try:
            integrity_gate.commit_transition(st["run_dir"], startup_integrity_lease)
            startup_integrity_pending["open"] = False
        except _r.IntegrityGateError as exc:
            _heartbeat_stop.set()
            _r._end_driver_session(
                st["run_dir"], st.get("db_session_id"), status="failed"
            )
            ap.error(str(exc))

    def _finish_driver_session(result_code):
        _heartbeat_stop.set()
        _r._ACTIVE_HEARTBEAT_STOP = None
        if result_code == _r.RUN_TAKEN_OVER:
            return  # the run, its session and its status belong to another process
        if result_code == 0:
            final_status = "completed"
        elif result_code == _r.ACTION_REQUIRED:
            final_status = "interrupted"
        elif result_code in (_r.GATE_FAILED, 2):
            final_status = "failed"
        else:
            final_status = "interrupted"
        _r._end_driver_session(
            st["run_dir"], st.get("db_session_id"), status=final_status,
            # Together with the session: afterwards the run may have a new owner.
            run_status="paused" if result_code == _r.ACTION_REQUIRED else None,
        )
        _r._ACTIVE_DRIVER_SESSION = None
        # Guided Fetch resumes the run in a child process that needs this lock.
        _r._release_run_lock(_run_lock_fh)

    # Verify execution is owned by the final facade inside ``phase_verify`` in
    # every mode. ``--autonomous`` only records intent and changes pause output.
    st["_execution_integrity_gate"] = integrity_gate
    if args.await_source_correction:
        if not args.resume or args.fork_completed_source_correction:
            ap.error("--await-source-correction requires a resumed active run")
        st["_await_source_correction"] = True
    if autonomous:
        rc = None
        try:
            rc = _r.drive(st, integrity_gate=integrity_gate)
        finally:
            _finish_driver_session(rc)
        sys.exit(rc)

    rc = None
    try:
        rc = _r.drive(st, integrity_gate=integrity_gate)
    finally:
        _finish_driver_session(rc)
    guided_result = _r._maybe_run_guided_fetch(
        st,
        rc,
        autonomous=False,
        guided_fetch_requested=args.guided_fetch,
        agent_identity=args.agent_identity,
    )
    if guided_result is not None:
        rc = guided_result
    sys.exit(rc)
