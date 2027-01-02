from __future__ import annotations

import hashlib
from copy import deepcopy

import pytest


def _environment(tmp_path):
    from core.fetch.storage import content_store

    run = tmp_path / "runs" / "catalog-test"
    run.mkdir(parents=True)
    state = tmp_path / "state"
    return str(run), {content_store.ENV_STATE_DIR: str(state)}


def _ref(**overrides):
    value = {
        "title": "A Deterministic Study of Citation Caches",
        "year": 2024,
        "doi": "10.5555/library.1",
        "authors": [{"given": "Ada", "family": "Lovelace"}],
        "raw_entry": "Lovelace, A. (2024). A Deterministic Study of Citation Caches.",
    }
    value.update(overrides)
    return value


def _resolution(**overrides):
    value = {
        "status": "resolved",
        "identity_state": "resolved_strong_declared",
        "identity": {"scheme": "doi", "value": "10.5555/library.1", "is_strong": True, "class_": "global"},
        "resolution_basis": "declared_identifier",
        "checked_at": "2026-11-03T12:00:00Z",
        "matched_title": "A Deterministic Study of Citation Caches",
        "matched_authors": [{"name": "Ada Lovelace", "given": "Ada", "family": "Lovelace"}],
        "matched_year": 2024,
        "identifiers": {"doi": "10.5555/library.1"},
        "via": "crossref",
        "evidence_payload": {
            "fulltext_links": [{"url": "https://example.test/article.pdf", "content_type": "application/pdf"}],
            "auxiliary_fulltext_links": [],
            "oa_status": "open",
            "fulltext_exists": True,
            "abstract": "A concise abstract.",
            "matched_title": "A Deterministic Study of Citation Caches",
            "work_type": "journal-article",
            "via": "crossref",
            "fulltext_availability": {"status": "available", "scope": "article", "observed_by": "crossref"},
        },
    }
    value.update(overrides)
    return value


def _crossref_receipt_resolution():
    from core.resolve import result_metadata
    from core.resolve.providers import crossref_metadata

    raw = crossref_metadata._fulltext_meta({
        "DOI": "10.5555/library.1",
        "title": ["A Deterministic Study of Citation Caches"],
        "author": [{"given": "Ada", "family": "Lovelace"}],
        "container-title": ["Journal of Useful Results"],
        "short-container-title": ["J. Useful Results"],
        "issued": {"date-parts": [[2024]]},
    })
    projected = result_metadata._meta_subset({
        "via": "crossref+doi.org",
        "matched_title": "A Deterministic Study of Citation Caches",
        **raw,
    })
    return _resolution(
        via="crossref+doi.org",
        matched_title=projected["matched_title"],
        matched_authors=["Lovelace"],
        matched_author_records=projected["matched_author_records"],
        matched_year=projected["matched_year"],
        matched_venue=projected["matched_venue"],
        matched_journal_abbrev=projected["matched_journal_abbrev"],
        selected_metadata_receipt=projected["selected_metadata_receipt"],
    )


def _pubmed_title_alias(**overrides):
    value = {
        "title": "Eine deterministische Studie zu Zitationszwischenspeichern",
        "provider": "pubmed",
        "provider_record_id": "38400123",
        "identifier": {"scheme": "doi", "value": "10.5555/library.1"},
        "source_field": "VernacularTitle",
    }
    value.update(overrides)
    return value


def _resolution_with_pubmed_title_alias(alias=None):
    value = _resolution()
    value["resolved_identifier"] = {
        "type": "doi", "value": "10.5555/library.1", "validated_via": "crossref",
    }
    value["identifiers"] = {"doi": "10.5555/library.1", "pmid": "38400123"}
    aliases = [
        _pubmed_title_alias() if alias is None else alias,
    ]
    value["matched_title_aliases"] = aliases
    value["evidence_payload"]["matched_title_aliases"] = aliases
    return value


def test_record_work_persists_typed_fields_ordered_people_and_append_only_provenance(tmp_path):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    first = catalog.record_work(
        run,
        _ref(),
        metadata={
            "type": "article",
            "journal": "Journal of Useful Results",
            "volume": "12",
            "issue": "3",
            "pages": "31–49",
            "authors": [
                {"given": "Ada", "family": "Lovelace", "orcid": "0000-0001-0000-0001"},
                {"literal": "The Citation Group"},
            ],
            "editors": [{"given": "Grace", "family": "Hopper"}],
        },
        provenance={"kind": "resolve", "provider": "crossref", "identity_state": "resolved_strong_declared"},
        resolution=_resolution(),
        environ=environ,
    )
    second = catalog.record_work(
        run,
        _ref(),
        metadata={"title": "A Deterministic Study of Citation Caches", "authors": ["Ada Lovelace"]},
        provenance={"kind": "fetch", "provider": "publisher"},
        environ=environ,
    )

    assert first["work_id"] == second["work_id"]
    assert first["work_id"].startswith("work-")
    assert first["metadata"]["journal"] == "Journal of Useful Results"
    assert first["metadata"]["authors"][0]["orcid"] == "0000-0001-0000-0001"
    assert first["metadata"]["editors"][0]["family"] == "Hopper"
    assert first["metadata"]["first_author"]["name"] == "Ada Lovelace"
    assert [row["kind"] for row in second["provenance"]] == ["resolve", "fetch"]


def test_resolution_lookup_is_read_only_and_rejects_conflicting_citation_metadata(tmp_path):
    from core.app.library import catalog
    from core.fetch.storage import content_store

    run, environ = _environment(tmp_path)
    content_store.db_path(run, environ)
    assert not __import__("os").path.exists(content_store.db_path(run, environ))
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None
    assert not __import__("os").path.exists(content_store.db_path(run, environ))

    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    cached = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert cached is not None
    assert cached["identity_state"] == "resolved_strong_declared"
    assert "matched_title_aliases" not in cached
    assert "matched_title_aliases" not in cached["evidence_payload"]
    assert cached["match_basis"] == {"scheme": "doi", "key": "doi:10.5555/library.1"}
    assert cached["evidence_payload"]["fulltext_links"][0]["url"] == "https://example.test/article.pdf"
    from core.shared import typed_canonical
    assert hashlib.sha256(typed_canonical.encode(cached["evidence_payload"])).hexdigest()

    assert catalog.lookup_resolution(
        run,
        _ref(title="An Unrelated Book", year=1998, authors=[{"given": "Grace", "family": "Hopper"}]),
        environ=environ,
    ) is None


def test_selected_receipt_cache_roundtrip_preserves_snapshot_and_rejects_mutated_projection(tmp_path):
    from core.app.library import catalog
    from core.selected_metadata_receipt import selected_metadata_receipt_matches

    run, environ = _environment(tmp_path)
    resolution = _crossref_receipt_resolution()
    saved = catalog.record_work(run, _ref(), resolution=resolution, environ=environ)
    cached = catalog.lookup_resolution(run, _ref(), environ=environ)

    assert saved["resolution_cached"] is True
    assert cached is not None
    assert cached["identity"] == resolution["identity"]
    assert cached["matched_author_records"] == [{
        "name": "Ada Lovelace", "given": "Ada", "family": "Lovelace",
    }]
    assert cached["matched_venue"] == "Journal of Useful Results"
    assert cached["matched_journal_abbrev"] == "J. Useful Results"
    receipt = cached["selected_metadata_receipt"]
    assert receipt["venue_variants"] == [
        {
            "metadata_field": "matched_venue",
            "source_field": "container-title[0]",
            "value": "Journal of Useful Results",
        },
        {
            "metadata_field": "matched_journal_abbrev",
            "source_field": "short-container-title[0]",
            "value": "J. Useful Results",
        },
    ]
    assert selected_metadata_receipt_matches(cached) == receipt

    cached["matched_author_records"][0]["family"] = "Byron"
    assert receipt["author_projection"]["records"][0]["family"] == "Lovelace"
    assert selected_metadata_receipt_matches(cached) is None


@pytest.mark.parametrize("native_mismatch", ["authors", "venue_alias"])
def test_stale_selected_receipt_does_not_qualify_after_catalog_roundtrip(
    tmp_path, native_mismatch,
):
    from core.app.library import catalog
    from core.selected_metadata_receipt import selected_metadata_receipt_matches

    run, environ = _environment(tmp_path)
    resolution = _crossref_receipt_resolution()
    if native_mismatch == "authors":
        resolution["matched_author_records"][0]["family"] = "Byron"
    else:
        resolution["matched_journal_abbrev"] = "J. Different Results"
    assert selected_metadata_receipt_matches(resolution) is None

    catalog.record_work(run, _ref(), resolution=resolution, environ=environ)

    cached = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert cached is not None
    assert cached["matched_title"] == _ref()["title"]
    assert cached["selected_metadata_receipt"] == resolution["selected_metadata_receipt"]
    assert "matched_author_records" not in cached
    assert "matched_journal_abbrev" not in cached
    assert selected_metadata_receipt_matches(cached) is None


def test_resolution_cache_roundtrips_same_doi_pubmed_title_alias_in_order(tmp_path):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    canonical_title = _resolution()["matched_title"]
    aliases = [
        {
            "title": "Original English title from Crossref",
            "provider": "crossref",
            "provider_record_id": "10.5555/library.1",
            "identifier": {"scheme": "doi", "value": "10.5555/library.1"},
            "source_field": "original-title[0]",
        },
        _pubmed_title_alias(),
    ]
    resolution = _resolution_with_pubmed_title_alias()
    resolution["matched_title_aliases"] = aliases
    resolution["evidence_payload"]["matched_title_aliases"] = aliases

    saved = catalog.record_work(run, _ref(), resolution=resolution, environ=environ)
    cached = catalog.lookup_resolution(run, _ref(), environ=environ)

    assert saved["resolution_cached"] is True
    assert cached is not None
    assert cached["matched_title"] == canonical_title
    assert cached["evidence_payload"]["matched_title"] == canonical_title
    assert cached["matched_title_aliases"] == aliases
    assert cached["evidence_payload"]["matched_title_aliases"] == aliases


@pytest.mark.parametrize(
    "work_metadata_title",
    [
        _resolution()["matched_title"],
        _pubmed_title_alias()["title"],
    ],
    ids=("canonical-work-metadata", "cited-title-work-metadata"),
)
def test_resolution_lookup_accepts_attested_cited_title_for_unique_doi_work(
    tmp_path, work_metadata_title,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    cited_title = _pubmed_title_alias()["title"]
    resolution = _resolution_with_pubmed_title_alias()
    saved = catalog.record_work(
        run,
        _ref(title=work_metadata_title),
        resolution=resolution,
        environ=environ,
    )
    assert saved["resolution_cached"] is True
    assert saved["metadata"]["title"] == work_metadata_title

    cited_ref = _ref(title=cited_title)
    cached = catalog.lookup_resolution(run, cited_ref, environ=environ)
    assert cached is not None
    assert cached["work_id"] == saved["work_id"]
    assert cached["match_basis"]["scheme"] == "doi"
    assert cached["identity"]["value"] == cited_ref["doi"]
    assert cached["matched_title"] == resolution["matched_title"]
    assert cached["matched_title_aliases"] == [_pubmed_title_alias()]

    assert catalog.lookup_resolution(
        run, _ref(title=cited_title, doi="10.5555/library.2"), environ=environ,
    ) is None
    assert catalog.lookup_resolution(
        run,
        _ref(title=cited_title, authors=[{"given": "Grace", "family": "Hopper"}]),
        environ=environ,
    ) is None
    assert catalog.lookup_resolution(
        run, _ref(title=cited_title, year=1998), environ=environ,
    ) is None


@pytest.mark.parametrize(
    ("aliases", "identifiers", "message"),
    [
        (
            [{**_pubmed_title_alias(), "unexpected": "field"}],
            {"doi": "10.5555/library.1", "pmid": "38400123"},
            "malformed row",
        ),
        (
            [_pubmed_title_alias(), {
                **_pubmed_title_alias(title="Foreign identifier title"),
                "identifier": {"scheme": "doi", "value": "10.5555/foreign"},
            }],
            {"doi": "10.5555/library.1", "pmid": "38400123"},
            "does not bind to the selected identifier",
        ),
        (
            [{**_pubmed_title_alias(), "provider_record_id": "39999999"}],
            {"doi": "10.5555/library.1", "pmid": "38400123"},
            "not in the selected work context",
        ),
    ],
    ids=("malformed-alias-row", "mixed-foreign-identifier", "foreign-native-record"),
)
def test_resolution_cache_rejects_malformed_or_foreign_title_aliases(
    tmp_path, aliases, identifiers, message,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution_with_pubmed_title_alias()
    resolution["identifiers"] = identifiers
    resolution["matched_title_aliases"] = aliases
    resolution["evidence_payload"]["matched_title_aliases"] = aliases

    with pytest.raises(ValueError, match=message):
        catalog.record_work(run, _ref(), resolution=resolution, environ=environ)


def test_resolution_cache_rejects_conflicting_top_level_and_evidence_aliases(tmp_path):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution_with_pubmed_title_alias()
    resolution["matched_title_aliases"] = [
        _pubmed_title_alias(title="A different title for the selected record"),
    ]

    with pytest.raises(ValueError, match="top-level and evidence title aliases disagree"):
        catalog.record_work(run, _ref(), resolution=resolution, environ=environ)


def test_resolution_cache_rejects_alias_only_storage_tampering(tmp_path):
    import sqlite3

    from core.app.library import catalog, catalog_resolution
    from core.fetch.storage import content_store

    run, environ = _environment(tmp_path)
    saved = catalog.record_work(
        run, _ref(), resolution=_resolution_with_pubmed_title_alias(), environ=environ,
    )
    db_path = content_store.db_path(run, environ)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "UPDATE work_resolution_title_aliases SET title=? WHERE work_id=? AND ordinal=0",
            ("Tampered but still typed", saved["work_id"]),
        )
        conn.commit()
    finally:
        conn.close()

    # Strict reading raises; lookup treats the invalid row as not reusable and discards it.
    conn = content_store._connect(run, environ=environ)
    try:
        with pytest.raises(ValueError, match="resolution evidence digest mismatch"):
            catalog_resolution._read_resolution(conn, saved["work_id"], reference=_ref())
    finally:
        conn.close()
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None
    conn = content_store._connect(run, environ=environ)
    try:
        assert catalog_resolution._read_resolution(conn, saved["work_id"], reference=_ref()) is None
    finally:
        conn.close()


def test_library_backup_still_excludes_cached_title_aliases(tmp_path):
    import json
    import zipfile

    from core.app.library import backup, catalog

    run, environ = _environment(tmp_path)
    catalog.record_work(
        run, _ref(), resolution=_resolution_with_pubmed_title_alias(), environ=environ,
    )
    archive = tmp_path / "library-backup.zip"

    backup.export_library(archive, run_dir=run, environ=environ)

    with zipfile.ZipFile(archive) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
    assert manifest["version"] == 3
    assert "matched_title_aliases" not in json.dumps(manifest)


@pytest.mark.parametrize("availability_status", ["available", "unknown"])
def test_openalex_fulltext_availability_reason_is_accepted_but_not_cataloged(
    tmp_path, availability_status,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution(via="openalex_search")
    resolution["evidence_payload"]["via"] = "openalex_search"
    resolution["evidence_payload"]["fulltext_availability"] = {
        "status": availability_status,
        "scope": "article",
        "observed_by": "openalex_search",
        "reason": "OpenAlex full-text discovery result",
    }
    original = deepcopy(resolution)

    saved = catalog.record_work(run, _ref(), resolution=resolution, environ=environ)
    cached = catalog.lookup_resolution(run, _ref(), environ=environ)

    assert saved["resolution_cached"] is True
    assert cached is not None
    assert cached["evidence_payload"]["fulltext_availability"] == {
        "status": availability_status,
        "scope": "article",
        "observed_by": "openalex_search",
    }
    assert resolution == original


@pytest.mark.parametrize(
    "availability",
    [
        {"status": "available", "scope": "article", "observed_by": "openalex_search", "unexpected": "value"},
        {"status": "available", "scope": "article", "observed_by": "openalex_search", "reason": 7},
    ],
    ids=("unknown-availability-field", "nontext-reason"),
)
def test_openalex_fulltext_availability_rejects_unsupported_reason_shapes(tmp_path, availability):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution(via="openalex_search")
    resolution["evidence_payload"]["via"] = "openalex_search"
    resolution["evidence_payload"]["fulltext_availability"] = availability

    message = (
        "full-text availability reason must be text"
        if "reason" in availability
        else "full-text availability contains unsupported fields"
    )
    with pytest.raises(ValueError, match=message):
        catalog.record_work(run, _ref(), resolution=resolution, environ=environ)


@pytest.mark.parametrize(
    ("ref_authors", "matched_authors"),
    [
        ([{"name": "Rao, K."}], [{"name": "Rao, K."}]),
        (
            [{"given": "Ana", "family": "de la Cruz"}],
            [{"given": "A.", "family": "de la Cruz"}],
        ),
    ],
    ids=("family-first-display-name", "structured-compound-family"),
)
def test_resolution_lookup_accepts_matching_family_first_and_compound_surnames(
    tmp_path, ref_authors, matched_authors,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    ref = _ref(authors=ref_authors)
    catalog.record_work(
        run,
        ref,
        resolution=_resolution(matched_authors=matched_authors),
        environ=environ,
    )

    assert catalog.lookup_resolution(run, ref, environ=environ) is not None


@pytest.mark.parametrize(
    ("stored_author", "lookup_author", "matched_author"),
    [
        (
            {"given": "K.", "family": "Rao"},
            {"given": "K.", "family": "Rao"},
            {"given": "K.", "family": "Smith"},
        ),
        (
            {"given": "A.", "family": "de la Cruz"},
            {"given": "A.", "family": "de la Rosa"},
            {"given": "A.", "family": "de la Cruz"},
        ),
    ],
    ids=("different-family", "same-prefix-compound-family"),
)
def test_resolution_lookup_rejects_full_surname_mismatches(
    tmp_path, stored_author, lookup_author, matched_author,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    stored_ref = _ref(authors=[stored_author])
    catalog.record_work(
        run,
        stored_ref,
        resolution=_resolution(matched_authors=[matched_author]),
        environ=environ,
    )

    lookup_ref = _ref(authors=[lookup_author])
    assert catalog.lookup_resolution(run, lookup_ref, environ=environ) is None


@pytest.mark.parametrize(
    ("stored_surname", "lookup_surname", "expected_hit"),
    [
        ("de la Cruz", "de la Cruz", True),
        ("Rao", "Smith", False),
    ],
    ids=("authorless-compound-hint-hit", "authorless-different-hint-miss"),
)
def test_authorless_records_compare_canonical_surname_hints(
    tmp_path, stored_surname, lookup_surname, expected_hit,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    stored_ref = _ref(authors=[], ay_surname=stored_surname)
    catalog.record_work(
        run,
        stored_ref,
        resolution=_resolution(matched_authors=[]),
        environ=environ,
    )

    lookup_ref = _ref(authors=[], ay_surname=lookup_surname)
    cached = catalog.lookup_resolution(run, lookup_ref, environ=environ)
    assert (cached is not None) is expected_hit


@pytest.mark.parametrize("provider", ["europepmc", "semantic_scholar"])
def test_provider_fulltext_link_metadata_roundtrips_and_can_be_rerecorded(
    tmp_path, provider,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    if provider == "europepmc":
        from core.resolve.providers import europepmc

        converted = europepmc._epmc_fulltext_meta({
            "isOpenAccess": "Y",
            "fullTextUrlList": {"fullTextUrl": [{
                "url": "https://europepmc.org/articles/PMC12345/pdf",
                "documentStyle": "pdf",
                "availability": "Open access",
                "site": "europepmc",
            }]},
        })
        expected_url = "https://europepmc.org/articles/PMC12345/pdf"
        expected_availability = "Open access"
        expected_site = "europepmc"
    else:
        from core.resolve import service
        from core.resolve.providers import semantic_scholar

        converted = semantic_scholar._fulltext_meta(service, {
            "externalIds": {"DOI": "10.5555/library.1"},
            "openAccessPdf": {
                "url": "https://pdf.semanticscholar.org/library.1.pdf",
                "status": "GOLD",
            },
            "isOpenAccess": True,
        })
        expected_url = "https://pdf.semanticscholar.org/library.1.pdf"
        expected_availability = "GOLD"
        expected_site = None

    evidence = {
        "fulltext_links": converted["fulltext_links"],
        "auxiliary_fulltext_links": [],
        "oa_status": converted["oa_status"],
        "fulltext_exists": converted["fulltext_exists"],
        "abstract": None,
        "matched_title": _ref()["title"],
        "work_type": converted.get("work_type"),
        "via": provider,
    }
    resolution = _resolution(via=provider, evidence_payload=evidence)

    saved = catalog.record_work(run, _ref(), resolution=resolution, environ=environ)
    assert saved["resolution_cached"] is True
    cached = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert cached is not None
    link = next(
        row for row in cached["evidence_payload"]["fulltext_links"]
        if row["url"] == expected_url
    )
    assert link["availability"] == expected_availability
    if expected_site is not None:
        assert link["site"] == expected_site

    rerecorded = catalog.record_work(run, _ref(), resolution=cached, environ=environ)
    assert rerecorded["resolution_cached"] is True
    reread = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert reread is not None
    link = next(
        row for row in reread["evidence_payload"]["fulltext_links"]
        if row["url"] == expected_url
    )
    assert link["availability"] == expected_availability
    if expected_site is not None:
        assert link["site"] == expected_site


@pytest.mark.parametrize("intended_application", ["text-mining", None])
def test_crossref_link_intended_application_roundtrips_and_can_be_rerecorded(
    tmp_path, intended_application,
):
    from core.app.library import catalog
    from core.resolve.providers import crossref_metadata

    run, environ = _environment(tmp_path)
    source_link = {
        "URL": "https://publisher.example/article.pdf",
        "content-type": "application/pdf",
    }
    if intended_application is not None:
        source_link["intended-application"] = intended_application
    converted = crossref_metadata._fulltext_meta({
        "DOI": "10.5555/library.1",
        "type": "journal-article",
        "link": [source_link],
    })
    publisher_link = next(
        link for link in converted["fulltext_links"]
        if link["url"] == source_link["URL"]
    )
    assert publisher_link["intended_application"] == intended_application
    evidence = {
        "fulltext_links": converted["fulltext_links"],
        "auxiliary_fulltext_links": [],
        "oa_status": converted["oa_status"],
        "fulltext_exists": converted["fulltext_exists"],
        "abstract": None,
        "matched_title": _ref()["title"],
        "work_type": converted.get("work_type"),
        "via": "crossref",
    }
    resolution = _resolution(via="crossref", evidence_payload=evidence)

    saved = catalog.record_work(run, _ref(), resolution=resolution, environ=environ)
    assert saved["resolution_cached"] is True
    cached = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert cached is not None
    link = next(
        row for row in cached["evidence_payload"]["fulltext_links"]
        if row["url"] == source_link["URL"]
    )
    if intended_application is None:
        assert "intended_application" not in link
    else:
        assert link["intended_application"] == intended_application

    rerecorded = catalog.record_work(run, _ref(), resolution=cached, environ=environ)
    assert rerecorded["resolution_cached"] is True
    reread = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert reread is not None
    link = next(
        row for row in reread["evidence_payload"]["fulltext_links"]
        if row["url"] == source_link["URL"]
    )
    if intended_application is None:
        assert "intended_application" not in link
    else:
        assert link["intended_application"] == intended_application


@pytest.mark.parametrize("link_extra", [
    {"intended_application": 7},
    {"unsupported_link_field": "must remain rejected"},
])
def test_resolution_link_validation_rejects_invalid_or_unknown_fields(
    tmp_path, link_extra,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution()
    resolution["evidence_payload"]["fulltext_links"] = [
        {"url": "https://publisher.example/article.pdf", **link_extra}
    ]
    with pytest.raises(ValueError):
        catalog.record_work(run, _ref(), resolution=resolution, environ=environ)


@pytest.mark.parametrize("canonical_host", [True, False, None])
def test_resolution_cache_roundtrip_preserves_canonical_host_boolean(
    tmp_path, canonical_host,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution()
    link = {"url": "https://example.test/canonical.pdf"}
    context = {"provider": "europepmc"}
    if canonical_host is not None:
        context["canonical_host"] = canonical_host
    link["identity_context"] = context
    resolution["evidence_payload"]["fulltext_links"] = [link]

    saved = catalog.record_work(run, _ref(), resolution=resolution, environ=environ)
    assert saved["resolution_cached"] is True
    cached = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert cached is not None
    context = cached["evidence_payload"]["fulltext_links"][0]["identity_context"]
    if canonical_host is None:
        assert "canonical_host" not in context
    else:
        assert context["canonical_host"] is canonical_host

    rerecorded = catalog.record_work(run, _ref(), resolution=cached, environ=environ)
    assert rerecorded["resolution_cached"] is True
    reread = catalog.lookup_resolution(run, _ref(), environ=environ)
    assert reread is not None
    context = reread["evidence_payload"]["fulltext_links"][0]["identity_context"]
    if canonical_host is None:
        assert "canonical_host" not in context
    else:
        assert context["canonical_host"] is canonical_host


@pytest.mark.parametrize("link_collection", ["fulltext_links", "auxiliary_fulltext_links"])
def test_canonical_url_link_context_is_validated_but_not_cached(
    tmp_path, link_collection,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    resolution = _resolution()
    resolution["evidence_payload"][link_collection] = [{
        "url": "https://publisher.example/article.pdf",
        "identity_context": {
            "provider": "crossref",
            "canonical_url": "https://publisher.example/article",
        },
    }]
    original = deepcopy(resolution)

    saved = catalog.record_work(
        run,
        _ref(),
        metadata={"journal": "Journal of Useful Results"},
        provenance={"kind": "resolve", "provider": "crossref"},
        resolution=resolution,
        environ=environ,
    )

    assert saved["resolution_cached"] is False
    assert saved["metadata"]["journal"] == "Journal of Useful Results"
    assert [row["kind"] for row in saved["provenance"]] == ["resolve"]
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None
    assert resolution == original


@pytest.mark.parametrize("link_collection", ["fulltext_links", "auxiliary_fulltext_links"])
@pytest.mark.parametrize("merge_mode", ["concordant", "conflicting", "provenance_only"])
def test_merged_link_annotations_are_validated_and_not_cached(
    tmp_path, link_collection, merge_mode,
):
    from core.app.library import catalog
    from core.resolve.service import _merge_fulltext_links

    run, environ = _environment(tmp_path)
    ref = _ref()
    catalog.record_work(run, ref, resolution=_resolution(), environ=environ)

    first = {"url": "https://publisher.example/article.pdf", "discovered_via": "crossref"}
    second = {"url": "https://publisher.example/article.pdf", "discovered_via": "openalex"}
    if merge_mode != "provenance_only":
        first["identity_context"] = {
            "title": "A Deterministic Study of Citation Caches",
            "provider": "crossref",
            "identifiers": {"doi": "10.5555/library.1"},
        }
        second["identity_context"] = {
            "title": (
                "A Different Work"
                if merge_mode == "conflicting"
                else "A Deterministic Study of Citation Caches"
            ),
            "provider": "openalex",
            "identifiers": {"doi": "10.5555/library.1"},
        }
    merged = _merge_fulltext_links([first], [second])
    assert len(merged) == 1
    if merge_mode == "provenance_only":
        assert merged[0]["provenance"] == ["crossref", "openalex"]
    else:
        assert len(merged[0]["identity_contexts"]) == 2
        assert merged[0]["identity_context_conflict"] is (merge_mode == "conflicting")

    resolution = _resolution()
    resolution["evidence_payload"][link_collection] = merged
    original = deepcopy(resolution)
    saved = catalog.record_work(
        run,
        ref,
        metadata={"journal": "Journal of Useful Results"},
        provenance={"kind": "resolve", "provider": "crossref"},
        resolution=resolution,
        environ=environ,
    )

    assert saved["resolution_cached"] is False
    assert saved["metadata"]["journal"] == "Journal of Useful Results"
    assert any(row["kind"] == "resolve" for row in saved["provenance"])
    assert catalog.lookup_resolution(run, ref, environ=environ) is None
    assert resolution == original


@pytest.mark.parametrize(
    ("annotation", "value", "message"),
    [
        ("identity_contexts", None, "identity contexts"),
        ("identity_contexts", [], "identity contexts"),
        ("identity_contexts", [{}], "identity contexts"),
        ("identity_contexts", [None], "identity context is invalid"),
        (
            "identity_contexts",
            [{"provider": "crossref"}, {"official": "yes"}],
            "official must be boolean",
        ),
        (
            "identity_contexts",
            [{"provider": "crossref"}, {"unsupported_context_field": "x"}],
            "identity context is invalid",
        ),
        (
            "identity_contexts",
            [{"provider": "crossref"}, {"identifiers": ["10.5555/library.1"]}],
            "resolution link identifiers are invalid",
        ),
        ("identity_context_conflict", 0, "identity context conflict must be boolean"),
        ("identity_context_conflict", None, "identity context conflict must be boolean"),
        ("provenance", None, "resolution link provenance is invalid"),
        ("provenance", [], "resolution link provenance is invalid"),
        ("provenance", ["  "], "resolution link provenance is invalid"),
        ("provenance", [None], "resolution link provenance is invalid"),
        ("unsupported_merge_field", "x", "unsupported fields"),
    ],
)
def test_resolution_link_merged_annotations_reject_invalid_values(
    tmp_path, annotation, value, message,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution()
    resolution["evidence_payload"]["fulltext_links"] = [{
        "url": "https://publisher.example/article.pdf",
        annotation: value,
    }]

    with pytest.raises(ValueError, match=message):
        catalog.record_work(run, _ref(), resolution=resolution, environ=environ)


def test_tac_provider_context_is_validated_and_kept_out_of_resolution_cache(tmp_path):
    from core.app.library import catalog
    from core.resolve.providers import tac

    run, environ = _environment(tmp_path)
    ref = {
        "title": tac.TITLE,
        "year": 2009,
        "raw_entry": f"Bentivogli et al. (2009). {tac.TITLE}.",
    }
    provider_result = tac.discover(ref)
    assert provider_result["status"] == "resolved"

    resolution = _resolution()
    resolution["evidence_payload"] = {
        "fulltext_links": deepcopy(provider_result["fulltext_links"]),
        "auxiliary_fulltext_links": [],
        "oa_status": provider_result["oa_status"],
        "fulltext_exists": provider_result["fulltext_exists"],
        "abstract": provider_result["abstract"],
        "matched_title": provider_result["matched_title"],
        "work_type": provider_result["work_type"],
        "via": provider_result["via"],
    }
    original = deepcopy(resolution)

    saved = catalog.record_work(
        run,
        _ref(),
        metadata={"journal": "Journal of Useful Results"},
        provenance={"kind": "resolve", "provider": "tac_search"},
        resolution=resolution,
        environ=environ,
    )

    assert saved["resolution_cached"] is False
    assert saved["metadata"]["journal"] == "Journal of Useful Results"
    assert [row["kind"] for row in saved["provenance"]] == ["resolve"]
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None
    assert resolution == original


@pytest.mark.parametrize(
    "context_extra",
    [
        {"official": "yes"},
        {"official_document_relation": 7},
        {"landing_page_url": "ftp://provider.example/paper"},
        {"expected_document_title": 7},
        {"first_author": 7},
    ],
)
def test_resolution_link_context_rejects_malformed_official_proof_fields(
    tmp_path, context_extra,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution()
    resolution["evidence_payload"]["fulltext_links"] = [{
        "url": "https://publisher.example/article.pdf",
        "identity_context": {"provider": "tac_search", **context_extra},
    }]

    with pytest.raises(ValueError):
        catalog.record_work(run, _ref(), resolution=resolution, environ=environ)


@pytest.mark.parametrize(
    "context_extra",
    [
        {"canonical_url": 7},
        {"canonical_url": "ftp://publisher.example/article"},
        {"canonical_url": "/relative/article"},
        {"unsupported_context_field": "must remain rejected"},
    ],
)
def test_resolution_link_context_rejects_invalid_canonical_url_or_unknown_fields(
    tmp_path, context_extra,
):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution()
    resolution["evidence_payload"]["fulltext_links"] = [{
        "url": "https://publisher.example/article.pdf",
        "identity_context": {"provider": "crossref", **context_extra},
    }]

    with pytest.raises(ValueError):
        catalog.record_work(run, _ref(), resolution=resolution, environ=environ)


def test_resolution_link_context_accepts_null_canonical_url(tmp_path):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    resolution = _resolution()
    resolution["evidence_payload"]["fulltext_links"] = [{
        "url": "https://publisher.example/article.pdf",
        "identity_context": {"provider": "crossref", "canonical_url": None},
    }]

    saved = catalog.record_work(run, _ref(), resolution=resolution, environ=environ)

    assert saved["resolution_cached"] is True
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is not None


def test_invalid_or_weak_resolution_is_not_persisted(tmp_path):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    candidate = _resolution(identity_state="candidate", identity={"scheme": "doi", "value": "10.5555/library.1", "is_strong": False, "class_": "global"})
    saved = catalog.record_work(run, _ref(), resolution=candidate, environ=environ)
    assert saved["resolution_cached"] is False
    assert catalog.lookup_resolution(run, _ref(), environ=environ) is None


def test_book_chapters_sharing_isbn_keep_distinct_work_identities(tmp_path):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    isbn = "9780306406157"
    first = catalog.record_work(
        run,
        _ref(title="First Chapter", doi=None, year=2020, source_kind="chapter"),
        metadata={"source_kind": "chapter", "isbn": isbn, "booktitle": "Collected Studies"},
        environ=environ,
    )
    second = catalog.record_work(
        run,
        _ref(title="Second Chapter", doi=None, year=2020, source_kind="chapter"),
        metadata={"source_kind": "chapter", "isbn": isbn, "booktitle": "Collected Studies"},
        environ=environ,
    )
    assert first["work_id"] != second["work_id"]


def test_resolution_lookup_misses_when_two_works_share_a_weak_alias(tmp_path):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    first_ref = _ref()
    catalog.record_work(run, first_ref, resolution=_resolution(), environ=environ)
    second_ref = _ref(doi="10.5555/library.2")
    second_resolution = _resolution(
        identity={"scheme": "doi", "value": "10.5555/library.2", "is_strong": True, "class_": "global"}
    )
    catalog.record_work(run, second_ref, resolution=second_resolution, environ=environ)

    no_identifier = _ref(doi=None)
    assert catalog.lookup_resolution(run, no_identifier, environ=environ) is None


def test_lower_trust_import_and_parsed_reference_do_not_replace_resolved_metadata(tmp_path):
    from core.app.library import catalog
    from core.fetch.storage import content_store

    run, environ = _environment(tmp_path)
    catalog.record_work(
        run,
        _ref(),
        metadata={"title": "A Deterministic Study of Citation Caches", "authors": ["Ada Lovelace"], "journal": "Trusted Journal"},
        provenance={"kind": "resolve", "provider": "crossref"},
        environ=environ,
    )
    catalog.record_work(
        run,
        _ref(),
        metadata={"title": "Imported Different Title", "authors": ["Grace Hopper"], "journal": "Untrusted Journal"},
        provenance={"kind": "bibtex_import", "origin": "import.bib"},
        environ=environ,
    )
    content_store.record_parsed_text(
        run,
        _ref(title="Parsed source heading", authors=[{"given": "Grace", "family": "Hopper"}]),
        "abstract",
        "crossref",
        "Retained parsed abstract.",
        environ=environ,
    )

    item = catalog.inventory(run, environ=environ)["items"][0]
    assert item["title"] == "A Deterministic Study of Citation Caches"
    assert item["journal"] == "Trusted Journal"
    assert item["authors"][0]["name"] == "Ada Lovelace"


def test_low_trust_import_cannot_add_a_raw_entry_cache_alias_to_a_resolved_work(tmp_path):
    from core.app.library import catalog

    run, environ = _environment(tmp_path)
    catalog.record_work(run, _ref(), resolution=_resolution(), environ=environ)
    catalog.record_work(
        run,
        {"doi": "10.5555/library.1"},
        metadata={
            "title": "Untrusted imported candidate",
            "raw_entry": "Untrusted raw entry with no title support",
        },
        provenance={"kind": "bibtex_import", "origin": "candidate.bib"},
        environ=environ,
    )

    assert catalog.lookup_resolution(
        run,
        {"raw_entry": "Untrusted raw entry with no title support"},
        environ=environ,
    ) is None


def test_delete_originals_keeps_parsed_cache_and_catalogue_metadata(tmp_path):
    from core.app.library import catalog
    from core.fetch.storage import content_store

    run, environ = _environment(tmp_path)
    source = tmp_path / "supplied.pdf"
    source.write_bytes(b"%PDF-1.4 original")
    archived = content_store.archive_user_original(
        run, str(source), ref=_ref(), supplied_via="manual_upload", supplied_by="user", move=False, environ=environ,
    )
    assert archived is not None
    parsed = content_store.record_parsed_text(
        run, _ref(), "fulltext", "user", "retained parsed evidence",
        library_item_id=archived["library_item_id"], environ=environ,
    )
    assert parsed is not None

    result = catalog.delete_originals(run, environ=environ)
    assert result["originals"] == 1
    assert result["files_deleted"] == 1
    inventory = catalog.inventory(run, environ=environ, limit=10)
    item = inventory["items"][0]
    assert item["original_available"] is False
    assert item["originals"][0]["sha256"] == hashlib.sha256(b"%PDF-1.4 original").hexdigest()
    assert item["contents"][0]["reusable"] is True
    assert item["contents"][0]["path"] is not None


def test_delete_originals_retries_only_owned_quarantine_bytes(tmp_path, monkeypatch):
    from pathlib import Path

    from core.app.library import catalog
    from core.fetch.storage import content_store

    run, environ = _environment(tmp_path)
    source = tmp_path / "retry-original.pdf"
    source.write_bytes(b"retry-safe original bytes")
    archived = content_store.archive_user_original(
        run, str(source), ref=_ref(), supplied_via="manual_upload", move=False, environ=environ,
    )
    original_unlink = Path.unlink
    injected = {"failed": False}

    def fail_once(path, *args, **kwargs):
        if path.parent.name == "library-delete" and path.name.startswith("original-") and not injected["failed"]:
            injected["failed"] = True
            raise OSError("simulated transient file lock")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_once)
    first = catalog.delete_originals(run, environ=environ)
    assert first["cleanup_pending"] == 1
    pending = list((Path(content_store.storage_root(run, environ)) / "quarantine" / "library-delete").glob("original-*"))
    assert len(pending) == 1
    monkeypatch.undo()

    second = catalog.delete_originals(run, environ=environ)
    assert second["originals"] == 0
    assert second["cleanup_retried"] == 1
    assert second["files_deleted"] == 1
    assert second["cleanup_pending"] == 0
    assert pending[0].exists() is False
    assert source.read_bytes() == b"retry-safe original bytes"


def test_browser_source_metadata_uses_strong_recovered_bibliography_without_rewriting_citation():
    from copy import deepcopy
    from core.app.library import catalog
    ref = _ref(title="A wrong parsed heading", year=2019)
    original = deepcopy(ref)
    resolved = _resolution(matched_title="A recovered source heading", matched_year=2024,
                           matched_authors=[{"given": "Jane", "family": "Doe"}])
    fields = {"title": "A recovered source heading", "year": 2024,
              "authors": [{"given": "Jane", "family": "Doe"}], "doi": ref["doi"]}
    normalized = catalog.validate_source_metadata_identity(ref, resolved, fields)
    assert normalized["title"] == fields["title"]
    assert normalized["year"] == 2024
    assert normalized["authors"][0]["family"] == "Doe"
    assert ref == original
    with pytest.raises(ValueError, match="doi conflicts"):
        catalog.validate_source_metadata_identity(ref, resolved, {**fields, "doi": "10.5555/different"})


def test_source_year_conflict_explains_both_recorded_years_without_changing_reference():
    from core.app.library import catalog

    ref = _ref(title="The Matthew effect in science", year=1968, ay_year=1979)
    original = deepcopy(ref)
    with pytest.raises(ValueError) as error:
        catalog.validate_source_metadata_identity(ref, {"status": "unverified"}, {"year": 1968})

    assert str(error.value) == (
        "Source year conflict: supplied 1968; recorded 1968, 1979. "
        "Review metadata and reference."
    )
    assert ref == original


def test_nih_webpage_capture_brand_suffix_preserves_cited_title_and_reference():
    from core.app.library import catalog

    title = "High-Risk, High-Reward Research (HRHR)"
    url = "https://commonfund.nih.gov/highrisk"
    ref = _ref(title=title, url=url, source_kind="webpage_like", doi=None)
    original = deepcopy(ref)
    source_metadata = {
        "title": f"{title} | NIH Common Fund",
        "url": url,
        "source_kind": "webpage_like",
        "entry_type": "online",
    }

    normalized = catalog.validate_source_metadata_identity(ref, None, source_metadata)

    assert normalized["title"] == source_metadata["title"]
    assert ref == original


@pytest.mark.parametrize(
    ("ref_changes", "metadata_changes", "resolution_changes", "error"),
    [
        ({}, {"url": "https://commonfund.nih.gov/other"}, {}, "title conflicts"),
        ({}, {"url": None}, {}, "title conflicts"),
        ({}, {"source_kind": "article"}, {}, "title conflicts"),
        ({"source_kind": "article"}, {}, {}, "title conflicts"),
        ({}, {"title": "High-Risk Research (HRHR) | NIH Common Fund"}, {}, "title conflicts"),
        ({}, {}, {"matched_title": "A substantively different resolved title"}, "title conflicts"),
        ({}, {"doi": "10.5555/different"}, {}, "doi conflicts"),
        (
            {"title": "気候報告 2024", "url": "https://example.test/annual"},
            {
                "title": "金融報告 2024 | Example Foundation",
                "url": "https://example.test/annual",
            },
            {"matched_title": "気候報告 2024"},
            "title conflicts",
        ),
        (
            {
                "title": "Annual research report",
                "url": "https://example.test/annual;edition=original",
            },
            {
                "title": "Annual research report | Example Foundation",
                "url": "https://example.test/annual;edition=retraction",
            },
            {"matched_title": "Annual research report"},
            "title conflicts",
        ),
    ],
)
def test_nih_webpage_title_brand_suffix_rejects_nonmatching_identity(
    ref_changes, metadata_changes, resolution_changes, error,
):
    from core.app.library import catalog

    title = "High-Risk, High-Reward Research (HRHR)"
    url = "https://commonfund.nih.gov/highrisk"
    ref = _ref(title=title, url=url, source_kind="webpage_like", doi=None)
    metadata = {
        "title": f"{title} | NIH Common Fund",
        "url": url,
        "source_kind": "webpage_like",
        "entry_type": "online",
    }
    ref.update(ref_changes)
    metadata.update(metadata_changes)
    resolved = _resolution(matched_title=title, matched_year=2024)
    resolved.update(resolution_changes)

    with pytest.raises(ValueError, match=error):
        catalog.validate_source_metadata_identity(ref, resolved, metadata)


def test_a_work_can_be_deleted_again_after_an_unfinished_cleanup(tmp_path, monkeypatch):
    from pathlib import Path

    from core.app.library import catalog
    from core.fetch.storage import content_store

    run, environ = _environment(tmp_path)
    source = tmp_path / "in-use.pdf"
    source.write_bytes(b"bytes kept open by a reader")
    staging = Path(content_store.storage_root(run, environ)) / "quarantine" / "library-delete"

    def archive_and_delete():
        content_store.archive_user_original(
            run, str(source), ref=_ref(), supplied_via="manual_upload", move=False, environ=environ,
        )
        work_id = catalog.inventory(run, environ=environ, limit=10)["items"][0]["work_id"]
        return catalog.delete_works(run, [work_id], environ=environ)

    original_unlink = Path.unlink

    def in_use(path, *args, **kwargs):
        if path.parent == staging:
            raise OSError("file in use")
        return original_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", in_use)
        assert archive_and_delete()["cleanup_pending"] == 1
        # The leftover used to refuse this one with "already has a pending deletion".
        second = archive_and_delete()
    assert (second["works_deleted"], second["cleanup_pending"]) == (1, 1)
    assert len(list(staging.iterdir())) == 2

    third = archive_and_delete()

    assert (third["works_deleted"], third["cleanup_pending"]) == (1, 0)
    assert list(staging.iterdir()) == []


def test_cleanup_keeps_staged_files_of_works_still_in_the_catalogue(tmp_path):
    from pathlib import Path

    from core.app.library import catalog
    from core.fetch.storage import content_store

    run, environ = _environment(tmp_path)
    root = Path(content_store.storage_root(run, environ))
    works = []
    for number in (1, 2):
        source = tmp_path / f"{number}.pdf"
        source.write_bytes(b"original %d" % number)
        doi = f"10.5555/library.{number}"
        content_store.archive_user_original(
            run, str(source), ref=_ref(doi=doi, title=f"Study number {number} of caches"),
            supplied_via="manual_upload", move=False, environ=environ,
        )
    items = catalog.inventory(run, environ=environ, limit=10)["items"]
    works = [item["work_id"] for item in items]
    assert len(works) == 2
    # A deletion stopped between moving the file and committing: the row still names it.
    conn = content_store._connect(run, environ)
    try:
        relative = conn.execute(
            "SELECT stored_relpath FROM library_items WHERE work_id=?", (works[1],)
        ).fetchone()[0]
    finally:
        conn.close()
    token = hashlib.sha256(relative.encode("utf-8")).hexdigest()
    staging = root / "quarantine" / "library-delete"
    staging.mkdir(parents=True, exist_ok=True)
    stranded = staging / f"work-{token}_{Path(relative).name}"
    (root / relative).replace(stranded)

    catalog.delete_works(run, [works[0]], environ=environ)

    assert stranded.is_file()


def test_using_a_source_again_does_not_lengthen_its_history(tmp_path, monkeypatch):
    from core.app.library import catalog
    from core.fetch.storage import content_store

    run_dir, environ = _environment(tmp_path)
    clock = iter(f"2026-12-{day:02d}T10:00:00+00:00" for day in range(1, 29))
    now = [next(clock)]
    monkeypatch.setattr(content_store, "_now", lambda: now[0])

    def record(**provenance):
        saved = catalog.record_work(run_dir, _ref(), provenance=provenance, environ=environ)
        now[0] = next(clock)
        return [(row["kind"], row["content_sha256"], row["recorded_at"][8:10]) for row in saved["provenance"]]

    resolved = {"kind": "resolve", "provider": "crossref"}
    fetched = {"kind": "fetch", "provider": "europepmc"}
    for day in range(1, 6):
        history = record(**resolved, checked_at=f"2026-12-{day:02d}T09:00:00+00:00")
    assert history == [("resolve", None, "01"), ("resolve", None, "05")]

    # Another content is another fact, and it stays between the two.
    record(**fetched, content_sha256="a" * 64)
    record(**fetched, content_sha256="b" * 64)
    record(**fetched, content_sha256="a" * 64)
    history = record(**fetched, content_sha256="a" * 64)
    assert history == [
        ("resolve", None, "01"), ("resolve", None, "05"),
        ("fetch", "a" * 64, "06"), ("fetch", "b" * 64, "07"), ("fetch", "a" * 64, "09"),
    ]
