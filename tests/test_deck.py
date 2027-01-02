# SPDX-License-Identifier: GPL-3.0-or-later
from collections import Counter

from helpers import creature, land

from mtg_learning.deck import build_deck
from mtg_learning.draft_bot import WEIGHTS, main_colors
from mtg_learning.weights import CARD, Weights

SPELL = {"is_creature": False, "type_line": "Sorcery"}


def card(name, color="G", mana_value=2, **more):
    return (
        creature(
            2, 2, name=name, mana_value=mana_value, rating=50.0, colors=[color], mana_cost=f"{{{color}}}"
        )
        | more
    )


class Builder:
    """Plays the first cards of the pool, and fills up with lands."""

    def __init__(self, spells):
        self.spells = spells

    def build_deck(self, pool, colors, set_code, seed):
        counts = Counter(c["name"] for c in pool[: self.spells])
        cards = {c["name"]: c for c in pool}
        return [cards[name] | {"count": n} for name, n in counts.items()] + [land() | {"count": 17}]


def names(pool, learned, spells):
    weights = Weights(WEIGHTS)
    if learned:
        weights.by_set["TST"] = {CARD + name: points for name, points in learned.items()}
    deck = build_deck(Builder(spells), pool, "TST", 1, weights)
    assert sum(c["count"] for c in deck) == spells + 17
    return Counter({c["name"]: c["count"] for c in deck if not c["is_land"]})


def test_forge_builds_the_deck_when_nothing_is_known_about_the_set():
    pool = [card("bear"), card("elf"), card("bomb", rating=90.0)]
    assert names(pool, {}, spells=2) == {"bear": 1, "elf": 1}


def test_what_was_learned_about_cards_decides_who_plays():
    pool = [card("bear"), card("bear"), card("elf"), card("gem"), card("gem"), card("near")]
    assert names(pool, {"gem": 2.0, "elf": 0.5, "near": 0.5}, spells=3) == {"gem": 2, "elf": 1}


def test_only_swaps_in_what_the_deck_can_cast_in_time():
    pool = [card("bear"), card("elf"), card("red", "R"), card("dear", mana_value=4)]
    assert names(pool, {"red": 5.0, "dear": 5.0}, spells=2) == {"bear": 1, "elf": 1}


def test_keeps_enough_creatures():
    creatures, trick = [card("bear") for _ in range(15)], card("trick", **SPELL)
    learned = {"trick": 5.0}
    assert names([*creatures, trick, trick], learned, spells=15) == {"bear": 14, "trick": 1}


def test_learned_cards_also_decide_the_colors():
    pool = [card("g", "G"), card("w", "W"), card("u", "U", rating=40.0)]
    weights = Weights(WEIGHTS)
    weights.by_set["TST"] = {CARD + "u": 3.0, CARD + "w": -1.0}
    assert main_colors(pool) == {"G", "W"}
    assert main_colors(pool, weights, "TST") == {"G", "U"}
    assert main_colors(pool, weights, "ELSE") == {"G", "W"}
