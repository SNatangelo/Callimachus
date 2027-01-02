"""Sources source table rendering and source summary panel for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping
from functools import lru_cache

from core.gui.sources.outcomes import (
    OUTCOME_ICONS,
    OUTCOME_SEVERITY,
    live_result,
    outcome_color,
    worst_outcome,
)
from core.gui.sources.summary_sections import _looked_for_text
from core.gui.sources.summary_html import (
    _fetch_text_state,
    _source_summary_html,
    _source_summary_title,
)


def source_resolve_state(row):
    """Classify the persisted Resolve record; fail closed on anything else.

    No per-source "in progress" marker exists in the row data, so the
    only derivable states are identified, not identified and queued.
    """
    status = row.get("resolve_status")
    if not status:
        return "queued"
    return "identified" if status == "resolved" else "not_identified"


# Light/dark text colour per graded bibliographic verdict level (0 grey .. 5 red).
VERDICT_COLORS = {
    5: ("#b42318", "#ff8a80"), 4: ("#c2410c", "#ffa66b"), 3: ("#9a6500", "#ffc457"),
    2: ("#4d7c0f", "#b5e08c"), 1: ("#218447", "#5cc08a"), 0: ("#66769c", "#9faec4"),
}

# Light green is striped: grey for points nobody could check, yellow for a minor error.
VERDICT_ICONS = {1: "check", 2: "verified-partial"}


def source_verdict(row, text):
    """Return ``(label, level, notes)`` for one source row.

    ``level`` is ``None`` while the source is still queued for Resolve.  A
    resolved row without a recognised verdict fails closed to grey "not
    verified", never to a positive label.
    """
    if source_resolve_state(row) == "queued":
        return text["source_resolve_queued"], None, ""
    verdict = row.get("bibliographic_verdict")
    verdict = verdict if isinstance(verdict, Mapping) else {}
    level, key = verdict.get("level"), f"verdict_{verdict.get('code')}"
    if isinstance(level, bool) or level not in VERDICT_COLORS or key not in text:
        level, key = 0, "verdict_not_verified"
    notes = []
    for finding in verdict.get("findings") or ():
        finding = finding if isinstance(finding, Mapping) else {}
        params = finding.get("params") if isinstance(finding.get("params"), Mapping) else {}
        values = defaultdict(str, {
            name: ", ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value)
            for name, value in params.items()
        })
        values["field"] = text.get(f"verdict_field_{values['field']}", values["field"])
        template = text.get(f"verdict_finding_{finding.get('code')}")
        notes.append(template.format_map(values) if template else str(finding.get("code")))
    return text[key], level, "\n".join(notes)


@lru_cache(maxsize=None)
def _sourcestablecontroller_class(QtCore, QtWidgets):
    class SourcesTableController:
        def __init__(self, window, *, QtGui, source_detail_loader, text):
            self.window = window
            self.QtGui = QtGui
            self.source_detail_loader = source_detail_loader
            self.text = text

        def _render_sources(self):
            window = self.window
            QtGui = self.QtGui
            source_detail_loader = self.source_detail_loader
            text = self.text
            query = window.source_search.text().casefold().strip()
            selected = window.source_filter.currentText()
            selected_key = {text["all"]: "", text["fulltext"]: "fulltext", text["abstract"]: "abstract", text["no_text"]: "none"}.get(selected, "")
            selected_phase = str(
                window.source_phase_filter.currentData() or ""
            ).casefold()
            rows = []
            for appearance_order, row in enumerate(window._source_rows, start=1):
                parsed = row.get("parsed")
                if not isinstance(parsed, Mapping):
                    details = row.get("details")
                    parsed = details.get("parsed") if isinstance(details, Mapping) else {}
                if not isinstance(parsed, Mapping):
                    parsed = {}
                source_number = appearance_order
                for candidate in (row.get("ref_number"), parsed.get("ref_number")):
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
                availability = str(row.get("text") or row.get("availability") or row.get("tier") or "none").lower()
                haystack = " ".join(str(row.get(key, "")) for key in ("title", "source", "ref_id", "status", "result")).casefold()
                if query and query not in haystack:
                    continue
                from ..presentation.desktop_layout import matches_source
                if not matches_source(row, filters=getattr(window, "_atlas_filter_keys", ())):
                    continue
                if selected_key and availability != selected_key:
                    continue
                if selected_phase and str(row.get("phase") or "").casefold() != selected_phase:
                    continue
                rows.append((row, source_number))
            resolving_sort = (
                not window._display_run_done
                and getattr(window, "_atlas_current_phase", None) == "resolve"
                and not window._parse_pause_banner_active()
            )
            done_view = bool(window._display_run_done or window._current_report_path())
            if window._source_sort_column is not None:
                def sort_key(entry):
                    row, source_number = entry
                    if window._source_sort_column == 0:
                        return source_number
                    values = {
                        1: row.get("title") or row.get("source") or row.get("raw_entry") or text["unavailable"],
                        2: row.get("phase") or text["unavailable"],
                        3: row.get("status") or text["unavailable"],
                        4: row.get("text") or row.get("availability") or row.get("tier") or text["unavailable"],
                        5: row.get("risk_signal") or "",
                        6: (
                            source_verdict(row, text)[0]
                            if resolving_sort else row.get("review_labels") or ""
                        ),
                        7: (
                            window._source_outcome_cell(row)[0] if done_view
                            else live_result(row, text) or text["unavailable"]
                        ),
                    }
                    return str(values.get(window._source_sort_column, "")).casefold()

                rows.sort(
                    key=sort_key,
                    reverse=not window._source_sort_ascending,
                )
            if window._source_visible_count <= 0:
                window._source_visible_count = window._page_batch_size(window.source_table)
            more_available = (
                window._source_paging.next_offset < window._source_paging.page_total
                if window._source_page_mode and not window._source_query_active()
                else window._source_paging.query_has_more if window._source_page_mode
                else len(rows) > window._source_visible_count
            )
            window.source_more_button.setVisible(more_available)
            visible_rows = rows[:window._source_visible_count]
            new_ids = [str(row.get("ref_id") or "") for row, _number in visible_rows]
            new_id_set = set(new_ids)
            old_ids = []
            for index in range(window.source_table.rowCount()):
                item = window.source_table.item(index, 0)
                payload = (
                    item.data(QtCore.Qt.ItemDataRole.UserRole)
                    if item is not None else None
                )
                old_ids.append(
                    str(payload.get("ref_id") or "")
                    if isinstance(payload, Mapping) else ""
                )
            stable_ids = (
                all(new_ids) and len(set(new_ids)) == len(new_ids)
            )
            same_visible_rows = (
                len(old_ids) == len(new_ids)
                and old_ids == new_ids
                and (not new_ids or stable_ids)
            )
            current_row = window.source_table.currentRow()
            current_payload = (
                window.source_table.item(current_row, 0).data(
                    QtCore.Qt.ItemDataRole.UserRole
                )
                if current_row >= 0 and window.source_table.item(current_row, 0) is not None
                else None
            )
            current_ref_id = (
                str(current_payload.get("ref_id") or "")
                if isinstance(current_payload, Mapping) else ""
            )
            if not same_visible_rows:
                if window._detail_dialog is not None:
                    detail_ref_id = str(window._detail_dialog[2].get("ref_id") or "")
                    if detail_ref_id not in new_id_set:
                        window._detail_dialog[0].close()
                window.source_table.setRowCount(len(visible_rows))
            resolving = (
                not window._display_run_done
                and getattr(window, "_atlas_current_phase", None) == "resolve"
            )
            # From Fetch onwards the Text column shows the recorded Fetch
            # outcome (theme colour and icon), not the pre-Fetch light badge.
            fetching = (
                not window._display_run_done
                and getattr(window, "_atlas_current_phase", None) in {"fetch", "verify", "report"}
            )
            for index, (row, source_number) in enumerate(visible_rows):
                raw_availability = str(
                    row.get("text")
                    or row.get("availability")
                    or row.get("tier")
                    or "none"
                ).lower()
                availability = {
                    "fulltext": text["fulltext"],
                    "abstract": text["abstract"],
                    "none": text["no_text"],
                }.get(raw_availability, raw_availability)
                raw_status = str(row.get("status") or "")
                result_value = live_result(row, text)
                has_open_verification_pairs = row.get("verification_pending") is True
                has_active_verification_pair = row.get("verification_in_progress") is True
                if (
                    str(row.get("phase") or "").casefold() == "verify"
                    and raw_status.casefold() == "in_corso"
                    and has_active_verification_pair
                ):
                    result_value = (
                        f"{result_value} · {text['status_running']}"
                        if result_value else text["status_running"]
                    )
                elif (
                    getattr(window, "_atlas_current_phase", None) == "verify"
                    and not has_active_verification_pair
                    and (
                        has_open_verification_pairs
                        or not result_value
                    )
                ):
                    result_value = (
                        f"{result_value} · {text['status_waiting']}"
                        if result_value and has_open_verification_pairs
                        else result_value or text["status_waiting"]
                    )
                status = {
                    "completato": f"✓ {text['status_complete']}",
                    "in_corso": (
                        f"{'◐◓◑◒'[window._spinner_frame % 4]} {text['status_running']}"
                    ),
                    "richiede_intervento": f"! {text['status_action_required']}",
                    "in_attesa": f"○ {text['status_waiting']}",
                }.get(raw_status.casefold(), raw_status or text["unavailable"])
                parse_paused = window._parse_pause_banner_active()
                resolve_state = (
                    window._source_resolve_state(row)
                    if resolving and not parse_paused else None
                )
                # After Resolve the graded verdict stays the Sources review label.
                verdict_view = bool(resolve_state) or (
                    not resolving and not parse_paused and bool(row.get("resolve_status"))
                )
                review_cell = (
                    text["source_review_to_decide"]
                    if parse_paused and (
                        row.get("parse_review_pending") is True
                        or str(row.get("ref_id") or "") in window._parse_review_ref_ids
                    )
                    else text["source_review_read"] if parse_paused
                    else source_verdict(row, text)[0] if verdict_view
                    else " · ".join(str(value) for value in (row.get("risk_signal"), row.get("review_labels")) if value)
                )
                outcome_cell = None
                if done_view:
                    # Completed run: the worst recorded outcome represents the source.
                    outcome_cell = window._source_outcome_cell(row)
                    result_value = outcome_cell[0]
                fetch_state = (
                    _fetch_text_state(
                        row.get("availability"),
                        row.get("fetch_task_pending") is True,
                        row.get("text_availability"),
                    ) if fetching or done_view else None
                )
                if done_view and fetch_state == "queued":
                    # Nothing is queued once the run is complete: no text was kept.
                    fetch_state = "none"
                if fetch_state:
                    availability = {
                        "fulltext": text["fulltext"],
                        "abstract": text["abstract"],
                        "queued": text["source_text_queued"],
                        "to_provide": text["source_text_to_provide"],
                        "none": text["no_text"],
                    }[fetch_state]
                values = (source_number, row.get("title") or row.get("source") or row.get("raw_entry") or text["unavailable"], row.get("phase") or text["unavailable"], status, availability, row.get("risk_signal") or "", review_cell, result_value or text["unavailable"], text["details"])
                for column, value in enumerate(values):
                    item = (
                        window.source_table.item(index, column)
                        if same_visible_rows else None
                    )
                    if item is None:
                        item = QtWidgets.QTableWidgetItem()
                        window.source_table.setItem(index, column, item)
                    cell_text = str(value)
                    if item.text() != cell_text:
                        item.setText(cell_text)
                    if column == 0:
                        payload = dict(row)
                        if item.data(QtCore.Qt.ItemDataRole.UserRole) != payload:
                            item.setData(QtCore.Qt.ItemDataRole.UserRole, payload)
                    background = QtGui.QBrush()
                    foreground = QtGui.QBrush()
                    tooltip = ""
                    show_risk_icon = False
                    if column in {3, 4}:
                        normalized = raw_status.casefold() if column == 3 else raw_availability
                        color = (
                            "#d9f5e4"
                            if normalized in {"completato", "fulltext"}
                            else "#fff0c7"
                            if normalized in {
                                "in_corso",
                                "richiede_intervento",
                                "abstract",
                            }
                            else "#e8edf4"
                        )
                        if not window._dark:
                            # Light tints only: dark ink on the dark surface is unreadable.
                            background = QtGui.QBrush(QtGui.QColor(color))
                            foreground = QtGui.QBrush(QtGui.QColor("#18202a"))
                    fetch_icon_key = None
                    if column == 4 and fetch_state:
                        fetch_color = (
                            ("#5cc08a" if window._dark else "#218447")
                            if fetch_state == "fulltext"
                            else ("#e3a51c" if window._dark else "#9a6500")
                            if fetch_state in {"to_provide", "none"}
                            else ("#9faec4" if window._dark else "#66769c")
                        )
                        background = QtGui.QBrush()
                        foreground = QtGui.QBrush(QtGui.QColor(fetch_color))
                        fetch_icon_key = ({
                            "fulltext": "file", "abstract": "pages", "queued": "history",
                            "to_provide": "alert", "none": "alert",
                        }[fetch_state], fetch_color)
                    if column == 6 and parse_paused and review_cell == text["source_review_to_decide"]:
                        foreground = QtGui.QBrush(QtGui.QColor("#ffc457" if window._dark else "#9a6500"))
                        if not window._dark:
                            # Dark mode keeps the amber text only: a tint on
                            # the dark surface reads as a dull olive.
                            background = QtGui.QBrush(QtGui.QColor(154, 101, 0, 18))
                    if column == 5 and value:
                        foreground = QtGui.QBrush(QtGui.QColor("#b42318"))
                        tooltip = str(row.get("risk_tooltip") or "")
                    if column == 1:
                        # A long title is elided with "…": the tooltip keeps it whole.
                        tooltip = str(value)
                    if column == 1 and row.get("risk_signal"):
                        show_risk_icon = True
                        tooltip = str(value) + "\n" + str(row.get("risk_tooltip") or row["risk_signal"])
                    if column == 6 and parse_paused and review_cell == text["source_review_read"]:
                        foreground = QtGui.QBrush(QtGui.QColor("#9faec4" if window._dark else "#66769c"))
                    if column == 0:
                        # Quiet row number: right-aligned, muted (header is empty).
                        foreground = QtGui.QBrush(QtGui.QColor(
                            "#9faec4" if window._dark else "#66769c"
                        ))
                        number_alignment = (
                            QtCore.Qt.AlignmentFlag.AlignRight
                            | QtCore.Qt.AlignmentFlag.AlignVCenter
                        )
                        if item.textAlignment() != number_alignment:
                            item.setTextAlignment(number_alignment)
                    resolve_icon_key = fetch_icon_key
                    if column == 6 and verdict_view:
                        _label, verdict_level, tooltip = source_verdict(row, text)
                        resolve_color = VERDICT_COLORS[verdict_level or 0][1 if window._dark else 0]
                        foreground = QtGui.QBrush(QtGui.QColor(resolve_color))
                        resolve_icon_key = (
                            "history" if verdict_level is None
                            else "verified-minor" if verdict_level == 2
                            and row["bibliographic_verdict"]["code"] == "verified_minor_error"
                            else VERDICT_ICONS.get(verdict_level, "alert"),
                            resolve_color,
                        )
                    elif column == 6 and value and not parse_paused:
                        foreground = QtGui.QBrush(QtGui.QColor(
                            "#b42318" if row.get("risk_signal") else "#b15c00"
                        ))
                        tooltip = "\n".join(str(value) for value in (
                            row.get("risk_tooltip"), row.get("review_tooltip")
                        ) if value)
                    if column == 7 and outcome_cell is not None:
                        outcome_label, outcome_key, outcome_tip, outcome_icon = outcome_cell
                        tooltip = outcome_tip
                        if outcome_icon:
                            outcome_hex = outcome_color(outcome_key, dark=window._dark)
                            foreground = QtGui.QBrush(QtGui.QColor(outcome_hex))
                            resolve_icon_key = (OUTCOME_ICONS[outcome_key], outcome_hex)
                    if item.background() != background:
                        item.setBackground(background)
                    if item.foreground() != foreground:
                        item.setForeground(foreground)
                    if item.toolTip() != tooltip:
                        item.setToolTip(tooltip)
                    current_icon = item.icon()
                    if resolve_icon_key is not None:
                        cache = window.__dict__.setdefault("_resolve_icon_cache", {})
                        if resolve_icon_key not in cache:
                            from ..presentation.icons import icon as atlas_icon
                            cache[resolve_icon_key] = atlas_icon(
                                QtCore, QtGui, *resolve_icon_key, 16
                            )
                        icon_marker = "{}:{}".format(*resolve_icon_key)
                        if item.data(QtCore.Qt.ItemDataRole.UserRole + 1) != icon_marker:
                            item.setIcon(cache[resolve_icon_key])
                            item.setData(QtCore.Qt.ItemDataRole.UserRole + 1, icon_marker)
                    elif column in {4, 6, 7} and item.data(QtCore.Qt.ItemDataRole.UserRole + 1) is not None:
                        item.setIcon(QtGui.QIcon())
                        item.setData(QtCore.Qt.ItemDataRole.UserRole + 1, None)
                    elif show_risk_icon and current_icon.isNull():
                        from ..presentation.icons import icon as atlas_icon
                        item.setIcon(atlas_icon(QtCore, QtGui, "shield", "#b42318", 18))
                    elif not show_risk_icon and not current_icon.isNull():
                        item.setIcon(QtGui.QIcon())
            if not same_visible_rows:
                window.source_table.clearSelection()
                window.source_table.setCurrentCell(-1, -1)
                if current_ref_id and current_ref_id in new_ids:
                    # Identity changed, so do not leave the old row index
                    # pointing at a different source after sorting/filtering.
                    window.source_table.setCurrentCell(new_ids.index(current_ref_id), 0)
            if window._detail_dialog is not None:
                detail_ref_id = window._detail_dialog[2].get("ref_id")
                if str(detail_ref_id or "") in new_id_set:
                    latest = next(
                        row for row, _number in visible_rows
                        if row.get("ref_id") == detail_ref_id
                    )
                    details = window._detail_dialog[2].get("details")
                    def panel_signature(source):
                        return (
                            source.get("availability"),
                            bool(source.get("fetch_task_pending")),
                            source.get("text_availability"),
                            bool(source.get("verification_pending")),
                            bool(source.get("verification_in_progress")),
                            source.get("verification_closed_pairs"),
                            source.get("result") or source.get("verdict"),
                        )

                    panel_changed = (
                        bool(window._detail_dialog[2].get("resolve_status"))
                        != bool(latest.get("resolve_status"))
                        or panel_signature(window._detail_dialog[2])
                        != panel_signature(latest)
                    )
                    window._detail_dialog[2].update(dict(latest))
                    if details is not None:
                        window._detail_dialog[2]["details"] = details
                    if (
                        panel_changed and source_detail_loader is not None
                        and window._run_dir and window._background_loading
                    ):
                        # The source moved on (resolved, retrieved or judged):
                        # refresh the cached panel off the UI thread so it stops
                        # showing the earlier state.
                        window._detail_dialog[2].pop("_detail_retries", None)
                        window._detail_dialog[0].reload_source_detail()
            from ..presentation.desktop_layout import update_outcome_summary
            update_outcome_summary(window, text)
            window._update_source_detail_navigation()

        def _source_outcome_cell(self, row):
            """(label, outcome, tooltip, show_icon) for a completed run's Outcome cell.

            Unknown recorded parts are never hidden: shown verbatim when no known
            outcome exists, and listed in the tooltip otherwise.
            """
            text = self.text
            from ..presentation.desktop_layout import source_row_outcomes
            known, unknown = source_row_outcomes(row)
            if known:
                worst = worst_outcome(known)
                # An overclaim is a partial with its own name.
                partial_labels = [
                    text["claim_outcome_overclaim" if name == "overclaim"
                         else "source_outcome_partial"]
                    for name in row.get("partial_names") or ("partial",)
                ]
                labels = [
                    label for outcome in OUTCOME_SEVERITY if outcome in known
                    for label in (partial_labels if outcome == "partial"
                                  else [text[f"source_outcome_{outcome}"]])
                ]
                label = (labels[0] if worst == "partial" and len(partial_labels) == 1
                         else text[f"source_outcome_{worst}"])
                tooltip = []
                if len(labels) > 1:
                    tooltip.append(text["outcome_tooltip_several"].format(
                        outcomes=", ".join(labels)))
                if label == text["claim_outcome_overclaim"]:
                    tooltip.append(text["claim_outcome_overclaim_hint"])
                tooltip.extend(unknown)
                return label, worst, "\n".join(tooltip), True
            if unknown:
                return ", ".join(unknown), None, "", False
            return text["source_outcome_none"], None, "", True

        def _render_source_summary(self, view, row):
            window = self.window
            QtGui = self.QtGui
            text = self.text
            detail = getattr(window, "_detail_dialog", None)
            is_open_detail = detail is not None and detail[1] is view
            compact = bool(
                is_open_detail
                and getattr(window, "_atlas_source_detail_compact", False)
            )
            if is_open_detail:
                heading = detail[0].findChild(
                    QtWidgets.QLabel, "sourceDetailHeadingTitle",
                )
                if heading is not None:
                    heading.setText(_source_summary_title(row, text))
                    header = heading.parentWidget()
                    if header is not None:
                        window._sync_source_detail_heading_alignment(header)
                row["_source_summary_heading_in_view"] = compact
            row["_summary_text_looked_for"] = _looked_for_text(window)
            view.setHtml(_source_summary_html(
                row, text, dark=window._dark, font_size=window._font_size,
                include_title=not is_open_detail or compact,
                compact_metadata=view.viewport().width() < max(420, window._font_size * 28),
                run_phase=(
                    None if window._display_run_done
                    else getattr(window, "_atlas_current_phase", None)
                ),
            ))
            from ..sources.summary_html import summary_label_tab_width
            option = view.document().defaultTextOption()
            option.setTabStopDistance(summary_label_tab_width(text, window._font_size))
            view.document().setDefaultTextOption(option)
            from ..sources.summary_view import configure_summary_frames, mark_field_rows
            configure_summary_frames(view, dark=window._dark)
            mark_field_rows(view)
            if hasattr(view, "configure_summary_reflow"):
                view.configure_summary_reflow(
                    lambda: window._render_source_summary(view, row),
                    max(420, window._font_size * 28),
                )
            block = view.document().begin()
            while block.isValid():
                block_format = block.blockFormat()
                if block.blockFormat().headingLevel() and not block.begin().atEnd():
                    character = block.begin().fragment().charFormat()
                    # Qt adds a relative heading scale even with an explicit
                    # pixel size. Keep the intended, accessible Guide type scale.
                    character.clearProperty(QtGui.QTextFormat.Property.FontSizeAdjustment)
                    cursor = QtGui.QTextCursor(block)
                    cursor.select(QtGui.QTextCursor.SelectionType.BlockUnderCursor)
                    cursor.setCharFormat(character)
                if block.text().strip() and block_format.headingLevel() == 0:
                    block_format.setLineHeight(
                        160.0,
                        QtGui.QTextBlockFormat.LineHeightTypes.ProportionalHeight.value,
                    )
                    QtGui.QTextCursor(block).setBlockFormat(block_format)
                block = block.next()

        def _sync_source_detail_heading_alignment(self, header):
            title = header.findChild(QtWidgets.QLabel, "sourceDetailHeadingTitle")
            close = header.findChild(QtWidgets.QToolButton, "sourceDetailClose")
            if title is None or close is None:
                return
            button_height = close.height() or close.sizeHint().height()
            text_height = title.fontMetrics().height()
            top_inset = max(0, int(round((button_height - text_height) / 2)))
            margins = title.contentsMargins()
            if margins.top() != top_inset:
                title.setContentsMargins(
                    margins.left(), top_inset, margins.right(), margins.bottom(),
                )

        def _connect_source_summary_links(self, view, row):
            window = self.window
            view.setOpenLinks(False)
            view.anchorClicked.connect(
                lambda url, target=view, source_row=row:
                window._toggle_source_summary_verdict(target, source_row, url)
            )

    return SourcesTableController


def build_sources_table_controller(window, QtCore, QtWidgets, **dependencies):
    return _sourcestablecontroller_class(QtCore, QtWidgets)(window, **dependencies)
