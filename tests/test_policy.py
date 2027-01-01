# SPDX-License-Identifier: GPL-3.0-or-later
import math

import pytest
from helpers import decision, texts

from mtg_learning.contract import Option
from mtg_learning.policy import LinearPolicy, Step, softmax
from mtg_learning.training import Reinforce, log_probability_gradient


def options(**values):
    return [Option(i, "x", text, data=data) for i, (text, data) in enumerate(values.items())]


def policy(weights=None, **more):
    return LinearPolicy(
        "test",
        lambda decision, option, picked: dict(option.data),
        weights or {"good": 2.0, "bad": -1.0},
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
    assert sum(r.weight for r in why.reasons) == bot.score({"good": 2.0, "bad": 1.0})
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

    bot = LinearPolicy("test", features, {"good": 2.0, "bad": -1.0}, {"good": "good", "bad": "bad"})
    choice = bot.choose(decision("x", options(first={}, second={}), minimum=0, maximum=2))
    assert [(r.about, r.text) for r in choice.explanation.reasons] == [("first", "good"), ("second", "good")]


def test_weights_survive_saving_and_loading(tmp_path):
    policy({"good": 9.0, "bad": -3.0}).save(tmp_path / "deep" / "weights.json")
    other = policy()
    other.load(tmp_path / "deep" / "weights.json")
    assert other.weights == {"good": 9.0, "bad": -3.0}


def test_the_training_gradient_matches_a_measured_one():
    bot = policy(temperature=0.7)
    step = Step(({"good": 1.0, "bad": 0.5}, {"bad": 2.0}), may_stop=True, taken=0)

    def log_probability():
        scores = [bot.score(f) / bot.temperature for f in (*step.offered, {})]
        return math.log(softmax(scores)[step.taken])

    gradient = log_probability_gradient(bot, step)
    for name in ("good", "bad"):
        before = bot.weights[name]
        bot.weights[name] = before + 1e-5
        up = log_probability()
        bot.weights[name] = before - 1e-5
        down = log_probability()
        bot.weights[name] = before
        assert gradient[name] == pytest.approx((up - down) / 2e-5, abs=1e-6)


def test_training_learns_to_take_what_is_rewarded():
    bot = policy({"good": 0.0, "bad": 0.0}, temperature=1.0, seed=3)
    trainer = Reinforce(bot, learning_rate=0.3)
    question = decision("x", options(one={"good": 1.0}, two={"bad": 1.0}))
    for _ in range(300):
        choice = bot.choose(question)
        trainer.watch(bot, question, choice)
        trainer.finish(1.0 if choice.picks == (1,) else -1.0)
    assert bot.weights["bad"] > bot.weights["good"] + 1


def test_one_odd_episode_cannot_move_the_weights_far():
    bot = policy(temperature=1.0, seed=1)
    trainer = Reinforce(bot, learning_rate=1000.0, largest_step=0.2, average_reward=0.0)
    before = dict(bot.weights)
    question = decision("x", options(one={"good": 1.0}, two={"bad": 1.0}))
    trainer.watch(bot, question, bot.choose(question))
    trainer.finish(1.0)
    moved = math.dist([before[k] for k in sorted(before)], [bot.weights[k] for k in sorted(before)])
    assert moved == pytest.approx(0.2)


def test_training_needs_a_bot_that_experiments():
    with pytest.raises(ValueError, match="temperature"):
        Reinforce(policy())
