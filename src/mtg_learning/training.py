# SPDX-License-Identifier: GPL-3.0-or-later
"""Learning from games, for playing and for drafting.

Both bots learn the same way. Their games become rows of (what was chosen, how things went), and
`evidence.py` works out which weights the rows speak for and against.

- For playing, a row is one decision: what set the taken option apart from the others on offer, and how
  much the bot's chance to win rose in that turn and the next few (`win_chance.py`).
- For drafting, a row is one game between two drafted decks: how the cards that the players saw differ,
  and who won. This teaches how good cards are. The bot's rules about curve and creature count stay as
  they were set by hand.

What helps in every set ends up in the general weights and what differs in a set's own. That takes
games from several sets. From one set alone nobody can tell general Magic from that set, so then only
the set's part moves, and training on one set can never make a bot worse at another.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .contract import Bot, Choice, Decision
from .draft_bot import card_facts
from .evidence import CONTROL, Finding, Learner
from .policy import LinearPolicy, Step, softmax
from .weights import Features, Weights
from .win_chance import WinChance, facts

#: How much later changes still count towards a decision, for every turn in between. What happens in the same
#: turn counts in full. If credit faded with every decision, whatever does most at once would look best to do
#: first, and the bot would learn to cast a creature before it plays its land. Do not choose the number by the
#: share of surprises that gets explained: a short credit makes results less noisy, so it always looks better
#: there.
CREDIT = 0.75
#: Situations per player and game that the win chance is fitted to. Neighbours in a game are much alike.
SITUATIONS = 10
SPELLS = CONTROL + "spells"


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
    kinds: list[str] = field(default_factory=list)
    turns: list[int] = field(default_factory=list)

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
        self.kinds.append(decision.kind)
        self.turns.append(decision.state["turn"])


@dataclass(frozen=True)
class PlayedGame:
    """What the players who learn saw and did, and how it ended for each: 1 won, 0 lost, 0.5 drawn."""

    set_code: str
    sides: list[tuple[Episode, float]]
    half: int


def rises(chances: list[float], turns: list[int], result: float) -> list[float]:
    """How much the chance to win rose after each decision. Changes in later turns count less and less."""
    out = []
    after, later, credit = result, turns[-1] if turns else 0, 0.0
    for chance, turn in zip(reversed(chances), reversed(turns), strict=True):
        credit = after - chance + CREDIT ** (later - turn) * credit
        out.append(credit)
        after, later = chance, turn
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
                gains = rises(chances, episode.turns, result)
                for row, kind, rise in zip(episode.choices, episode.kinds, gains, strict=True):
                    if row:
                        self.learner.add(game.set_code, row, rise, game.half, kind)
        return self.learner.update()


def sum_of_cards(cards: Mapping[str, int], pool: list[dict[str, Any]]) -> Features:
    """What the drafting bot knows about these cards on their own, added up. `cards` counts them by name.

    Basic lands are left out. The number of spells is there so that a player who drew too many lands does
    not make the few spells they saw look bad.
    """
    known = {card["name"]: card for card in pool if not card.get("is_basic")}
    out: Features = {SPELLS: 0.0}
    for name, count in cards.items():
        if name in known:
            for fact, value in card_facts(known[name]).items():
                out[fact] = out.get(fact, 0.0) + count * value
            if not known[name].get("is_land"):
                out[SPELLS] += count
    return out


@dataclass(frozen=True)
class DeckMatch:
    """A game between two drafted decks, given by the facts about the cards each player had.

    The result is 1 if the first one won.
    """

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
