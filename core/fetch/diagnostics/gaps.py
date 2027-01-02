#!/usr/bin/env python3
# core/fetch/diagnostics/gaps.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
gaps.py — Phase 2.5: the missing-text gap list, deterministic.

After resolve+ingest, reports for each reference the highest reliability tier
reachable and what is needed to go higher. Availability is read from the stored
source provenance, not inferred from file names: provenance (who provided what)
is a recorded fact, not an inference.

Workflow (see PLAYBOOK Phase 2.5):
  1. verify EVERYTHING that already has a full text registered;
  2. gaps.py lists what is missing -> authenticated FETCH task answers provide texts;
  3. what remains -> downgrade to the allowed tier (abstract).

Usage:
  python run.py gaps --run runs/<ts> --accuracy standard
"""
import argparse
import json
import os

try:
    from core.infra.fulltext_absence import no_full_text_is_a_fact
    from core.resolve import sources
    from core.infra.db import RunRepository
    from core.parse.footnotes import cross_reference_map
    from core.report.user_supplied_not_found import derived_resolve_map
except ImportError:
    import sources
    from fulltext_absence import no_full_text_is_a_fact
    from db import RunRepository
    from footnotes import cross_reference_map
    from user_supplied_not_found import derived_resolve_map

TIER_ORDER = ["fulltext", "abstract"]

# Phase 0 accuracy grade -> (floor tier, chase_fulltext, provisional_on_unknown).
#   maximum          : full text only, never settle for the abstract (a missing full
#                      text leaves the source UNVERIFIED, never silently downgraded).
#                      A held abstract of a work that certainly has no full text
#                      (core.infra.fulltext_absence) is its complete text: nothing is
#                      asked for. A text merely not located is still asked for.
#   maximum_fallback : like maximum (full text only when it is KNOWN to exist), BUT when
#                      we cannot even tell whether a fuller text exists
#                      (fulltext_exists == "unknown"), the abstract is accepted as a
#                      PROVISIONAL basis — flagged, never green — while the gap stays
#                      open so the user can still provide the full text. If a full text
#                      is known to exist (fulltext_exists == True) the strict rule holds.
#                      If none exists (fulltext_exists == False) the abstract is the
#                      complete text, as in Verify, and leaves no gap.
#   standard         : full text preferred and still chased; abstract is a fallback whose
#                      negative is inconclusive when a full text exists (default).
#   abstract         : abstract+title is acceptable as the final tier; the full text is
#                      NOT chased (faster; no nagging for PDFs).
#   standard_web     : standard, plus a keyed web search (Tavily or Mojeek) for the full
#                      text of sources not found otherwise. Gap rules are the same as
#                      standard; third-party pages are never evidence and cannot enter Verify.
ACCURACY = {
    "maximum":          ("fulltext", True, False),
    "maximum_fallback": ("fulltext", True, True),
    "standard":         ("abstract", True, False),
    "abstract":         ("abstract", False, False),
    "standard_web":     ("abstract", True, False),
}

# Existence statuses that are RED FINDINGS (possible fabrication). Strict:
# only a unique identifier that is absent or that points to a different work.
FAB_STATUSES = ("not_found", "identifier_mismatch")


def _repo_open(run_dir):
    try:
        return RunRepository.open(run_dir)
    except Exception:
        return None


def _risk_band(ratio: float) -> str:
    if ratio >= 0.50:
        return "severe"
    if ratio >= 0.25:
        return "high"
    if ratio >= 0.10:
        return "moderate"
    return "low"


def _abstract_status(have: dict, ex: dict) -> tuple[str, str | None]:
    stored = have.get("abstract") or {}
    if stored:
        origin = stored.get("origin")
        return "available", f"{origin} stored abstract" if origin else "stored abstract"
    if ex.get("abstract"):
        via = ex.get("via") or "metadata"
        suffix = "catalog" if via in ("openlibrary", "googlebooks") else "metadata"
        return "available", f"{via} {suffix}"
    return "absent", None


def build_gap_report(run_dir: str, *, accuracy: str) -> dict:
    min_tier, chase_fulltext, provisional_on_unknown = ACCURACY[accuracy]

    repo = _repo_open(run_dir)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run_dir}")
    try:
        parse = repo.effective_parse_payload()
        manual_parse_adjudication = repo.manual_parse_review_projection()
        man = repo.source_manifest_payload()
        # The report's derivation: a source the user supplied confirms its
        # identity, and Verify's admission of a user text the program did not find.
        resolve_map = derived_resolve_map(repo, man.get("entries", []))
        unreadable_payload = repo.unreadable_payload()
        fetch_attempts_by_ref = {
            ref["id"]: repo.list_fetch_attempts(ref["id"])
            for ref in parse["references"]
            if resolve_map.get(ref["id"], {}).get("abstract")
        }
    finally:
        repo.close()
    entries_by_ref = {}
    for e in man.get("entries", []):
        entries_by_ref.setdefault(e["ref_id"], []).append(e)
    # One entry per tier, chosen exactly as Verify's best_for chooses it: the
    # manifest is newest-first, so keeping the last entry would describe an
    # older text (a preprint) than the one Verify reads (the version of record).
    tiers_by_ref = {
        rid: sources.best_by_tier(entries) for rid, entries in entries_by_ref.items()
    }

    # A back-reference note ("Id. at 96.", "X, supra note 10, at 331.") is
    # verified against its antecedent's stored text only: _verify_pairs in
    # core/app/phases/verify.py calls best_for on the antecedent and never
    # reads the note's own entries.  Resolve does copy the antecedent's
    # abstract onto the note, and that copy is stored under the note's id, but
    # Verify never reads it.  So the note's tiers here are the antecedent's
    # tiers and nothing else: covered when the antecedent is, a gap when the
    # antecedent has no text.  Counting the note's own copy would report a
    # tier Verify does not read; ignoring the antecedent would make the fetch
    # phase re-download its document once per citing note (198 times over on a
    # law review whose apparatus is half back-references).
    for rid, (antecedent_id, _pinpoint) in cross_reference_map(parse["references"]).items():
        tiers_by_ref[rid] = dict(tiers_by_ref.get(antecedent_id) or {})

    floor = TIER_ORDER.index(min_tier)
    gaps = []
    ready = []
    no_fulltext = []  # maximum only: no full text exists, none is requested
    unverified = []   # existence unconfirmed: report suggests "search online?" (opt-in)
    n_unresolved = 0  # network/HTTP failures (transient): drives the network_blocked signal
    for ref in parse["references"]:
        rid = ref["id"]
        ex = resolve_map.get(rid, {})
        abstract_invalidated = sources.weak_metadata_abstract_invalidated(
            ref, ex, fetch_attempts_by_ref.get(rid, [])
        )
        status = ex.get("status", "n/d")
        have = tiers_by_ref.get(rid, {})
        if abstract_invalidated:
            abstract_via = ex.get("abstract_via") or ex.get("via") or ""
            abstract_source_ref = ex.get("url") or f"resolve:{abstract_via}"
            have = {
                tier: entry
                for tier, entry in have.items()
                if not (
                    tier == "abstract"
                    and entry.get("source_ref") == abstract_source_ref
                )
            }
            ex = {key: value for key, value in ex.items() if key != "abstract"}
        full_entry = have.get("fulltext")
        has_full = full_entry is not None
        full_version = (full_entry or {}).get("content_version")
        full_is_preprint = (
            bool(full_entry)
            and full_version in sources.NON_RECORD_VERSIONS
        )
        full_version_unknown = bool(full_entry) and full_version == sources.UNKNOWN_VERSION
        full_is_provisional = full_is_preprint or full_version_unknown
        require_record = (min_tier == "fulltext")
        has_abs = "abstract" in have or bool(ex.get("abstract"))
        has_web = "web" in have
        origin = (have.get("fulltext") or have.get("abstract") or have.get("web") or {}).get("origin")
        abstract_status, abstract_source = _abstract_status(have, ex)
        fulltext_exists = ex.get("fulltext_exists", "unknown")

        if status == "unresolved":
            n_unresolved += 1

        if status in ("unverified", "unresolved"):
            unverified.append({
                "ref_id": rid, "ref_number": ref["ref_number"],
                "existence_status": status, "existence_reason": ex.get("reason"),
                "reference_status_tag": ex.get("reference_status_tag", "unverified"),
                "fabrication_risk": ex.get("fabrication_risk", "unknown"),
                "text_identity_status": (have.get("fulltext") or have.get("abstract")
                                         or have.get("web") or {}).get("identity_status"),
                "suggested_action": "online search (opt-in) to confirm existence",
            })

        if has_full and not (full_is_provisional and require_record):
            item = {"ref_id": rid, "ref_number": ref["ref_number"],
                    "tier": "fulltext", "origin": full_entry["origin"]}
            if full_is_provisional:
                item["content_version"] = full_version
                if full_entry.get("provenance_relation"):
                    item["provenance_relation"] = full_entry.get("provenance_relation")
                item["provisional"] = True
                if full_version_unknown:
                    item["note"] = (
                        "full text source version could not be determined; it is not "
                        "established as the version of record, so the verdict is provisional"
                    )
                elif full_entry.get("provenance_relation") == sources.OFFICIALLY_SURFACED_COPY:
                    item["note"] = (
                        f"full text is a {full_entry.get('content_version')} surfaced as an "
                        "official citation-path copy; it is not the formal version of record, "
                        "so it is accepted provisionally under the accuracy grade, never green"
                    )
                else:
                    item["note"] = (f"full text is a {full_entry.get('content_version')} "
                                    "(not the version of record): accepted provisionally "
                                    "under the accuracy grade, never green")
            ready.append(item)
            continue

        if has_full and full_is_provisional:
            gap = {
                "ref_id": rid,
                "ref_number": ref["ref_number"],
                "existence_status": status,
                "existence_reason": ex.get("reason"),
                "has_abstract": has_abs,
                "has_web": has_web,
                "content_version": full_version,
                "provenance_relation": full_entry.get("provenance_relation"),
                "fulltext_exists": fulltext_exists,
                "oa_status": ex.get("oa_status", "unknown"),
                "available_origin": full_entry["origin"],
                "suggested_tier": "fulltext",
                "provisional": True,
                "book_availability": ex.get("book_availability"),
                "availability_note": ex.get("availability_note"),
                "fabrication_warning": status in FAB_STATUSES,
                "reference_status_tag": ex.get("reference_status_tag"),
                "fabrication_risk": ex.get("fabrication_risk"),
                "evidence_profile": ex.get("evidence_profile"),
            }
            if full_version_unknown:
                gap["needs"] = (
                    "published full text (version of record) needed; source version "
                    "could not be determined, so the retrieved text is only available "
                    "PROVISIONALLY and cannot establish the version of record"
                )
            else:
                gap["has_preprint_fulltext"] = True
                gap["needs"] = (
                    "published full text (version of record) needed; only a "
                    f"{full_entry.get('content_version')} is available - verified "
                    "PROVISIONALLY, never green"
                ) if full_entry.get("provenance_relation") != sources.OFFICIALLY_SURFACED_COPY else (
                    "published full text (version of record) needed; only a "
                    f"{full_entry.get('content_version')} surfaced as an official "
                    "citation-path copy is available - verified PROVISIONALLY, never green"
                )
            gaps.append(gap)
            continue

        if accuracy == "maximum" and has_abs and no_full_text_is_a_fact(ex):
            # Not a gap: there is no full text the user could provide.
            no_fulltext.append({"ref_id": rid, "ref_number": ref["ref_number"]})
            continue

        if fulltext_exists is False and has_abs and (
                TIER_ORDER.index("abstract") <= floor or provisional_on_unknown):
            ready.append({"ref_id": rid, "ref_number": ref["ref_number"],
                          "tier": "abstract", "origin": origin, "ceiling": "abstract",
                          "note": "full text does not exist (e.g. conference abstract): "
                                  "abstract is the ceiling, nothing to provide"})
            continue

        reachable = None
        if has_abs and TIER_ORDER.index("abstract") <= floor:
            reachable = "abstract"
        provisional = False
        if (reachable is None and provisional_on_unknown
                and fulltext_exists == "unknown" and has_abs):
            reachable = "abstract"
            provisional = True

        if reachable and not chase_fulltext:
            ready.append({"ref_id": rid, "ref_number": ref["ref_number"],
                          "tier": reachable,
                          "origin": origin, "ceiling": "accuracy",
                          "note": f"accuracy grade '{accuracy}' accepts {reachable}; "
                                  "full text not chased"})
            continue

        if reachable:
            suggested = reachable
            if provisional:
                need = ("abstract verified PROVISIONALLY (full-text existence unknown); "
                        "provide the full text to make the verdict conclusive")
            elif fulltext_exists is True:
                need = ("full text needed to reach high reliability"
                        + (" (paywalled: standard may verify on the abstract if needed, "
                           "but still keeps trying to obtain the full text)"
                           if ex.get("oa_status") == "paywalled" else ""))
            else:
                need = "full text needed to reach high reliability"
        else:
            if TIER_ORDER.index("abstract") <= floor:
                suggested = "abstract"
                need = "full text or at least the abstract"
            else:
                suggested = None
                need = "full text (no downgrade authorised)"

        gaps.append({
            "ref_id": rid,
            "ref_number": ref["ref_number"],
            "existence_status": status,
            "existence_reason": ex.get("reason"),
            "has_abstract": has_abs,
            "abstract_status": abstract_status,
            "abstract_source": abstract_source,
            "has_web": has_web,
            "fulltext_exists": fulltext_exists,
            "oa_status": ex.get("oa_status", "unknown"),
            "available_origin": origin,
            "suggested_tier": suggested,
            "needs": need,
            "provisional": provisional,
            "book_availability": ex.get("book_availability"),
            "availability_note": ex.get("availability_note"),
            "fabrication_warning": status in FAB_STATUSES,
            "reference_status_tag": ex.get("reference_status_tag"),
            "fabrication_risk": ex.get("fabrication_risk"),
            "evidence_profile": ex.get("evidence_profile"),
        })

    unreadable = [e for e in unreadable_payload.get("entries", [])
                  if e.get("ocr_status") != "done"]
    any_usable = bool(ready) or bool(no_fulltext) or any(
        g["has_abstract"] or g["has_web"] or g.get("has_preprint_fulltext")
        or g.get("content_version") == sources.UNKNOWN_VERSION
        for g in gaps
    )
    network_blocked = (not any_usable) and n_unresolved > 0
    suspected = [
        r for r in resolve_map.values()
        if r.get("reference_status_tag") == "suspected_fabricated"
    ]
    low_index = [
        r for r in resolve_map.values()
        if r.get("reference_status_tag") == "unverified_low_indexability"
    ]
    high_risk_weak_metadata = [
        r for r in resolve_map.values()
        if r.get("reference_status_tag") == "high_risk_weak_metadata"
    ]
    externally_corroborated = sorted({
        e.get("ref_number") for e in man.get("entries", [])
        if e.get("identity_status")
        and resolve_map.get(e.get("ref_id"), {}).get("status") != "resolved"
    })
    identifier_errors = [
        r for r in resolve_map.values()
        if (
            str(r.get("reference_status_tag", "")).startswith("identifier_error")
            or r.get("reference_status_tag") == "verified_with_identifier_error"
        )
    ]
    suspected_ratio = (len(suspected) / len(parse["references"])) if parse["references"] else 0.0

    out = {
        "ready_fulltext": ready,
        "gaps": gaps,
        "no_fulltext_exists": no_fulltext,
        "unverified": unverified,
        "unreadable_pdfs": unreadable,
        "network_blocked": network_blocked,
        "manual_parse_adjudication": manual_parse_adjudication,
        "summary": {
            "references": len(parse["references"]),
            # The list also holds sources ready on their abstract alone.
            "ready_fulltext": sum(1 for r in ready if r["tier"] == "fulltext"),
            "ready_abstract": sum(1 for r in ready if r["tier"] == "abstract"),
            "gaps": len(gaps),
            "no_fulltext_exists": len(no_fulltext),
            "unverified": len(unverified),
            "unresolved_network": n_unresolved,
            "manual_no_sources": sum(1 for row in manual_parse_adjudication
                                     if row["subject_type"] == "footnote_note" and row["status"] == "no_sources"),
            "manual_ambiguous": sum(1 for row in manual_parse_adjudication
                                    if row["subject_type"] == "footnote_note" and row["status"] == "ambiguous"),
            "manual_split_sources": sum(1 for row in manual_parse_adjudication
                                        if row.get("action") == "split_sources"),
            "manual_identity_overrides": sum(1 for row in manual_parse_adjudication
                if row["subject_type"] == "reference_identity"
                and row.get("action") == "correct_identity"),
            "unreadable_pdfs": len(unreadable),
            "gaps_with_abstract_available": sum(
                1 for g in gaps if g.get("abstract_status") == "available"
            ),
            "gaps_with_abstract_absent": sum(
                1 for g in gaps if g.get("abstract_status") == "absent"
            ),
            "ready_paywalled_abstract_fallbacks": (
                sum(1 for r in ready if r.get("ceiling") == "paywalled_abstract_fallback")
                + sum(1 for g in gaps
                      if g.get("oa_status") == "paywalled"
                      and g.get("abstract_status") == "available")
            ),
            "fabrication_warnings": sum(1 for g in gaps if g["fabrication_warning"]),
            "suspected_fabricated": len(suspected),
            "suspected_fabricated_ratio": round(suspected_ratio, 4),
            "fabrication_risk_band": _risk_band(suspected_ratio),
            "unverified_low_indexability": len(low_index),
            "high_risk_weak_metadata": len(high_risk_weak_metadata),
            "externally_corroborated_outside_resolve": len(externally_corroborated),
            "externally_corroborated_outside_resolve_numbers": externally_corroborated,
            "identifier_errors": len(identifier_errors),
            "provisional_gaps": sum(1 for g in gaps if g.get("provisional")),
            "preprint_only_fulltext": (
                sum(1 for r in ready if r.get("content_version") in sources.NON_RECORD_VERSIONS)
                + sum(1 for g in gaps if g.get("has_preprint_fulltext"))
            ),
            "accuracy": accuracy,
            "min_tier": min_tier,
            "chase_fulltext": chase_fulltext,
            "provisional_on_unknown": provisional_on_unknown,
            "network_blocked": network_blocked,
        },
    }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument(
        "--accuracy", required=True, choices=sorted(ACCURACY),
        help="Phase 0 accuracy grade; sets the floor tier and full-text policy.",
    )
    args = ap.parse_args()

    out = build_gap_report(args.run, accuracy=args.accuracy)
    print(json.dumps(out["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
