# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace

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
        (creature(3, 4), creature(2, 2, "Double Strike"), (True, True)),
        (creature(3, 4), creature(2, 4, "Double Strike"), (True, False)),
        (creature(2, 2, "First Strike"), creature(2, 2, "Double Strike"), (True, True)),
        (creature(1, 1, "Deathtouch", "First Strike"), creature(6, 6), (False, True)),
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


def test_prefers_to_go_first():
    options = [Option(0, "draw", "second"), Option(1, "play", "first")]
    assert choose(decision("play_or_draw", options)) == ["first"]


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


def why(*plays, **more):
    """The words for the strongest play on offer, whether it was made or not."""
    options = [Option(0, "pass", "pass")]
    options += [Option(i, kind, text, data=data) for i, (text, kind, data) in enumerate(plays, start=1)]
    reasons = play_bot().choose(decision("priority", options, state(**more))).explanation.reasons
    return [r.text for r in reasons]


def test_keeps_a_burn_spell_until_it_kills_something():
    def burn(their_board, their_life=20):
        data = {"effect": "DealDamage", "harmful": True, "damage": 2, "targets_mine": 1, "targets_theirs": 2}
        options = [
            Option(0, "pass", "pass"),
            Option(
                1, "cast", "burn", data=data | {"mana": 1, "card": {"name": "Burn", "type_line": "Instant"}}
            ),
        ]
        return choose(decision("priority", options, state(their_board=their_board, their_life=their_life)))

    assert burn([creature(3, 3)]) == ["pass"]
    assert burn([creature(3, 3), creature(2, 2)]) == ["burn"]
    assert burn([creature(3, 3, damage=1)]) == ["burn"]
    assert burn([], their_life=2) == ["burn"]


def test_equips_a_creature_once():
    def equip(**more):
        card = {"name": "Sword", "type_line": "Artifact"} | more
        data = {"effect": "Attach", "harmful": False, "targets_mine": 1, "targets_theirs": 0, "card": card}
        options = [Option(0, "pass", "pass"), Option(1, "activate", "equip", data=data)]
        return choose(decision("priority", options, state(my_board=[creature(2, 2)])))

    assert equip() == ["equip"]
    assert equip(attached_to=4) == ["pass"]


def test_uses_up_a_thing_for_a_land_but_not_a_creature():
    def search(name, cost):
        board = [creature(1, 1, name="Elf"), {"name": "Map", "type_line": "Artifact", "keywords": []}]
        data = {"effect": "ChangeZone", "finds_land": True, "cost": cost, "hits_mine": 1, "hits_theirs": 0}
        options = [
            Option(0, "pass", "pass"),
            Option(1, "activate", "search", data=data | {"card": {"name": name}}),
        ]
        return choose(decision("priority", options, state(my_board=board)))

    assert search("Map", "{T}, Sacrifice CARDNAME") == ["search"]
    assert search("Elf", "{T}, Sacrifice a Map") == ["search"]
    assert search("Elf", "{T}, Sacrifice CARDNAME") == ["pass"]
    assert search("Map", "Sacrifice a creature") == ["pass"]


def test_sweeps_the_board_only_when_that_hurts_the_opponent_more():
    def sweep(mine, theirs):
        return play("wrath", effect="DestroyAll", harmful=True, hits_mine=mine, hits_theirs=theirs)

    assert turn(sweep(1, 3)) == "wrath"
    assert turn(sweep(1, 1)) == "pass"
    assert "it could only hurt my own side right now" not in why(sweep(1, 1))
    assert "it could only hurt my own side right now" in why(sweep(1, 0))
    assert "there is nothing for it to hit right now" in why(sweep(0, 0))


def test_does_not_mistake_a_drawback_for_removal():
    mill = play("mill", effect="Mill", harmful=True, hits_mine=1, hits_theirs=0)
    edict = play("edict", effect="Sacrifice", harmful=True, hits_mine=0, hits_theirs=1)
    removal = "it can hit something on my opponent's side"
    assert removal not in why(mill)
    assert removal in why(edict)


def test_counts_the_mana_that_is_really_paid():
    flashback = play("again", effect="Draw", mana=4, card={"mana_value": 1, "type_line": "Sorcery"})
    assert "it uses 100% of my available mana" in why(flashback, mana=4)
    x_spell = play("x", card={"mana_value": 1, "mana_cost": "{X}{R}", "type_line": "Sorcery"}, mana=1)
    assert not any("available mana" in reason for reason in why(x_spell, mana=5))


def test_keeps_combat_tricks_for_combat():
    trick = play("growth", effect="Pump", harmful=False, targets_mine=1, targets_theirs=0)
    fight = {"combat": [{"id": 1}]}
    assert turn(trick) == "pass"
    assert turn(trick, phase="COMBAT_DECLARE_ATTACKERS", **fight) == "pass"
    assert not any("none right now" in r for r in why(trick, phase="COMBAT_DECLARE_ATTACKERS", **fight))
    assert turn(trick, phase="COMBAT_DECLARE_BLOCKERS", **fight) == "growth"


def test_casts_a_slow_trick_before_attacking():
    rally = play("rally", effect="PumpAll", card={"mana_value": 2, "type_line": "Sorcery"})
    assert turn(rally, my_board=[creature(2, 2)]) == "rally"
    assert turn(rally, my_board=[creature(2, 2, tapped=True)]) == "pass"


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


def test_damage_does_not_kill_what_is_indestructible():
    bear, golem = creature(2, 2, name="bear"), creature(2, 2, "Indestructible", name="golem", mana_value=6)
    assert targets(True, (golem, False), (bear, False), damage=2) == ["bear"]


def shares(left, harmful=True, **target):
    options = [
        Option(
            i,
            "share",
            str(i + 1),
            data={"value": i + 1, "left": left, "harmful": harmful, "damage": (i + 1) * harmful} | target,
        )
        for i in range(left)
    ]
    return choose(decision("share", options, state(their_life=3)))


def test_gives_each_target_what_is_enough_and_keeps_the_rest():
    assert shares(5, card=creature(2, 2)) == ["2"]
    assert shares(5) == ["3"]
    assert shares(2, card=creature(4, 4)) == ["2"]
    assert shares(3, harmful=False, card=creature(1, 1)) == ["3"]


def test_only_pays_an_extra_cost_that_takes_no_card():
    def extra(cost):
        question = decision("optional_cost", [Option(0, "optional_cost", "x", data={"cost": cost})], state())
        return choose(replace(question, minimum=0))

    assert extra("{4}") == ["x"]
    assert extra("Sacrifice an artifact, enchantment or token") == []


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


def test_blocks_the_attacker_that_would_kill():
    bear = creature(2, 2, id=1, name="bear")
    big, small = creature(4, 4, id=8, name="big"), creature(1, 1, id=9, name="small")
    assert blocks([bear], [small, big], my_life=4) == ["bear x big"]
    assert blocks([bear], [small, big], my_life=20) == ["bear x small"]


def test_blocks_twice_when_one_block_is_not_enough_and_not_at_all_when_nothing_helps():
    elves = [creature(1, 1, id=i, name=f"elf {i}") for i in (1, 2)]
    ogres = [creature(3, 3, id=i, name=f"ogre {i}") for i in (7, 8, 9)]
    assert len(blocks(elves, ogres, my_life=4)) == 2
    assert blocks(elves, ogres, my_life=3) == []


def test_knows_that_trample_gets_past_a_small_blocker():
    attacker = creature(5, 5, "Trample", id=9, name="beast")
    assert blocks([creature(1, 1, id=1, name="elf")], [attacker], my_life=4) == []
    assert blocks([creature(0, 2, id=1, name="wall")], [attacker], my_life=4) == ["wall x beast"]


def test_two_blockers_are_not_three():
    ogre = creature(3, 3, id=1, name="ogre")

    def gang(count, *keywords):
        elves = [creature(1, 1, id=10 + i) for i in range(count)]
        options = [
            Option(0, "attack", "ogre", data={"card": ogre, "can_be_blocked_by": [e["id"] for e in elves]})
        ]
        question = decision("attack", options, state(my_board=[ogre], their_board=elves), minimum=0)
        return "attack_gang_block" in module.features(question, options[0], ())

    assert not gang(3)
    ogre["damage"] = 1
    assert gang(2)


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
        options[0].data.update(mine=True, left=1)
        assert choose(decision(kind, options, state())) == ["a"]
