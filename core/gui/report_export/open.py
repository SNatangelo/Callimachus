"""Report path resolution, selection and opening for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=None)
def _reportopencontroller_class(QtWidgets):
    class ReportOpenController:
        def __init__(self, window, *, export_report_callback, open_path_callback, text):
            self.window = window
            self.export_report_callback = export_report_callback
            self.open_path_callback = open_path_callback
            self.text = text

        def _current_run_exportable(self) -> bool:
            window = self.window
            export_report_callback = self.export_report_callback
            report_path = window._current_report_path()
            return bool(
                export_report_callback is not None
                and window._run_dir
                and window._display_run_done
                and window._display_references_only is False
                and report_path
                and Path(report_path).name == "report.html"
            )

        def _current_report_path(self) -> str | None:
            window = self.window
            if (window._background_loading and window._display_run_done
                    and window._snapshot_report_run == window._run_dir):
                return window._snapshot_report_path
            candidates = (
                [window._latest_run_row, *window._history_rows]
                if window._background_loading else window._history_rows
            )
            for row in candidates:
                if not isinstance(row, Mapping) or row.get("run_dir") != window._run_dir:
                    continue
                path = row.get("report_html_path")
                if (
                    row.get("phase") == "done"
                    and row.get("run_status") == "completed"
                    and row.get("report_html_present")
                    and isinstance(path, str) and path
                ):
                    return path
            return None

        def _ai_summary_enabled(self, run_dir: str) -> bool | None:
            """Whether this run was started with the summary; None when unreadable."""
            from core.report.ai_summary import load_run_summary_config

            try:
                return load_run_summary_config(run_dir).get("enabled") is True
            except (OSError, RuntimeError, ValueError):
                return None

        def _report_choice(self, run_dir: str, canonical_path: str):
            """The one report offered for this run, chosen without rebuilding anything."""
            from core.report.ai_summary import ReportChoice, report_to_open

            enabled = self.window._ai_summary_enabled(run_dir)
            if enabled:
                return report_to_open(run_dir, canonical_path)
            return ReportChoice(canonical_path, "off" if enabled is False else "unknown")

        def _shown_report_choice(self, run_dir: str, canonical_path: str):
            """The same choice for the notice, read again only when the files change.

            The notice is refreshed several times a minute; opening never uses this.
            """
            stamps = []
            canonical = Path(canonical_path)
            revisions = Path(run_dir) / "ai-summary" / "revisions"
            try:
                entries = sorted(revisions.iterdir()) if revisions.is_dir() else []
            except OSError:
                entries = []
            files = [canonical, canonical.with_name("report.md"), revisions]
            for entry in entries[-1:]:
                files += [entry, entry / "manifest.json", entry / "report.html"]
            for file in files:
                try:
                    stat = file.stat()
                    stamps.append((str(file), stat.st_size, stat.st_mtime_ns))
                except OSError:
                    stamps.append((str(file), None, None))
            window = self.window
            shown = window._last_report_choice
            if shown is None or shown[0] != stamps:
                window._last_report_choice = shown = (
                    stamps, self._report_choice(run_dir, canonical_path),
                )
            return shown[1]

        def _summary_in_progress(self) -> bool:
            """The checks are finished and the report, with its summary, is being written."""
            window = self.window
            return bool(
                window._process is not None and window._run_dir
                and not window._display_run_done
                and window._display_references_only is not True
                and getattr(window, "_atlas_current_phase", None) == "report"
                and window._ai_summary_enabled(window._run_dir)
            )

        def _open_report_path(self, run_dir: str, canonical_path: str):
            window = self.window
            choice = self._report_choice(run_dir, canonical_path)
            window.statusBar().clearMessage()
            if run_dir == window._run_dir:
                window._refresh_ai_summary_controls(active=window._process is not None)
            if window._page_index != 0 or run_dir != window._run_dir:
                key = {
                    "missing": "ai_summary_status_missing",
                    "unusable": "ai_summary_status_invalid",
                }.get(choice.summary)
                if key:
                    window.statusBar().showMessage(self.text[key], 12000)
            window._open_path(choice.path)

        def _previous_report_path(self) -> str | None:
            window = self.window
            for row in [window._latest_run_row, *window._history_rows]:
                if (isinstance(row, Mapping) and row.get("run_dir") == window._run_dir
                        and row.get("report_publication_pending") and row.get("report_html_present")
                        and isinstance(row.get("report_html_path"), str)):
                    return row["report_html_path"]
            return None

        def _open_current_report(self):
            window = self.window
            text = self.text
            previous_report = window._previous_report_path()
            if previous_report:
                window.statusBar().showMessage(
                    text.get(
                        "open_previous_report_context",
                        "Opening the previous report; it has not been revalidated.",
                    ),
                    12000,
                )
                window._open_path(previous_report)
                return
            report_path = window._current_report_path()
            if report_path and window._run_dir:
                window._open_report_path(window._run_dir, report_path)

        def _open_path(self, path: str):
            window = self.window
            open_path_callback = self.open_path_callback
            text = self.text
            try:
                opened = open_path_callback(path)
            except (OSError, RuntimeError, ValueError) as exc:
                reason = str(exc)
            else:
                if opened is not False:
                    return True
                reason = text["open_path_unavailable"]
            QtWidgets.QMessageBox.warning(
                window, text["open_report"],
                text["open_path_failed"].format(path=path, reason=reason),
            )
            return False

    return ReportOpenController


def build_report_open_controller(window, QtWidgets, **dependencies):
    return _reportopencontroller_class(QtWidgets)(window, **dependencies)
