# core/verify/backends/context_fit.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Choose a context window for a local model before a prompt is sent.

Pure and I/O-free. Each local backend owns one small adapter that reads the
server's limits into :class:`ContextLimits` (or returns ``None`` when it
cannot tell); :func:`fit_context` then decides, for one prompt, whether the
backend must request a larger window, may send as configured, or must not
send at all because the prompt cannot fit.

Token counts are estimated from UTF-8 bytes, without a tokenizer, using two
bounds:

* the sizing bound (2.5 bytes per token) over-estimates, so the window it
  picks leaves room even for dense text. Measured on full-text jury prompts
  with Granite, the ratio is about 3.4 characters per token;
* the rejection bound (4 bytes per token) is lenient. A prompt is refused
  before sending only when even this bound cannot fit. A false refusal would
  end a jury request that the server could have answered, whereas a borderline
  prompt that is sent is still checked by the server itself.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from core.verify.backends.errors import ContextWindowExceededError

CONTEXT_LADDER = (4096, 8192, 16384, 32768, 65536, 131072)
_SIZING_BYTES_PER_TOKEN = 2.5
_REJECTION_BYTES_PER_TOKEN = 4.0
_TEMPLATE_OVERHEAD_TOKENS = 64
_MARGIN_TOKENS = 512


@dataclass(frozen=True)
class ContextLimits:
    """What one server allows for one model.

    ``window`` is the largest window a request may use. When ``adjustable``
    is true, a request may ask for any window up to it (Ollama's
    ``options.num_ctx``). When it is false, the window was fixed when the
    model was loaded or by the operator, and a request cannot change it.
    """

    window: int
    adjustable: bool


def required_tokens(
    system: str, user: str, max_output_tokens: int | None,
    *, bytes_per_token: float = _SIZING_BYTES_PER_TOKEN,
    min_user_bytes: int = 0,
) -> int:
    """Estimated prompt tokens plus room for the answer and a safety margin."""
    user_bytes = max(len((user or "").encode("utf-8")), min_user_bytes)
    size = len((system or "").encode("utf-8")) + user_bytes
    prompt = math.ceil(size / bytes_per_token) + _TEMPLATE_OVERHEAD_TOKENS
    return prompt + max(0, max_output_tokens or 0) + _MARGIN_TOKENS


def fit_context(
    limits: ContextLimits | None,
    system: str,
    user: str,
    max_output_tokens: int | None,
    *,
    backend: str,
    model: str,
    largest_user_bytes: int = 0,
) -> int | None:
    """Return the window to request, ``None`` to send as configured, or raise.

    * Unknown limits (``None``): return ``None``; behaviour stays as before.
    * The prompt cannot fit even by the lenient bound: raise
      :class:`ContextWindowExceededError` before anything is sent. The same
      holds when a later message of the series, ``largest_user_bytes`` long,
      cannot fit; that size never changes the window asked for this prompt.
    * Fixed window: return ``None``; the server applies its own window.
    * Adjustable window: return the smallest ladder step that holds the
      sizing estimate, capped at ``limits.window``.
    """
    if limits is None:
        return None
    lenient = required_tokens(
        system, user, max_output_tokens,
        bytes_per_token=_REJECTION_BYTES_PER_TOKEN,
        min_user_bytes=largest_user_bytes,
    )
    if lenient > limits.window:
        raise ContextWindowExceededError(
            f"prompt needs about {lenient} tokens but {model} has a "
            f"{limits.window}-token context window",
            backend=backend,
            required_tokens=lenient,
            window_tokens=limits.window,
        )
    if not limits.adjustable:
        return None
    sized = required_tokens(system, user, max_output_tokens)
    step = next((step for step in CONTEXT_LADDER if step >= sized), limits.window)
    return min(step, limits.window)
