#!/usr/bin/env python3
# core/resolve/providers/arxiv.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""arXiv resolver + fetch provider."""

from __future__ import annotations

import copy  # noqa: F401
import hashlib  # noqa: F401
import json  # noqa: F401
import re  # noqa: F401
import unicodedata  # noqa: F401
import urllib.error  # noqa: F401
import urllib.parse  # noqa: F401
from datetime import datetime  # noqa: F401
from xml.etree import ElementTree as ET  # noqa: F401

from core.selected_metadata_receipt import build_selected_metadata_receipt  # noqa: F401
from ._article_search import supports_article_search as supports
from ._arxiv.constants import (  # noqa: F401
    NAME,
    RESOLVE_NAME,
    _PUBLISHED_RELATION_QUERY_CONTRACT,
    _PUBLISHED_RELATION_CERTIFICATE,
    _ARXIV_ID_VALUE,
)
from ._arxiv.identifiers import (  # noqa: F401
    pdf_url,
    pdf_url_from_doi,
    _arxiv_id_from_doi,
    _atom_id_from_entry_id,
    _atom_id_matches,
)
from ._arxiv.atom_entries import (  # noqa: F401
    _identity_title,
    _first_author,
    _entry_authors,
    _literal_full_name_before_title,
    _literal_text_key,
    _reference_asserts_multiple_authors,
    _complete_author_name,
    _atom_titles_are_equivalent,
    _atom_entry_title,
    _complete_selected_atom_byline,
)
from ._arxiv.relation_unit import (  # noqa: F401
    _text_sha256,
    _name_tokens,
    _source_first_author,
    _native_name_matches_source,
    _source_published_relation_unit,
    declared_doi_is_cited_preprint,
)
from ._arxiv.relation_proof import (  # noqa: F401
    _coordinate_key,
    _closed_journal_ref_matches,
    _crossref_publication_year,
    _crossref_observation,
    _crossref_observation_matches,
    _atom_observation_matches,
    _published_relation_proof_is_valid,
    _published_relation_failure,
)
from ._arxiv.relation_discovery import (  # noqa: F401
    _discover_published_relation,
)
from ._arxiv.candidates import (  # noqa: F401
    _CandidateItems,
    _candidate_pair,
    candidate_items,
)
from ._arxiv.discover import (  # noqa: F401
    discover,
)

PREPRINT_RESOLVER = True
MANIFEST = {
    "doi_prefixes": ["10.48550/arxiv."],
    "preprint_host": True,
    "canonical_hosts": ["arxiv.org", "export.arxiv.org"],
    "host_markers": ["arxiv"],
}
