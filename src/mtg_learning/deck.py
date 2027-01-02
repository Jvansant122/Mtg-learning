# SPDX-License-Identifier: GPL-3.0-or-later
"""From a drafted pool to a 40-card deck.

Forge builds the deck: it knows how many lands and creatures a deck wants and what a good curve is. But
it ranks cards by its own list. So where the drafter has learned something about the cards of a set, its
word counts: weak spells make room for better ones from the sideboard.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .draft_bot import card_worth, main_colors, mana_symbols
from .forge import Card, Forge
from .weights import Weights

#: What is learned about cards is not exact, so a swap has to promise at least this many points.
WORTH_A_SWAP = 1.0
MOST_SWAPS = 8
#: With this many creatures or fewer, only another creature can replace one.
FEWEST_CREATURES = 14
#: A new card may cost this much more mana than the one it replaces, which keeps the curve in shape.
EXTRA_MANA = 1


def build_deck(
    forge: Forge, pool: list[Card], set_code: str, seed: int, weights: Weights | None = None
) -> list[Card]:
    """A deck in the pool's two strongest colors. `weights` are the drafter's, if it has any."""
    deck = forge.build_deck(pool, sorted(main_colors(pool, weights, set_code)), set_code, seed)
    if weights is None or not weights.by_set.get(set_code):
        return deck
    return swap_in_better_cards(deck, pool, weights, set_code)


def swap_in_better_cards(deck: list[Card], pool: list[Card], weights: Weights, set_code: str) -> list[Card]:
    """Trades spells for better ones that the deck can cast. Lands stay as they are."""
    main = [card for card in deck for _ in range(card["count"])]
    unused = Counter(card["name"] for card in pool) - Counter(card["name"] for card in main)
    colors = {color for card in main for symbol in mana_symbols(card) if len(symbol) == 1 for color in symbol}
    sideboard = []
    for card in pool:
        if unused[card["name"]] > 0:
            unused[card["name"]] -= 1
            if not card.get("is_land") and all(symbol & colors for symbol in mana_symbols(card)):
                sideboard.append(card)
    for _ in range(MOST_SWAPS):
        creatures = sum(1 for card in main if card.get("is_creature"))

        def gain(out: Card, new: Card, creatures: int = creatures) -> float:
            too_dear = new.get("mana_value", 0) > out.get("mana_value", 0) + EXTRA_MANA
            creature_lost = out.get("is_creature") and not new.get("is_creature")
            if out.get("is_land") or too_dear or (creature_lost and creatures <= FEWEST_CREATURES):
                return 0.0
            return card_worth(new, weights, set_code) - card_worth(out, weights, set_code)

        swaps = ((gain(out, new), i, j) for i, out in enumerate(main) for j, new in enumerate(sideboard))
        best, index, other = max(swaps, default=(0.0, 0, 0))
        if best < WORTH_A_SWAP:
            break
        main[index], sideboard[other] = sideboard[other], main[index]
    counts: dict[str, Card] = {}
    for card in main:
        entry: dict[str, Any] = counts.setdefault(card["name"], card | {"count": 0})
        entry["count"] += 1
    return list(counts.values())
