# SPDX-License-Identifier: GPL-3.0-or-later
"""An eight-player booster draft: opens packs, passes them around and asks each seat's bot to pick."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .contract import Bot, Choice, Decision, Option
from .draft_bot import main_colors
from .forge import Card, Forge
from .records import Recorder

SEATS = 8
ROUNDS = 3


@dataclass
class DraftSeat:
    bot: Bot
    pool: list[Card] = field(default_factory=list)


def pick_decision(
    seat: int, set_code: str, round_number: int, pick: int, pack: list[Card], pool: list[Card]
) -> Decision:
    """The question a drafter gets: one option per card, and everything that seat knows."""
    return Decision(
        kind="draft_pick",
        seat=seat,
        prompt=f"Pack {round_number}, pick {pick}: which card do you take?",
        options=tuple(Option(i, "card", card["name"], data={"card": card}) for i, card in enumerate(pack)),
        state={"round": round_number, "pick": pick, "pool": list(pool)},
        set_code=set_code,
    )


def run_draft(
    forge: Forge,
    bots: list[Bot],
    set_code: str,
    seed: int,
    *,
    recorder: Recorder | None = None,
    on_choice: Callable[[Bot, Decision, Choice], None] | None = None,
) -> list[DraftSeat]:
    """Drafts three packs. Packs go to the next seat in rounds one and three, and back in round two."""
    seats = [DraftSeat(bot) for bot in bots]
    boosters = forge.open_packs(set_code, ROUNDS * len(seats), seed)
    for round_index in range(ROUNDS):
        packs = boosters[round_index * len(seats) : (round_index + 1) * len(seats)]
        step = 1 if round_index % 2 == 0 else -1
        pick = 0
        while any(packs):
            pick += 1
            for number, (seat, pack) in enumerate(zip(seats, packs, strict=True)):
                decision = pick_decision(number, set_code, round_index + 1, pick, pack, seat.pool)
                choice = seat.bot.choose(decision)
                decision.check(choice.picks)
                if recorder is not None:
                    recorder.decision(seat.bot, decision, choice)
                if on_choice is not None:
                    on_choice(seat.bot, decision, choice)
                seat.pool.append(pack.pop(choice.picks[0]))
            packs = [packs[(number - step) % len(seats)] for number in range(len(seats))]
    return seats


def build_deck(forge: Forge, pool: list[Card], set_code: str, seed: int) -> list[Card]:
    """A 40-card deck in the pool's two strongest colors. Forge picks the cards for now."""
    return forge.build_deck(pool, sorted(main_colors(pool)), set_code, seed)
