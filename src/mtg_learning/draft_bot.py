# SPDX-License-Identifier: GPL-3.0-or-later
"""The first drafting bot: a linear policy over what a card is worth to the pool so far.

All feature values are zero or positive, so every phrase below reads the same way whatever the
weight's sign turns out to be after training.
"""

from __future__ import annotations

import re
from collections import Counter
from functools import partial
from typing import Any

from .contract import Decision, Option
from .policy import LinearPolicy
from .weights import CARD, Features, Weights

COLORS = set("WUBRG")
#: Creature count and plays per mana value that a typical 23-spell limited deck wants.
WANTED_CREATURES = 15
WANTED_CURVE = {1: 1, 2: 6, 3: 5, 4: 4, 5: 3, 6: 2}
#: What a card without a rating counts for when the bot looks for its strongest colors.
ASSUMED_RATING = 50
#: Cards up to this rating are easy to come by, so they say nothing about which colors are strong.
REPLACEABLE_RATING = 30
#: Picks after which the bot treats its two best colors as settled.
COLORS_SETTLED_AT = 18

WEIGHTS = {
    "rating": 0.6,
    "unrated": -1.0,
    "fits_colors": 2.0,
    "off_colors": -4.5,
    "colorless": 0.4,
    "multicolor": -0.6,
    "fills_curve": 0.5,
    "needs_creatures": 0.7,
    "too_many_expensive": -0.8,
    "basic_land": -8.0,
}

HAND_SET = Weights(WEIGHTS)

PHRASES = {
    "rating": "its draft rating is {value:g} out of 10",
    "unrated": "I have no rating for it",
    "fits_colors": "it fits the colors I already have",
    "off_colors": "it is outside my two main colors",
    "colorless": "any deck can play it",
    "multicolor": "it needs more than one color",
    "fills_curve": "I am short of plays at its mana cost",
    "needs_creatures": "I am short of creatures",
    "too_many_expensive": "I already have plenty of expensive cards",
    "basic_land": "basic lands are free, so a pick is wasted on them",
}


def mana_symbols(card: dict[str, Any]) -> list[set[str]]:
    """The colored symbols in a card's cost, each as the colors that can pay for it.

    A hybrid symbol such as {R/W} can be paid with either color, and {2/W} with any mana at all.
    """
    symbols = [set(s.split("/")) for s in re.findall(r"{([^}]+)}", card.get("mana_cost", ""))]
    return [s & COLORS for s in symbols if s & COLORS and not any(part.isdigit() for part in s)]


def card_worth(card: dict[str, Any], weights: Weights, set_code: str) -> float:
    """The points a card is worth in itself. One without a rating counts as an average one."""
    rated = card if card.get("rating") is not None else card | {"rating": ASSUMED_RATING}
    return weights.score(card_facts(rated), set_code)


def main_colors(pool: list[dict[str, Any]], weights: Weights | None = None, set_code: str = "") -> set[str]:
    """The two colors with the most strength in the pool, by the hand-set weights if no others are given."""
    weights = weights or HAND_SET
    replaceable = weights.score({"rating": REPLACEABLE_RATING / 10}, set_code)
    strength: Counter[str] = Counter()
    for card in pool:
        above = max(0.0, card_worth(card, weights, set_code) - replaceable)
        for color in card.get("colors", []):
            strength[color] += above
    # Sorted by name first, so that equal strengths always give the same answer.
    return {color for color, _ in sorted(sorted(strength.items()), key=lambda item: -item[1])[:2]}


def card_facts(card: dict[str, Any]) -> Features:
    """How good a card is in itself, whatever else is in the pool."""
    if card.get("rating") is None:
        return {CARD + card["name"]: 1.0, "unrated": 1.0}
    return {CARD + card["name"]: 1.0, "rating": round(max(0.0, card["rating"]) / 10, 2)}


def features(weights: Weights, decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    """The weights are needed to tell which colors the pool is strong in."""
    card = option.card
    pool: list[dict[str, Any]] = decision.state["pool"]
    settled = min(1.0, len(pool) / COLORS_SETTLED_AT)
    mana_value = card.get("mana_value", 0)
    if card.get("is_basic"):
        return {"basic_land": 1.0}
    out = card_facts(card)
    symbols = mana_symbols(card)
    if not symbols:
        out["colorless"] = 1.0
    elif pool:
        mine = main_colors(pool, weights, decision.set_code)
        if all(s & mine for s in symbols):
            out["fits_colors"] = round(settled, 2)
        elif len(mine) == 2:
            out["off_colors"] = round(settled, 2)
    if symbols and not set.intersection(*symbols):
        out["multicolor"] = 1.0

    if card.get("is_land"):
        return out
    spells = [c for c in pool if not c.get("is_land")]
    at_cost = sum(1 for c in spells if min(6, max(1, c.get("mana_value", 0))) == min(6, max(1, mana_value)))
    wanted = WANTED_CURVE[min(6, max(1, mana_value))] * settled
    if mana_value >= 5 and sum(1 for c in spells if c.get("mana_value", 0) >= 5) >= 5:
        out["too_many_expensive"] = 1.0
    elif at_cost < wanted:
        out["fills_curve"] = round(min(1.0, wanted - at_cost), 2)
    creatures = sum(1 for c in spells if c.get("is_creature"))
    if card.get("is_creature") and creatures < WANTED_CREATURES * settled * 0.6:
        out["needs_creatures"] = 1.0
    return out


def draft_bot(
    weights: Weights | None = None,
    *,
    name: str = "draft-linear",
    temperature: float = 0.0,
    seed: int | None = None,
) -> LinearPolicy:
    """The drafting bot, with the hand-set weights unless it is given others."""
    weights = weights or Weights(WEIGHTS)
    return LinearPolicy(
        name, partial(features, weights), weights, PHRASES, temperature=temperature, seed=seed
    )
