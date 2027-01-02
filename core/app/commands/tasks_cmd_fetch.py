# core/app/commands/tasks_cmd_fetch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fetch-slot task commands: answer, skip, guided proceed and identity skip."""

from __future__ import annotations

import argparse
import os

from core.app.runtime.operator_confirmation import confirm_on_tty
from core.app.commands.tasks_support import (
    _read_text_file, _require_task, tasks_module,
)
from core.fetch.admission import identity_warnings, provided_fulltext
from core.invocation import run_command


def cmd_answer_fetch(args) -> int:
    repo = tasks_module()._repo(args.run)
    try:
        _require_task(repo, args.task)
        task = repo.task_view(args.task) or {}
        ocr_text_file = getattr(args, "ocr_text_file", None)
        if ocr_text_file:
            conflicting = (
                args.file_path,
                args.text_file,
                args.url,
                args.not_found,
                args.item_file,
                args.item_text_file,
                args.item_not_found,
            )
            if any(conflicting):
                raise SystemExit(
                    "--ocr-text-file is mutually exclusive with other Fetch answer inputs"
                )
            if task.get("kind") != "fetch":
                raise SystemExit("--ocr-text-file is valid only for an ordinary Fetch task")
            if (
                not isinstance(ocr_text_file, str)
                or not ocr_text_file.lower().endswith(".txt")
                or not os.path.isfile(ocr_text_file)
            ):
                raise SystemExit("--ocr-text-file must name an existing .txt file")
            ref_id = task.get("ref_id")
            if not isinstance(ref_id, str) or not ref_id:
                raise SystemExit("ordinary Fetch task has no reference identity")
            try:
                scan_ref = provided_fulltext.precomputed_ocr_source_ref(
                    args.run, ref_id
                )
            except ValueError as exc:
                raise SystemExit(f"precomputed OCR answer rejected: {exc}") from exc
            payload = {"found": True, "file_path": ocr_text_file, "url": scan_ref}
        elif task.get("kind") == "browser_challenge":
            if args.not_found or args.file_path or args.text_file:
                raise SystemExit(
                    "a browser challenge is answered per reference: use --item-file, "
                    "--item-text-file or --item-not-found, not --not-found, "
                    "--file-path or --text-file"
                )
            supplied = {
                item.partition("=")[0]
                for item in (args.item_file or []) + (args.item_text_file or [])
            }
            contradicted = sorted(supplied & set(args.item_not_found or []))
            if contradicted:
                raise SystemExit(
                    "--item-not-found cannot name a reference also supplied with "
                    f"--item-file or --item-text-file: {', '.join(contradicted)}"
                )
            if (
                getattr(args, "source_tier", "fulltext") == "abstract"
                and (args.item_text_file or [])
            ):
                raise SystemExit("abstract Fetch answers require captured files")
            items = []
            for item in args.item_file or []:
                ref_id, value = item.split("=", 1)
                answer_item = {"ref_id": ref_id, "file_path": value, "found": True}
                if getattr(args, "source_tier", "fulltext") != "fulltext":
                    answer_item["source_tier"] = args.source_tier
                if getattr(args, "guided_fetch", False):
                    answer_item.update(guided_fetch=True, identity_attested=True)
                items.append(answer_item)
            for item in args.item_text_file or []:
                ref_id, value = item.split("=", 1)
                answer_item = {
                    "ref_id": ref_id,
                    "text": _read_text_file(value, "--item-text-file"),
                    "found": True,
                }
                if getattr(args, "source_tier", "fulltext") != "fulltext":
                    answer_item["source_tier"] = args.source_tier
                if getattr(args, "guided_fetch", False):
                    answer_item.update(guided_fetch=True, identity_attested=True)
                items.append(answer_item)
            for ref_id in args.item_not_found or []:
                item = {"ref_id": ref_id, "found": False}
                if getattr(args, "guided_fetch", False):
                    item.update(disposition="user_waived", guided_fetch=True)
                items.append(item)
            payload = {"items": items}
        else:
            payload = {}
            if args.not_found and (args.file_path or args.text_file):
                raise SystemExit(
                    "--not-found cannot be combined with --file-path or --text-file: "
                    "answer either that no source was found or with the source"
                )
            if args.url:
                payload["url"] = args.url
            if args.not_found:
                payload["found"] = False
                if getattr(args, "guided_fetch", False):
                    payload.update(disposition="user_waived", guided_fetch=True)
            elif args.file_path:
                payload["found"] = True
                payload["file_path"] = args.file_path
            elif args.text_file:
                if getattr(args, "source_tier", "fulltext") == "abstract":
                    raise SystemExit("abstract Fetch answers require a captured file")
                payload["found"] = True
                payload["text"] = _read_text_file(args.text_file, "--text-file")
            else:
                raise SystemExit("fetch answer requires --not-found, --file-path, or --text-file")
            if payload.get("found") is True:
                if getattr(args, "source_tier", "fulltext") != "fulltext":
                    payload["source_tier"] = args.source_tier
                if getattr(args, "guided_fetch", False):
                    payload.update(guided_fetch=True, identity_attested=True)
    finally:
        repo.close()
    _accept_identity_warnings(args, payload)
    admitted = tasks_module().admit_fetch_payload(
        args.run,
        args.task,
        payload,
        agent_identity=getattr(args, "agent_identity", None),
        debug_override_artifact_integrity=getattr(
            args, "debug_override_artifact_integrity", False
        ),
        debug_override_reason=getattr(args, "debug_override_reason", None),
    )
    producer = admitted["provenance"]
    print(
        f"stored answer for {args.task} as "
        f"{producer['producer_class']}:{producer['producer_identity']}"
    )
    return 0


def _accept_identity_warnings(args, payload: dict) -> None:
    """Put the identity warnings the human user accepts on the one supplied source.

    The same explicit acceptance as the Guided Fetch window: only a guided,
    attested source of one reference, and only after a yes on a TTY.
    """
    requested = getattr(args, "accept_identity_warning", None)
    if not requested:
        return
    if not getattr(args, "guided_fetch", False):
        raise SystemExit("--accept-identity-warning requires --guided-fetch")
    if getattr(args, "agent_identity", None) is not None:
        raise SystemExit("an identity warning can be accepted only by the human user")
    supplied = [
        item for item in payload.get("items", [payload])
        if item.get("found") is True and item.get("identity_attested") is True
    ]
    if len(supplied) != 1:
        raise SystemExit("--accept-identity-warning requires exactly one supplied source")
    try:
        codes = identity_warnings.validated(sorted(set(requested)))
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    confirm_on_tty(
        "If you confirm, the source is stored as the cited work although:\n"
        + "\n".join(f"- {identity_warnings.WARNINGS[code]}" for code in codes)
        + "\nThe report will say that you accepted these warnings.",
        refusal="identity warnings are accepted only by the human user",
        question="Human user: is this source the cited work anyway? [yes/no] ",
        declined="human user did not accept the identity warnings",
    )
    supplied[0]["accepted_identity_warnings"] = list(codes)


def _bulk_skip_fetch_args(args, task_id: str):
    """Build the ordinary not-found answer accepted by cmd_answer_fetch."""
    return argparse.Namespace(
        run=args.run,
        task=task_id,
        file_path=None,
        text_file=None,
        ocr_text_file=None,
        url=None,
        not_found=True,
        item_file=None,
        item_text_file=None,
        item_not_found=None,
        source_tier="fulltext",
        guided_fetch=False,
        agent_identity=args.agent_identity,
        debug_override_artifact_integrity=args.debug_override_artifact_integrity,
        debug_override_reason=args.debug_override_reason,
    )


def cmd_skip_fetch(args) -> int:
    """Mark every pending ordinary FETCH task as source-text not found.

    This is deliberately a retrieval answer only. It does not modify Resolve's
    bibliographic existence/identity result. Browser-challenge tasks are not
    guessed in bulk and must be handled through their explicit item contract.
    """
    repo = tasks_module()._repo(args.run)
    try:
        pending = sorted(
            (task for task in repo.list_tasks(slot="fetch") if task.status == "pending"),
            key=lambda task: task.task_id,
        )
    finally:
        repo.close()
    if not pending:
        print("no pending FETCH tasks")
        return 0
    ordinary = [task for task in pending if task.task_kind == "fetch"]
    identity = [
        task for task in pending
        if task.task_kind == "source_identity_attestation"
    ]
    unsupported = [
        task.task_id for task in pending
        if task.task_kind not in {"fetch", "source_identity_attestation"}
    ]
    if unsupported:
        raise SystemExit(
            "bulk Fetch skip supports only ordinary fetch tasks; handle these "
            "non-ordinary tasks individually: " + ", ".join(unsupported)
        )
    if not ordinary:
        print("no pending ordinary FETCH tasks to skip")
        print(
            f"{len(identity)} source-identity review(s) remain; answer attest_identity "
            "or keep_unverified before resuming Fetch."
        )
        return 0
    print(f"skipping {len(ordinary)} pending FETCH task(s) as source text not found")
    for task in ordinary:
        tasks_module().cmd_answer_fetch(_bulk_skip_fetch_args(args, task.task_id))
    print(f"skipped {len(ordinary)} pending FETCH task(s)")
    if identity:
        print(
            f"{len(identity)} source-identity review(s) remain; answer attest_identity "
            "or keep_unverified before resuming Fetch."
        )
    print(f"next: {run_command('--run', args.run, '--resume', '--no-fetch')}")
    return 0


def _bulk_guided_proceed_args(args, task: dict):
    """Build one explicit guided waiver without changing not-found semantics."""
    browser_refs = [item["ref_id"] for item in task.get("references") or []]
    return argparse.Namespace(
        run=args.run,
        task=task["task_id"],
        file_path=None,
        text_file=None,
        ocr_text_file=None,
        url=None,
        not_found=task.get("kind") == "fetch",
        item_file=None,
        item_text_file=None,
        item_not_found=browser_refs if task.get("kind") == "browser_challenge" else None,
        source_tier="fulltext",
        guided_fetch=True,
        agent_identity=args.agent_identity,
        debug_override_artifact_integrity=args.debug_override_artifact_integrity,
        debug_override_reason=args.debug_override_reason,
    )


def cmd_guided_proceed(args) -> int:
    """Close every pending Fetch task as user-waived after guided recovery."""
    repo = tasks_module()._repo(args.run)
    try:
        pending = sorted(
            (repo.task_view(task.task_id) or {} for task in repo.list_tasks(slot="fetch")
             if task.status == "pending"),
            key=lambda task: task.get("task_id", ""),
        )
    finally:
        repo.close()
    retrieval = [
        task for task in pending
        if task.get("kind") in {"fetch", "browser_challenge"}
    ]
    identity = [
        task for task in pending
        if task.get("kind") == "source_identity_attestation"
    ]
    unsupported = [
        task.get("task_id", "") for task in pending
        if task.get("kind") not in {
            "fetch", "browser_challenge", "source_identity_attestation",
        }
    ]
    if unsupported:
        raise SystemExit("guided Fetch proceed cannot waive non-retrieval tasks: " + ", ".join(unsupported))
    if not retrieval:
        print("no pending retrieval Fetch tasks to close")
        print(
            f"{len(identity)} source-identity review(s) remain; answer attest_identity "
            "or keep_unverified before resuming Fetch."
        )
        return 0
    for task in retrieval:
        tasks_module().cmd_answer_fetch(_bulk_guided_proceed_args(args, task))
    print(f"closed {len(retrieval)} pending Fetch task(s) as user waived")
    if identity:
        print(
            f"{len(identity)} source-identity review(s) remain; answer attest_identity "
            "or keep_unverified before resuming Fetch."
        )
    return 0


def _identity_skip_args(args, task: dict):
    """Build one explicit keep-unverified answer for an identity task."""
    return argparse.Namespace(
        run=args.run,
        task=task["task_id"],
        target_sha256=task["target_sha256"],
        action="keep-unverified",
        reason=args.reason,
        source_text=None,
        source_text_file=None,
        title=None,
        doi=None,
        ref=None,
        claim=None,
        agent_identity=args.agent_identity,
        debug_override_artifact_integrity=args.debug_override_artifact_integrity,
        debug_override_reason=args.debug_override_reason,
    )


def cmd_skip_identity(args) -> int:
    """Keep every pending source-identity review explicitly unverified."""
    if args.agent_identity is not None:
        raise SystemExit("source identity review skip requires the human operator")
    repo = tasks_module()._repo(args.run)
    try:
        pending = sorted(
            (
                repo.task_view(task.task_id) or {}
                for task in repo.list_tasks(status="pending")
                if task.task_kind == "source_identity_attestation"
            ),
            key=lambda task: task.get("task_id", ""),
        )
    finally:
        repo.close()
    if not pending:
        print("no pending source-identity tasks")
        return 0
    if any(
        not task.get("task_id") or not task.get("target_sha256")
        for task in pending
    ):
        raise SystemExit("pending source-identity task is missing its frozen target")
    for task in pending:
        tasks_module().cmd_answer_review(_identity_skip_args(args, task))
    print(
        f"skipped {len(pending)} pending source-identity task(s); "
        "their sources remain unverified"
    )
    print(f"next: {run_command('--run', args.run, '--resume')}")
    return 0
