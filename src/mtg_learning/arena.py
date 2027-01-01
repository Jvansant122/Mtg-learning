# SPDX-License-Identifier: GPL-3.0-or-later
"""Plays many games, for measuring bots and for training them."""

from __future__ import annotations

import math
import queue
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from .contract import Bot, Choice, Decision
from .draft import SEATS, DraftSeat, build_deck, run_draft
from .draft_bot import draft_bot
from .forge import Card, Forge, GameResult, Seat
from .setup_forge import Install
from .training import Reinforce

MakeBot = Callable[[int], Bot]


@dataclass(frozen=True)
class Matchup:
    """One game: the bot under test with one deck, its opponent with another."""

    bot_deck: list[Card]
    opponent_deck: list[Card]
    bot_seat: int
    seed: int


@dataclass
class Score:
    wins: int = 0
    losses: int = 0
    draws: int = 0
    #: Decisions the bot made itself, and decisions Forge's AI made for it, by kind.
    own_decisions: int = 0
    delegated: Counter[str] = field(default_factory=Counter)
    notices: int = 0

    @property
    def games(self) -> int:
        return self.wins + self.losses + self.draws

    def add(self, result: GameResult, bot_seat: int, own_decisions: int) -> None:
        if result.winner is None:
            self.draws += 1
        elif result.winner == bot_seat:
            self.wins += 1
        else:
            self.losses += 1
        self.own_decisions += own_decisions
        self.delegated.update(result.delegated[bot_seat])
        self.notices += result.notices

    def describe(self) -> str:
        low, high = win_rate_interval(self.wins, self.games)
        made_by_ai = sum(self.delegated.values())
        share = made_by_ai / max(1, made_by_ai + self.own_decisions)
        lines = [
            f"{self.wins} wins, {self.losses} losses, {self.draws} draws in {self.games} games",
            f"win rate {self.wins / max(1, self.games):.0%} (95% interval {low:.0%} to {high:.0%})",
            f"Forge's AI made {share:.1%} of this bot's decisions for it"
            + (f": {', '.join(f'{k} {n}' for k, n in self.delegated.most_common(4))}" if made_by_ai else ""),
        ]
        return "\n".join(lines)


def win_rate_interval(wins: int, games: int) -> tuple[float, float]:
    """The Wilson 95% interval: how far off a win rate from this few games can be."""
    if games == 0:
        return 0.0, 1.0
    z = 1.96
    rate = wins / games
    middle = rate + z * z / (2 * games)
    spread = z * math.sqrt(rate * (1 - rate) / games + z * z / (4 * games * games))
    scale = 1 + z * z / games
    return max(0.0, (middle - spread) / scale), min(1.0, (middle + spread) / scale)


def matchups(forge: Forge, set_code: str, games: int, seed: int) -> Iterator[Matchup]:
    """Drafts decks, then has each pair of decks played twice with the decks swapped.

    Swapping takes the decks' strength out of the comparison: what is left is the play.
    """
    made = 0
    while made < games:
        draft_seed = seed + made
        seats = run_draft(forge, [draft_bot() for _ in range(SEATS)], set_code, draft_seed)
        decks = [build_deck(forge, seat.pool, set_code, draft_seed) for seat in seats]
        for one, two in zip(decks[::2], decks[1::2], strict=True):
            for bot_seat, (mine, theirs) in enumerate(((one, two), (two, one))):
                if made == games:
                    return
                yield Matchup(mine, theirs, bot_seat, seed + made)
                made += 1


def play_matchup(
    forge: Forge,
    matchup: Matchup,
    bot: Bot,
    opponent: Bot | None,
    on_choice: Callable[[Bot, Decision, Choice], None] | None = None,
) -> tuple[GameResult, int]:
    """Plays one matchup. Also returns how many decisions the bot under test made."""
    made = 0

    def watch(who: Bot, decision: Decision, choice: Choice) -> None:
        nonlocal made
        made += who is bot
        if on_choice is not None:
            on_choice(who, decision, choice)

    mine = Seat(f"{bot.name} (tested)", matchup.bot_deck, bot)
    theirs = Seat(opponent.name if opponent else "forge-ai", matchup.opponent_deck, opponent)
    seats = [mine, theirs] if matchup.bot_seat == 0 else [theirs, mine]
    return forge.play(seats, matchup.seed, on_choice=watch), made


def evaluate(
    install: Install,
    make_bot: MakeBot,
    make_opponent: MakeBot | None,
    set_code: str,
    games: int,
    seed: int,
    *,
    workers: int = 1,
    say: Callable[[str], None] = lambda _: None,
) -> Score:
    """Plays `games` games across several Forge processes. Without an opponent, Forge's AI plays."""
    score = Score()
    engines: queue.Queue[Forge] = queue.Queue()
    started: list[Forge] = []
    try:
        for number in range(workers):
            started.append(Forge(install, name=f"bridge-{number + 1}"))
            engines.put(started[-1])
        jobs = list(matchups(started[0], set_code, games, seed))

        def run(job: Matchup) -> tuple[Matchup, GameResult, int]:
            forge = engines.get()
            try:
                opponent = make_opponent(job.seed + 1) if make_opponent else None
                result, made = play_matchup(forge, job, make_bot(job.seed), opponent)
                return job, result, made
            finally:
                engines.put(forge)

        with ThreadPoolExecutor(workers) as pool:
            for done in as_completed([pool.submit(run, job) for job in jobs]):
                job, result, made = done.result()
                score.add(result, job.bot_seat, made)
                say(f"{score.games}/{games}: {score.wins} wins")
    finally:
        for forge in started:
            forge.close()
    return score


def train_play(
    forge: Forge, trainer: Reinforce, opponent: Bot | None, set_code: str, games: int, seed: int
) -> Iterator[float]:
    """One game per episode; the reward is 1 for a win, -1 for a loss and 0 for a draw."""
    for matchup in matchups(forge, set_code, games, seed):
        result, _ = play_matchup(forge, matchup, trainer.policy, opponent, trainer.watch)
        reward = 0.0 if result.winner is None else 1.0 if result.winner == matchup.bot_seat else -1.0
        trainer.finish(reward)
        yield reward


def train_draft(forge: Forge, trainer: Reinforce, set_code: str, drafts: int, seed: int) -> Iterator[float]:
    """One draft per episode. The trained bot sits in seat one, and its deck then plays all seven others.

    Forge's AI plays both sides, so that the reward measures the deck and not the pilot.
    """
    for number in range(drafts):
        rivals = [draft_bot() for _ in range(SEATS - 1)]
        seats = run_draft(forge, [trainer.policy, *rivals], set_code, seed + number, on_choice=trainer.watch)
        reward = deck_strength(forge, seats, set_code, seed + number)
        trainer.finish(reward)
        yield reward


def deck_strength(forge: Forge, seats: Iterable[DraftSeat], set_code: str, seed: int) -> float:
    """Seat one's average result against every other deck at the table, from -1 to 1."""
    mine, *others = [build_deck(forge, seat.pool, set_code, seed) for seat in seats]
    total = 0
    for index, theirs in enumerate(others):
        result = forge.play([Seat("drafter", mine), Seat("rival", theirs)], seed + index)
        total += 0 if result.winner is None else 1 if result.winner == 0 else -1
    return total / len(others)
