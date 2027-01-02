# SPDX-License-Identifier: GPL-3.0-or-later
"""The `mtgl` command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from pathlib import Path
from statistics import mean

from . import draft_bot as draft_bot_module
from . import play_bot as play_bot_module
from . import records
from .arena import (
    Engines,
    Lesson,
    MakeBot,
    compare_drafters,
    evaluate,
    mean_interval,
    train_draft,
    train_play,
)
from .baselines import RandomBot, RatingDrafter
from .contract import Bot
from .deck import build_deck
from .draft import SEATS, run_draft
from .draft_bot import draft_bot
from .forge import Forge, ForgeError, Seat
from .play_bot import play_bot
from .setup_forge import Install, SetupError, set_up
from .training import DraftTrainer, PlayTrainer
from .transcript import transcript
from .weights import CARD, Weights, WeightsError

DEFAULT_SET = "FDN"
SET = {"default": DEFAULT_SET, "help": f"set code to draft (default {DEFAULT_SET})"}
PLAYERS = {"choices": ["forge", "handset", "random"], "default": "forge"}
#: Far from where training starts, so that a bot is not measured on the drafts it learned from.
EVALUATION_SEED = 1_000_000
#: How many of the largest changes to print after each batch.
SHOWN_CHANGES = 6
WHO = "Forge's AI, our playing bot with its hand-set weights, or random play"
#: The same for training and measuring, because a card is as good as the player who plays it.
PILOT = {
    "choices": PLAYERS["choices"],
    "default": "handset",
    "help": f"who plays the decks out: {WHO} (default: handset)",
}


def main(arguments: list[str] | None = None) -> int:
    options = parser().parse_args(arguments)
    # Card names hold accents that some Windows consoles cannot print by default.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        options.run(options)
    except (SetupError, ForgeError, WeightsError, FileNotFoundError) as error:
        print(f"mtgl: {error}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        sys.stderr.close()
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="mtgl", description="Bots that draft and play limited Magic in Forge.")
    commands = top.add_subparsers(required=True, metavar="COMMAND")

    command = commands.add_parser("setup", help="download Forge and build the bridge to it")
    command.set_defaults(run=lambda _: set_up(Install.default()))

    command = commands.add_parser(
        "run", help="draft, build decks and play one game, recording every decision"
    )
    command.add_argument("--set", **SET)
    command.add_argument("--seed", type=int, default=1)
    command.add_argument("--opponent", **PLAYERS, help=f"who to play against: {WHO}")
    command.add_argument("--play-weights", type=Path, help="weights for the playing bot")
    command.add_argument("--draft-weights", type=Path, help="weights for the drafting bot")
    command.add_argument("--out", type=Path, default=Path("runs/latest.jsonl"))
    command.set_defaults(run=run)

    command = commands.add_parser("show", help="print what the bots did in a run, and why")
    command.add_argument("record", type=Path, nargs="?", default=Path("runs/latest.jsonl"))
    command.add_argument("--seat", type=int, default=1, help="whose decisions to show (0 for everyone)")
    command.add_argument("--all", action="store_true", help="also show when the bot simply passed")
    command.set_defaults(run=show)

    command = commands.add_parser("evaluate", help="measure a bot over many games")
    what = command.add_subparsers(required=True, metavar="WHAT")
    play = what.add_parser(
        "play", help="the playing bot's win rate, with each pair of decks played both ways"
    )
    play.add_argument("--set", **SET)
    play.add_argument("--games", type=int, default=40)
    play.add_argument("--opponent", **PLAYERS, help=f"who to play against: {WHO}")
    play.add_argument("--random", action="store_true", help="measure a bot that plays at random instead")
    play.set_defaults(run=evaluate_play)
    draft = what.add_parser("draft", help="how the drafting bot's decks do next to the hand-set drafter's")
    draft.add_argument("--set", **SET)
    draft.add_argument("--drafts", type=int, default=20)
    draft.add_argument("--pilot", **PILOT)
    draft.set_defaults(run=evaluate_draft)
    for command in (play, draft):
        many_games(command, EVALUATION_SEED)
        command.add_argument("--weights", type=Path, help="the bot's weights (default: the hand-set ones)")

    command = commands.add_parser("train", help="improve a bot's weights from results")
    what = command.add_subparsers(required=True, metavar="WHAT")
    play = what.add_parser("play", help="the playing bot, from its games")
    play.add_argument(
        "--opponent",
        choices=["self", *PLAYERS["choices"]],
        default="self",
        help=f"who to play against: the learner itself (learns from both sides), {WHO}",
    )
    play.add_argument("--games", type=int, default=1000, help="games to learn from")
    play.add_argument("--batch", type=int, default=200, help="games between two updates")
    play.add_argument("--out", type=Path, default=Path("data/weights/play.json"))
    play.set_defaults(run=learn_to_play)
    draft = what.add_parser("draft", help="the drafting bot, from games between drafted decks")
    draft.add_argument("--pilot", **PILOT)
    draft.add_argument("--drafts", type=int, default=100, help="drafts to learn from, of 28 games each")
    draft.add_argument("--batch", type=int, default=20, help="drafts between two updates")
    draft.add_argument("--out", type=Path, default=Path("data/weights/draft.json"))
    draft.set_defaults(run=learn_to_draft)
    for command in (play, draft):
        command.add_argument(
            "--set",
            nargs="+",
            default=[DEFAULT_SET],
            metavar="SET",
            help="set codes; one set teaches only about that set, several also teach general Magic",
        )
        many_games(command, seed=1)
        heat = 0.7 if command is play else 1.0
        command.add_argument("--temperature", type=float, default=heat, help="how much the bot experiments")
        command.add_argument(
            "--weights",
            type=Path,
            help="weights to start from; also give a --seed past the games they come from, "
            "or the same luck counts twice",
        )

    command = commands.add_parser("weights", help="show what a bot has learned, in general and per set")
    command.add_argument("file", type=Path)
    command.add_argument("--top", type=int, default=10, help="how many lines per part, largest first")
    command.set_defaults(run=show_weights)
    return top


def many_games(command: argparse.ArgumentParser, seed: int) -> None:
    command.add_argument(
        "--seed",
        type=int,
        default=seed,
        help="number of the first draft or game; the same number gives the same packs (default: %(default)s)",
    )
    command.add_argument("--workers", type=int, default=2, help="Forge processes to run side by side")


def weights(start: dict[str, float], file: Path | None) -> Weights:
    """The hand-set weights, or the ones in a file."""
    result = Weights(start)
    if file is not None:
        result.load(file)
        unknown = sorted(result.general.keys() - start.keys())
        if start and unknown:
            raise WeightsError(f"{file} is not for this bot, which does not know {', '.join(unknown[:3])}")
    return result


def player(name: str) -> MakeBot | None:
    """Makes opponents and pilots by name. None stands for Forge's own AI."""
    makers: dict[str, MakeBot | None] = {
        "forge": None,
        "handset": lambda _: play_bot(name="hand-set bot"),
        "random": lambda seed: RandomBot(seed=seed),
    }
    return makers[name]


def run(options: argparse.Namespace) -> None:
    drafter = draft_bot(weights(draft_bot_module.WEIGHTS, options.draft_weights))
    # The rest of the table takes the best rated card, which keeps the draft honest without more bots.
    table: list[Bot] = [drafter, *(RatingDrafter() for _ in range(SEATS - 1))]
    bot = play_bot(weights(play_bot_module.WEIGHTS, options.play_weights))
    make_opponent = player(options.opponent)
    opponent = make_opponent(options.seed) if make_opponent else None
    with Forge(Install.default()) as forge, records.Recorder(options.out) as recorder:
        print(f"Drafting {options.set} with {SEATS} seats...")
        seats = run_draft(forge, table, options.set, options.seed, recorder=recorder)
        mine = build_deck(forge, seats[0].pool, options.set, options.seed, drafter.weights)
        theirs = build_deck(forge, seats[1].pool, options.set, options.seed)
        print("The bot's deck: " + ", ".join(f"{c['count']} {c['name']}" for c in mine))
        print("Playing...")
        result = forge.play(
            [
                Seat(bot.name, mine, bot),
                Seat(opponent.name if opponent else "forge-ai", theirs, opponent),
            ],
            options.seed,
            set_code=options.set,
            recorder=recorder,
        )
    won = {None: "It was a draw", 0: "The bot won", 1: "The bot lost"}[result.winner]
    print(f"{won} on turn {result.turns}. Life totals: {result.life[0]} to {result.life[1]}.")
    print(f"Every decision is in {options.out}. Read it with: mtgl show {options.out}")


def show(options: argparse.Namespace) -> None:
    seat = options.seat - 1 if options.seat > 0 else None
    for line in transcript(records.read(options.record), seat=seat, everything=options.all):
        print(line)


def evaluate_play(options: argparse.Namespace) -> None:
    learned = weights(play_bot_module.WEIGHTS, options.weights)
    make_bot = player("random") if options.random else lambda _: play_bot(learned)
    with Engines(Install.default(), options.workers) as engines:
        for score in evaluate(
            engines, make_bot, player(options.opponent), options.set, options.games, options.seed
        ):
            so_far = f"{score.wins} won, {score.losses} lost, {score.draws} drawn"
            print(f"{score.games}/{options.games}: {so_far}", file=sys.stderr)
    print(f"{'random' if options.random else 'playing bot'} against {options.opponent}, {options.set}")
    print(score.describe())
    if options.opponent == "forge":
        print("This is Forge's AI without look-ahead, which is weaker than the one in Forge's own app.")


def evaluate_draft(options: argparse.Namespace) -> None:
    drafters = [draft_bot(weights(draft_bot_module.WEIGHTS, options.weights)), draft_bot()]
    results = []
    with Engines(Install.default(), options.workers) as engines:
        for pair in compare_drafters(
            engines, drafters, player(options.pilot), options.set, options.drafts, options.seed
        ):
            results.append(pair)
            print(f"{len(results)}/{options.drafts}", file=sys.stderr)
    for title, scores in zip(("this drafter", "hand-set drafter"), zip(*results, strict=True), strict=True):
        print(f"{title}: its decks won {mean(scores):.0%} of their games")
    low, high = mean_interval([a - b for a, b in results])
    print(f"difference in the same drafts: {low:+.0%} to {high:+.0%} (95% interval, {len(results)} drafts)")


def learn_to_play(options: argparse.Namespace) -> None:
    trainer = PlayTrainer(
        weights(play_bot_module.WEIGHTS, options.weights), learn_general=len(set(options.set)) > 1
    )
    itself = options.opponent == "self"
    with Engines(Install.default(), options.workers) as engines:
        lessons = train_play(
            engines,
            trainer,
            None if itself else player(options.opponent),
            options.set,
            options.games,
            options.seed,
            itself=itself,
            batch=options.batch,
            temperature=options.temperature,
        )
        report(lessons, trainer.weights, options.out)


def learn_to_draft(options: argparse.Namespace) -> None:
    trainer = DraftTrainer(
        weights(draft_bot_module.WEIGHTS, options.weights), learn_general=len(set(options.set)) > 1
    )
    with Engines(Install.default(), options.workers) as engines:
        lessons = train_draft(
            engines,
            trainer,
            player(options.pilot),
            options.set,
            options.drafts,
            options.seed,
            batch=options.batch,
            temperature=options.temperature,
        )
        report(lessons, trainer.weights, options.out)


def report(lessons: Iterable[Lesson], learned: Weights, out: Path) -> None:
    """Saves the weights after every batch and says what the games showed so far."""
    games = 0
    for lesson in lessons:
        games += lesson.games
        found = lesson.finding
        won = "" if lesson.won is None else f"won {lesson.won:.0%} of the last {lesson.games}; "
        print(
            f"{games} games: {won}what was learned explains {found.explained:.2%} of the surprises in games "
            f"it was not taken from",
            flush=True,
        )
        if found.changes:
            print("  largest changes from the starting weights so far:")
        for (code, name), change in sorted(found.changes.items(), key=lambda c: -abs(c[1]))[:SHOWN_CHANGES]:
            print(f"  {change:+.2f}  {name.removeprefix(CARD)} ({code or 'general'})")
        learned.save(out)
    print(f"Saved the weights to {out}.")


def show_weights(options: argparse.Namespace) -> None:
    learned = weights({}, options.file)
    by_hand = next(
        (
            bot.WEIGHTS
            for bot in (play_bot_module, draft_bot_module)
            if bot.WEIGHTS.keys() == learned.general.keys()
        ),
        {},
    )
    general = {name: value - by_hand.get(name, 0.0) for name, value in learned.general.items()}
    parts = [("General Magic", {name: change for name, change in general.items() if change})]
    parts += [(f"Only in {code}", part) for code, part in sorted(learned.by_set.items())]
    for title, part in parts:
        print(f"{title}: {len(part)} weights moved from where they started")
        for name, value in sorted(part.items(), key=lambda item: -abs(item[1]))[: options.top]:
            print(f"  {value:+.2f}  {name.removeprefix(CARD)}")


if __name__ == "__main__":
    sys.exit(main())
