# SPDX-License-Identifier: GPL-3.0-or-later
"""Whole drafts and games on the real Forge engine. Run with `pytest -m forge`."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from mtg_learning.baselines import RandomBot
from mtg_learning.contract import Bot, Choice, Decision, Explanation
from mtg_learning.draft import build_deck, run_draft
from mtg_learning.draft_bot import draft_bot
from mtg_learning.forge import Forge, ForgeError, Seat
from mtg_learning.play_bot import play_bot
from mtg_learning.setup_forge import Install, SetupError

pytestmark = pytest.mark.forge


@pytest.fixture(scope="module")
def forge():
    install = Install.default()
    try:
        install.check()
    except SetupError as error:
        pytest.skip(str(error))
    with Forge(install, name="tests") as running:
        yield running


@pytest.fixture(scope="module")
def draft(forge):
    return run_draft(forge, [draft_bot() for _ in range(8)], "FDN", seed=7)


@pytest.fixture(scope="module")
def decks(forge, draft):
    return [build_deck(forge, seat.pool, "FDN", 7) for seat in draft]


class Eager(RandomBot):
    """Random, but acts more often than it passes, so that a short game sees many kinds of decision."""

    def choose(self, decision: Decision) -> Choice:
        if decision.kind == "priority" and len(decision.options) > 1 and self.random.random() < 0.7:
            return Choice((self.random.choice(decision.options[1:]).id,), Explanation(""))
        return super().choose(decision)


def deck(**counts: int) -> list[dict]:
    return [{"name": name.replace("_", " "), "set": "", "count": count} for name, count in counts.items()]


def test_a_draft_gives_everyone_a_legal_deck(draft, decks):
    assert {len(seat.pool) for seat in draft} == {42}
    for seat, main in zip(draft, decks, strict=True):
        assert sum(card["count"] for card in main) == 40
        pool = Counter(card["name"] for card in seat.pool)
        for card in main:
            assert card["is_basic"] or card["count"] <= pool[card["name"]]


def test_the_same_seed_gives_the_same_draft(forge, draft):
    again = run_draft(forge, [draft_bot() for _ in range(8)], "FDN", seed=7)
    assert [s.pool for s in again] == [s.pool for s in draft]


def test_a_set_forge_does_not_know_is_an_error_and_not_a_crash(forge):
    with pytest.raises(ForgeError, match="no booster"):
        forge.open_packs("NOPE", 1, 1)
    assert len(forge.open_packs("FDN", 2, 1)) == 2


def test_the_playing_bot_finishes_games_against_forges_ai(forge, decks):
    for seed in range(2):
        result = forge.play([Seat("bot", decks[0], play_bot()), Seat("ai", decks[1])], seed)
        assert result.winner in (0, 1)
        assert result.notices == 0


def test_bots_never_see_hidden_cards(forge, decks):
    """Each side's deck holds names the other's does not, so a leaked name gives itself away."""
    seen = []

    def watch(bot: Bot, decision: Decision, choice: Choice) -> None:
        opponent = decision.state["opponent"]
        assert "hand" not in opponent
        assert "library" not in opponent and "library" not in decision.state["me"]
        shown = {c["name"] for zone in ("battlefield", "graveyard", "exile") for c in opponent[zone]}
        shown |= {item["card"]["name"] for item in decision.state["stack"]}
        secret = ({c["name"] for c in decks[1 - decision.seat]} - mine[decision.seat]) - ever_shown[
            decision.seat
        ]
        ever_shown[decision.seat] |= shown
        text = json.dumps(decision.to_json())
        leaked = {name for name in secret - shown if json.dumps(name) in text}
        assert not leaked, f"{leaked} in a {decision.kind} decision"
        seen.append(decision.kind)

    mine = [{c["name"] for c in d} for d in decks[:2]]
    ever_shown = [set(), set()]
    forge.play([Seat("a", decks[0], Eager(seed=1)), Seat("b", decks[1], Eager(seed=2))], 3, on_choice=watch)
    assert len(seen) > 20


def test_a_game_that_takes_too_long_is_a_draw(forge, decks):
    result = forge.play([Seat("a", decks[0], play_bot()), Seat("b", decks[1])], 1, max_turns=4)
    assert result.winner is None
    assert result.turns <= 5


def test_bots_decide_modes_targets_x_kicker_and_scry(forge):
    """Random choices on cards picked for the questions they ask. Nothing may break, and all must be asked."""
    spells = deck(
        Mountain=10,
        Island=10,
        Banefire=4,
        Forked_Bolt=4,
        Burst_Lightning=4,
        Izzet_Charm=4,
        Essence_Scatter=4,
        Opt=4,
        Flametongue_Kavu=4,
    )
    creatures = deck(
        Forest=10,
        Plains=8,
        Grizzly_Bears=4,
        Llanowar_Elves=4,
        Giant_Growth=4,
        Pacifism=4,
        Mentor_of_the_Meek=4,
    )
    kinds: Counter[str] = Counter()
    for seed in range(4):
        forge.play(
            [Seat("spells", spells, Eager(seed=seed)), Seat("creatures", creatures, Eager(seed=seed + 50))],
            seed,
            on_choice=lambda bot, decision, choice: kinds.update([decision.kind]),
        )
    wanted = {"mulligan", "priority", "target", "mode", "number", "optional_cost", "scry", "confirm"}
    assert wanted | {"attack", "block"} <= kinds.keys()
