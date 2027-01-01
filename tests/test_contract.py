# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest
from helpers import decision

from mtg_learning.contract import Decision, IllegalChoice, Option

BLOCKS = decision(
    "block",
    [
        Option(0, "block", "A blocks X", "A"),
        Option(1, "block", "A blocks Y", "A"),
        Option(2, "block", "B blocks X", "B"),
    ],
    minimum=0,
    maximum=2,
)


def test_a_group_closes_once_one_of_its_options_is_picked():
    assert [o.id for o in BLOCKS.open_options(())] == [0, 1, 2]
    assert [o.id for o in BLOCKS.open_options((0,))] == [2]
    assert BLOCKS.open_options((0, 2)) == []


@pytest.mark.parametrize("picks", [(), (0,), (1, 2)])
def test_legal_choices_pass(picks):
    BLOCKS.check(picks)


@pytest.mark.parametrize("picks", [(0, 0), (0, 1), (7,)])
def test_illegal_choices_are_refused(picks):
    with pytest.raises(IllegalChoice):
        BLOCKS.check(picks)


def test_a_choice_has_to_respect_minimum_and_maximum():
    one = decision("target", [Option(0, "card", "X"), Option(1, "card", "Y")])
    for picks in [(), (0, 1)]:
        with pytest.raises(IllegalChoice):
            one.check(picks)


def test_a_decision_survives_the_trip_through_json():
    raw = json.loads(json.dumps(BLOCKS.to_json()))
    assert Decision.from_json(raw) == BLOCKS
