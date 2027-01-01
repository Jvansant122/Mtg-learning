# SPDX-License-Identifier: GPL-3.0-or-later
"""The Python side of the bridge, tested against a stand-in for the Java side."""

import os
import sys
from pathlib import Path

import pytest

from mtg_learning import setup_forge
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
