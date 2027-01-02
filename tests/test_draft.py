# SPDX-License-Identifier: GPL-3.0-or-later
from helpers import creature, decision, land

from mtg_learning import draft_bot as module
from mtg_learning.baselines import RandomBot, RatingDrafter
from mtg_learning.draft import run_draft
from mtg_learning.draft_bot import draft_bot, main_colors


def card(name, rating, colors="G", **more):
    cost = "".join(f"{{{color}}}" for color in colors)
    return creature(2, 2, name=name, rating=rating, colors=list(colors), mana_cost=cost) | more


class FakeForge:
    """Opens packs of numbered cards, so that a test can follow where each card went."""

    def open_packs(self, set_code, count, seed):
        return [[card(f"{pack}-{i}", 50 - i) for i in range(3)] for pack in range(count)]


def test_packs_go_round_left_then_right_then_left():
    seats = run_draft(FakeForge(), [RatingDrafter() for _ in range(4)], "TST", 1)
    first = [c["name"] for c in seats[0].pool]
    assert first[:3] == ["0-0", "3-1", "2-2"]
    assert first[3:6] == ["4-0", "5-1", "6-2"]
    assert first[6:] == ["8-0", "11-1", "10-2"]


def test_every_card_is_drafted_exactly_once():
    seats = run_draft(FakeForge(), [RandomBot(seed=i) for i in range(8)], "TST", 1)
    names = [c["name"] for seat in seats for c in seat.pool]
    assert len(names) == len(set(names)) == 8 * 3 * 3


def pick(pack, pool):
    from mtg_learning.draft import pick_decision

    question = pick_decision(0, "TST", 1, len(pool) + 1, pack, pool)
    choice = draft_bot().choose(question)
    return pack[choice.picks[0]]["name"], choice.explanation


def test_an_early_pick_goes_by_rating():
    assert pick([card("weak", 40), card("strong", 90)], [])[0] == "strong"


def test_a_late_pick_stays_in_color_and_says_so():
    pool = [card(f"g{i}", 70) for i in range(12)] + [card(f"u{i}", 70, "U") for i in range(8)]
    name, why = pick([card("red", 75, "R"), card("green", 55, "G")], pool)
    assert name == "green"
    assert "it fits the colors I already have" in [r.text for r in why.reasons]


def test_basic_lands_go_last():
    basic = land() | {"is_basic": True, "rating": 99}
    assert pick([basic, card("bad", 1, "R")], [card(f"g{i}", 70) for i in range(20)])[0] == "bad"


def test_main_colors_do_not_depend_on_the_order_of_the_pool():
    pool = [card("a", 60, "W"), card("b", 60, "U"), card("c", 60, "B")]
    assert main_colors(pool) == main_colors(pool[::-1])


def test_without_ratings_the_number_of_cards_decides_the_main_colors():
    pool = [card(f"w{i}", None, "W") for i in range(9)] + [card(f"r{i}", None, "R") for i in range(5)]
    assert main_colors([card("b", None, "B"), card("g", None, "G"), *pool]) == {"W", "R"}


def facts(pack_card, pool):
    from mtg_learning.draft import pick_decision

    question = pick_decision(0, "TST", 1, len(pool) + 1, [pack_card], pool)
    return module.features(module.HAND_SET, question, question.options[0], ()).keys()


def test_one_color_is_not_two_main_colors_yet():
    assert "off_colors" not in facts(card("u", 50, "U"), [card("g", 50)])
    assert "fits_colors" in facts(card("g", 50), [card("g", 50)])
    assert "off_colors" in facts(card("r", 50, "R"), [card("g", 50), card("u", 50, "U")])


def test_a_hybrid_card_needs_only_one_of_its_colors():
    pool = [card("r", 50, "R"), card("g", 50)]
    hybrid = card("hybrid", 50, "RW", mana_cost="{1}{R/W}")
    gold = card("gold", 50, "RW", mana_cost="{R}{W}")
    assert "fits_colors" in facts(hybrid, pool) and "multicolor" not in facts(hybrid, pool)
    assert "off_colors" in facts(gold, pool) and "multicolor" in facts(gold, pool)


def test_every_weight_can_be_put_into_words():
    assert module.WEIGHTS.keys() == module.PHRASES.keys()


def test_the_random_bot_always_answers_legally():
    from mtg_learning.contract import Option

    options = [Option(i, "block", "?", f"blocker-{i // 2}") for i in range(6)]
    question = decision("block", options, minimum=0, maximum=3)
    bot = RandomBot(seed=0)
    for _ in range(200):
        question.check(bot.choose(question).picks)
