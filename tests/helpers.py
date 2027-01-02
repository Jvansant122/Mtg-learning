# SPDX-License-Identifier: GPL-3.0-or-later
"""Small builders for cards, options and decisions. The cards here are made up."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from mtg_learning.contract import Decision, Option


class OneEngine:
    """Stands in for `arena.Engines` with a single engine that is already there."""

    def __init__(self, forge: Any) -> None:
        self.forge = forge

    @contextmanager
    def borrow(self):
        yield self.forge

    def each(self, jobs, work):
        return (work(self.forge, job) for job in jobs)


def creature(power: int, toughness: int, *keywords: str, id: int = 0, **more: Any) -> dict[str, Any]:
    card = {
        "id": id,
        "name": f"Test {power}/{toughness}",
        "power": power,
        "toughness": toughness,
        "damage": 0,
        "mana_value": power,
        "mana_cost": "{G}",
        "keywords": list(keywords),
        "type_line": "Creature",
        "is_creature": True,
        "is_land": False,
        "colors": ["G"],
    }
    return card | more


def land(name: str = "Forest") -> dict[str, Any]:
    return {
        "name": name,
        "is_land": True,
        "is_creature": False,
        "mana_value": 0,
        "colors": [],
        "keywords": [],
    }


def state(**more: Any) -> dict[str, Any]:
    """A game state with two empty boards. Pass my_board, their_board, my_life, their_life or hand."""
    return {
        "turn": more.pop("turn", 5),
        "phase": more.pop("phase", "MAIN1"),
        "my_turn": more.pop("my_turn", True),
        "me": {
            "life": more.pop("my_life", 20),
            "hand": (hand := more.pop("hand", [])),
            "hand_size": len(hand),
            "battlefield": more.pop("my_board", []),
            "available_mana": more.pop("mana", 4),
        },
        "opponent": {
            "life": more.pop("their_life", 20),
            "hand_size": more.pop("their_hand_size", 0),
            "battlefield": more.pop("their_board", []),
        },
        "stack": more.pop("stack", []),
        **more,
    }


def decision(
    kind: str,
    options: list[Option],
    state: dict[str, Any] | None = None,
    *,
    minimum: int = 1,
    maximum: int = 1,
) -> Decision:
    return Decision(kind, 0, "?", tuple(options), state or {}, minimum, maximum)


def texts(decision: Decision, picks: tuple[int, ...]) -> list[str]:
    return [decision.option(i).text for i in picks]
