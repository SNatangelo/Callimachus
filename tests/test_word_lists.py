# tests/test_word_lists.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The word lists live in JSON files: each one is read, each one read exists."""

import ast
import json
from pathlib import Path

import pytest

import run
from core.parse import word_lists
from core.resolve import word_lists as resolve_word_lists

ROOT = Path(__file__).resolve().parents[1]
AREAS = {"parse": word_lists.PARSE_LISTS, "resolve": resolve_word_lists.RESOLVE_LISTS}
READERS = {"word_list", "record_list"}


def _lists_read_by(area: str) -> dict[tuple[str, str], str]:
    """(file, list) -> reader, from every call in the code of one phase."""
    found = {}
    for path in (ROOT / "core" / area).rglob("*.py"):
        if path.name == "word_lists.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in READERS:
                found[node.args[0].value, node.args[1].value] = node.func.id
    return found


@pytest.mark.parametrize("area", AREAS)
def test_every_list_is_used_explained_and_shipped(area):
    used = _lists_read_by(area)
    assert used
    for file in {file for file, _ in used} - {"bibliography_headings"}:
        path = AREAS[area] / f"{file}.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        lists = {key for key in raw if not key.startswith("_comment")}
        assert lists == {key for name, key in used if name == file}
        assert {f"_comment_{key}" for key in lists} | {"_comment"} == set(raw) - lists
        assert path.relative_to(ROOT).as_posix() in Path(run.__file__).read_text(encoding="utf-8")


@pytest.mark.parametrize("area", AREAS)
def test_no_list_repeats_a_word(area):
    for (file, key), reader in _lists_read_by(area).items():
        if reader == "word_list":
            words = word_lists.word_list(file, key, AREAS[area])
            assert len(set(words)) == len(words), (file, key)


@pytest.mark.parametrize("content", ['{"names": []}', '{"names": "van"}', '{"names": ["van", " de"]}',
                                     '{"names": ["van", ""]}', '{"names": [1]}', '{}'])
def test_a_broken_list_names_its_file_and_key(tmp_path, content):
    (tmp_path / "words.json").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=r"words\.json: names must be a list of words"):
        word_lists.word_list("words", "names", tmp_path)


def test_a_broken_file_is_an_error_not_an_empty_list(tmp_path):
    (tmp_path / "words.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match=r"words\.json: not a valid JSON file"):
        word_lists.word_list("words", "names", tmp_path)
    with pytest.raises(FileNotFoundError):
        word_lists.word_list("missing", "names", tmp_path)


def test_a_record_needs_its_fields_and_loses_its_comment(tmp_path):
    path = tmp_path / "works.json"
    path.write_text('{"works": [{"title": "A", "names": ["b"], "_comment": "c"}]}', encoding="utf-8")
    assert word_lists.record_list("works", "works", ("title",), tmp_path) == ({"title": "A", "names": ("b",)},)
    with pytest.raises(ValueError, match=r"works\.json: works must be a list of records with title, url"):
        word_lists.record_list("works", "works", ("title", "url"), tmp_path)


def test_words_are_literal_and_a_blank_may_be_any_blank():
    import re
    pattern = re.compile(rf"(?:{word_lists.any_of(['Univ. of', 'c++'])})")
    assert pattern.fullmatch("Univ.\n of") and pattern.fullmatch("c++")
    assert not pattern.fullmatch("Univx of")
