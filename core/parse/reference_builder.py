#!/usr/bin/env python3
# core/parse/reference_builder.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reference record construction (_make_reference) and identifier-entry merging."""

import re
import unicodedata
import uuid

if __package__:
    from .biblio.doi_wraps import (
        _collapse_dash_spacing, _complete_truncated_doi_url,
        _rejoin_short_midpath_wrap, _rejoin_wrapped_doi,
        _rejoin_wrapped_doi_registrant, _rejoin_wrapped_url, _trim_citation_doi_wrappers,
        decode_doi_escapes,
    )
    from .biblio.numbering import (
        _OPAQUE_KEY_ENTRY_RE, _opaque_page_furniture_end,
    )
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .reference_classification import (
        _align_bibliographic_parse, _classify_reference, _extract_arxiv_doi,
    )
    from .reference_year_historical import (
        _historical_publication_year, _terminal_paginated_publication_year,
        _terminal_publisher_year,
    )
    from .reference_year_positions import (
        _mask_future_volumes, _mask_legal_locators, _publication_year_in_position,
    )
    from .reference_year_terminal import (
        _literal_title_terminal_journal_year,
        _terminal_issue_page_range_year,
    )
    from .title_extraction import (
        _bounded_wrapped_citation_url, _extract_title,
    )
    from .title_extraction_base import (
        _match_vancouver_terminal_initial_compact_article,
    )
    from .title_extraction_comma_initial import (
        _closed_journal_title_extent,
    )
else:  # Existing direct-module execution path.
    from biblio.doi_wraps import (
        _collapse_dash_spacing, _complete_truncated_doi_url,
        _rejoin_short_midpath_wrap, _rejoin_wrapped_doi,
        _rejoin_wrapped_doi_registrant, _rejoin_wrapped_url, _trim_citation_doi_wrappers,
        decode_doi_escapes,
    )
    from biblio.numbering import (
        _OPAQUE_KEY_ENTRY_RE, _opaque_page_furniture_end,
    )
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from reference_classification import (
        _align_bibliographic_parse, _classify_reference, _extract_arxiv_doi,
    )
    from reference_year_historical import (
        _historical_publication_year, _terminal_paginated_publication_year,
        _terminal_publisher_year,
    )
    from reference_year_positions import (
        _mask_future_volumes, _mask_legal_locators, _publication_year_in_position,
    )
    from reference_year_terminal import (
        _literal_title_terminal_journal_year,
        _terminal_issue_page_range_year,
    )
    from title_extraction import (
        _bounded_wrapped_citation_url, _extract_title,
    )
    from title_extraction_base import (
        _match_vancouver_terminal_initial_compact_article,
    )
    from title_extraction_comma_initial import (
        _closed_journal_title_extent,
    )

try:
    from core.parse import reference_readers
except ImportError:  # direct execution fallback
    import reference_readers

try:
    from core.parse.citation_coordinates import (
        _field as _coordinate_field, _has_closed_parenthesized_journal_tuple,
    )
    from core.parse.reference_readers import astro_short
except ImportError:  # direct execution fallback
    from citation_coordinates import (
        _field as _coordinate_field, _has_closed_parenthesized_journal_tuple,
    )
    from reference_readers import astro_short


# A chapter number, with its jurisdiction or section: "12 (UK)", "42, § 6".
_CHAPTER_NUMBER_RE = re.compile(
    r"^\d+[A-Z]?(?:\s*\([^()\d]{1,20}\))?(?:\s*,\s*§{1,2}\s*[\w.\-]+)?\.?$")


def _starts_in_the_authors(extent: tuple, fields: dict) -> bool:
    """Whether a title extent takes an initial from the authors: "Liland, K. H. micropan"."""
    return "title" in fields and any(
        span["start"] < extent[1][0] < span["end"]
        for span in (fields.get("authors") or {}).get("spans", ()))


def _make_reference(
    num: int,
    raw: str,
    *,
    chicago_hanging: bool = False,
    _analysis_raw: str | None = None,
) -> dict:
    # Run storage canonicalises text to NFC. Coordinate offsets must therefore
    # be derived from that same representation or a decomposed character before
    # the coordinate shifts every persisted raw span.
    raw = unicodedata.normalize("NFC", raw)
    if _analysis_raw is not None and not isinstance(_analysis_raw, str):
        raise ValueError("_analysis_raw must be a string when provided")
    analysis_raw = unicodedata.normalize(
        "NFC", _analysis_raw if _analysis_raw is not None else raw,
    )
    # Scoped chapter bibliographies retain their printed local entry label in
    # raw_entry while metadata extraction sees the label-free entry body.  Keep
    # the two views separate: cited-coordinate spans below are always certified
    # against the complete persisted raw_entry.
    # Scoped and opaque entries retain a literal label prefix in raw_entry,
    # while _analysis_raw is the exact label-free suffix. Parse that suffix and
    # translate its field spans only when the source relationship is proven.
    if _analysis_raw is not None and not analysis_raw:
        raise ValueError("_analysis_raw must be a non-empty body when provided")
    if _analysis_raw is not None and not raw.endswith(analysis_raw):
        raise ValueError("_analysis_raw must be an exact NFC suffix of raw_entry")
    parse_source = analysis_raw
    parse_offset = len(raw) - len(parse_source)
    bibliographic_parse = reference_readers.parse_entry(
        parse_source, chicago_hanging=chicago_hanging,
    )
    if parse_offset:
        for item in (bibliographic_parse.get("fields") or {}).values():
            for span in item.get("spans", []):
                span["start"] += parse_offset
                span["end"] += parse_offset
        if not reference_readers.validate_parse(bibliographic_parse, raw):
            raise ValueError(
                "label-free bibliographic Parse spans do not validate against "
                "the preserved raw entry"
            )
    doi = None
    # PDF extraction often inserts spaces around hyphens within DOIs that
    # span lines: "10.1038/s41586 - 022 - 05543 - x" → "10.1038/s41586-022-05543-x"
    _clean = _collapse_dash_spacing(analysis_raw)
    # Some editors insert invisible Unicode format controls into DOI URLs to
    # suppress automatic linking.  Remove those controls only in the extraction
    # view: ``raw_entry`` remains the exact citation supplied by the user.
    _clean = "".join(char for char in _clean if unicodedata.category(char) != "Cf")
    # A Wiley SICI DOI carries "<"/">"; PDF extraction can mangle them into the
    # look-alike "≤"/"≥" ("…257:2≤50::AID-AR4≥3.0.CO;2-W"), leaving a DOI that
    # doi.org cannot resolve.  Restore them before the DOI is read.  Confined to
    # _clean (which only feeds DOI extraction), so a genuine "p ≤ 0.05" elsewhere
    # in the entry is untouched.
    _clean = _clean.replace("≤", "<").replace("≥", ">")
    _clean = _rejoin_wrapped_doi_registrant(_clean)
    _clean = _rejoin_wrapped_doi(_clean)
    # A DOI in a quoted HTML href ends at the attribute quote. Prefer that
    # boundary before scanning the broader citation text, where a linked DOI
    # may be immediately followed by its visible URL and closing tags.
    doi_href = re.search(
        r"href\s*=\s*(?P<quote>[\"'])(?P<url>https?://(?:dx\.)?doi\.org/.*?)(?P=quote)",
        _clean,
        re.IGNORECASE | re.DOTALL,
    )
    m = re.search(r"10\.\d{4,9}/\S+", _clean)
    href_doi = re.search(r"10\.\d{4,9}/\S+", doi_href.group("url")) if doi_href else None
    if m and href_doi and doi_href.start("url") + href_doi.start() == m.start():
        # Bound the match only when the first DOI in the citation is the one
        # inside this href; an earlier literal DOI remains authoritative.
        m = href_doi
    if m:
        doi = decode_doi_escapes(_trim_citation_doi_wrappers(m.group(0)))
    literal_doi = doi is not None
    # Fallback: extract arXiv ID as DOI (e.g. "arXiv:1607.06450" → "10.48550/arXiv.1607.06450")
    if doi is None:
        doi = _extract_arxiv_doi(analysis_raw)
    parsed_fields = bibliographic_parse.get("fields") or {}
    if bibliographic_parse.get("status") == "ambiguous":
        title = None
    elif "title" in parsed_fields:
        title = parsed_fields["title"]["value"]
    else:
        title = _extract_title(analysis_raw, chicago_hanging=chicago_hanging)
    pmid = None
    m = re.search(r"PMID:?\s*(\d+)", analysis_raw, re.IGNORECASE)
    if m:
        pmid = m.group(1)
    isbn = None
    m = re.search(r"ISBN[:\s]*([\d\-Xx]{10,17})", analysis_raw)
    if m:
        isbn = m.group(1)
    url = None
    # Use cleaned text for URL too (same PDF line-break artifacts in URLs).
    # A wrap can split a URL after a path separator, e.g.
    # "github.com/rwightman/ pytorch-image-models": the extractor stops at the
    # space and keeps the wrong page ("…/rwightman/"). Re-join the space only when
    # the URL ends on "/" or "-" AND the continuation is a lowercase path-like
    # token, so a URL trailed by prose ("… /foo. Accessed 2020") is left intact.
    # A hyphen the typesetter inserted to justify the line, falling inside the
    # HOST: "https://www.ac- cessnow.org" is accessnow.org, not ac-cessnow.org, and
    # the second does not resolve.  Confined to the host ("[^\s)/]*" cannot cross
    # the first "/") because in a path the hyphen is usually part of the slug —
    # "…/northern-ontario- 1101895" is one identifier and must keep its hyphen.
    # Read from *raw*, not from _clean: _clean has already collapsed "- " to "-",
    # which is exactly the evidence that the break was there.
    wrapped_url = _bounded_wrapped_citation_url(analysis_raw)
    url_source = analysis_raw
    if wrapped_url:
        normalized, start, end, _rule = wrapped_url
        url_source = analysis_raw[:start] + normalized + analysis_raw[end:]
    _url_src = re.sub(
        r"(https?://[^\s)/]*)-\s+([a-z0-9][^\s)]*)", r"\1\2", url_source,
    )
    # Join only a scheme-to-host wrap when the next token is a dotted DNS host
    # with an alphabetic TLD; this excludes prose, localhost, and IPv4.
    _url_src = re.sub(
        r"(https?://)[ \t]+(?=[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
        r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*\.[A-Za-z]{2,}"
        r"(?=[:/?#\s)]|$))",
        r"\1",
        _url_src,
    )
    _url_src = re.sub(r"(?:(?<!\s)\s+)?[–—-]\s*", "-", _url_src)  # as _clean, for path hyphens
    _url_clean = re.sub(
        r"(https?://[^\s)]*[/-])\s+([a-z0-9][\w./#?=&%~+-]*)", r"\1\2", _url_src)
    # A wrap may instead fall immediately before the next slash-delimited path
    # segment (".../postwar-world /681745").  Requiring the continuation itself
    # to start with "/" avoids folding ordinary prose following a URL into it.
    _url_clean = re.sub(
        r"(https?://[^\s)]*[a-z0-9])\s+(/[a-z0-9][\w./#?=&%~+-]*)",
        r"\1\2",
        _url_clean,
        flags=re.IGNORECASE,
    )
    _url_clean = _rejoin_short_midpath_wrap(_url_clean)
    _url_clean = _rejoin_wrapped_url(_url_clean)
    # The same wrap also lands either side of a dot in the HOST, which the rule
    # above cannot see because the URL then ends on "." or on a letter:
    # "https://www. tbnewswatch.com/…" and "https://avalon.law.yale .edu/…" both
    # truncate to a bare "https://www" / "https://avalon.law.yale" and the fetch
    # fails on a host that does not exist.  Each continuation must carry a dotted
    # TLD of its own, so prose following a URL-final full stop ("…/foo. Accessed
    # 2020", "…/foo. see also") still fails the test and is left alone.
    _url_clean = re.sub(
        r"(https?://[^\s)]*\.)\s+([a-z0-9-]+\.[a-z]{2,}[\w./#?=&%~+-]*)", r"\1\2", _url_clean)
    _url_clean = re.sub(
        r"(https?://[^\s)]*[a-z0-9])\s+(\.[a-z]{2,6}/[\w./#?=&%~+-]*)", r"\1\2", _url_clean)
    # The wrap can also fall mid-path, where neither host rule sees it: the break
    # is not around a dot and the continuation may be capitalised
    # ("…/LON/PA RTII-16.en.pdf" -> truncated "…/LON/PA") or a bare TLD
    # ("search.itu. int/…/x.pdf" -> "https://search.itu").  When the tail is
    # unmistakably a filename — no space and a document extension — it is the rest
    # of the link, not the next sentence: prose never ends in ".pdf".  A URL-final
    # full stop followed by prose ("…/foo. Accessed 2020") carries no such tail and
    # is still left alone.
    _url_clean = re.sub(
        r"(https?://[^\s)]*)\s+([^\s)]*\.(?:pdf|html?|aspx?|php|docx?))\b",
        r"\1\2", _url_clean)
    m = re.search(r"https?://[^\s]+", _url_clean)
    url_href = re.search(
        r"href\s*=\s*(?P<quote>[\"'])(?P<url>https?://(?:dx\.)?doi\.org/.*?)(?P=quote)",
        _url_clean,
        re.IGNORECASE | re.DOTALL,
    )
    if m and url_href and url_href.start("url") == m.start():
        # Bound a first-position DOI href at its quote, without allowing a later
        # linked URL to replace a URL that appeared earlier in the citation.
        url = url_href.group("url").rstrip(".,;>")
        url = _complete_truncated_doi_url(url, doi, analysis_raw)
    elif m:
        # Bluebook wraps an archival mirror in brackets ("[https://perma.cc/AB12-CD34]");
        # the closing one is not part of the link. Keep balanced path/query
        # parentheses, stopping only at an unmatched closing parenthesis that
        # belongs to surrounding citation punctuation.
        token = m.group(0)
        depth = 0
        end = len(token)
        for index, char in enumerate(token):
            if char == "(":
                depth += 1
            elif char == ")":
                if depth == 0:
                    end = index
                    break
                depth -= 1
        url = token[:end].rstrip(".,;]>»")
        url = _complete_truncated_doi_url(url, doi, analysis_raw)
    year = None
    # An arXiv identifier ("arXiv:1903.10520") leads with a YYYY-shaped group that
    # is NOT a year; drop such id tokens before scanning so we don't read 1903 as
    # the year of a 2019 paper.  The YYYY.NNNNN shape is unique to arXiv ids —
    # real page ranges use "-"/":" separators, never a dot between 4 and 5 digits.
    _year_src = re.sub(r"\b\d{4}\.\d{4,5}(?:v\d+)?\b", " ", analysis_raw)
    _year_src = _mask_future_volumes(_mask_legal_locators(_year_src))
    structured_year_precedence = False
    compact_vancouver_article = _match_vancouver_terminal_initial_compact_article(
        analysis_raw,
    )
    if compact_vancouver_article:
        year = int(compact_vancouver_article.group("year"))
        structured_year_precedence = True
    else:
        for pat in (
            r"\b((?:19|20)\d{2})[a-z]?\s*;",
            r"\b((?:19|20)\d{2})[a-z]?\s*,\s*(?:vol\.|volume)\b",
        ):
            m = re.search(pat, _year_src, re.IGNORECASE)
            if m:
                year = int(m.group(1))
                structured_year_precedence = True
                break
    if year is None:
        # The optional author-year disambiguator is metadata, not part of the
        # numeric publication year.  Only a year in a year position is read: a page
        # locator, a number inside the title, a DOI or URL, a congress or access
        # date is not (see reference_year_positions).
        if reference_readers._generic_text_enabled():
            year = _publication_year_in_position(_year_src, title)

    terminal_issue_year = _terminal_issue_page_range_year(_year_src)
    if terminal_issue_year is not None:
        year = terminal_issue_year[0]

    publisher_year = (
        None if structured_year_precedence else _terminal_publisher_year(_year_src)
    )
    if publisher_year is not None:
        year = publisher_year
    literal_title_publication_year = _literal_title_terminal_journal_year(
        analysis_raw, title,
    )
    if literal_title_publication_year is not None:
        year = literal_title_publication_year[0]
    paginated_publication_year = _terminal_paginated_publication_year(analysis_raw)
    # A proven old publication role outranks a free numeric scan (for example, a
    # year in a DOI, URL, or title), while the existing closed modern-year paths
    # retain their established precedence.
    if not (
        structured_year_precedence
        or terminal_issue_year is not None
        or publisher_year is not None
        or literal_title_publication_year is not None
    ):
        if paginated_publication_year is not None:
            year = paginated_publication_year[0]
        else:
            historical_year = _historical_publication_year(analysis_raw, title)
            if historical_year is not None:
                year = historical_year
    if bibliographic_parse.get("status") == "ambiguous":
        year = None
    elif (bibliographic_parse.get("status") == "parsed"
          and bibliographic_parse.get("reader") != "generic-text"):
        year_record = parsed_fields.get("year")
        year = year_record["value"] if year_record is not None else None
    elif bibliographic_parse.get("status") == "parsed" and "year" in parsed_fields:
        year = parsed_fields["year"]["value"]
    recognized_structural = (
        bibliographic_parse.get("status") == "parsed"
        and bibliographic_parse.get("reader") != "generic-text"
    )
    structural_title = parsed_fields.get("title") if recognized_structural else None
    structured_title = structural_title is not None
    source_title_extent = _closed_journal_title_extent(
        analysis_raw, year, _parsing_common().extract_cited_coordinates(analysis_raw, title),
    )
    extracted_title = title
    if (source_title_extent is not None and not recognized_structural
            and bibliographic_parse.get("status") != "ambiguous"
            and not _starts_in_the_authors(source_title_extent, parsed_fields)):
        bounded_title = source_title_extent[0]
        if bool(title) != bool(bounded_title):
            title = bounded_title
        elif title and bounded_title:
            existing_content = (
                title[:-1] if title.endswith((".", "!", "?")) else title
            )
            bounded_content = (
                bounded_title[:-1]
                if bounded_title.endswith((".", "!", "?"))
                else bounded_title
            )
            if existing_content != bounded_content:
                title = bounded_title
    if title != extracted_title and not structured_title:
        parsed_fields.pop("title", None)
    if bibliographic_parse.get("status") == "ambiguous":
        title = None
    elif recognized_structural:
        title = structural_title["value"] if structural_title else None
    elif structured_title:
        title = parsed_fields["title"]["value"]
    # "Data Protection Act 2018, c. 12 (UK)": a statute's chapter number is not a
    # title, and no title is better than searching for one.
    if title and _CHAPTER_NUMBER_RE.match(title) and re.search(
        rf"\b(?:1[5-9]|20)\d{{2}},\s*(?:c|ch)\.?\s*{re.escape(title)}", raw,
    ):
        title = None
        parsed_fields.pop("title", None)

    # Keep identifier proof aligned with the established line-wrap and URL
    # cleanup above. A literal span is exposed only when it agrees exactly with
    # the identifier the resolver will receive.
    for field_name, normalized in (("doi", doi), ("url", url), ("year", year)):
        item = parsed_fields.get(field_name)
        if item is not None and item.get("value") != normalized:
            parsed_fields.pop(field_name, None)
            item = None
        if item is None and normalized is not None and bibliographic_parse.get("status") == "parsed":
            token = str(normalized)
            positions = [match.start() for match in re.finditer(re.escape(token), raw)]
            if len(positions) == 1:
                start = positions[0]
                parsed_fields[field_name] = {
                    "value": normalized,
                    "spans": [{"start": start, "end": start + len(token),
                               "raw_value": raw[start:start + len(token)]}],
                    "rule": "common-extractor:unique-literal-value",
                }

    classification = _classify_reference(
        analysis_raw, doi=doi, pmid=pmid, isbn=isbn, url=url,
        bibliographic_parse=bibliographic_parse,
    )

    reference = {
        "id": f"ref-{uuid.uuid4().hex[:10]}",
        "ref_number": num,
        "raw_entry": raw,
        "source_type": classification["source_type"],
        "source_kind": classification["source_kind"],
        "source_type_confidence": classification["source_type_confidence"],
        "source_type_evidence": classification["source_type_evidence"],
        "indexability": classification["indexability"],
        "doi": doi,
        "pmid": pmid,
        "isbn": isbn,
        "issn": None,
        "url": url,
        "title": title,
        "year": year,
        "bibliographic_parse": bibliographic_parse,
        "fulltext_status": "pending",
        "provided_source": None,
        "accessed_at": None,
    }
    for field_name in ("authors", "editors", "first_author", "journal", "booktitle", "volume", "issue", "pages", "place", "publisher"):
        field_record = parsed_fields.get(field_name)
        if field_record is not None and bibliographic_parse.get("status") == "parsed":
            reference[field_name] = field_record["value"]
    cited_coordinates = _parsing_common().extract_cited_coordinates(raw, title)
    if any(conflict.get("field") == "journal"
           for conflict in bibliographic_parse.get("conflicts", [])):
        # A raw-text coordinate guess cannot override an explicitly withheld
        # journal boundary. Independent numeric coordinates remain usable.
        cited_coordinates = [coordinate for coordinate in cited_coordinates
                             if coordinate.get("kind") != "container"]
    if (
        not cited_coordinates and bibliographic_parse.get("status") == "parsed"
        and bibliographic_parse.get("reader") == astro_short.NAME
    ):
        # A titleless "Authors year, Journal, volume, page" entry carries its
        # coordinates only in the reader's spans; the title-anchored raw
        # extractor finds none.
        cited_coordinates = astro_short.cited_coordinates(
            raw, parsed_fields, _coordinate_field,
        )
    if (
        not cited_coordinates and bibliographic_parse.get("status") == "parsed"
        and bibliographic_parse.get("reader") == "apa-journal"
    ):
        from core.parse.reference_readers import apa_journal  # needs the package
        cited_coordinates = apa_journal.cited_coordinates(  # the titleless APA entry
            raw, parsed_fields, _coordinate_field,
        )
    inferred_arxiv_doi = _extract_arxiv_doi(raw)
    if (
        not literal_doi
        and doi is not None
        and doi == inferred_arxiv_doi
        and _has_closed_parenthesized_journal_tuple(raw, cited_coordinates, year)
    ):
        doi = None
        reference["doi"] = None
    _align_bibliographic_parse(reference)
    if cited_coordinates:
        reference["cited_coordinates"] = cited_coordinates
    return reference


def _parse_opaque_keyed_references(text: str, meta=None) -> list[dict]:
    """Parse a proven opaque-key list while keeping raw and analysis views apart."""
    lines = text.splitlines()
    page_furniture = set()
    for line_index in range(len(lines)):
        footer_end = _opaque_page_furniture_end(lines, line_index)
        if footer_end is not None:
            page_furniture.update(range(line_index, footer_end))
    text = "\n".join(
        "" if line_index in page_furniture else line
        for line_index, line in enumerate(lines)
    )
    matches = list(_OPAQUE_KEY_ENTRY_RE.finditer(text))
    refs = []
    entry_sources = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        lines = text[match.end():end].splitlines()
        analysis = "\n".join(lines)
        analysis = " ".join(analysis.split())
        if not analysis:
            continue
        prefix = match.group("prefix")
        raw_entry = prefix + analysis
        reference = _make_reference(
            len(refs) + 1,
            raw_entry,
            _analysis_raw=analysis,
        )
        refs.append(reference)
        entry_sources[reference["id"]] = analysis
    if isinstance(meta, dict):
        meta["_opaque_entry_sources"] = entry_sources
    return _merge_standalone_doi_url(refs)


def _merge_standalone_doi_url(
    refs: list[dict], *, merge_identifier_only_entries: bool = True,
) -> list[dict]:
    """Fold entries that are just a bare DOI/URL (split off by PDF text
    extraction) back into the preceding reference, and discard empty entries.

    Applies to every parsing path: numbered, author-year, and the one-line-per
    entry fallback (the fallback is where standalone DOI lines actually surface).
    """
    merged: list[dict] = []
    for ref in refs:
        raw = (ref.get("raw_entry") or "").strip()
        is_doi_url = (
            raw.startswith("https://doi.org/")
            or raw.startswith("http://doi.org/")
            or re.match(r"^10\.\d{4,9}/", raw)
        )
        if is_doi_url and merged and merge_identifier_only_entries:
            prev = merged[-1]
            _clean_merge = _collapse_dash_spacing(raw)
            prev["raw_entry"] = (prev["raw_entry"] or "") + "  " + raw
            gained_id = False
            if not prev.get("doi"):
                m = re.search(r"(10\.\d{4,9}/\S+)", _clean_merge)
                if m:
                    prev["doi"] = decode_doi_escapes(m.group(1).rstrip(".,;"))
                    gained_id = True
            if not prev.get("url") and raw.startswith("http"):
                prev["url"] = _clean_merge.rstrip(".")
                gained_id = True
            # A newly merged DOI/URL can upgrade the source classification (e.g.
            # 'unknown' -> 'article'); re-run it on the combined entry.
            if gained_id:
                cls = _classify_reference(
                    prev["raw_entry"], doi=prev.get("doi"), pmid=prev.get("pmid"),
                    isbn=prev.get("isbn"), url=prev.get("url"))
                prev["source_type"] = cls["source_type"]
                prev["source_kind"] = cls["source_kind"]
                prev["source_type_confidence"] = cls["source_type_confidence"]
                prev["source_type_evidence"] = cls["source_type_evidence"]
                prev["indexability"] = cls["indexability"]
        elif not raw:
            continue  # discard completely empty entries
        else:
            merged.append(ref)
    return merged
