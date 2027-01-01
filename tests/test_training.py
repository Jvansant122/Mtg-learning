# SPDX-License-Identifier: GPL-3.0-or-later
import random

import pytest
from helpers import creature, decision, land, state

from mtg_learning.contract import Option
from mtg_learning.policy import LinearPolicy, Step
from mtg_learning.training import (
    DeckMatch,
    DraftTrainer,
    Episode,
    PlayedGame,
    PlayTrainer,
    deck_facts,
    rises,
    set_apart,
)
from mtg_learning.weights import CARD, Weights
from mtg_learning.win_chance import WinChance, facts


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
    early, mistake, late = rises([0.5, 0.5, 0.2], 0.0)
    assert mistake < early < 0
    assert late == pytest.approx(-0.2)


def test_both_players_see_the_same_game():
    board = [creature(2, 2), land()]
    mine = facts(state(my_board=board, my_life=12, their_life=7, my_turn=True))
    theirs = facts(state(their_board=board, their_life=12, my_life=7, my_turn=False))
    assert mine == pytest.approx([-x for x in theirs])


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
        for _ in range(10):
            options = [Option(0, "x", "one", data={"good": 1.0}), Option(1, "x", "two", data={"bad": 1.0})]
            question = decision("x", options, state(my_life=life, their_life=10))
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
        {"name": "Forest", "rating": None, "is_basic": True}
    ]


def test_a_deck_is_the_sum_of_its_cards():
    deck = [
        {"name": "Strong", "count": 2},
        {"name": "Odd", "count": 1},
        {"name": "Forest", "count": 17},
        {"name": "Island", "count": 1},
    ]
    assert deck_facts(deck, pool()) == {
        CARD + "Strong": 2.0,
        "rating": 8.0,
        CARD + "Odd": 1.0,
        "unrated": 1.0,
    }


def test_learns_which_cards_win_whatever_their_rating_says():
    weights = Weights({"rating": 0.6, "unrated": -1.0})
    trainer = DraftTrainer(weights, learn_general=False)
    chance = random.Random(2)

    def deck():
        return deck_facts([{"name": name, "count": chance.randint(0, 3)} for name in CARDS], pool())

    matches = []
    for number in range(3000):
        one, other = deck(), deck()
        edge = sum(
            effect * (one.get(CARD + name, 0.0) - other.get(CARD + name, 0.0))
            for name, effect in {"Strong": 0.05, "Weak": -0.05}.items()
        )
        matches.append(DeckMatch("AAA", one, other, float(chance.random() < 0.5 + edge), half=number // 28))
    trainer.learn(matches)
    assert weights.general == {"rating": 0.6, "unrated": -1.0}

    def value(card):
        return weights.score(deck_facts([{"name": card, "count": 1}], pool()), "AAA")

    assert value("Strong") > value("Plain") > value("Weak")
