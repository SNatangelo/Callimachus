# core/gui/guided/source_mutation_worker.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Serialized background worker that stages, discards, withdraws and refreshes Guided Fetch sources."""
from __future__ import annotations

from core.app.answer_withdrawal import WithdrawalUnconfirmed

from .files import _sha256_file, _source_file_stamp


def build_source_mutation_worker(QtCore, run_dir):
    class SourceMutationWorker(QtCore.QObject):
        finished = QtCore.Signal(object)

        def __init__(
            self, request, submit_source, discard_source, withdraw_answer, refresh_library,
            load_inventory,
        ):
            super().__init__()
            self._request = request
            self._submit_source = submit_source
            self._discard_source = discard_source
            self._withdraw_answer = withdraw_answer
            self._refresh_library = refresh_library
            self._load_inventory = load_inventory
            self.outcome = None

        @QtCore.Slot()
        def run(self):
            request = self._request
            try:
                inventory = None
                reused_refs = []
                draft_error = None
                resume_checks = ()
                if request["action"] == "stage":
                    expected_stamp = request.get("source_stamp")
                    if (
                        expected_stamp is not None
                        and _source_file_stamp(request["path"]) != expected_stamp
                    ):
                        raise ValueError(
                            "The source file changed after confirmation while waiting to be saved. "
                            "Confirm the current file again."
                        )
                    expected_sha256 = request.get("expected_capture_sha256")
                    if (
                        expected_sha256 is not None
                        and _sha256_file(request["path"]) != expected_sha256
                    ):
                        raise ValueError(
                            "The captured source changed after browser confirmation. "
                            "Capture it again before staging."
                        )
                    expected_task_id = request.get("expected_task_id")
                    expected_task_generation = request.get("expected_task_generation")
                    if expected_task_id is None:
                        self._submit_source(request["ref_id"], dict(request["payload"]))
                    else:
                        self._submit_source(
                            request["ref_id"], dict(request["payload"]),
                            expected_task_id=expected_task_id,
                            expected_task_generation=expected_task_generation,
                        )
                elif request["action"] == "discard":
                    self._discard_source(request["ref_id"])
                elif request["action"] == "withdraw":
                    draft_error, resume_checks = self._withdraw_answer(
                        request["task_id"],
                        expected_task_generation=request["task_generation"],
                    )
                elif request["action"] == "library_refresh":
                    reused_refs = self._refresh_library()
                else:
                    raise ValueError("Guided fetch source mutation is invalid")
                outcome = {
                    "request_id": request["request_id"], "error": None,
                    "inventory": inventory, "reused_ref_ids": reused_refs,
                    "draft_error": draft_error, "resume_checks": resume_checks,
                }
            except Exception as exc:
                detail = str(exc).strip()
                outcome = {
                    "request_id": request["request_id"],
                    "error": f"{type(exc).__name__}: {detail or 'source mutation failed'}",
                    "withdrawal_unconfirmed": isinstance(exc, WithdrawalUnconfirmed),
                }
            if request["action"] == "library_refresh" and (
                reused_refs or request.get("reload_inventory") or outcome.get("error")
            ):
                try:
                    outcome["inventory"] = self._load_inventory(run_dir)
                except Exception as exc:
                    previous = outcome.get("error") or ""
                    outcome["error"] = f"{previous} Inventory refresh: {exc}".strip()
            elif request["action"] == "withdraw":
                # Also after a refusal: the list on screen may be out of date.
                try:
                    outcome["inventory"] = self._load_inventory(run_dir)
                except Exception:
                    outcome["inventory"] = None  # the next Library refresh reloads it
            self.outcome = outcome
            self.finished.emit(outcome)

    return SourceMutationWorker
