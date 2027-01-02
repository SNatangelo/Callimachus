# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded Chrome Native Messaging transport; stdout contains frames only."""
from __future__ import annotations
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import sys
from .store import MAX_NATIVE_MESSAGE_BYTES
from .install import allowed_extension_origins
from core.app.runtime_paths import (
    is_frozen,
    is_last_startup_diagnostic,
    record_startup_diagnostic,
)

def _read_exact(stream, length):
    chunks = bytearray()
    while len(chunks) < length:
        chunk = stream.read(length - len(chunks))
        if not chunk:
            if not chunks:
                return None
            raise ValueError("truncated native message")
        chunks.extend(chunk)
    return bytes(chunks)

def _reject_constant(name):
    raise ValueError(f"{name} is not valid JSON")

def _encode(response):
    return json.dumps(response, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")

def _encode_reply(response):
    """Always produce a reply: one bad message must not end the connection."""
    try:
        return _encode(response)
    except (UnicodeError, ValueError, RecursionError):
        failure = {"id": response.get("id"), "ok": False, "error": "native response could not be encoded"}
    try:
        return _encode(failure)
    except (UnicodeError, ValueError, RecursionError):
        # The message id itself cannot be sent back.
        return _encode({**failure, "id": None})

def _serve(input_stream, output_stream, service):
    while True:
        header = _read_exact(input_stream, 4)
        if header is None:
            return 0
        length = struct.unpack("<I", header)[0]
        if not 0 < length <= MAX_NATIVE_MESSAGE_BYTES:
            raise ValueError("native message exceeds the supported limit")
        body = _read_exact(input_stream, length)
        if body is None:
            raise ValueError("native message body is missing")
        try:
            message = json.loads(body.decode("utf-8"), parse_constant=_reject_constant)
        except (UnicodeError, ValueError, RecursionError):
            response = {"id": None, "ok": False, "error": "invalid native message JSON"}
        else:
            response = service.handle_message(message)
        encoded = _encode_reply(response)
        if len(encoded) > MAX_NATIVE_MESSAGE_BYTES:
            encoded = b'{"id":null,"ok":false,"error":"native response exceeds supported limit"}'
        output_stream.write(struct.pack("<I", len(encoded)))
        output_stream.write(encoded)
        output_stream.flush()

def _report_start_failure(reason, input_stream, output_stream):
    """Log why the host cannot start and answer Chrome's request with it."""
    text = f"Callimachus could not start its Chrome capture host: {reason}"
    print(text, file=sys.stderr)
    # The extension starts a host about once a minute while the user browses.
    if not is_last_startup_diagnostic(text):
        record_startup_diagnostic(text)

    class Unavailable:
        def handle_message(self, message):
            message_id = message.get("id") if isinstance(message, dict) else None
            return {"id": message_id, "ok": False, "error": text[:1000]}

    try:
        header = _read_exact(input_stream, 4)
        if header is None:
            return
        length = struct.unpack("<I", header)[0]
        if 0 < length <= MAX_NATIVE_MESSAGE_BYTES:
            body = _read_exact(input_stream, length)
            if body is not None:
                _serve(io.BytesIO(header + body), output_stream, Unavailable())
    except (OSError, ValueError):
        pass  # Chrome has already gone; the log line remains.

def run_native_host(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    profile = None
    if arguments[:1] == ["--profile"] and len(arguments) >= 3:
        profile = Path(arguments[1])
        if not profile.is_absolute():
            print("Invalid native host profile", file=sys.stderr)
            return 2
        arguments = arguments[2:]
    if not arguments or arguments[0] not in allowed_extension_origins():
        print("Native messaging caller origin is not allowed", file=sys.stderr)
        return 2
    if any(re.fullmatch(r"--parent-window=\d+", item) is None for item in arguments[1:]):
        print("Unsupported native messaging launcher argument", file=sys.stderr)
        return 2
    input_stream = getattr(sys.stdin, "buffer", None)
    output_stream = getattr(sys.stdout, "buffer", None)
    if input_stream is None or output_stream is None:
        print("Native messaging requires a console host with binary stdio", file=sys.stderr)
        return 2
    if sys.platform == "win32":
        from core.infra.platforms.browser_host.windows import set_binary_stdio
        set_binary_stdio(sys.stdin, sys.stdout)
    if profile is None and is_frozen():
        from .install import _registered_native_host_profile

        profile = _registered_native_host_profile()
        if profile is None:
            _report_start_failure(
                "Native host profile registration is invalid", input_stream, output_stream,
            )
            return 2
    bind_profile = profile is not None and is_frozen()
    previous_data_dir = os.environ.get("CALLIMACHUS_DATA_DIR")
    if bind_profile:
        os.environ["CALLIMACHUS_DATA_DIR"] = str(profile)
    service = None
    try:
        from .retention import start_background_cleanup
        from .service import BrowserCaptureService
        from .transfer import clear_abandoned_uploads

        try:
            service = BrowserCaptureService(profile, native_origin=arguments[0])
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            _report_start_failure(exc, input_stream, output_stream)
            return 2
        try:
            clear_abandoned_uploads(service.store)
        except (OSError, sqlite3.Error) as exc:
            record_startup_diagnostic(f"Abandoned capture uploads were not cleared: {exc}")
        # Not awaited: Chrome drops a link left unanswered for five seconds.
        start_background_cleanup(service)
        return _serve(input_stream, output_stream, service)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Native messaging stopped: {exc}", file=sys.stderr)
        record_startup_diagnostic(f"Chrome capture host stopped: {exc}")
        return 2
    finally:
        if service is not None:
            try:
                service.close_guided_extension_link()
            except Exception:
                print("Native messaging connection cleanup failed", file=sys.stderr)
        if bind_profile:
            if previous_data_dir is None:
                os.environ.pop("CALLIMACHUS_DATA_DIR", None)
            else:
                os.environ["CALLIMACHUS_DATA_DIR"] = previous_data_dir
