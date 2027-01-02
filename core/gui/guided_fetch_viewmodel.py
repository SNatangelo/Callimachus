# core/gui/guided_fetch_viewmodel.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure presentation model for the optional guided Fetch window."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import os
from pathlib import Path
import re
from string import Formatter
from typing import Any, Mapping
from urllib.parse import parse_qsl, quote, quote_plus, unquote, urlparse

from core.app.guided_fetch import can_request_guided_fulltext, source_display_title

from .sources.summary_text import cited_authors_text
from .guided.detail_panel_texts import (
    _acquisition_message,
    _elevated_suspicion_guidance,
    _fact_value,
    _finding_evidence_rows,
    _finding_message,
    _no_action_guidance,
    _rejected_answer_guidance,
    _resolution_status_label,
    _retracted_guidance,
    _review_labels_notice,
    _rows,
    _source_identity_confirmation_label,
    _tier_label,
)
from .guided.status_presentation import (
    _concern_reason,
    _mapping,
    _no_text_presentation,
    _review_presentation,
    _risk_presentation,
    _string_or_none,
)


_STATUS = {
    "fulltext": {
        "label": "Full text", "color": "green", "marker": "✓",
        "tooltip": "Full text was acquired for this reference.",
    },
    "abstract": {
        "label": "Abstract", "color": "yellow", "marker": "●",
        "tooltip": "An abstract was acquired; full text was not recorded.",
    },
}
_OVERVIEW_AVAILABILITY = {
    "green": "fulltext",
    "yellow": "abstract",
    "blue": "guided_fetch_status_known_no_text",
    "purple": "guided_fetch_overview_access_blocked",
    "neutral": "guided_fetch_status_identity_uncertain",
    "amber": "guided_fetch_overview_not_found",
    "red": "guided_fetch_overview_refuted",
}
_DEFAULT_SEARCH_URL = "https://www.google.com/search?q={query}"
_DEFAULT_SEARCH_QUERY = "{raw_entry}"
_SEARCH_FIELDS = frozenset({
    "raw_entry", "title", "doi", "pmid", "isbn", "year", "ay_surname", "source_type",
})


@dataclass(frozen=True)
class SourceRow:
    ref_id: str
    ref_number: int | None
    title: str
    title_tooltip: str
    status: str
    status_label: str
    status_color: str
    status_marker: str
    status_tooltip: str
    suspected_fabricated: bool
    fabrication_reason: str | None
    retracted: bool
    bibliographic_concern: dict[str, Any] | None
    bibliographic_review_labels: tuple[dict[str, Any], ...]
    risk_label: str
    risk_tooltip: str
    review_label: str
    review_tooltip: str


class GuidedFetchViewModel:
    """Render audit-backed inventory data without mutating run state."""

    def __init__(
        self,
        inventory: dict[str, Any],
        *,
        env: dict[str, str] | None = None,
        labels: Mapping[str, str] | None = None,
    ):
        self._labels = labels or {}
        references = inventory.get("references") if isinstance(inventory, dict) else None
        if not isinstance(references, list):
            raise ValueError("guided Fetch inventory requires references")
        self.inventory = inventory
        self._entries = {
            entry["ref_id"]: entry
            for entry in references
            if isinstance(entry, dict) and isinstance(entry.get("ref_id"), str)
        }
        environment = os.environ if env is None else env
        self._search_url_template = _validate_template(
            environment.get("CITATION_VERIFIER_GUIDED_SEARCH_URL", _DEFAULT_SEARCH_URL),
            allowed_fields={"query"}, required_fields={"query"}, label="search URL",
        )
        if not _is_safe_http_url(_render_template(self._search_url_template, {"query": "query"})):
            raise ValueError("guided Fetch search URL must be a credential-free HTTP(S) URL with a hostname")
        self._search_query_template = _validate_template(
            environment.get("CITATION_VERIFIER_GUIDED_SEARCH_QUERY", _DEFAULT_SEARCH_QUERY),
            allowed_fields=_SEARCH_FIELDS, required_fields=None, label="search query",
        )

    def rows(self, *, staged_tiers: Mapping[str, str] | None = None) -> list[SourceRow]:
        staged_tiers = staged_tiers or {}
        return [self.row(ref_id, staged_tier=staged_tiers.get(ref_id)) for ref_id in self._entries]

    def overview(self, *, staged_tiers: Mapping[str, str] | None = None) -> dict[str, Any]:
        """Summarize recorded warnings and text availability across the whole run."""
        rows = self.rows(staged_tiers=staged_tiers)
        suspects = set()
        warnings = set()
        counts = Counter(row.status_color for row in rows)
        for row in rows:
            level = (row.bibliographic_concern or {}).get("level")
            if row.suspected_fabricated or level == "high_fabrication_suspicion":
                suspects.add(row.ref_id)
            elif (
                row.risk_label or row.review_label or row.status_color in {"amber", "red"}
                or self.identity_review(row.ref_id) is not None
            ):
                warnings.add(row.ref_id)
        return {
            "total": len(rows),
            "suspect_refs": frozenset(suspects),
            "warning_refs": frozenset(warnings),
            "availability": tuple(
                (tone, label, counts[tone]) for tone, label in _OVERVIEW_AVAILABILITY.items()
                if counts[tone]
            ),
        }

    def ocr_queue(self) -> list[dict[str, Any]]:
        """Return scans that still need OCR or can be retried after failure."""
        return [scan for scan in self.ocr_entries() if scan["status"] in {"pending", "failed"}]

    def ocr_entries(self) -> list[dict[str, Any]]:
        """Return safe OCR states so a reopened window can show completed work."""
        scans = self.inventory.get("ocr_queue") or []
        if not isinstance(scans, list):
            raise ValueError("guided Fetch OCR queue must be a list")
        result = []
        for scan in scans:
            if not isinstance(scan, dict):
                raise ValueError("guided Fetch OCR queue contains an invalid entry")
            ref_id = scan.get("ref_id")
            scan_id = scan.get("scan_id")
            if not isinstance(ref_id, str) or ref_id not in self._entries:
                raise ValueError("guided Fetch OCR scan has no known reference")
            if not isinstance(scan_id, str) or not scan_id:
                raise ValueError("guided Fetch OCR scan has no identifier")
            if self.row(ref_id).status == "fulltext":
                continue
            status = scan.get("status")
            if status not in {"pending", "done", "failed"}:
                raise ValueError("guided Fetch OCR scan has an invalid status")
            result.append({
                "ref_id": ref_id,
                "scan_id": scan_id,
                "status": status,
                "display_name": str(scan.get("display_name") or "PDF"),
                "reason": str(scan.get("reason") or ""),
            })
        return result

    def row(self, ref_id: str, *, staged_tier: str | None = None) -> SourceRow:
        entry = self.entry(ref_id)
        parsed = _mapping(entry.get("parsed"))
        fetch = _mapping(entry.get("fetch"))
        tier = staged_tier if staged_tier in _STATUS else fetch.get("tier")
        status = tier if tier in {"fulltext", "abstract"} else "none"
        resolve = _mapping(entry.get("resolve"))
        retracted = resolve.get("retracted") is True
        suspicion = _mapping(entry.get("fabrication_suspicion"))
        concern = _mapping_or_none(entry.get("bibliographic_concern"))
        review_labels = tuple(
            item for item in entry.get("bibliographic_review_labels") or []
            if isinstance(item, dict)
        )
        text = self._labels
        risk_label, risk_tooltip = _risk_presentation(
            concern, bool(suspicion.get("suspected")),
            _string_or_none(suspicion.get("reason")),
            retracted=retracted, labels=text,
        )
        review_label, review_tooltip = _review_presentation(review_labels, text)
        style = (
            {
                **_STATUS[status],
                "label": text.get(status, _STATUS[status]["label"]),
                "tooltip": text.get(
                    f"guided_fetch_status_{status}_tooltip", _STATUS[status]["tooltip"]
                ),
            }
            if status != "none"
            else _no_text_presentation(entry, fetch, concern, review_labels, text)
        )
        ref_number = _int_or_none(entry.get("ref_number"))
        title = source_display_title(
            parsed, ref_number=ref_number, ref_id=ref_id,
        )
        parsed_title = _string_or_none(parsed.get("title"))
        raw_entry = _string_or_none(
            parsed.get("raw_entry") or parsed.get("normalized_raw_entry")
        )
        title_tooltip = (
            text.get("guided_fetch_title_tooltip_recorded", "Title recorded in the citation.")
            if parsed_title and title == parsed_title.strip()
            else text.get(
                "guided_fetch_title_tooltip_citation",
                "Full citation shown because no displayable title was recorded.",
            )
            if raw_entry and title == raw_entry.strip()
            else text.get(
                "guided_fetch_title_tooltip_missing",
                "No title or original citation was recorded. Add citation details to identify this source.",
            )
        )
        return SourceRow(
            ref_id=ref_id,
            ref_number=ref_number,
            title=title,
            title_tooltip=title_tooltip,
            status=status,
            status_label=style["label"],
            status_color=style["color"],
            status_marker=style["marker"],
            status_tooltip=style["tooltip"],
            suspected_fabricated=bool(suspicion.get("suspected")),
            fabrication_reason=_string_or_none(suspicion.get("reason")),
            retracted=retracted,
            bibliographic_concern=concern,
            bibliographic_review_labels=review_labels,
            risk_label=risk_label,
            risk_tooltip=risk_tooltip,
            review_label=review_label,
            review_tooltip=review_tooltip,
        )

    def entry(self, ref_id: str) -> dict[str, Any]:
        try:
            return self._entries[ref_id]
        except KeyError as exc:
            raise ValueError("unknown guided Fetch reference") from exc

    def detail_tabs(self, ref_id: str) -> dict[str, Any]:
        """Return the fixed detail-tab payloads; never infer missing facts."""
        entry = self.entry(ref_id)
        fetch = _mapping(entry.get("fetch"))
        source = _mapping(fetch.get("best_source"))
        preview = {"path": self.preview_path(ref_id)}
        if (
            preview["path"] is not None
            and fetch.get("preview_kind") == "guided_ocr_staged"
        ):
            preview["kind"] = "guided_ocr_staged"
        return {
            "Parsed": _mapping(entry.get("parsed")),
            "Resolved": _mapping(entry.get("resolve")),
            "Acquired": {
                "tier": fetch.get("tier"),
                "sources": list(fetch.get("sources") or []),
                "attempts": list(fetch.get("attempts") or []),
                "pending_tasks": list(fetch.get("pending_tasks") or []),
                "best_source": source,
            },
            "Preview": preview,
        }

    def detail_panels(
        self, ref_id: str, *, labels: Mapping[str, str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """Return concise, presentation-neutral details and their audit payloads.

        The raw values intentionally remain available unchanged in ``raw``.  The
        curated rows are only a reading aid; they do not add or infer evidence.
        """
        raw = self.detail_tabs(ref_id)
        parsed = raw["Parsed"]
        resolved = raw["Resolved"]
        acquired = raw["Acquired"]
        entry = self.entry(ref_id)
        fetch = _mapping(entry.get("fetch"))
        concern = _mapping_or_none(entry.get("bibliographic_concern"))
        suspicion = _mapping(entry.get("fabrication_suspicion"))
        identifier = _mapping(resolved.get("resolved_identifier"))
        pending = acquired["pending_tasks"]
        sources = acquired["sources"]
        attempts = acquired["attempts"]
        labels = labels or {}
        preview_kind = raw["Preview"].get("kind")
        if preview_kind == "guided_ocr_staged":
            preview_heading = labels.get(
                "guided_fetch_staged_ocr_heading", "Staged OCR text"
            )
            preview_message = labels.get(
                "guided_fetch_staged_ocr_message",
                "This OCR text is staged and pending Fetch checks; it is not an admitted source.",
            )
            preview_status = labels.get(
                "guided_fetch_staged_ocr_status",
                "Staged OCR text; pending Fetch checks and not admitted for verification.",
            )
        elif preview_kind == "guided_source_staged":
            preview_heading = labels.get(
                "guided_fetch_staged_source_heading", "Source received"
            )
            preview_message = labels.get(
                "guided_fetch_staged_source_message",
                "Select Continue to run the Fetch checks for this file.",
            )
            preview_status = labels.get(
                "guided_fetch_staged_source_status",
                "Select Continue to apply this source to the analysis.",
            )
        else:
            preview_heading = labels.get(
                "guided_fetch_preview_headline", "Source preview"
            )
            preview_message = labels.get(
                "guided_fetch_preview_message",
                "A text preview is shown below when an acquired source is available.",
            )
            preview_status = None
        return {
            "Parsed": _detail_panel(
                labels.get("guided_fetch_parsed_headline", "Citation received"),
                labels.get(
                    "guided_fetch_parsed_message",
                    "These are the bibliographic details Callimachus received for this reference.",
                ),
                _rows((
                    (
                        labels.get("guided_fetch_row_citation_as_received", "Citation as received"),
                        _citation_as_received(parsed),
                    ),
                    (labels.get("guided_fetch_row_authors", "Authors"),
                     cited_authors_text(parsed, "; ".join(parsed.get("authors") or []))),
                    (labels.get("guided_fetch_row_title", "Title"), parsed.get("title")),
                    (labels.get("guided_fetch_row_journal", "Journal"), parsed.get("journal")),
                    (labels.get("guided_fetch_row_volume", "Volume"), parsed.get("volume")),
                    (labels.get("guided_fetch_row_issue", "Issue"), parsed.get("issue")),
                    (labels.get("guided_fetch_row_pages", "Pages"), parsed.get("pages")),
                    ("DOI", parsed.get("doi")),
                    (labels.get("guided_fetch_row_year", "Publication year"), parsed.get("year")),
                    ("PMID", parsed.get("pmid")),
                    ("ISBN", parsed.get("isbn")),
                ), labels=labels), raw["Parsed"],
            ),
            "Resolved": _detail_panel(
                labels.get("guided_fetch_resolved_headline", "Bibliographic lookup"),
                _finding_message(
                    resolved, concern, suspicion,
                    labels=labels,
                ),
                _rows((
                    (labels.get("guided_fetch_row_lookup_result", "Lookup result"),
                     _resolution_status_label(resolved.get("status"), labels=labels)),
                    (labels.get("guided_fetch_row_lookup_route", "Lookup route"),
                     resolved.get("via")),
                    (labels.get("guided_fetch_identity_resolved_identifier", "Resolved identifier"),
                     _identifier_text(identifier)),
                    (labels.get("guided_fetch_row_matched_title", "Matched title"),
                     resolved.get("matched_title")),
                    (labels.get("guided_fetch_row_resolved_link", "Resolved link"),
                     resolved.get("url")),
                    (labels.get("guided_fetch_row_fulltext_links", "Full-text links recorded"),
                     len(resolved.get("fulltext_links") or [])),
                    (labels.get("guided_fetch_row_search_attempts", "Search attempts recorded"),
                     len(resolved.get("attempts") or [])),
                    (labels.get("guided_fetch_row_recorded_explanation", "Recorded explanation"),
                     resolved.get("reason")),
                ), labels=labels), raw["Resolved"],
                evidence_rows=_finding_evidence_rows(
                    entry, concern, suspicion, labels=labels,
                ),
            ),
            "Acquired": _detail_panel(
                labels.get("guided_fetch_acquired_headline", "Source acquisition"),
                _acquisition_message(fetch, pending, labels=labels),
                _rows((
                    (labels.get("guided_fetch_row_available_text", "Available text"),
                     _tier_label(acquired.get("tier"), labels=labels)),
                    (labels.get("guided_fetch_row_sources_recorded", "Sources recorded"),
                     len(sources)),
                    (labels.get("guided_fetch_row_fetch_attempts", "Fetch attempts recorded"),
                     len(attempts)),
                    (labels.get("guided_fetch_row_pending_actions", "Pending actions"),
                     len(pending)),
                    (labels.get("guided_fetch_row_best_source", "Best source"),
                     _source_label(acquired.get("best_source"))),
                    (
                        labels.get(
                            "guided_fetch_row_identity_confirmation", "Identity confirmation"
                        ),
                        _source_identity_confirmation_label(
                            acquired.get("best_source"), labels=labels,
                        ),
                    ),
                ), labels=labels), raw["Acquired"],
            ),
            "Preview": _detail_panel(
                preview_heading,
                preview_message,
                _rows((
                    (
                        labels.get("guided_fetch_row_preview_status", "Preview status"),
                        preview_status,
                    ),
                    (labels.get("guided_fetch_row_preview_file", "Preview file"),
                     raw["Preview"].get("path")),
                ), labels=labels),
                raw["Preview"],
            ),
        }

    def can_submit_source(self, ref_id: str) -> bool:
        """Return whether Fetch currently owns a pending task for this source."""
        fetch = _mapping(self.entry(ref_id).get("fetch"))
        return any(
            isinstance(task, dict) and task.get("task_kind") in {"fetch", "browser_challenge"}
            for task in fetch.get("pending_tasks") or []
        )

    def can_request_fulltext(
        self, ref_id: str, *, replace_existing: bool = False,
        allow_flagged_no_text: bool = False,
    ) -> bool:
        """Return whether the paused run can request a new source for this entry."""
        return can_request_guided_fulltext(
            self.inventory, self.entry(ref_id), replace_existing=replace_existing,
            allow_flagged_no_text=allow_flagged_no_text,
        )

    def flagged_no_text_request_available(self, ref_id: str) -> bool:
        """Identify the explicit-only request path for a flagged reference without text."""
        return (
            self.can_request_fulltext(ref_id, allow_flagged_no_text=True)
            and not self.can_request_fulltext(ref_id)
        )

    def identity_review(self, ref_id: str) -> dict[str, Any] | None:
        """Return the one pending, safe-to-display identity review for a reference."""
        fetch = _mapping(self.entry(ref_id).get("fetch"))
        reviews = [
            task for task in fetch.get("pending_tasks") or []
            if isinstance(task, dict)
            and task.get("task_kind") == "source_identity_attestation"
        ]
        if not reviews:
            return None
        if len(reviews) != 1:
            raise ValueError("guided Fetch reference has multiple pending identity reviews")
        task = reviews[0]
        target = task.get("target_sha256")
        task_id = task.get("task_id")
        if not isinstance(task_id, str) or not task_id or not isinstance(target, str) or not target:
            raise ValueError("guided Fetch identity review has no closed task target")
        source = _mapping(task.get("source_identity"))
        reference = _mapping(task.get("reference"))
        cited_title = reference.get("title")
        citation_label = source_display_title(
            reference,
            ref_number=_int_or_none(
                reference.get("ref_number") or self.entry(ref_id).get("ref_number")
            ),
            ref_id=ref_id,
        )
        citation_label_kind = (
            "Cited title"
            if isinstance(cited_title, str)
            and citation_label == cited_title.strip()
            else "Citation"
        )
        resolve = _mapping(task.get("resolve_identity"))
        return {
            "task_id": task_id,
            "target_sha256": target,
            "source_text_id": task.get("source_text_id"),
            "source_tier": task.get("source_tier"),
            "cited_title": cited_title,
            "citation_label": citation_label,
            "citation_label_kind": citation_label_kind,
            "resolved_title": resolve.get("matched_title"),
            "resolved_identifier": _identifier_text(_mapping(resolve.get("resolved_identifier"))),
            "source_identity": {
                key: source.get(key)
                for key in ("identity_key", "origin", "mapping", "match_signal", "identity_status")
                if key in source
            },
        }

    def has_pending_identity_reviews(self) -> bool:
        """Return whether any reference still requires an identity decision."""
        return any(
            self.identity_review(ref_id) is not None
            for ref_id in self._entries
        )

    def rejected_source_guidance(
        self, ref_id: str, *, labels: Mapping[str, str] | None = None
    ) -> str | None:
        """Explain a reopened Fetch answer without exposing its raw traceback."""
        fetch = _mapping(self.entry(ref_id).get("fetch"))
        for task in fetch.get("pending_tasks") or []:
            if not isinstance(task, dict):
                continue
            error = _mapping(task.get("last_error"))
            if error.get("stage") not in {"fetch_answer_ingest", "browser_challenge_ingest"}:
                continue
            return _rejected_answer_guidance(error.get("message"), labels=labels or {})
        return None

    def browser_compatibility_notice(
        self, ref_id: str, *, labels: Mapping[str, str] | None = None
    ) -> str | None:
        """Explain a recorded Cloudflare challenge without probing the website."""
        fetch = _mapping(self.entry(ref_id).get("fetch"))
        if fetch.get("tier") == "fulltext":
            return None
        for fetched in fetch.get("attempts") or []:
            trace = _mapping(_mapping(fetched).get("trace"))
            for attempt in trace.get("attempts") or []:
                attempt = _mapping(attempt)
                headers = _mapping(attempt.get("headers"))
                challenged = any(
                    str(name).casefold() == "cf-mitigated"
                    and str(value).strip().casefold() == "challenge"
                    for name, value in headers.items()
                )
                markers = attempt.get("challenge_markers")
                recorded_cloudflare = (
                    attempt.get("outcome") == "challenge_blocked"
                    and isinstance(markers, list)
                    and any(str(marker).casefold() == "cloudflare" for marker in markers)
                )
                if challenged or recorded_cloudflare:
                    return (labels or {}).get("guided_fetch_cloudflare_notice") or (
                        "Automatic retrieval encountered a Cloudflare challenge for this "
                        "source. Open the source in your browser, then use the browser "
                        "extension to capture an acquired file or provide a local copy."
                    )
        return None

    def action_guidance(
        self, ref_id: str, *, labels: Mapping[str, str] | None = None
    ) -> str:
        """Explain the permitted operator action without changing task state."""
        labels = labels or {}
        row = self.row(ref_id)
        if row.retracted:
            return _retracted_guidance(labels)
        review_notice = _review_labels_notice(row.review_label, labels=labels)
        if row.suspected_fabricated or (
            row.bibliographic_concern is not None
            and row.bibliographic_concern.get("level") in {
                "reference_refuted", "high_fabrication_suspicion",
            }
        ):
            concern_level = (row.bibliographic_concern or {}).get("level")
            reason = (
                _concern_reason(row.bibliographic_concern, labels)
                if concern_level == "reference_refuted"
                else row.fabrication_reason
                or _concern_reason(row.bibliographic_concern, labels)
            )
            finding_notice = labels.get(
                "guided_fetch_action_guidance_refuted"
                if concern_level == "reference_refuted"
                else "guided_fetch_action_guidance_high_suspicion",
                "Resolve recorded a bibliographic finding; review the structured evidence in the Resolved tab."
                if concern_level == "reference_refuted"
                else "Resolve recorded high fabrication suspicion; this is not a positive refutation of an identified different work.",
            )
            basis_notice = (
                labels.get(
                    "guided_fetch_action_guidance_recorded_basis",
                    "Recorded basis: {reason}.",
                ).format(reason=reason)
                if reason else ""
            )
            manual_notice = (
                labels.get(
                    "guided_fetch_action_guidance_manual_flagged_source",
                    "Use Upload source or Open in Chrome for a manual source check. The file must pass the normal identity checks, and providing it does not clear this finding.",
                )
                if self.flagged_no_text_request_available(ref_id)
                else labels.get(
                    "guided_fetch_action_guidance_flagged_exact_source",
                    "Supply only the exact cited work you can verify; providing a file does not clear this finding.",
                )
            )
            return " ".join(
                part for part in (
                    finding_notice, basis_notice, manual_notice, review_notice,
                ) if part
            )
        if (
            row.bibliographic_concern is not None
            and row.bibliographic_concern.get("level")
            == "elevated_bibliographic_suspicion"
        ):
            return " ".join(
                part for part in (_elevated_suspicion_guidance(labels), review_notice) if part
            )
        if row.bibliographic_review_labels:
            return labels.get("guided_fetch_action_guidance_review_labels", "").format(
                labels=row.review_label
            ) or (
                f"Review labels: {row.review_label}. They are informational only and not proof "
                "of fabrication. Inspect the recorded evidence, then supply only a captured "
                "file for the exact cited work; otherwise leave it pending and use Continue / "
                "skip remaining."
            )
        if row.status == "fulltext":
            return labels.get("guided_fetch_action_guidance_fulltext") or (
                "Full text is already available. No action is required unless the acquired "
                "document is visibly the wrong work."
            )
        if self.can_request_fulltext(ref_id):
            return labels.get("guided_fetch_action_guidance_request_fulltext") or (
                "Use Open in browser to look for the full text of this reference."
            )
        if self.can_submit_source(ref_id):
            if row.status == "abstract":
                return labels.get("guided_fetch_action_guidance_abstract") or (
                    "Callimachus currently has an abstract. Supply only a captured file for "
                    "the exact cited work. If you cannot verify it, leave it pending and use "
                    "Continue / skip remaining; it will remain unavailable for verification."
                )
            return labels.get("guided_fetch_action_guidance_no_text") or (
                "Callimachus currently has no usable text. Supply only a captured file for "
                "the exact cited work. If you cannot verify it, leave it pending and use "
                "Continue / skip remaining; it will remain unavailable for verification."
            )
        return _no_action_guidance(labels)

    def preview_path(self, ref_id: str) -> str | None:
        """Return only the pre-validated inventory preview path, if readable."""
        path = _mapping(_mapping(self.entry(ref_id).get("fetch"))).get("preview_path")
        if not isinstance(path, str) or not path:
            return None
        candidate = Path(path)
        return str(candidate) if candidate.is_file() else None

    def preferred_link(self, ref_id: str) -> str | None:
        entry = self.entry(ref_id)
        parsed = _mapping(entry.get("parsed"))
        resolved = _mapping(entry.get("resolve"))
        for value in (
            _first_url(resolved.get("fulltext_links")),
            _first_url(resolved.get("url")),
            _first_url(parsed.get("url")),
        ):
            if value:
                return value
        return None

    def browser_url(self, ref_id: str) -> str:
        """Return a navigable URL even when resolution recorded no link."""
        entry = self.entry(ref_id)
        return self.preferred_link(ref_id) or _resolved_doi_url(entry) or self._search_url(entry)

    def _search_url(self, entry: dict[str, Any]) -> str:
        query = _doi_search_query(entry) or _render_query(self._search_query_template, entry)
        url = _render_template(self._search_url_template, {"query": quote_plus(query)})
        if not _is_safe_http_url(url):
            raise ValueError("guided Fetch search URL must be a credential-free HTTP(S) URL with a hostname")
        return url


def _mapping_or_none(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _detail_panel(
    headline: str,
    message: str,
    rows: list[tuple[str, str]],
    raw: Any,
    *, evidence_rows: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "headline": headline,
        "message": message,
        "rows": rows,
        "raw": raw,
        "evidence_rows": evidence_rows or [],
    }


def _citation_as_received(parsed: dict[str, Any]) -> Any:
    """Display text only: drop a trailing doi.org URL that repeats the shown DOI.

    The recorded raw entry and the raw JSON payload are left untouched; the URL
    is removed only when the parsed DOI field already carries the same DOI.
    """
    raw = parsed.get("raw_entry")
    doi = _string_or_none(parsed.get("doi"))
    if not isinstance(raw, str) or doi is None:
        return raw
    doi = _normalise_doi(doi).casefold()
    match = re.search(r"\s*(?:https?://(?:dx\.)?doi\.org/)(\S+?)[.\s]*$", raw, re.IGNORECASE)
    if match is None or unquote(match.group(1)).casefold().rstrip(".") != doi.rstrip("."):
        return raw
    trimmed = raw[: match.start()].rstrip()
    return trimmed or raw


def _identifier_text(identifier: dict[str, Any]) -> str | None:
    value = _string_or_none(identifier.get("value"))
    kind = _string_or_none(identifier.get("type"))
    if value is None:
        return None
    return f"{kind.upper()}: {value}" if kind else value


def _source_label(value: Any) -> str | None:
    source = _mapping(value)
    for key in ("source_ref", "url", "source_text_id", "path"):
        text = _string_or_none(source.get(key))
        if text:
            return text
    return None


def present_facts(value: Any, *, _indent: int = 0) -> str:
    """Deterministic, compact audit-fact presentation without JSON syntax."""
    prefix = "  " * _indent
    if isinstance(value, dict):
        if not value:
            return f"{prefix}No recorded facts."
        lines: list[str] = []
        for key in sorted(value, key=str):
            label = str(key).replace("_", " ").strip().capitalize()
            item = value[key]
            if isinstance(item, (dict, list)):
                lines.append(f"{prefix}{label}:")
                lines.append(present_facts(item, _indent=_indent + 1))
            else:
                lines.append(f"{prefix}{label}: {_fact_value(item, labels={})}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return f"{prefix}None recorded."
        lines = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"{prefix}•")
                lines.append(present_facts(item, _indent=_indent + 1))
            else:
                lines.append(f"{prefix}• {_fact_value(item, labels={})}")
        return "\n".join(lines)
    return f"{prefix}{_fact_value(value, labels={})}"


def _validate_template(
    template: Any,
    *,
    allowed_fields: set[str] | frozenset[str],
    required_fields: set[str] | None,
    label: str,
) -> str:
    if not isinstance(template, str) or not template:
        raise ValueError(f"guided Fetch {label} template must not be empty")
    try:
        fields = list(Formatter().parse(template))
    except ValueError as exc:
        raise ValueError(f"guided Fetch {label} template is invalid") from exc
    names = set()
    for _literal, name, spec, conversion in fields:
        if name is None:
            continue
        if name not in allowed_fields or spec or conversion:
            raise ValueError(f"guided Fetch {label} template has an unsupported placeholder")
        names.add(name)
    if required_fields is not None and not required_fields.issubset(names):
        raise ValueError(f"guided Fetch {label} template requires {{query}}")
    if required_fields is None and not names:
        raise ValueError(f"guided Fetch {label} template requires a parsed field placeholder")
    return template


def _render_template(template: str, values: dict[str, str]) -> str:
    try:
        value = template.format(**values)
    except (KeyError, ValueError) as exc:  # validation above makes this defensive.
        raise ValueError("guided Fetch template cannot be rendered") from exc
    value = " ".join(value.split())
    if not value:
        raise ValueError("guided Fetch template rendered an empty value")
    return value


def _doi_search_query(entry: dict[str, Any]) -> str | None:
    resolved = _mapping(entry.get("resolve"))
    parsed = _mapping(entry.get("parsed"))
    identifier = _mapping(resolved.get("resolved_identifier"))
    for value in (
        resolved.get("doi"),
        identifier.get("value") if str(identifier.get("type") or "").lower() == "doi" else None,
        parsed.get("doi"),
    ):
        doi = _string_or_none(value)
        if doi:
            return _normalise_doi(doi)
    return None


def _resolved_doi_url(entry: dict[str, Any]) -> str | None:
    resolved = _mapping(entry.get("resolve"))
    identifier = _mapping(resolved.get("resolved_identifier"))
    values = [resolved.get("doi")]
    if str(identifier.get("type") or "").casefold() == "doi":
        values.append(identifier.get("value"))
    for value in values:
        doi = _string_or_none(value)
        if doi:
            doi = _normalise_doi(doi)
            if re.fullmatch(r"10\.\d{4,9}/\S+", doi):
                return "https://doi.org/" + quote(doi, safe="/")
    return None


def _render_query(template: str, entry: dict[str, Any]) -> str:
    parsed = _mapping(entry.get("parsed"))
    values = {field: _normalised(parsed.get(field)) for field in _SEARCH_FIELDS}
    return _render_template(template, values)


def _normalised(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _normalise_doi(value: str) -> str:
    doi = value.strip()
    if doi.casefold().startswith("doi:"):
        doi = doi[4:].strip()
    parsed = urlparse(doi)
    if parsed.scheme.lower() in {"http", "https"} and parsed.hostname and parsed.hostname.casefold() == "doi.org":
        doi = unquote(parsed.path.lstrip("/"))
    return doi


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _concrete_url(value: Any) -> str | None:
    url = _string_or_none(value)
    return url if url and _is_safe_http_url(url) else None


def _first_url(value: Any) -> str | None:
    if isinstance(value, str):
        return _browser_candidate_url(value)
    if isinstance(value, dict):
        return _browser_candidate_url(value.get("url"), value)
    if isinstance(value, list):
        for item in value:
            url = _first_url(item)
            if url:
                return url
    return None


def _browser_candidate_url(value: Any, metadata: dict[str, Any] | None = None) -> str | None:
    url = _concrete_url(value)
    if not url:
        return None
    parsed = urlparse(url)
    hostname = parsed.hostname or ""
    if any(label.casefold() == "api" for label in hostname.split(".")):
        return None
    metadata = metadata or {}
    for key in ("content_type", "content-type"):
        if _requests_machine_format(metadata.get(key)):
            return None
    for key, requested in parse_qsl(parsed.query, keep_blank_values=True):
        if key.casefold() in {"httpaccept", "format"} and _requests_machine_format(requested):
            return None
    return url


def _requests_machine_format(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    return re.search(r"(?:^|[+/.-])(?:xml|json)(?:$|[;\s,])", value.casefold()) is not None


def _is_safe_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return (
        parsed.scheme.lower() in {"http", "https"}
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
    )
