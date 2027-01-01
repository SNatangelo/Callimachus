# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Thread-bound PubMed and PMC id-converter batch sessions."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from xml.etree import ElementTree as ET
from core.resolve.providers._batch_binding import BatchBinding

from .constants import _PMC_IDCONV_URL, _PUBMED_EFETCH_URL
from .pubmed_xml import _article_pmid, _pubmed_batch_metadata_from_article, _xml_local_name
from .records import _normalize_pmcid


_PUBMED_BATCH_ENV = "CITATION_VERIFIER_PUBMED_BATCH"


_PUBMED_BATCH_LOCAL = threading.local()


_PMC_IDCONV_BATCH_LOCAL = threading.local()


def pubmed_batch_enabled(environ: dict[str, str] | None = None) -> bool:
    env = environ or os.environ
    return str(env.get(_PUBMED_BATCH_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


class _PubMedBatchEntry:
    def __init__(self, pmid: str, ref_id: str | None = None):
        self.pmid = pmid
        self.ref_ids = [ref_id] if ref_id else []
        self.mapped_ref_ids: set[str] = set()
        self.ready = threading.Event()
        self.claimed = False


class PubMedBatchSession:
    """Run-local EFetch coalescer for already-declared PubMed identifiers."""

    def __init__(self, *, coalesce_delay: float = 0.01, sleep_fn=time.sleep, chunk_size: int = 200):
        self._coalesce_delay = max(0.0, float(coalesce_delay))
        self._sleep = sleep_fn
        self._chunk_size = max(1, min(200, int(chunk_size)))
        self._lock = threading.Lock()
        self._pending: dict[str, _PubMedBatchEntry] = {}
        self._completed: dict[str, tuple[ET.Element | None, str]] = {}
        self._operation_ids: dict[str, str | None] = {}
        self._dispatching = False
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for pmid, entry in self._pending.items():
                self._completed.setdefault(pmid, (None, "unavailable"))
                entry.ready.set()

    def prime_many(self, items, *, get_fn, ncbi_url) -> None:
        """Populate declared PMID results before resolve workers start."""
        with self._lock:
            if self._closed:
                return
            for ref_id, pmid in items:
                key = str(pmid or "").strip()
                if not key:
                    continue
                entry = self._pending.get(key)
                if entry is None:
                    entry = _PubMedBatchEntry(key, ref_id)
                    self._pending[key] = entry
                elif ref_id and ref_id not in entry.ref_ids:
                    entry.ref_ids.append(ref_id)
            if not self._pending or self._dispatching:
                return
            self._dispatching = True
        self._dispatch(get_fn=get_fn, ncbi_url=ncbi_url)

    def lookup(
        self,
        pmid: str,
        *,
        get_fn,
        ncbi_url,
        ref_id: str | None = None,
    ) -> tuple[ET.Element | None, str | None]:
        key = str(pmid or "").strip()
        if not key:
            return None, None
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
                    entry = _PubMedBatchEntry(key, ref_id)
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
            self._dispatch(get_fn=get_fn, ncbi_url=ncbi_url)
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

    def _dispatch(self, *, get_fn, ncbi_url) -> None:
        try:
            while True:
                if self._coalesce_delay:
                    self._sleep(self._coalesce_delay)
                with self._lock:
                    if self._closed:
                        self._dispatching = False
                        return
                    entries = [entry for entry in self._pending.values() if not entry.claimed]
                    for entry in entries:
                        entry.claimed = True
                    if not entries:
                        self._dispatching = False
                        return
                for offset in range(0, len(entries), self._chunk_size):
                    chunk = entries[offset:offset + self._chunk_size]
                    from core.resolve import transport_telemetry

                    # A duplicate PMID can join a claimed entry concurrently. Copy
                    # ordered reference IDs while holding the lookup() lock.
                    with self._lock:
                        ref_ids = [
                            ref_id for entry in chunk for ref_id in entry.ref_ids
                        ]
                        for entry in chunk:
                            entry.mapped_ref_ids.update(entry.ref_ids)
                    operation_id = None
                    if ref_ids:
                        with transport_telemetry.operation(
                            provider="pubmed",
                            operation="efetch",
                            mode="batch",
                            ref_ids=ref_ids,
                            item_count=len(chunk),
                            chunk_index=offset // self._chunk_size,
                        ) as operation_id:
                            records = self._fetch_chunk(
                                [entry.pmid for entry in chunk],
                                get_fn=get_fn,
                                ncbi_url=ncbi_url,
                            )
                    else:
                        records = self._fetch_chunk(
                            [entry.pmid for entry in chunk],
                            get_fn=get_fn,
                            ncbi_url=ncbi_url,
                        )
                    with self._lock:
                        if self._closed:
                            continue
                        for entry in chunk:
                            self._operation_ids[entry.pmid] = operation_id
                            if records is None:
                                self._completed[entry.pmid] = (None, "unavailable")
                            elif entry.pmid in records:
                                self._completed[entry.pmid] = (records[entry.pmid], "matched")
                            else:
                                self._completed[entry.pmid] = (None, "omitted")
                            entry.ready.set()
        except Exception:
            with self._lock:
                for pmid, entry in self._pending.items():
                    self._completed.setdefault(pmid, (None, "unavailable"))
                    entry.ready.set()
                self._dispatching = False

    def predecessor_operation_id(self, pmid: str) -> str | None:
        return self._operation_ids.get(str(pmid or "").strip())

    @staticmethod
    def _fetch_chunk(pmids, *, get_fn, ncbi_url) -> dict[str, ET.Element] | None:
        try:
            url = ncbi_url(_PUBMED_EFETCH_URL, {
                "db": "pubmed", "retmode": "xml", "id": ",".join(pmids),
            })
            status, body = get_fn(url, accept="application/xml,text/xml;q=0.9,*/*;q=0.8")
            if not isinstance(status, int) or not 200 <= status < 300:
                return None
            root = ET.fromstring(body)
            if _xml_local_name(root.tag) != "PubmedArticleSet":
                return None
            expected = set(pmids)
            records: dict[str, ET.Element] = {}
            for article in root:
                if _xml_local_name(article.tag) != "PubmedArticle":
                    return None
                pmid = _article_pmid(article)
                if (not pmid or pmid not in expected or pmid in records
                        or _pubmed_batch_metadata_from_article(article, pmid) is None):
                    return None
                records[pmid] = article
            return records
        except Exception:
            return None


def new_pubmed_batch_session(**kwargs) -> PubMedBatchSession:
    return PubMedBatchSession(**kwargs)


def bind_pubmed_batch_session(session):
    return BatchBinding(session, _PUBMED_BATCH_LOCAL)


class _PmcIdConverterBatchEntry:
    def __init__(self, pmid: str, ref_id: str | None = None):
        self.pmid = pmid
        self.ref_ids = [ref_id] if ref_id else []
        self.mapped_ref_ids: set[str] = set()
        self.ready = threading.Event()
        self.claimed = False


class PmcIdConverterBatchSession:
    """Run-local PMID-only PMC converter coalescer."""

    def __init__(
        self,
        *,
        coalesce_delay: float = 0.01,
        sleep_fn=time.sleep,
        chunk_size: int = 200,
    ):
        self._coalesce_delay = max(0.0, float(coalesce_delay))
        self._sleep = sleep_fn
        self._chunk_size = max(1, min(200, int(chunk_size)))
        self._lock = threading.Lock()
        self._pending: dict[str, _PmcIdConverterBatchEntry] = {}
        self._completed: dict[str, tuple[str | None, str]] = {}
        self._operation_ids: dict[str, str | None] = {}
        self._dispatching = False
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for pmid, entry in self._pending.items():
                self._completed.setdefault(pmid, (None, "unavailable"))
                entry.ready.set()

    @staticmethod
    def _pmid(value) -> str | None:
        text = str(value or "").strip()
        return text if re.fullmatch(r"[0-9]+", text) else None

    def prime_many(self, items, *, get_fn, ncbi_url) -> None:
        with self._lock:
            if self._closed:
                return
            for ref_id, value in items:
                pmid = self._pmid(value)
                if not pmid:
                    continue
                entry = self._pending.get(pmid)
                if entry is None:
                    entry = _PmcIdConverterBatchEntry(pmid, ref_id)
                    self._pending[pmid] = entry
                elif ref_id and ref_id not in entry.ref_ids:
                    entry.ref_ids.append(ref_id)
            if not self._pending or self._dispatching:
                return
            self._dispatching = True
        self._dispatch(get_fn=get_fn, ncbi_url=ncbi_url)

    def lookup(
        self,
        pmid,
        *,
        get_fn,
        ncbi_url,
        ref_id=None,
    ) -> tuple[str | None, str | None]:
        key = self._pmid(pmid)
        if not key:
            return None, None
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
                    entry = _PmcIdConverterBatchEntry(key, ref_id)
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
            self._dispatch(get_fn=get_fn, ncbi_url=ncbi_url)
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

    def _dispatch(self, *, get_fn, ncbi_url) -> None:
        try:
            while True:
                if self._coalesce_delay:
                    self._sleep(self._coalesce_delay)
                with self._lock:
                    if self._closed:
                        self._dispatching = False
                        return
                    entries = [
                        entry for entry in self._pending.values()
                        if not entry.claimed
                    ]
                    for entry in entries:
                        entry.claimed = True
                    if not entries:
                        self._dispatching = False
                        return
                for offset in range(0, len(entries), self._chunk_size):
                    chunk = entries[offset:offset + self._chunk_size]
                    from core.resolve import transport_telemetry

                    with self._lock:
                        ref_ids = [
                            ref_id for entry in chunk for ref_id in entry.ref_ids
                        ]
                        for entry in chunk:
                            entry.mapped_ref_ids.update(entry.ref_ids)
                    operation_id = None
                    if ref_ids:
                        with transport_telemetry.operation(
                            provider="pubmed",
                            operation="pmc_idconv",
                            mode="batch",
                            ref_ids=ref_ids,
                            item_count=len(chunk),
                            chunk_index=offset // self._chunk_size,
                        ) as operation_id:
                            records = self._fetch_chunk(
                                [entry.pmid for entry in chunk],
                                get_fn=get_fn,
                                ncbi_url=ncbi_url,
                            )
                    else:
                        records = self._fetch_chunk(
                            [entry.pmid for entry in chunk],
                            get_fn=get_fn,
                            ncbi_url=ncbi_url,
                        )
                    with self._lock:
                        if self._closed:
                            continue
                        for entry in chunk:
                            self._operation_ids[entry.pmid] = operation_id
                            if records is None:
                                outcome = (None, "unavailable")
                            elif entry.pmid in records:
                                outcome = (records[entry.pmid], "matched")
                            else:
                                outcome = (None, "omitted")
                            self._completed[entry.pmid] = outcome
                            entry.ready.set()
        except Exception:
            with self._lock:
                for pmid, entry in self._pending.items():
                    self._completed.setdefault(pmid, (None, "unavailable"))
                    entry.ready.set()
                self._dispatching = False

    def predecessor_operation_id(self, pmid) -> str | None:
        return self._operation_ids.get(str(pmid or "").strip())

    @staticmethod
    def _fetch_chunk(pmids, *, get_fn, ncbi_url) -> dict[str, str] | None:
        try:
            url = ncbi_url(_PMC_IDCONV_URL, {
                "ids": ",".join(pmids),
                "format": "json",
                "idtype": "pmid",
            })
            status, body = get_fn(url)
            if not isinstance(status, int) or not 200 <= status < 300:
                return None
            payload = json.loads(body)
            records = payload.get("records") if isinstance(payload, dict) else None
            if not isinstance(records, list):
                return None
            expected = set(pmids)
            seen: set[str] = set()
            out: dict[str, str] = {}
            for record in records:
                if not isinstance(record, dict):
                    return None
                pmid = PmcIdConverterBatchSession._pmid(record.get("pmid"))
                if pmid is None:
                    if record.get("pmcid"):
                        return None
                    continue
                if pmid not in expected or pmid in seen:
                    return None
                seen.add(pmid)
                pmcid = _normalize_pmcid(record.get("pmcid"))
                if pmcid:
                    out[pmid] = pmcid
            return out
        except Exception:
            return None


def new_pmc_idconv_batch_session(**kwargs):
    return PmcIdConverterBatchSession(**kwargs)


def bind_pmc_idconv_batch_session(session):
    return BatchBinding(session, _PMC_IDCONV_BATCH_LOCAL)
