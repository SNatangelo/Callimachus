#!/usr/bin/env python3
# core/report/markdown/document.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report document assembly: the single `render()` function."""

from __future__ import annotations

from collections import Counter, defaultdict

from core.app.source_corrections.contracts import (
    report_citations,
    report_unresolved_corrections,
)
from core.parse import reference_list_notices
from core.parse.citation_schemes._one_style import warning_text as raised_not_read_text
from core.parse.power_or_citation import warning_text as possible_citations_text
from core.report.abstract_invalidation import without_invalidated_abstracts
from core.report.claim_badge_inputs import build_claim_badge_inputs, set_supported_claims
from core.report.integrity_projection import (
    _execution_assurance_projection,
    _local_report_integrity,
    _validate_report_integrity,
)
from core.report.io import load_run_projection, style_axis_line
from core.report.private_data import remove_private_data
from core.report.markdown.cells import (
    DEBUG_REPORT_BANNER,
    UNPROTECTED_AGENT_REPORT_BANNER,
    _CORRECTION_STATUS_TEXT,
    _bibliographic_integrity_markdown,
    _bibliographic_markdown_cell,
    _code_text,
    _prose_markdown,
    _report_signature_line,
    _safe_report_text,
)
from core.report.markdown.completeness import completeness_line, positive_classes
from core.report.markdown.existence_labels import retraction_check_note, shown_verdict
from core.report.supplier import supplier_name
from core.report.markdown.run_trace import (
    _http_trace_summary, only_model_lines,
    _verify_runtime_display_labels,
)
from core.report.markdown.reference_counts import (
    reference_existence_counts,
    reference_number_lines,
    references_line,
)
from core.report.markdown.tier_progression import (
    fulltext_lines,
    judged_text_tiers,
    paywall_stands,
    source_version_lines,
    tier_progression_line,
)
from core.report.markdown.claim_detail import render_claim_detail
from core.report.markdown.next_steps import missing_latex_lines, next_step_lines, source_step_lines
from core.report.markdown.secondhand import render_secondhand
from core.report.markdown.triage import render_triage as _render_triage
from core.report.projections.external_identity import (
    _existence_check_reason,
    _external_identity_label,
)
from core.report.retraction_registry import registry_reinstated_suffix, registry_unavailable_lines
from core.report.rollup import (
    abstract_availability,
    cited_work_retracted,
    effective_multisource_claim_ids,
    foreign_record_retracted,
    is_orphan_citation,
    latest_terminal_causes,
    latest_terminal_states,
    terminal_attempt_causes_by_pair,
    terminal_health_dimensions,
    terminal_pair_counts_from_states,
)
from core.report.library_reuse import resolution_reuse_label, text_reuse_label, text_unchanged_reason
from core.report.source_availability import (
    dropped_text_note,
    is_verifiable_source_entry,
    library_skip_note,
    usable_source_refs,
    usable_verification_source_refs,
)
from core.report.verification_projection import (
    overruled_refusal_pairs,
    select_verification_pair_rows,
    states_as_reported,
)
from core.resolve.agent_page_note import AGENT_PAGE_TITLE_ONLY
from core.resolve import sources as _sources
from core.resolve.resolver_coverage import (
    bibliographic_review_labels as _bibliographic_review_labels,
)


def render(
    run_dir,
    protocol_threshold=0.30,
    min_attempts=5,
    *,
    integrity=None, seal_alg=None,
):
    integrity = _validate_report_integrity(
        integrity if integrity is not None else _local_report_integrity(run_dir)
    )
    execution_assurance = _execution_assurance_projection(run_dir)
    if execution_assurance["protection"] != "agent_attested":
        integrity["audit_ready"] = False
        for subject in ("run", "content_store"):
            if integrity[subject]["state"] == "clean":
                integrity[subject]["state"] = "unverifiable"
            integrity[subject]["audit_ready"] = False
    projection = load_run_projection(run_dir)
    projection = remove_private_data(projection, projection.get("contact_email"))  # before Markdown escapes
    parse = projection["parse_effective"]
    if parse is None:
        raise SystemExit(f"no parse payload found in {run_dir}")
    # The claim-badge inputs come from the projection alone, as in the HTML report.
    badge_inputs = build_claim_badge_inputs(projection)
    correction_unresolved = report_unresolved_corrections(parse)
    report_citation_rows = report_citations(parse, correction_unresolved)
    http_trace = _http_trace_summary(run_dir)
    verify_runtime = projection.get("verify_runtime") or {}
    style_data = projection["style"]
    manual_parse_adjudication = projection.get("manual_parse_adjudication") or []

    resolve_map = projection["resolve_map"]
    fetch_attempts_by_ref = projection.get("fetch_attempts_by_ref", {})
    style_map = badge_inputs.style_map
    manifest = projection["manifest"]
    _invalidated, resolve_map, manifest = without_invalidated_abstracts(
        parse["references"], resolve_map, manifest, fetch_attempts_by_ref,
    )
    usable_entries = []
    for entry in manifest.get("entries", []):
        if not isinstance(entry, dict):
            continue
        entry_refs, _ = usable_source_refs(run_dir, {"entries": [entry]})
        if entry.get("ref_id") in entry_refs:
            usable_entries.append(entry)
    usable_manifest = {**manifest, "entries": usable_entries}
    usable_text_refs, _unavailable_sources = usable_verification_source_refs(run_dir, manifest)
    selected_by_ref = {}
    for entry in usable_manifest["entries"]:
        if not is_verifiable_source_entry(entry):
            continue
        rid = entry.get("ref_id")
        if rid and rid not in selected_by_ref:
            selected_by_ref[rid] = _sources.best_for(usable_manifest, rid)
    selected_fulltext_refs = frozenset(
        rid for rid, entry in selected_by_ref.items()
        if entry and entry.get("tier") == "fulltext"
    )
    selected_suspect_refs = frozenset(
        rid for rid, entry in selected_by_ref.items()
        if entry and entry.get("tier") == "fulltext"
        and entry.get("extraction_flags")
    )
    # Unreadable-PDF OCR queue: a parked primary scan may be covered by an
    # alternative full text and therefore must not be labelled "not checked".
    unreadable_q = [e for e in projection["unreadable"].get("entries", [])
                    if e.get("ocr_status") != "done"]
    raw_unreadable_ref_ids = frozenset(e["ref_id"] for e in unreadable_q if e.get("ref_id"))
    unreadable_ref_ids = frozenset(
        rid for rid in raw_unreadable_ref_ids if rid not in selected_fulltext_refs
    )
    prov_by_ref = defaultdict(list)
    extraction_flags_by_ref = defaultdict(set)
    for e in usable_manifest["entries"]:
        prov_by_ref[e["ref_id"]].append(e)
    recorded_fulltexts = Counter(
        e.get("ref_id") for e in manifest.get("entries", [])
        if isinstance(e, dict) and e.get("tier") == "fulltext")
    external_labels_by_ref = {}
    for ref_id, entries in prov_by_ref.items():
        label = _external_identity_label(entries)
        if label:
            external_labels_by_ref[ref_id] = label
    for rid in selected_suspect_refs:
        extraction_flags_by_ref[rid].update(
            selected_by_ref[rid].get("extraction_flags") or []
        )
    extraction_suspect_refs = frozenset(
        ref_id for ref_id, flags in extraction_flags_by_ref.items() if flags
    )
    extraction_flag_counts = Counter(
        flag for flags in extraction_flags_by_ref.values() for flag in flags
    )

    claims = parse["claims"]
    refs = {r["id"]: r for r in parse["references"]}
    refnum = {r["ref_number"]: r for r in parse["references"]}
    external_text_refs = sorted({
        refs[rid]["ref_number"] for rid in refs
        if resolve_map.get(rid, {}).get("status") != "resolved"
        and any(e.get("identity_status") for e in prov_by_ref.get(rid, []))
    })
    external_text_ref_labels = {
        refs[ref_id]["ref_number"]: label
        for ref_id, label in external_labels_by_ref.items()
        if ref_id in refs
        and resolve_map.get(ref_id, {}).get("status") != "resolved"
    }
    cites_by_claim = badge_inputs.cites_by_claim
    all_pairs = {(c["id"], ci["ref_id"]) for c in claims
                 for ci in cites_by_claim.get(c["id"], []) if ci.get("ref_id")}
    pair_states = projection.get("verification_pair_states") or []
    verification_rows = select_verification_pair_rows(
        projection.get("verification_projection") or []
    )
    verification_by_pair = {
        (row["claim_id"], row["ref_id"]): row for row in verification_rows
    }
    llm_metrics = projection.get("llm_metrics") or {"by_provider_model_role": [], "totals": {}}
    operational_terminal_pairs = {
        (row["claim_id"], row["ref_id"])
        for row in verification_rows if row["operational_terminal"]
    } & all_pairs
    attempted_pairs = badge_inputs.attempted_pairs
    pair_terminal = terminal_pair_counts_from_states(
        all_pairs,
        states_as_reported(
            latest_terminal_states(pair_states), overruled_refusal_pairs(verification_rows)),
        latest_terminal_causes(pair_states),
        usable_text_refs=usable_text_refs,
        unreadable_ref_ids=unreadable_ref_ids,
    )
    terminal_causes_by_pair = badge_inputs.terminal_causes_by_pair
    accepted_pairs = pair_terminal["accepted"]
    semantic_by_pair = badge_inputs.semantic_by_pair
    positive_by_pair = {
        pair: row for pair, row in semantic_by_pair.items()
        if row["outcome"] == "supports" and row["crediting"]
    }
    isolated_uncertain = badge_inputs.isolated_uncertain
    accepted_pair_count = len(accepted_pairs & all_pairs)
    verification_complete = all_pairs <= operational_terminal_pairs
    pairs_incomplete = len(all_pairs - operational_terminal_pairs)
    result_class_by_pair = {
        pair: row["result_class"]
        for pair, row in verification_by_pair.items()
        if pair in all_pairs
    }
    result_class_counts = Counter(
        result_class_by_pair[pair] if pair in result_class_by_pair else "unresolved"
        for pair in all_pairs
    )
    crediting_positive_count = sum(
        1 for pair, row in verification_by_pair.items()
        if pair in all_pairs and row.get("crediting")
    )
    result_class_total = len(all_pairs)
    result_class_rates = {
        name: round(result_class_counts[name] / result_class_total, 3)
        if result_class_total else 0.0
        for name in ("positive", "incomplete", "negative", "unresolved")
    }

    # ---- Run health: diagnostics on the MODEL, not on the manuscript ----
    raw_verification = projection.get("verification_raw") or {}
    attempt_causes_by_pair = terminal_attempt_causes_by_pair(raw_verification)
    metric_totals = llm_metrics.get("totals") or {}
    dispatch_attempts = int(metric_totals.get("attempts", 0))
    admissible_candidates = len(raw_verification.get("candidates") or ())
    terminal_causes = Counter(
        terminal_causes_by_pair[pair]
        for pair in pair_terminal["uncertain"] | pair_terminal["exhausted"]
        if terminal_causes_by_pair.get(pair)
    )
    n_uncertain_pairs = len(pair_terminal["uncertain"])
    n_exhausted_pairs = len(pair_terminal["exhausted"])
    n_no_usable_text_pairs = len(pair_terminal["no_usable_text"])
    n_unaccounted_pairs = len(pair_terminal["unaccounted"])
    terminal_health = terminal_health_dimensions(
        pair_terminal,
        terminal_causes_by_pair,
        operational_terminal_pairs,
        attempt_causes_by_pair,
    )
    eligible_pair_count = len(terminal_health["eligible_pairs"])
    mechanical_pair_count = len(terminal_health["mechanical_pairs"])
    semantic_pair_count = len(terminal_health["semantic_pairs"])
    infrastructure_pair_count = len(terminal_health["infrastructure_pairs"])
    deterministic_guard_pair_count = len(terminal_health["deterministic_guard_pairs"])
    unclassified_pair_count = len(terminal_health["unclassified_pairs"])
    # Support is NOT ASSESSABLE when no usable source text exists or when a
    # deterministic guard refused the text before any jury: neither is uncertain.
    rejected_source_pairs = set(terminal_health["deterministic_guard_pairs"]) & all_pairs
    not_assessable_pairs = set(pair_terminal["no_usable_text"]) | rejected_source_pairs
    protocol_rate = (
        mechanical_pair_count / eligible_pair_count
        if eligible_pair_count else 0.0
    )
    semantic_rate = (
        semantic_pair_count / eligible_pair_count
        if eligible_pair_count else 0.0
    )
    weak_model_warning = (
        eligible_pair_count >= min_attempts
        and protocol_rate > protocol_threshold
    )
    health = {
        "logical_requests": int(metric_totals.get("logical_requests", 0)),
        "dispatch_attempts": dispatch_attempts,
        "admissible_candidates": admissible_candidates,
        "terminal_pairs": len(operational_terminal_pairs),
        "positive_pairs": result_class_counts["positive"],
        "semantic_positive_pairs": result_class_counts["positive"],
        "crediting_positive_pairs": crediting_positive_count,
        "semantic_incomplete_pairs": result_class_counts["incomplete"],
        "semantic_negative_pairs": result_class_counts["negative"],
        "semantic_unresolved_pairs": result_class_counts["unresolved"],
        "semantic_positive_rate": result_class_rates["positive"],
        "semantic_incomplete_rate": result_class_rates["incomplete"],
        "semantic_negative_rate": result_class_rates["negative"],
        "semantic_unresolved_rate": result_class_rates["unresolved"],
        "protocol_failure_rate": round(protocol_rate, 3),
        "mechanical_protocol_failure_rate": round(protocol_rate, 3),
        "mechanical_protocol_failure_pairs": mechanical_pair_count,
        "mechanical_protocol_eligible_pairs": eligible_pair_count,
        "mechanical_protocol_gate_passed": protocol_rate <= protocol_threshold,
        "semantic_uncertainty_rate": round(semantic_rate, 3),
        "semantic_uncertainty_pairs": semantic_pair_count,
        "infrastructure_failure_pairs": infrastructure_pair_count,
        "deterministic_guard_pairs": deterministic_guard_pair_count,
        "unclassified_terminal_pairs": unclassified_pair_count,
        "terminal_causes": dict(terminal_causes),
        "uncertain_pairs": n_uncertain_pairs,
        "uncertain_by_cause": pair_terminal["uncertain_by_cause"],
        "contested_negative_pairs": len(pair_terminal["contested_negative"]),
        "exhausted_pairs": n_exhausted_pairs,
        "no_usable_text_pairs": n_no_usable_text_pairs,
        "unaccounted_pairs": n_unaccounted_pairs,
        "weak_model_warning": weak_model_warning,
        "threshold": protocol_threshold,
    }

    ms = parse["manuscript"]
    lines = []
    if integrity["debug_mode"]:
        lines.extend(DEBUG_REPORT_BANNER.splitlines())
        lines.append("")
    if execution_assurance["protection"] == "agent_unprotected_acknowledged":
        lines.extend(UNPROTECTED_AGENT_REPORT_BANNER.splitlines())
        lines.append("")
    lines.append(f"# Citation Verification Report")
    lines.append(f"run · `{_code_text(ms['filename'])}` · sha `{ms['sha256'][:12]}` · "
                 f"parser `{ms['parser_version']}`\n")
    lines.append(
        "- Audit readiness: "
        f"**{'yes' if integrity['audit_ready'] else 'no'}** · "
        f"run integrity **{integrity['run']['state']}** · "
        "content-store integrity "
        f"**{integrity['content_store']['state']}**"
    )
    assurance_line = (
        "- Execution assurance: "
        f"**{execution_assurance['protection']}** · "
        f"initial origin **{execution_assurance['initial_origin']}**"
    )
    if execution_assurance["agent_identity"] is not None:
        assurance_line += (
            " · agent "
            f"**{_safe_report_text(execution_assurance['agent_identity'])}**"
        )
    lines.append(assurance_line)
    # Above the results: a list that was not read can make a clean result wrong.
    list_notices = (parse.get("_debug", {}).get("extract") or {}).get(
        reference_list_notices.KEY) or []
    if list_notices:
        lines.append("\n## ⚠️ Reference lists to check before reading the results\n")
        for notice in list_notices[:20]:
            text = reference_list_notices.sentence({
                key: _bibliographic_markdown_cell(value).replace("://", "&#58;//")
                if isinstance(value, str) and key != "kind" else value
                for key, value in notice.items()})
            lines.append(f"- {text[0].upper()}{text[1:]}.")
        if len(list_notices) > 20:
            lines.append(f"- And {len(list_notices) - 20} more: parse_debug.md lists them all.")
        if manual_parse_adjudication:
            lines.append("")
    if manual_parse_adjudication:
        lines.append("\n## Manual Parse adjudication\n")
        lines.append("These are Parse decisions, distinct from Resolve/Fetch and HTTP failures.")
        lines.append("| Subject | Status / action | Audit evidence |")
        lines.append("|---|---|---|")
        for row in manual_parse_adjudication:
            if row["subject_type"] == "footnote_note":
                subject = f"note {row['note_number']}"
            elif row["subject_type"] == "reference_identity":
                subject = f"reference [{row['ref_number']}]"
            elif row["subject_type"] == "citation_attribution":
                ref_id = row.get("ref_id")
                reference = refs.get(ref_id)
                ref_label = (f"reference [{reference['ref_number']}]" if reference
                             else f"reference {ref_id or 'unassigned'}")
                subject = f"citation · claim {row.get('claim_id') or 'unknown'} · {ref_label}"
            else:
                raise ValueError(f"unknown manual Parse adjudication subject: {row['subject_type']}")
            action = row.get("action") or ("manual review required" if row.get("manual_review_required") else "not applied")
            details = []
            if row.get("source_count") is not None:
                details.append(f"sources={row['source_count']}")
            if row["subject_type"] == "reference_identity":
                original_title = row.get("original_title") or "—"
                effective_title = row.get("effective_title") or "—"
                original_doi = row.get("original_doi") or "—"
                effective_doi = row.get("effective_doi") or "—"
                details.append("identity: " + _safe_report_text(original_title)
                               + " → " + _safe_report_text(effective_title))
                details.append("DOI: " + _safe_report_text(original_doi)
                               + " → " + _safe_report_text(effective_doi))
            if row.get("reason"):
                details.append("reason: " + _safe_report_text(row["reason"]))
            if row.get("actor_type"):
                provenance = row.get("producer_identity") or row["actor_type"]
                details.append(f"{_safe_report_text(supplier_name(provenance))} @ {row.get('applied_at')}")
            lines.append(f"| {_safe_report_text(subject)} | {_safe_report_text(row['status'])} / {_safe_report_text(action)} | {'; '.join(details) or '—'} |")
        lines.append("")
    if execution_assurance["protection"] == "agent_unprotected_acknowledged":
        lines.append(
            "- Human acknowledgement: "
            f"`{_code_text(execution_assurance['acknowledged_at'])}` · "
            "integrity failure: "
            f"{_safe_report_text(execution_assurance['failure_reason'])}"
        )
    if integrity["debug_labels"]:
        labels = ", ".join(
            _safe_report_text(label) for label in integrity["debug_labels"]
        )
        lines.append(f"- Debug labels: {labels}")
    for subject in ("run", "content_store"):
        for recovery in integrity[subject]["crash_recoveries"]:
            lines.append(
                f"- Crash recovery ({subject.replace('_', ' ')}): "
                f"`{_code_text(recovery.get('recovery_id'))}` restored "
                f"checkpoint `{_code_text(recovery.get('expected_checkpoint_id'))}` "
                f"after {int(recovery.get('difference_count') or 0)} observed "
                f"difference(s); {int(recovery.get('action_count') or 0)} restore "
                f"action(s) · audit readiness preserved"
            )
        for override in integrity[subject]["overrides"]:
            lines.append(
                f"- {subject.replace('_', ' ')} integrity override "
                f"`{_code_text(override.get('override_id'))}`: "
                f"{_safe_report_text(override.get('reason'))} · caller "
                f"`{_code_text(override.get('authenticated_caller'))}` · "
                f"{_safe_report_text(override.get('created_at'))}"
            )
    lines.append("")

    # ---- Run health (diagnostics on the model, NOT on the manuscript) ----
    lines.append("## 0. Run Health\n")
    lines.append("_Diagnostics on the **model/run**, not a judgment on the manuscript. "
                 "A guard-fail always concerns the model output. An operationally "
                 "accepted negative outcome (`contradicts`/`off_topic`) is a "
                 "**model finding requiring review**, not a proven manuscript problem._\n")
    lines.append(
        f"- Typed verification terminals: **{len(operational_terminal_pairs)}** · "
        f"nominal positive results: **{result_class_counts['positive']}** · "
        f"strict crediting positives: **{crediting_positive_count}**"
    )
    lines.append(
        "- Semantic pair classes (all cited claim/source pairs): "
        f"{positive_classes(crediting_positive_count, result_class_counts['positive'], result_class_total)} · "
        f"incomplete **{result_class_counts['incomplete']} ({result_class_rates['incomplete']:.0%})** · "
        f"negative **{result_class_counts['negative']} ({result_class_rates['negative']:.0%})** · "
        f"unresolved **{result_class_counts['unresolved']} ({result_class_rates['unresolved']:.0%})** "
        "(no semantic outcome or non_decidable)"
    )
    lines.append(
        f"- LLM logical requests: **{health['logical_requests']}** · "
        f"dispatch attempts: **{dispatch_attempts}** · "
        f"admissible candidates: **{admissible_candidates}**"
    )
    lines.append(completeness_line(
        all_pairs, verification_by_pair, operational_terminal_pairs,
        pair_terminal, rejected_source_pairs, terminal_causes_by_pair,
        run_phase=projection.get("run_phase"),
        references_only=bool(projection.get("references_only")),
    ))
    lines.append(f"- Pairs ended `exhausted`: **{n_exhausted_pairs}**")
    lines.append(
        f"- Pairs ended `uncertain`: **{n_uncertain_pairs}**"
        + (f" (of which **{len(rejected_source_pairs)}** rejected by a "
           "deterministic guard: NOT ASSESSABLE, not a semantic uncertainty)"
           if rejected_source_pairs else "")
    )
    if verification_rows:
        lines.append("- Verification projection: semantic outcome, assurance, resolution, and operational completion are reported separately.")
        for row in verification_rows:
            lines.append(f"  - `{row['claim_id']}·{row['ref_id']}`: outcome=`{row['semantic_outcome']}` · result_class=`{row['result_class']}` · assurance=`{row['assurance']}` · resolution=`{row['resolution']}` · lifecycle=`operationally_complete={str(row['operational_complete']).lower()}` · crediting=`{row['crediting']}`")
    if llm_metrics["by_provider_model_role"]:
        lines.append("- LLM diagnostics (provider/model/credential alias/role):")
        for row in llm_metrics["by_provider_model_role"]:
            lines.append(
                f"  - `{row['provider']}/{row['model']}/{row['credential_alias']}/{row['role']}`: "
                f"attempts={row['attempts']}, answers={row['answers_received']}, "
                f"transport-decodable={row['protocol_valid']}, "
                f"application-rejected={row.get('application_rejections', 0)} "
                f"(schema={row.get('application_schema_rejections', 0)})"
            )
    if pair_terminal["uncertain_by_cause"]:
        lines.append("- Uncertain by terminal cause: **" + ", ".join(
            f"{cause}={count}" for cause, count in pair_terminal["uncertain_by_cause"].items()
        ) + "**")
    lines.append(f"- Pairs with contested negative: **{len(pair_terminal['contested_negative'])}**")
    lines.append(f"- Pairs with no usable source text: **{n_no_usable_text_pairs}** · "
                 f"rejected by a deterministic guard: **{len(rejected_source_pairs)}** · "
                 f"support NOT ASSESSABLE: **{len(not_assessable_pairs)}**")
    if n_unaccounted_pairs:
        lines.append(f"- Pairs without a terminal lifecycle classification: **{n_unaccounted_pairs}**")
    if terminal_causes:
        lines.append("- Terminal causes: **" + ", ".join(
            f"{cause}={count}" for cause, count in sorted(terminal_causes.items())
        ) + "**")
    lines.append(
        "- Mechanical protocol terminals: "
        f"**{mechanical_pair_count}/{eligible_pair_count}**"
    )
    lines.append(
        "- Semantic uncertainty terminals: "
        f"**{semantic_pair_count}/{eligible_pair_count}**"
    )
    if deterministic_guard_pair_count:
        lines.append(
            "- Deterministic guard terminals: "
            f"**{deterministic_guard_pair_count}/{eligible_pair_count}**"
        )
    if infrastructure_pair_count:
        lines.append(
            "- Infrastructure terminal failures: "
            f"**{infrastructure_pair_count}/{eligible_pair_count}**"
        )
    if unclassified_pair_count:
        lines.append(
            "- Unclassified non-accepted terminals: "
            f"**{unclassified_pair_count}/{eligible_pair_count}**"
        )
    signature_line = _report_signature_line(seal_alg)
    if signature_line:
        lines.append(signature_line)
    if extraction_suspect_refs:
        flag_summary = ", ".join(
            f"{flag}={count}" for flag, count in sorted(extraction_flag_counts.items())
        )
        lines.append("- ⚠️ Sources with suspect extraction (selected verification variant only): "
                     f"**{len(extraction_suspect_refs)}** (flags: {flag_summary}) "
                     "— per-source details may list alternative variants")
    manuscript_extract = (parse.get("_debug", {}).get("extract") or {})
    manuscript_flags = manuscript_extract.get("pdf_structure_flags") or []
    if manuscript_flags:
        lines.append("- ⚠️ Manuscript extraction: suspect (" + ", ".join(manuscript_flags)
                     + ") — claim texts may contain layout artifacts")
    if manuscript_extract.get("possible_citations"):
        # Quoted from the manuscript: no link (a bare address is one too) and no emphasis.
        lines.append("- ⚠️ " + possible_citations_text(
            [_prose_markdown(place) for place in manuscript_extract["possible_citations"]],
            shown=20))
    if manuscript_extract.get("raised_not_read"):
        lines.append("- ⚠️ " + raised_not_read_text(
            [_prose_markdown(place) for place in manuscript_extract["raised_not_read"]],
            shown=20))
    if verify_runtime:
        revision = verify_runtime.get("code_revision") or "unknown"
        backend, model = _verify_runtime_display_labels(verify_runtime, llm_metrics)
        # The evidence regime is the run's accuracy setting (as in report.html);
        # the runtime switch is the separate CITATION_VERIFIER_REQUIRE_FULLTEXT flag.
        lines.append("- Verify runtime: backend **{backend}** · model **{model}** · reasoning "
                     "**{reasoning}** · evidence regime **{regime}** · full-text-only "
                     "runtime switch **{fulltext}** · revision `{revision}`".format(
                         backend=backend,
                         model=model,
                         reasoning=verify_runtime.get("reasoning") or "auto",
                         regime=_safe_report_text(ms.get("accuracy") or "not recorded"),
                         fulltext="on" if verify_runtime.get("require_fulltext") else "off",
                         revision=revision,
                     ))
    lines.extend(only_model_lines(llm_metrics))
    immutable_logical_requests = metric_totals.get("logical_requests", 0)
    if immutable_logical_requests:
        lines.append(f"- LLM logical requests: **{immutable_logical_requests}** (immutable ledger)")
        lines.append(f"- LLM dispatch attempts: **{metric_totals.get('attempts', 0)}** (immutable ledger)")
        lines.append(
            "- Jury1 application rejections: "
            f"**{metric_totals.get('application_rejections', 0)}** · "
            f"schema-invalid **{metric_totals.get('application_schema_rejections', 0)}**"
        )
        if metric_totals.get("jury2_evaluated", 0):
            lines.append("- Jury2 decisions: evaluated **{evaluated}** · yes **{yes}** · no **{no}**".format(
                evaluated=metric_totals["jury2_evaluated"],
                yes=metric_totals.get("jury2_yes", 0),
                no=metric_totals.get("jury2_no", 0),
            ))
    if http_trace.get("available"):
        if http_trace.get("raw_available"):
            lines.append("- Raw HTTP attempts: **{attempts}** · responses **{responses}** · "
                         "timeouts **{timeouts}** · retryable errors **{retryable}** · "
                         "transport errors **{errors}** · accounting delta **{delta}**".format(
                             attempts=http_trace.get("raw_attempts", 0),
                             responses=http_trace.get("responses", 0),
                             timeouts=http_trace.get("timeouts", 0),
                             retryable=http_trace.get("retryable_errors", 0),
                             errors=http_trace.get("transport_errors", 0),
                             delta=http_trace.get("accounting_delta", 0),
                         ))
            raw_parts = ", ".join(
                f"{stage}={count}" for stage, count in sorted(http_trace.get("raw_by_stage", {}).items())
            )
            if raw_parts:
                lines.append(f"  - Raw HTTP by stage: {raw_parts}")
            if http_trace.get("prompt_cache_observed_responses"):
                rate = http_trace.get("prompt_cache_hit_rate")
                rate_text = "n/a" if rate is None else f"{rate:.1%}"
                lines.append(
                    "  - Provider prompt cache: hit **{hit}** tokens · miss "
                    "**{miss}** tokens · hit rate **{rate}** · observed "
                    "responses **{responses}**".format(
                        hit=http_trace.get("prompt_cache_hit_tokens", 0),
                        miss=http_trace.get("prompt_cache_miss_tokens", 0),
                        rate=rate_text,
                        responses=http_trace["prompt_cache_observed_responses"],
                    )
                )
        else:
            lines.append("- Raw HTTP tracing: **unavailable** (logical calls are recorded; "
                         "raw attempt count is not known)")
        if http_trace.get("latency_p50_ms") is not None:
            lines.append("  - raw-attempt latency: p50 **{p50:.0f} ms**, p95 **{p95:.0f} ms**".format(
                p50=http_trace["latency_p50_ms"], p95=http_trace["latency_p95_ms"]))
    else:
        lines.append("- Raw HTTP tracing: **unavailable** (debug tracing was not recorded)")
    lines.append(
        "- Protocol failure rate (mechanical pair-level): "
        f"**{protocol_rate:.0%}** (threshold {protocol_threshold:.0%})"
    )
    if unreadable_q:
        n_assoc = len(raw_unreadable_ref_ids)
        n_alt = len(raw_unreadable_ref_ids & selected_fulltext_refs)
        n_alt_suspect = len(raw_unreadable_ref_ids & selected_suspect_refs)
        n_unassoc = sum(1 for e in unreadable_q if not e.get("ref_id"))
        lines.append(
            f"- 📄 **Full text FOUND but UNREADABLE** (scanned / no OCR layer): "
            f"**{len(unreadable_q)}** "
            f"— alternative full text used: **{n_alt}**"
            + (f" (suspect: **{n_alt_suspect}**)" if n_alt_suspect else "")
            + f"; pending OCR: **{len(unreadable_ref_ids) + n_unassoc}**"
            + ". A parked primary scan does not mean verification was skipped when "
            "an alternative full text was selected.")
    if weak_model_warning:
        lines.append(
            "\n> ⚠️ **High mechanical protocol failure rate.** Inspect the "
            "recorded contract/materialisation causes before attributing this "
            "to the manuscript or reducing source context. Legitimate semantic "
            "uncertainty is reported separately."
        )
    lines.append("")

    aggregate_effect_by_claim = badge_inputs.aggregate_effect_by_claim

    # ---- Triage, problems first ----
    triage_lines, triage = _render_triage(
        claims=claims,
        cites_by_claim=cites_by_claim,
        semantic_by_pair=semantic_by_pair,
        resolve_map=resolve_map,
        style_map=style_map,
        attempted_pairs=attempted_pairs,
        unreadable_ref_ids=unreadable_ref_ids,
        isolated_uncertain=isolated_uncertain,
        extraction_suspect_refs=extraction_suspect_refs,
        terminal_causes_by_pair=terminal_causes_by_pair,
        external_labels_by_ref=external_labels_by_ref,
        accuracy=projection.get("accuracy"),
        aggregate_effect_by_claim=aggregate_effect_by_claim,
    )
    lines.extend(triage_lines)

    # ---- Coverage ----
    existence_counts = reference_existence_counts(refs, resolve_map)
    n_res = existence_counts["resolved"]
    n_nf = existence_counts["not_found"]
    n_mismatch = existence_counts["identifier_mismatch"]
    n_unverified = existence_counts["unverified"]
    n_retr = existence_counts["retracted"]
    # The References line's own bucket, which follows each reference's label.
    unverified_refs = existence_counts["numbers"]["unverified"]
    # Books searched in both catalogs and not found (orange, not red).
    searched_not_found_refs = sorted(
        refs[rid]["ref_number"] for rid, r in resolve_map.items()
        if r.get("existence_corroboration") == "searched_not_found" and rid in refs)
    suspected_refs = sorted(
        refs[rid]["ref_number"] for rid, r in resolve_map.items()
        if r.get("reference_status_tag") == "suspected_fabricated" and rid in refs)
    high_risk_weak_metadata_refs = sorted(
        refs[rid]["ref_number"] for rid, r in resolve_map.items()
        if r.get("reference_status_tag") == "high_risk_weak_metadata" and rid in refs)
    def _hard_identifier_error_label(ref_id: str) -> dict | None:
        resolution = resolve_map.get(ref_id) or {}
        evidence_profile = resolution.get("evidence_profile") or {}
        return next((
            label for label in _bibliographic_review_labels(
                reference=refs[ref_id],
                # This report category depends only on the persisted typed
                # identifier refutation, regardless of resolver status.
                status=None,
                attempts=[],
                adjudication=evidence_profile.get("bibliographic_adjudication") or {},
                coverage={},
            )
            if label.get("code") == "hard_identifier_error"
        ), None)

    identifier_error_labels_by_ref_id = {}
    for ref_id in refs:
        label = _hard_identifier_error_label(ref_id)
        if label is not None:
            identifier_error_labels_by_ref_id[ref_id] = label
    identifier_error_ref_ids = set(identifier_error_labels_by_ref_id)
    identifier_error_refs = sorted(
        refs[ref_id]["ref_number"] for ref_id in identifier_error_ref_ids
    )
    low_index_refs = sorted(
        refs[rid]["ref_number"] for rid, r in resolve_map.items()
        if r.get("reference_status_tag") == "unverified_low_indexability" and rid in refs)
    suspected_ratio = (len(suspected_refs) / len(refs)) if refs else 0.0
    if suspected_ratio >= 0.50:
        risk_band = "severe"
    elif suspected_ratio >= 0.25:
        risk_band = "high"
    elif suspected_ratio >= 0.10:
        risk_band = "moderate"
    else:
        risk_band = "low"
    n_unr = existence_counts["unresolved"]
    n_uncertain = n_uncertain_pairs
    n_no_usable_text = n_no_usable_text_pairs
    multisource_claim_ids = effective_multisource_claim_ids(report_citation_rows)
    lifecycle_decided = (
        pair_terminal["accepted"]
        | pair_terminal["uncertain"]
        | pair_terminal["exhausted"]
    )
    n_missing = len(all_pairs - attempted_pairs - lifecycle_decided)
    refs_with_text = usable_text_refs
    # The same rows the page counts, so the two reports name the same citations.
    orphan_claim_ids = {claim_id for claim_id, rows in cites_by_claim.items()
                        if any(is_orphan_citation(row) for row in rows)}
    set_supported = set_supported_claims(projection)
    claim_coverage = {
        "claims_total": len(claims),
        "claims_with_any_source_text": 0,
        "claims_without_source_text": 0,
        "claims_with_suspected_fabricated_source": 0,
        "claims_with_high_risk_weak_metadata_source": 0,
        "claims_with_identifier_error_source": 0,
        "claims_with_weak_metadata_source": 0,
        "claims_with_low_indexability_source": 0,
        "claims_with_orphan_citation": 0,
        "claims_with_positive_verification": 0,
    }
    claim_coverage_numbers = {k + "_numbers": [] for k in (
        "claims_with_any_source_text",
        "claims_without_source_text",
        "claims_with_suspected_fabricated_source",
        "claims_with_high_risk_weak_metadata_source",
        "claims_with_identifier_error_source",
        "claims_with_weak_metadata_source",
        "claims_with_low_indexability_source",
        "claims_with_orphan_citation",
        "claims_with_positive_verification",
    )}
    for i, claim in enumerate(claims, 1):
        claim_id = claim["id"]
        cited_ref_ids = [c.get("ref_id") for c in cites_by_claim.get(claim_id, [])
                         if c.get("ref_id")]
        tags = [resolve_map.get(rid, {}).get("reference_status_tag") for rid in cited_ref_ids]
        has_identifier_error = any(
            ref_id in identifier_error_ref_ids for ref_id in cited_ref_ids
        )
        has_text = any(rid in refs_with_text for rid in cited_ref_ids)
        has_positive = claim_id in set_supported or any(
            (claim_id, rid) in positive_by_pair for rid in cited_ref_ids)
        checks = [
            ("claims_with_any_source_text", has_text),
            ("claims_without_source_text", bool(cited_ref_ids) and not has_text),
            ("claims_with_suspected_fabricated_source", "suspected_fabricated" in tags),
            ("claims_with_high_risk_weak_metadata_source", "high_risk_weak_metadata" in tags),
            ("claims_with_identifier_error_source", has_identifier_error),
            ("claims_with_weak_metadata_source", "weak_metadata_match" in tags),
            ("claims_with_low_indexability_source", "unverified_low_indexability" in tags),
            ("claims_with_orphan_citation", claim_id in orphan_claim_ids),
            ("claims_with_positive_verification", has_positive),
        ]
        for key, ok in checks:
            if ok:
                claim_coverage[key] += 1
                claim_coverage_numbers[key + "_numbers"].append(i)
    lines.append("## 2. Coverage\n")
    if correction_unresolved:
        lines.append(f"- Source correction attributions not verified: **{len(correction_unresolved)}**")
        for item in correction_unresolved:
            candidates = ", ".join(f"[{refs[ref_id]['ref_number']}]" for ref_id in item["candidate_ref_ids"])
            marker = _code_text(item.get("marker_raw") or "—")
            role = _safe_report_text(item["role"].replace("_", " "))
            lines.append(f"  - `{marker}` ({role}): {_CORRECTION_STATUS_TEXT[item['status']]}; "
                         f"candidates {candidates}; not verified against any candidate.")
    lines.append(f"- Claims: **{len(claims)}** (effective multi-source: "
                 f"**{len(multisource_claim_ids)}**)")
    lines.append(references_line(len(refs), existence_counts))
    lines.extend(reference_number_lines(existence_counts))
    lines.extend(registry_unavailable_lines(refs, resolve_map))
    lines.append(style_axis_line(style_data))
    if external_text_refs:
        lines.append("- ℹ️ **Textually corroborated outside `resolve`** "
                     "(traceable supplied/fetched text used for verification, without "
                     "changing bibliographic resolve status): "
                     + ", ".join(
                         f"[{n}] ({external_text_ref_labels[n]})"
                         if n in external_text_ref_labels else f"[{n}]"
                         for n in external_text_refs
                     ))
    # "Not fabrication" must not stand over an orange or red record. One with no
    # other line stays only where Resolve itself said unverified. Counts follow the label.
    contrary = {n for n in unverified_refs if (
        n in low_index_refs or resolve_map[refnum[n]["id"]].get("status") != "unverified")
        and shown_verdict(resolve_map[refnum[n]["id"]], reference=refnum[n])["level"] >= 4}
    named = {*external_text_ref_labels, *suspected_refs, *high_risk_weak_metadata_refs,
             *identifier_error_refs, *searched_not_found_refs, *contrary}
    unverified_actionable_refs = [number for number in unverified_refs if number not in named]
    if unverified_actionable_refs:
        lines.append("- ❔ **Existence to confirm** (no unique identifier or not indexed; "
                     "**not** fabrication): "
                     + ", ".join(f"[{n}]" for n in unverified_actionable_refs)
                     + " — verify bibliographic identity manually")
    if searched_not_found_refs:
        lines.append("- ⚠️ **Books not corroborated** (searched OpenLibrary + Google Books, "
                     "found nothing; **not** auto-fabrication but high suspicion): "
                     + ", ".join(f"[{n}]" for n in searched_not_found_refs)
                     + " — verify bibliographic identity manually")
    if suspected_refs:
        lines.append("- ⚠️ **Reference fabrication risk pattern**: "
                     f"**{len(suspected_refs)}/{len(refs)}** references tagged "
                     f"`suspected_fabricated` by deterministic evidence checks "
                     f"(risk: **{risk_band}**): "
                     + ", ".join(f"[{n}]" for n in suspected_refs))
    if high_risk_weak_metadata_refs:
        lines.append("- High-risk weak-metadata sources "
                     "(borderline metadata candidate found, but still risky enough to verify): "
                     + ", ".join(f"[{n}]" for n in high_risk_weak_metadata_refs))
    if identifier_error_refs:
        lines.append("- Hard identifier errors "
                     "(the cited DOI/PMID/ISBN was explicitly refuted as missing or "
                     "pointing to another work; this identifier finding does not by "
                     "itself decide whether the work exists): "
                     + ", ".join(f"[{n}]" for n in identifier_error_refs))
    if low_index_refs:
        lines.append("- · **Low-indexability sources left unverified** "
                     "(books/reports/web items without strong identifiers; not counted as suspected): "
                     + ", ".join(f"[{n}]" for n in low_index_refs))
    lines.append("")
    lines.append("### 2a. Claim Verification Coverage\n")
    lines.append("_Claim support is checked only when a cited source has text in "
                 "the recorded source manifest; otherwise no LLM verification task is created._")
    lines.append(f"- Claims with any retrievable source text: "
                 f"**{claim_coverage['claims_with_any_source_text']}**")
    lines.append(f"- Claims without source text: "
                 f"**{claim_coverage['claims_without_source_text']}**")
    lines.append(f"- Claims depending on `suspected_fabricated` references: "
                 f"**{claim_coverage['claims_with_suspected_fabricated_source']}**")
    lines.append(f"- Claims depending on `high_risk_weak_metadata` references: "
                 f"**{claim_coverage['claims_with_high_risk_weak_metadata_source']}**")
    lines.append(f"- Claims depending on hard identifier errors: "
                 f"**{claim_coverage['claims_with_identifier_error_source']}**")
    lines.append(f"- Claims depending on `weak_metadata_match` references: "
                 f"**{claim_coverage['claims_with_weak_metadata_source']}**")
    lines.append(f"- Claims depending on `unverified_low_indexability` references: "
                 f"**{claim_coverage['claims_with_low_indexability_source']}**")
    lines.append(f"- Claims with orphan citations: "
                 f"**{claim_coverage['claims_with_orphan_citation']}**")
    lines.append(f"- Claims with positive verification results: "
                 f"**{claim_coverage['claims_with_positive_verification']}**")
    # Unreadable PDFs parked for OCR (scanned, no text layer): an opt-in queue.
    # (unreadable_q / unreadable_ref_ids were computed once at the top of render.)
    if unreadable_q:
        labelled = []
        for e in unreadable_q:
            rn = e.get("ref_number")
            rid = e.get("ref_id")
            label = f"[{rn}]" if rn is not None else "(unassociated)"
            # Explain WHY OCR was not offered
            skip_reason = ""
            if rid:
                selected = selected_by_ref.get(rid)
                has_fulltext_alt = bool(selected and selected.get("tier") == "fulltext")
                has_abstract = any(
                    pe.get("ref_id") == rid and pe.get("tier") == "abstract"
                    for pe in usable_manifest["entries"]
                )
                if has_fulltext_alt:
                    ft_origin = selected.get("origin") or "?"
                    quality = (" suspect" if selected.get("extraction_flags") else " clean")
                    skip_reason = (f" (selected{quality} fulltext via {ft_origin} from another "
                                   "source — scan not needed)")
                elif has_abstract:
                    skip_reason = " (abstract available — OCR skipped in standard/standard_web; use maximum accuracy to force)"
                else:
                    # The body is sealed and re-rendered by any interpreter: no command path.
                    skip_reason = " (no alternative text — OCR pending, run the `ocr` command)"
            labelled.append(label + skip_reason)
        lines.append("- 📄 **Unreadable PDFs parked** (scanned, no text layer): "
                     + "; ".join(labelled)
                     + ". Unassociated files are "
                     "associated to a reference only AFTER OCR yields text.")
    lines.append(f"- Pairs (claim, source): **{len(all_pairs)}** — accepted "
                 f"**{len(accepted_pairs & all_pairs)}**, uncertain **{n_uncertain}**, "
                 f"exhausted **{n_exhausted_pairs}**, no usable text **{n_no_usable_text}**")
    # Bibliography <-> body consistency, both directions (deterministic).
    # A reference named only in a table IS cited — the marker is there, in a benchmark
    # row — it simply produces no claim to verify.  Counting it as "never cited" would
    # accuse the parser of losing a marker it read correctly, and would hide the one
    # list worth reading: the references the document names nowhere at all.
    cited_numbers = {ci["ref_number"] for c in claims for ci in cites_by_claim.get(c["id"], []) if ci.get("ref_number") in refnum}
    table_only = parse.get("table_only_citations") or []
    table_nums = sorted({t.get("ref_number") for t in table_only
                         if t.get("ref_number") in refnum})
    covered = cited_numbers | set(table_nums)
    uncited = [rn for rn in sorted(refnum) if rn not in covered]
    if refnum:
        pct = 100.0 * len(covered) / len(refnum)
        lines.append(
            f"- Reference coverage: **{len(covered)}/{len(refnum)} ({pct:.0f}%)** of the "
            f"bibliography is cited in the manuscript — {len(cited_numbers)} in prose"
            + (f", {len(set(table_nums) - cited_numbers)} only in a table" if table_nums else ""))
    coverage = parse.get("coverage") or {}
    if coverage.get("warning"):
        lines.append(f"- 🚨 **Citation markers probably lost** — {coverage['warning']}")
    lines.extend(missing_latex_lines(coverage))
    if table_nums:
        lines.append(
            f"- 📋 Cited **only inside a table** — counted as cited, **not verified** "
            f"(a benchmark row is a label, not an assertion; re-run with "
            f"`--verify-table-citations` to check them anyway): "
            + ", ".join(f"[{n}]" for n in table_nums))
    if uncited:
        lines.append(f"- ⚠️ References **cited nowhere** — not in prose, not in a table: "
                     f"{', '.join(f'[{n}]' for n in uncited)}")
    # Duplicate entries: same DOI or PMID under different numbers.
    by_ident = defaultdict(list)
    for r in refs.values():
        for kind in ("doi", "pmid"):
            if r.get(kind):
                by_ident[(kind, r[kind].lower())].append(r["ref_number"])
    dups = [(k, sorted(v)) for k, v in by_ident.items() if len(v) > 1]
    for (kind, ident), nums in dups:
        lines.append(f"- ⚠️ **Duplicate** entries (same {kind.upper()} `{_code_text(ident)}`): "
                     + ", ".join(f"[{n}]" for n in nums))
    ambiguities = parse.get("ambiguities", [])
    n_orphan_cites = sum(is_orphan_citation(c)
                         for rows in cites_by_claim.values() for c in rows)
    if ms.get("citation_mode") == "author-year":
        lines.append(f"- Author-year citations: **ambiguous {len(ambiguities)}**, "
                     f"orphan **{n_orphan_cites}**")
    lines.append("")

    # ---- Ambiguous citations (author-year): user decides ----
    if ambiguities:
        lines.append("## 2b. Ambiguous citations — which source? (your call)\n")
        lines.append("_Author-year conversion stopped: same surname+year with multiple "
                     "entries. Verification suspended until you choose._\n")
        for a in ambiguities:
            cands = "; ".join(f"[{c['ref_number']}] {_prose_markdown(c['raw_entry'])}" for c in a["candidates"])
            lines.append(f"- `{_code_text(a['marker_raw'])}` → candidates: {cands}")
        lines.append("")

    # ---- Per-claim detail ----
    secondhand_findings = projection.get("secondhand_findings") or ()
    steps_by_claim, steps_by_ref = next_step_lines(projection)
    lines.extend(render_claim_detail(
        next_steps=steps_by_claim, set_supported=set_supported,
        claim_aggregates=projection.get("claim_aggregates") or (),
        claims=claims,
        cites_by_claim=cites_by_claim,
        semantic_by_pair=semantic_by_pair,
        resolve_map=resolve_map,
        style_map=style_map,
        attempted_pairs=attempted_pairs,
        unreadable_ref_ids=unreadable_ref_ids,
        isolated_uncertain=isolated_uncertain,
        extraction_suspect_refs=extraction_suspect_refs,
        terminal_causes_by_pair=terminal_causes_by_pair,
        external_labels_by_ref=external_labels_by_ref,
        multisource_claim_ids=multisource_claim_ids,
        refs=refs,
        verification_by_pair=verification_by_pair,
        rejected_source_pairs=rejected_source_pairs,
        pair_terminal=pair_terminal,
        refs_with_text=refs_with_text,
        accuracy=projection.get("accuracy"),
        aggregate_effect_by_claim=aggregate_effect_by_claim,
        secondhand_findings=secondhand_findings,
        opening_judged=projection.get("opening_judged_pairs") or [],
        partly_read=projection.get("partly_read_pairs") or [],
        candidates=raw_verification.get("candidates") or (),
    ))

    # ---- Per-source detail ----
    lines.append("## 4. Per-source detail\n")
    for rn in sorted(refnum):
        ref = refnum[rn]
        ex = resolve_map.get(ref["id"], {})
        st = style_map.get(ref["id"], {})
        source_start = len(lines)
        lines.append(f"### [{rn}] {ref.get('source_type','?')}")
        lines.append(f"- entry: _{_prose_markdown(ref['raw_entry'][:240])}_")
        tf = ex.get("title_flag")
        title_note = ""
        if tf == "warn":
            title_note = (f" — ⚠️ returned title «{_safe_report_text((ex.get('matched_title') or '')[:80])}» "
                          f"only partially matches (overlap {ex.get('title_overlap')})")
        elif tf == "mismatch":
            title_note = (f" — ❌ returned title «{_safe_report_text((ex.get('matched_title') or '')[:80])}» "
                          f"differs from the cited entry (overlap {str(ex.get('title_overlap')).replace('None', 'n/a')})")
        external_label = external_labels_by_ref.get(ref["id"])
        if ex.get("status") == "unverified" and external_label:
            lines.append(
                f"- existence: **{external_label}** "
                f"(bibliographic resolve status retained: `{ex.get('status')}`)"
                + title_note
            )
        else:
            lines.append(f"- existence: **{ex.get('status','n/a')}**"
                         + (" — ❌ **RETRACTED**" if cited_work_retracted(ex)
                            else " — the work the identifier resolves to is **RETRACTED**"
                            if foreign_record_retracted(ex) else "")
                         + registry_reinstated_suffix(ex)
                         + (f" — {retraction_check_note(ref, ex)}"
                            if retraction_check_note(ref, ex) else "")
                         + (f" (via {_safe_report_text(ex.get('via'))})" if ex.get('via') else "")
                         + (f" — {_safe_report_text(ex.get('reason'))}" if ex.get('reason') else "")
                         + title_note)
        resolution_reuse = resolution_reuse_label(ex)
        if resolution_reuse:
            lines.append(f"- resolution: {resolution_reuse}")
        _bibliographic_integrity_markdown(
            lines, ex.get("bibliographic_integrity"),
        )
        if ex.get("resolution_basis") or ex.get("existence_confidence"):
            basis = ex.get("resolution_basis", "unknown")
            conf = ex.get("existence_confidence", "unknown")
            via = ex.get("via", "?")
            reason = ex.get("reason", "")
            # Build resolve chain from attempts if available
            attempts = ex.get("attempts") or []
            if attempts:
                chain_parts = []
                for a in attempts:
                    name = a.get("via") or a.get("resolver") or "?"
                    status = a.get("status", "?")
                    if status == "resolved":
                        chain_parts.append(f"**{name}** ✓")
                    elif status == "rate_limited":
                        chain_parts.append(f"{name} (429)")
                    else:
                        chain_parts.append(f"{name} (no match)")
                if chain_parts:
                    lines.append(f"- resolve path: `{' → '.join(chain_parts)}`")
            display_reason = _existence_check_reason(
                status=ex.get("status"),
                reason=reason,
                external_label=external_label,
            )
            lines.append(
                f"- existence check: _basis `{basis}`, confidence `{conf}`_"
                + (f" — {_safe_report_text(display_reason)}" if display_reason else "")
            )
        identifier_label = identifier_error_labels_by_ref_id.get(ref["id"])
        if identifier_label is not None:
            finding_lines = []
            for finding in identifier_label.get("identifier_findings") or []:
                field = _code_text(str(finding.get("field") or "identifier").upper())
                cited_value = _code_text(finding.get("cited_value") or "")
                kind = _safe_report_text(
                    {
                        "identifier_not_found": "not found",
                        "identifier_targets_other_work": "targets a different publication",
                    }.get(finding.get("kind"), "refuted")
                )
                detail = f"`{field}` `{cited_value}` — {kind}"
                if finding.get("observed_value") is not None:
                    detail += f"; observed `{_code_text(finding['observed_value'])}`"
                if finding.get("source"):
                    detail += f" via `{_code_text(finding['source'])}`"
                if finding.get("basis"):
                    detail += f" — {_safe_report_text(finding['basis'])}"
                finding_lines.append(detail)
            details = "; ".join(finding_lines) or "declared identifier refuted"
            lines.append(
                "- bibliographic review label: **Hard identifier error** — "
                + details
            )
        if ex.get("reference_status_tag"):
            lines.append(f"- evidence tag: `{ex.get('reference_status_tag')}`"
                         f", fabrication risk `{ex.get('fabrication_risk', 'unknown')}`"
                         + (f" — {ex.get('tag_reason')}" if ex.get("tag_reason") else ""))
            ev = ex.get("evidence_profile") or {}
            adjudication = ev.get("bibliographic_adjudication") or {}
            if adjudication:
                lines.append(
                    f"- bibliographic adjudication: `{adjudication.get('outcome')}` "
                    f"(checks `{adjudication.get('check_status')}`, correction "
                    f"`{adjudication.get('correction_status')}`)"
                )
                for refutation in adjudication.get("refutations") or []:
                    lines.append(
                        f"  - refutation `{refutation.get('kind')}` on "
                        f"`{refutation.get('field')}`: cited "
                        f"`{_code_text(refutation.get('cited_value'))}`, observed "
                        f"`{_code_text(refutation.get('observed_value'))}` via "
                        f"`{refutation.get('source')}`"
                    )
            checks = ", ".join(ev.get("checks_completed") or []) or "none"
            lines.append(f"- evidence profile: source `{ev.get('source_kind', 'unknown')}`, "
                         f"indexability `{ev.get('indexability', 'unknown')}`, "
                         f"checks `{checks}`")
            synth = ev.get("synthetic_reference_risk") or {}
            if synth.get("band") and synth.get("band") not in ("none", "not_scored"):
                signals = ", ".join(synth.get("signals") or [])
                lines.append(f"- synthetic-reference risk: `{synth.get('band')}` "
                             f"(score {synth.get('score')}; signals: {signals or 'none'})")
        abs_status, abs_source = abstract_availability(ref["id"], prov_by_ref, resolve_map)
        held_fulltexts = [e for e in prov_by_ref.get(ref["id"]) or () if e.get("tier") == "fulltext"]
        paywalled = paywall_stands(ex, held_fulltexts, ref["id"], verification_rows)
        lines.extend(fulltext_lines(ex, held_fulltexts, ref["id"], verification_rows,
                                    recorded_fulltexts=recorded_fulltexts[ref["id"]],
                                    abstract_available=abs_status == "available"))
        if abs_status == "available":
            lines.append("- abstract: _available"
                         + (f" via {abs_source}" if abs_source else "")
                         + "_")
        else:
            lines.append("- abstract: _not available_")
        dropped = (projection.get("dropped_source_texts") or {}).get(ref["id"])
        if dropped:
            lines.append(f"- stored text: _{dropped_text_note(dropped)}_")
        if ref["id"] in (projection.get("unanswered_fetch_refs") or ()):
            lines.append("- requested text: _nobody answered the request for this source: "
                         "its full text was neither supplied nor declared not found_")
        if paywalled and abs_status == "available" and not cited_work_retracted(ex):
            lines.append("- standard fallback: _the full text is paywalled; "
                         "verification may proceed on the abstract tier unless a full text is provided_")
        # Advisory book-availability hint (full | partial | none): NOT a verdict input,
        # just guidance on what is worth providing. Region- and access-dependent.
        avail = ex.get("book_availability")
        if avail and avail != "unknown":
            _avail_lbl = {"full": "full preview available",
                          "partial": "partial preview only",
                          "none": "no preview (metadata only)"}.get(avail, avail)
            lines.append(f"- book availability: _{_avail_lbl} (advisory; "
                         "varies by region/access, not a guarantee)_")
        prov = prov_by_ref.get(ref["id"])
        # A text tier was "used" only if a cited pair got a semantic verdict on it.
        judged_tiers = judged_text_tiers(ref["id"], semantic_by_pair, all_pairs)
        if prov:
            for e in sorted(prov, key=lambda x: -_sources.TIER_RANK.get(x.get("tier"), -1)):
                selected = selected_by_ref.get(ref["id"])
                is_selected = bool(selected and selected.get("stored_as") == e.get("stored_as"))
                is_verifiable = is_verifiable_source_entry(e)
                how = e.get("mapping", "?")
                sig = e.get("match_signal")
                src = e.get("source_ref") or ""
                lines.append(f"- text: **{e.get('tier')}** via **{e.get('origin')}** "
                             f"(`{e.get('stored_as')}`; mapping {how}"
                             + (("; selected for verification"
                                 if e.get("tier") in judged_tiers
                                 else "; selected, never judged (no semantic verdict)")
                                if is_selected else "")
                             + (f"; supplied by `{_code_text(supplier_name(e['supplied_by']))}`"
                                if e.get("supplied_by") else "")
                             + (
                                 "; not admissible for citation Verify"
                                 if not is_verifiable else ""
                             )
                             + (f", signal {sig}" if sig else "")
                             + (f"; from {src}" if src else "") + ")")
                text_reuse = text_reuse_label(e) or text_unchanged_reason(e, fetch_attempts_by_ref.get(ref["id"]))
                if text_reuse:
                    lines.append(f"  - source text: {text_reuse}")
                if e.get("library_skip_reason"):
                    lines.append(f"  - Library: _{library_skip_note(e['library_skip_reason'])}_")
                if e.get("extraction_method"):
                    lines.append(f"  - extraction method: **{e.get('extraction_method')}**")
                flags = e.get("extraction_flags") or []
                if flags:
                    lines.append("  - ⚠️ extraction quality: suspect ("
                                 + ", ".join(flags)
                                 + ") — quote verification against this text may fail on artifacts")
                lines.extend(source_version_lines(e))
                if e.get("identity_status"):
                    # A reused text's identity was established in the run that
                    # stored it, never in this one: say so, with its date.
                    earlier = f" (before this run; {text_reuse})" if text_reuse else ""
                    if e.get("identity_status") == "externally_corroborated_text":
                        lines.append("  - text identity: corroborated from a traceable "
                                     "external source" + earlier
                                     + (f" - {e.get('identity_note')}"
                                        if e.get("identity_note") else ""))
                        lines.append("  - source identity reliability: low "
                                     "(assisted retrieval outside `resolve`)")
                    elif e.get("identity_status") == "browser_session_cleared":
                        lines.append("  - text identity: retrieved after a user-cleared "
                                     "publisher challenge in a visible browser session" + earlier
                                     + (f" - {e.get('identity_note')}"
                                        if e.get("identity_note") else ""))
                    else:
                        lines.append(f"  - identity corroboration: `{e.get('identity_status')}`"
                                     + earlier
                                     + (f" - {e.get('identity_note')}"
                                        if e.get("identity_note") else ""))
                elif AGENT_PAGE_TITLE_ONLY in (e.get("identity_note") or ""):
                    lines.append(f"  - ⚠️ caveat: {e['identity_note']}")
            verifiable_prov = [e for e in prov if is_verifiable_source_entry(e)]
            if not verifiable_prov:
                lines.append("- verification text: _none admitted_")
            lines.append(tier_progression_line(verifiable_prov, ex, judged_tiers=judged_tiers))
        else:
            lines.append("- text: _none recorded (verification not possible)_")
        if st:
            if st.get("conforms"):
                lines.append(f"- style {st.get('style')}: ✅ no deviation detected")
                for d in st.get("deviations", []):
                    if d["severity"] == "note":
                        lines.append(f"    - [note] {d['code']}: {d['message']}")
            else:
                lines.append(f"- style {st.get('style')}: ⚠️ deviations:")
                for d in st.get("deviations", []):
                    lines.append(f"    - [{d['severity']}] {d['code']}: {d['message']}")
        lines += source_step_lines(steps_by_ref, ref["id"], lines[source_start:])
        lines.append("")

    lines += render_secondhand(
        secondhand_findings, claims, refs, projection.get("secondhand_not_performed") or (),
    )

    # ---- Provenance ----
    lines.append("## 5. Provenance\n")
    lines.append(f"- parser: `{ms['parser_version']}`")
    lines.append(f"- run id: `{_code_text(projection['run_id'])}`")
    lines.append("- report journal policy: `append-only` "
                 "(new runs append a sealed snapshot; earlier report text is never rewritten)")
    lines.append("- llm interpretation included: `no` "
                 "(post-hoc commentary, if requested, must live outside the official report)")
    lines.append(f"- typed verification terminals: {len(verification_rows)}")
    lines.append(f"- immutable LLM dispatch attempts: {dispatch_attempts}")
    lines.append("")

    # ---- machine-readable summary for CI ----
    n_fail = sum(1 for t in triage if t[0] == "fail")
    n_warn = sum(1 for t in triage if t[0] == "warn")
    # A promoted set counts as ok (not in triage); "mixed" is never all-clear.
    n_mixed = sum(1 for t in triage if t[0] == "mixed")
    summary = {
        "audit_ready": integrity["audit_ready"],
        "debug_mode": integrity["debug_mode"],
        "debug_labels": integrity["debug_labels"],
        "execution_initial_origin": execution_assurance["initial_origin"],
        "execution_protection": execution_assurance["protection"],
        "execution_agent_identity": execution_assurance["agent_identity"],
        "execution_failure_reason": execution_assurance["failure_reason"],
        "execution_acknowledged_at": execution_assurance["acknowledged_at"],
        "integrity_run_state": integrity["run"]["state"],
        "integrity_content_store_state": integrity["content_store"]["state"],
        "integrity_run_overrides": integrity["run"]["overrides"],
        "integrity_content_store_overrides": integrity["content_store"]["overrides"],
        "integrity_run_crash_recoveries": integrity["run"]["crash_recoveries"],
        "integrity_content_store_crash_recoveries": integrity[
            "content_store"
        ]["crash_recoveries"],
        "manuscript": ms["filename"],
        "citation_mode": ms.get("citation_mode"),
        "ambiguous_citations": len(ambiguities),
        "claims": len(claims),
        "source_correction_unresolved": len(correction_unresolved),
        "multisource_claims": len(multisource_claim_ids),
        "references": len(refs),
        "references_resolved": n_res,
        "references_not_found": n_nf,
        "references_identifier_mismatch": n_mismatch,
        "references_unverified": n_unverified,
        "references_unverified_numbers": unverified_refs,
        "references_books_not_corroborated": searched_not_found_refs,
        "references_suspected_fabricated": len(suspected_refs),
        "references_suspected_fabricated_numbers": suspected_refs,
        "references_high_risk_weak_metadata": len(high_risk_weak_metadata_refs),
        "references_high_risk_weak_metadata_numbers": high_risk_weak_metadata_refs,
        "references_externally_corroborated_outside_resolve": len(external_text_refs),
        "references_externally_corroborated_outside_resolve_numbers": external_text_refs,
        "references_identifier_errors": len(identifier_error_refs),
        "references_identifier_error_numbers": identifier_error_refs,
        "references_unverified_low_indexability_numbers": low_index_refs,
        "references_not_found_numbers": existence_counts["numbers"]["not_found"],
        "references_identifier_mismatch_numbers": (
            existence_counts["numbers"]["identifier_mismatch"]
        ),
        "references_retracted_numbers": existence_counts["numbers"]["retracted"],
        "fabrication_risk_band": risk_band,
        "fabrication_risk_ratio": round(suspected_ratio, 4),
        "unreadable_pdfs_parked": len(unreadable_q),
        "references_unresolved": n_unr,
        "references_retracted": n_retr,
        "references_uncited": uncited,
        "duplicate_references": [nums for _k, nums in dups],
        "pairs_total": len(all_pairs),
        "pairs_accepted": accepted_pair_count,
        "pairs_incomplete": pairs_incomplete,
        "pairs_positive": result_class_counts["positive"],
        "pairs_crediting_positive": crediting_positive_count,
        "pairs_incomplete_semantic": result_class_counts["incomplete"],
        "pairs_negative": result_class_counts["negative"],
        "pairs_unresolved_semantic": result_class_counts["unresolved"],
        "pairs_positive_rate": result_class_rates["positive"],
        "pairs_incomplete_semantic_rate": result_class_rates["incomplete"],
        "pairs_negative_rate": result_class_rates["negative"],
        "pairs_unresolved_semantic_rate": result_class_rates["unresolved"],
        "verification_complete": verification_complete,
        "verification_projection": verification_rows,
        "llm_metrics": llm_metrics,
        "pairs_exhausted": n_exhausted_pairs,
        "pairs_uncertain": n_uncertain,
        "pairs_uncertain_by_cause": pair_terminal["uncertain_by_cause"],
        "pairs_contested_negative": len(pair_terminal["contested_negative"]),
        "pairs_no_usable_text": n_no_usable_text,
        "pairs_not_assessable": len(not_assessable_pairs),
        "pairs_unaccounted": n_unaccounted_pairs,
        "pairs_missing_text": n_missing,
        "claim_verification_coverage": {**claim_coverage, **claim_coverage_numbers},
        "claims_fail": n_fail,
        "claims_warn": n_warn,
        "claims_mixed": n_mixed,
        "run_health": health,
        # 'unverified' does NOT fail CI: it is "to check", not fabrication.
        # Cited pairs with no confirmed verdict (only proposals, uncertain or
        # exhausted pairs) mean nothing was established: that is never a pass.
        "ci_pass": (
            n_fail == 0 and n_nf == 0 and n_mismatch == 0 and n_retr == 0
            and not (all_pairs and not (accepted_pairs & set(semantic_by_pair)))
        ),
    }
    return "\n".join(lines) + "\n", summary

