# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import contextmanager

import pytest

from mtg_learning.arena import Score, matchups, win_rate_interval
from mtg_learning.forge import GameResult


class FakeEngines:
    """One pretend engine for everybody."""

    def __init__(self):
        self.forge = FakeForge()

    @contextmanager
    def borrow(self):
        yield self.forge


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
    games = list(matchups(FakeEngines(), "TST", 4, seed=10))
    assert [(g.bot_deck[0]["name"], g.opponent_deck[0]["name"], g.bot_seat) for g in games] == [
        ("deck 1", "deck 2", 0),
        ("deck 2", "deck 1", 1),
        ("deck 3", "deck 4", 0),
        ("deck 4", "deck 3", 1),
    ]
    assert len({g.seed for g in games}) == 4


def test_drafts_again_when_the_decks_run_out():
    engines = FakeEngines()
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
