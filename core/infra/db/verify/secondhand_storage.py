#!/usr/bin/env python3
# core/infra/db/verify/secondhand_storage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Append-only record of the third-party pages reported about cited works.

A row is never citation evidence: it holds what the agent, or the AI provider
in its place, claimed about a page (``stance``, untrusted) and what the program
found when it read that page itself. One row per finding and claim it concerns;
a refused finding has one row without a claim. A search that could not be
completed has no row: its task stays open and holds the reason. Of the verifier
the module only borrows, on reading, the way two printings of a text are compared.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Iterable, Mapping

from core.infra.db.repository_helpers import _now

ACCEPTED = "accepted"
GUARD_RESULTS = (
    ACCEPTED,
    "page_unavailable",
    "quote_not_on_page",
    "page_not_about_source",
    "quote_unrelated_to_claim",
)

SECONDHAND_DDL = f"""
CREATE TABLE IF NOT EXISTS secondhand_findings (
  finding_id INTEGER PRIMARY KEY AUTOINCREMENT,
  answer_id TEXT NOT NULL REFERENCES task_answers(answer_id),
  finding_order INTEGER NOT NULL CHECK(typeof(finding_order)='integer' AND finding_order>=0),
  ref_id TEXT NOT NULL REFERENCES operational_references(ref_id),
  claim_id TEXT REFERENCES claims(claim_id),
  url TEXT NOT NULL CHECK(length(trim(url))>0),
  agent_stance TEXT NOT NULL CHECK(agent_stance IN ('supports','contradicts')),
  quote TEXT NOT NULL CHECK(length(trim(quote))>0),
  guard_result TEXT NOT NULL CHECK(guard_result IN ({','.join(f"'{item}'" for item in GUARD_RESULTS)})),
  page_sha256 TEXT CHECK(page_sha256 IS NULL OR (length(page_sha256)=64 AND page_sha256 NOT GLOB '*[^0-9a-f]*')),
  checked_at TEXT NOT NULL,
  CHECK((guard_result='accepted') = (claim_id IS NOT NULL)),
  CHECK((guard_result='page_unavailable') = (page_sha256 IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_secondhand_findings_unit
ON secondhand_findings(answer_id, finding_order, claim_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_secondhand_findings_refused_once
ON secondhand_findings(answer_id, finding_order) WHERE claim_id IS NULL;
CREATE TRIGGER IF NOT EXISTS secondhand_findings_no_update BEFORE UPDATE ON secondhand_findings
BEGIN SELECT RAISE(ABORT, 'secondhand_findings is append-only'); END;
CREATE TRIGGER IF NOT EXISTS secondhand_findings_no_delete BEFORE DELETE ON secondhand_findings
BEGIN SELECT RAISE(ABORT, 'secondhand_findings is append-only'); END;
"""

# Why the web search about a work was not performed. "Nothing found" is not here:
# it is an answer, and closes the task.
NOT_PERFORMED_REASONS = (
    "no_provider", "provider_unsuitable", "provider_refused", "provider_rate_limited",
    "provider_error", "settings_changed", "invalid_answer", "no_search_key",
    "search_unavailable", "pages_unavailable", "no_title", "run_limit",
)
_NOT_PERFORMED_STAGE = "web_research"
# An open question of this step that nobody is expected to answer.
NOT_PERFORMED_SQL = (
    "(slot='research' AND status='pending' "
    f"AND COALESCE(last_error_stage,'')='{_NOT_PERFORMED_STAGE}')"
)

_COLUMNS = (
    "ref_id", "claim_id", "url", "agent_stance", "quote", "guard_result", "page_sha256",
)


def apply_research_answer(
    repo, *, task_id: str, generation: int, answer_id: str,
    rows: Iterable[Mapping[str, Any]], task_payload: Mapping[str, Any],
) -> None:
    """Store the checked findings and close their task in one transaction.

    ``apply_task`` commits when it returns and rolls back when it refuses, so it
    comes last: the findings are kept only together with their closed task.
    """
    with repo._write_transaction():
        now = _now()
        repo._conn.executemany(
            "INSERT INTO secondhand_findings(answer_id, finding_order, "
            f"{', '.join(_COLUMNS)}, checked_at) VALUES(?,?,{','.join('?' * len(_COLUMNS))},?)",
            [
                (answer_id, row["finding_order"], *(row[name] for name in _COLUMNS), now)
                for row in rows
            ],
        )
        repo.apply_task(
            task_id, task_payload=dict(task_payload), expected_status="answered",
            expected_generation=generation, expected_task_kind="web_research",
        )


def _borne_out(repo, row: Mapping[str, Any]) -> bool:
    """Whether the stored answer about that work holds what the row says."""
    # Imported here: the verifier imports this package.
    from core.verify.claim_evidence.evidence.grounding import normalize_for_matching

    held = repo._conn.execute(
        "SELECT f.url, f.stance, f.quote FROM task_research_answer_findings f "
        "JOIN task_answers a ON a.answer_id=f.answer_id "
        "WHERE f.answer_id=? AND f.finding_order=? AND a.task_id=?",
        (row["answer_id"], row["finding_order"], f"research:{row['ref_id']}"),
    ).fetchone()
    if held is None:
        return False
    if row["claim_id"] is not None and repo._conn.execute(
        "SELECT 1 FROM task_research_answer_finding_claims "
        "WHERE answer_id=? AND finding_order=? AND claim_id=?",
        (row["answer_id"], row["finding_order"], row["claim_id"]),
    ).fetchone() is None:
        return False
    url, stance, quote = held
    # The row may print the quote as the page does: other case, spaces or marks.
    printed = [
        normalize_for_matching(unicodedata.normalize("NFC", str(text)))
        for text in (quote, row["quote"])
    ]
    return (url, stance) == (row["url"], row["agent_stance"]) and printed[0] == printed[1]


def list_findings(repo) -> list[dict[str, Any]]:
    """Findings on the current references, in the order they were recorded.

    A source correction replaces the reference it applies to. What was found
    about the old one says nothing of the new, so it stays in the table only.
    A row is not trusted either: it must be borne out by the answer given about
    its reference, and name a claim that cites it and that the answer named.
    """
    parse = repo.effective_parse_payload()
    refs = {ref["id"] for ref in parse.get("references", [])}
    claims = {claim["id"] for claim in parse.get("claims", [])}
    cited = {(item.get("claim_id"), item.get("ref_id")) for item in parse.get("citations", [])}
    names = ("finding_id", "answer_id", "finding_order", *_COLUMNS, "checked_at")
    rows = [
        dict(zip(names, row))
        for row in repo._conn.execute(
            f"SELECT {', '.join(names)} FROM secondhand_findings ORDER BY finding_id"
        )
    ]
    return [
        row for row in rows
        if row["ref_id"] in refs
        and (row["claim_id"] is None or (
            row["claim_id"] in claims and (row["claim_id"], row["ref_id"]) in cited
        ))
        and _borne_out(repo, row)
    ]


def record_not_performed(repo, task_id: str, *, reason: str, detail: str = "") -> None:
    """Keep the question open, with why its search could not be completed."""
    if reason not in NOT_PERFORMED_REASONS:
        raise ValueError("unknown reason for a web search not performed")
    record = repo.get_task(task_id)
    repo.update_task_payload(task_id, {
        **(record.task_payload or {}),
        "last_error": {
            "stage": _NOT_PERFORMED_STAGE, "type": reason, "message": detail, "traceback": "",
        },
    })


def list_not_performed(repo) -> list[dict[str, str]]:
    """Current references whose web search was not performed, and why."""
    refs = {ref["id"] for ref in repo.effective_parse_payload().get("references", [])}
    return [
        {"ref_id": row[0], "reason": row[1], "detail": row[2]}
        for row in repo._conn.execute(
            "SELECT ref_id, last_error_type, last_error_message FROM tasks "
            f"WHERE {NOT_PERFORMED_SQL} ORDER BY rowid"
        )
        if row[0] in refs
    ]


def awaiting_an_answer(tasks: Iterable[Any]) -> list[Any]:
    """Open tasks without the searches not performed: nobody can answer those."""
    return [
        task for task in tasks
        if task.slot != "research"
        or ((task.task_payload or {}).get("last_error") or {}).get("stage") != _NOT_PERFORMED_STAGE
    ]
