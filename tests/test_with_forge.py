# SPDX-License-Identifier: GPL-3.0-or-later
"""Whole drafts and games on the real Forge engine. Run with `pytest -m forge`."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections import Counter

import pytest
from helpers import OneEngine

from mtg_learning.arena import Matchup, play_matchup, train_play
from mtg_learning.baselines import RandomBot
from mtg_learning.contract import Bot, Choice, Decision, Explanation
from mtg_learning.deck import build_deck
from mtg_learning.draft import run_draft
from mtg_learning.draft_bot import draft_bot
from mtg_learning.forge import Forge, ForgeError, Seat
from mtg_learning.play_bot import WEIGHTS, play_bot
from mtg_learning.setup_forge import Install, SetupError
from mtg_learning.training import PlayTrainer
from mtg_learning.weights import Weights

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


def test_the_playing_bot_learns_from_games_against_itself(forge):
    trainer = PlayTrainer(Weights(WEIGHTS), learn_general=False)
    (lesson,) = train_play(OneEngine(forge), trainer, None, ["FDN"], games=2, seed=1, itself=True)
    assert lesson.games == 2
    assert lesson.finding.rows > 50
    assert trainer.weights.general == WEIGHTS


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
        leaked = {name for name in secret - shown if json.dumps(name)[1:-1] in text}
        assert not leaked, f"{leaked} in a {decision.kind} decision"
        seen.append(decision.kind)

    mine = [{c["name"] for c in d} for d in decks[:2]]
    ever_shown = [set(), set()]
    forge.play([Seat("a", decks[0], Eager(seed=1)), Seat("b", decks[1], Eager(seed=2))], 3, on_choice=watch)
    assert len(seen) > 20


@pytest.mark.skipif(shutil.which("jcmd") is None, reason="needs jcmd, which comes with the JDK")
def test_finished_games_do_not_stay_in_memory(forge, decks):
    """A few dozen of them would fill it. With bots in both seats, Forge's AI does not clean up by itself."""
    for seed in range(4):
        forge.play([Seat("a", decks[0], play_bot()), Seat("b", decks[1], play_bot())], seed, max_turns=12)
    look = ["jcmd", str(forge._process.pid), "GC.class_histogram"]
    in_memory = subprocess.run(look, capture_output=True, text=True, check=True).stdout
    games = [
        int(line.split()[1]) for line in in_memory.splitlines() if line.split()[-1:] == ["forge.game.Game"]
    ]
    assert sum(games) <= 1


@pytest.mark.parametrize("bot", [play_bot(), None], ids=["bot", "forge-ai"])
def test_a_game_that_takes_too_long_is_a_draw(forge, decks, bot):
    result = forge.play([Seat("a", decks[0], bot), Seat("b", decks[1])], 1, max_turns=4)
    assert result.winner is None
    assert result.turns <= 5


def test_bots_choose_what_they_discard_and_sacrifice_as_a_cost(forge):
    spells = deck(Mountain=10, Swamp=10, Thrill_of_Possibility=6, Eaten_Alive=6, Infestation_Sage=8)
    prompts = Counter()
    for seed in range(3):
        result = forge.play(
            [Seat("a", spells, Eager(seed=seed)), Seat("b", spells, Eager(seed=seed + 9))],
            seed,
            on_choice=lambda bot, decision, choice: prompts.update([decision.prompt]),
        )
        assert not any("cost_cards" in counts for counts in result.delegated)
    assert prompts["Which cards do you discard to pay for Thrill of Possibility?"]
    assert prompts["What do you sacrifice to pay for Eaten Alive?"]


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


def watch_bots(forge, one, other, seeds):
    """Every decision of our playing bot on both sides, as (decision, choice, game log)."""
    seen = []
    for seed in seeds:
        game = []
        result = forge.play(
            [Seat("a", one, play_bot()), Seat("b", other, play_bot())],
            seed,
            on_choice=lambda bot, decision, choice, game=game: game.append((decision, choice)),
        )
        seen += [(decision, choice, result.log) for decision, choice in game]
    return seen


def test_divided_damage_goes_where_the_bot_says(forge):
    """Two damage among one or two targets: a 2/2 dies only if it gets both."""
    burn, bears = deck(Mountain=20, Forked_Bolt=20), deck(Forest=20, Grizzly_Bears=20)
    killed = 0
    for decision, choice, log in watch_bots(forge, burn, bears, range(2)):
        if decision.kind == "share" and "Grizzly Bears" in decision.prompt:
            assert decision.option(choice.picks[0]).text == "2"
            killed += 1
            assert any("deals 2 damage to Grizzly Bears" in line for line in log)
            assert not any("deals 1 damage to Grizzly Bears" in line for line in log)
    assert killed


def test_players_who_swap_places_are_dealt_the_same_cards(forge, decks):
    """So two players who decide alike win equally often, and what is left of a score is the play."""
    one, two = decks[:2]
    pair = [Matchup(one, two, 0, 1, 5, "FDN"), Matchup(two, one, 1, 2, 5, "FDN")]
    first, second = (play_matchup(forge, game, play_bot(), play_bot())[0] for game in pair)
    assert (first.winner, first.turns, first.life) == (second.winner, second.turns, second.life)


def test_auras_go_to_the_side_they_are_good_for(forge):
    """Claustrophobia keeps a creature tapped. Bonds of Faith helps Humans and holds back everyone else."""
    spells = deck(Island=8, Plains=8, Claustrophobia=8, Bonds_of_Faith=8, Elite_Vanguard=8)
    bears = deck(Forest=18, Grizzly_Bears=22)
    sides = {"Claustrophobia": set(), "Bonds of Faith": set()}
    for decision, choice, _ in watch_bots(forge, spells, bears, range(4)):
        if decision.kind == "target":
            card = decision.option(choice.picks[0]).card
            source = decision.option(choice.picks[0]).data["source"]
            sides[source].add((card["name"], decision.option(choice.picks[0]).data["harmful"]))
    assert sides["Claustrophobia"] == {("Grizzly Bears", True)}
    assert sides["Bonds of Faith"] <= {("Grizzly Bears", True), ("Elite Vanguard", False)}


def test_lands_that_fetch_other_lands_are_used(forge):
    wilds, offered, used = deck(Forest=12, Evolving_Wilds=8, Grizzly_Bears=20), 0, 0
    for decision, choice, _ in watch_bots(forge, wilds, deck(Forest=18, Grizzly_Bears=22), range(3)):
        fetches = {o.id for o in decision.options if o.data.get("finds_land")}
        offered += bool(fetches)
        used += bool(fetches & set(choice.picks))
    assert used > offered / 2


def test_an_optional_ability_is_declined_when_it_only_hurts_its_owner(forge):
    """Geistcatcher's Rig may deal 4 damage to a creature with flying, and here only its owner has any."""
    rigs = deck(Island=20, **{"Geistcatcher's Rig": 10}, Wind_Drake=10)
    answers = [
        (decision.options[0].data["targets_mine"], decision.option(choice.picks[0]).kind)
        for decision, choice, _ in watch_bots(forge, rigs, deck(Forest=40), range(4))
        if decision.kind == "confirm" and decision.options[0].data["source"] == "Geistcatcher's Rig"
    ]
    assert answers
    assert set(answers) == {(1, "no")}


def test_an_amount_that_gives_away_a_hidden_card_is_left_out(forge):
    """Riddle of Lightning deals damage equal to the mana value of a card nobody has seen yet."""
    riddle, bears = deck(Mountain=24, Riddle_of_Lightning=16), deck(Forest=20, Grizzly_Bears=20)
    targets = [d for d, _, _ in watch_bots(forge, riddle, bears, range(2)) if d.kind == "target"]
    assert targets
    assert not any("damage" in option.data for decision in targets for option in decision.options)


def test_options_say_what_is_really_on_offer(forge):
    """Half of an Adventure is not a creature, and a card's owner hears "top or bottom", not "yes or no"."""
    giants = deck(Mountain=20, Bonecrusher_Giant=20)
    voyage = deck(Island=20, Uncharted_Voyage=12, Vampire_Gourmand=0, Monastery_Flock=8)
    seen = watch_bots(forge, giants, [card for card in voyage if card["count"]], range(2))
    stomps = [o for d, _, _ in seen for o in d.options if o.text == "Cast Stomp"]
    assert stomps
    assert not any(o.card["is_creature"] or o.data["effect"] != "DealDamage" for o in stomps)
    either = [d for d, _, _ in seen if d.kind == "either"]
    assert either
    assert {tuple(o.text for o in d.options) for d in either} == {("Top", "Bottom")}


def test_bots_choose_what_pays_for_a_trigger(forge):
    spells = deck(Swamp=17, Vampire_Gourmand=12, Infestation_Sage=11)
    prompts = Counter(d.prompt for d, _, _ in watch_bots(forge, spells, spells, range(2)))
    assert prompts["What do you sacrifice to pay for Vampire Gourmand?"]


def test_a_face_down_card_is_known_to_its_owner_only(forge):
    morphs, bears = deck(Plains=20, Island=10, Master_of_Pearls=10), deck(Forest=20, Grizzly_Bears=20)
    mine, theirs = [], []
    for decision, _, _ in watch_bots(forge, morphs, bears, range(3)):
        for side, out in (("me", mine), ("opponent", theirs)):
            out += [c for c in decision.state[side]["battlefield"] if c.get("face_down")]
    assert {c["name"] for c in mine} == {"Master of Pearls"}
    assert {c["name"] for c in theirs} == {"face-down card"}
    assert all(c["id"] < 0 and not c["mana_cost"] for c in theirs)


def test_every_play_on_offer_can_be_completed(forge):
    """Cards with costs and choices that are easy to offer without checking that they can be paid."""
    modes = deck(Mountain=14, Swamp=6, Torch_the_Tower=5, Explosive_Derailment=5, Wretched_Confluence=10)
    taps = deck(Island=18, Interface_Ace=4, Wurmwall_Sweeper=5, Ornithopter=6, Repeal=7)
    dragons = deck(Mountain=20, Shivan_Dragon=10, Blitz_Automaton=10)
    kinds: Counter[str] = Counter()
    pumps = 0
    for seed, (one, other) in enumerate([(modes, taps), (dragons, modes), (taps, dragons)]):
        game: Counter[tuple[int, str]] = Counter()

        def watch(bot, decision, choice, game=game):
            kinds.update([decision.kind])
            for pick in choice.picks:
                game[decision.state["turn"], decision.option(pick).text] += 1

        seats = [Seat("a", one, Eager(seed=seed)), Seat("b", other, Eager(seed=seed + 9))]
        assert forge.play(seats, seed, on_choice=watch).notices == 0
        pumps = max([pumps, *(n for (_, text), n in game.items() if text.startswith("Shivan Dragon: {R}"))])
    assert {"mode", "tap", "number"} <= kinds.keys()
    assert pumps > 4


def test_a_bot_that_always_mulligans_still_gets_a_game(forge, decks):
    class Picky(RandomBot):
        def choose(self, decision: Decision) -> Choice:
            if decision.kind == "mulligan":
                return Choice((1,), Explanation(""))
            return super().choose(decision)

    result = forge.play([Seat("a", decks[0], Picky(seed=1)), Seat("b", decks[1])], 1)
    assert result.turns > 0
