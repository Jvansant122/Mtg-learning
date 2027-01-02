# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from helpers import OneEngine, creature, land, state

from mtg_learning.arena import (
    CardsSeen,
    Matchup,
    Score,
    Table,
    matchups,
    tables,
    train_draft,
    train_play,
    win_rate_interval,
)
from mtg_learning.contract import Decision, Option
from mtg_learning.draft_bot import draft_bot
from mtg_learning.forge import GameResult
from mtg_learning.play_bot import WEIGHTS
from mtg_learning.training import DraftTrainer, PlayTrainer
from mtg_learning.weights import CARD, Weights


class FakeForge:
    def __init__(self):
        self.drafts = []

    def open_packs(self, set_code, count, seed):
        self.drafts.append(seed)
        return [[{"name": "card", "colors": ["G"], "mana_value": 1, "rating": 50.0}] for _ in range(count)]

    def build_deck(self, pool, colors, set_code, seed):
        self.built = getattr(self, "built", 0) + 1
        return [{"name": f"deck {self.built}", "set": "TST", "count": 40}]


def test_each_pair_of_decks_is_played_both_ways_round():
    games = matchups(FakeForge(), Table("TST", 10, 4))
    assert [(g.bot_deck[0]["name"], g.opponent_deck[0]["name"], g.bot_seat) for g in games] == [
        ("deck 1", "deck 2", 0),
        ("deck 2", "deck 1", 1),
        ("deck 3", "deck 4", 0),
        ("deck 4", "deck 3", 1),
    ]
    assert len({g.seed for g in games}) == 4
    assert [g.shuffle for g in games] == [10, 10, 12, 12]


def test_drafts_again_when_the_decks_run_out():
    forge = FakeForge()
    games = [game for table in tables("TST", 11, 10) for game in matchups(forge, table)]
    assert len({game.seed for game in games}) == 11
    assert forge.drafts == [10, 18]


@pytest.mark.parametrize(
    ("wins", "games", "low", "high"), [(0, 0, 0, 1), (5, 10, 0.24, 0.76), (20, 20, 0.84, 1)]
)
def test_the_interval_says_how_little_a_few_games_prove(wins, games, low, high):
    assert win_rate_interval(wins, games) == pytest.approx((low, high), abs=0.01)


def matchup(seat, shuffle=1):
    return Matchup([], [], seat, 0, shuffle, "TST")


def test_the_same_cards_on_both_sides_make_a_score_more_certain():
    """Two players who are alike split every pair of games, so their score can only be even."""
    alike, lucky = Score(), Score()
    for pair in range(40):
        for seat in (0, 1):
            alike.add(GameResult(pair % 2, 9, "", (0, 0), (), 0, ({}, {})), matchup(seat, pair), 1)
            lucky.add(
                GameResult(seat if pair % 2 else 1 - seat, 9, "", (0, 0), (), 0, ({}, {})),
                matchup(seat, pair),
                1,
            )
    assert alike.rate == lucky.rate == 0.5
    assert alike.interval() == (0.5, 0.5)
    assert lucky.interval() == pytest.approx((0.34, 0.66), abs=0.01)


def test_a_score_counts_results_from_the_bots_seat():
    score = Score()
    for winner, seat in [(0, 0), (0, 1), (1, 1), (None, 0)]:
        delegated = ({"search": 1}, {}) if seat == 0 else ({}, {"search": 1})
        score.add(GameResult(winner, 9, "", (0, 0), (), 0, delegated), matchup(seat), own_decisions=9)
    assert (score.wins, score.losses, score.draws) == (2, 1, 1)
    assert score.rate == 2.5 / 4
    assert "Forge's AI made 10.0% of this bot's decisions for it: search 4" in score.describe()


class WinningCard(FakeForge):
    """Packs hold a good and a bad card with the same rating. The deck with more good ones wins."""

    def open_packs(self, set_code, count, seed):
        good, bad = (
            {"name": name, "colors": ["G"], "mana_cost": "{G}", "mana_value": 1, "rating": 50.0}
            for name in ("Good", "Bad")
        )
        return [[good, bad, bad] * 5 for _ in range(count)]

    def build_deck(self, pool, colors, set_code, seed):
        names = [card["name"] for card in pool]
        return [{"name": name, "set": "TST", "count": names.count(name)} for name in ("Good", "Bad")]

    def play(self, seats, seed, *, set_code, on_choice):
        one, other = (seat.deck[0]["count"] for seat in seats)
        winner = None if one == other else int(other > one)
        return GameResult(winner, 9, "", (0, 0), (), 0, ({}, {}))


@pytest.mark.parametrize("sets", [["AAA"], ["AAA", "BBB"]])
def test_the_drafter_learns_from_all_decks_of_a_draft_playing_each_other(sets):
    weights = Weights(draft_bot().weights.general)
    trainer = DraftTrainer(weights, learn_general=len(sets) > 1)
    lessons = list(train_draft(OneEngine(WinningCard()), trainer, None, sets, drafts=8, seed=1, batch=6))
    assert [lesson.games for lesson in lessons] == [6 * 28, 2 * 28]
    assert lessons[-1].finding.rows == 8 * 28
    for half in trainer.learner.halves:
        assert {set_code for set_code, _ in half} == set(sets)
    for set_code in sets:
        assert weights.by_set[set_code][CARD + "Good"] > weights.by_set[set_code][CARD + "Bad"]


class WinningChoice(FakeForge):
    """Asks each player whether to gain or lose life, ten times over. The player with more life wins."""

    def play(self, seats, seed, *, set_code, on_choice):
        life = [10, 10]
        for _ in range(10):
            for seat, player in enumerate(seats):
                options = (
                    Option(0, "yes", "gain", data={"card": creature(1, 1, name="Gain")}),
                    Option(1, "no", "lose"),
                )
                here = state(my_life=life[seat], their_life=life[1 - seat], my_turn=seat == 0)
                question = Decision("confirm", seat, "?", options, here, set_code=set_code)
                choice = player.bot.choose(question)
                on_choice(player.bot, question, choice)
                life[seat] += 1 if choice.picks == (0,) else -1
        winner = None if life[0] == life[1] else int(life[1] > life[0])
        return GameResult(winner, 9, "", tuple(life), (), 0, ({}, {}))


@pytest.mark.parametrize("sets", [["AAA"], ["AAA", "BBB"]])
def test_the_player_learns_from_both_sides_of_games_against_itself(sets):
    learned = []

    class Trainer(PlayTrainer):
        def learn(self, games):
            learned.extend(games)
            return super().learn(games)

    weights = Weights(WEIGHTS | {"say_yes": 0.0})
    trainer = Trainer(weights, learn_general=len(sets) > 1)
    engine = OneEngine(WinningChoice())
    lessons = list(train_play(engine, trainer, None, sets, games=60, seed=1, itself=True, batch=40))
    assert [(lesson.games, lesson.won) for lesson in lessons] == [(40, None), (20, None)]
    assert all(sum(result for _, result in game.sides) == 1 for game in learned)
    for half in trainer.learner.halves:
        assert {set_code for set_code, _ in half} == set(sets)
    for set_code in sets:
        assert weights.score({"say_yes": 1.0}, set_code) > 0.5


def test_cards_count_as_seen_once_the_hand_is_kept():
    seen = CardsSeen()

    def show(turn, *names):
        hand = [land(name) | {"id": number} for number, name in names]
        seen.watch(None, Decision("x", 1, "?", (), state(turn=turn, hand=hand)), None)

    show(0, (1, "Sent back"))
    show(1, (2, "Bear"), (3, "Bear"))
    show(2, (3, "Bear"), (4, "Bolt"))
    assert seen.by_seat == {1: {"Bear": 2, "Bolt": 1}}
