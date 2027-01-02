# core/report/ai_summary/waiting.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Wait for the model's answer without giving up the ability to stop.

A model call can hold its thread for minutes. The main thread only waits, so
Stop takes effect at once and the report is still written without a summary.
"""

from __future__ import annotations

import contextvars
import threading
import time
from typing import Callable, TypeVar

from core.infra.cli_process import live_trees
from core.report.ai_summary.artifact_io import SummaryGenerationError


_LOOK_SECONDS = 0.1
# On top of the provider's own limit: its short pauses before trying again.
_PAUSES_SECONDS = 120

_Answer = TypeVar("_Answer")


def answer_limit(backend: str) -> float:
    """The longest wait for one answer: the provider's own limit and its pauses."""
    if backend == "ollama":
        from core.verify.backends.ollama import _ollama_timeout as provider_limit
    else:
        from core.verify.backends._chat_transport import llm_timeout as provider_limit
    return provider_limit() + _PAUSES_SECONDS


def wait_for_answer(call: Callable[[], _Answer], seconds: float) -> _Answer:
    """Return what ``call`` returns, or raise what it raises, within ``seconds``."""
    context = contextvars.copy_context()
    outcome: dict[str, object] = {}
    finished = threading.Event()

    def ask() -> None:
        try:
            outcome["answer"] = context.run(call)
        except BaseException as exc:  # handed to the thread that waits
            outcome["error"] = exc
        finally:
            finished.set()

    limit = time.monotonic() + seconds
    try:
        threading.Thread(target=ask, name="callimachus-ai-summary", daemon=True).start()
        while not finished.wait(_LOOK_SECONDS):
            if time.monotonic() >= limit:
                raise SummaryGenerationError("the selected summary provider did not answer in time")
    except BaseException:
        live_trees.kill_all()  # a command-line tool left alone could still cost
        raise
    if "error" in outcome:
        raise outcome["error"]
    return outcome["answer"]
