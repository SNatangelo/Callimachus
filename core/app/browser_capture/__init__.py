"""Chrome browser-capture integration for the Callimachus desktop app."""

from .install import EXTENSION_ID, NATIVE_HOST_NAME
from .service import (
    BrowserCaptureError,
    BrowserCaptureService,
    ack_identity_decision,
    ack_task_capture,
    extension_status,
    install_extension,
    open_in_browser,
    open_task_source,
    pending_identity_decisions,
    pending_task_captures,
    queue_identity_review,
    queue_library_capture,
    queue_task_capture,
    unregister_native_host,
)
from .host import run_native_host

__all__ = [
    "BrowserCaptureError",
    "BrowserCaptureService",
    "EXTENSION_ID",
    "NATIVE_HOST_NAME",
    "ack_identity_decision",
    "ack_task_capture",
    "extension_status",
    "install_extension",
    "open_in_browser",
    "open_task_source",
    "pending_identity_decisions",
    "pending_task_captures",
    "queue_identity_review",
    "queue_library_capture",
    "queue_task_capture",
    "run_native_host",
    "unregister_native_host",
]
