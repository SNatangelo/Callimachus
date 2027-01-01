# tests/test_providers_zenodo.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import json
import urllib.error

import pytest

from core.infra.db.fetch_candidates import _candidate
from core.resolve import providers
from core.resolve.providers import zenodo


def _record(
    *,
    record_id=9,
    doi="10.1234/example",
    title="Exact Paper Title",
    kind="publication",
    access="open",
    creator="Smith, Jane",
    year="2024-01-01",
    files=None,
):
    return {
        "id": record_id,
        "doi": doi,
        "links": {"self_html": f"https://zenodo.org/records/{record_id}"},
        "metadata": {
            "access_right": access,
            "resource_type": {"type": kind},
            "title": title,
            "creators": [{"name": creator}],
            "publication_date": year,
        },
        "files": files if files is not None else [{
            "key": "paper.pdf",
            "checksum": "md5:abc",
            "links": {
                "content": (
                    f"https://zenodo.org/records/{record_id}/files/paper.pdf"
                )
            },
        }],
    }


def _get(records, seen=None, *, status=200):
    def get(url, **kwargs):
        if seen is not None:
            seen.append((url, kwargs))
        body = json.dumps({"hits": {"hits": records}}).encode()
        return status, body

    return get


def _items(ref, records, *, seen=None):
    return zenodo.candidate_items(
        ref,
        get_fn=_get(records, seen),
        normalize_doi=lambda value: value,
        environ={"ZENODO_ACCESS_TOKEN": "TOKEN"},
    )


def test_exact_doi_is_token_gated_and_never_leaks_token():
    seen = []
    assert zenodo.candidate_items(
        {"doi": "10.1234/example"},
        get_fn=_get([_record()], seen),
        normalize_doi=lambda value: value,
        environ={},
    ) == []

    token = "ZENODO-SECRET"
    items = zenodo.candidate_items(
        {"doi": "https://doi.org/10.1234/EXAMPLE"},
        get_fn=_get([_record()], seen),
        normalize_doi=lambda value: value,
        environ={"ZENODO_ACCESS_TOKEN": token},
    )

    assert len(items) == 1
    assert items[0]["content_version"] == "preprint"
    assert items[0]["identity_context"]["identifiers"]["doi"] == "10.1234/example"
    assert "all_versions=true" in seen[-1][0]
    assert "q=doi%3A%2210.1234%2Fexample%22" in seen[-1][0]
    assert seen[-1][1]["headers_extra"] == {
        "Authorization": f"Bearer {token}"
    }
    assert token not in seen[-1][0]
    assert token not in repr(items)


def test_doi_miss_does_not_repeat_discovery_by_title():
    seen = []
    result = zenodo.candidate_items(
        {
            "doi": "10.1234/missing",
            "title": "Exact Paper Title",
            "ay_surname": "Smith",
            "year": 2024,
        },
        get_fn=_get([], seen),
        normalize_doi=lambda value: value,
        environ={"ZENODO_ACCESS_TOKEN": "TOKEN"},
    )

    assert result == []
    assert len(seen) == 1
    assert "q=doi%3A%2210.1234%2Fmissing%22" in seen[0][0]
    assert "title%3A" not in seen[0][0]


def test_registry_exposes_zenodo_only_in_the_preprint_group():
    environ = {
        "CITATION_VERIFIER_FETCH_PROVIDERS": "zenodo",
        "ZENODO_ACCESS_TOKEN": "TOKEN",
    }
    standard = providers.enabled_modules(environ=environ)
    preprints = providers.enabled_modules(
        preprint_resolvers=True, environ=environ
    )
    assert all(module.NAME != "zenodo" for module in standard)
    assert [module.NAME for module in preprints] == ["zenodo"]


def test_title_route_requires_exact_title_and_author_or_year_corroboration():
    legacy_ref = {
        "title": "Exact Paper Title",
        "ay_surname": "Smith",
        "year": 2024,
    }
    structured_ref = {
        "title": "Exact Paper Title",
        "raw_entry": (
            "@article{hm-zenodo-9, author={Jane Smith}, "
            "title={Exact Paper Title}, year={2024}}"
        ),
        "authors": ["Jane Smith"],
        "first_author": "Smith",
    }
    items = _items(legacy_ref, [_record(doi="10.5281/zenodo.123")])
    structured_items = _items(structured_ref, [_record(doi="10.5281/zenodo.123")])

    assert len(items) == 1
    assert len(structured_items) == 1
    context = items[0]["identity_context"]
    assert context["first_author"] == "smith"
    assert context["year"] == 2024
    assert context["identifiers"]["zenodo_doi"] == "10.5281/zenodo.123"
    assert "doi" not in context["identifiers"]
    _candidate({**items[0], "queue_index": 0, "batch_index": 0})

    seen = []
    assert not _items(
        {"title": "Exact Paper Title"}, [_record()], seen=seen
    )
    assert seen == []
    assert not _items({**legacy_ref, "ay_surname": "Jones"}, [_record()])
    assert not _items({**structured_ref, "ay_surname": "Jones"}, [_record()])
    assert not _items({**legacy_ref, "year": 2010}, [_record()])
    assert not _items({**legacy_ref, "title": "Other Paper Title"}, [_record()])


def test_parse_projected_first_author_rejects_wrong_zenodo_author_when_year_matches():
    ref = {
        "title": "Exact Paper Title",
        "raw_entry": (
            "@article{hm-zenodo-9, author={Jane Smith}, "
            "title={Exact Paper Title}, year={2024}}"
        ),
        "authors": ["Jane Smith"],
        "first_author": "Smith",
        "year": 2024,
    }

    assert not _items(ref, [_record(creator="Jones, Jane")])


@pytest.mark.parametrize(
    "record",
    (
        _record(kind="dataset"),
        _record(access="restricted"),
        _record(files=[{
            "key": "supplement.pdf",
            "links": {"content": "https://zenodo.org/files/supplement.pdf"},
        }]),
        _record(files=[{
            "key": "paper.txt",
            "links": {"content": "https://zenodo.org/files/paper.txt"},
        }]),
        _record(files=[{
            "key": "paper.pdf",
            "links": {"content": "https://example.org/paper.pdf"},
        }]),
        {**_record(), "metadata": {**_record()["metadata"], "title": ["bad"]}},
        {**_record(), "metadata": {**_record()["metadata"], "creators": []}},
    ),
)
def test_non_publication_non_open_and_unsafe_files_are_rejected(record):
    assert not _items({"doi": "10.1234/example"}, [record])


def test_candidates_are_deterministically_sorted_capped_and_contexts_are_distinct():
    record = _record(files=[
        {
            "key": name,
            "checksum": f"md5:{name}",
            "links": {"self": f"https://zenodo.org/files/{name}"},
        }
        for name in ("d.pdf", "b.pdf", "a.pdf", "c.pdf")
    ])
    items = _items({"doi": "10.1234/example"}, [record])

    assert [item["url"].rsplit("/", 1)[-1] for item in items] == [
        "a.pdf", "b.pdf", "c.pdf"
    ]
    assert len({id(item["identity_context"]) for item in items}) == 3


def test_record_order_is_deterministic_and_duplicate_urls_keep_newest_context():
    shared_file = [{
        "key": "paper.pdf",
        "links": {"self": "https://zenodo.org/files/shared.pdf"},
    }]
    older = _record(record_id=8, year="2020-01-01", files=shared_file)
    newer = _record(record_id=10, year="2024-01-01", files=shared_file)

    items = _items({"doi": "10.1234/example"}, [older, newer])

    assert len(items) == 1
    assert items[0]["identity_context"]["provider_record_id"] == "10"


@pytest.mark.parametrize(
    "status,error_type,retryable",
    (
        (401, "auth", False),
        (403, "auth", False),
        (404, "http_error", False),
        (429, "rate_limit", True),
        (500, "transient_server", True),
    ),
)
def test_http_errors_are_typed(status, error_type, retryable):
    result = zenodo.candidate_items(
        {"doi": "10.1234/example"},
        get_fn=_get([], status=status),
        normalize_doi=lambda value: value,
        environ={"ZENODO_ACCESS_TOKEN": "x"},
    )
    assert result._provider_error["error_type"] == error_type
    assert result._provider_error["retryable"] is retryable
    assert result._provider_error["http_status"] == status


@pytest.mark.parametrize(
    "get_fn",
    (
        lambda *_args, **_kwargs: (200, b"not-json"),
        lambda *_args, **_kwargs: (200, b"{}"),
        lambda *_args, **_kwargs: ("200", b"{}"),
    ),
)
def test_malformed_responses_fail_closed(get_fn):
    result = zenodo.candidate_items(
        {"doi": "10.1234/example"},
        get_fn=get_fn,
        normalize_doi=lambda value: value,
        environ={"ZENODO_ACCESS_TOKEN": "x"},
    )
    assert result == []
    assert result._provider_error["error_type"] == "malformed_response"


def test_network_error_is_typed_without_exception_text_or_token():
    def failing(*_args, **_kwargs):
        raise urllib.error.URLError("could contain request details")

    result = zenodo.candidate_items(
        {"doi": "10.1234/example"},
        get_fn=failing,
        normalize_doi=lambda value: value,
        environ={"ZENODO_ACCESS_TOKEN": "SECRET"},
    )
    assert result._provider_error == {
        "status": "error",
        "error_type": "network",
        "error_reason": "network: URLError",
        "retryable": True,
        "http_status": None,
    }
