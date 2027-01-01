#!/usr/bin/env python3
# core/resolve/providers/openalex.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""OpenAlex resolver + fetch provider."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse

try:
    from .. import sources as _sources
    from ..evidence.title_records import normalize_title_aliases
    from ._article_search import supports_article_search as supports
    from ._batch_binding import BatchBinding
    from ._batch_diagnostics import with_batch_note
    from ._openalex.title_search import records_for_title
    from ._openalex.work_result import (
        NAME,
        _canonical_openalex_work_id,
        _filter_safe,
        _fulltext_links,
        _hosted_pdf_id,
        _hosted_pdf_url,
        _is_openalex_hosted_content_url,
        _reconstruct_abstract,
        _result_from_records,
    )
except ImportError:
    from resolve import sources as _sources
    from resolve.evidence.title_records import normalize_title_aliases
    from resolve.providers._article_search import supports_article_search as supports
    from resolve.providers._batch_binding import BatchBinding
    from resolve.providers._batch_diagnostics import with_batch_note
    from resolve.providers._openalex.title_search import records_for_title
    from resolve.providers._openalex.work_result import (
        NAME,
        _canonical_openalex_work_id,
        _filter_safe,
        _fulltext_links,
        _hosted_pdf_id,
        _hosted_pdf_url,
        _is_openalex_hosted_content_url,
        _reconstruct_abstract,
        _result_from_records,
    )
from ..word_lists import record_list


CREDENTIAL_SPECS = ({
    "provider": "openalex",
    "env_name": "OPENALEX_API_KEY",
    "channels": ("resolve", "fetch"),
    "label": "OpenAlex",
},)
RESOLVE_NAME = "openalex_search"


def _raise_identifier_repair_cooldown(exc: BaseException, resolve_mod) -> None:
    """Propagate only pre-send cooldowns from the explicit repair capability."""
    http = resolve_mod._http
    if isinstance(exc, http.ProviderCooldownDeferred):
        raise exc
    if isinstance(exc, http._host_limiter.HostCooldownExceeded):
        raise http.ProviderCooldownDeferred(
            not_before=resolve_mod.time.monotonic() + exc.wait_seconds,
            provider=RESOLVE_NAME,
            physical_429_count=getattr(exc, "physical_429_count", 0),
            physical_429_tokens=getattr(exc, "physical_429_tokens", ()),
        ) from exc


MANIFEST = {
    "origin": "openalex",
    "weak_abstract_origin": True,
}
OPENALEX_WORKS_URL = "https://api.openalex.org/works"
_IDSIA_MIRROR_BASE = "https://sferics.idsia.ch/pub/juergen/"
_IDSIA_ALIAS_MAP = {
    record["file"]: record["copy"] for record in record_list("curated_records", "idsia_moved_files", ("file", "copy"))}
MAX_CANDIDATE_ITEMS = 4
_BATCH_ENV = "CITATION_VERIFIER_OPENALEX_BATCH"
_BATCH_LOCAL = threading.local()
_BATCH_SELECT = (
    "id,doi,title,publication_year,authorships,abstract_inverted_index,"
    "open_access,best_oa_location,primary_location,locations,has_fulltext,"
    "has_content,content_urls,is_retracted"
)
_FETCH_WORK_FIELDS = (
    "id", "doi", "title", "publication_year", "open_access",
    "best_oa_location", "primary_location", "locations", "has_fulltext",
    "has_content", "content_urls",
)


def batch_enabled(environ: dict[str, str] | None = None) -> bool:
    """Whether the experimental, run-scoped DOI batch accelerator is enabled."""
    env = environ or os.environ
    return str(env.get(_BATCH_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


class _BatchEntry:
    def __init__(self, doi: str, ref_id: str | None = None):
        self.doi = doi
        self.ref_ids = [ref_id] if ref_id else []
        self.mapped_ref_ids: set[str] = set()
        self.ready = threading.Event()
        self.claimed = False


class OpenAlexBatchSession:
    """Coalesce concurrent declared-DOI lookups within one resolve phase.

    This is deliberately an internal accelerator.  A batch miss or an unusable
    response is indistinguishable from no accelerator: the caller resumes the
    established scalar OpenAlex title search.
    """

    def __init__(self, *, coalesce_delay: float = 0.01, sleep_fn=time.sleep):
        self._coalesce_delay = max(0.0, float(coalesce_delay))
        self._sleep = sleep_fn
        self._lock = threading.Lock()
        self._pending: dict[str, _BatchEntry] = {}
        self._completed: dict[str, tuple[dict | None, str]] = {}
        self._operation_ids: dict[str, str | None] = {}
        self._normalize_doi = None
        self._dispatching = False
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for doi, entry in self._pending.items():
                self._completed.setdefault(doi, (None, "unavailable"))
                entry.ready.set()

    def prime_many(
        self,
        items,
        *,
        get_fn,
        normalize_doi,
        email=None,
        environ=None,
    ) -> None:
        """Populate this phase's declared DOI cache in supplied order.

        This is deliberately transport-only: callers still perform their normal
        provider discovery and admission checks against the cached record.
        """
        with self._lock:
            if self._closed:
                return
            self._normalize_doi = normalize_doi
            for ref_id, doi in items:
                normalized = normalize_doi(doi)
                if not normalized:
                    continue
                key = normalized.lower()
                entry = self._pending.get(key)
                if entry is None:
                    entry = _BatchEntry(key, ref_id)
                    self._pending[key] = entry
                elif ref_id and ref_id not in entry.ref_ids:
                    entry.ref_ids.append(ref_id)
            if not self._pending or self._dispatching:
                return
            self._dispatching = True
        self._dispatch(
            get_fn=get_fn,
            normalize_doi=normalize_doi,
            email=email,
            environ=environ,
        )

    def lookup(
        self,
        doi: str,
        *,
        get_fn,
        normalize_doi,
        email=None,
        environ=None,
        ref_id: str | None = None,
    ) -> tuple[dict | None, str | None]:
        """Return ``(record, outcome)`` without assigning resolver semantics.

        Outcomes are ``matched``, ``omitted``, and ``unavailable``.  A missing
        declared DOI has no batch outcome at all, so callers retain the scalar
        title-search behaviour without an accelerator diagnostic.
        """
        with self._lock:
            self._normalize_doi = normalize_doi
        normalized = normalize_doi(doi)
        if not normalized:
            return None, None
        key = normalized.lower()
        completed = None
        operation_id = None
        with self._lock:
            if self._closed:
                return None, "unavailable"
            entry = self._pending.get(key)
            if key in self._completed:
                completed = self._completed[key]
                operation_id = self._operation_ids.get(key)
            if completed is None:
                if entry is None:
                    entry = _BatchEntry(key, ref_id)
                    self._pending[key] = entry
                elif ref_id and ref_id not in entry.ref_ids:
                    entry.ref_ids.append(ref_id)
                leader = not self._dispatching
                if leader:
                    self._dispatching = True
        if completed is not None:
            self._append_ref_mapping_once(entry, operation_id, ref_id)
            return completed
        if leader:
            self._dispatch(
                get_fn=get_fn,
                normalize_doi=normalize_doi,
                email=email,
                environ=environ,
            )
        entry.ready.wait()
        with self._lock:
            completed = self._completed.get(key, (None, "unavailable"))
            operation_id = self._operation_ids.get(key)
        self._append_ref_mapping_once(entry, operation_id, ref_id)
        return completed

    def _append_ref_mapping_once(self, entry, operation_id, ref_id) -> None:
        from core.resolve import transport_telemetry

        transport_telemetry.append_ref_mapping_once(
            self._lock, entry.mapped_ref_ids, operation_id, ref_id,
        )

    def _dispatch(self, *, get_fn, normalize_doi, email, environ) -> None:
        # A short wait collects simultaneous phase workers.  It is injectable
        # for deterministic tests; serial callers still become the leader.
        try:
            while True:
                if self._coalesce_delay:
                    self._sleep(self._coalesce_delay)
                with self._lock:
                    if self._closed:
                        self._dispatching = False
                        return
                    entries = [
                        entry
                        for entry in self._pending.values()
                        if not entry.claimed
                    ]
                    for entry in entries:
                        entry.claimed = True
                    if not entries:
                        self._dispatching = False
                        return
                for offset in range(0, len(entries), 100):
                    chunk = entries[offset:offset + 100]
                    from core.resolve import transport_telemetry

                    # Consumers may join an already-claimed DOI while its request is
                    # in flight. Snapshot the mutable reference-ID lists under the
                    # session lock;
                    # later consumers add their mapping after the operation completes.
                    with self._lock:
                        ref_ids = [
                            ref_id for entry in chunk for ref_id in entry.ref_ids
                        ]
                        for entry in chunk:
                            entry.mapped_ref_ids.update(entry.ref_ids)
                    operation_id = None
                    if ref_ids:
                        with transport_telemetry.operation(
                            provider="openalex",
                            operation="doi_lookup",
                            mode="batch",
                            ref_ids=ref_ids,
                            item_count=len(chunk),
                            chunk_index=offset // 100,
                        ) as operation_id:
                            records = self._fetch_chunk(
                                [entry.doi for entry in chunk],
                                get_fn=get_fn,
                                normalize_doi=normalize_doi,
                                email=email,
                                environ=environ,
                            )
                    else:
                        records = self._fetch_chunk(
                            [entry.doi for entry in chunk],
                            get_fn=get_fn,
                            normalize_doi=normalize_doi,
                            email=email,
                            environ=environ,
                        )
                    with self._lock:
                        if self._closed:
                            # close() already published unavailable before
                            # waking waiters; never replace that outcome.
                            continue
                        for entry in chunk:
                            self._operation_ids[entry.doi] = operation_id
                            # None deliberately falls through to scalar discovery.
                            if records is None:
                                self._completed[entry.doi] = (None, "unavailable")
                            elif entry.doi in records:
                                self._completed[entry.doi] = (records[entry.doi], "matched")
                            else:
                                self._completed[entry.doi] = (None, "omitted")
                            entry.ready.set()
        except Exception:
            # An accelerator failure must be observationally equivalent to no
            # accelerator.  In particular, no worker can be stranded behind a
            # claimed entry if response validation itself raises unexpectedly.
            with self._lock:
                for doi, entry in self._pending.items():
                    self._completed.setdefault(doi, (None, "unavailable"))
                    entry.ready.set()
                self._dispatching = False

    def predecessor_operation_id(self, doi: str | None) -> str | None:
        return self._operation_ids.get(str(doi or "").lower())

    def matched_record(self, doi: str | None) -> dict | None:
        """Return one completed exact DOI batch match for Fetch runtime reuse."""
        with self._lock:
            normalize_doi = self._normalize_doi
        if not callable(normalize_doi):
            return None
        try:
            normalized = normalize_doi(doi)
        except Exception:
            return None
        if not normalized:
            return None
        with self._lock:
            record, outcome = self._completed.get(normalized.lower(), (None, None))
        return dict(record) if outcome == "matched" and isinstance(record, dict) else None

    @staticmethod
    def _fetch_chunk(
        dois, *, get_fn, normalize_doi, email, environ
    ) -> dict[str, dict] | None:
        params = {
            "filter": "doi:" + "|".join(f"https://doi.org/{doi}" for doi in dois),
            "per_page": str(len(dois)),
            "select": _BATCH_SELECT,
        }
        if email:
            params["mailto"] = email
        api_key = _api_key(environ)
        if api_key:
            params["api_key"] = api_key
        try:
            query = urllib.parse.urlencode(params)
            _status, body = get_fn(f"{OPENALEX_WORKS_URL}?{query}")
            data = json.loads(body)
            results = data.get("results") if isinstance(data, dict) else None
            if not isinstance(results, list):
                return None
        except Exception:
            return None
        out = {}
        for record in results:
            if not isinstance(record, dict):
                return None
            returned = normalize_doi(record.get("doi"))
            if not returned:
                return None
            returned_key = returned.lower()
            if returned_key in dois:
                out[returned_key] = record
        return out


def new_batch_session(*, coalesce_delay: float = 0.01, sleep_fn=time.sleep) -> OpenAlexBatchSession:
    return OpenAlexBatchSession(coalesce_delay=coalesce_delay, sleep_fn=sleep_fn)


def bind_batch_session(session):
    return BatchBinding(session, _BATCH_LOCAL)


def _api_key(environ: dict[str, str] | None = None) -> str | None:
    env = os.environ if environ is None else environ
    value = str(env.get("OPENALEX_API_KEY") or "").strip()
    return value or None


def owns_request_url(candidate: dict) -> bool:
    """Claim the hosted-content origin independent of persisted identity context."""
    return _is_openalex_hosted_content_url(
        candidate.get("url") if isinstance(candidate, dict) else None
    )


def request_headers(
    candidate: dict, environ: dict[str, str] | None = None
) -> dict[str, str] | None:
    """Bind a key only to a canonical hosted PDF with its matching Work context."""
    url = candidate.get("url") if isinstance(candidate, dict) else None
    if not _is_openalex_hosted_content_url(url):
        return None
    work_number = _hosted_pdf_id(url)
    context = candidate.get("identity_context")
    if (
        not work_number
        or not isinstance(context, dict)
        or context.get("provider") != NAME
    ):
        return {}
    context_id = _canonical_openalex_work_id(context.get("provider_record_id"))
    identifiers = context.get("identifiers")
    identifier_id = (
        _canonical_openalex_work_id(identifiers.get("openalex_id"))
        if isinstance(identifiers, dict)
        else None
    )
    if (
        context_id != work_number
        or identifier_id != context_id
    ):
        return {}
    api_key = _api_key(environ)
    if not api_key:
        return {}
    return {"Authorization": f"Bearer {api_key}"}


def enabled(*, email=None, environ=None, **kwargs) -> bool:
    return bool((email or "").strip()) or bool(_api_key(environ))


def disabled_reason(*, email=None, environ=None, **kwargs) -> str | None:
    if (email or "").strip() or _api_key(environ):
        return None
    return "missing contact email or API key"


def query_json(params: dict[str, str], *, get_fn, environ: dict[str, str] | None = None) -> dict | None:
    api_key = _api_key(environ)
    if api_key and "api_key" not in params:
        params["api_key"] = api_key
    query = urllib.parse.urlencode(params)
    url = f"{OPENALEX_WORKS_URL}?{query}"
    try:
        _status, body = get_fn(
            url, accept="application/json", profile="api"
        )
        return json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        return None


def work(
    ref: dict,
    *,
    get_fn,
    normalize_doi,
    email: str | None = None,
    environ: dict[str, str] | None = None,
) -> dict | None:
    doi = normalize_doi(ref.get("doi"))
    if not doi:
        return None
    lookup = getattr(get_fn, "provider_record_lookup", None)
    if callable(lookup):
        try:
            cached = lookup(doi)
        except Exception:
            cached = None
        cached_doi = normalize_doi(cached.get("doi")) if isinstance(cached, dict) else None
        if cached_doi and str(cached_doi).casefold() == str(doi).casefold():
            # Project the richer Resolve record onto the established scalar
            # Fetch response shape so reuse cannot strengthen identity context.
            return {key: cached[key] for key in _FETCH_WORK_FIELDS if key in cached}
    params = {
        "filter": f"doi:{doi}",
        "per_page": "1",
        "select": ",".join(_FETCH_WORK_FIELDS),
    }
    if email:
        params["mailto"] = email
    api_key = _api_key(environ)
    if api_key:
        params["api_key"] = api_key
    data = query_json(params, get_fn=get_fn, environ=environ)
    if not isinstance(data, dict):
        return None
    results = data.get("results") or []
    if not results:
        return None
    candidate = results[0]
    return candidate if isinstance(candidate, dict) else None


def raw_source_pdf_url(raw_source_name: str | None) -> str | None:
    if not raw_source_name:
        return None
    text = str(raw_source_name).strip()
    if not text:
        return None
    parsed = urllib.parse.urlparse(text)
    basename = (parsed.path or "").rsplit("/", 1)[-1].strip()
    if not basename:
        return None
    basename_lower = basename.lower()
    host = (parsed.netloc or "").lower()
    if basename_lower.endswith(".pdf") and "idsia" in host:
        return urllib.parse.urljoin(_IDSIA_MIRROR_BASE, basename)
    mapped = _IDSIA_ALIAS_MAP.get(basename_lower)
    if mapped and ("idsia" in host or "brauer" in host):
        return urllib.parse.urljoin(_IDSIA_MIRROR_BASE, mapped)
    return None


def pdf_url_from_doi(
    doi: str | None,
    *,
    get_fn,
    email: str | None = None,
    environ: dict[str, str] | None = None,
    **kwargs,
) -> str | None:
    doi_text = str(doi or "").strip()
    if not doi_text:
        return None
    hit = work(
        {"doi": doi_text},
        get_fn=get_fn,
        normalize_doi=lambda value: value,
        email=email,
        environ=environ,
    )
    if not hit:
        return None
    for item in candidate_items(
        {"doi": doi_text},
        get_fn=get_fn,
        normalize_doi=lambda value: value,
        kind_from_url=lambda url: "pdf" if str(url or "").lower().endswith(".pdf") else "landing",
        email=email,
        environ=environ,
    ):
        if item.get("kind") == "pdf" and item.get("url"):
            return item["url"]
    return None


def landing_to_pdf(
    url: str | None,
    **kwargs,
) -> str | None:
    return raw_source_pdf_url(url)


def _official_arxiv_id(url: str | None) -> str | None:
    """Return an arXiv identifier only from an official arxiv.org route."""
    parsed = urllib.parse.urlsplit(str(url or ""))
    if parsed.scheme not in {"http", "https"} or parsed.hostname != "arxiv.org":
        return None
    match = re.fullmatch(
        r"/(?:abs|pdf|html)/((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})(?:v\d+)?)(?:\.pdf)?/?",
        urllib.parse.unquote(parsed.path),
        flags=re.IGNORECASE,
    )
    return match.group(1) if match else None


def enrich(ref: dict) -> dict | None:
    from core.resolve import service as resolve_mod

    doi = (ref.get("doi") or "").strip()
    if not doi:
        return None

    def result_from_record(rec: dict) -> dict:
        fl_links = _fulltext_links(resolve_mod, rec, include_doi=True)
        result = {
            "status": "resolved",
            "via": "openalex",
            "matched_title": rec.get("title"),
            "abstract": _reconstruct_abstract(resolve_mod, rec.get("abstract_inverted_index")),
            "fulltext_links": fl_links,
            "reason": None,
        }
        requested_doi = resolve_mod._normalize_doi_value(ref.get("doi"))
        returned_doi = resolve_mod._normalize_doi_value(rec.get("doi"))
        if (
            rec.get("is_retracted") is True and requested_doi and returned_doi
            and requested_doi.casefold() == returned_doi.casefold()
        ):
            # Positive-only: OpenAlex's flag can lag, so False is no evidence.
            result["retracted"] = True
            result["doi"] = returned_doi
        record_id = rec.get("id")
        title = rec.get("title")
        comparison_title_key = resolve_mod._title_key(ref.get("title"))
        if (
            requested_doi and returned_doi
            and requested_doi.casefold() == returned_doi.casefold()
            and isinstance(record_id, str) and record_id.strip()
            and comparison_title_key
        ):
            if (
                isinstance(title, str) and title.strip()
                and resolve_mod._title_key(title) != comparison_title_key
            ):
                result["identifiers"] = {
                    "doi": returned_doi,
                    "openalex_id": record_id.strip(),
                }
                result["matched_title_aliases"] = normalize_title_aliases([{
                    "title": title.strip(),
                    "provider": "openalex",
                    "provider_record_id": record_id.strip(),
                    "identifier": {"scheme": "doi", "value": returned_doi},
                    "source_field": "title",
                }])
        return result

    batch = getattr(_BATCH_LOCAL, "session", None)
    predecessor = None
    if batch is not None and batch_enabled():
        batch_record, batch_outcome = batch.lookup(
            doi,
            get_fn=resolve_mod._get,
            normalize_doi=resolve_mod._normalize_doi_value,
            email=resolve_mod._http._CONTACT_EMAIL,
            ref_id=ref.get("id"),
        )
        if batch_record is not None:
            return result_from_record(batch_record)
        if batch_outcome is not None:
            predecessor = batch.predecessor_operation_id(doi)
    params = {
        "filter": f"doi:{doi}",
        "per_page": "1",
        "select": (
            "id,doi,title,publication_year,abstract_inverted_index,open_access,"
            "best_oa_location,primary_location,locations,has_content,content_urls,"
            "is_retracted"
        ),
    }
    if resolve_mod._http._CONTACT_EMAIL:
        params["mailto"] = resolve_mod._http._CONTACT_EMAIL
    if resolve_mod._OPENALEX_API_KEY:
        params["api_key"] = resolve_mod._OPENALEX_API_KEY
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
    try:
        ref_id = ref.get("id")
        if ref_id:
            from core.resolve import transport_telemetry

            with transport_telemetry.operation(
                provider="openalex",
                operation="doi_lookup",
                mode="scalar",
                ref_ids=[ref_id],
                predecessor_operation_id=predecessor,
            ):
                status, body = resolve_mod._get(url)
        else:
            _status, body = resolve_mod._get(url)
        results = (json.loads(body).get("results") or [])
        if not results:
            return {
                "status": "unverified",
                "via": "openalex",
                "reason": "no match on OpenAlex enrichment",
            }
        rec = results[0] or {}
        return result_from_record(rec)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            return {
                "status": "unresolved",
                "via": "openalex",
                "reason": "rate_limited (HTTP 429) - NOT fabrication",
            }
        return {
            "status": "unresolved",
            "via": "openalex",
            "reason": f"HTTP {exc.code}",
        }
    except Exception as exc:
        return {
            "status": "unresolved",
            "via": "openalex",
            "reason": f"network: {type(exc).__name__}",
        }


def discover(ref: dict) -> dict | None:
    return _discover(ref, identifier_fallback=False)


def supports_identifier_fallback(ref: dict) -> bool:
    return supports(ref)


def discover_identifier_fallback(ref: dict) -> dict | None:
    return _discover(ref, identifier_fallback=True)


def _discover(ref: dict, *, identifier_fallback: bool) -> dict | None:
    from core.resolve import service as resolve_mod

    """Title+author search on OpenAlex - covers journals, arXiv, conference papers, etc."""
    via = RESOLVE_NAME
    title = resolve_mod._article_title_candidate(ref)
    if not title:
        return {
            "status": "unverified",
            "via": via,
            "reason": "no usable title for OpenAlex search",
        }
    batch_note = None

    batch = getattr(_BATCH_LOCAL, "session", None)
    if not identifier_fallback and batch is not None and batch_enabled():
        batch_record, batch_outcome = batch.lookup(
            ref.get("doi"),
            get_fn=resolve_mod._get,
            normalize_doi=resolve_mod._normalize_doi_value,
            email=resolve_mod._http._CONTACT_EMAIL,
            ref_id=ref.get("id"),
        )
        if batch_record is not None:
            batch_note = "OpenAlex batch matched declared DOI"
            return with_batch_note(batch_note, _result_from_records(
                ref, [batch_record], resolve_mod=resolve_mod, via=via,
                year_filter_applied=False, reason="OpenAlex DOI batch match",
                identity_search_complete=None,
            ))
        if batch_outcome == "omitted":
            batch_note = "batch omitted declared DOI; scalar fallback"
        elif batch_outcome == "unavailable":
            batch_note = "batch unavailable; scalar fallback"
    year = ref.get("year")

    def _search_oa(yr: int | None, rows: int) -> tuple[list[dict], bool]:
        """Records in relevance order, and whether they are every match."""
        filters = [f"title.search:{_filter_safe(title[:200])}"]
        if yr is not None:
            filters.append(f"publication_year:{yr}")
        params: dict[str, str] = {
            "filter": ",".join(filters), "per_page": str(rows),
            "select": f"{_BATCH_SELECT},type" if identifier_fallback else _BATCH_SELECT,
        }
        if resolve_mod._http._CONTACT_EMAIL:
            params["mailto"] = resolve_mod._http._CONTACT_EMAIL
        if resolve_mod._OPENALEX_API_KEY:
            params["api_key"] = resolve_mod._OPENALEX_API_KEY
        url = f"{OPENALEX_WORKS_URL}?" + urllib.parse.urlencode(params)
        ref_id = ref.get("id")
        if ref_id:
            from core.resolve import transport_telemetry

            predecessor_doi = resolve_mod._normalize_doi_value(ref.get("doi"))
            predecessor = (
                batch.predecessor_operation_id(predecessor_doi)
                if batch_note
                else None
            )
            with transport_telemetry.operation(
                provider="openalex",
                operation="title_search",
                mode="scalar",
                ref_ids=[ref_id],
                predecessor_operation_id=predecessor,
            ):
                status, body = resolve_mod._get(url)
        else:
            status, body = resolve_mod._get(url)
        payload = json.loads(body)
        results = payload.get("results") if isinstance(payload, dict) else None
        records_valid = isinstance(results, list) and all(
            isinstance(record, dict)
            and isinstance(record.get("title"), str)
            and bool(record["title"].strip())
            for record in results
        )
        if status != 200 or not records_valid:
            raise ValueError("OpenAlex title search response is malformed")
        meta = payload.get("meta")
        count = meta.get("count") if isinstance(meta, dict) else None
        return results, type(count) is int and count <= len(results)

    year_filter_applied = False
    identity_search_complete = True
    for oa_attempt in range(2):
        try:
            results, year_filter_applied, identity_search_complete = records_for_title(
                year, _search_oa,
            )
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                resolve_mod.time.sleep(1.0 * (oa_attempt + 1))
                continue
            return with_batch_note(batch_note, {
                "status": "unresolved", "via": via, "reason": f"HTTP {exc.code}",
            })
        except Exception as exc:
            if identifier_fallback:
                _raise_identifier_repair_cooldown(exc, resolve_mod)
            return with_batch_note(batch_note, {
                "status": "unresolved", "via": via, "reason": f"network: {type(exc).__name__}",
            })
    else:
        return with_batch_note(batch_note, {
            "status": "unresolved", "via": via,
            "reason": "rate_limited (HTTP 429) - NOT fabrication; falling back to arXiv",
        })
    return with_batch_note(batch_note, _result_from_records(
        ref, results, resolve_mod=resolve_mod, via=via,
        year_filter_applied=year_filter_applied, reason="OpenAlex title search match",
        identity_search_complete=identity_search_complete,
        repair_mode=identifier_fallback,
    ))


def candidate_items(
    ref: dict,
    *,
    get_fn,
    normalize_doi,
    kind_from_url,
    email: str | None = None,
    environ: dict[str, str] | None = None,
) -> list[dict]:
    hit = work(
        ref,
        get_fn=get_fn,
        normalize_doi=normalize_doi,
        email=email,
        environ=environ,
    )
    if not hit:
        return []
    seen = set()
    out = []
    record_id = hit.get("id")
    doi = normalize_doi(hit.get("doi") or ref.get("doi"))
    identity_context = {
        "provider": NAME,
        "provider_record_id": record_id,
        "title": hit.get("title"),
        "year": hit.get("publication_year"),
        "identifiers": {
            key: value for key, value in (("doi", doi), ("openalex_id", record_id))
            if value
        },
    }
    identity_context = {key: value for key, value in identity_context.items() if value not in (None, "", {})}

    def add(url: str | None, location: dict | None = None, *, source: str = "location"):
        url = str(url or "").strip()
        if not url or url in seen or len(out) >= MAX_CANDIDATE_ITEMS:
            return
        hosted = _is_openalex_hosted_content_url(url)
        if hosted and _hosted_pdf_url(hit) != url:
            return
        location = location if isinstance(location, dict) else {}
        item_context = dict(identity_context)
        arxiv_id = _official_arxiv_id(url)
        if arxiv_id:
            item_context["identifiers"] = {
                **item_context.get("identifiers", {}), "arxiv_id": arxiv_id,
            }
        out.append({
            "method": NAME,
            "url": url,
            "kind": "pdf" if hosted else kind_from_url(url),
            "content_version": (
                _sources.UNKNOWN_VERSION if hosted else
                _sources.content_version_for(url, location.get("version"))
            ),
            "discovered_via": NAME,
            "discovery_reason": (
                "OpenAlex hosted full-text PDF"
                if hosted else f"OpenAlex location source: {source}"
            ),
            "provenance": [NAME],
            "identity_context": item_context,
            **({"fallback_stage": "oa_alternate"} if source == "location" else {}),
        })
        seen.add(url)

    # open_access.oa_url is OpenAlex's own best-effort OA pick — add it first
    # so it survives the MAX_CANDIDATE_ITEMS cap as the primary candidate,
    # matching pre-fallback-staging behaviour. It carries no fallback_stage,
    # so it stays in the primary queue like the other primary sources.
    open_access = hit.get("open_access")
    if isinstance(open_access, dict):
        add(open_access.get("oa_url"), {}, source="open_access")
    add(_hosted_pdf_url(hit), {}, source="hosted_content")

    locations = []
    for key in ("best_oa_location", "primary_location"):
        loc = hit.get(key)
        if isinstance(loc, dict):
            locations.append((key, loc))
    for loc in hit.get("locations") or []:
        if isinstance(loc, dict):
            locations.append(("location", loc))
    direct_urls = []
    landing_urls = []
    for source, loc in locations:
        # Build the complete direct-PDF slice first. This lets a later
        # location's PDF survive the cap even when an earlier location has a
        # landing page.
        for url in (loc.get("pdf_url"), raw_source_pdf_url(loc.get("raw_source_name"))):
            if url:
                direct_urls.append((url, loc, source))
        if loc.get("landing_page_url"):
            landing_urls.append((loc.get("landing_page_url"), loc, source))
    for url, loc, source in direct_urls + landing_urls:
        add(url, loc, source=source)
    return out
