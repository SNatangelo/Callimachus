# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""arXiv provider constants shared by the private capability modules."""

from __future__ import annotations


NAME = "arxiv"
RESOLVE_NAME = "arxiv_search"
_PUBLISHED_RELATION_QUERY_CONTRACT = "arxiv-id-list-crossref-journal-unit/v1"
_PUBLISHED_RELATION_CERTIFICATE = "crossref:arxiv_published_journal_unit_certificate"
_ARXIV_ID_VALUE = r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?/\d{7})(?:v\d+)?"
