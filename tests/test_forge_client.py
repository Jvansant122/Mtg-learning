# SPDX-License-Identifier: GPL-3.0-or-later
"""The Python side of the bridge, tested against a stand-in for the Java side."""

import os
import sys
from pathlib import Path

import pytest

from mtg_learning import setup_forge
from mtg_learning.arena import Engines
from mtg_learning.contract import Choice, Explanation, IllegalChoice
from mtg_learning.forge import PROTOCOL, Forge, ForgeError, Seat
from mtg_learning.play_bot import play_bot
from mtg_learning.records import Recorder, read
from mtg_learning.setup_forge import Install, SetupError, download
from mtg_learning.transcript import transcript

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in for Java is a shell script")

DECK = [{"name": "Bear", "set": "TST", "count": 40}]


@pytest.fixture
def install(tmp_path, monkeypatch):
    return fake_install(tmp_path, monkeypatch, PROTOCOL)


def fake_install(tmp_path, monkeypatch, protocol):
    """An install whose `java` is the stand-in bridge."""
    fake = Path(__file__).parent / "fake_bridge.py"
    java = tmp_path / "jdk" / "bin" / "java"
    java.parent.mkdir(parents=True)
    java.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" {protocol}\n')
    java.chmod(0o755)
    monkeypatch.setenv("JAVA_HOME", str(tmp_path / "jdk"))
    install = Install(tmp_path / "forge")
    install.forge_jar.parent.mkdir(parents=True)
    install.forge_jar.touch()
    install.bridge_classes.mkdir()
    return install


def test_plays_a_game_and_records_every_step(install, tmp_path):
    seen = []
    with Forge(install) as forge, Recorder(tmp_path / "run.jsonl") as recorder:
        result = forge.play(
            [Seat("bot", DECK, play_bot()), Seat("ai", DECK)],
            1,
            recorder=recorder,
            on_choice=lambda bot, decision, choice: seen.append(choice.picks),
        )
    assert seen == [(1,)]
    assert (result.winner, result.turns, result.notices) == (1, 7, 1)
    assert result.delegated == ({"search": 2}, {})
    events = list(read(tmp_path / "run.jsonl"))
    assert [e["event"] for e in events] == ["decision", "notice", "game_over"]

    text = "\n".join(transcript(events))
    assert "== Turn 1, main1 ==" in text
    assert "Cast Bear, over Pass." in text
    assert "+1.0  it uses 100% of my available mana" in text
    assert "Note for seat 1: something was overruled." in text
    assert "ai won on turn 7 (bot on 20, ai on 0)." in text
    assert "Cast Bear" not in "\n".join(transcript(events, seat=1))


def test_a_bot_that_breaks_the_rules_is_caught_before_forge_sees_it(install):
    class Cheat:
        name = "cheat"

        def choose(self, decision):
            return Choice((5,), Explanation("because"))

    with Forge(install) as forge, pytest.raises(IllegalChoice):
        forge.play([Seat("cheat", DECK, Cheat()), Seat("ai", DECK)], 1)


def test_an_error_in_forge_reaches_the_caller(install):
    with Forge(install) as forge, pytest.raises(ForgeError, match="no booster for set XYZ"):
        forge.open_packs("XYZ", 1, 1)


def test_a_crash_is_reported_instead_of_waited_for(install):
    with Forge(install) as forge, pytest.raises(ForgeError, match="Forge has stopped"):
        forge.play([Seat("a", DECK, play_bot()), Seat("b", DECK)], 1, max_turns=0)


def test_engines_share_the_work_and_report_a_failure(install):
    def work(forge, job):
        if job == 7:
            forge.open_packs("XYZ", 1, 1)
        seats = [Seat("bot", DECK, play_bot()), Seat("ai", DECK)]
        return id(forge), forge.play(seats, job).winner

    with Engines(install, 2) as engines:
        results = list(engines.each(range(6), work))
        assert [winner for _, winner in results] == [1] * 6
        assert len({forge for forge, _ in results}) == 2
        with pytest.raises(ForgeError, match="no booster"):
            list(engines.each(range(6, 9), work))
        assert len(list(engines.each(range(3), work))) == 3


def test_a_job_gets_one_more_try_when_forge_dies(install, capsys):
    tries = []

    def work(forge, job):
        tries.append(job)
        seats = [Seat("bot", DECK, play_bot()), Seat("ai", DECK)]
        dies = job == 9 or (job == 1 and tries.count(1) == 1)
        return job, forge.play(seats, job, max_turns=0 if dies else 50).winner

    with Engines(install, 2) as engines:
        assert sorted(engines.each(range(4), work)) == [(0, 1), (1, 1), (2, 1), (3, 1)]
        assert "once more" in capsys.readouterr().err
        with pytest.raises(ForgeError, match="Forge has stopped"):
            list(engines.each([9], work))
        assert tries.count(9) == 2


def test_silence_ends_the_process(install):
    with Forge(install, silence_limit=1.0) as forge:
        with pytest.raises(ForgeError, match="said nothing"):
            forge.build_deck([], ["G"], "TST", 1)
        assert forge._process.poll() is not None


def test_an_old_bridge_is_refused(tmp_path, monkeypatch):
    with pytest.raises(ForgeError, match="mtgl setup"):
        Forge(fake_install(tmp_path, monkeypatch, PROTOCOL + 1))


def test_says_what_to_do_when_forge_is_not_set_up(tmp_path):
    with pytest.raises(SetupError, match="mtgl setup"):
        Forge(Install(tmp_path))


def test_a_download_with_the_wrong_checksum_is_thrown_away(tmp_path):
    (tmp_path / "file").write_bytes(b"not forge")
    with pytest.raises(SetupError, match="checksum"):
        download((tmp_path / "file").as_uri(), tmp_path / "got", setup_forge.FORGE_SHA256)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["file"]


def test_a_failed_download_is_explained_and_leaves_nothing_behind(tmp_path):
    with pytest.raises(SetupError, match="Could not download"):
        download((tmp_path / "missing").as_uri(), tmp_path / "got", setup_forge.FORGE_SHA256)
    assert list(tmp_path.iterdir()) == []


def test_folders_with_accents_survive_javas_properties_format(tmp_path):
    setup_forge.write_properties(tmp_path / "p", {"INSTALL_PATH": "/home/José/🂡"})
    assert (tmp_path / "p").read_bytes() == b"INSTALL_PATH=/home/Jos\\u00e9/\\ud83c\\udca1\n"
