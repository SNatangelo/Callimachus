#!/usr/bin/env python3
# tests/test_parse_mla_chicago_books.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""MLA books and full Chicago notes give the book's or the chapter's own title."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import reference_readers


def _values(entry):
    record = reference_readers.parse_entry(entry)
    return {name: item["value"] for name, item in record["fields"].items()}


@pytest.mark.parametrize("entry, title, year", [
    ("Morrison, Toni. Beloved. Alfred A. Knopf, 1987.", "Beloved", 1987),
    ("Morrison, Toni. Beloved. Knopf, 1987.", "Beloved", 1987),
    ("Nabokov, Vladimir. Lolita. G. P. Putnam's Sons, 1958.", "Lolita", 1958),
    ("Orwell, George. 1984. Secker & Warburg, 1949.", "1984", 1949),
    ("Heller, Joseph. Catch-22. Simon & Schuster, 1961.", "Catch-22", 1961),
    ("Plath, Sylvia. Ariel. Faber and Faber, 1965.", "Ariel", 1965),
    ("Woolf, Virginia. Orlando. Harcourt, Brace, 1928.", "Orlando", 1928),
])
def test_mla_book_with_a_short_title(entry, title, year):
    values = _values(entry)
    assert (values.get("title"), values.get("year")) == (title, year)
    assert values["first_author"] == entry.partition(",")[0]


def test_a_publisher_name_inside_a_longer_one_proves_nothing():
    assert reference_readers.parse_entry(
        "Smith, John. Some Title. Vintage Cars Review, 1999.")["reader"] == "generic-text"


@pytest.mark.parametrize("entry, title", [
    ("Daniel Kahneman, Thinking, Fast and Slow (New York: Farrar, Straus and Giroux, 2011), 45.",
     "Thinking, Fast and Slow"),
    ("Charles Tilly, “War Making and State Making as Organized Crime,” in Bringing the State Back In, "
     "ed. Peter B. Evans, Dietrich Rueschemeyer, and Theda Skocpol (Cambridge: Cambridge University "
     "Press, 1985), 169–91.", "War Making and State Making as Organized Crime"),
    ("Michel Foucault, Discipline and Punish: The Birth of the Prison, trans. Alan Sheridan (New York: "
     "Pantheon Books, 1977), 195–228.", "Discipline and Punish: The Birth of the Prison"),
    ("Fernand Braudel, The Mediterranean and the Mediterranean World in the Age of Philip II, trans. "
     "Siân Reynolds, 2 vols. (New York: Harper & Row, 1972), 1:23.",
     "The Mediterranean and the Mediterranean World in the Age of Philip II"),
    ("Carlo Ginzburg, The Cheese and the Worms: The Cosmos of a Sixteenth-Century Miller, trans. John "
     "Tedeschi and Anne Tedeschi (Baltimore: Johns Hopkins University Press, 1980), xiii.",
     "The Cheese and the Worms: The Cosmos of a Sixteenth-Century Miller"),
    ("Jared Diamond, Guns, Germs, and Steel: The Fates of Human Societies (New York: W. W. Norton, "
     "1997), 25.", "Guns, Germs, and Steel: The Fates of Human Societies"),
])
def test_chicago_note_title(entry, title):
    assert _values(entry).get("title") == title


def test_chicago_note_keeps_editors_apart_from_authors():
    values = _values("Eric Hobsbawm and Terence Ranger, eds., The Invention of Tradition "
                     "(Cambridge: Cambridge University Press, 1983), 1–14.")
    assert values["title"] == "The Invention of Tradition"
    assert values["editors"] == ["Eric Hobsbawm", "Terence Ranger"]
    assert "authors" not in values


@pytest.mark.parametrize("entry", [
    # A second author with no "and", an edition with no author, a volume's own title.
    "John Smith, Mary Jones, The Book (New York: Harper, 1958), 12.",
    "Oxford English Dictionary, 2nd ed. (Oxford: Clarendon Press, 1989), 4.",
    "Fernand Braudel, Civilization and Capitalism, vol. 1, The Structures of Everyday Life "
    "(London: Collins, 1981), 5.",
    # A family name of two words printed first: the given name is no part of the title.
    "García Márquez, Gabriel, Chronicle of a Death (New York: Knopf, 1983), 4.",
    "Le Guin, Ursula K., The Dispossessed (New York: Harper & Row, 1974).",
    "A. Author, Paper Title, in: Proceedings of the Meeting (Berlin: Springer, 2000), 12.",
])
def test_a_head_with_two_readings_is_not_claimed(entry):
    assert "chicago-note" not in reference_readers.parse_entry(entry)["reader"]
