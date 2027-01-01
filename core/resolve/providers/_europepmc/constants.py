# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Europe PMC and NCBI endpoint constants and provider manifest."""

from __future__ import annotations


NAME = "europepmc"


MANIFEST = {
    "origin": "europepmc",
    "canonical_hosts": ["europepmc.org", "ebi.ac.uk", "ncbi.nlm.nih.gov"],
    "via_aliases": ["europepmc"],
}


SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


FULLTEXT_XML_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"


OPEN_AVAILABILITIES = {"open access", "free"}


XML_STYLE_MARKERS = ("xml", "jats", "nxml")


_ABSTRACT_ONLY_TYPES = (
    "meeting abstract",
    "meeting abstracts",
    "conference abstract",
    "conference paper abstract",
    "abstract",
    "published erratum",
)


_PUBMED_EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?"


_PUBMED_ECITMATCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/ecitmatch.cgi?"


_PMC_IDCONV_URL = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/?"


ARTICLE_LOOKUP = {"resolver": "pubmed", "rule_version": "pubmed-ecitmatch/v1"}


_PUBMED_ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"


_NCBI_AUDIT_QUERY_KEYS = frozenset({"db", "retmode", "rettype", "retmax", "term", "bdata"})
