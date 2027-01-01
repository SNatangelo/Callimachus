# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Allowlisted recorded facts and referential validation for derived summaries.

This boundary validates structure and references, and refuses prose that
contradicts the report's judgement or counts (``consistency``); it cannot prove
the rest of the prose true. The model's interpretation never becomes a
verification decision.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from core.report.human.privacy import reject_local_paths, sanitize_local_paths

PACKET_SCHEMA = "callimachus.ai-summary-input.v2"
REPORT_TEXT_FORMAT = "callimachus-human-report-projection-json.v1"
MAX_PACKET_BYTES = 2_000_000
MAX_RESPONSE_BYTES = 128_000
MAX_OBSERVATIONS = 3
MAX_OBSERVATION_WORDS = 250
_WORD_PATTERN = re.compile(r"[^\W_]+(?:[’'-][^\W_]+)*", re.UNICODE)


class SummaryPacketError(ValueError):
    """The complete input or referenced output cannot be safely represented."""


class SummaryLengthError(SummaryPacketError):
    """The answer is over the word limit: worth asking once more."""


class SummaryReferenceError(SummaryPacketError):
    """The answer miscopied an evidence reference: worth asking once more."""


def _object(value: Any) -> dict:
    if value is None:
        return {}
    if type(value) is not dict:
        raise SummaryPacketError("AI summary expected a recorded object")
    return value


def _select(value: Any, keys: tuple[str, ...]) -> dict:
    value = _object(value)
    return {key: value[key] for key in keys if key in value}


def _identifier(value: Any) -> str:
    if type(value) is not str or not value.strip():
        raise SummaryPacketError("AI summary has an invalid entity identifier")
    return value


def _rows(value: Any) -> list:
    if type(value) is not list:
        raise SummaryPacketError("AI summary expected recorded rows")
    return value


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError) as exc:
        raise SummaryPacketError("AI summary input contains invalid JSON values") from exc


def _integrity(value: Any) -> dict:
    result = _select(value, ("status", "complete", "source_identity", "source_identity_state", "resolution_basis"))
    fields = _object(_object(value).get("fields"))
    result["fields"] = {
        name: {**_select(field, ("cited", "observed", "status", "reason")),
               "provenance": _select(_object(field).get("provenance"), ("provider", "record_scheme", "record_value", "metadata_field"))}
        for name, field in fields.items()
    }
    return result


_QUOTE_FIELDS = ("quote", "text", "snippet", "excerpt", "content")


def _jury2_by_quote(row: dict, quotes: set[str]) -> dict[str, dict]:
    """Map decision quotes to the recorded Jury2 verdict on that exact passage.

    Jury2 passage ids are positional (``p1``..``pN``) over the reviewed
    candidate's own evidence list, so a review applies only when that list is
    exactly the decision's quote set. The winner's review comes first, then
    the latest rejected attempts; otherwise nothing is attached.
    """
    candidates = {item.get("candidate_id"): item for item in row.get("candidates") or [] if type(item) is dict}
    provenance = row.get("verdict_provenance") if type(row.get("verdict_provenance")) is dict else {}
    finalizer = provenance.get("finalizer") if type(provenance.get("finalizer")) is dict else {}
    winner = finalizer.get("winner_call_id") if type(finalizer.get("winner_call_id")) is str else None
    rejected = [(item.get("candidate_id"), (item.get("jury2_review") or {}).get("passages"))
                for item in reversed(row.get("rejected_jury2_attempts") or [])
                if type(item) is dict and type(item.get("jury2_review")) is dict]
    reviews = [entry for entry in rejected if winner is not None and entry[0] == winner][:1]
    winner_reviews = [item for item in provenance.get("jury2_reviews") or [] if type(item) is dict]
    if not reviews and winner is not None and winner_reviews:
        reviews.append((winner, winner_reviews[-1].get("passages")))
    for candidate_id, passages in reviews + rejected:
        evidence = (candidates.get(candidate_id) or {}).get("evidence")
        if (type(passages) is not list or type(evidence) is not list or len(evidence) != len(passages)
                or any(type(text) is not str for text in evidence) or set(evidence) != quotes
                or len(set(evidence)) != len(evidence)):
            continue
        if any(type(item) is not dict or item.get("id") != f"p{index}" or type(item.get("fits_claim")) is not bool
               for index, item in enumerate(passages, 1)):
            continue
        result = {}
        for text, item in zip(evidence, passages):
            result[text] = {"pertinent": item["fits_claim"]}
            if type(item.get("reason")) is str and item["reason"].strip():
                result[text]["jury2_reason"] = item["reason"]
        return result
    return {}


_PAIR_LOGS = (
    "logical_requests", "dispatch_attempts", "dispatch_events", "candidate_events", "candidates",
)
_SOURCE_LOGS = ("fetch_attempts", "manifest_entries")
_RESOLVE_LOGS = (
    "attempts", "resolver_attempts", "trace", "fulltext_links", "auxiliary_fulltext_links",
)


def drop_work_logs(report_value: dict[str, Any]) -> None:
    """Remove the call and lookup logs, in place: they say how the run worked, not what it found."""
    for pair in report_value["pairs"]:
        for key in _PAIR_LOGS:
            pair.pop(key, None)
    for source in report_value["sources"]:
        for key in _SOURCE_LOGS:
            source.pop(key, None)
        for key in _RESOLVE_LOGS:
            (source.get("resolve") or {}).pop(key, None)


def build_summary_packet(
    projection: dict,
    language: str,
    *,
    manuscript_text: str,
    report_text: str,
) -> dict:
    """Copy the complete permitted input, rejecting overflow instead of truncating."""
    if type(language) is not str or language not in {"it", "en"}:
        raise SummaryPacketError("AI summary language is not supported")
    if type(manuscript_text) is not str or not manuscript_text.strip():
        raise SummaryPacketError("complete persisted manuscript text is missing")
    if type(report_text) is not str or not report_text.strip():
        raise SummaryPacketError("complete verified report text is missing")
    # The report projection already omits local paths; a path the author wrote in
    # the manuscript is omitted the same way instead of refusing the summary.
    # Once more while it still changes: omitting one path can bare another.
    for _ in range(5):
        cleaned = sanitize_local_paths(manuscript_text)
        if cleaned == manuscript_text:
            break
        manuscript_text = cleaned
    try:
        manuscript_bytes = manuscript_text.encode("utf-8")
        report_bytes = report_text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise SummaryPacketError("complete AI summary input is not valid UTF-8 text") from exc
    if len(manuscript_bytes) + len(report_bytes) > MAX_PACKET_BYTES:
        raise SummaryPacketError(
            "AI summary input exceeds the complete-input limit; no facts were truncated"
        )
    try:
        report_projection = json.loads(report_text)
        if type(report_projection) is not dict or _json(report_projection) != report_text:
            raise SummaryPacketError("verified report projection must be canonical JSON")
    except SummaryPacketError:
        raise
    except (ValueError, RecursionError) as exc:
        raise SummaryPacketError("verified report projection must be canonical JSON") from exc
    projection = _object(projection)
    claims, sources, pairs = [], [], []
    claim_ids, ref_ids, pair_keys = set(), set(), set()
    for row in _rows(projection.get("claims", [])):
        row = _object(row)
        claim = _object(row.get("claim"))
        identifier = _identifier(claim.get("id"))
        if identifier in claim_ids:
            raise SummaryPacketError("AI summary input contains duplicate claims")
        claim_ids.add(identifier)
        claims.append({
            "claim_id": identifier, "display_id": row.get("display_id"),
            "text": row.get("focus_text") or claim.get("sentence"),
            "context": claim.get("context_window"),
            "ref_ids": row.get("ref_ids", []),
            "citations": [_select(item, ("ref_id", "marker_raw", "candidate_ref_ids"))
                          for item in _rows(row.get("citations", []))],
        })
    for row in _rows(projection.get("sources", [])):
        row = _object(row)
        reference = _object(row.get("reference"))
        identifier = _identifier(reference.get("id"))
        if identifier in ref_ids:
            raise SummaryPacketError("AI summary input contains duplicate sources")
        ref_ids.add(identifier)
        resolved = _object(row.get("resolve"))
        adjudication = _object(_object(resolved.get("evidence_profile")).get("bibliographic_adjudication"))
        venue = _object(resolved.get("venue_notice"))
        edition = _object(resolved.get("published_edition_observation"))
        sources.append({
            "ref_id": identifier, "display_id": row.get("display_id"),
            "reference": _select(reference, ("title", "authors", "year", "doi", "pmid", "arxiv_id", "isbn", "venue", "raw_entry")),
            "identity": _select(resolved, ("status", "reference_status_tag", "retracted")),
            "adjudication": _select(adjudication, ("outcome", "identity_status", "check_status", "correction_status")),
            "bibliographic_integrity": _integrity(resolved.get("bibliographic_integrity")),
            "venue_notice": {
                "status": venue.get("status"),
                "consulted": _select(venue.get("consulted_catalog"), ("venue", "year", "track", "url")),
                "documented": _select(venue.get("documented_publication"), ("venue", "year", "track", "url")),
            } if venue else None,
            "published_edition_observation": {
                "status": edition.get("status"),
                "cited": _select(edition.get("cited"), ("title", "authors", "year", "venue")),
                "publication": _select(edition.get("publication"), ("title", "authors", "year", "venue", "url", "doi")),
                # The report's own contrast: true only when the documented
                # edition's venue or year differs from the cited one.
                "edition_data_differ": row.get("published_edition_data_contrast") is True,
            } if edition else None,
            "bibliographic_concern": _select(row.get("bibliographic_concern"), ("level", "reason", "reason_codes")),
            "bibliographic_review_labels": [_select(item, ("code", "reason", "detail", "status"))
                                             for item in _rows(row.get("bibliographic_review_labels", []))],
        })
    for row in _rows(projection.get("pairs", [])):
        row = _object(row)
        claim_id, ref_id, scope = row.get("claim_id"), row.get("ref_id"), row.get("scope")
        if claim_id not in claim_ids or ref_id not in ref_ids or (scope is not None and (type(scope) is not str or not scope)):
            raise SummaryPacketError("AI summary pair has an unknown entity or scope")
        key = (claim_id, ref_id, scope)
        if key in pair_keys:
            raise SummaryPacketError("AI summary input contains duplicate pair scopes")
        pair_keys.add(key)
        verification = _select(row.get("verification"), ("semantic_outcome", "assurance", "resolution", "result_class", "crediting", "operational_complete"))
        decision = _object(row.get("decision"))
        # Any recorded outcome, including a contested (unconfirmed) proposal, carries
        # the decision and passages the report shows; verification.assurance tells
        # the model whether it is confirmed. Missing verdicts carry only their status.
        final = None
        if verification.get("semantic_outcome") and decision:
            if decision.get("outcome") != verification["semantic_outcome"]:
                raise SummaryPacketError("AI summary final decision contradicts its recorded outcome")
            final = _select(decision, ("outcome", "explanation", "supported_content", "unsupported_content", "incompatible_proposition", "narrative_reason", "non_decidable_reason", "verification_basis"))
            if decision["outcome"] == "partial" and decision.get("overclaim") is True:
                final["overclaim"] = True
            final["evidence"] = []
            for index, item in enumerate(_rows(decision.get("evidence", [])), 1):
                fields = {"text": item} if type(item) is str else _select(item, (*_QUOTE_FIELDS, "section", "locator", "source_text_id", "start", "end"))
                if not any(type(fields.get(name)) is str and fields[name].strip() for name in _QUOTE_FIELDS):
                    continue
                final["evidence"].append({"span_id": f"e{index}", **fields})
            quotes = [next((item[name] for name in _QUOTE_FIELDS if type(item.get(name)) is str), None)
                      for item in final["evidence"]]
            # Jury2 did not settle these passages; an earlier refusal that quoted the
            # same ones is not a check of this proposal.
            unsettled = verification.get("assurance") in ("pertinence_unchecked", "pertinence_uncertain")
            verdicts = {} if unsettled or None in quotes else _jury2_by_quote(row, set(quotes))
            for item, quote in zip(final["evidence"], quotes):
                item.update(verdicts.get(quote, {}))
        pairs.append({
            "claim_id": claim_id, "ref_id": ref_id, "scope": scope,
            "verification": verification, "decision": final,
            "verification_basis": row.get("verification_basis"),
            "operational_status": row.get("operational_status"),
            "terminal": _select(row.get("pair_state"), ("status", "resolution", "terminal_cause")),
        })
    report_word_count = len(_WORD_PATTERN.findall(report_text))
    if (
        report_word_count > 4_000
        or len(claims) > 80
        or len(sources) > 60
        or len(pairs) > 100
    ):
        suggested_words = [180, 250]
    elif (
        report_word_count > 1_200
        or len(claims) > 20
        or len(sources) > 20
        or len(pairs) > 30
    ):
        suggested_words = [120, 180]
    else:
        suggested_words = [80, 120]
    packet = {
        "schema": PACKET_SCHEMA, "language": language,
        "suggested_words": suggested_words,
        "manuscript_text": manuscript_text,
        "manuscript_text_sha256": hashlib.sha256(manuscript_bytes).hexdigest(),
        "report_format": REPORT_TEXT_FORMAT,
        "report_text": report_text,
        "report_text_sha256": hashlib.sha256(report_bytes).hexdigest(),
        "manuscript": _select(projection.get("manuscript"), ("title", "display_title", "abstract")),
        "overview": _select(projection.get("overview"), (
            "claims_total", "references_total", "pairs_total", "pairs_completed",
            "pairs_by_semantic_outcome", "pairs_by_result_class", "assessment",
            "sources_identity_confirmed", "sources_identity_not_automatically_confirmed",
            "sources_suspected_fabricated", "sources_retracted", "orphan_citations",
        )),
        "claims": claims, "sources": sources, "pairs": pairs,
    }
    try:
        # Read the report's values, not its JSON text: there "Group A:" before a
        # line break or a quote is written ``A:\n`` and looks like a drive path.
        reject_local_paths({**packet, "report_text": report_projection})
    except ValueError as exc:
        raise SummaryPacketError("AI summary input contains a local path") from exc
    encoded = _json(packet)
    if len(encoded.encode("utf-8")) > MAX_PACKET_BYTES:
        raise SummaryPacketError("AI summary input exceeds the complete-input limit; no facts were truncated")
    return json.loads(encoded)


def validate_summary_output(raw: str, packet: dict) -> dict:
    """Reject non-JSON prose, unreferenced observations and unknown references."""
    if type(raw) is not str or len(raw.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise SummaryPacketError("AI summary response is unavailable or too large")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise SummaryPacketError("AI summary JSON contains duplicate fields")
            result[key] = value
        return result
    def constant(_value):
        raise SummaryPacketError("AI summary JSON contains a non-finite value")
    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=constant)
    except (ValueError, RecursionError) as exc:
        raise SummaryPacketError("AI summary response must be strict JSON") from exc
    if type(value) is not dict or set(value) != {"language", "observations"} or value["language"] != packet["language"]:
        raise SummaryPacketError("AI summary response language or shape is invalid")
    observations = value["observations"]
    if type(observations) is not list or not 1 <= len(observations) <= MAX_OBSERVATIONS:
        raise SummaryPacketError("AI summary must contain one to three referenced observations")
    claim_ids = {row["claim_id"] for row in packet["claims"]}
    ref_ids = {row["ref_id"] for row in packet["sources"]}
    allowed = {_json({"kind": "claim", "claim_id": identifier}) for identifier in claim_ids}
    allowed.update(_json({"kind": "source", "ref_id": identifier}) for identifier in ref_ids)
    for pair in packet["pairs"]:
        reference = {"claim_id": pair["claim_id"], "ref_id": pair["ref_id"], "scope": pair["scope"]}
        allowed.add(_json({"kind": "pair", **reference}))
        for item in (pair.get("decision") or {}).get("evidence", []):
            allowed.add(_json({"kind": "evidence", **reference, "span_id": item["span_id"]}))
    total_words = 0
    for observation in observations:
        if (type(observation) is not dict or set(observation) != {"text", "evidence"}
                or type(observation["text"]) is not str or not observation["text"].strip()
                or type(observation["evidence"]) is not list or not observation["evidence"]):
            raise SummaryPacketError("Every AI summary observation requires text and evidence")
        total_words += len(_WORD_PATTERN.findall(observation["text"]))
        if total_words > MAX_OBSERVATION_WORDS:
            raise SummaryLengthError("AI summary observations exceed the 250-word total limit")
        seen = set()
        for reference in observation["evidence"]:
            encoded = _json(reference)
            if encoded not in allowed or encoded in seen:
                raise SummaryReferenceError("AI summary has an unknown, duplicate or mismatched evidence reference")
            seen.add(encoded)
    reject_local_paths(value)
    from core.report.ai_summary.consistency import check_summary_consistency

    check_summary_consistency(value, packet)
    return value
