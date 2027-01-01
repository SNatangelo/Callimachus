# core/shared/dblp_venue_contract.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pinned DBLP venue and per-edition table-of-contents catalogue.

Aliases are stored already normalised the way ``text_key`` normalises text
(casefolded, ASCII alphanumerics separated by single spaces), so the pure
matcher can compare them without importing resolver code.  An edition whose
``toc_sha256`` is None can confirm a work's presence but never prove its
absence; a curation tool fills the pins once an edition has been audited
against its archival publisher index.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from core.shared.dblp_edition_pins import DBLP_EDITION_PINS


@dataclass(frozen=True)
class DblpVenue:
    name: str
    stream: str
    acronym_aliases: frozenset[str]


@dataclass(frozen=True)
class DblpEdition:
    venue: str
    year: int
    toc_pages: tuple[str, ...]
    formal_aliases: frozenset[str]
    toc_sha256: str | None
    member_count: int | None
    publisher_index_url: str | None
    publisher_index_sha256: str | None
    # text_key titles the publisher lists but DBLP does not (typo fixes, math
    # notation, retitled papers).  They extend the closed member set for absence.
    publisher_variant_titles: tuple[str, ...] = ()


_STREAM = "https://dblp.org/streams/conf/"
_TOC = "https://dblp.org/db/conf/"

DBLP_VENUES: dict[str, DblpVenue] = {
    "ICML": DblpVenue("ICML", _STREAM + "icml", frozenset({
        "icml", "international conference on machine learning",
    })),
    "NeurIPS": DblpVenue("NeurIPS", _STREAM + "nips", frozenset({
        "neurips", "nips", "neural information processing systems",
        "conference on neural information processing systems",
        "advances in neural information processing systems",
    })),
    "ICLR": DblpVenue("ICLR", _STREAM + "iclr", frozenset({
        "iclr", "international conference on learning representations",
    })),
    "CVPR": DblpVenue("CVPR", _STREAM + "cvpr", frozenset({
        "cvpr", "conference on computer vision and pattern recognition",
        "ieee cvf conference on computer vision and pattern recognition",
    })),
    "AAAI": DblpVenue("AAAI", _STREAM + "aaai", frozenset({
        "aaai", "aaai conference on artificial intelligence",
    })),
}

# (venue key, year) -> (DBLP TOC path, archival volume designations).
_EDITION_SPECS: dict[tuple[str, int], tuple[str, frozenset[str]]] = {}


def _icml(year: int, ordinal: int, pmlr: int) -> None:
    _EDITION_SPECS[("ICML", year)] = (f"icml/icml{year}", frozenset({
        f"proceedings of the {ordinal}th international conference on machine learning",
        f"pmlr {pmlr}", f"proceedings of machine learning research {pmlr}",
        f"proceedings of machine learning research pmlr {pmlr}",
    }))


_icml(2021, 38, 139)
_icml(2022, 39, 162)
_icml(2023, 40, 202)

for _year, _volume in ((2021, 34), (2022, 35), (2023, 36)):
    _EDITION_SPECS[("NeurIPS", _year)] = (f"nips/neurips{_year}", frozenset({
        f"advances in neural information processing systems {_volume}",
    }))
    _EDITION_SPECS[("ICLR", _year)] = (f"iclr/iclr{_year}", frozenset())
    # The CVPR proceedings title carries no volume, so only the year designates
    # the edition: it counts as an acronym citation, never as a formal volume.
    _EDITION_SPECS[("CVPR", _year)] = (f"cvpr/cvpr{_year}", frozenset())
for _year, _volume in ((2021, 35), (2022, 36), (2023, 37)):
    _EDITION_SPECS[("AAAI", _year)] = (f"aaai/aaai{_year}", frozenset({
        f"proceedings of the aaai conference on artificial intelligence {_volume}",
    }))

DBLP_EDITIONS: dict[tuple[str, int], DblpEdition] = {
    (venue, year): DblpEdition(
        venue=venue, year=year, toc_pages=(_TOC + path,), formal_aliases=aliases,
        toc_sha256=None, member_count=None,
        publisher_index_url=None, publisher_index_sha256=None,
    )
    for (venue, year), (path, aliases) in _EDITION_SPECS.items()
}


def _merge_pins(editions: dict[tuple[str, int], DblpEdition], pins: dict[tuple[str, int], dict]) -> None:
    unknown = sorted(set(pins) - set(editions))
    if unknown:
        raise ValueError(f"DBLP edition pins name editions absent from the contract: {unknown}")
    for key, pin in pins.items():
        editions[key] = replace(
            editions[key],
            toc_sha256=pin["toc_sha256"], member_count=pin["member_count"],
            publisher_index_url=pin["publisher_index_url"],
            publisher_index_sha256=pin["publisher_index_sha256"],
            publisher_variant_titles=tuple(pin["publisher_variant_titles"]),
        )


_merge_pins(DBLP_EDITIONS, DBLP_EDITION_PINS)
