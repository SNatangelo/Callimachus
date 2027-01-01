#!/usr/bin/env python3
# core/infra/db/resolve/fulltext_links.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed persistence for resolve full-text link sets."""

from __future__ import annotations

import math
import sqlite3
from typing import Any

from ..value_contracts import _require_dense_ordinals, _sanitize_json_value

JsonDict = dict[str, Any]

_LINK_KEYS = {"url", "availability", "site", "content_type", "content_version", "intended_application", "discovered_via", "provenance", "identity_context", "identity_contexts", "identity_context_conflict"}
_CONTEXT_KEYS = {
    "title", "authors", "year", "identifiers", "provider", "provider_record_id",
    "first_author", "source_confidence", "canonical_host", "canonical_url",
    "landing_page_url", "expected_document_title", "official",
    "official_document_relation",
}


def _validate_resolve_fulltext_payload(payload: JsonDict) -> tuple[str, dict[str, tuple[bool, list[dict[str, Any]]]]]:
    state = payload.get("fulltext_exists")
    if state is True: stored = "true"
    elif state is False: stored = "false"
    elif state is None: stored = "null"
    elif state == "unknown": stored = "unknown"
    else: raise ValueError("fulltext_exists must be true, false, or unknown")
    result = {}
    for role, key in (("primary", "fulltext_links"), ("auxiliary", "auxiliary_fulltext_links")):
        value = payload.get(key)
        if value is None:
            result[role] = (True, [])
            continue
        if not isinstance(value, list): raise ValueError(f"{key} must be null or a list")
        normalized = []
        urls = set()
        for link in value:
            if not isinstance(link, dict) or set(link) - _LINK_KEYS: raise ValueError(f"{key} has unknown or invalid link fields")
            # Normalize text before writing each value into its typed relation.
            link = _sanitize_json_value(link)
            if not isinstance(link.get("url"), str) or not link["url"].strip() or link["url"] in urls: raise ValueError(f"{key} URL is invalid or duplicated")
            urls.add(link["url"])
            for name in ("availability", "site", "content_type", "content_version", "intended_application", "discovered_via"):
                if name in link and link[name] is not None and not isinstance(link[name], str): raise ValueError(f"{key}.{name} must be text")
            if "identity_context_conflict" in link and not isinstance(link["identity_context_conflict"], bool): raise ValueError(f"{key}.identity_context_conflict must be boolean")
            provenance = link.get("provenance", [])
            if not isinstance(provenance, list) or any(not isinstance(v, str) or not v for v in provenance): raise ValueError(f"{key}.provenance is invalid")
            if "identity_context" in link and not isinstance(link["identity_context"], dict):
                raise ValueError(f"{key}.identity_context is invalid")
            if "identity_contexts" in link and not isinstance(link["identity_contexts"], list):
                raise ValueError(f"{key}.identity_contexts is invalid")
            contexts = ([link["identity_context"]] if "identity_context" in link else []) + link.get("identity_contexts", [])
            if any(not isinstance(c, dict) or set(c) - _CONTEXT_KEYS for c in contexts): raise ValueError(f"{key}.identity context is invalid")
            for context in contexts:
                if "authors" in context and (not isinstance(context["authors"], list) or any(not isinstance(a, str) or not a for a in context["authors"])): raise ValueError(f"{key}.authors is invalid")
                if "identifiers" in context and (not isinstance(context["identifiers"], dict) or any(not isinstance(k, str) or not isinstance(v, str) or not k or not v for k,v in context["identifiers"].items())): raise ValueError(f"{key}.identifiers is invalid")
                for name in (
                    "title", "provider", "provider_record_id", "first_author",
                    "canonical_url", "landing_page_url", "expected_document_title",
                    "official_document_relation",
                ):
                    if name in context and context[name] is not None and not isinstance(context[name], str): raise ValueError(f"{key}.{name} is invalid")
                if "year" in context and context["year"] is not None and (isinstance(context["year"], bool) or not isinstance(context["year"], (int, str))): raise ValueError(f"{key}.year is invalid")
                if "source_confidence" in context and context["source_confidence"] is not None and (isinstance(context["source_confidence"], bool) or not isinstance(context["source_confidence"], (int,float)) or not math.isfinite(context["source_confidence"])): raise ValueError(f"{key}.source_confidence is invalid")
                if "canonical_host" in context and not isinstance(context["canonical_host"], bool): raise ValueError(f"{key}.canonical_host is invalid")
                if "official" in context and not isinstance(context["official"], bool): raise ValueError(f"{key}.official is invalid")
            normalized.append(dict(link))
        result[role] = (False, normalized)
    return stored, result


def _replace_resolve_fulltext_links(conn: sqlite3.Connection, ref_id: str, link_sets: dict[str, tuple[bool, list[dict[str, Any]]]]) -> None:
    for table in ("resolve_fulltext_link_context_identifiers", "resolve_fulltext_link_context_authors", "resolve_fulltext_link_contexts", "resolve_fulltext_link_provenance", "resolve_fulltext_links", "resolve_fulltext_link_sets"):
        conn.execute(f"DELETE FROM {table} WHERE ref_id = ?", (ref_id,))
    for role, (is_null, links) in link_sets.items():
        conn.execute("INSERT INTO resolve_fulltext_link_sets VALUES(?,?,?)", (ref_id, role, int(is_null)))
        for order, link in enumerate(links):
            conn.execute(
                """INSERT INTO resolve_fulltext_links(
                  ref_id,role,link_order,url,availability,availability_present,
                  site,site_present,content_type,content_type_present,
                  content_version,content_version_present,intended_application,
                  intended_application_present,discovered_via,discovered_via_present,
                  identity_context_conflict,provenance_present,
                  identity_context_present,identity_contexts_present
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    ref_id, role, order, link["url"], link.get("availability"),
                    int("availability" in link), link.get("site"), int("site" in link),
                    link.get("content_type"), int("content_type" in link),
                    link.get("content_version"), int("content_version" in link),
                    link.get("intended_application"), int("intended_application" in link),
                    link.get("discovered_via"), int("discovered_via" in link),
                    None if "identity_context_conflict" not in link else int(link["identity_context_conflict"]),
                    int("provenance" in link), int("identity_context" in link),
                    int("identity_contexts" in link),
                ),
            )
            for po, value in enumerate(link.get("provenance", [])):
                conn.execute("INSERT INTO resolve_fulltext_link_provenance VALUES(?,?,?,?,?)", (ref_id,role,order,po,value))
            families = (("primary", [link["identity_context"]] if "identity_context" in link else []), ("accumulated", list(link.get("identity_contexts", []))))
            for family, contexts in families:
              for co, context in enumerate(contexts):
                year = context.get("year")
                year_kind = (
                    "absent" if "year" not in context else
                    "null" if year is None else
                    "integer" if isinstance(year, int) and not isinstance(year, bool) else
                    "text"
                )
                conn.execute(
                    """INSERT INTO resolve_fulltext_link_contexts(
                      ref_id,role,link_order,context_kind,context_order,
                      title,title_present,year_kind,year_integer,year_text,
            provider,provider_present,provider_record_id,
            provider_record_id_present,first_author,first_author_present,
            source_confidence,source_confidence_present,canonical_host,
            canonical_host_present,canonical_url,canonical_url_present,
            landing_page_url,landing_page_url_present,
            expected_document_title,expected_document_title_present,
            official,official_present,
            official_document_relation,official_document_relation_present,
            authors_present,identifiers_present
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        ref_id, role, order, family, co, context.get("title"),
                        int("title" in context), year_kind,
                        year if year_kind == "integer" else None,
                        year if year_kind == "text" else None,
            context.get("provider"), int("provider" in context),
            context.get("provider_record_id"), int("provider_record_id" in context),
            context.get("first_author"), int("first_author" in context),
            context.get("source_confidence"), int("source_confidence" in context),
            None if "canonical_host" not in context else int(context["canonical_host"]),
            int("canonical_host" in context),
            context.get("canonical_url"), int("canonical_url" in context),
            context.get("landing_page_url"), int("landing_page_url" in context),
            context.get("expected_document_title"), int("expected_document_title" in context),
            None if "official" not in context else int(context["official"]),
            int("official" in context), context.get("official_document_relation"),
            int("official_document_relation" in context), int("authors" in context),
                        int("identifiers" in context),
                    ),
                )
                for ao, author in enumerate(context.get("authors", [])): conn.execute("INSERT INTO resolve_fulltext_link_context_authors VALUES(?,?,?,?,?,?,?)", (ref_id,role,order,family,co,ao,author))
                for kind, value in context.get("identifiers", {}).items(): conn.execute("INSERT INTO resolve_fulltext_link_context_identifiers VALUES(?,?,?,?,?,?,?)", (ref_id,role,order,family,co,kind,value))


def _read_resolve_fulltext_links(conn: sqlite3.Connection, ref_id: str) -> tuple[Any, Any]:
    output = []
    for role in ("primary", "auxiliary"):
        marker = conn.execute("SELECT is_null FROM resolve_fulltext_link_sets WHERE ref_id=? AND role=?", (ref_id,role)).fetchone()
        if marker is None: raise RuntimeError("typed resolve fulltext link set is missing")
        link_rows = list(conn.execute("SELECT * FROM resolve_fulltext_links WHERE ref_id=? AND role=? ORDER BY link_order", (ref_id,role)))
        if marker["is_null"]:
            if link_rows: raise RuntimeError("null typed resolve link set has children")
            output.append(None); continue
        _require_dense_ordinals(link_rows, "link_order", "typed resolve links")
        links=[]
        for row in link_rows:
            link={"url":row["url"]}
            for key in ("availability","site","content_type","content_version","intended_application","discovered_via"):
                present = bool(row[f"{key}_present"])
                if not present and row[key] is not None:
                    raise RuntimeError("typed resolve link scalar presence is inconsistent")
                if present: link[key]=row[key]
            if row["identity_context_conflict"] is not None: link["identity_context_conflict"]=bool(row["identity_context_conflict"])
            provenance=[r["value"] for r in conn.execute("SELECT value FROM resolve_fulltext_link_provenance WHERE ref_id=? AND role=? AND link_order=? ORDER BY provenance_order", (ref_id,role,row["link_order"]))]
            _require_dense_ordinals(list(conn.execute("SELECT provenance_order FROM resolve_fulltext_link_provenance WHERE ref_id=? AND role=? AND link_order=? ORDER BY provenance_order", (ref_id,role,row["link_order"]))), "provenance_order", "typed resolve provenance")
            if not row["provenance_present"] and provenance: raise RuntimeError("typed resolve provenance is unexpected")
            if row["provenance_present"]: link["provenance"] = provenance
            families={"primary":[],"accumulated":[]}
            for ctx in conn.execute("SELECT * FROM resolve_fulltext_link_contexts WHERE ref_id=? AND role=? AND link_order=? ORDER BY context_kind,context_order", (ref_id,role,row["link_order"])):
                c={};
                for k in (
                    "title", "provider", "provider_record_id", "first_author",
                    "source_confidence", "canonical_url", "landing_page_url",
                    "expected_document_title", "official_document_relation",
                ):
                    present = bool(ctx[f"{k}_present"])
                    if not present and ctx[k] is not None:
                        raise RuntimeError("typed resolve context scalar presence is inconsistent")
                    if present: c[k]=ctx[k]
                year_kind = ctx["year_kind"]
                if year_kind == "null": c["year"] = None
                elif year_kind == "integer": c["year"] = ctx["year_integer"]
                elif year_kind == "text": c["year"] = ctx["year_text"]
                elif year_kind != "absent": raise RuntimeError("typed resolve context year kind is invalid")
                author_rows=list(conn.execute("SELECT author_order,author FROM resolve_fulltext_link_context_authors WHERE ref_id=? AND role=? AND link_order=? AND context_kind=? AND context_order=? ORDER BY author_order",(ref_id,role,row["link_order"],ctx["context_kind"],ctx["context_order"]))); _require_dense_ordinals(author_rows,"author_order","typed resolve authors"); authors=[r["author"] for r in author_rows]; identifiers={r["identifier_type"]:r["identifier_value"] for r in conn.execute("SELECT identifier_type,identifier_value FROM resolve_fulltext_link_context_identifiers WHERE ref_id=? AND role=? AND link_order=? AND context_kind=? AND context_order=? ORDER BY identifier_type",(ref_id,role,row["link_order"],ctx["context_kind"],ctx["context_order"]))};
                if ctx["authors_present"]: c["authors"] = authors
                if ctx["identifiers_present"]: c["identifiers"] = identifiers
                if not ctx["authors_present"] and authors: raise RuntimeError("typed resolve authors are unexpected")
                if not ctx["identifiers_present"] and identifiers: raise RuntimeError("typed resolve identifiers are unexpected")
                canonical_present = bool(ctx["canonical_host_present"])
                if canonical_present != (ctx["canonical_host"] is not None):
                    raise RuntimeError("typed resolve canonical-host presence is inconsistent")
                if canonical_present:c["canonical_host"]=bool(ctx["canonical_host"])
                official_present = bool(ctx["official_present"])
                if official_present != (ctx["official"] is not None):
                    raise RuntimeError("typed resolve official presence inconsistent")
                if official_present:
                    c["official"] = bool(ctx["official"])
                families[ctx["context_kind"]].append(c)
            for family in families:
                _require_dense_ordinals(list(conn.execute("SELECT context_order FROM resolve_fulltext_link_contexts WHERE ref_id=? AND role=? AND link_order=? AND context_kind=? ORDER BY context_order", (ref_id,role,row["link_order"],family))), "context_order", "typed resolve contexts")
            expected_primary = 1 if row["identity_context_present"] else 0
            if len(families["primary"]) != expected_primary: raise RuntimeError("typed resolve primary context presence is inconsistent")
            if not row["identity_contexts_present"] and families["accumulated"]: raise RuntimeError("typed resolve accumulated context is unexpected")
            if row["identity_context_present"]: link["identity_context"]=families["primary"][0]
            if row["identity_contexts_present"]: link["identity_contexts"]=families["accumulated"]
            links.append(link)
        output.append(links)
    _validate_resolve_fulltext_payload({
        "fulltext_exists": "unknown",
        "fulltext_links": output[0],
        "auxiliary_fulltext_links": output[1],
    })
    return tuple(output)
