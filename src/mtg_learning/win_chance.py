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

FACTS = ("life", "danger", "power", "toughness", "creatures", "cards", "lands", "turn")
#: How strongly the weights are held near zero when there are few games.
PULL = 1.0


def side(player: dict[str, Any]) -> list[float]:
    creatures = [c for c in player["battlefield"] if c.get("is_creature")]
    return [
        player["life"] / 10,
        max(0, 8 - player["life"]) / 8,
        sum(max(0, c.get("power", 0)) for c in creatures) / 5,
        sum(max(0, c.get("toughness", 0)) for c in creatures) / 5,
        len(creatures) / 3,
        player.get("hand_size", 0) / 3,
        sum(1 for c in player["battlefield"] if c.get("is_land")) / 3,
    ]


def facts(state: dict[str, Any]) -> list[float]:
    """My side minus my opponent's, so that both players' chances always add up to one."""
    mine, theirs = side(state["me"]), side(state["opponent"])
    return [a - b for a, b in zip(mine, theirs, strict=True)] + [0.5 if state.get("my_turn") else -0.5]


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
