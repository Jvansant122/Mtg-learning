# SPDX-License-Identifier: GPL-3.0-or-later
"""Learning from results that were made up, so that the right answer is known."""

import random

import pytest

from mtg_learning.evidence import CONTROL, Evidence, Learner, explains, solve
from mtg_learning.weights import CARD, Weights


def results(learner, truth, rows=4000, noise=0.5, sets=("AAA",), seed=1):
    """Feeds the learner random facts, with results from the true win chance per fact plus luck."""
    chance = random.Random(seed)
    for number in range(rows):
        code = sets[number % len(sets)]
        names = sorted(truth[code])
        facts = {name: chance.choice([-1.0, 0.0, 1.0]) for name in names}
        result = sum(truth[code][name] * value for name, value in facts.items())
        learner.add(code, facts, result + chance.gauss(0, noise), half=number // len(sets))


def test_solves_a_system_of_equations():
    assert solve([[4.0], [2.0, 3.0]], [2.0, 5.0]) == pytest.approx([-0.5, 2.0])


def test_evidence_can_be_collected_in_parts():
    rows = [({"a": 1.0, "b": 2.0}, 0.5), ({"b": 1.0}, -1.0), ({"a": -1.0}, 0.25)]
    whole, one, two = Evidence(), Evidence(), Evidence()
    for number, row in enumerate(rows):
        whole.add(*row)
        (two if number else one).add(*row)
    assert one.merged(two) == whole


def test_corrects_a_wrong_belief_and_keeps_a_right_one():
    """A point of score is worth 5% here. `right` deserves its weight of 2, `wrong` deserves -1, not 1."""
    weights = Weights({"right": 2.0, "wrong": 1.0, "also right": -3.0})
    learner = Learner(weights, learn_general=True)
    results(learner, {"AAA": {"right": 0.1, "wrong": -0.05, "also right": -0.15}}, rows=20000)
    finding = learner.update()
    ratio = weights.score({"right": 1.0}, "AAA"), weights.score({"also right": 1.0}, "AAA")
    assert ratio[0] / ratio[1] == pytest.approx(-2 / 3, rel=0.15)
    assert weights.score({"wrong": 1.0}, "AAA") < -0.5
    assert 0 < finding.explained < 0.1
    assert finding.rows == 20000


def test_luck_alone_hardly_moves_anything():
    """Nothing matters here, and there are far more facts than such a small number of games can judge."""
    moved = []
    for seed in range(10):
        weights = Weights({f"fact {n}": 1.0 for n in range(40)})
        learner = Learner(weights, learn_general=True)
        truth = {"AAA": {name: 0.01 for name in weights.general}}
        results(learner, truth, rows=400, seed=seed)
        finding = learner.update()
        moved.append(max((abs(change) for change in finding.changes.values()), default=0.0))
    assert sorted(moved)[5] < 0.01


def test_learning_again_starts_from_the_same_beliefs_and_all_evidence():
    weights = Weights({"fact": 1.0})
    learner = Learner(weights, learn_general=True)
    results(learner, {"AAA": {"fact": 0.05}}, rows=1000)
    learner.update()
    once = dict(weights.general)
    learner.update()
    assert weights.general == once


def test_two_sets_sort_what_is_general_from_what_is_not():
    """`strong` is good in both sets. `quirk` is good in AAA and bad in BBB."""
    weights = Weights({"strong": 0.0, "quirk": 0.0, "known": 1.0})
    learner = Learner(weights, learn_general=True)
    truth = {
        "AAA": {"strong": 0.1, "quirk": 0.1, "known": 0.05},
        "BBB": {"strong": 0.1, "quirk": -0.1, "known": 0.05},
    }
    results(learner, truth, rows=10000, sets=("AAA", "BBB"))
    learner.update()
    general, own = weights.general, weights.by_set
    assert general["strong"] > 1
    assert abs(general["quirk"]) < general["strong"] / 4
    assert own["AAA"]["quirk"] > 1 > -1 > own["BBB"]["quirk"]
    assert max(abs(own["AAA"]["strong"]), abs(own["BBB"]["strong"])) < general["strong"] / 4


def test_one_set_leaves_general_knowledge_alone():
    weights = Weights({"strong": 0.5, "other": 1.0})
    weights.by_set["BBB"] = {"strong": 0.25}
    learner = Learner(weights, learn_general=False)
    results(learner, {"AAA": {"strong": 0.2, "other": 0.05}})
    learner.update()
    assert weights.general == {"strong": 0.5, "other": 1.0}
    assert weights.by_set["BBB"] == {"strong": 0.25}
    assert weights.by_set["AAA"]["strong"] > 0.5


def test_card_knowledge_never_reaches_the_general_part():
    weights = Weights({"strong": 1.0})
    learner = Learner(weights, learn_general=True)
    truth = {code: {"strong": 0.05, CARD + "Bolt": 0.2, CARD + "Bear": -0.1} for code in ("AAA", "BBB")}
    results(learner, truth, sets=("AAA", "BBB"))
    learner.update()
    assert set(weights.general) == {"strong"}
    for code in ("AAA", "BBB"):
        assert weights.by_set[code][CARD + "Bolt"] > 0 > weights.by_set[code][CARD + "Bear"]


def test_a_change_that_does_not_hold_up_explains_nothing():
    """A change is judged on other games than the ones it came from, so a wrong one counts against itself."""
    evidence = Evidence()
    for result in (0.1, 0.3, 0.2):
        evidence.add({"fact": 1.0}, result)
    assert explains({"AAA": evidence}, {("AAA", "fact"): 0.2}) > 0
    assert explains({"AAA": evidence}, {("AAA", "fact"): -0.2}) < 0


def test_what_a_point_is_worth_depends_on_the_kind_of_decision():
    """Both kinds follow the starting weights exactly, but four times as much hangs on one of them."""
    weights = Weights({"one": 1.0, "other": -2.0})
    learner = Learner(weights, learn_general=True)
    chance = random.Random(4)
    for number in range(20000):
        kind, worth = ("big", 0.04) if number % 2 else ("small", 0.01)
        facts = {name: chance.choice([-1.0, 0.0, 1.0]) for name in weights.general}
        result = worth * weights.score(facts, "AAA") + chance.gauss(0, 0.3)
        learner.add("AAA", facts, result, half=number // 2, kind=kind)
    finding = learner.update()
    assert finding.scales["big"].worth == pytest.approx(0.04, rel=0.2)
    assert finding.scales["small"].worth == pytest.approx(0.01, rel=0.35)
    assert weights.general == pytest.approx({"one": 1.0, "other": -2.0}, abs=0.3)


def test_starting_weights_that_say_nothing_do_not_make_changes_explode():
    """The worth of a point cannot be known here, and dividing by it would give huge weights."""
    weights = Weights({f"fact {n}": 1.0 for n in range(30)})
    learner = Learner(weights, learn_general=True)
    chance = random.Random(6)
    truth = {"AAA": {name: chance.choice([-0.03, 0.03]) for name in weights.general}}
    results(learner, truth, rows=1000)
    learner.update()
    assert max(abs(value) for value in weights.general.values()) < 6


def test_luck_that_can_be_measured_is_accounted_for_and_then_forgotten():
    """Every `fact` comes with a stroke of luck, which is what really brings the good results."""
    weights = Weights({"fact": 0.0, "known": 1.0})
    learner = Learner(weights, learn_general=True)
    chance = random.Random(7)
    for number in range(4000):
        fact, known = chance.choice([0.0, 1.0]), chance.choice([0.0, 1.0])
        luck = fact + chance.choice([0.0, 1.0])
        result = 0.1 * luck + 0.01 * known + chance.gauss(0, 0.3)
        learner.add("AAA", {"fact": fact, "known": known, CONTROL + "luck": luck}, result, half=number)
    finding = learner.update()
    assert set(weights.general) == {"fact", "known"}
    assert all("luck" not in name for _, name in finding.changes)
    assert abs(weights.general["fact"]) < 2


def test_without_evidence_nothing_changes():
    weights = Weights({"fact": 1.0})
    assert Learner(weights, learn_general=True).update().changes == {}
    assert weights.general == {"fact": 1.0}
