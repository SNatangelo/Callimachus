"""Cancellable subprocesses with bounded output and owned process trees."""
from __future__ import annotations

import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence


class ProcessError(RuntimeError):
    """A child process could not be started or managed safely."""


class ProcessStartError(ProcessError):
    """The operating system refused to create the child process.

    Only the creation itself: a binary the OS cannot execute (empty or
    truncated file, wrong format, no permission). Failures of the safety setup
    around it (job object, environment guard) stay a plain ``ProcessError``.
    """


class ProcessTimeout(ProcessError):
    """An owned process did not finish within its deadline."""


class ProcessCancelled(ProcessError):
    """The user cancelled an owned process."""


class OutputLimitError(ProcessError):
    """A child process exceeded its bounded output budget."""


class ProcessTreeEscaped(ProcessError):
    """The owned tree is closed, but a descendant outside it still holds the pipes.

    The leader's exit code is carried so a caller may still log or decide on it.
    """

    def __init__(self, message: str, *, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class _EndOfStream:
    pass


_EOF = _EndOfStream()
_CLEANUP_TIMEOUT = 3.0


def _spawn(
    argv: Sequence[str], *, env: Mapping[str, str], cwd: str | os.PathLike[str],
) -> tuple[subprocess.Popen[bytes], object]:
    if os.name == "nt":
        from .windows import spawn_owned
    else:
        from .posix import spawn_owned
    return spawn_owned(argv, env=env, cwd=cwd)


class OwnedProcess:
    """Run one child in a process group/job and bound all captured output.

    Reader threads continuously drain both output streams, so a noisy child
    cannot deadlock the worker. Cancellation signals only the owned group/job
    and is nonblocking for GUI callers. POSIX ownership requires waitid with
    WNOWAIT; unsafe reaping fallbacks are rejected.

    Ownership is the POSIX process group or the Windows Job, nothing more. A
    descendant that deliberately detaches (setsid on POSIX) is not reached: if
    it keeps the output pipes open after the owned tree was closed, wait()
    raises ProcessTreeEscaped carrying the leader's exit code, and the readers
    switch to discard mode so the escapee is neither blocked nor buffered.

    With release_on_success, a leader that exited with code 0 leaves its
    remaining descendants running (they are released, not killed) and wait()
    returns 0; the readers then discard whatever the descendants still write.
    A nonzero exit, cancellation, timeout and output-limit cases always kill.
    """

    def __init__(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        cwd: str | os.PathLike[str],
        timeout: float,
        max_output_bytes: int = 1_048_576,
        release_on_success: bool = False,
    ) -> None:
        if not argv or any(not isinstance(value, str) or "\x00" in value for value in argv):
            raise ProcessError("Invalid CLI command.")
        if timeout <= 0 or max_output_bytes <= 0:
            raise ProcessError("Invalid process limits.")
        self.deadline = time.monotonic() + timeout
        self.max_output_bytes = max_output_bytes
        self._release_on_success = bool(release_on_success)
        # Set once nobody consumes output any more: readers keep reading and
        # dropping chunks (no queue, no cap) so a surviving descendant never
        # blocks on a full pipe. A read end is never closed under a reader.
        self._discard = threading.Event()
        self._queue: queue.Queue[tuple[str, bytes | object]] = queue.Queue()
        self._cancelled = threading.Event()
        self._output_lock = threading.Lock()
        self._output_bytes = 0
        self._output_error: OutputLimitError | None = None
        self._eof: set[str] = set()
        self._cancel_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._cleanup_thread: threading.Thread | None = None
        self._cleanup_done = threading.Event()
        self._cleanup_error: BaseException | None = None
        self._writer_lock = threading.Lock()
        self._writers: set[threading.Thread] = set()
        self._waited_successfully = False
        self._tree_complete = False
        try:
            self.process, self._owner = _spawn(argv, env=env, cwd=cwd)
        except ProcessError:
            raise
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ProcessError("The CLI process could not be started safely.") from None
        self._readers = [
            threading.Thread(target=self._read, args=("stdout", self.process.stdout), daemon=True),
            threading.Thread(target=self._read, args=("stderr", self.process.stderr), daemon=True),
        ]
        for reader in self._readers:
            reader.start()

    @property
    def eof_streams(self) -> frozenset[str]:
        """Streams whose readers observed EOF; an empty read is not a timeout."""
        return frozenset(self._eof)

    @property
    def finished(self) -> bool:
        """Whether the native leader exited, without unsafe POSIX reaping."""
        if self._waited_successfully:
            return True
        if self._cancelled.is_set():
            return self._cleanup_done.is_set()
        if self._tree_complete:
            return True
        try:
            return bool(self._owner.has_exited(self.process))
        except (AttributeError, OSError):
            return False

    def _read(self, name: str, stream) -> None:
        try:
            if stream is None:
                return
            while True:
                chunk = stream.read(8192)
                if not chunk:
                    break
                with self._output_lock:
                    if self._discard.is_set():
                        continue
                    self._output_bytes += len(chunk)
                    if self._output_bytes > self.max_output_bytes:
                        self._output_error = OutputLimitError(
                            "The CLI output exceeded the safe size limit."
                        )
                        self.cancel()
                        return
                self._queue.put((name, chunk))
        except (OSError, ValueError):
            # A killed process closes its pipes while readers are draining.
            pass
        finally:
            if not self._discard.is_set():
                self._queue.put((name, _EOF))

    def _enter_discard_mode(self) -> None:
        with self._output_lock:
            self._discard.set()

    def read_chunk(self, timeout: float | None = None) -> tuple[str, bytes] | None:
        """Read a stream chunk; b"" marks EOF, while None means no chunk yet."""
        if self._output_error is not None:
            self._finish_cancellation()
            raise self._output_error
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self.cancel()
            self._finish_cancellation()
            raise ProcessTimeout("The CLI process timed out.")
        wait = remaining if timeout is None else min(remaining, max(0.0, timeout))
        if wait == 0:
            return None
        try:
            name, chunk = self._queue.get(timeout=wait)
        except queue.Empty:
            if time.monotonic() >= self.deadline:
                self.cancel()
                self._finish_cancellation()
                raise ProcessTimeout("The CLI process timed out.") from None
            return None
        if chunk is _EOF:
            self._eof.add(name)
            return name, b""
        return name, chunk  # type: ignore[return-value]

    def drain(
        self, sink: Callable[[str, bytes], None] | None = None, *, exit_grace: float,
        idle: Callable[[], None] | None = None,
    ) -> None:
        """Read until both streams end, or until the exited leader's grace lapses.

        A descendant that inherited stdout/stderr can keep the pipes open after
        the leader exited. Once the leader has been observed exited, readers get
        exit_grace seconds to reach EOF; the caller's wait() then closes the
        remaining owned tree so the readers see EOF. The process deadline is
        still enforced by read_chunk.
        """
        if exit_grace < 0:
            raise ProcessError("Invalid process limits.")
        exited_at: float | None = None
        while self._eof != {"stdout", "stderr"}:
            item = self.read_chunk(0.2)
            if item is None and idle is not None:
                idle()  # no chunk arrived within the poll interval
            if item is not None and item[1] and sink is not None:
                sink(item[0], item[1])
            if exited_at is None:
                try:
                    exited = bool(self._owner.has_exited(self.process))
                except OSError:
                    self.cancel()
                    self._finish_cancellation()
                    raise ProcessError("The CLI process exit could not be observed safely.") from None
                if exited:
                    exited_at = time.monotonic()
            elif time.monotonic() - exited_at >= exit_grace:
                self._flush_queued(sink)
                return

    def _flush_queued(self, sink: Callable[[str, bytes], None] | None) -> None:
        """Hand the already-queued chunks to the sink; never blocks."""
        while True:
            try:
                name, chunk = self._queue.get_nowait()
            except queue.Empty:
                return
            if chunk is _EOF:
                self._eof.add(name)
            elif sink is not None and chunk:
                sink(name, chunk)  # type: ignore[arg-type]

    def write(self, data: bytes, *, close: bool = False) -> None:
        """Write one bounded protocol message and wait until the pipe accepted it."""
        if not isinstance(data, bytes) or len(data) > self.max_output_bytes:
            raise ProcessError("The CLI request exceeded the safe size limit.")
        if self._cancelled.is_set() or self.process.stdin is None:
            raise ProcessCancelled("The CLI process is no longer accepting input.")
        completed: queue.Queue[BaseException | None] = queue.Queue(maxsize=1)

        def writer() -> None:
            try:
                stream = self.process.stdin
                view = memoryview(data)
                written = 0
                while written < len(view):
                    count = stream.write(view[written:])
                    if not count:
                        raise OSError("The child input pipe stopped accepting data.")
                    written += count
                stream.flush()
                if close:
                    stream.close()
                completed.put(None)
            except (OSError, ValueError) as exc:
                completed.put(exc)
            finally:
                with self._writer_lock:
                    self._writers.discard(threading.current_thread())

        thread = threading.Thread(target=writer, daemon=True)
        with self._writer_lock:
            self._writers.add(thread)
        thread.start()
        while True:
            if self._cancelled.is_set():
                raise ProcessCancelled("The CLI process was cancelled.")
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                self.cancel()
                self._finish_cancellation()
                raise ProcessTimeout("The CLI process timed out while accepting input.")
            try:
                error = completed.get(timeout=min(0.05, remaining))
                break
            except queue.Empty:
                continue
        if error is not None:
            raise ProcessError("The CLI process closed before accepting its request.") from None

    def close_stdin(self) -> None:
        """Close stdin after no concurrent write is active."""
        with self._writer_lock:
            writers = tuple(self._writers)
        if any(writer.is_alive() for writer in writers):
            raise ProcessError("Cannot close CLI input while a write is in progress.")
        stream = self.process.stdin
        if stream is not None:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def wait(self) -> int:
        """Wait for the native process tree, enforcing the shared deadline."""
        if self._cancelled.is_set():
            self._finish_cancellation()
            raise ProcessCancelled("The CLI process was cancelled.")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self.cancel()
            self._finish_cancellation()
            raise ProcessTimeout("The CLI process timed out.")
        # The owner takes the state lock around its last cancellation check
        # and the release itself, so a cancel() is either seen before the
        # release (the tree is killed) or is a no-op after it.
        owner_options = (
            {"release_on_success": True, "release_gate": self._state_lock}
            if self._release_on_success else {}
        )
        try:
            code = self._owner.wait_tree(self.process, remaining, self._cancelled, **owner_options)
        except InterruptedError:
            self._finish_cancellation()
            raise ProcessCancelled("The CLI process was cancelled.") from None
        except TimeoutError:
            self.cancel()
            self._finish_cancellation()
            raise ProcessTimeout("The CLI process timed out.") from None
        except (OSError, ProcessError):
            self.cancel()
            self._finish_cancellation()
            raise ProcessError("The CLI process tree could not be closed safely.") from None
        released = bool(self._release_on_success and getattr(self._owner, "released", False))
        if released:
            self._enter_discard_mode()
        with self._state_lock:
            self._tree_complete = True
            was_cancelled = self._cancelled.is_set()
        if was_cancelled:
            self._finish_cancellation()
            raise ProcessCancelled("The CLI process was cancelled.")
        try:
            self._owner.close()
        except (OSError, ProcessError):
            raise ProcessError("The CLI process owner could not be closed safely.") from None
        if released:
            # Descendants may keep the pipes, so the readers are not joined.
            self._join_writers()
            self.close_stdin()
        else:
            try:
                self._join_readers(code)
            except ProcessTreeEscaped:
                # The escapee may be reading our stdin: let it see EOF. A
                # writer that does not stop must not replace the escape (and
                # the leader's exit code it carries) with a plain error.
                try:
                    self._join_writers()
                    self.close_stdin()
                except ProcessError:
                    pass
                raise
            self._join_writers()
        self._waited_successfully = True
        if self._output_error is not None:
            raise self._output_error
        return code

    def _join_readers(self, code: int) -> None:
        for reader in self._readers:
            reader.join(timeout=1.0)
        if any(reader.is_alive() for reader in self._readers):
            # The group or Job is verified empty, so the pipes belong to a
            # descendant outside the owned tree.
            self._enter_discard_mode()
            self._waited_successfully = True
            raise ProcessTreeEscaped(
                "A descendant outside the owned process tree still holds the CLI output streams.",
                exit_code=code,
            )

    def _join_writers(self) -> None:
        with self._writer_lock:
            writers = tuple(self._writers)
        for writer in writers:
            writer.join(timeout=0.5)
        if any(writer.is_alive() for writer in writers):
            raise ProcessError("The CLI input stream did not close safely.")

    def _cleanup(self) -> None:
        primary: BaseException | None = None
        try:
            self._owner.terminate_tree(self.process)
        except BaseException as exc:
            primary = exc
        try:
            self.process.wait(timeout=0.1)
        except (subprocess.TimeoutExpired, OSError) as exc:
            if primary is None:
                primary = exc
        with self._writer_lock:
            writers = tuple(self._writers)
        for writer in writers:
            writer.join(timeout=0.5)
        if any(writer.is_alive() for writer in writers) and primary is None:
            primary = ProcessError("A CLI input write did not stop after cancellation.")
        if not any(writer.is_alive() for writer in writers):
            try:
                self.close_stdin()
            except ProcessError as exc:
                if primary is None:
                    primary = exc
        try:
            self._owner.close()
        except BaseException as exc:
            if primary is None:
                primary = exc
        for reader in self._readers:
            reader.join(timeout=1.0)
        if any(reader.is_alive() for reader in self._readers) and primary is None:
            primary = ProcessError("A CLI output stream did not close after cancellation.")
        self._cleanup_error = primary
        self._cleanup_done.set()

    def _finish_cancellation(self) -> None:
        self.cancel()
        if not self._cleanup_done.wait(_CLEANUP_TIMEOUT):
            raise ProcessError("The CLI process tree cancellation could not be verified.")
        if self._cleanup_error is not None:
            raise ProcessError("The CLI process tree cancellation could not be verified.") from None

    def cancel(self) -> None:
        """Start owned-tree termination and return promptly to GUI callers."""
        with self._state_lock:
            if self._waited_successfully or self._tree_complete:
                return
            if getattr(self._owner, "released", False):
                return  # released helpers are no longer ours to stop
            self._cancelled.set()
            with self._cancel_lock:
                if self._cleanup_thread is None:
                    self._cleanup_thread = threading.Thread(target=self._cleanup, daemon=True)
                    self._cleanup_thread.start()

    def __enter__(self) -> "OwnedProcess":
        return self

    def __exit__(self, *_exc) -> None:
        if not self._waited_successfully:
            self._finish_cancellation()
