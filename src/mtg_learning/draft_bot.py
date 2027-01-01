# SPDX-License-Identifier: GPL-3.0-or-later
"""The first drafting bot: a linear policy over what a card is worth to the pool so far.

All feature values are zero or positive, so every phrase below reads the same way whatever the
weight's sign turns out to be after training.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .contract import Decision, Option
from .policy import Features, LinearPolicy

#: Creature count and plays per mana value that a typical 23-spell limited deck wants.
WANTED_CREATURES = 15
WANTED_CURVE = {1: 1, 2: 6, 3: 5, 4: 4, 5: 3, 6: 2}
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


def main_colors(pool: list[dict[str, Any]]) -> set[str]:
    """The two colors with the most rated strength in the pool."""
    strength: Counter[str] = Counter()
    for card in pool:
        for color in card.get("colors", []):
            strength[color] += max(0.0, (card.get("rating") or 30) - 30)
    # Sorted by name first, so that equal strengths always give the same answer.
    return {color for color, _ in sorted(sorted(strength.items()), key=lambda item: -item[1])[:2]}


def features(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    card = option.card
    pool: list[dict[str, Any]] = decision.state["pool"]
    settled = min(1.0, len(pool) / COLORS_SETTLED_AT)
    colors = set(card.get("colors", []))
    mana_value = card.get("mana_value", 0)
    out: Features = {}

    if card.get("is_basic"):
        return {"basic_land": 1.0}
    if card.get("rating") is None:
        out["unrated"] = 1.0
    else:
        out["rating"] = round(max(0.0, card["rating"]) / 10, 2)

    if not colors:
        out["colorless"] = 1.0
    elif pool:
        mine = main_colors(pool)
        if colors <= mine:
            out["fits_colors"] = round(settled, 2)
        else:
            out["off_colors"] = round(settled, 2)
    if len(colors) > 1:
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
    name: str = "draft-linear", *, temperature: float = 0.0, seed: int | None = None
) -> LinearPolicy:
    return LinearPolicy(name, features, WEIGHTS, PHRASES, temperature=temperature, seed=seed)
