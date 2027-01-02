"""Strict bounded protocol parsing for native CLI account flows."""
from __future__ import annotations

import json

from core.infra.cli_process import OwnedProcess, ProcessError


_MAX_LINE = 64 * 1024
# Seconds the pipes may stay open after the native leader exited.
_EXIT_GRACE = 10.0


class ProtocolError(ValueError):
    """A child emitted an incomplete, oversized, or ambiguous protocol frame."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError("The CLI returned duplicate JSON fields.")
        result[key] = value
    return result


def decode_object(raw: bytes | str) -> dict:
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except ProtocolError:
        raise
    except (TypeError, UnicodeError, ValueError):
        raise ProtocolError("The CLI returned invalid JSON.") from None
    if not isinstance(value, dict):
        raise ProtocolError("The CLI returned an invalid JSON object.")
    return value


class ProcessLines:
    """Read bounded newline/CR-delimited records from both owned streams."""

    def __init__(self, process: OwnedProcess):
        self.process = process
        self.buffers = {"stdout": bytearray(), "stderr": bytearray()}
        self.eof: set[str] = set()

    def _pop_line(self) -> tuple[str, str] | None:
        for name in ("stdout", "stderr"):
            buffer = self.buffers[name]
            newline = buffer.find(b"\n")
            carriage = buffer.find(b"\r")
            positions = [position for position in (newline, carriage) if position >= 0]
            if positions:
                index = min(positions)
                raw = bytes(buffer[:index])
                del buffer[:index + 1]
                if index == carriage and buffer[:1] == b"\n":
                    del buffer[:1]
                try:
                    return name, raw.decode("utf-8")
                except UnicodeError:
                    raise ProtocolError("The CLI returned invalid text.") from None
            if name in self.eof and buffer:
                raw = bytes(buffer)
                buffer.clear()
                try:
                    return name, raw.decode("utf-8")
                except UnicodeError:
                    raise ProtocolError("The CLI returned invalid text.") from None
        return None

    def next_line(self, timeout: float | None = None) -> tuple[str, str] | None:
        while True:
            line = self._pop_line()
            if line is not None:
                return line
            if self.eof == {"stdout", "stderr"}:
                return None
            item = self.process.read_chunk(timeout)
            if item is None:
                return None
            name, chunk = item
            if chunk == b"":
                self.eof.add(name)
                continue
            buffer = self.buffers[name]
            buffer.extend(chunk)
            if len(buffer) > _MAX_LINE:
                self.process.cancel()
                raise ProtocolError("The CLI returned an oversized protocol line.")

    def _absorb(self, name: str, chunk: bytes, summary: dict) -> None:
        buffer = self.buffers[name]
        buffer.extend(chunk)
        if len(buffer) > _MAX_LINE:
            self.process.cancel()
            raise ProtocolError("The CLI returned an oversized protocol line.")
        self._collect(summary)

    def _collect(self, summary: dict) -> None:
        while (item := self._pop_line()) is not None:
            name, line = item
            if name == "stdout" and line.strip():
                summary["stdout"] = True
            elif name == "stderr" and line.strip() and len(summary["diagnostic"]) < 64:
                summary["diagnostic"].append(line[:2048])

    def drain(self) -> tuple[bool, str]:
        """Drain both outputs to EOF and report whether stdout had trailing data.

        Same exit grace as OwnedProcess.drain: once the leader exited, a
        descendant holding the pipes only gets _EXIT_GRACE seconds; the caller's
        wait() then closes the owned tree.
        """
        summary: dict = {"stdout": False, "diagnostic": []}
        self._collect(summary)
        self.process.drain(
            lambda name, chunk: self._absorb(name, chunk, summary), exit_grace=_EXIT_GRACE,
        )
        # Whatever was read is final: flush an unterminated last line per stream.
        self.eof = {"stdout", "stderr"}
        self._collect(summary)
        return summary["stdout"], "\n".join(summary["diagnostic"])


def run_to_eof(process: OwnedProcess) -> tuple[bytes, bytes, int]:
    """Collect a bounded complete process document and require native exit."""
    outputs = {"stdout": bytearray(), "stderr": bytearray()}

    def collect(stream: str, chunk: bytes) -> None:
        outputs[stream].extend(chunk)

    process.drain(collect, exit_grace=_EXIT_GRACE)
    code = process.wait()
    return bytes(outputs["stdout"]), bytes(outputs["stderr"]), code


def safe_text(raw: bytes, limit: int = 64 * 1024) -> str:
    """Decode diagnostics only for in-memory classification, never for UI/logs."""
    return raw[:limit].decode("utf-8", errors="replace").casefold().replace("_", " ").replace("-", " ")
