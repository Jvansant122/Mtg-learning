# SPDX-License-Identifier: GPL-3.0-or-later
"""Talks to the Java bridge, which runs the Forge engine in its own process.

The two sides exchange one JSON object per line over the bridge's standard input and output. See
docs/protocol.md for the messages.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Any

from .contract import Bot, Choice, Decision
from .records import Recorder
from .setup_forge import FORGE_VERSION, Install

PROTOCOL = 1

Card = dict[str, Any]


class ForgeError(RuntimeError):
    """Forge failed, stopped or went silent."""


@dataclass(frozen=True)
class Seat:
    """A player in a game. Without a bot, Forge's own AI plays the seat."""

    name: str
    deck: list[Card]
    bot: Bot | None = None


@dataclass(frozen=True)
class GameResult:
    #: Seat number of the winner, or None for a draw.
    winner: int | None
    turns: int
    reason: str
    life: tuple[int, ...]
    log: tuple[str, ...]
    #: Times the engine overruled a bot's choice, for example because a block broke a rule.
    notices: int
    #: Per seat, the decisions that Forge's AI made for the bot, by kind. A win rate means little without it.
    delegated: tuple[dict[str, int], ...]


class Forge:
    """A running Forge engine. Use it as a context manager, so that the process always ends."""

    def __init__(
        self, install: Install, *, name: str = "bridge", silence_limit: float = 300.0, memory: str = "1g"
    ) -> None:
        """`name` names the log file. Engines that run side by side need different ones."""
        install.check()
        self.silence_limit = silence_limit
        self.log_path = install.root / f"{name}.log"
        self._log = self.log_path.open("w", encoding="utf-8")
        self._process = subprocess.Popen(
            [
                install.java,
                f"-Xmx{memory}",
                "-XX:+ExitOnOutOfMemoryError",
                # Forge asks for full memory clean-ups during a game; ignoring that makes games faster. The
                # serial collector keeps engines that run side by side from fighting over the processor.
                "-XX:+DisableExplicitGC",
                "-XX:+UseSerialGC",
                "-Dfile.encoding=UTF-8",
                "-cp",
                install.classpath,
                "mtglearning.bridge.Main",
                str(install.forge_home),
                FORGE_VERSION,
            ],
            cwd=install.forge_home,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            encoding="utf-8",
        )
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stopped = False
        threading.Thread(target=self._read, daemon=True).start()
        try:
            ready = self._receive()
            if ready["type"] != "ready" or ready["protocol"] != PROTOCOL:
                raise ForgeError(f"the bridge speaks another protocol: {ready}. Run `mtgl setup` again.")
        except BaseException:
            self.close()
            raise

    def open_packs(self, set_code: str, count: int, seed: int) -> list[list[Card]]:
        return self._request("open_packs", set=set_code, count=count, seed=seed)["packs"]

    def build_deck(self, pool: list[Card], colors: list[str], set_code: str, seed: int) -> list[Card]:
        """A 40-card deck from the pool, built by Forge in the given colors ("W", "U", "B", "R", "G")."""
        names = {"W": "white", "U": "blue", "B": "black", "R": "red", "G": "green"}
        cards = [{"name": c["name"], "set": c["set"]} for c in pool]
        return self._request(
            "build_deck", pool=cards, colors=[names[c] for c in colors], set=set_code, seed=seed
        )["main"]

    def play(
        self,
        seats: list[Seat],
        seed: int,
        *,
        set_code: str = "",
        max_turns: int = 50,
        recorder: Recorder | None = None,
        on_choice: Callable[[Bot, Decision, Choice], None] | None = None,
    ) -> GameResult:
        """Plays one game. `max_turns` counts both players' turns; a longer game is a draw.

        `set_code` tells the bots which set the decks come from, so that they can use what they know
        about it. Leave it out for decks of mixed sets.
        """
        bots: Mapping[int, Bot] = {i: seat.bot for i, seat in enumerate(seats) if seat.bot is not None}
        setup = [
            {
                "name": seat.name,
                "controller": "forge-ai" if seat.bot is None else "bot",
                "deck": [{"name": c["name"], "set": c["set"], "count": c["count"]} for c in seat.deck],
            }
            for seat in seats
        ]
        notices = 0
        self._send({"type": "play", "seats": setup, "seed": seed, "max_turns": max_turns})
        while True:
            message = self._receive()
            if message["type"] == "decision":
                decision = Decision.from_json(message["decision"], set_code)
                bot = bots[decision.seat]
                choice = bot.choose(decision)
                decision.check(choice.picks)
                if recorder is not None:
                    recorder.decision(bot, decision, choice)
                if on_choice is not None:
                    on_choice(bot, decision, choice)
                self._send({"type": "choice", "picks": list(choice.picks)})
            elif message["type"] == "notice":
                notices += 1
                if recorder is not None:
                    recorder.write("notice", seat=message["seat"], text=message["text"])
            else:
                break
        result = self._result(message)
        outcome = GameResult(
            winner=result.get("winner"),
            turns=result["turns"],
            reason=result["reason"],
            life=tuple(result["life"]),
            log=tuple(result["log"]),
            notices=notices,
            delegated=tuple(result["delegated"]),
        )
        if recorder is not None:
            recorder.write(
                "game_over",
                players=[seat.name for seat in seats],
                winner=outcome.winner,
                turns=outcome.turns,
                reason=outcome.reason,
                life=outcome.life,
                notices=outcome.notices,
                delegated=outcome.delegated,
            )
        return outcome

    def _request(self, kind: str, **fields: Any) -> dict[str, Any]:
        self._send({"type": kind, **fields})
        return self._result(self._receive())

    def _result(self, message: dict[str, Any]) -> dict[str, Any]:
        if message["type"] == "error":
            raise ForgeError(f"{message['message']} (details in {self.log_path})")
        if message["type"] != "result":
            raise ForgeError(f"unexpected message from the bridge: {message['type']}")
        return message

    def _send(self, message: dict[str, Any]) -> None:
        assert self._process.stdin is not None
        try:
            self._process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self._process.stdin.flush()
        except OSError as error:
            self.close()
            raise ForgeError(f"Forge has stopped; see {self.log_path}") from error

    def _receive(self) -> dict[str, Any]:
        try:
            line = self._lines.get(timeout=self.silence_limit)
        except queue.Empty:
            self.close()
            raise ForgeError(f"Forge said nothing for {self.silence_limit:g} seconds") from None
        if line is None:
            self.close()
            raise ForgeError(f"Forge has stopped; see {self.log_path}")
        return json.loads(line)

    def _read(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            self._lines.put(line)
        self._lines.put(None)

    @property
    def running(self) -> bool:
        """Whether Forge can still be asked something."""
        return not self._stopped

    def close(self) -> None:
        self._stopped = True
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait()
        self._log.close()

    def __enter__(self) -> Forge:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()
