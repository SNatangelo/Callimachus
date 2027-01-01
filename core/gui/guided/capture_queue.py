# core/gui/guided/capture_queue.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch identity review and browser-capture queue (controller delegated to by the window)."""
from __future__ import annotations

from functools import lru_cache
import re
from pathlib import Path

from .recorded_reasons import shown_reason
from .theme import _identity_review_colors, _status_foregrounds


def _format_byte_count(count: int) -> str:
    """Human-readable size for the supplied-source row (existing byte count only)."""
    if count < 1024:
        return f"{count} B"
    value = float(count)
    for unit in ("KB", "MB", "GB"):
        value /= 1024
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}"
    return f"{count} B"


@lru_cache(maxsize=None)
def build_capture_queue_controller(QtGui, QtWidgets, pending_identity_decisions, pending_task_captures, ack_task_capture, ack_identity_decision):
    class CaptureQueueController:
        def __init__(self, window, labels):
            self._window = window
            self._labels = labels

        def set_identity_selection_style(self, ref_id: str | None):
            window = self._window
            stylesheet = ""
            if ref_id is not None and window._model.identity_review(ref_id) is not None:
                background, foreground, _ = _identity_review_colors(dark=window._dark_theme)
                stylesheet = (
                    f"QTableWidget {{ selection-background-color: {background}; "
                    f"selection-color: {foreground}; }}"
                )
            if window.table.styleSheet() != stylesheet:
                window.table.setStyleSheet(stylesheet)

        def show_identity_review(self, ref_id: str):
            window = self._window
            labels = self._labels
            review = window._model.identity_review(ref_id)
            if review is None:
                if window.tabs.currentIndex() == window._identity_review_tab:
                    window.tabs.setCurrentIndex(0)
                window.tabs.setTabEnabled(window._identity_review_tab, False)
                window.tabs.setTabIcon(window._identity_review_tab, QtGui.QIcon())
                window.tabs.tabBar().setTabTextColor(window._identity_review_tab, QtGui.QColor())
                window.identity_review_panel.setVisible(False)
                return
            citation_kind = review.get("citation_label_kind")
            citation_key = (
                "guided_fetch_identity_cited_title"
                if citation_kind == "Cited title"
                else "guided_fetch_identity_citation"
            )
            source_tier = review.get("source_tier")
            source_tier_label = (
                labels[source_tier]
                if source_tier in {"fulltext", "abstract"}
                else labels["guided_fetch_identity_unavailable"]
            )
            facts = [
                labels["guided_fetch_identity_required"].format(
                    number=window._model.row(ref_id).ref_number
                ),
                f"{labels[citation_key]}: {review.get('citation_label') or labels['guided_fetch_identity_unavailable']}.",
                f"{labels['guided_fetch_identity_resolved_title']}: {review.get('resolved_title') or labels['guided_fetch_identity_unavailable']}.",
                f"{labels['guided_fetch_identity_resolved_identifier']}: {review.get('resolved_identifier') or labels['guided_fetch_identity_unavailable']}.",
                f"{labels['guided_fetch_identity_source_tier']}: {source_tier_label}.",
                f"{labels['guided_fetch_identity_target_sha256']}: {review['target_sha256']}.",
            ]
            source_identity = review.get("source_identity")
            if isinstance(source_identity, dict):
                source_facts = ", ".join(
                    f"{key}: {value}"
                    for key, value in source_identity.items()
                    if value is not None
                )
                if source_facts:
                    facts.append(
                        f"{labels['guided_fetch_identity_source_identity']}: {source_facts}."
                    )
            if not window._identity_review_allowed:
                facts.append(labels["guided_fetch_identity_operator_required"])
            display_facts = "\n".join(
                re.sub(
                    r"\S{33,}",
                    lambda match: "\u200b".join(
                        match.group(0)[index:index + 28]
                        for index in range(0, len(match.group(0)), 28)
                    ),
                    fact,
                )
                for fact in facts
            )
            window.identity_review_facts.setText(display_facts)
            window.identity_review_facts.setToolTip("\n".join(facts))
            window.identity_queue_guidance.setText(
                labels["guided_fetch_identity_queue_guidance"]
            )
            window.identity_review_panel.setVisible(True)
            window.tabs.setTabEnabled(window._identity_review_tab, True)
            window.tabs.setTabIcon(
                window._identity_review_tab,
                window.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_MessageBoxWarning),
            )
            window.tabs.tabBar().setTabTextColor(
                window._identity_review_tab,
                QtGui.QColor(_status_foregrounds(dark=window._dark_theme)["amber"]),
            )
            window.tabs.setCurrentIndex(window._identity_review_tab)

        def pending_identity_reviews(self):
            window = self._window
            pending = []
            for row in window._model.rows():
                review = window._model.identity_review(row.ref_id)
                if review is not None:
                    pending.append((row.ref_id, row.ref_number, review))
            return pending

        def identity_operation_busy(self) -> bool:
            window = self._window
            return bool(window._identity_decisions_in_progress)

        def drain_browser_capture_queue(self):
            window = self._window
            labels = self._labels
            if window._library_refresh_closing:
                return
            window._refresh_guided_session_lease()
            window._refresh_browser_extension_status()
            if not window.isEnabled():
                return
            window._schedule_pending_proceed_resume()
            if window._browser_capture_completion_pending:
                window._retry_browser_capture_completion()
                return
            if window._proceed_preparing:
                return
            try:
                captures = pending_task_captures(
                    window._run_dir, service=window._browser_capture_service
                )
                for capture in captures:
                    capture_id = capture.get("capture_id")
                    if capture.get("status") == "awaiting_desktop_stage":
                        if (
                            capture_id not in window._capture_ids_in_progress
                            and not window._preflight_busy()
                        ):
                            window._review_browser_capture(capture)
                            return
                for decision in pending_identity_decisions(
                    window._run_dir, service=window._browser_capture_service
                ):
                    if decision.get("decision_id") in window._identity_decisions_in_progress:
                        continue
                    window._apply_browser_identity_decision(decision)
                    return
            except Exception as exc:
                window.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_capture_queue_error",
                        "Browser capture queue: {error}",
                    ).format(error=exc), 15_000
                )
            window._queue_library_refresh()

        def live_task_matches_capture(self, capture, *, expected_status="pending"):
            window = self._window
            from core.infra.db.repository import RunRepository

            repo = RunRepository.open_readonly(window._run_dir)
            try:
                task_id = capture.get("task_id")
                task = repo.get_task(task_id) if isinstance(task_id, str) else None
                task_payload = task.task_payload if task is not None else {}
                task_refs = [task.ref_id] if task is not None and task.ref_id else []
                if task is not None and task.task_kind == "browser_challenge":
                    references = task_payload.get("references")
                    task_refs = [
                        item.get("ref_id") for item in references
                        if isinstance(item, dict) and isinstance(item.get("ref_id"), str)
                    ] if isinstance(references, list) else []
                return bool(
                    task is not None
                    and task.status == expected_status
                    and task.generation == capture.get("task_generation")
                    and task.slot == "fetch"
                    and task.task_kind in {"fetch", "browser_challenge"}
                    and capture.get("ref_id") in task_refs
                )
            finally:
                repo.close()

        def review_browser_capture(self, capture):
            window = self._window
            capture_id = capture.get("capture_id")
            ref_id = capture.get("ref_id")
            if not isinstance(capture_id, str) or not isinstance(ref_id, str):
                return
            if Path(str(capture.get("run_dir") or "")).expanduser().resolve() != Path(window._run_dir).expanduser().resolve():
                window._reject_browser_capture(capture_id, "capture is bound to a different run")
                return
            if (
                capture.get("role") != "main"
                or capture.get("operator_confirmed") is not True
                or capture.get("task_kind") not in {"fetch", "browser_challenge"}
                or capture.get("source_tier") not in {"fulltext", "abstract"}
            ):
                window._reject_browser_capture(
                    capture_id,
                    "capture is not an explicitly confirmed main source for a pending Fetch task",
                )
                return
            try:
                if not window._live_task_matches_capture(capture):
                    window._reject_browser_capture(
                        capture_id, "the bound Fetch task or generation is no longer pending"
                    )
                    return
            except Exception as exc:
                window._reject_browser_capture(capture_id, f"could not verify the pending Fetch task: {exc}")
                return
            file_path = capture.get("file_path")
            expected_sha256 = capture.get("sha256")
            if not isinstance(file_path, str) or not isinstance(expected_sha256, str):
                window._reject_browser_capture(capture_id, "capture file or SHA-256 is missing")
                return
            if not window._model.can_submit_source(ref_id):
                window._reject_browser_capture(capture_id, "the Fetch action is no longer pending")
                return
            window._capture_ids_in_progress.add(capture_id)
            try:
                window._queue_preflight(
                    "extension_capture", file_path, capture["source_tier"],
                    ref_id=ref_id, capture=dict(capture), expected_sha256=expected_sha256,
                )
            except Exception as exc:
                window._capture_ids_in_progress.discard(capture_id)
                window._reject_browser_capture(capture_id, str(exc))

        def reject_browser_capture(self, capture_id, reason):
            window = self._window
            labels = self._labels
            try:
                ack_task_capture(
                    capture_id, "rejected", reason=reason,
                    service=window._browser_capture_service,
                )
            except Exception as exc:
                window.statusBar().showMessage(labels.get(
                    "guided_fetch_capture_reject_failed",
                    "Could not reject browser capture: {error}",
                ).format(error=exc), 15_000)
            window.statusBar().showMessage(labels.get(
                "guided_fetch_capture_rejected",
                "Browser capture rejected: {reason}",
            ).format(reason=shown_reason(reason, labels)), 15_000)

        def identity_decision_is_live(self, decision):
            window = self._window
            from core.infra.db.repository import RunRepository

            repo = RunRepository.open_readonly(window._run_dir)
            try:
                task = repo.get_task(decision.get("task_id"))
                if (
                    task is None
                    or task.status != "pending"
                    or task.generation != decision.get("task_generation")
                    or task.slot != "fetch"
                    or task.task_kind != "source_identity_attestation"
                    or task.ref_id != decision.get("ref_id")
                ):
                    return False
                source_text_id = (task.task_payload or {}).get("source_text_id")
                if not isinstance(source_text_id, str) or not source_text_id:
                    return False
                target = repo.source_identity_attestation_target(
                    ref_id=task.ref_id, source_text_id=source_text_id
                )
                return target.get("target_sha256") == decision.get("target_sha256")
            finally:
                repo.close()

        def apply_browser_identity_decision(self, decision):
            window = self._window
            labels = self._labels
            decision_id = decision.get("decision_id")
            if not isinstance(decision_id, str):
                return
            if (
                Path(str(decision.get("run_dir") or "")).expanduser().resolve()
                != Path(window._run_dir).expanduser().resolve()
            ):
                try:
                    ack_identity_decision(
                        decision_id, "rejected", reason="identity decision is bound to a different run",
                        service=window._browser_capture_service,
                    )
                except Exception:
                    pass
                return
            if not window._identity_review_allowed or window._submit_identity_review is None:
                window.statusBar().showMessage(labels.get(
                    "guided_fetch_identity_human_required",
                    "A human operator must submit this identity decision.",
                ), 15_000)
                return
            if not window._identity_decision_is_live(decision):
                try:
                    ack_identity_decision(
                        decision_id, "rejected",
                        reason="the bound identity task, generation, or source hash is no longer pending",
                        service=window._browser_capture_service,
                    )
                except Exception:
                    pass
                return
            window._identity_decisions_in_progress.add(decision_id)
            try:
                window._submit_identity_review(
                    decision["ref_id"], decision["action"],
                    decision["target_sha256"], decision["reason"],
                    expected_task_id=decision["task_id"],
                    expected_task_generation=decision["task_generation"],
                )
                ack_identity_decision(
                    decision_id, "answered", service=window._browser_capture_service
                )
                window._refresh_inventory_preserving_navigation(window._inventory_loader(window._run_dir))
                window.statusBar().showMessage(labels.get(
                    "guided_fetch_identity_decision_recorded",
                    "Browser identity decision recorded.",
                ), 10_000)
            except ValueError as exc:
                try:
                    ack_identity_decision(
                        decision_id, "rejected", reason=str(exc),
                        service=window._browser_capture_service,
                    )
                except Exception:
                    pass
                window.statusBar().showMessage(labels.get(
                    "guided_fetch_identity_decision_rejected",
                    "Identity decision rejected: {error}",
                ).format(error=exc), 15_000)
            except Exception as exc:
                window.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_identity_decision_unconfirmed",
                        "Identity decision was not acknowledged: {error}",
                    ).format(error=exc), 15_000
                )
            finally:
                window._identity_decisions_in_progress.discard(decision_id)

        def mark_queued(
            self, ref_id: str, source_name: str, *, audit_path: str | None = None,
            source_tier: str | None = None, ocr_pending: bool = False,
            preserve_navigation: bool = False,
        ):
            window = self._window
            window._queued_sources[ref_id] = (source_name, audit_path)
            if source_tier in ("fulltext", "abstract"):
                window._staged_source_tiers[ref_id] = source_tier
            else:
                window._staged_source_tiers.pop(ref_id, None)
            window._ocr_row_status.pop(ref_id, None)
            if ocr_pending:
                window._staged_ocr_refs.add(ref_id)
            else:
                window._staged_ocr_refs.discard(ref_id)
            window._render_rows(
                select_ref_id=window._current_ref_id if preserve_navigation else ref_id
            )
            window._selected()
            window._show_queued_status(window._current_ref_id or ref_id)

        def discard_queued_source(self):
            window = self._window
            labels = self._labels
            if window._proceed_preparing:
                return
            ref_id = window._current_ref_id
            if ref_id is None:
                return
            mutation = window._source_mutation_for_ref(ref_id)
            if mutation is not None:
                if (
                    mutation is not window._source_mutation_active_request
                    and mutation.get("action") == "stage"
                ):
                    window._source_mutation_queue = [
                        request for request in window._source_mutation_queue
                        if request.get("request_id") != mutation.get("request_id")
                    ]
                    window.statusBar().showMessage(
                        labels.get(
                            "guided_fetch_save_cancelled",
                            "Queued source save cancelled; any previously saved source is "
                            "unchanged.",
                        ),
                        10_000,
                    )
                    window._refresh_source_mutation_ui()
                else:
                    window.statusBar().showMessage(
                        labels.get(
                            "guided_fetch_source_operation_started",
                            "The source operation has started or is already queued; wait "
                            "for it to finish.",
                        ),
                        10_000,
                    )
                return
            if ref_id not in window._queued_sources:
                return
            if window._identity_operation_busy() or window._discard_source is None:
                return
            if (
                QtWidgets.QMessageBox.question(
                    window,
                    labels.get("guided_fetch_discard_title", "Discard provided source"),
                    labels.get(
                        "guided_fetch_discard_question",
                        "Discard this queued source? Its captured audit file will be kept, "
                        "but this reference will be waived if you proceed without "
                        "providing another source.",
                    ),
                )
                != QtWidgets.QMessageBox.StandardButton.Yes
            ):
                return
            if (
                window._source_mutation_for_ref(ref_id) is not None
                or window._identity_operation_busy()
                or window._proceed_preparing
            ):
                window.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_discard_changed",
                        "The source changed while the discard confirmation was open. "
                        "Review it again.",
                    ),
                    10_000,
                )
                return
            if not window._queue_source_discard(
                ref_id,
                source_path=window._queued_sources.get(ref_id, (None, None))[1],
            ):
                window.statusBar().showMessage(
                    labels.get(
                        "guided_fetch_source_operation_pending",
                        "A source operation is already pending for this reference.",
                    ),
                    10_000,
                )

        def supplied_source_meta(self, ref_id: str, audit_path) -> str:
            """Origin and size of the supplied source, from data already recorded."""
            window = self._window
            labels = self._labels
            parts = []
            origin = window._source_origin_by_ref.get(ref_id)
            if origin == "browser":
                parts.append(labels["guided_fetch_supplied_origin_chrome"])
            elif origin == "upload":
                parts.append(labels["guided_fetch_supplied_origin_upload"])
            size = (window._staged_source_records.get(ref_id) or {}).get("byte_count")
            if not isinstance(size, int) or isinstance(size, bool) or size < 0:
                size = None
                if audit_path:
                    try:
                        size = Path(audit_path).stat().st_size
                    except OSError:
                        size = None
            if size is not None:
                parts.append(_format_byte_count(size))
            return " · ".join(parts)

        def set_supplied_source_view(self, name=None, meta="", detail=""):
            """Show the supplied-source row, or the empty Open a source state."""
            window = self._window
            supplied = name is not None
            changed = window.supplied_source_group.isHidden() == supplied
            if supplied:
                window.supplied_source_name.set_full_text(name)
                window.supplied_source_name.setToolTip(name)
                window.supplied_source_meta.set_full_text(meta)
                window.supplied_source_meta.setVisible(bool(meta))
                window.supplied_source_meta.setToolTip(detail)
            window.supplied_source_group.setVisible(supplied)
            for widget in (
                window.upload_source_button, window.capture_hint,
                window.extension_status_box,
            ):
                widget.setVisible(not supplied)
            window.discard_source_button.setVisible(supplied)
            # Replace is the supplied-source form of the (now hidden) upload zone.
            window.replace_source_button.setEnabled(window.upload_source_button.isEnabled())
            if changed:
                window._update_action_layouts()

        def show_queued_status(self, ref_id: str):
            window = self._window
            labels = self._labels
            mutation = window._source_mutation_for_ref(ref_id)
            if mutation is not None and mutation.get("action") != "withdraw":
                active = mutation is window._source_mutation_active_request
                if mutation.get("action") == "stage":
                    source_name = mutation.get("display_name") or Path(
                        mutation.get("path") or "source"
                    ).name
                    retained = (
                        labels["guided_fetch_save_retained_note"]
                        if ref_id in window._queued_sources else ""
                    )
                    status_detail = labels[
                        "guided_fetch_save_active_detail" if active
                        else "guided_fetch_save_waiting_detail"
                    ].format(source=source_name, retained=retained)
                    window.capture_status.setText(
                        labels["guided_fetch_source_saving"] if active
                        else labels["guided_fetch_source_save_queued"]
                    )
                    window.capture_status.setToolTip(status_detail)
                    window.discard_source_button.setText(
                        labels["guided_fetch_source_saving"] if active else labels["guided_fetch_cancel_queued_save"]
                    )
                    window.discard_source_button.setToolTip(
                        labels["guided_fetch_cancel_queued_save_tooltip"]
                    )
                    window.discard_source_button.setEnabled(
                        not active and not window._identity_operation_busy()
                        and not window._proceed_preparing
                    )
                else:
                    window.capture_status.setText(labels["guided_fetch_source_discarding"])
                    window.capture_status.setToolTip(
                        labels["guided_fetch_source_discarding_tooltip"]
                    )
                    window.discard_source_button.setText(labels["guided_fetch_source_discarding"])
                    window.discard_source_button.setEnabled(False)
                window.capture_status.setVisible(True)
                if mutation.get("action") == "stage":
                    supplied_name = source_name
                else:
                    supplied_name = window._queued_sources.get(ref_id, (None, None))[0] or (
                        mutation.get("display_name")
                        or Path(mutation.get("path") or "source").name
                    )
                self.set_supplied_source_view(
                    supplied_name, window.capture_status.text(),
                    window.capture_status.toolTip(),
                )
                return
            queued = window._queued_sources.get(ref_id)
            if queued is None:
                window.capture_status_panel.setVisible(False)
                window.capture_status.setVisible(False)
                self.set_supplied_source_view()
                window.discard_source_button.setEnabled(False)
                window.discard_source_button.setText(labels["guided_fetch_discard"])
                window.discard_source_button.setToolTip(
                    labels.get(
                        "guided_fetch_discard_tooltip",
                        "Remove the queued source from this Guided fetch session without "
                        "deleting its audit capture.",
                    )
                )
                return
            source_name, audit_path = queued
            audit_suffix = (
                f" {labels['guided_fetch_saved_in_detail'].format(folder=Path(audit_path).parent.name)}"
                if audit_path else ""
            )
            ocr_status = window._ocr_row_status.get(ref_id, {}).get("status")
            if ocr_status == "done":
                status_text = labels["guided_fetch_queued_ocr_done_detail"].format(
                    source=source_name
                )
            elif ref_id in window._staged_ocr_refs or ocr_status in {"queued", "running", "failed"}:
                status_text = labels[
                    "guided_fetch_queued_ocr_pending_detail"
                ].format(source=source_name)
            else:
                status_text = labels["guided_fetch_queued_readable_detail"].format(
                    source=source_name
                )
            tier = window._readable_staged_tiers().get(ref_id)
            window.capture_status.setText(
                labels[tier] if tier else labels["guided_fetch_source_received"]
            )
            window.capture_status.setToolTip(
                f"{status_text}{audit_suffix}"
                + (
                    f"\n{labels['guided_fetch_audit_capture_saved_detail'].format(path=audit_path)}"
                    if audit_path else ""
                )
            )
            window.capture_status.setVisible(True)
            window.discard_source_button.setText(labels["guided_fetch_discard"])
            window.discard_source_button.setToolTip(
                labels.get(
                    "guided_fetch_discard_tooltip",
                    "Remove the queued source from this Guided fetch session without "
                    "deleting its audit capture.",
                )
            )
            self.set_supplied_source_view(
                source_name, self.supplied_source_meta(ref_id, audit_path),
                window.capture_status.toolTip(),
            )

    return CaptureQueueController
