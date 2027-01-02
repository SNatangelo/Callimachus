# core/verify/secondhand/agent.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Looks for third-party pages about one cited work, in place of an agent.

The app searches and reads the pages; the model only points at passages in
them, by page label. What it returns has the shape of an agent's answer and is
worth as little: ``guard.check_finding`` still decides what is shown. Search,
pages and model are passed in, so this module makes no request itself.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from core.fetch.storage.fetch_web_locate_identity import _names_author
from core.resolve.sources_identity_titles import _first_author_surname
from core.verify.claim_evidence.contracts.prompt_loader import load_prompt_spec
from core.verify.claim_evidence.contracts.schema import ContractError, exact_object
from core.verify.secondhand.guard import (
    _overlap, _quoted_on, _spans, is_own_page, names_source,
)
from core.verify.secondhand.page import read_page as read_response
from core.verify.secondhand.third_party import is_the_work
from core.verify.secondhand.words import stems

SELECT_PROMPT_SPEC = load_prompt_spec(
    Path(__file__).resolve().parents[1]
    / "claim_evidence" / "contracts" / "prompts" / "secondhand_select.json",
    "secondhand_select",
)
MAX_RESULTS = 6
MAX_PAGES = 4
MAX_EXCERPT_CHARS = 6_000
MAX_FINDINGS_PER_CLAIM = 2
# Two answers (the second only when a quote is not on its page), each asked for
# again once after a technical failure or an unusable reply.
_ATTEMPTS = 2
_MAX_REPLY_CHARS = 64 * 1024
_MAX_QUOTE_CHARS = 1_200
_CHUNK_CHARS = 600
_OMITTED = "\n[...]\n"


class NotPerformed(Exception):
    """The search of one work could not be completed: never "nothing found"."""

    def __init__(self, reason: str, detail: str = "", *, lasting: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        # The same would happen to every later work of the run.
        self.lasting = lasting


class ModelCallFailed(NotPerformed):
    """One model call failed; ``retry_in`` is the wait before another, if any."""

    def __init__(
        self, reason: str, detail: str = "", *, lasting: bool = False,
        retry_in: float | None = None,
    ):
        super().__init__(reason, detail, lasting=lasting)
        self.retry_in = retry_in


def _usable_url(url: Any) -> bool:
    """The addresses ``task_storage_answer`` accepts in a finding."""
    if not isinstance(url, str) or not url.isprintable() or re.search(r"\s", url):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return (
        parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname)
        and "@" not in parsed.netloc and parsed.netloc.isascii()
    )


def excerpt(page: str, sentences: Iterable[str], ref: Mapping[str, Any]) -> str:
    """The page, or the parts of a long one nearest to the work and the sentences."""
    if len(page) <= MAX_EXCERPT_CHARS:
        return page
    chunks = [
        part for line in page.split("\n") if line.strip()
        for part in re.findall(rf"\S.{{0,{_CHUNK_CHARS - 1}}}(?=\s|$)|\S+", line.strip())
    ]
    wanted = set().union(*(stems(sentence) for sentence in sentences))
    surname = _first_author_surname(dict(ref))
    scores = [
        len(wanted & stems(chunk)) + (3 if surname and _names_author(surname, chunk) else 0)
        for chunk in chunks
    ]
    kept: set[int] = set()
    size = 0
    for index in sorted(range(len(chunks)), key=lambda item: (-scores[item], item)):
        cost = len(chunks[index]) + len(_OMITTED)
        if size + cost <= MAX_EXCERPT_CHARS:
            kept.add(index)
            size += cost
    parts: list[str] = []
    previous = -1
    for index in sorted(kept):
        parts.append(("\n" if index == previous + 1 else _OMITTED) if parts else "")
        parts.append(chunks[index])
        previous = index
    return "".join(parts)


def _parse_reply(
    text: Any, pages: Mapping[str, Any], asked: frozenset[str], limit: int,
) -> list[dict[str, Any]]:
    """The findings of one reply; any departure from the contract refuses it."""
    if not isinstance(text, str) or len(text) > _MAX_REPLY_CHARS:
        raise ContractError("reply is not usable text")
    rows = exact_object(text, frozenset({"findings"}))["findings"]
    if not isinstance(rows, list):
        raise ContractError("findings must be a list")
    findings: list[dict[str, Any]] = []
    for row in rows:
        finding = exact_object(row, frozenset({"page_id", "claim_ids", "stance", "quote"}))
        claim_ids = finding["claim_ids"]
        if (
            not isinstance(claim_ids, list) or not claim_ids
            or not all(isinstance(item, str) and item in asked for item in claim_ids)
            or len(set(claim_ids)) != len(claim_ids)
        ):
            raise ContractError("claim_ids must name claims of the request")
        if not isinstance(finding["page_id"], str) or finding["page_id"] not in pages:
            raise ContractError("page_id is not one of the pages")
        if finding["stance"] not in ("supports", "contradicts"):
            raise ContractError("stance is invalid")
        quote = finding["quote"]
        if not isinstance(quote, str) or not quote.strip() or len(quote) > _MAX_QUOTE_CHARS:
            raise ContractError("quote is invalid")
        try:
            quote.encode("utf-8")
        except UnicodeEncodeError:  # half a character: it can be neither sent nor stored
            raise ContractError("quote is not text") from None
        if finding not in findings:
            findings.append(finding)
    # A passage past the limit that reads a kept one the other way goes on too:
    # the guard must see both to refuse both.
    kept = findings[:limit]
    return kept + [
        row for row in findings[limit:] if any(_opposed(row, other, pages) for other in kept)
    ]


def _opposed(
    finding: Mapping[str, Any], other: Mapping[str, Any], pages: Mapping[str, tuple[str, str]],
) -> bool:
    """Whether two findings read one passage for and against one claim."""
    text = pages[finding["page_id"]][1]
    return (
        finding["stance"] != other["stance"] and text == pages[other["page_id"]][1]
        and bool(set(finding["claim_ids"]) & set(other["claim_ids"]))
        and _overlap(_spans(text, finding["quote"]), _spans(text, other["quote"]))
    )


def _ask(
    call_model: Callable[[str, str], str], payload: Mapping[str, Any],
    pages: Mapping[str, Any], limit: int, wait: Callable[[float], bool],
) -> list[dict[str, Any]]:
    user = json.dumps(payload, ensure_ascii=False)
    asked = frozenset(claim["claim_id"] for claim in payload["claims"])
    failure = NotPerformed("invalid_answer")
    for attempt in range(_ATTEMPTS):
        try:
            reply = call_model(SELECT_PROMPT_SPEC.system_prompt, user)
            return _parse_reply(reply, pages, asked, limit)
        except ContractError:
            failure = NotPerformed("invalid_answer")
        except ModelCallFailed as exc:
            failure = exc
            if exc.retry_in is None or attempt + 1 == _ATTEMPTS or not wait(exc.retry_in):
                break
    raise failure


def _pause(seconds: float) -> bool:
    """Sleep in short slices, so that Stop is not held back."""
    deadline = time.monotonic() + seconds
    while (left := deadline - time.monotonic()) > 0:
        time.sleep(min(left, 0.5))
    return True


def research_work(
    ref: Mapping[str, Any], claims: Sequence[Mapping[str, str]], *,
    search: Callable[[], Iterable[Mapping[str, Any]]],
    read_page: Callable[[str], Mapping[str, Any] | None],
    call_model: Callable[[str, str], str],
    wait: Callable[[float], bool] = _pause,
) -> list[dict[str, Any]]:
    """Findings on one cited work as ``claim_ids``, ``url``, ``stance`` and ``quote``.

    ``claims`` are the sentences that cite it, each with its ``claim_id``.

    An empty list means that the search answered and nothing was found on the
    pages that could be read. Anything short of that raises ``NotPerformed``.
    ``wait`` answers whether it did wait: if not, the call is not repeated.
    """
    urls = list(dict.fromkeys(
        row.get("url") for row in search()
        if _usable_url(row.get("url")) and not is_the_work(row["url"], ref)
    ))[:MAX_PAGES]
    if not urls:
        return []
    responses = {url: read_page(url) for url in urls}
    texts = {url: read_response(response)[1] for url, response in responses.items()}
    if not any(texts.values()):
        raise NotPerformed("pages_unavailable")
    pages = {
        f"p{number}": (url, text) for number, (url, text) in enumerate(
            ((url, text) for url, text in texts.items()
             if text and names_source(text, ref) and not is_own_page(url, responses[url], ref)),
            start=1,
        )
    }
    if not pages:
        return []
    sentences = [claim["sentence"] for claim in claims]
    limit = MAX_FINDINGS_PER_CLAIM * len(claims)
    payload: dict[str, Any] = {
        "cited_work": {
            "title": ref.get("title"),
            "first_author": _first_author_surname(dict(ref)),
            "year": ref.get("year"),
        },
        "claims": [dict(claim) for claim in claims],
        "max_findings": limit,
        "pages": [
            {"page_id": page_id, "untrusted_page_text": excerpt(text, sentences, ref)}
            for page_id, (_url, text) in pages.items()
        ],
    }
    findings = _ask(call_model, payload, pages, limit, wait)
    missing = [row for row in findings if not _on_page(row, pages)]
    if missing:
        payload["quotes_not_found_on_their_page"] = missing
        payload["correction"] = (
            "These quotes of your previous answer are not on the page they name. Answer again: "
            "copy each quote exactly from its page, or leave it out."
        )
        try:
            findings = _ask(call_model, payload, pages, limit, wait)
        except NotPerformed:
            pass  # the first answer stands; the guard refuses its wrong quotes
    return [
        {
            "claim_ids": row["claim_ids"], "url": pages[row["page_id"]][0],
            "stance": row["stance"], "quote": row["quote"],
        }
        for row in findings
    ]


def _on_page(finding: Mapping[str, Any], pages: Mapping[str, tuple[str, str]]) -> bool:
    url, text = pages[finding["page_id"]]
    return _quoted_on(text, finding["quote"], url)
