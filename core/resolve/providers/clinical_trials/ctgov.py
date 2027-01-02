#!/usr/bin/env python3
# core/resolve/providers/clinical_trials/ctgov.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""ClinicalTrials.gov sub-provider (NCT ids) via the v2 REST API."""

from __future__ import annotations

import json
import re
import urllib.error

from ._ids import NoSuchTrial, find_ids as _find_ids

REGISTRY = "ClinicalTrials.gov"
_ID_RE = re.compile(r"\bNCT\d{8}\b", re.IGNORECASE)
_API = "https://clinicaltrials.gov/api/v2/studies/{}?fields=protocolSection"


def find_ids(text: str) -> list[str]:
    return _find_ids(text, _ID_RE)


def fetch(trial_id: str) -> dict | None:
    from core.resolve import service as resolve_mod

    try:
        status, body = resolve_mod._get(_API.format(trial_id), accept="application/json")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:  # "NCT number ... not found": an answer, not an outage
            raise NoSuchTrial(trial_id) from exc
        raise
    if status != 200:
        return None
    section = (json.loads(body) or {}).get("protocolSection") or {}
    ident = section.get("identificationModule") or {}
    desc = section.get("descriptionModule") or {}
    title = ident.get("officialTitle") or ident.get("briefTitle")
    if not title:
        return None
    summary = " ".join(
        part for part in (desc.get("briefSummary"), desc.get("detailedDescription")) if part
    ).strip()
    nct = str(ident.get("nctId") or "").strip().upper()
    # Identity guard: the record is the cited trial, under its current id or
    # an obsolete id the registry merged into it.
    aliases = ident.get("nctIdAliases") if isinstance(ident.get("nctIdAliases"), list) else []
    known = {nct} | {str(alias).strip().upper() for alias in aliases if isinstance(alias, str)}
    if not nct or trial_id.upper() not in known:
        return None
    return {
        "trial_id": nct,
        "registry": REGISTRY,
        "title": title,
        "titles": [t for t in (ident.get("officialTitle"), ident.get("briefTitle")) if t],
        "status": (section.get("statusModule") or {}).get("overallStatus"),
        "summary": summary,
        "url": f"https://clinicaltrials.gov/study/{nct}",
    }
