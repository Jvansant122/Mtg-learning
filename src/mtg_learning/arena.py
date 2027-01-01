# SPDX-License-Identifier: GPL-3.0-or-later
"""Plays many games, for measuring bots and for training them."""

from __future__ import annotations

import math
import queue
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, as_completed, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import cycle, islice
from statistics import mean, stdev
from typing import TypeVar

from .contract import Bot, Choice, Decision
from .draft import SEATS, build_deck, run_draft
from .draft_bot import draft_bot
from .forge import Card, Forge, GameResult, Seat
from .play_bot import play_bot
from .setup_forge import Install
from .training import Episode, Reinforce

#: Makes a bot for one game from a seed.
MakeBot = Callable[[int], Bot]
Job = TypeVar("Job")
Result = TypeVar("Result")


@dataclass(frozen=True)
class Matchup:
    """One game: the bot under test with one deck, its opponent with another."""

    bot_deck: list[Card]
    opponent_deck: list[Card]
    bot_seat: int
    seed: int
    set_code: str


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


def mean_interval(values: list[float]) -> tuple[float, float]:
    """A 95% interval for the average, from how much the values vary. Needs at least two of them."""
    if len(values) < 2:
        return -math.inf, math.inf
    spread = 1.96 * stdev(values) / math.sqrt(len(values))
    return mean(values) - spread, mean(values) + spread


class Engines:
    """Several Forge processes that play side by side. One process can only play one game at a time."""

    def __init__(self, install: Install, count: int) -> None:
        self._all: list[Forge] = []
        self._free: queue.Queue[Forge] = queue.Queue()
        try:
            for number in range(count):
                self._all.append(Forge(install, name=f"bridge-{number + 1}"))
                self._free.put(self._all[-1])
        except BaseException:
            self.close()
            raise

    @contextmanager
    def borrow(self) -> Iterator[Forge]:
        """An engine that nobody else is using; waits until there is one."""
        forge = self._free.get()
        try:
            yield forge
        finally:
            self._free.put(forge)

    def each(self, jobs: Iterable[Job], work: Callable[[Forge, Job], Result]) -> Iterator[Result]:
        """Does `work` for every job on all engines at once, and yields the results as they come in."""

        def run(job: Job) -> Result:
            with self.borrow() as forge:
                return work(forge, job)

        pool = ThreadPoolExecutor(len(self._all))
        running: set[Future[Result]] = set()
        try:
            for job in jobs:
                running.add(pool.submit(run, job))
                # Jobs can be costly to think up, so keep only one waiting.
                if len(running) > len(self._all):
                    done, running = wait(running, return_when=FIRST_COMPLETED)
                    for one in done:
                        yield one.result()
            for one in as_completed(running):
                yield one.result()
        finally:
            # After an error, do not play on before showing it.
            pool.shutdown(wait=False, cancel_futures=True)

    def close(self) -> None:
        for forge in self._all:
            forge.close()

    def __enter__(self) -> Engines:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def matchups(engines: Engines, set_code: str, games: int, seed: int) -> Iterator[Matchup]:
    """Drafts decks, then has each pair of decks played twice with the decks swapped.

    Swapping takes the decks' strength out of the comparison: what is left is the play.
    """
    made = 0
    while made < games:
        with engines.borrow() as forge:
            seats = run_draft(forge, [draft_bot() for _ in range(SEATS)], set_code, seed + made)
            decks = [build_deck(forge, seat.pool, set_code, seed + made) for seat in seats]
        for one, two in zip(decks[::2], decks[1::2], strict=True):
            for bot_seat, (mine, theirs) in enumerate(((one, two), (two, one))):
                if made == games:
                    return
                yield Matchup(mine, theirs, bot_seat, seed + made, set_code)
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
    return forge.play(seats, matchup.seed, set_code=matchup.set_code, on_choice=watch), made


def evaluate(
    engines: Engines, make_bot: MakeBot, make_opponent: MakeBot | None, set_code: str, games: int, seed: int
) -> Iterator[Score]:
    """Plays `games` games and yields the score so far after each. Without an opponent, Forge's AI plays."""
    score = Score()

    def play(forge: Forge, job: Matchup) -> tuple[Matchup, GameResult, int]:
        opponent = make_opponent(job.seed + 1) if make_opponent else None
        return job, *play_matchup(forge, job, make_bot(job.seed), opponent)

    for job, result, made in engines.each(matchups(engines, set_code, games, seed), play):
        score.add(result, job.bot_seat, made)
        yield score


@dataclass(frozen=True)
class Lesson:
    """An episode that has been learned from."""

    set_code: str
    reward: float


def train_play(
    engines: Engines,
    trainer: Reinforce,
    make_opponent: MakeBot | None,
    sets: list[str],
    games: int,
    seed: int,
    *,
    temperature: float = 1.0,
) -> Iterator[Lesson]:
    """One game per episode, taking turns between the sets. A win is worth 1, a loss -1, a draw 0."""

    def play(forge: Forge, job: Matchup) -> tuple[Episode, float]:
        episode = Episode(play_bot(trainer.weights, temperature=temperature, seed=job.seed), job.set_code)
        opponent = make_opponent(job.seed + 1) if make_opponent else None
        result, _ = play_matchup(forge, job, episode.policy, opponent, episode.watch)
        return episode, 0.0 if result.winner is None else 1.0 if result.winner == job.bot_seat else -1.0

    streams = cycle([matchups(engines, set_code, games, seed) for set_code in sets])
    for episode, reward in engines.each((next(s) for s in islice(streams, games)), play):
        trainer.learn(episode, reward)
        yield Lesson(episode.set_code, reward)


def train_draft(
    engines: Engines,
    trainer: Reinforce,
    make_pilot: MakeBot | None,
    sets: list[str],
    drafts: int,
    seed: int,
    *,
    temperature: float = 1.0,
) -> Iterator[Lesson]:
    """One draft per episode, taking turns between the sets. The reward is `deck_strength`."""

    def draft(forge: Forge, job: tuple[int, str]) -> tuple[Episode, float]:
        number, set_code = job
        episode = Episode(draft_bot(trainer.weights, temperature=temperature, seed=number), set_code)
        return episode, deck_strength(forge, episode.policy, make_pilot, set_code, number, episode.watch)

    jobs = enumerate(islice(cycle(sets), drafts), start=seed)
    for episode, reward in engines.each(jobs, draft):
        trainer.learn(episode, reward)
        yield Lesson(episode.set_code, reward)


def compare_drafters(
    engines: Engines, drafters: list[Bot], make_pilot: MakeBot | None, set_code: str, drafts: int, seed: int
) -> Iterator[list[float]]:
    """Gives each drafter the same seat in the same drafts, and yields their deck strengths per draft.

    The packs are the same, so the difference between two drafters says more than either number.
    """

    def draft(forge: Forge, number: int) -> list[float]:
        return [deck_strength(forge, bot, make_pilot, set_code, number) for bot in drafters]

    return engines.each(range(seed, seed + drafts), draft)


def deck_strength(
    forge: Forge,
    drafter: Bot,
    make_pilot: MakeBot | None,
    set_code: str,
    seed: int,
    on_choice: Callable[[Bot, Decision, Choice], None] | None = None,
) -> float:
    """Drafts in seat one and plays that deck against the seven others: -1 is all lost, 1 all won.

    The same kind of pilot plays both sides, so that this measures the deck and not the play.
    Without a pilot, Forge's AI plays.
    """
    table = [drafter, *(draft_bot() for _ in range(SEATS - 1))]
    seats = run_draft(forge, table, set_code, seed, on_choice=on_choice)
    mine, *others = [build_deck(forge, seat.pool, set_code, seed) for seat in seats]
    total = 0
    for index, theirs in enumerate(others):
        pilots = [make_pilot(seed), make_pilot(seed + 1)] if make_pilot else [None, None]
        players = [Seat("drafter", mine, pilots[0]), Seat("rival", theirs, pilots[1])]
        result = forge.play(players, seed + index, set_code=set_code)
        total += 0 if result.winner is None else 1 if result.winner == 0 else -1
    return total / len(others)
