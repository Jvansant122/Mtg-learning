# SPDX-License-Identifier: GPL-3.0-or-later
"""What a bot has learned, split into general Magic and what is particular to one set.

The weight of a fact is a general part plus a part for the set being played:

    weight = general[fact] + by_set[set][fact]

General knowledge ("removal is good") is shared by every set. A set's part says how that set
differs ("but less so in this one"), and it alone holds knowledge about single cards. For a set the
bot has never trained on, the set part is empty and general knowledge does the work.

On its own this split could be made in endless ways, because anything can be moved from one part to
the other. Training settles it by pulling the set parts harder towards zero (see `evidence.py`), so
that whatever holds across sets ends up in the general part.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

Features = dict[str, float]

#: Facts with this prefix name a single card. Only the set parts hold weights for them.
CARD = "card:"


class WeightsError(Exception):
    """A file does not hold the weights that were asked for."""


class Weights:
    def __init__(self, general: Mapping[str, float]) -> None:
        self.general = dict(general)
        self.by_set: dict[str, dict[str, float]] = {}

    def copy(self) -> Weights:
        out = Weights(self.general)
        out.by_set = {code: dict(part) for code, part in self.by_set.items()}
        return out

    def parts(self, name: str, set_code: str) -> tuple[float, float]:
        """A fact's weight as (general, particular to this set)."""
        if name not in self.general and not name.startswith(CARD):
            raise KeyError(f"the fact {name!r} has no general weight")
        return self.general.get(name, 0.0), self.by_set.get(set_code, {}).get(name, 0.0)

    def score(self, features: Features, set_code: str) -> float:
        return sum(sum(self.parts(name, set_code)) * value for name, value in features.items())

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {"weights": "linear", "general": self.general, "sets": self.by_set}
        path.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def load(self, path: Path) -> None:
        """Replaces these weights with saved ones. Facts the file does not know keep their weight."""
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            body = None
        if not isinstance(body, dict) or body.get("weights") != "linear":
            raise WeightsError(f"{path} does not hold weights for these bots")
        self.general.update(body["general"])
        self.by_set = body["sets"]
