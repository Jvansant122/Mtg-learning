# SPDX-License-Identifier: GPL-3.0-or-later
from helpers import decision, texts

from mtg_learning.contract import Option
from mtg_learning.policy import LinearPolicy
from mtg_learning.weights import Weights


def options(**values):
    return [Option(i, "x", text, data=data) for i, (text, data) in enumerate(values.items())]


def policy(weights=None, **more):
    return LinearPolicy(
        "test",
        lambda decision, option, picked: dict(option.data),
        Weights(weights or {"good": 2.0, "bad": -1.0}),
        {"good": "it is good", "bad": "it is {value:g} bad"},
        **more,
    )


def test_takes_the_best_option_and_gives_the_numbers_that_decided():
    question = decision(
        "x", options(plain={"good": 1.0}, mixed={"good": 2.0, "bad": 1.0}, awful={"bad": 5.0})
    )
    bot = policy()
    choice = bot.choose(question)
    assert texts(question, choice.picks) == ["mixed"]
    why = choice.explanation
    assert why.summary == "mixed, over plain."
    assert [(r.about, r.text, r.weight) for r in why.reasons] == [
        ("mixed", "it is good", 4.0),
        ("mixed", "it is 1 bad", -1.0),
    ]
    assert sum(r.weight for r in why.reasons) == bot.weights.score({"good": 2.0, "bad": 1.0}, "")
    assert [a.text for a in why.alternatives] == ["plain", "awful"]


def test_stops_picking_when_nothing_left_is_worth_it():
    question = decision(
        "x", options(one={"good": 1.0}, two={"bad": 1.0}, three={"good": 0.5}), minimum=0, maximum=3
    )
    choice = policy().choose(question)
    assert texts(question, choice.picks) == ["one", "three"]
    assert {r.about for r in choice.explanation.reasons} == {"one", "three"}


def test_choosing_nothing_is_explained_by_what_was_turned_down():
    question = decision("x", options(one={"bad": 1.0}), minimum=0)
    choice = policy().choose(question)
    assert choice.picks == ()
    assert choice.explanation.summary == "None of these, over one."
    assert [(r.about, r.weight) for r in choice.explanation.reasons] == [("one", -1.0)]


def test_says_so_when_no_rule_applies():
    choice = policy().choose(decision("x", options(one={}, two={})))
    assert "None of my rules" in choice.explanation.summary
    assert choice.explanation.reasons == ()


def test_reasons_use_the_features_from_the_moment_of_the_pick():
    def features(decision, option, picked):
        return {"good": 1.0} if option.text == "first" or picked else {"bad": 1.0}

    bot = LinearPolicy("test", features, Weights({"good": 2.0, "bad": -1.0}), {"good": "good", "bad": "bad"})
    choice = bot.choose(decision("x", options(first={}, second={}), minimum=0, maximum=2))
    assert [(r.about, r.text) for r in choice.explanation.reasons] == [("first", "good"), ("second", "good")]
