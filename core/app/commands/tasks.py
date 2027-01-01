#!/usr/bin/env python3
# core/app/commands/tasks.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Plain-text task inspector and answer submitter for DB-native runs."""

from __future__ import annotations

import argparse
import sys

try:
    from core.infra.db.connection import run_source_mutation_lock, serialized_source_mutation
    from core.infra.db import RunRepository
except ImportError:  # direct execution
    from db import RunRepository
    from infra.db.connection import run_source_mutation_lock, serialized_source_mutation
from core.fetch.admission import identity_warnings as _identity_warnings
from core.infra.db.task_storage_identity import SourceAssetIntegrityError
from core.infra.integrity import AuthorityError, IntegrityGateError, RunIntegrityGate
from core.infra.integrity.execution_assurance import resolve_existing
from core.infra.integrity.admission import admit_task_answer_locally  # noqa: F401  (patched by tests; read at call time)

from core.app.commands.tasks_admission import (  # noqa: F401
    admit_fetch_payload,
    admit_source_identity_review,
    cmd_answer_research,
    cmd_answer_review,
    _contains_guided_fetch_payload,
)
from core.app.commands.tasks_cmd_fetch import (  # noqa: F401
    cmd_answer_fetch,
    cmd_skip_fetch,
    cmd_guided_proceed,
    cmd_skip_identity,
    _bulk_skip_fetch_args,
    _bulk_guided_proceed_args,
    _identity_skip_args,
)
from core.app.commands.tasks_guided_ocr import (  # noqa: F401
    store_guided_ocr_artifact,
    request_guided_fulltext,
    _ensure_guided_ocr_fetch_task,
)
from core.app.commands.tasks_stage_journal import (  # noqa: F401
    store_guided_fetch_stage_artifact,
    discard_guided_fetch_stage_artifact,
    record_guided_fetch_identity_skip_intent,
    _guided_fetch_skip_matches_current_stage,
    _write_guided_fetch_stage_event,
)
from core.app.commands.tasks_stage_load import (  # noqa: F401
    load_guided_fetch_stage_artifacts,
    guided_fetch_identity_skip_intents,
    guided_fetch_identity_skip_answer_id,
    _guided_fetch_answer_source,
    _guided_fetch_answer_matches_stage_path,
)
from core.app.commands.tasks_stage_validation import (  # noqa: F401
    _GUIDED_FETCH_STAGE_SCHEMA,
    _GUIDED_FETCH_STAGE_ROOT,
    _GUIDED_FETCH_STAGE_LOCK,
    _GUIDED_FETCH_STAGE_FIELDS,
    _GUIDED_FETCH_IDENTITY_SKIP_FIELDS,
    _GUIDED_FETCH_STAGE_FILENAME,
    _validate_guided_fetch_stage_record,
    _validate_guided_fetch_identity_skip_record,
    _guided_fetch_stage_payload,
    _validate_guided_fetch_stage_files,
    _validate_committed_guided_fetch_stage_files,
    _validate_guided_fetch_stage_file,
    _copy_guided_fetch_stage_file,
)
from core.app.commands.tasks_support import (  # noqa: F401
    ANSWER_COMMANDS,
    _guard_answer_command,
    _read_text_maybe,
    _require_task,
    _file_sha256,
)
from core.app.commands.tasks_withdraw import cmd_withdraw_answer
from core.app.answer_withdrawal import withdrawn_answers


def _repo(run_dir: str) -> RunRepository:
    """Open task views without granting the submitting peer write access."""
    return RunRepository.open_readonly(run_dir)


def _answer_gate(args):
    try:
        return resolve_existing(
            args.run,
            args.agent_identity,
            debug_override=args.debug_override_artifact_integrity,
            override_reason=args.debug_override_reason,
            # The authority performs the integrity check atomically inside
            # admit_task_answer.  Do not grant the submitting agent a worker
            # capability merely to duplicate that preflight here.
            activation_only=True,
            activate_worker=False,
            mirror_audit_records=False,
            allow_local_downgrade=True,
        )
    except (AuthorityError, IntegrityGateError) as exc:
        raise SystemExit(f"integrity gate stopped task answer: {exc}") from exc


def _print_task(task: dict) -> None:
    print(f"task_id: {task.get('task_id')}")
    print(f"slot: {task.get('slot')}")
    print(f"db_status: {task.get('db_status')}")
    print(f"kind: {task.get('kind')}")
    if task.get("ref_number") is not None:
        print(f"reference: [{task.get('ref_number')}]")
    if task.get("claim_id"):
        print(f"claim_id: {task.get('claim_id')}")
    if task.get("scope"):
        print(f"scope: {task.get('scope')}")
    if task.get("instructions"):
        print("\ninstructions:")
        print(task["instructions"])
    if task.get("kind") == "web_research":
        print("\nclaims:")
        for claim in task.get("claims", []):
            print(f"  {claim['claim_id']}: {claim['sentence']}")
    answer = task.get("answer")
    if answer is not None:
        print("\nlatest_answer:")
        for key, value in answer.items():
            print(f"  {key}: {value}")

    if task.get("kind") == "manual_parse_review":
        for key in (
            "review_kind", "target_sha256", "note_id", "note_number", "raw_note",
            "ref_id", "ref_number", "raw_entry", "title", "doi",
            "occurrence_id", "marker_raw", "candidates",
        ):
            if key in task:
                print(f"{key}: {task[key]}")
    if task.get("kind") == "source_identity_attestation":
        for key in ("ref_id", "ref_number", "source_text_id", "source_tier", "target_sha256", "source_identity", "resolve_identity"):
            if key in task:
                print(f"{key}: {task[key]}")


def cmd_list(args) -> int:
    repo = _repo(args.run)
    try:
        statuses = None
        if args.status:
            statuses = tuple(args.status)
        tasks = repo.list_task_views(slot=args.slot, statuses=statuses)
    finally:
        repo.close()
    if not tasks:
        print("no tasks")
        return 0
    print("task_id\tslot\tdb_status\tkind\tref\tscope\tanswered")
    for task in tasks:
        answered = "yes" if task.get("answer") is not None else "no"
        print(
            f"{task.get('task_id')}\t{task.get('slot')}\t{task.get('db_status')}\t"
            f"{task.get('kind')}\t{task.get('ref_number','')}\t{task.get('scope','')}\t{answered}"
        )
    return 0


def cmd_show(args) -> int:
    repo = _repo(args.run)
    try:
        task = repo.task_view(args.task)
        withdrawn = withdrawn_answers(repo, args.task)
    finally:
        repo.close()
    if task is None:
        raise SystemExit(f"task not found: {args.task}")
    _print_task(task)
    for record in withdrawn:
        print(f"\nwithdrawn_answer: {record['answer_id']}")
        for key in ("withdrawn_at", "withdrawn_by", "answer_state", "reason"):
            print(f"  {key}: {record.get(key)}")
    return 0


def _add_integrity_debug_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--agent-identity",
        metavar="AGENT_IDENTITY",
        help="stable opaque harness identity (1-64 ASCII characters)",
    )
    parser.add_argument(
        "--debug-override-artifact-integrity",
        action="store_true",
        help="continue diagnostically only after a trusted mismatch override",
    )
    parser.add_argument(
        "--debug-override-reason",
        help="mandatory operator reason for the artifact-integrity debug override",
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list")
    p.add_argument("--run", required=True)
    p.add_argument(
        "--slot", choices=["fetch", "research", "verify", "parse_review"]
    )
    p.add_argument("--status", action="append",
                   choices=["pending", "answered", "applied", "cancelled"])
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show")
    p.add_argument("--run", required=True)
    p.add_argument("--task", required=True)
    p.set_defaults(func=cmd_show)

    p = sub.add_parser(
        "skip-fetch",
        help="mark every pending ordinary Fetch task as source text not found",
    )
    p.add_argument("--run", required=True)
    _add_integrity_debug_args(p)
    p.set_defaults(func=cmd_skip_fetch)

    p = sub.add_parser("answer-fetch")
    p.add_argument("--run", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--file-path")
    p.add_argument("--text-file")
    p.add_argument(
        "--ocr-text-file",
        help="authenticated OCR text for the task's one pending parked PDF",
    )
    p.add_argument("--url")
    p.add_argument("--source-tier", choices=["fulltext", "abstract"], default="fulltext")
    p.add_argument("--guided-fetch", action="store_true",
                   help="record a user-provided source from guided Fetch")
    p.add_argument(
        "--accept-identity-warning", action="append",
        choices=list(_identity_warnings.CODES), metavar="CODE",
        help=(
            "with --guided-fetch: accept an identity warning that refused the "
            "previous source (asks for confirmation on a TTY); repeatable"
        ),
    )
    p.add_argument("--not-found", action="store_true")
    p.add_argument("--item-file", action="append",
                   help="browser challenge item: REF_ID=PATH")
    p.add_argument("--item-text-file", action="append",
                   help="browser challenge item: REF_ID=PATH_TO_TEXT")
    p.add_argument("--item-not-found", action="append",
                   help="browser challenge item: REF_ID")
    _add_integrity_debug_args(p)
    p.set_defaults(func=cmd_answer_fetch)

    p = sub.add_parser("guided-proceed", help="close pending guided Fetch recovery as user waived")
    p.add_argument("--run", required=True)
    _add_integrity_debug_args(p)
    p.set_defaults(func=cmd_guided_proceed)

    p = sub.add_parser(
        "skip-identity",
        help="skip pending source-identity reviews and keep their sources unverified",
    )
    p.add_argument("--run", required=True)
    p.add_argument(
        "--reason",
        default="Operator skipped source identity review; source remains unverified.",
    )
    _add_integrity_debug_args(p)
    p.set_defaults(func=cmd_skip_identity)

    p = sub.add_parser("answer-research")
    p.add_argument("--run", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--finding", action="append",
                   help="CLAIM_IDS|URL|STANCE|QUOTE_OR_QUOTE_FILE (claim ids comma-separated)")
    p.add_argument("--not-found", action="store_true")
    _add_integrity_debug_args(p)
    p.set_defaults(func=cmd_answer_research)
    p = sub.add_parser("answer-review")
    p.add_argument("--run", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--target-sha256", required=True)
    p.add_argument("--action", required=True, choices=["no-sources", "split-sources", "correct-identity", "keep-ambiguous", "select-reference", "select-claim", "keep-unresolved", "attest-identity", "keep-unverified"])
    p.add_argument("--reason", required=True)
    p.add_argument("--source-text", action="append")
    p.add_argument("--source-text-file", action="append")
    p.add_argument("--title")
    p.add_argument("--doi")
    p.add_argument("--ref")
    p.add_argument("--claim")
    _add_integrity_debug_args(p)
    p.set_defaults(func=cmd_answer_review)

    p = sub.add_parser(
        "withdraw-answer",
        help="take back an answer already given, so that its task waits for one again",
    )
    p.add_argument("--run", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--reason", help="why, kept with the record of the withdrawn answer")
    _add_integrity_debug_args(p)
    p.set_defaults(func=cmd_withdraw_answer)

    args = ap.parse_args()
    try:
        if args.cmd in ANSWER_COMMANDS:
            _guard_answer_command(args)
        return args.func(args)
    except SourceAssetIntegrityError as exc:
        raise SystemExit(f"tasks: {exc}") from None


if __name__ == "__main__":
    sys.exit(main())
