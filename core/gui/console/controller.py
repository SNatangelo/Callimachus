# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Console capture, history paging, and command-process lifecycle.

Qt classes are supplied by the optional desktop factory so importing this
module never imports Qt into the headless application.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import codecs
import os
from pathlib import Path
import tempfile
import threading
from typing import Any


_CONSOLE_PAGE_BYTES = 128 * 1024
_CONSOLE_LIVE_WINDOW_BYTES = 128 * 1024
_CONSOLE_EXPORT_CHUNK_BYTES = 64 * 1024


def create_console_controller(
    *,
    parent: Any,
    QtCore: Any,
    QtGui: Any,
    QtWidgets: Any,
    text: Mapping[str, str],
    background_loading: bool,
    queue_load: Callable[[str, Callable[[], Any]], Any],
    invalidate_load: Callable[[str], Any],
    is_console_page: Callable[[], bool],
    process_state_changed: Callable[[], Any],
    user_data_root: Callable[[], str | os.PathLike[str]],
) -> Any:
    """Create the window-owned Console controller with injected Qt objects."""

    class ConsoleController(QtCore.QObject):
        def __init__(self):
            super().__init__(parent)
            self._background_loading = background_loading
            self._queue_load = queue_load
            self._invalidate_load = invalidate_load
            self._is_console_page = is_console_page
            self._process_state_changed = process_state_changed
            self._user_data_root = user_data_root
            self._process = None
            self._stdout_decoder = None
            self._stderr_decoder = None
            self._console_log_path: Path | None = None
            self._console_log_lock = threading.Lock()
            self._console_generation = 0
            self._console_loaded = False
            self._console_capture_error: str | None = None
            self._console_load_error = False
            self._console_loaded_start = 0
            self._console_history_end_offset = 0
            self._console_display_end = 0
            self._console_live_start = 0
            self._console_live_start_offset = 0
            self._console_live_text = ""
            self._console_page_loading = False
            self._console_page_kind: str | None = None
            self._commands_output = None
            self._console_stack = None
            self._commands_status_label = None
            self._commands_history_button = None
            self._commands_gap_button = None
            self._console_history_spinner = None
            self._commands_export_button = None
            self._older_page_timer = QtCore.QTimer(self)
            self._older_page_timer.setSingleShot(True)
            self._older_page_timer.setInterval(0)
            self._older_page_timer.timeout.connect(self.load_older_page)

        @property
        def active_process(self):
            return self._process

        @property
        def is_running(self) -> bool:
            return self._process is not None

        @property
        def page_loading(self) -> bool:
            return self._console_page_loading

        def bind_view(
            self,
            *,
            commands_output,
            console_stack,
            commands_status_label,
            commands_history_button,
            commands_gap_button,
            console_history_spinner,
            commands_export_button,
        ) -> None:
            """Bind widgets created and parented by the desktop window."""
            self._commands_output = commands_output
            self._console_stack = console_stack
            self._commands_status_label = commands_status_label
            self._commands_history_button = commands_history_button
            self._commands_gap_button = commands_gap_button
            self._console_history_spinner = console_history_spinner
            self._commands_export_button = commands_export_button
            self._update_history_controls()

        def advance_spinner(self, frame: int):
            if self._console_page_loading and self._console_history_spinner is not None:
                self._console_history_spinner.setText("◐◓◑◒"[frame % 4])

        def set_commands_status(self, value: str, *, error: bool = False, tone: str = "info"):
            self._console_load_error = False
            label = self._commands_status_label
            if label is None:
                return
            label.setText(value)
            label.setProperty("error", error)
            label.setProperty("tone", "danger" if error else tone)
            label.setVisible(bool(value))
            label.style().unpolish(label)
            label.style().polish(label)

        def clear_console_load_error(self):
            if self._console_load_error:
                self.set_commands_status("")
                self._console_load_error = False

        def _reset_document_state(self):
            self._console_loaded_start = 0
            self._console_history_end_offset = 0
            self._console_display_end = 0
            self._console_live_start = 0
            self._console_live_start_offset = 0
            self._console_live_text = ""
            self._console_page_loading = False
            self._console_page_kind = None

        @staticmethod
        def _utf16_length(value: str) -> int:
            return len(value.encode("utf-16-le")) // 2

        def _update_history_controls(self):
            if self._commands_history_button is None:
                return
            has_older = bool(
                self._is_console_page()
                and self._console_loaded
                and self._console_log_path is not None
                and self._console_loaded_start > 0
            )
            has_gap = bool(
                self._is_console_page()
                and self._console_loaded
                and self._console_log_path is not None
                and self._console_history_end_offset
                < self._console_live_start_offset
            )
            loading_older = (
                self._console_page_loading and self._console_page_kind == "older"
            )
            loading_gap = (
                self._console_page_loading and self._console_page_kind == "gap"
            )
            self._commands_history_button.setVisible(has_older or loading_older)
            self._commands_history_button.setEnabled(
                has_older and not self._console_page_loading
            )
            self._commands_history_button.setText(
                text["commands_history_loading"]
                if loading_older
                else text["commands_load_earlier"]
            )
            self._commands_gap_button.setVisible(has_gap or loading_gap)
            self._commands_gap_button.setEnabled(
                has_gap and not self._console_page_loading
            )
            self._commands_gap_button.setText(
                text["commands_gap_loading"]
                if loading_gap
                else text["commands_load_missing"]
            )
            self._console_history_spinner.setAccessibleName(
                text["commands_gap_loading"]
                if loading_gap
                else text["commands_history_loading"]
            )
            self._console_history_spinner.setVisible(self._console_page_loading)
            self._commands_export_button.setEnabled(
                self._console_log_path is not None
            )

        def on_scroll_changed(self, value: int):
            if (
                not self._is_console_page()
                or not self._console_loaded
                or self._console_page_loading
                or self._console_loaded_start <= 0
            ):
                return
            scrollbar = self._commands_output.verticalScrollBar()
            if value <= scrollbar.minimum() + 1:
                self._older_page_timer.start()

        def load_older_page(self):
            if (
                not self._is_console_page()
                or not self._console_loaded
                or self._console_page_loading
                or self._console_loaded_start <= 0
            ):
                return
            path = self._console_log_path
            if path is None:
                return
            generation = self._console_generation
            end_offset = self._console_loaded_start
            self._console_page_loading = True
            self._console_page_kind = "older"
            self._update_history_controls()
            loader = lambda: self._read_console_history_page(
                path, generation, end_offset
            )
            if self._background_loading:
                self._queue_load("console_older", loader)
                return
            try:
                self._apply_history_page(loader())
            except OSError as exc:
                self.set_commands_status(
                    text["load_failed"].format(reason=exc), error=True
                )
                self._console_load_error = True
            finally:
                self._console_page_loading = False
                self._console_page_kind = None
                self._update_history_controls()

        def load_gap_page(self):
            if (
                not self._is_console_page()
                or not self._console_loaded
                or self._console_page_loading
                or self._console_history_end_offset
                >= self._console_live_start_offset
            ):
                return
            path = self._console_log_path
            if path is None:
                return
            generation = self._console_generation
            start_offset = self._console_history_end_offset
            end_offset = min(
                start_offset + _CONSOLE_PAGE_BYTES,
                self._console_live_start_offset,
            )
            if end_offset <= start_offset:
                return
            self._console_page_loading = True
            self._console_page_kind = "gap"
            self._update_history_controls()
            loader = lambda: self._read_console_gap_page(
                path, generation, start_offset, end_offset
            )
            if self._background_loading:
                self._queue_load("console_gap", loader)
                return
            try:
                self._apply_gap_page(loader())
            except OSError as exc:
                self.set_commands_status(
                    text["load_failed"].format(reason=exc), error=True
                )
                self._console_load_error = True
            finally:
                self._console_page_loading = False
                self._console_page_kind = None
                self._update_history_controls()

        def _read_console_page(
            self,
            path: Path,
            generation: int,
            *,
            end_offset: int | None = None,
            limit_bytes: int = _CONSOLE_PAGE_BYTES,
            start_offset: int | None = None,
            preserve_start: bool = False,
        ):
            try:
                with self._console_log_lock:
                    if (
                        generation != self._console_generation
                        or path != self._console_log_path
                    ):
                        return "", 0, 0, generation
                    file_size = path.stat().st_size
                end = file_size if end_offset is None else min(end_offset, file_size)
                requested_start = max(0, end - limit_bytes)
                read_start = (
                    min(max(0, start_offset), end)
                    if start_offset is not None
                    else requested_start
                )
                with path.open("rb") as stream:
                    if preserve_start and end < file_size:
                        stream.seek(end)
                        following = stream.read(1)
                        while following and following[0] & 0xC0 == 0x80:
                            end -= 1
                            stream.seek(end)
                            following = stream.read(1)
                    stream.seek(read_start)
                    payload = stream.read(max(0, end - read_start))
                skipped = 0
                if read_start > 0 and not preserve_start:
                    newline = payload.find(b"\n")
                    if newline >= 0 and newline + 1 < len(payload):
                        # Keep page boundaries between lines so a prepend does
                        # not change the wrapping of already visible content.
                        skipped = newline + 1
                    else:
                        # A single oversized line, or a page ending at a
                        # newline, must still make progress from a valid UTF-8
                        # code point boundary.
                        while (
                            skipped < len(payload)
                            and payload[skipped] & 0xC0 == 0x80
                        ):
                            skipped += 1
                start = read_start + skipped
                return (
                    payload[skipped:].decode("utf-8", errors="replace"),
                    start,
                    end,
                    generation,
                )
            finally:
                with self._console_log_lock:
                    retired = path != self._console_log_path
                if retired:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass

        def _invalidate_console_loads(self):
            if self._background_loading:
                self._invalidate_load("console")
                self._invalidate_load("console_older")
                self._invalidate_load("console_gap")

        def begin_capture(self):
            self._invalidate_console_loads()
            self._console_capture_error = None
            self._console_load_error = False
            self._console_page_loading = False
            previous_path = self._console_log_path
            try:
                with self._console_log_lock:
                    self._console_generation += 1
                    log_dir = Path(self._user_data_root()) / "logs"
                    log_dir.mkdir(parents=True, exist_ok=True)
                    descriptor, name = tempfile.mkstemp(
                        prefix="callimachus-console-", suffix=".log", dir=log_dir
                    )
                    os.close(descriptor)
                    self._console_log_path = Path(name)
                    if previous_path is not None:
                        try:
                            previous_path.unlink(missing_ok=True)
                        except OSError:
                            pass
            except OSError as exc:
                with self._console_log_lock:
                    self._console_log_path = None
                    if previous_path is not None:
                        try:
                            previous_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                self._console_capture_error = str(exc)
            self._console_loaded = False
            self._commands_output.clear()
            self._reset_document_state()
            self._update_history_controls()
            if self._console_capture_error:
                self._console_loaded = self._is_console_page()
                self.set_commands_status(
                    text["commands_capture_error"].format(
                        reason=self._console_capture_error
                    ),
                    error=True,
                )
                if self._is_console_page():
                    self._console_stack.setCurrentWidget(self._commands_output)
            elif self._is_console_page():
                self.set_commands_status("")
                self._console_stack.setCurrentIndex(1)
                self.load_capture()
            else:
                self.set_commands_status("")

        def _read_console_snapshot(self, path: Path, generation: int):
            return self._read_console_page(path, generation)

        def _read_console_history_page(
            self, path: Path, generation: int, end_offset: int
        ):
            return self._read_console_page(
                path, generation, end_offset=end_offset
            )

        def _read_console_gap_page(
            self,
            path: Path,
            generation: int,
            start_offset: int,
            end_offset: int,
        ):
            return self._read_console_page(
                path,
                generation,
                end_offset=end_offset,
                limit_bytes=end_offset - start_offset,
                start_offset=start_offset,
                preserve_start=True,
            )

        def load_capture(self):
            if self._console_loaded:
                self._console_stack.setCurrentWidget(self._commands_output)
                return
            path = self._console_log_path
            if path is None:
                self._console_loaded = True
                self._console_stack.setCurrentWidget(self._commands_output)
                self._update_history_controls()
                return
            self._console_stack.setCurrentIndex(1)
            generation = self._console_generation
            loader = lambda path=path, generation=generation: self._read_console_snapshot(
                path, generation
            )
            if self._background_loading:
                self._queue_load("console", loader)
                return
            try:
                self._apply_snapshot(loader())
            except OSError as exc:
                self.set_commands_status(
                    text["load_failed"].format(reason=exc), error=True
                )
                self._console_load_error = True
                self._console_stack.setCurrentWidget(self._commands_output)

        def release_page_data(self):
            self._invalidate_console_loads()
            self._console_loaded = False
            self._console_page_loading = False
            self._console_history_spinner.hide()
            self._commands_history_button.hide()
            self._commands_gap_button.hide()
            self._commands_output.clear()
            self._reset_document_state()

        def load_completed(self, kind: str, payload: Any, error: Any):
            if not self._is_console_page():
                return
            if kind in {"console_older", "console_gap"}:
                self._console_page_loading = False
                self._console_page_kind = None
                self._console_history_spinner.hide()
            if error:
                self.set_commands_status(
                    text["load_failed"].format(reason=error), error=True
                )
                self._console_load_error = True
                self._console_stack.setCurrentWidget(self._commands_output)
            elif isinstance(payload, tuple):
                try:
                    if kind == "console":
                        self._apply_snapshot(payload)
                    elif kind == "console_older":
                        self._apply_history_page(payload)
                    else:
                        self._apply_gap_page(payload)
                except OSError as exc:
                    self.set_commands_status(
                        text["load_failed"].format(reason=exc), error=True
                    )
                    self._console_load_error = True
                    self._console_stack.setCurrentWidget(self._commands_output)
            self._update_history_controls()

        def _apply_snapshot(self, payload):
            content, start_offset, loaded_end, generation = payload
            if (
                not self._is_console_page()
                or generation != self._console_generation
                or self._console_log_path is None
            ):
                return
            with self._console_log_lock:
                path = self._console_log_path
                if generation != self._console_generation or path is None:
                    return
                end_offset = path.stat().st_size
            if end_offset - loaded_end > _CONSOLE_LIVE_WINDOW_BYTES:
                content, start_offset, loaded_end, generation = self._read_console_page(
                    path,
                    generation,
                    limit_bytes=_CONSOLE_LIVE_WINDOW_BYTES,
                )
                end_offset = loaded_end
            with path.open("rb") as stream:
                stream.seek(loaded_end)
                trailing = stream.read(max(0, end_offset - loaded_end))
            self._commands_output.setPlainText(content)
            self._console_loaded_start = start_offset
            self._console_history_end_offset = start_offset
            self._console_display_end = loaded_end
            self._console_live_start = 0
            self._console_live_start_offset = start_offset
            self._console_live_text = content
            if trailing:
                self._insert_console_text(
                    trailing.decode("utf-8", errors="replace")
                )
            self._console_display_end = end_offset
            self._console_loaded = True
            self._console_page_loading = False
            self._commands_output.moveCursor(QtGui.QTextCursor.MoveOperation.End)
            scrollbar = self._commands_output.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())
            self._console_stack.setCurrentWidget(self._commands_output)
            self.clear_console_load_error()
            self._update_history_controls()

        def _apply_history_page(self, payload):
            content, start_offset, end_offset, generation = payload
            if (
                not self._is_console_page()
                or not self._console_loaded
                or generation != self._console_generation
                or self._console_log_path is None
                or end_offset > self._console_loaded_start
                or not content
            ):
                return
            scrollbar = self._commands_output.verticalScrollBar()
            old_value = scrollbar.value()
            document = self._commands_output.document()
            cursor = QtGui.QTextCursor(document)
            cursor.movePosition(QtGui.QTextCursor.MoveOperation.Start)
            cursor.insertText(content)
            inserted_units = self._utf16_length(content)
            # QPlainTextEdit lays blocks out lazily and may still be relaying
            # the older text after a width change, so the scrollbar maximum
            # delta is unreliable. Count the inserted visual lines directly.
            document_layout = document.documentLayout()
            inserted_lines = 0
            block = document.firstBlock()
            while block.isValid() and block.position() < inserted_units:
                document_layout.blockBoundingRect(block)
                inserted_lines += block.layout().lineCount()
                block = block.next()
            if self._console_live_start == 0:
                # Live output may have trimmed while this first history page
                # was loading. Its saved end is the actual prefix boundary.
                self._console_history_end_offset = end_offset
            self._console_live_start += inserted_units
            self._console_loaded_start = start_offset
            scrollbar.setValue(old_value + inserted_lines)
            self.clear_console_load_error()
            self._update_history_controls()

        def _apply_gap_page(self, payload):
            content, start_offset, end_offset, generation = payload
            if (
                not self._is_console_page()
                or not self._console_loaded
                or generation != self._console_generation
                or self._console_log_path is None
                or start_offset != self._console_history_end_offset
                or end_offset > self._console_live_start_offset
                or end_offset <= start_offset
                or not content
            ):
                return
            scrollbar = self._commands_output.verticalScrollBar()
            old_value = scrollbar.value()
            old_maximum = scrollbar.maximum()
            insertion_position = self._console_live_start
            anchor = self._commands_output.cursorForPosition(
                QtCore.QPoint(2, 2)
            )
            anchor_position = anchor.position()
            cursor = QtGui.QTextCursor(self._commands_output.document())
            cursor.setPosition(insertion_position)
            cursor.insertText(content)
            inserted_units = self._utf16_length(content)
            self._console_live_start += inserted_units
            self._console_history_end_offset = end_offset
            if anchor_position >= insertion_position:
                scrollbar.setValue(
                    old_value + scrollbar.maximum() - old_maximum
                )
            else:
                scrollbar.setValue(old_value)
            self.clear_console_load_error()
            self._update_history_controls()

        def append_output(self, output: str):
            if not output:
                return
            payload = output.encode("utf-8")
            try:
                with self._console_log_lock:
                    path = self._console_log_path
                    if path is not None:
                        with path.open("ab") as stream:
                            stream.write(payload)
                            stream.flush()
            except OSError as exc:
                self._console_capture_error = str(exc)
                self.set_commands_status(
                    text["commands_capture_error"].format(reason=exc), error=True
                )
                with self._console_log_lock:
                    self._console_generation += 1
                    self._console_log_path = None
                if path is not None:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
                self._invalidate_console_loads()
                if self._is_console_page():
                    self._console_loaded = True
                    cursor = self._commands_output.textCursor()
                    cursor.movePosition(QtGui.QTextCursor.MoveOperation.End)
                    self._console_live_start = cursor.position()
                    self._console_live_text = ""
                    self._console_live_start_offset = 0
                    self._console_loaded_start = 0
                    self._console_history_end_offset = 0
                    self._update_history_controls()
                    self._console_stack.setCurrentWidget(self._commands_output)
            else:
                if path is not None and self._console_loaded:
                    self._console_display_end += len(payload)
            if self._is_console_page() and self._console_loaded:
                self._insert_console_text(output)

        def _insert_console_text(self, output: str):
            if not output:
                return
            combined = self._console_live_text + output
            encoded = combined.encode("utf-8")
            removed_bytes = max(0, len(encoded) - _CONSOLE_LIVE_WINDOW_BYTES)
            while removed_bytes < len(encoded) and encoded[removed_bytes] & 0xC0 == 0x80:
                removed_bytes += 1
            removed_prefix = encoded[:removed_bytes].decode("utf-8", errors="replace")
            live_text = encoded[removed_bytes:].decode("utf-8", errors="replace")
            removed_units = self._utf16_length(removed_prefix)

            scrollbar = self._commands_output.verticalScrollBar()
            follows_output = scrollbar.value() >= scrollbar.maximum() - 1
            anchor = self._commands_output.cursorForPosition(QtCore.QPoint(2, 2))
            anchor_position = anchor.position()
            insert = self._commands_output.textCursor()
            insert.movePosition(QtGui.QTextCursor.MoveOperation.End)
            insert.insertText(output)
            if removed_units:
                trim = QtGui.QTextCursor(self._commands_output.document())
                trim.setPosition(self._console_live_start)
                trim.setPosition(
                    self._console_live_start + removed_units,
                    QtGui.QTextCursor.MoveMode.KeepAnchor,
                )
                trim.removeSelectedText()
                if anchor_position >= self._console_live_start:
                    anchor_position = max(
                        self._console_live_start,
                        anchor_position - removed_units,
                    )
                self._console_live_start_offset += removed_bytes
                if self._console_live_start == 0:
                    self._console_loaded_start = self._console_live_start_offset
                    self._console_history_end_offset = (
                        self._console_live_start_offset
                    )
            self._console_live_text = live_text
            if follows_output:
                self._commands_output.moveCursor(QtGui.QTextCursor.MoveOperation.End)
                scrollbar.setValue(scrollbar.maximum())
            else:
                anchor.setPosition(anchor_position)
                self._commands_output.setTextCursor(anchor)
                self._commands_output.ensureCursorVisible()
                scrollbar.setValue(min(scrollbar.value(), scrollbar.maximum()))
            self._update_history_controls()

        def choose_export(self):
            destination, _selected_filter = QtWidgets.QFileDialog.getSaveFileName(
                self.parent(),
                text["commands_export_title"],
                "",
                text["commands_export_filter"],
            )
            if destination:
                self.export_log_to(Path(destination))

        def export_log_to(self, destination: Path) -> bool:
            try:
                with self._console_log_lock:
                    path = self._console_log_path
                    if path is None:
                        raise OSError(text["commands_export_unavailable"])
                    size = path.stat().st_size
                if path.resolve() == destination.resolve():
                    raise OSError(text["commands_export_same_file"])
                remaining = size
                with path.open("rb") as source, destination.open("wb") as target:
                    while remaining:
                        chunk = source.read(
                            min(_CONSOLE_EXPORT_CHUNK_BYTES, remaining)
                        )
                        if not chunk:
                            raise OSError(text["commands_export_incomplete"])
                        target.write(chunk)
                        remaining -= len(chunk)
                self.set_commands_status(
                    text["commands_export_done"].format(path=destination),
                    error=False,
                )
                return True
            except OSError as exc:
                self.set_commands_status(
                    text["commands_export_error"].format(reason=exc),
                    error=True,
                )
                return False

        def cleanup_capture(self):
            with self._console_log_lock:
                path = self._console_log_path
                self._console_log_path = None
                self._console_generation += 1
                if path is not None:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
            self._console_loaded = False
            self._console_capture_error = None
            if self._commands_output is not None:
                self._commands_output.clear()
            self._reset_document_state()
            self._update_history_controls()

        def start_command(
            self,
            command: Sequence[str],
            *,
            working_directory: str,
            process_environment: Any,
        ):
            self.begin_capture()
            process = QtCore.QProcess(self)
            self._process = process
            self._stdout_decoder = codecs.getincrementaldecoder("utf-8")(
                errors="replace"
            )
            self._stderr_decoder = codecs.getincrementaldecoder("utf-8")(
                errors="replace"
            )
            process.setWorkingDirectory(str(working_directory))
            process.setProcessEnvironment(process_environment)
            process.readyReadStandardOutput.connect(
                lambda process=process: self._read_command_output(
                    process, stderr=False
                )
            )
            process.readyReadStandardError.connect(
                lambda process=process: self._read_command_output(
                    process, stderr=True
                )
            )
            process.finished.connect(
                lambda exit_code, exit_status, process=process:
                self._on_command_finished(process, exit_code, exit_status)
            )
            process.errorOccurred.connect(
                lambda error, process=process:
                self._on_command_process_error(process, error)
            )
            self.set_commands_status(
                text["commands_capture_error"].format(
                    reason=self._console_capture_error
                ) if self._console_capture_error
                else text["commands_status_running"],
                error=bool(self._console_capture_error),
            )
            self._process_state_changed()
            process.start(command[0], list(command[1:]))
            process.closeWriteChannel()

        def _read_command_output(
            self, process, *, stderr: bool, final: bool = False
        ):
            if process is not self._process:
                return
            data = (
                process.readAllStandardError()
                if stderr else process.readAllStandardOutput()
            )
            decoder_name = "_stderr_decoder" if stderr else "_stdout_decoder"
            decoder = getattr(self, decoder_name)
            if decoder is None:
                return
            output = decoder.decode(bytes(data), final=final)
            if final:
                setattr(self, decoder_name, None)
            if not output:
                return
            if stderr:
                output = text["commands_stderr_prefix"].format(output=output)
            self.append_output(output)

        def _on_command_process_error(self, process, error):
            if process is not self._process:
                return
            if error == QtCore.QProcess.ProcessError.FailedToStart:
                self.set_commands_status(
                    text["commands_status_start_failed"].format(reason=process.errorString()),
                    error=True,
                )
                self._process = None
                self._stdout_decoder = None
                self._stderr_decoder = None
                process.deleteLater()
                self._process_state_changed()
            else:
                self.set_commands_status(
                    text["commands_status_error"].format(reason=process.errorString()),
                    error=True,
                )

        def _on_command_finished(self, process, exit_code: int, exit_status):
            if process is not self._process:
                return
            self._read_command_output(process, stderr=False)
            self._read_command_output(process, stderr=True)
            self._read_command_output(process, stderr=False, final=True)
            self._read_command_output(process, stderr=True, final=True)
            normal_exit = exit_status == QtCore.QProcess.ExitStatus.NormalExit
            failed = not normal_exit or exit_code != 0 or bool(self._console_capture_error)
            status = text[
                "commands_status_done" if not failed
                else "commands_status_exit" if normal_exit else "commands_status_crashed"
            ].format(exit_code=exit_code)
            if self._console_capture_error:
                status += "\n" + text["commands_capture_error"].format(
                    reason=self._console_capture_error
                )
            self.set_commands_status(status, error=failed, tone="success")
            self._process = None
            process.deleteLater()
            self._process_state_changed()

    return ConsoleController()
