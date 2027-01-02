# core/app/commands/tasks_admission.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Task answer admission through the integrity boundary (Fetch, review, research)."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

from core.app.commands.tasks_support import _read_text_maybe, _require_task, tasks_module
from core.infra.integrity import AuthorityError, IntegrityGateError, IntegrityInUse


def _answer_refused(exc: Exception, change: str = "task answer") -> SystemExit:
    """Turn a refused change into the command's exit, readable by its callers."""
    if not isinstance(exc, IntegrityInUse):
        return SystemExit(f"integrity gate rejected {change}: {exc}")
    # A numeric exit code would hide the text from callers that show str(exc),
    # so the message goes to stderr here and the code is set on the exception.
    print(exc, file=sys.stderr)
    stop = SystemExit(str(exc))
    stop.code = exc.exit_code
    return stop


def _contains_guided_fetch_payload(payload: Any) -> bool:
    """Whether a closed Fetch answer claims user-guided provenance."""
    if isinstance(payload, dict):
        return bool(payload.get("guided_fetch")) or any(
            _contains_guided_fetch_payload(value) for value in payload.values()
        )
    if isinstance(payload, list):
        return any(_contains_guided_fetch_payload(value) for value in payload)
    return False


def admit_fetch_payload(
    run_dir: str,
    task_id: str,
    payload: dict[str, Any],
    *,
    agent_identity: str | None = None,
    debug_override_artifact_integrity: bool = False,
    debug_override_reason: str | None = None,
) -> dict:
    """Admit a closed Fetch answer through the existing integrity boundary.

    Guided Fetch is a human-operated recovery surface. An agent-identified
    process may open its desktop UI, but it cannot submit or attest its
    answers: a separate authenticated operator channel is required.
    """
    if not isinstance(payload, dict):
        raise SystemExit("fetch answer payload must be an object")
    guided_payload = _contains_guided_fetch_payload(payload)
    if guided_payload and agent_identity is not None:
        raise SystemExit(
            "guided Fetch answers require a separately authenticated human "
            "operator; an agent-identified caller cannot submit them"
        )
    args = SimpleNamespace(
        run=run_dir,
        agent_identity=agent_identity,
        debug_override_artifact_integrity=debug_override_artifact_integrity,
        debug_override_reason=debug_override_reason,
    )
    resolution = tasks_module()._answer_gate(args)
    gate = getattr(resolution, "gate", resolution)
    repo = tasks_module()._repo(run_dir)
    try:
        _require_task(repo, task_id)
    finally:
        repo.close()
    try:
        return (
            gate.admit_task_answer(run_dir, task_id, payload, mirror_checkpoint=False)
            if gate is not None else tasks_module().admit_task_answer_locally(
                run_dir=run_dir,
                task_id=task_id,
                raw_payload=payload,
                assurance=resolution.assurance,
                agent_identity=agent_identity,
            )
        )
    except (AuthorityError, IntegrityGateError, IntegrityInUse) as exc:
        raise _answer_refused(exc) from exc


def admit_source_identity_review(
    run_dir: str,
    task_id: str,
    *,
    action: str,
    target_sha256: str,
    reason: str,
    agent_identity: str | None = None,
    debug_override_artifact_integrity: bool = False,
    debug_override_reason: str | None = None,
) -> dict:
    """Admit one closed human source-identity decision without CLI parsing."""
    action = action.replace("-", "_")
    if action not in {"attest_identity", "keep_unverified"}:
        raise SystemExit("identity attestation action is invalid")
    if agent_identity is not None:
        raise SystemExit("source identity attestation requires the human operator")
    if not isinstance(target_sha256, str) or not target_sha256:
        raise SystemExit("identity attestation requires target_sha256")
    if not isinstance(reason, str) or not reason.strip():
        raise SystemExit("identity attestation requires a reason")
    args = SimpleNamespace(
        run=run_dir,
        agent_identity=agent_identity,
        debug_override_artifact_integrity=debug_override_artifact_integrity,
        debug_override_reason=debug_override_reason,
    )
    resolution = tasks_module()._answer_gate(args)
    gate = getattr(resolution, "gate", resolution)
    repo = tasks_module()._repo(run_dir)
    try:
        task = _require_task(repo, task_id)
        if task.task_kind != "source_identity_attestation" or repo.task_view(task_id) is None:
            raise SystemExit("task is not a source identity attestation")
    finally:
        repo.close()
    payload = {
        "action": action,
        "target_sha256": target_sha256,
        "reason": reason,
    }
    try:
        return (
            gate.admit_task_answer(run_dir, task_id, payload, mirror_checkpoint=False)
            if gate is not None else tasks_module().admit_task_answer_locally(
                run_dir=run_dir,
                task_id=task_id,
                raw_payload=payload,
                assurance=resolution.assurance,
                agent_identity=agent_identity,
            )
        )
    except (AuthorityError, IntegrityGateError, IntegrityInUse) as exc:
        raise _answer_refused(exc) from exc


def cmd_answer_research(args) -> int:
    resolution = tasks_module()._answer_gate(args)
    gate = getattr(resolution, "gate", resolution)
    repo = tasks_module()._repo(args.run)
    try:
        _require_task(repo, args.task)
        if args.not_found:
            payload = {"found": False, "findings": []}
        else:
            findings = []
            for item in args.finding or []:
                parts = item.split("|", 3)
                if len(parts) != 4:
                    raise SystemExit("--finding must be CLAIM_IDS|URL|STANCE|QUOTE_OR_QUOTE_FILE")
                claim_ids, url, stance, quote = parts
                findings.append({
                    "claim_ids": [value.strip() for value in claim_ids.split(",") if value.strip()],
                    "url": url,
                    "stance": stance,
                    "quote": _read_text_maybe(quote),
                })
            payload = {"found": bool(findings), "findings": findings}
    finally:
        repo.close()
    try:
        admitted = (
            gate.admit_task_answer(
                args.run, args.task, payload, mirror_checkpoint=False
            )
            if gate is not None else tasks_module().admit_task_answer_locally(
                run_dir=args.run, task_id=args.task, raw_payload=payload,
                assurance=resolution.assurance,
                agent_identity=args.agent_identity,
            )
        )
    except (AuthorityError, IntegrityGateError, IntegrityInUse) as exc:
        raise _answer_refused(exc) from exc
    except ValueError as exc:  # the answer does not fit its task
        raise SystemExit(f"task answer rejected: {exc}") from exc
    producer = admitted["provenance"]
    print(
        f"stored answer for {args.task} as "
        f"{producer['producer_class']}:{producer['producer_identity']}"
    )
    return 0


def cmd_answer_review(args) -> int:
    repo = tasks_module()._repo(args.run)
    try:
        task = _require_task(repo, args.task)
        view = repo.task_view(args.task)
        is_identity = task.task_kind == "source_identity_attestation" and view is not None
        if is_identity:
            if any((
                args.source_text,
                args.source_text_file,
                args.title,
                args.doi,
                getattr(args, "ref", None),
                getattr(args, "claim", None),
            )):
                raise SystemExit("identity attestation does not accept Parse review inputs")
        elif task.task_kind != "manual_parse_review" or view is None:
            raise SystemExit("task is not a supported manual review")
        else:
            action = args.action.replace("-", "_")
            source_inputs = list(args.source_text or [])
            for path in args.source_text_file or []:
                with open(path, encoding="utf-8", errors="strict") as fh:
                    source_inputs.append(fh.read())
            has_identity = args.title is not None or args.doi is not None
            review_kind = view.get("review_kind")
            if review_kind == "citation_reference_review":
                if action not in {"select_reference", "keep_unresolved"} or source_inputs or has_identity or getattr(args, "claim", None):
                    raise SystemExit("citation review accepts select-reference --ref, or keep-unresolved")
                if action == "select_reference" and not getattr(args, "ref", None):
                    raise SystemExit("select-reference requires --ref")
            elif review_kind == "reference_claim_review":
                if action not in {"select_claim", "keep_unresolved"} or source_inputs or has_identity or getattr(args, "ref", None):
                    raise SystemExit("inverse citation review accepts select-claim --claim, or keep-unresolved")
                if action == "select_claim" and not getattr(args, "claim", None):
                    raise SystemExit("select-claim requires --claim")
            elif action == "split_sources":
                if has_identity:
                    raise SystemExit("split-sources does not accept --title or --doi")
                if len(source_inputs) < 2:
                    raise SystemExit("split-sources requires at least two source inputs")
            elif action == "correct_identity":
                if source_inputs:
                    raise SystemExit("correct-identity does not accept source inputs")
                if not has_identity:
                    raise SystemExit("correct-identity requires --title and/or --doi")
            elif source_inputs or has_identity:
                raise SystemExit(f"{args.action} does not accept source/title/doi inputs")
            if review_kind not in {"citation_reference_review", "reference_claim_review"} and (getattr(args, "ref", None) or getattr(args, "claim", None)):
                raise SystemExit("--ref/--claim are valid only for citation attribution reviews")
            if action == "keep_unresolved" and (getattr(args, "ref", None) or getattr(args, "claim", None)):
                raise SystemExit("keep-unresolved does not accept --ref or --claim")
            payload = {
                "action": action,
                "target_sha256": args.target_sha256,
                "reason": args.reason,
            }
            if action == "split_sources":
                payload["source_texts"] = source_inputs
            elif action == "correct_identity":
                payload.update(title=args.title, doi=args.doi)
            elif action == "select_reference":
                payload["ref_id"] = getattr(args, "ref", None)
            elif action == "select_claim":
                payload["claim_id"] = getattr(args, "claim", None)
    finally:
        repo.close()
    if is_identity:
        admitted = tasks_module().admit_source_identity_review(
            args.run,
            args.task,
            action=args.action,
            target_sha256=args.target_sha256,
            reason=args.reason,
            agent_identity=getattr(args, "agent_identity", None),
            debug_override_artifact_integrity=getattr(args, "debug_override_artifact_integrity", False),
            debug_override_reason=getattr(args, "debug_override_reason", None),
        )
        print(f"stored review answer {args.task} {admitted['provenance']['producer_class']}:{admitted['provenance']['producer_identity']}")
        return 0
    resolution = tasks_module()._answer_gate(args)
    gate = getattr(resolution, "gate", resolution)
    try:
        admitted = gate.admit_task_answer(args.run, args.task, payload, mirror_checkpoint=False) if gate is not None else tasks_module().admit_task_answer_locally(run_dir=args.run, task_id=args.task, raw_payload=payload, assurance=resolution.assurance, agent_identity=args.agent_identity)
    except (AuthorityError, IntegrityGateError, IntegrityInUse) as exc:
        raise _answer_refused(exc) from exc
    print(f"stored review answer {args.task} {admitted['provenance']['producer_class']}:{admitted['provenance']['producer_identity']}")
    return 0
