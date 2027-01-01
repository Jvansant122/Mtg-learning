# SPDX-License-Identifier: GPL-3.0-or-later
"""The `mtgl` command."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import records
from .arena import MakeBot, evaluate, train_draft, train_play
from .baselines import RandomBot, RatingDrafter
from .contract import Bot
from .draft import SEATS, build_deck, run_draft
from .draft_bot import draft_bot
from .forge import Forge, ForgeError, Seat
from .play_bot import play_bot
from .policy import LinearPolicy
from .setup_forge import Install, SetupError, set_up
from .training import Reinforce
from .transcript import transcript

DEFAULT_SET = "FDN"


def main(arguments: list[str] | None = None) -> int:
    options = parser().parse_args(arguments)
    # Card names hold accents that some Windows consoles cannot print by default.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        options.run(options)
    except (SetupError, ForgeError, FileNotFoundError) as error:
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
    common(command)
    command.add_argument("--opponent", choices=["forge", "self", "random"], default="forge")
    command.add_argument("--play-weights", type=Path, help="weights for the playing bot")
    command.add_argument("--draft-weights", type=Path, help="weights for the drafting bot")
    command.add_argument("--out", type=Path, default=Path("runs/latest.jsonl"))
    command.set_defaults(run=run)

    command = commands.add_parser("show", help="print what the bots did in a run, and why")
    command.add_argument("record", type=Path, nargs="?", default=Path("runs/latest.jsonl"))
    command.add_argument("--seat", type=int, default=1, help="whose decisions to show (0 for everyone)")
    command.add_argument("--all", action="store_true", help="also show when the bot simply passed")
    command.set_defaults(run=show)

    command = commands.add_parser("evaluate", help="play many games and report the win rate")
    common(command)
    command.add_argument("--games", type=int, default=40)
    command.add_argument("--workers", type=int, default=2, help="Forge processes to run side by side")
    command.add_argument("--bot", choices=["linear", "random"], default="linear")
    command.add_argument("--weights", type=Path, help="weights for the playing bot")
    command.add_argument("--opponent", choices=["forge", "self", "random"], default="forge")
    command.set_defaults(run=run_evaluation)

    command = commands.add_parser("train", help="improve a bot's weights by playing")
    command.add_argument("what", choices=["play", "draft"])
    common(command)
    command.add_argument("--episodes", type=int, default=100, help="games (play) or drafts (draft)")
    command.add_argument("--opponent", choices=["forge", "self"], default="forge", help="for play only")
    command.add_argument("--learning-rate", type=float, default=0.1)
    command.add_argument("--temperature", type=float, default=1.0, help="how much the bot experiments")
    command.add_argument("--weights", type=Path, help="weights to start from")
    command.add_argument("--out", type=Path, help="where to save (default data/weights/WHAT.json)")
    command.set_defaults(run=train)
    return top


def common(command: argparse.ArgumentParser) -> None:
    command.add_argument("--set", default=DEFAULT_SET, help=f"set code to draft (default {DEFAULT_SET})")
    command.add_argument("--seed", type=int, default=1)


def with_weights(bot: LinearPolicy, weights: Path | None) -> LinearPolicy:
    if weights is not None:
        bot.load(weights)
    return bot


def opponent_maker(name: str, weights: Path | None) -> MakeBot | None:
    """None stands for Forge's own AI."""
    if name == "random":
        return lambda seed: RandomBot(seed=seed)
    if name == "self":
        return lambda _: with_weights(play_bot("play-linear (opponent)"), weights)
    return None


def run(options: argparse.Namespace) -> None:
    drafter = with_weights(draft_bot(), options.draft_weights)
    # The rest of the table takes the best rated card, which keeps the draft honest without more bots.
    table: list[Bot] = [drafter, *(RatingDrafter() for _ in range(SEATS - 1))]
    player = with_weights(play_bot(), options.play_weights)
    make_opponent = opponent_maker(options.opponent, options.play_weights)
    opponent = make_opponent(options.seed) if make_opponent else None
    with Forge(Install.default()) as forge, records.Recorder(options.out) as recorder:
        print(f"Drafting {options.set} with {SEATS} seats...")
        seats = run_draft(forge, table, options.set, options.seed, recorder=recorder)
        mine, theirs = (build_deck(forge, seats[i].pool, options.set, options.seed) for i in (0, 1))
        print("The bot's deck: " + ", ".join(f"{c['count']} {c['name']}" for c in mine))
        print("Playing...")
        result = forge.play(
            [
                Seat(player.name, mine, player),
                Seat(opponent.name if opponent else "forge-ai", theirs, opponent),
            ],
            options.seed,
            recorder=recorder,
        )
    won = {None: "It was a draw", 0: "The bot won", 1: "The bot lost"}[result.winner]
    print(f"{won} on turn {result.turns}. Life totals: {result.life[0]} to {result.life[1]}.")
    print(f"Every decision is in {options.out}. Read it with: mtgl show {options.out}")


def show(options: argparse.Namespace) -> None:
    seat = options.seat - 1 if options.seat > 0 else None
    for line in transcript(records.read(options.record), seat=seat, everything=options.all):
        print(line)


def run_evaluation(options: argparse.Namespace) -> None:
    if options.bot == "random":

        def make_bot(seed: int) -> Bot:
            return RandomBot(seed=seed)
    else:

        def make_bot(seed: int) -> Bot:
            return with_weights(play_bot(), options.weights)

    score = evaluate(
        Install.default(),
        make_bot,
        opponent_maker(options.opponent, options.weights),
        options.set,
        options.games,
        options.seed,
        workers=options.workers,
        say=lambda text: print(text, file=sys.stderr),
    )
    print(f"{options.bot} against {options.opponent}, {options.set}")
    print(score.describe())


def train(options: argparse.Namespace) -> None:
    make = play_bot if options.what == "play" else draft_bot
    policy = with_weights(make(temperature=options.temperature, seed=options.seed), options.weights)
    trainer = Reinforce(policy, learning_rate=options.learning_rate)
    out = options.out or Path("data/weights") / f"{options.what}.json"
    with Forge(Install.default()) as forge:
        if options.what == "play":
            make_opponent = opponent_maker(options.opponent, options.weights)
            opponent = make_opponent(options.seed) if make_opponent else None
            rewards = train_play(forge, trainer, opponent, options.set, options.episodes, options.seed)
        else:
            rewards = train_draft(forge, trainer, options.set, options.episodes, options.seed)
        for number, reward in enumerate(rewards, start=1):
            print(f"{number}/{options.episodes}: reward {reward:+.2f}, average {trainer.average_reward:+.2f}")
            policy.save(out)
    print(f"Saved the weights to {out}.")


if __name__ == "__main__":
    sys.exit(main())
