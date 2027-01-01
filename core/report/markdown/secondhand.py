# core/report/markdown/secondhand.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Third-party pages about the cited works, kept apart from the evidence.

They are pointers for the reader: a badge, a count or a verdict never reads them.
"""
from __future__ import annotations

import html
import re
from urllib.parse import quote

from core.report.markdown.cells import _display_evidence_excerpt

_STANCE = {
    "supports": "reported as supporting the claim",
    "contradicts": "reported as contradicting the claim",
}
_REFUSED = {
    "page_unavailable": "the page could not be read, so it could not be checked",
    "quote_not_on_page": "the quoted passage is not on the page",
    "page_not_about_source": (
        "the page does not name the cited work, or it is not a page by others: it is the work's "
        "own page or prints the citing sentence"
    ),
    "quote_unrelated_to_claim": (
        "the quoted passage reports nothing usable about the citing sentence: it concerns something "
        "else, only names the work, repeats the sentence, or was reported both for and against"
    ),
}
_NOT_PERFORMED = {
    "no_provider": "no usable AI provider is configured for Verify",
    "provider_unsuitable": "the AI provider configured for Verify cannot answer this kind of question",
    "provider_refused": "the AI provider refused the key or the model",
    "provider_rate_limited": "the AI provider limited the number of requests",
    "provider_error": "the AI provider did not answer",
    "settings_changed": "the Verify settings changed after this run started",
    "invalid_answer": "the AI provider's answer could not be used",
    "no_search_key": "no usable Tavily or Mojeek key",
    "search_unavailable": "the search service did not answer",
    "pages_unavailable": "none of the pages found could be read",
    "no_title": "the reference has no title to search for",
    "run_limit": "limit of works searched in one run reached",
}


def not_performed_text(reason: str, detail: str = "") -> str:
    """Why a web search was not performed; the detail names services and statuses."""
    return f"web search not performed: {_NOT_PERFORMED[reason]}" + (f" ({detail})" if detail else "")


def _shown_url(url: str) -> str:
    """The same address, with every character Markdown could act on encoded."""
    scheme, separator, rest = quote(url, safe="%/:?#&=+,;@!").partition("://")
    # "~~" strikes through, "$x$" is a formula and ":name:" an emoji.
    rest = re.sub(r":(?=[^/?#:]*[A-Za-z_][^/?#:]*:)", "%3A", rest.replace("~", "%7E"))
    shown = scheme + separator + rest
    # Between letters or digits an underscore is only itself.
    return html.escape(re.sub(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])", "%5F", shown))


def pair_lines(findings, claim_id: str, ref_id: str) -> list[str]:
    """The warning under one claim-source pair."""
    return [
        f"    - ⚠️ secondhand web source, not evidence of the cited text: "
        f"{_shown_url(row['url'])} — {_STANCE[row['agent_stance']]} (see section 4b)"
        for row in findings
        if row["claim_id"] == claim_id and row["ref_id"] == ref_id
    ]


def render_secondhand(findings, claims, refs, not_performed=()) -> list[str]:
    """The separate section, or nothing without a page or a failed search to report."""
    if not findings and not not_performed:
        return []
    numbers = {claim["id"]: index for index, claim in enumerate(claims, 1)}
    lines = ["## 4b. Secondhand web sources (indirect; not evidence of the cited text)\n"]
    if findings:
        lines.append(
            "Pages by others, reported by an AI because the cited source could not be read or "
            "its abstract did not settle the citation. The program checked only that the quote is "
            "on the page; that the page prints the cited work's DOI or title, or its first author's "
            "name and the year, which another work by the same author may share; that it is neither "
            "the work's own page nor a copy of the manuscript; and that the quote concerns the "
            "sentence. Whether a page supports or contradicts the claim is the AI's reading. "
            "No verdict, badge or count uses them.\n"
        )
    for row in findings:
        if row["claim_id"] is None:
            continue
        lines.append(
            f"- **C{numbers[row['claim_id']]}** · **[{refs[row['ref_id']]['ref_number']}]** · "
            f"{_shown_url(row['url'])} — {_STANCE[row['agent_stance']]}"
        )
        lines.append(f"    - «{_display_evidence_excerpt(row['quote'])}»")
    refused = [row for row in findings if row["claim_id"] is None]
    if refused:
        lines.append("\nReported pages not shown beside a claim:\n")
        lines += [
            f"- **[{refs[row['ref_id']]['ref_number']}]** · {_shown_url(row['url'])} — "
            f"{_REFUSED[row['guard_result']]}"
            for row in refused
        ]
    if not_performed:
        lines.append(
            "\nNo search for pages by others was completed for these works, which says nothing "
            "about whether such pages exist:\n"
        )
        lines += [
            f"- **[{refs[row['ref_id']]['ref_number']}]** · "
            f"{not_performed_text(row['reason'], row['detail'])}"
            for row in not_performed
        ]
    lines.append("")
    return lines
