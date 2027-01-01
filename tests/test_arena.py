# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from helpers import OneEngine

from mtg_learning.arena import Score, matchups, train_draft, win_rate_interval
from mtg_learning.draft_bot import draft_bot
from mtg_learning.forge import GameResult
from mtg_learning.training import DraftTrainer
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
    games = list(matchups(OneEngine(FakeForge()), "TST", 4, seed=10))
    assert [(g.bot_deck[0]["name"], g.opponent_deck[0]["name"], g.bot_seat) for g in games] == [
        ("deck 1", "deck 2", 0),
        ("deck 2", "deck 1", 1),
        ("deck 3", "deck 4", 0),
        ("deck 4", "deck 3", 1),
    ]
    assert len({g.seed for g in games}) == 4


def test_drafts_again_when_the_decks_run_out():
    engines = OneEngine(FakeForge())
    assert len(list(matchups(engines, "TST", 10, seed=10))) == 10
    assert engines.forge.drafts == [10, 18]


@pytest.mark.parametrize(
    ("wins", "games", "low", "high"), [(0, 0, 0, 1), (5, 10, 0.24, 0.76), (20, 20, 0.84, 1)]
)
def test_the_interval_says_how_little_a_few_games_prove(wins, games, low, high):
    assert win_rate_interval(wins, games) == pytest.approx((low, high), abs=0.01)


def test_a_score_counts_results_from_the_bots_seat():
    score = Score()
    for winner, seat in [(0, 0), (0, 1), (1, 1), (None, 0)]:
        delegated = ({"search": 1}, {}) if seat == 0 else ({}, {"search": 1})
        score.add(GameResult(winner, 9, "", (0, 0), (), 0, delegated), seat, own_decisions=9)
    assert (score.wins, score.losses, score.draws) == (2, 1, 1)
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

    def play(self, seats, seed, *, set_code):
        one, other = (seat.deck[0]["count"] for seat in seats)
        winner = None if one == other else int(other > one)
        return GameResult(winner, 9, "", (0, 0), (), 0, ({}, {}))


def test_the_drafter_learns_from_all_decks_of_a_draft_playing_each_other():
    weights = Weights(draft_bot().weights.general)
    trainer = DraftTrainer(weights, learn_general=False)
    lessons = list(train_draft(OneEngine(WinningCard()), trainer, None, ["TST"], drafts=6, seed=1, batch=4))
    assert [lesson.games for lesson in lessons] == [4 * 28, 2 * 28]
    assert lessons[-1].finding.rows == 6 * 28
    assert weights.by_set["TST"][CARD + "Good"] > weights.by_set["TST"][CARD + "Bad"]
