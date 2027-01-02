# SPDX-License-Identifier: GPL-3.0-or-later
"""Estimates who is winning from the state of a game.

One game has one result and a hundred choices, so the result alone says little about any of them. An
estimate after every choice says much more: a choice was good if the chances rose after it.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from .evidence import solve

#: About each side of the table. Chosen for how well they tell the winner in self-play games they were not
#: fitted to. Everything that a card can turn into has to be here, or playing that card looks like a loss.
FACTS = (
    "life",
    "race",
    "power",
    "evasive_power",
    "toughness",
    "creatures",
    "other_permanents",
    "cards",
    "missing_lands",
    "turn",
)
EVASION = {"Flying", "Menace", "Intimidate", "Fear", "Shadow", "Unblockable"}
ENOUGH_LANDS = 4
#: How strongly the weights are held near zero when there are few games.
PULL = 1.0


def side(state: dict[str, Any], who: str) -> list[float]:
    me, other = state[who], state["opponent" if who == "me" else "me"]
    creatures = [c for c in me["battlefield"] if c.get("is_creature")]
    # What the other side has put on a creature is there to hold it back.
    held_back = {c["attached_to"] for c in other["battlefield"] if "attached_to" in c}
    free = [c for c in creatures if c.get("id") not in held_back]
    power = sum(max(0, c.get("power", 0)) for c in free)
    in_play = {c.get("id") for c in me["battlefield"]}
    being_cast = [
        item
        for item in state["stack"]
        if item["mine"] == (who == "me") and item["card"].get("id") not in in_play
    ]
    return [
        me["life"] / 10,
        min(2.0, power / max(1, other["life"])),
        power / 5,
        sum(max(0, c.get("power", 0)) for c in free if EVASION & set(c["keywords"])) / 5,
        sum(max(0, c.get("toughness", 0)) for c in free) / 5,
        len(creatures) / 3,
        sum(1 for c in me["battlefield"] if not c.get("is_creature") and not c.get("is_land")) / 2,
        (me["hand_size"] + len(being_cast)) / 3,
        max(0, ENOUGH_LANDS - sum(1 for c in me["battlefield"] if c.get("is_land"))) / 3,
    ]


def facts(state: dict[str, Any]) -> list[float]:
    """My side minus my opponent's, so that both players' chances always add up to one."""
    mine, theirs = side(state, "me"), side(state, "opponent")
    turn = 0.0 if not state["turn"] else 0.5 if state["my_turn"] else -0.5
    return [a - b for a, b in zip(mine, theirs, strict=True)] + [turn]


class WinChance:
    def __init__(self) -> None:
        self.weights = [0.0] * len(FACTS)

    def __call__(self, situation: list[float]) -> float:
        score = sum(w * x for w, x in zip(self.weights, situation, strict=True))
        return 1 / (1 + math.exp(-max(-30.0, min(30.0, score))))

    def fit(self, rows: Iterable[tuple[list[float], float, float]], rounds: int = 6) -> None:
        """Logistic regression on (situation, result from 0 to 1, how much the row counts)."""
        rows = list(rows)
        size = len(FACTS)
        for _ in range(rounds):
            slope = [-PULL * w for w in self.weights]
            curve = [[PULL if i == j else 0.0 for j in range(i + 1)] for i in range(size)]
            for situation, result, counts in rows:
                chance = self(situation)
                miss, bend = counts * (result - chance), counts * chance * (1 - chance)
                for i, x in enumerate(situation):
                    if x:
                        slope[i] += miss * x
                        line, scaled = curve[i], bend * x
                        for j in range(i + 1):
                            line[j] += scaled * situation[j]
            step = solve(curve, slope)
            self.weights = [w + s for w, s in zip(self.weights, step, strict=True)]
