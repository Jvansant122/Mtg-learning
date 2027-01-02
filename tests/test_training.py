# SPDX-License-Identifier: GPL-3.0-or-later
import random

import pytest
from helpers import creature, decision, land, state

from mtg_learning.contract import Option
from mtg_learning.policy import LinearPolicy, Step
from mtg_learning.training import (
    SPELLS,
    DeckMatch,
    DraftTrainer,
    Episode,
    PlayedGame,
    PlayTrainer,
    rises,
    set_apart,
    sum_of_cards,
)
from mtg_learning.weights import CARD, Weights
from mtg_learning.win_chance import FACTS, WinChance, facts


def policy(weights=None, **more):
    return LinearPolicy(
        "test",
        lambda decision, option, picked: dict(option.data),
        Weights(weights or {"good": 0.0, "bad": 0.0}),
        {"good": "it is good", "bad": "it is bad"},
        **({"temperature": 1.0, "seed": 1} | more),
    )


def test_a_choice_is_compared_with_what_the_bot_would_do_on_average():
    bot = policy()
    step = Step(({"good": 1.0}, {"good": 1.0, "bad": 3.0}), may_stop=True, taken=0)
    assert set_apart(bot, step) == pytest.approx({"good": 1 - 2 / 3, "bad": -1.0})


def test_a_choice_without_a_choice_teaches_nothing():
    assert set_apart(policy(), Step(({"good": 1.0},), may_stop=False, taken=0)) == {}


def test_training_needs_a_bot_that_experiments():
    with pytest.raises(ValueError, match="temperature"):
        Episode(policy(temperature=0.0))


def test_only_the_learners_own_decisions_are_watched():
    bot, other = policy(), policy()
    episode = Episode(bot)
    question = decision("x", [Option(0, "x", "a", data={"good": 1.0}), Option(1, "x", "b")], state())
    for who in (bot, other, bot):
        episode.watch(who, question, who.choose(question))
    assert len(episode.choices) == len(episode.situations) == 2


def test_credit_goes_to_the_decisions_just_before_the_chances_changed():
    early, mistake, late = rises([0.5, 0.5, 0.2], [1, 2, 3], 0.0)
    assert mistake < early < 0
    assert late == pytest.approx(-0.2)


def test_the_order_of_decisions_in_a_turn_does_not_change_their_credit():
    """Otherwise whatever does most at once looks best to do first."""
    small_first, _ = rises([0.5, 0.52, 0.6], [3, 3, 4], 1.0)[:2]
    big_first, _ = rises([0.5, 0.58, 0.6], [3, 3, 4], 1.0)[:2]
    assert small_first == pytest.approx(big_first)


def test_both_players_see_the_same_game():
    board = [creature(2, 2, "Flying", id=1), land(), {"id": 2, "keywords": [], "name": "Relic"}]
    for turn, me_first in ((5, True), (0, False)):
        mine = state(my_board=board, my_life=12, their_life=7, hand=[land()], turn=turn, my_turn=me_first)
        theirs = state(
            their_board=board, their_life=12, my_life=7, their_hand_size=1, turn=turn, my_turn=False
        )
        assert facts(mine) == pytest.approx([-x for x in facts(theirs)])
        assert len(facts(mine)) == len(FACTS)


def test_playing_a_card_does_not_look_like_losing_it():
    spell = creature(2, 2, id=7)
    in_hand = facts(state(hand=[spell]))
    on_the_stack = facts(state(stack=[{"mine": True, "card": spell}]))
    assert in_hand == on_the_stack
    for permanent in (spell, {"id": 8, "keywords": [], "name": "Relic"}):
        assert facts(state(my_board=[permanent])) != facts(state())


def test_a_creature_held_back_by_an_aura_is_worth_less():
    bear, aura = creature(2, 2, id=1), {"id": 2, "keywords": [], "name": "Aura", "attached_to": 1}
    held = dict(zip(FACTS, facts(state(my_board=[bear], their_board=[aura])), strict=True))
    helped = dict(zip(FACTS, facts(state(my_board=[bear, aura])), strict=True))
    assert held["power"] == 0 < helped["power"]


def test_learns_who_is_winning_from_how_games_ended():
    chance = random.Random(1)
    rows = []
    for _ in range(500):
        mine, theirs = chance.randint(1, 20), chance.randint(1, 20)
        rows.append((facts(state(my_life=mine, their_life=theirs)), float(mine > theirs), 1.0))
    estimate = WinChance()
    even = facts(state())
    assert estimate(even) == 0.5
    estimate.fit(rows)
    assert estimate(facts(state(my_life=18, their_life=3))) > 0.9
    assert estimate(facts(state(my_life=3, their_life=18))) < 0.1


def test_learns_to_play_what_wins():
    """A pretend game of ten decisions, each of which moves the life totals towards winning or losing."""
    bot = policy({"good": 0.0, "bad": 0.0, "known": 1.0})
    trainer = PlayTrainer(bot.weights, learn_general=True)
    chance = random.Random(3)
    games = []
    for number in range(300):
        episode, life = Episode(bot), 10
        for turn in range(1, 11):
            options = [Option(0, "x", "one", data={"good": 1.0}), Option(1, "x", "two", data={"bad": 1.0})]
            question = decision("x", options, state(my_life=life, their_life=10, turn=turn))
            choice = bot.choose(question)
            episode.watch(bot, question, choice)
            life += (1 if choice.picks == (0,) else -1) + chance.choice([-1, 0, 1])
        games.append(PlayedGame("AAA", [(episode, float(life > 10))], half=number))
    finding = trainer.learn(games)
    assert finding.explained > 0
    assert bot.weights.general["good"] > bot.weights.general["bad"] + 1


CARDS = {"Strong": 40.0, "Weak": 60.0, "Plain": 50.0, "Odd": None}


def pool():
    return [{"name": name, "rating": rating} for name, rating in CARDS.items()] + [
        {"name": "Forest", "rating": None, "is_basic": True, "is_land": True},
        {"name": "Wood", "rating": None, "is_land": True},
    ]


def test_cards_are_added_up_without_basic_lands_and_strangers():
    assert sum_of_cards({"Strong": 2, "Odd": 1, "Forest": 17, "Wood": 1, "Unknown": 1}, pool()) == {
        CARD + "Strong": 2.0,
        CARD + "Odd": 1.0,
        CARD + "Wood": 1.0,
        "rating": 8.0,
        "unrated": 2.0,
        SPELLS: 3.0,
    }


def test_learns_which_cards_win_whatever_their_rating_says():
    """The players see few cards here, and seeing more spells helps, which says nothing about single ones."""
    weights = Weights({"rating": 0.6, "unrated": -1.0})
    trainer = DraftTrainer(weights, learn_general=False)
    chance = random.Random(2)
    effects = {"Strong": 0.1, "Weak": 0.0, "Plain": 0.05, "Odd": 0.05}

    def seen():
        return sum_of_cards({name: chance.randint(0, 2) for name in CARDS}, pool())

    matches = []
    for number in range(4000):
        one, other = seen(), seen()
        edge = sum(e * (one.get(CARD + n, 0.0) - other.get(CARD + n, 0.0)) for n, e in effects.items())
        matches.append(DeckMatch("AAA", one, other, float(chance.random() < 0.5 + edge), half=number // 28))
    trainer.learn(matches)
    assert weights.general == {"rating": 0.6, "unrated": -1.0}
    assert set(weights.by_set["AAA"]) <= {CARD + name for name in CARDS} | {"rating", "unrated"}

    def value(card):
        facts = sum_of_cards({card: 1}, pool())
        del facts[SPELLS]
        return weights.score(facts, "AAA")

    assert value("Strong") > value("Plain") > value("Weak")
