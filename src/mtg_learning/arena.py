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
from itertools import combinations, cycle, islice
from statistics import mean, stdev
from typing import TypeVar

from .contract import Bot, Choice, Decision
from .draft import SEATS, build_deck, run_draft
from .draft_bot import draft_bot
from .evidence import Finding
from .forge import Card, Forge, GameResult, Seat
from .play_bot import play_bot
from .setup_forge import Install
from .training import (
    DeckMatch,
    DraftTrainer,
    Episode,
    PlayedGame,
    PlayTrainer,
    deck_facts,
)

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
    """What a batch of games has led to."""

    games: int
    #: How often the learner won in this batch. Says nothing if it played against itself, so then it is None.
    won: float | None
    finding: Finding


def train_play(
    engines: Engines,
    trainer: PlayTrainer,
    make_opponent: MakeBot | None,
    sets: list[str],
    games: int,
    seed: int,
    *,
    itself: bool = False,
    batch: int = 200,
    temperature: float = 0.7,
) -> Iterator[Lesson]:
    """Plays games, taking turns between the sets, and learns after every batch.

    With `itself` the learner plays both sides and learns from both.
    """

    def play(forge: Forge, job: Matchup) -> PlayedGame:
        # A copy, because the weights may be updated while this game is going on.
        weights = trainer.weights.copy()

        def learner(number: int) -> Episode:
            return Episode(play_bot(weights, temperature=temperature, seed=2 * job.seed + number))

        me = learner(0)
        other = learner(1) if itself else None
        opponent = other.policy if other else make_opponent(job.seed + 1) if make_opponent else None

        def watch(bot: Bot, decision: Decision, choice: Choice) -> None:
            for episode in (me, other):
                if episode is not None:
                    episode.watch(bot, decision, choice)

        result, _ = play_matchup(forge, job, me.policy, opponent, watch)
        won = 0.5 if result.winner is None else float(result.winner == job.bot_seat)
        sides = [(me, won)] + ([(other, 1 - won)] if other else [])
        # The two games with the same pair of decks (see `matchups`) belong together.
        return PlayedGame(job.set_code, sides, half=(job.seed - job.bot_seat) // 2)

    streams = cycle([matchups(engines, set_code, games, seed) for set_code in sets])
    played = engines.each((next(s) for s in islice(streams, games)), play)
    for some in batches(played, batch):
        finding = trainer.learn(some)
        yield Lesson(len(some), None if itself else mean(game.sides[0][1] for game in some), finding)


def train_draft(
    engines: Engines,
    trainer: DraftTrainer,
    make_pilot: MakeBot | None,
    sets: list[str],
    drafts: int,
    seed: int,
    *,
    batch: int = 20,
    temperature: float = 0.7,
) -> Iterator[Lesson]:
    """Drafts with the learner in every seat, has all decks play each other, and learns from who wins."""

    def draft(forge: Forge, job: tuple[int, str]) -> list[DeckMatch]:
        number, set_code = job
        weights = trainer.weights.copy()
        table = [
            draft_bot(weights, temperature=temperature, seed=SEATS * number + seat) for seat in range(SEATS)
        ]
        seats = run_draft(forge, table, set_code, number)
        decks = [build_deck(forge, seat.pool, set_code, number) for seat in seats]
        facts = [deck_facts(deck, seat.pool) for deck, seat in zip(decks, seats, strict=True)]
        matches = []
        for game, (one, other) in enumerate(combinations(range(SEATS), 2)):
            if game % 2:
                one, other = other, one
            outcome = play_decks(forge, decks[one], decks[other], make_pilot, set_code, 100 * number + game)
            matches.append(DeckMatch(set_code, facts[one], facts[other], outcome, half=number))
        return matches

    jobs = enumerate(islice(cycle(sets), drafts), start=seed)
    for some in batches(engines.each(jobs, draft), batch):
        matches = [match for of_draft in some for match in of_draft]
        yield Lesson(len(matches), None, trainer.learn(matches))


def batches(items: Iterable[Job], size: int) -> Iterator[list[Job]]:
    items = iter(items)
    while some := list(islice(items, size)):
        yield some


def play_decks(
    forge: Forge, one: list[Card], other: list[Card], make_pilot: MakeBot | None, set_code: str, seed: int
) -> float:
    """One game between two decks with the same kind of pilot: 1 if the first wins, 0.5 for a draw."""
    pilots = [make_pilot(seed), make_pilot(seed + 1)] if make_pilot else [None, None]
    seats = [Seat("one", one, pilots[0]), Seat("other", other, pilots[1])]
    result = forge.play(seats, seed, set_code=set_code)
    return 0.5 if result.winner is None else float(result.winner == 0)


def compare_drafters(
    engines: Engines, drafters: list[Bot], make_pilot: MakeBot | None, set_code: str, drafts: int, seed: int
) -> Iterator[list[float]]:
    """Gives each drafter the same seat in the same drafts, and yields their deck strengths per draft.

    The packs are the same, so the difference between two drafters says more than either number.
    """

    def draft(forge: Forge, number: int) -> list[float]:
        return [deck_strength(forge, bot, make_pilot, set_code, number) for bot in drafters]

    return engines.each(range(seed, seed + drafts), draft)


def deck_strength(forge: Forge, drafter: Bot, make_pilot: MakeBot | None, set_code: str, seed: int) -> float:
    """Drafts in seat one and plays that deck against the seven others: the share of games it wins.

    The same kind of pilot plays both sides, so that this measures the deck and not the play.
    Without a pilot, Forge's AI plays.
    """
    table = [drafter, *(draft_bot() for _ in range(SEATS - 1))]
    seats = run_draft(forge, table, set_code, seed)
    mine, *others = [build_deck(forge, seat.pool, set_code, seed) for seat in seats]
    return mean(
        play_decks(forge, mine, theirs, make_pilot, set_code, 100 * seed + game)
        for game, theirs in enumerate(others)
    )
