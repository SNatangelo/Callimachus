# core/app/phases/verify.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Phase: verify through the current claim-evidence public boundary."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from concurrent.futures import ThreadPoolExecutor, wait
import sys

from core.app.runtime.credentials import _print_phase_credential_warnings
from core.app.runtime.repository import _load_parse_payload, _now, _repo_open
from core.app.runtime.fetch_audit import record_identity_anomaly
from core.app.runtime.settings import (
    PROVIDER_RATE_LIMITED,
    _debug_mode_enabled,
    _progress,
)
from core.app.runtime.sources import (
    ABSTRACT_ONLY_SCOPE,
    ABSTRACT_SCOPES,
    TIER_TO_SCOPE,
    _load_manifest_payload,
    _load_unreadable_payload,
    _materialize_resolve_abstracts,
    _resolve_map,
    _scope_for_source,
)
from core.app.runtime.tasks import _create_task, _pending_tasks
from core.parse.footnotes import cross_reference_map
from core.resolve import sources as _sources
from core.app.phases.verify_identity_gate import (
    _SHA256_RE,
    _current_input_generation,
    _identity_gate_task,  # noqa: F401  (re-exported for tests)
    _require_identity_attestation_task,
    _source_identity_attestation_task_id,  # noqa: F401  (re-exported)
    _stored_abstract_identity_task,
    _terminalize_identity_unverified,
    _verify_task_id,
    gate_pair_identity,
)
from core.app.phases.verify_aggregate import run_claim_aggregation
from core.verify.identity_gate import bibliographic_abstract_identity_admitted
from core.verify.claim_evidence import (
    Bm25DependencyUnavailable,
    Bm25RetrievalLimitError,
    ClaimEvidenceRuntime,
    ConfigError,
    FrozenConfigMismatch,
    ProviderRateLimitedError,
    resolve_context_settings,
)
from .verify_notices import (  # noqa: F401  (re-exported for tests)
    _frozen_config_mismatch_message,
    _provider_retry_text,
    _report_credential_rejected,
    _report_lane_unavailable,
    _report_provider_rate_limited,
    _report_provider_wait,
    _report_rate_limit_exclusion,
    _verify_runtime_mismatch_message,
)


def _verify_config_error_message(exc: ConfigError) -> str:
    return f"invalid Verify configuration: {exc}"


def _resolved_verify_runtime_labels(config: object) -> tuple[str, str]:
    """Return deterministic provider and model labels from frozen Verify policy."""
    if not isinstance(config, dict):
        raise RuntimeError("missing or invalid frozen claim-evidence configuration")
    providers = config.get("providers")
    if not isinstance(providers, list) or not providers:
        raise RuntimeError("frozen claim-evidence configuration has no providers")

    backends, models = set(), set()
    for provider in providers:
        if not isinstance(provider, dict):
            raise RuntimeError("frozen claim-evidence configuration has invalid provider")
        name = provider.get("name")
        lanes = provider.get("lanes")
        if not isinstance(name, str) or not name or not isinstance(lanes, list) or not lanes:
            raise RuntimeError("frozen claim-evidence configuration has invalid provider lanes")
        backends.add(name)
        for lane in lanes:
            model = lane.get("model") if isinstance(lane, dict) else None
            if not isinstance(model, str) or not model:
                raise RuntimeError("frozen claim-evidence configuration has invalid lane model")
            models.add(model)

    return ", ".join(sorted(backends)), ", ".join(sorted(models))


def _sync_verify_runtime_setting(repository) -> None:
    """Project the already frozen provider policy into the mutable runtime label."""
    backend, model = _resolved_verify_runtime_labels(
        repository.get_run_setting("verify_claim_evidence_config")
    )
    runtime = repository.get_run_setting("verify_runtime")
    if not isinstance(runtime, dict):
        raise RuntimeError("missing or invalid verify runtime setting")
    repository.set_run_setting(
        "verify_runtime",
        {**runtime, "backend": backend, "model": model},
    )


def _verify_pairs(run, *, ref_id: str | None = None):
    """Return each cited source with locally persisted text exactly once."""
    parse = _load_parse_payload(run)
    refs = {ref["id"]: ref for ref in parse.get("references", [])}
    claims = {claim["id"]: claim for claim in parse.get("claims", [])}
    manifest = _load_manifest_payload(run)
    resolve_map = _resolve_map(run)
    unreadable = {
        row.get("ref_id"): row
        for row in (_load_unreadable_payload(run).get("entries") or [])
        if row.get("ref_id") and row.get("ocr_status") != "done"
    }
    cross_references = cross_reference_map(parse.get("references", []))
    pairs, seen = [], set()
    for citation in parse.get("citations", []):
        claim_id, reference_id = citation.get("claim_id"), citation.get("ref_id")
        # Link-silent resolved markers deliberately have no claim.  They are
        # coverage facts retained in Parse, not verification pairs.
        if claim_id is None and citation.get("provenance") == "link_silent_resolved":
            continue
        if ref_id is not None and reference_id != ref_id:
            continue
        if not reference_id or (claim_id, reference_id) in seen:
            continue
        if reference_id in cross_references:
            identity_reference_id, pinpoint = cross_references[reference_id]
            entry = _sources.best_for(manifest, identity_reference_id)
        else:
            identity_reference_id = reference_id
            pinpoint = None
            entry = _sources.best_for(manifest, reference_id)
        if not entry or not entry.get("stored_as"):
            continue
        entry = dict(
            entry,
            _identity_reference=refs.get(identity_reference_id, {}),
            _resolve_result=resolve_map.get(identity_reference_id) or {},
        )
        if pinpoint is not None:
            entry["cross_reference_pinpoint"] = pinpoint
        if reference_id in unreadable:
            entry["source_degradation"] = {
                "kind": "primary_pdf_unreadable",
                "ocr_status": unreadable[reference_id].get("ocr_status") or "pending",
                "reason": unreadable[reference_id].get("reason") or "unreadable PDF",
            }
        scope = _scope_for_source(dict(entry, ref_id=reference_id), resolve_map)
        if scope is None:
            continue
        seen.add((claim_id, reference_id))
        pairs.append((
            claims.get(claim_id, {}), refs.get(reference_id, {}),
            scope,
            os.path.join(run, "sources", entry["stored_as"]), entry,
        ))
    return pairs


def _selected_contract(repository):
    persisted = repository.get_run_setting("verify_semantic_contract")
    try:
        contract = ClaimEvidenceRuntime.select_contract(persisted, os.environ)
    except ValueError as exc:
        raise SystemExit(f"invalid verify semantic contract: {exc}") from exc
    if persisted is None:
        repository.set_run_setting("verify_semantic_contract", contract)
    return contract


def _claim_evidence_task(
    claim, reference, scope, source_text, *, source_text_id, source_text_sha256,
):
    if not isinstance(source_text_id, str) or not source_text_id:
        raise SystemExit("claim-evidence source identity is unavailable")
    if not isinstance(source_text_sha256, str) or not _SHA256_RE.fullmatch(source_text_sha256):
        raise SystemExit("claim-evidence source hash is unavailable")
    try:
        payload, context = ClaimEvidenceRuntime.prepare_task(
            claim,
            source_text,
            context_settings=resolve_context_settings(os.environ),
        )
    except Bm25DependencyUnavailable as exc:
        raise SystemExit(str(exc)) from exc
    except Bm25RetrievalLimitError as exc:
        raise SystemExit(f"claim-evidence RAG context unavailable: {exc}") from exc
    except ConfigError as exc:
        raise SystemExit(f"invalid Verify context configuration: {exc}") from exc
    except (OSError, UnicodeError, ValueError) as exc:
        raise SystemExit(
            f"claim-evidence source context is unavailable for source "
            f"{source_text_id}: {exc}"
        ) from exc
    return {
        "kind": "claim_evidence",
        "status": "pending",
        "semantic_contract": ClaimEvidenceRuntime.contract_id,
        "claim_id": claim.get("id"),
        "ref_id": reference.get("id"),
        "scope": scope,
        "claim_evidence_payload": payload,
        "effective_context": context,
        "source_text_id": source_text_id,
        "source_text_sha256": source_text_sha256,
        "answer": None,
    }


def _read_claim_evidence_source(repository, run: str, task: dict):
    """Return the current ledger record and verified text from inside the run."""
    source_text_id = task.get("source_text_id")
    expected_sha256 = task.get("source_text_sha256")
    if not isinstance(source_text_id, str) or not source_text_id:
        raise RuntimeError("claim-evidence task has no persisted source identity")
    if not isinstance(expected_sha256, str) or not _SHA256_RE.fullmatch(expected_sha256):
        raise RuntimeError("claim-evidence task has no valid source hash")
    record = repository.get_source_text(source_text_id)
    if record is None:
        raise RuntimeError("claim-evidence persisted source identity is unavailable")
    if record.sha256 != expected_sha256:
        raise RuntimeError("claim-evidence task and source ledger hashes disagree")

    stored_path = record.stored_path
    if (
        not isinstance(stored_path, str)
        or not stored_path
        or "\\" in stored_path
        or PurePosixPath(stored_path).is_absolute()
        or PureWindowsPath(stored_path).is_absolute()
        or ".." in PurePosixPath(stored_path).parts
        or PurePosixPath(stored_path).parts[:1] != ("sources",)
    ):
        raise RuntimeError("claim-evidence persisted source path is not run-local")
    run_root = Path(run).resolve()
    try:
        source_path = (run_root / Path(*PurePosixPath(stored_path).parts)).resolve(
            strict=True
        )
        source_path.relative_to(run_root)
    except (OSError, ValueError) as exc:
        raise RuntimeError("claim-evidence persisted source is unavailable") from exc
    if not source_path.is_file():
        raise RuntimeError("claim-evidence persisted source is not a regular file")
    try:
        source_bytes = source_path.read_bytes()
        source_text = source_bytes.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise RuntimeError("claim-evidence persisted source is unavailable") from exc
    if hashlib.sha256(source_bytes).hexdigest() != expected_sha256:
        raise RuntimeError("claim-evidence persisted source hash mismatch")
    if len(source_text) != record.char_count:
        raise RuntimeError("claim-evidence persisted source length mismatch")
    return record, source_text


def _require_final_task(record, expected: dict | None = None) -> None:
    payload = record.task_payload or {}
    if (
        payload.get("kind") != "claim_evidence"
        or payload.get("semantic_contract") != ClaimEvidenceRuntime.contract_id
        or not isinstance(payload.get("source_text_id"), str)
        or not _SHA256_RE.fullmatch(str(payload.get("source_text_sha256") or ""))
        or "source_text_path" in payload
    ):
        raise SystemExit("persisted Verify task uses an unsupported contract")
    if (
        expected is not None
        and {key: value for key, value in payload.items() if key not in {"status", "answer"}}
        != {key: value for key, value in expected.items() if key not in {"status", "answer"}}
    ):
        raise SystemExit(
            "persisted claim-evidence task differs from the frozen source"
        )
    if expected is not None and record.status == "cancelled":
        raise SystemExit("current claim-evidence task was cancelled")


def _require_verify_task(record) -> None:
    if record.task_kind == "claim_evidence":
        _require_final_task(record)
    elif record.task_kind == "source_identity_attestation":
        _require_identity_attestation_task(record)
    else:
        raise SystemExit("persisted Verify task uses an unsupported contract")


def _fulltext_required_by_regime(accuracy, scope, fulltext_exists) -> bool:
    """True when the accuracy regime forbids judging this pair on its text.

    ``maximum`` verifies only a complete text: the full text, or the abstract
    of a work that has no other text (a conference abstract, ``abstract_only``).
    An abstract of a work whose full text exists or may exist, and any other
    partial text, leaves the pair unverified rather than judged on less (E2).
    ``maximum_fallback`` applies the same rule when a full text is known to
    exist; it reads the abstract only when nobody can tell (S1).
    """
    if scope in (TIER_TO_SCOPE["fulltext"], ABSTRACT_ONLY_SCOPE):
        return False
    return accuracy == "maximum" or (
        accuracy == "maximum_fallback" and fulltext_exists is True
    )


def _emit_verify_tasks(st: dict, *, ref_id: str | None = None) -> dict:
    run = st["run_dir"]
    pairs = _verify_pairs(run, ref_id=ref_id)
    repository = _repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    created = 0
    identity_created = 0
    automatic_skips: list[tuple[str, str, str]] = []
    automatic_skip_task_ids: set[str] = set()
    try:
        contract = _selected_contract(repository)
        from core.app.commands.tasks import guided_fetch_identity_skip_intents

        try:
            skip_intents = guided_fetch_identity_skip_intents(repository, run)
        except ValueError as exc:
            raise SystemExit(
                f"guided Fetch identity skip intent is invalid: {exc}"
            ) from exc
        for record in repository.list_tasks(slot="verify"):
            _require_verify_task(record)
        accuracy = st.get("accuracy") or repository.get_run().accuracy
        for claim, reference, scope, _path, entry in pairs:
            generation = _current_input_generation(repository, claim, reference, scope)
            if _claim_has_page_layout_interruption(claim):
                repository.ensure_verification_pair(
                    claim_id=claim.get("id"),
                    ref_id=reference.get("id"),
                    scope=scope,
                    input_generation=generation,
                )
                repository.claim_verification_pair_terminal(
                    claim_id=claim.get("id"),
                    ref_id=reference.get("id"),
                    scope=scope,
                    status="uncertain",
                    outcome=None,
                    cause="structural_claim_contamination",
                    input_generation=generation,
                )
                continue
            if _fulltext_required_by_regime(
                accuracy, scope,
                (entry.get("_resolve_result") or {}).get("fulltext_exists"),
            ):
                judged = repository.get_task(_verify_task_id(
                    claim.get("id"), reference.get("id"), scope, generation))
                # A pair already closed (by this rule, or judged by a version
                # that did not apply it) stands: a resume must not stop on it.
                if judged is None or judged.status != "applied":
                    _terminalize_identity_unverified(
                        repository, claim, reference, scope,
                        cause="fulltext_required_by_regime",
                    )
                continue
            try:
                source_record, source_text = _read_claim_evidence_source(
                    repository,
                    run,
                    {
                        "source_text_id": entry.get("source_text_id"),
                        "source_text_sha256": entry.get("sha256"),
                    },
                )
            except (OSError, RuntimeError, UnicodeError) as exc:
                owner_ref_id = (entry.get("_identity_reference") or {}).get("id")
                record_identity_anomaly(
                    repository,
                    owner_ref_id or reference.get("id"),
                    phase="verify",
                    stage="source_context",
                    error=exc,
                )
                _terminalize_identity_unverified(
                    repository,
                    claim,
                    reference,
                    scope,
                    cause="source_integrity_unavailable",
                )
                continue
            gate = gate_pair_identity(
                repository, claim, reference, scope, entry,
                source_record=source_record,
                source_text=source_text,
                skip_intents=skip_intents,
            )
            identity_created += int(gate.identity_task_created)
            skip = gate.automatic_skip
            if skip is not None and skip[0] not in automatic_skip_task_ids:
                automatic_skips.append(skip)
                automatic_skip_task_ids.add(skip[0])
            if not gate.admitted:
                continue
            task = _claim_evidence_task(
                claim,
                reference,
                scope,
                source_text,
                source_text_id=entry.get("source_text_id"),
                source_text_sha256=entry.get("sha256"),
            )
            if generation:
                task["input_generation"] = generation
            task_id = _verify_task_id(claim.get("id"), reference.get("id"), scope, generation)
            existing = repository.get_task(task_id)
            if existing is None:
                _create_task(run, "verify", task_id, task)
                created += 1
            else:
                _require_final_task(existing, task)
            repository.ensure_verification_pair(
                claim_id=claim.get("id"),
                ref_id=reference.get("id"),
                scope=scope,
                input_generation=generation,
            )
    finally:
        repository.close()
    if automatic_skips:
        from core.app.commands.tasks import admit_source_identity_review

        for identity_task_id, target_sha256, answer_id in automatic_skips:
            admit_source_identity_review(
                run,
                identity_task_id,
                action="keep_unverified",
                target_sha256=target_sha256,
                reason=(
                    "The human operator confirmed Guided Fetch Proceed / skip remaining "
                    f"in Fetch answer {answer_id}; this exact source remains unverified."
                ),
            )
        _apply_answered_source_identity_attestations(run)
        resumed = _emit_verify_tasks(st, ref_id=ref_id)
        resumed["created"] += created
        resumed["identity_created"] += identity_created
        return resumed
    return {
        "pairs": pairs,
        "created": created,
        "identity_created": identity_created,
        "semantic_contract": contract,
    }


def _claim_has_page_layout_interruption(claim: dict) -> bool:
    provenance = claim.get("structural_provenance")
    return (
        isinstance(provenance, dict)
        and isinstance(provenance.get("boundary_kinds"), list)
        and "page_layout_interruption" in provenance["boundary_kinds"]
    )


def _execute_claim_evidence_tasks(st: dict) -> int:
    run = st["run_dir"]
    pending = [
        (handle, task) for handle, task in _pending_tasks(run, "verify")
        if task.get("kind") == "claim_evidence"
    ]
    if not pending:
        return 0
    if st.get("_verify_runtime_mismatch"):
        # Every pair of a run is judged by the runtime its report states.
        raise SystemExit(_verify_runtime_mismatch_message(st["_verify_runtime_mismatch"]))
    repository = _repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    runtime = None
    try:
        current_pairs = None
        prepared = []
        for handle, task in pending:
            source_record, source_text = _read_claim_evidence_source(repository, run, task)
            task_scope = task.get("scope")
            is_abstract_task = (
                source_record.tier == "abstract"
                or task_scope in ABSTRACT_SCOPES
            )
            if is_abstract_task:
                if current_pairs is None:
                    current_pairs = {
                        (claim.get("id"), reference.get("id"), scope): (
                            claim, reference, scope, entry,
                        )
                        for claim, reference, scope, _path, entry
                        in _verify_pairs(run)
                    }
                if task_scope not in ABSTRACT_SCOPES:
                    raise SystemExit(
                        "abstract claim-evidence task has an invalid scope"
                    )
                claim_id = task.get("claim_id")
                ref_id = task.get("ref_id")
                current = current_pairs.get((claim_id, ref_id, task_scope))
                if current is None or handle != _verify_task_id(
                    claim_id, ref_id, task_scope, task.get("input_generation", ""),
                ):
                    raise SystemExit(
                        "abstract claim-evidence task is not present in the current run"
                    )
                claim, reference, scope, entry = current
                owner_reference = entry.get("_identity_reference")
                owner_ref_id = (
                    owner_reference.get("id")
                    if isinstance(owner_reference, dict) else None
                )
                if (
                    source_record.tier != "abstract"
                    or entry.get("tier") != "abstract"
                    or not owner_ref_id
                    or source_record.ref_id != owner_ref_id
                    or entry.get("ref_id") != owner_ref_id
                    or source_record.source_text_id != entry.get("source_text_id")
                    or source_record.sha256 != entry.get("sha256")
                    or task.get("source_text_id") != source_record.source_text_id
                    or task.get("source_text_sha256") != source_record.sha256
                ):
                    raise SystemExit(
                        "abstract claim-evidence task differs from the current source ledger"
                    )
                try:
                    target = repository.source_identity_attestation_target(
                        ref_id=owner_ref_id,
                        source_text_id=source_record.source_text_id,
                    )
                except (RuntimeError, ValueError) as exc:
                    raise SystemExit(
                        "abstract claim-evidence identity target is unavailable"
                    ) from exc
                if (
                    target.get("source_tier") != "abstract"
                    or target.get("source_text_sha256") != source_record.sha256
                    or target.get("source_text_id") != source_record.source_text_id
                ):
                    raise SystemExit(
                        "abstract claim-evidence identity target changed"
                    )
                identity_task = _stored_abstract_identity_task(target, entry)
                if identity_task is None:
                    raise SystemExit(
                        "abstract claim-evidence Resolve record is unavailable"
                    )
                decision = repository.source_identity_attestation_for(
                    source_record.source_text_id,
                )
                identity_attested = False
                if decision is not None:
                    if (
                        decision.get("ref_id") != owner_ref_id
                        or decision.get("target_sha256") != target.get("target_sha256")
                    ):
                        raise SystemExit(
                            "applied abstract source-identity attestation is inconsistent"
                        )
                    if decision.get("action") == "keep_unverified":
                        _terminalize_identity_unverified(
                            repository, claim, reference, scope,
                        )
                        continue
                    if decision.get("action") != "attest_identity":
                        raise SystemExit(
                            "applied abstract source-identity decision is unsupported"
                        )
                    identity_attested = True
                if not bibliographic_abstract_identity_admitted(
                    identity_task,
                    source_text,
                    identity_attested=identity_attested,
                ):
                    raise SystemExit(
                        "abstract claim-evidence task failed source identity admission"
                    )
            prepared.append((handle, task, source_text))

        if not prepared:
            return len(pending)

        runtime_env = dict(os.environ)
        model = st.get("model")
        if isinstance(model, str) and model and not runtime_env.get(
            "CITATION_VERIFIER_MODEL"
        ):
            runtime_env["CITATION_VERIFIER_MODEL"] = model
        try:
            runtime = ClaimEvidenceRuntime.for_run(
                repository, runtime_env, run_id=repository.get_run().run_id,
                on_rate_limit_exclusion=_report_rate_limit_exclusion,
                on_credential_rejected=_report_credential_rejected,
                on_lane_unavailable=_report_lane_unavailable,
                on_provider_wait=_report_provider_wait,
            )
        except ConfigError as exc:
            raise SystemExit(_verify_config_error_message(exc)) from None
        except FrozenConfigMismatch as exc:
            raise SystemExit(_frozen_config_mismatch_message(exc.fields)) from None
        _sync_verify_runtime_setting(repository)

        def execute_task(item):
            handle, task, source_text = item
            # The pair's terminal and its task's application share one
            # transaction; apply_terminal below then only covers a terminal
            # an earlier invocation already published.
            terminal = runtime.execute(task, source_text=source_text, task_id=handle)
            if not isinstance(terminal, dict) or terminal.get("status") == "open":
                raise RuntimeError("claim-evidence controller did not publish a terminal")
            return terminal

        def apply_terminal(handle):
            record = repository.get_task(handle)
            if record is None:
                raise RuntimeError("claim-evidence task disappeared before completion")
            if record.status == "applied":
                return
            payload = dict(record.task_payload or {})
            payload["status"] = "done"
            repository.apply_task(handle, task_payload=payload)

        checkpoint = st.get("_integrity_unit_checkpoint")
        if callable(checkpoint):
            # A signed checkpoint follows every accepted pair.  Serial guarded
            # dispatch means a hard crash can replay at most the pair in flight.
            for item in prepared:
                handle = item[0]
                execute_task(item)
                apply_terminal(handle)
                checkpoint("verify_pair", handle)
            return len(pending)

        with ThreadPoolExecutor(
            max_workers=runtime.aggregate_in_flight,
        ) as executor:
            futures = []
            try:
                # The stop may come while the pairs are still being handed out.
                for item in prepared:
                    futures.append(executor.submit(execute_task, item))
                # A plain join cannot be interrupted on Windows: Ctrl+C and the
                # desktop Stop would only act after the last pair.
                while wait(futures, timeout=0.25).not_done:
                    pass
            except BaseException:
                runtime.stop()
                executor.shutdown(wait=False, cancel_futures=True)
                raise
        # Leaving the executor waits for every worker before task-state writes,
        # so the shared run connection is not mutated here while a controller
        # is still persisting its ledger.  Resolve each future separately so a
        # later worker failure cannot discard an earlier successful terminal.
        outcomes, error = _collect_worker_outcomes(futures)
        for (handle, _task, _source_text), terminal in zip(prepared, outcomes):
            if terminal is None:
                continue
            apply_terminal(handle)
        if error is not None:
            raise error
    finally:
        if runtime is not None:
            runtime.close()
        repository.close()
    return len(pending)


def _collect_worker_outcomes(futures) -> tuple[list, BaseException | None]:
    """Resolve every worker; a real failure wins over an orderly rate-limit stop."""
    outcomes: list = []
    first_error = None
    rate_limit_stop = None
    for future in futures:
        try:
            outcomes.append(future.result())
        except ProviderRateLimitedError as exc:
            outcomes.append(None)
            rate_limit_stop = rate_limit_stop or exc
        except Exception as exc:
            outcomes.append(None)
            if first_error is None:
                first_error = exc
    return outcomes, first_error or rate_limit_stop


def _apply_answered_source_identity_attestations(run: str) -> None:
    repository = _repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        tasks = [
            task for task in repository.list_tasks()
            if task.task_kind == "source_identity_attestation"
        ]
        superseded = {
            row[0] for row in repository._conn.execute(
                "SELECT prior_task_id FROM source_correction_task_successors"
            )
        }
        cancelled = [
            task.task_id for task in tasks
            if task.status == "cancelled" and task.slot != "verify"
            and task.task_id not in superseded
        ]
        if cancelled:
            raise SystemExit(
                "source-identity attestation cancelled: "
                + ", ".join(sorted(cancelled))
            )
        for task in tasks:
            if task.status == "answered":
                try:
                    repository.apply_source_identity_attestation(task.task_id)
                except (RuntimeError, ValueError) as exc:
                    raise SystemExit(
                        "source-identity attestation application failed for "
                        f"{task.task_id}: {exc}"
                    ) from exc
    finally:
        repository.close()


def _retire_web_secondhand_tasks(run: str) -> None:
    """Cancel legacy third-party web Verify work before it can run on resume."""
    repository = _repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        for task in repository.list_tasks(slot="verify"):
            if task.scope == "web_secondhand" and task.status != "applied":
                repository.cancel_task(task.task_id)
    finally:
        repository.close()


def phase_verify(st):
    _progress("verifying claims against source texts")
    run = st["run_dir"]
    # Point raw HTTP tracing at this run so debug runs capture per-attempt
    # telemetry; a no-op outside debug mode (the debug_events writer self-gates).
    from core.verify.backends._chat_transport import configure_debug_trace
    configure_debug_trace(run, _debug_mode_enabled(st))
    if st.get("_verify_runtime_mismatch"):
        # Refused before anything is written: retiring, attesting and emitting
        # tasks are Verify work of the runtime the report states, too.
        raise SystemExit(_verify_runtime_mismatch_message(st["_verify_runtime_mismatch"]))
    _retire_web_secondhand_tasks(run)
    _materialize_resolve_abstracts(run)
    _apply_answered_source_identity_attestations(run)
    emitted = _emit_verify_tasks(st)
    if emitted["pairs"]:
        phase_started_at = _now()
        try:
            _execute_claim_evidence_tasks(st)
            run_claim_aggregation(st)
        except ProviderRateLimitedError as stop:
            _report_provider_rate_limited(stop)
            return PROVIDER_RATE_LIMITED
        finally:
            _print_phase_credential_warnings(run, "verify", since=phase_started_at)
    return "web_research" if st.get("accuracy") == "standard_web" else "report"
