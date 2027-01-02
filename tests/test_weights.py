# SPDX-License-Identifier: GPL-3.0-or-later
"""General Magic knowledge against knowledge of one set."""

import random
from dataclasses import replace

import pytest
from helpers import decision

from mtg_learning import cli
from mtg_learning.contract import Option
from mtg_learning.draft_bot import draft_bot
from mtg_learning.policy import LinearPolicy
from mtg_learning.training import Episode, Reinforce
from mtg_learning.transcript import particular
from mtg_learning.weights import CARD, Weights, WeightsError


def test_a_set_adds_to_general_knowledge_and_other_sets_do_not_see_it():
    weights = Weights({"removal": 2.0})
    weights.by_set["AAA"] = {"removal": -0.5, CARD + "Bolt": 1.0}
    facts = {"removal": 1.0, CARD + "Bolt": 1.0}
    assert weights.score(facts, "AAA") == 2.5
    assert weights.score(facts, "BBB") == 2.0
    assert weights.parts("removal", "AAA") == (2.0, -0.5)


def test_a_misspelled_fact_is_an_error_and_not_a_silent_zero():
    with pytest.raises(KeyError, match="remval"):
        Weights({"removal": 2.0}).score({"remval": 1.0}, "AAA")


def test_both_parts_survive_saving_and_loading(tmp_path):
    weights = Weights({"removal": 2.0, "curve": 1.0})
    weights.by_set["AAA"] = {CARD + "Lim-Dûl": 0.25}
    weights.save(tmp_path / "deep" / "weights.json")
    other = Weights({"removal": 9.0, "new fact": 3.0})
    other.load(tmp_path / "deep" / "weights.json")
    assert other.general == {"removal": 2.0, "curve": 1.0, "new fact": 3.0}
    assert other.by_set == weights.by_set


def test_a_file_with_something_else_in_it_is_refused(tmp_path):
    for number, text in enumerate(["not json", "[1, 2]", "{}"]):
        file = tmp_path / f"{number}.json"
        file.write_text(text, encoding="utf-8")
        with pytest.raises(WeightsError):
            Weights({}).load(file)


def test_weights_of_the_other_bot_are_refused(tmp_path, capsys):
    file = tmp_path / "draft.json"
    draft_bot().weights.save(file)
    assert cli.main(["run", "--play-weights", str(file)]) == 1
    assert "not for this bot" in capsys.readouterr().err
    assert cli.main(["weights", str(file)]) == 0


def test_reasons_say_which_part_is_particular_to_the_set():
    bot = LinearPolicy(
        "test", lambda d, o, p: dict(o.data), Weights({"removal": 2.0}), {"removal": "it is removal"}
    )
    bot.weights.by_set["AAA"] = {"removal": -0.5, CARD + "Bolt": 0.7}
    question = decision("x", [Option(0, "card", "Bolt", data={"removal": 1.0, CARD + "Bolt": 1.0})])
    reasons = bot.choose(replace(question, set_code="AAA")).explanation.reasons
    assert [(r.text, r.weight, r.from_set) for r in reasons] == [
        ("it is removal", 1.5, -0.5),
        ("what I have learned about Bolt in AAA", 0.7, 0.7),
    ]
    assert particular({"weight": 1.5, "from_set": -0.5}, "AAA") == " (-0.5 of it is particular to AAA)"
    assert particular({"weight": 0.7, "from_set": 0.7}, "AAA") == ""
    assert [r.from_set for r in bot.choose(question).explanation.reasons] == [0.0]


def test_training_on_two_sets_sorts_what_is_general_from_what_is_not():
    """`strong` wins in both sets. `quirk` wins in AAA and loses in BBB."""
    bot = LinearPolicy(
        "test",
        lambda d, o, p: dict(o.data),
        Weights({"strong": 0.0, "quirk": 0.0}),
        {},
        temperature=1.0,
        seed=5,
    )
    bot.phrases = {"strong": "", "quirk": ""}
    trainer = Reinforce(bot.weights, learning_rate=0.3)
    chance = random.Random(5)
    for episode in range(3000):
        set_code = "AAA" if episode % 2 else "BBB"
        name = chance.choice(["strong", "quirk"])
        question = replace(
            decision("x", [Option(0, "x", "with", data={name: 1.0}), Option(1, "x", "without")]),
            set_code=set_code,
        )
        lesson = Episode(bot, set_code)
        choice = bot.choose(question)
        lesson.watch(bot, question, choice)
        good = name == "strong" or set_code == "AAA"
        trainer.learn(lesson, 1.0 if (choice.picks == (0,)) == good else -1.0)
    general, own = bot.weights.general, bot.weights.by_set
    assert general["strong"] > 1
    assert abs(general["quirk"]) < general["strong"] / 3
    assert own["AAA"]["quirk"] > 0.3 > -0.3 > own["BBB"]["quirk"]
    # The set parts of shared knowledge are differences, so across the sets they cancel out.
    assert abs(own["AAA"]["strong"] + own["BBB"]["strong"]) < general["strong"]


def test_training_on_one_set_leaves_general_knowledge_alone():
    bot = LinearPolicy(
        "test", lambda d, o, p: dict(o.data), Weights({"strong": 0.5}), {}, temperature=1.0, seed=1
    )
    trainer = Reinforce(bot.weights, learn_general=False, average_reward={"AAA": 0.0})
    question = replace(
        decision("x", [Option(0, "x", "with", data={"strong": 1.0}), Option(1, "x", "without")]),
        set_code="AAA",
    )
    episode = Episode(bot, "AAA")
    bot.phrases = {"strong": ""}
    episode.watch(bot, question, bot.choose(question))
    trainer.learn(episode, 1.0)
    assert bot.weights.general == {"strong": 0.5}
    assert bot.weights.by_set["AAA"]["strong"] != 0


def test_card_knowledge_never_reaches_the_general_part():
    bot = LinearPolicy(
        "test", lambda d, o, p: dict(o.data), Weights({"strong": 0.0}), {}, temperature=1.0, seed=1
    )
    trainer = Reinforce(bot.weights, average_reward={"AAA": 0.0})
    cards = [Option(i, "card", name, data={CARD + name: 1.0}) for i, name in enumerate(["Bolt", "Bear"])]
    question = replace(decision("x", cards), set_code="AAA")
    episode = Episode(bot, "AAA")
    episode.watch(bot, question, bot.choose(question))
    trainer.learn(episode, 1.0)
    assert bot.weights.general == {"strong": 0.0}
    assert set(bot.weights.by_set["AAA"]) == {CARD + "Bolt", CARD + "Bear"}
