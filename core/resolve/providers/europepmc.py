#!/usr/bin/env python3
# core/resolve/providers/europepmc.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Europe PMC fetch + identifier-resolution helpers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
from xml.etree import ElementTree as ET

from core.selected_metadata_receipt import build_selected_metadata_receipt

try:
    from core.fetch.extraction import fetch_html as _fetch_html
except ImportError:
    import fetch_html as _fetch_html

try:
    from ..matching.coordinates import _coordinate_value
    from ..matching.profiles import _article_coordinate_eligible
    from ..evidence.title_records import normalize_title_aliases
    from ._batch_binding import BatchBinding
except ImportError:  # direct execution fallback
    from resolve.matching.coordinates import _coordinate_value
    from resolve.matching.profiles import _article_coordinate_eligible
    from resolve.evidence.title_records import normalize_title_aliases
    from resolve.providers._batch_binding import BatchBinding


from ._europepmc.constants import (  # noqa: F401
    NAME,
    MANIFEST,
    SEARCH_URL,
    FULLTEXT_XML_URL,
    OPEN_AVAILABILITIES,
    XML_STYLE_MARKERS,
    _ABSTRACT_ONLY_TYPES,
    _PUBMED_EFETCH_URL,
    _PUBMED_ECITMATCH_URL,
    _PMC_IDCONV_URL,
    ARTICLE_LOOKUP,
    _PUBMED_ESEARCH_URL,
    _NCBI_AUDIT_QUERY_KEYS,
)
from ._europepmc.records import (  # noqa: F401
    _normalize_pmcid,
    _publication_year,
    _epmc_fulltext_meta,
    _epmc_author_projection,
    _epmc_selected_metadata_receipt,
    _epmc_record_richness,
    _prefer_richest_epmc_record,
)
from ._europepmc.pubmed_xml import (  # noqa: F401
    _xml_text,
    _xml_local_name,
    _direct_children,
    _article_pmid,
    _pubmed_metadata_from_article,
    _pubmed_batch_metadata_from_article,
)
from ._europepmc.pubmed_batch import (  # noqa: F401
    _PUBMED_BATCH_ENV,
    _PUBMED_BATCH_LOCAL,
    _PMC_IDCONV_BATCH_LOCAL,
    pubmed_batch_enabled,
    _PubMedBatchEntry,
    PubMedBatchSession,
    new_pubmed_batch_session,
    bind_pubmed_batch_session,
    _PmcIdConverterBatchEntry,
    PmcIdConverterBatchSession,
    new_pmc_idconv_batch_session,
    bind_pmc_idconv_batch_session,
)
from ._europepmc.pubmed_lookup import (  # noqa: F401
    _ncbi_audit_url,
    supports_article_lookup,
    lookup_article,
    pubmed_exists,
    _pubmed_search_pmid,
    _pubmed_search_pmid_with_status,
    _pubmed_citation_match,
    _pubmed_fetch_metadata,
    _pmc_links_from_ids,
)
from ._europepmc.pubmed_enrich import (  # noqa: F401
    _pubmed_enrich,
)
from ._europepmc.fulltext import (  # noqa: F401
    _queries,
    _query_json,
    _results,
    _best_hit,
    work,
    _fulltext_items,
    _is_open_hit,
    _xml_url,
    _style_kind,
    _identity_context,
    direct_text_items,
    candidate_items,
)
from ._europepmc.metadata_lookup import (  # noqa: F401
    _europepmc,
    _discovered_doi_metadata_candidate,
)


def _resolve_module():
    try:
        from core.resolve import service as resolve_mod
    except ImportError:
        import resolve as resolve_mod
    return resolve_mod
