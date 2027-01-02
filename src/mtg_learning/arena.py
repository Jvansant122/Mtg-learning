# SPDX-License-Identifier: GPL-3.0-or-later
"""Plays many games, for measuring bots and for training them."""

from __future__ import annotations

import math
import queue
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, as_completed, wait
from dataclasses import dataclass, field, replace
from itertools import chain, combinations, count, islice
from statistics import mean, stdev
from typing import TypeVar

from .contract import Bot, Choice, Decision
from .draft import SEATS, build_deck, run_draft
from .draft_bot import draft_bot
from .evidence import Finding
from .forge import Card, Forge, ForgeError, GameResult, Seat
from .play_bot import play_bot
from .setup_forge import Install
from .training import (
    DeckMatch,
    DraftTrainer,
    Episode,
    PlayedGame,
    PlayTrainer,
    sum_of_cards,
)
from .weights import Weights

#: Makes a bot for one game from a seed.
MakeBot = Callable[[int], Bot]
OnChoice = Callable[[Bot, Decision, Choice], None]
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
        self._install = install
        self._all: list[Forge] = []
        self._free: queue.Queue[Forge] = queue.Queue()
        self._closed = False
        try:
            for _ in range(count):
                self._free.put(self._start())
        except BaseException:
            self.close()
            raise

    def _start(self) -> Forge:
        self._all.append(Forge(self._install, name=f"bridge-{len(self._all) + 1}"))
        return self._all[-1]

    def each(self, jobs: Iterable[Job], work: Callable[[Forge, Job], Result]) -> Iterator[Result]:
        """Does `work` for every job on all engines at once, and yields the results as they come in.

        If Forge dies, the job gets one more try with a fresh one, so that a long run does not end there.
        """

        def run(job: Job) -> Result:
            forge = self._free.get()
            try:
                try:
                    return work(forge, job)
                except ForgeError as error:
                    if forge.running or self._closed:
                        raise
                    print(f"Trying once more: {error}", file=sys.stderr)
                    forge = self._start()
                    return work(forge, job)
            finally:
                self._free.put(forge)

        workers = self._free.qsize()
        pool = ThreadPoolExecutor(workers)
        running: set[Future[Result]] = set()
        try:
            for job in jobs:
                running.add(pool.submit(run, job))
                # One job is enough to have waiting. Later ones may depend on what these teach.
                if len(running) > workers:
                    done, running = wait(running, return_when=FIRST_COMPLETED)
                    for one in done:
                        yield one.result()
            for one in as_completed(running):
                yield one.result()
        finally:
            # After an error, do not play on before showing it.
            pool.shutdown(wait=False, cancel_futures=True)

    def close(self) -> None:
        self._closed = True
        for forge in self._all:
            forge.close()

    def __enter__(self) -> Engines:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


@dataclass(frozen=True)
class Table:
    """One draft, whose decks then play each other."""

    set_code: str
    seed: int
    #: At most one game per seat.
    games: int


def tables(set_code: str, games: int, seed: int) -> Iterator[Table]:
    """Enough drafts for this many games."""
    for made in range(0, games, SEATS):
        yield Table(set_code, seed + made, min(SEATS, games - made))


def matchups(forge: Forge, table: Table) -> list[Matchup]:
    """Drafts decks, then has each pair of decks play twice with the decks swapped.

    Swapping takes the decks' strength out of the comparison: what is left is the play.
    """
    seats = run_draft(forge, [draft_bot() for _ in range(SEATS)], table.set_code, table.seed)
    pairs = (table.games + 1) // 2
    decks = [build_deck(forge, seat.pool, table.set_code, table.seed) for seat in seats[: 2 * pairs]]
    games = []
    for one, two in zip(decks[::2], decks[1::2], strict=True):
        for bot_seat, (mine, theirs) in enumerate(((one, two), (two, one))):
            games.append(Matchup(mine, theirs, bot_seat, table.seed + len(games), table.set_code))
    return games[: table.games]


def play_matchup(
    forge: Forge,
    matchup: Matchup,
    bot: Bot,
    opponent: Bot | None,
    on_choice: OnChoice | None = None,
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

    def play(forge: Forge, table: Table) -> list[tuple[GameResult, int, int]]:
        played = []
        for job in matchups(forge, table):
            opponent = make_opponent(job.seed + 1) if make_opponent else None
            result, made = play_matchup(forge, job, make_bot(job.seed), opponent)
            played.append((result, job.bot_seat, made))
        return played

    for played in engines.each(tables(set_code, games, seed), play):
        for result, bot_seat, made in played:
            score.add(result, bot_seat, made)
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

    def play(forge: Forge, job: tuple[Table, int]) -> list[PlayedGame]:
        table, half = job
        # A copy, because the weights may be updated while these games are going on.
        weights = trainer.weights.copy()
        return [play_one(forge, weights, matchup, half) for matchup in matchups(forge, table)]

    def play_one(forge: Forge, weights: Weights, job: Matchup, half: int) -> PlayedGame:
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
        return PlayedGame(job.set_code, sides, half)

    def jobs() -> Iterator[tuple[Table, int]]:
        """Takes turns between the sets. Every set gets drafts in both halves."""
        of_sets = [tables(set_code, games, seed) for set_code in sets]
        left = games
        for half in count():
            for of_set in of_sets:
                if left <= 0:
                    return
                table = next(of_set)
                yield replace(table, games=min(table.games, left)), half
                left -= table.games

    for some in batches(chain.from_iterable(engines.each(jobs(), play)), batch):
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
    temperature: float = 1.0,
) -> Iterator[Lesson]:
    """Drafts with the learner in every seat, has all decks play each other, and learns from who wins.

    Credit goes to the cards that a player saw, because the rest of the deck had no part in the game.
    """

    def draft(forge: Forge, job: tuple[int, str, int]) -> list[DeckMatch]:
        number, set_code, half = job
        weights = trainer.weights.copy()
        table = [
            draft_bot(weights, temperature=temperature, seed=SEATS * number + seat) for seat in range(SEATS)
        ]
        seats = run_draft(forge, table, set_code, number)
        decks = [build_deck(forge, seat.pool, set_code, number) for seat in seats]
        matches = []
        for game, (one, other) in enumerate(combinations(range(SEATS), 2)):
            if game % 2:
                one, other = other, one
            seen = CardsSeen()
            outcome = play_decks(
                forge, decks[one], decks[other], make_pilot, set_code, 100 * number + game, seen.watch
            )
            cards = (
                sum_of_cards(seen.by_seat.get(seat) or main_deck(decks[player]), seats[player].pool)
                for seat, player in enumerate((one, other))
            )
            matches.append(DeckMatch(set_code, *cards, outcome, half))
        return matches

    # Every set needs drafts in both halves.
    jobs = ((seed + made, sets[made % len(sets)], made // len(sets)) for made in range(drafts))
    for some in batches(engines.each(jobs, draft), batch):
        matches = [match for of_draft in some for match in of_draft]
        yield Lesson(len(matches), None, trainer.learn(matches))


def batches(items: Iterable[Job], size: int) -> Iterator[list[Job]]:
    items = iter(items)
    while some := list(islice(items, size)):
        yield some


def main_deck(deck: list[Card]) -> Counter[str]:
    names: Counter[str] = Counter()
    for entry in deck:
        names[entry["name"]] += entry["count"]
    return names


class CardsSeen:
    """The cards that reached each seat's hand in one game. Only bots show theirs; Forge's AI does not."""

    def __init__(self) -> None:
        self._names: dict[int, dict[int, str]] = {}

    def watch(self, _: Bot, decision: Decision, __: Choice) -> None:
        # Before the first turn the hand may still be sent back.
        if decision.state["turn"]:
            hand = {card["id"]: card["name"] for card in decision.state["me"]["hand"]}
            self._names.setdefault(decision.seat, {}).update(hand)

    @property
    def by_seat(self) -> dict[int, Counter[str]]:
        return {seat: Counter(names.values()) for seat, names in self._names.items()}


def play_decks(
    forge: Forge,
    one: list[Card],
    other: list[Card],
    make_pilot: MakeBot | None,
    set_code: str,
    seed: int,
    on_choice: OnChoice | None = None,
) -> float:
    """One game between two decks with the same kind of pilot: 1 if the first wins, 0.5 for a draw."""
    pilots = [make_pilot(seed), make_pilot(seed + 1)] if make_pilot else [None, None]
    seats = [Seat("one", one, pilots[0]), Seat("other", other, pilots[1])]
    result = forge.play(seats, seed, set_code=set_code, on_choice=on_choice)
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
