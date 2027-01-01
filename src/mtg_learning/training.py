# SPDX-License-Identifier: GPL-3.0-or-later
"""Learning from games, for playing and for drafting.

Both bots learn the same way. Their games become rows of (what was chosen, how things went), and
`evidence.py` works out which weights the rows speak for and against.

- For playing, a row is one decision: what set the taken option apart from the others on offer, and how
  much the bot's chance to win rose over the next few decisions (`win_chance.py`).
- For drafting, a row is one game between two decks: how the cards in the decks differ, and who won.

What helps in every set ends up in the general weights and what differs in a set's own. That takes
games from several sets. From one set alone nobody can tell general Magic from that set, so then only
the set's part moves, and training on one set can never make a bot worse at another.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

from .contract import Bot, Choice, Decision
from .draft_bot import card_facts
from .evidence import Finding, Learner
from .policy import LinearPolicy, Step, softmax
from .weights import Features, Weights
from .win_chance import WinChance, facts

#: How fast the credit for a decision fades with every later decision. At 0.9, half is gone after seven,
#: which is about one turn.
CREDIT = 0.9
#: Situations per player and game that the win chance is fitted to. Neighbours in a game are much alike.
SITUATIONS = 10


def set_apart(policy: LinearPolicy, step: Step) -> Features:
    """The taken option's facts, minus what the policy would have picked on average."""
    offered = step.offered + (({},) if step.may_stop else ())
    if len(offered) < 2:
        return {}
    chances = softmax([policy.weights.score(f, step.set_code) / policy.temperature for f in offered])
    out: Features = {}
    for index, (features, chance) in enumerate(zip(offered, chances, strict=True)):
        share = (1.0 if index == step.taken else 0.0) - chance
        for name, value in features.items():
            out[name] = out.get(name, 0.0) + share * value
    return out


@dataclass
class Episode:
    """One player's side of one game: the situation before every decision, and what was chosen in it."""

    policy: LinearPolicy
    situations: list[list[float]] = field(default_factory=list)
    choices: list[Features] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.policy.temperature <= 0:
            raise ValueError("training needs a policy that samples; set its temperature above 0")

    def watch(self, bot: Bot, decision: Decision, choice: Choice) -> None:
        """Call after every decision; decisions by other bots are ignored."""
        if bot is not self.policy:
            return
        row: Features = {}
        for step in self.policy.last_steps:
            for name, value in set_apart(self.policy, step).items():
                row[name] = row.get(name, 0.0) + value
        self.situations.append(facts(decision.state))
        self.choices.append(row)


@dataclass(frozen=True)
class PlayedGame:
    """What the players who learn saw and did, and how it ended for each: 1 won, 0 lost, 0.5 drawn."""

    set_code: str
    sides: list[tuple[Episode, float]]
    half: int


def rises(chances: list[float], result: float) -> list[float]:
    """How much the chance to win rose after each decision, with later changes counting less and less."""
    out = []
    after, credit = result, 0.0
    for chance in reversed(chances):
        credit = after - chance + CREDIT * credit
        out.append(credit)
        after = chance
    return out[::-1]


class PlayTrainer:
    """Learns to play from batches of games."""

    def __init__(self, weights: Weights, *, learn_general: bool, seed: int = 0) -> None:
        self.weights = weights
        self.learner = Learner(weights, learn_general=learn_general)
        #: One estimate per set: how much a card in hand is worth, say, depends on the set.
        self.win_chance: dict[str, WinChance] = {}
        self._seen: dict[str, list[tuple[list[float], float, float]]] = {}
        self._random = random.Random(seed)

    def learn(self, games: list[PlayedGame]) -> Finding:
        for game in games:
            rows = self._seen.setdefault(game.set_code, [])
            for episode, result in game.sides:
                some = self._random.sample(episode.situations, min(SITUATIONS, len(episode.situations)))
                rows += [(situation, result, 1 / len(some)) for situation in some]
        for set_code in {game.set_code for game in games}:
            self.win_chance.setdefault(set_code, WinChance()).fit(self._seen[set_code])
        for game in games:
            estimate = self.win_chance[game.set_code]
            for episode, result in game.sides:
                chances = [estimate(situation) for situation in episode.situations]
                for row, rise in zip(episode.choices, rises(chances, result), strict=True):
                    if row:
                        self.learner.add(game.set_code, row, rise, game.half)
        return self.learner.update()


def deck_facts(deck: list[dict[str, Any]], pool: list[dict[str, Any]]) -> Features:
    """What the drafting bot knows about the single cards that made it into a deck, added up."""
    known = {card["name"]: card for card in pool}
    out: Features = {}
    for entry in deck:
        card = known.get(entry["name"])
        if card is not None and not card.get("is_basic"):
            for name, value in card_facts(card).items():
                out[name] = out.get(name, 0.0) + entry["count"] * value
    return out


@dataclass(frozen=True)
class DeckMatch:
    """A game between two drafted decks, given by their facts. The result is 1 if the first one won."""

    set_code: str
    one: Features
    other: Features
    result: float
    half: int


class DraftTrainer:
    """Learns what to draft from batches of games between drafted decks."""

    def __init__(self, weights: Weights, *, learn_general: bool) -> None:
        self.weights = weights
        self.learner = Learner(weights, learn_general=learn_general)

    def learn(self, matches: list[DeckMatch]) -> Finding:
        for match in matches:
            names = match.one.keys() | match.other.keys()
            row = {name: match.one.get(name, 0.0) - match.other.get(name, 0.0) for name in names}
            self.learner.add(match.set_code, row, match.result - 0.5, match.half)
        return self.learner.update()
