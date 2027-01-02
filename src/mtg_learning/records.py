# SPDX-License-Identifier: GPL-3.0-or-later
"""Run records: every decision, the choice and the explanation, one JSON object per line.

Records are what users read explanations from, and what later training (imitation, offline
evaluation) can learn from, so they hold the full decision and not just the answer.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Any, TextIO

from .contract import Bot, Choice, Decision


class Recorder:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._file: TextIO = path.open("w", encoding="utf-8", newline="\n")

    def write(self, event: str, **data: Any) -> None:
        self._file.write(json.dumps({"event": event, **data}, ensure_ascii=False) + "\n")

    def decision(self, bot: Bot, decision: Decision, choice: Choice) -> None:
        self.write("decision", bot=bot.name, decision=decision.to_json(), choice=asdict(choice))

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> Recorder:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def read(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if line.strip():
                yield json.loads(line)
