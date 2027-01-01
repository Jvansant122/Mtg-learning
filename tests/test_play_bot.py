# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from helpers import creature, decision, land, state, texts

from mtg_learning import play_bot as module
from mtg_learning.contract import Option
from mtg_learning.play_bot import fight, play_bot


def choose(question):
    choice = play_bot().choose(question)
    question.check(choice.picks)
    return texts(question, choice.picks)


def test_every_weight_can_be_put_into_words():
    assert module.WEIGHTS.keys() == module.PHRASES.keys()


@pytest.mark.parametrize(
    ("one", "other", "outcome"),
    [
        (creature(2, 2), creature(2, 2), (True, True)),
        (creature(3, 3), creature(2, 2), (False, True)),
        (creature(0, 4), creature(2, 2), (False, False)),
        (creature(2, 2, "First Strike"), creature(2, 2), (False, True)),
        (creature(2, 2, "First Strike"), creature(2, 3), (True, False)),
        (creature(1, 1, "Deathtouch"), creature(6, 6), (True, True)),
        (creature(6, 6), creature(1, 1, "Indestructible"), (False, False)),
        (creature(3, 3, damage=1), creature(2, 2), (True, True)),
    ],
)
def test_who_dies_in_a_fight(one, other, outcome):
    assert fight(one, other) == outcome


# ---- Opening hands ----


def opening_hand(lands, spells):
    hand = [land()] * lands + [creature(2, 2)] * spells
    options = [
        Option(0, "keep", "keep", data={"lands": lands, "cards": len(hand)}),
        Option(1, "mulligan", "mulligan", data={"cards": len(hand) - 1}),
    ]
    return decision("mulligan", options, state(hand=hand))


@pytest.mark.parametrize("lands", [2, 3, 4, 5])
def test_keeps_a_workable_hand(lands):
    assert choose(opening_hand(lands, 7 - lands)) == ["keep"]


@pytest.mark.parametrize("lands", [0, 1, 6, 7])
def test_mulligans_a_hand_it_cannot_play(lands):
    assert choose(opening_hand(lands, 7 - lands)) == ["mulligan"]


def test_bottoms_a_spell_when_short_on_lands_and_a_land_when_flooded():
    def bottom(lands):
        hand = [land()] * lands + [creature(2, 2, name="bear")] * (7 - lands)
        options = [Option(i, "card", c["name"], data={"card": c, "mine": True}) for i, c in enumerate(hand)]
        return choose(decision("bottom", options, state(hand=hand)))

    assert bottom(2) == ["bear"]
    assert bottom(7) == ["Forest"]


# ---- Priority ----


def play(text, kind="cast", card=None, **data):
    return (text, kind, {"card": card or {"mana_value": 2, "type_line": "Instant"}, "cost": "", **data})


def turn(*plays, **more):
    options = [Option(0, "pass", "pass")]
    options += [Option(i, kind, text, data=data) for i, (text, kind, data) in enumerate(plays, start=1)]
    return choose(decision("priority", options, state(**more)))[0]


def test_plays_a_land_before_anything_else():
    assert turn(play("bear", card=creature(2, 2)), play("land", "land", land())) == "land"


def test_does_not_aim_removal_at_its_own_side():
    bolt = play("bolt", effect="DealDamage", harmful=True, targets_mine=1, targets_theirs=0)
    assert turn(bolt) == "pass"
    bolt = play("bolt", effect="DealDamage", harmful=True, targets_mine=1, targets_theirs=1)
    assert turn(bolt) == "bolt"


def test_keeps_combat_tricks_for_combat():
    trick = play("growth", effect="Pump", harmful=False, targets_mine=1, targets_theirs=0)
    assert turn(trick) == "pass"
    assert turn(trick, phase="COMBAT_DECLARE_BLOCKERS", combat=[{"id": 1}]) == "growth"


def test_saves_its_mana_for_the_main_phase():
    assert turn(play("draw", effect="Draw"), phase="UPKEEP") == "pass"
    assert turn(play("draw", effect="Draw")) == "draw"


def targets(harmful, *cards, **data):
    options = [
        Option(i, "card", c["name"], data={"card": c, "mine": mine, "harmful": harmful, **data})
        for i, (c, mine) in enumerate(cards)
    ]
    return choose(decision("target", options, state()))


def test_aims_harm_at_the_opponent_and_help_at_itself():
    mine, theirs = creature(5, 5, name="mine"), creature(2, 2, name="theirs")
    assert targets(True, (mine, True), (theirs, False)) == ["theirs"]
    assert targets(False, (mine, True), (theirs, False)) == ["mine"]


def test_prefers_a_target_that_the_damage_kills():
    big, small = creature(4, 5, name="big"), creature(3, 3, name="small")
    assert targets(True, (big, False), (small, False), damage=3) == ["small"]


# ---- Combat ----


def attacks(mine, theirs, **more):
    able = [c["id"] for c in theirs if not c.get("tapped")]
    options = [
        Option(
            i,
            "attack",
            c["name"],
            f"attacker-{c['id']}",
            {"card": c, "at_player": True, "can_be_blocked_by": [] if "Flying" in c["keywords"] else able},
        )
        for i, c in enumerate(mine)
    ]
    board = state(my_board=mine, their_board=theirs, **more)
    return choose(decision("attack", options, board, minimum=0, maximum=len(options)))


def test_attacks_past_an_empty_board_and_stays_home_from_a_bad_fight():
    bear = creature(2, 2, id=1, name="bear")
    assert attacks([bear], []) == ["bear"]
    assert attacks([bear], [creature(4, 4, id=9)]) == []


def test_attacks_with_everything_when_that_wins():
    bears = [creature(2, 2, id=i, name=f"bear {i}") for i in range(1, 4)]
    wall = [creature(4, 4, id=9)]
    assert attacks(bears, wall, their_life=20) == []
    assert sorted(attacks(bears, wall, their_life=4)) == ["bear 1", "bear 2", "bear 3"]


def test_keeps_a_blocker_home_when_the_attack_back_would_kill():
    bear = creature(2, 2, "Flying", id=1, name="bear")
    danger = [creature(5, 5, id=9, tapped=True)]
    assert attacks([bear], danger, my_life=20) == ["bear"]
    assert attacks([bear], danger, my_life=4) == []


def blocks(mine, theirs, needed=1, **more):
    options = [
        Option(
            len(theirs) * i + j,
            "block",
            f"{b['name']} x {a['name']}",
            f"blocker-{b['id']}",
            {"card": b, "attacker": a, "blockers_needed": needed},
        )
        for i, b in enumerate(mine)
        for j, a in enumerate(theirs)
    ]
    combat = [{"id": a["id"], "mine": False} for a in theirs]
    board = state(my_board=mine, their_board=theirs, combat=combat, **more)
    return choose(decision("block", options, board, minimum=0, maximum=len(mine)))


def test_blocks_when_that_wins_the_fight_and_not_when_it_loses():
    attacker = creature(3, 3, id=9, name="ogre")
    assert blocks([creature(4, 4, id=1, name="giant")], [attacker]) == ["giant x ogre"]
    assert blocks([creature(1, 1, id=1, name="elf")], [attacker]) == []


def test_throws_a_creature_in_the_way_rather_than_die():
    attacker = creature(3, 3, id=9, name="ogre")
    assert blocks([creature(1, 1, id=1, name="elf")], [attacker], my_life=3) == ["elf x ogre"]


def test_blocks_an_attacker_that_needs_two_blockers_with_two_or_not_at_all():
    giants = [creature(4, 4, id=i, name=f"giant {i}") for i in (1, 2)]
    attacker = creature(3, 3, "Menace", id=9, name="ogre")
    assert blocks(giants, [attacker], needed=2) == ["giant 1 x ogre", "giant 2 x ogre"]
    assert blocks(giants[:1], [attacker], needed=2) == []


def test_every_kind_of_decision_has_an_answer():
    for kind in [*module.FEATURES, "something new"]:
        options = [Option(0, "yes", "a", data={"value": 1, "card": creature(1, 1), "lands": 3})]
        if kind in {"attack", "block"}:
            continue
        options[0].data.update(mine=True, attacker=creature(1, 1), can_be_blocked_by=[])
        assert choose(decision(kind, options, state())) == ["a"]
