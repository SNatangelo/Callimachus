# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pinned authority and evidence boundaries shared by the notice and its storage."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class ProceedingsCatalog:
    url: str
    volume_doi: str
    heading: str
    record_count: int
    section_count: int
    last_section: str
    index_sha256: str
    aliases: frozenset[str]


@dataclass(frozen=True)
class PmlrProceedingsCatalog:
    url: str
    volume: int
    record_count: int
    index_sha256: str
    aliases: frozenset[str]


ACM_CATALOGS = {
    ("WWW", 2023): ProceedingsCatalog(
        url="https://www.sigweb.org/toc/www23.html",
        volume_doi="10.1145/3543507",
        heading="WWW '23: Proceedings of the ACM Web Conference 2023",
        record_count=407,
        section_count=14,
        last_section="SESSION: Web4Good",
        index_sha256="a99a17427c51661a451bea29feee47b241e700b9991cb9121902bf59b1511461",
        aliases=frozenset({
            "www", "the web conference", "acm web conference", "the acm web conference",
            "proceedings of the acm web conference 2023",
        }),
    ),
    ("KDD", 2022): ProceedingsCatalog(
        url="https://kdd.org/kdd2022/toc",
        volume_doi="10.1145/3534678",
        heading="KDD '22: Proceedings of the 28th ACM SIGKDD Conference on Knowledge Discovery and Data Mining",
        record_count=534,
        section_count=6,
        last_section="SESSION: Workshop Summaries",
        index_sha256="185653469c12ab952207557ff6d4a78efb889eb30e200615d3a4024754a6ffee",
        aliases=frozenset({
            "kdd", "sigkdd", "acm sigkdd", "acm sigkdd conference on knowledge discovery and data mining",
            "proceedings of the 28th acm sigkdd conference on knowledge discovery and data mining",
        }),
    ),
}

PMLR_CATALOGS = {
    ("AISTATS", 2023): PmlrProceedingsCatalog(
        url="https://proceedings.mlr.press/v206/",
        volume=206,
        record_count=496,
        index_sha256="02b2bb49877076dfe9bba3fb98ef7a95ca9c3c60dc439e2e28500fe38cba32f9",
        aliases=frozenset({
            "aistats", "aistats 2023", "international conference on artificial intelligence and statistics",
            "proceedings of the 26th international conference on artificial intelligence and statistics",
        }),
    ),
}

NEURIPS_TRACKS = {
    "Main Conference Track": ("main_conference", "-Conference"),
    "Datasets and Benchmarks Track": ("datasets_and_benchmarks", "-Datasets_and_Benchmarks"),
}


def neurips_record_hash(url: str, year: int) -> str | None:
    """Return the publisher's canonical page locator for one proceedings edition."""
    match = re.fullmatch(
        rf"https://proceedings\.neurips\.cc/paper_files/paper/{year}/hash/"
        r"([a-f0-9]{32})-Abstract(?:-Conference)?\.html",
        url,
    )
    return match.group(1) if match else None
