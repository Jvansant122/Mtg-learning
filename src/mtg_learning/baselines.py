# SPDX-License-Identifier: GPL-3.0-or-later
"""Reference bots that learn nothing. Any trained bot has to beat these to count as progress."""

from __future__ import annotations

import random

from .contract import Alternative, Choice, Decision, Explanation, Reason


class RandomBot:
    """Picks any legal answer. The floor that every other bot is measured from."""

    def __init__(self, name: str = "random", *, seed: int | None = None) -> None:
        self.name = name
        self.random = random.Random(seed)

    def choose(self, decision: Decision) -> Choice:
        wanted = self.random.randint(decision.minimum, decision.maximum)
        picks: tuple[int, ...] = ()
        while len(picks) < wanted and (options := decision.open_options(picks)):
            picks += (self.random.choice(options).id,)
        return Choice(picks, Explanation("Picked at random, so there is no reason to give."))


class RatingDrafter:
    """Always takes the card with the best draft rating and ignores what it already has."""

    def __init__(self, name: str = "best-rating") -> None:
        self.name = name

    def choose(self, decision: Decision) -> Choice:
        ranked = sorted(decision.options, key=lambda o: -(o.card.get("rating") or 0.0))
        best = ranked[0]
        rating = best.card.get("rating") or 0.0
        return Choice(
            (best.id,),
            Explanation(
                f"{best.text}, the highest rated card in the pack.",
                (Reason(best.text, f"its draft rating is {rating:g} out of 100", rating),),
                tuple(Alternative(o.text, o.card.get("rating") or 0.0, 0.0) for o in ranked[1:4]),
            ),
        )
