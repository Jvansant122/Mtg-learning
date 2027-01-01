# SPDX-License-Identifier: GPL-3.0-or-later
"""A linear policy: the first bot that can learn, and the one that explains itself exactly.

Every option gets named features, each feature has a weight, and the score is the sum of
weight * value. Options are then picked one at a time with a softmax over the scores, together with
a "stop" option (score 0) as soon as the decision's minimum is met. Because the score is a plain
sum, each feature's share of it is a true reason for the choice, not a story told afterwards.

The starting weights are hand-set, so an untrained bot already plays sensibly. Training (see
`training.py`) moves the same weights. A neural policy can replace this class later: it only has to
offer `choose`.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .contract import Alternative, Choice, Decision, Explanation, Option, Reason

Features = dict[str, float]
#: (decision, option, options already picked in this decision) -> named feature values
FeatureFunction = Callable[[Decision, Option, tuple[int, ...]], Features]

MAX_REASONS = 4
MAX_ALTERNATIVES = 4


@dataclass(frozen=True)
class Step:
    """One pick inside a decision: the features of everything on offer, and which one was taken.

    A taken index equal to `len(offered)` means "stop here".
    """

    offered: tuple[Features, ...]
    may_stop: bool
    taken: int


def softmax(scores: list[float]) -> list[float]:
    top = max(scores)
    weights = [math.exp(s - top) for s in scores]
    total = sum(weights)
    return [w / total for w in weights]


class LinearPolicy:
    """Scores options with named weights. See the module docstring."""

    def __init__(
        self,
        name: str,
        features: FeatureFunction,
        weights: Mapping[str, float],
        phrases: Mapping[str, str],
        *,
        temperature: float = 0.0,
        seed: int | None = None,
    ) -> None:
        self.name = name
        self.features = features
        self.weights = dict(weights)
        self.phrases = phrases
        #: 0 always takes the best option; above 0 samples, which training needs.
        self.temperature = temperature
        self.random = random.Random(seed)
        #: Steps of the latest decision, for the trainer.
        self.last_steps: list[Step] = []

    def score(self, features: Features) -> float:
        return sum(self.weights.get(name, 0.0) * value for name, value in features.items())

    def choose(self, decision: Decision) -> Choice:
        picks: tuple[int, ...] = ()
        #: Features of each pick at the moment it was taken, which is what the reasons are read from.
        taken: list[tuple[Option, Features]] = []
        steps: list[Step] = []
        last_look: list[tuple[Option, Features, float]] = []
        while open_options := decision.open_options(picks):
            may_stop = len(picks) >= decision.minimum
            offered = [self.features(decision, option, picks) for option in open_options]
            scores = [self.score(f) for f in offered]
            last_look = list(zip(open_options, offered, scores, strict=True))
            index = self._take(scores + [0.0] if may_stop else scores)
            steps.append(Step(tuple(offered), may_stop, index))
            if index == len(open_options):
                break
            picks += (open_options[index].id,)
            taken.append((open_options[index], offered[index]))
        self.last_steps = steps
        return Choice(picks, self._explain(taken, last_look, may_stop=bool(steps) and steps[-1].may_stop))

    def _take(self, scores: list[float]) -> int:
        if self.temperature <= 0:
            return max(range(len(scores)), key=scores.__getitem__)
        probabilities = softmax([s / self.temperature for s in scores])
        return self.random.choices(range(len(scores)), probabilities)[0]

    def _explain(
        self,
        taken: list[tuple[Option, Features]],
        last_look: list[tuple[Option, Features, float]],
        *,
        may_stop: bool,
    ) -> Explanation:
        """Puts the scores into words. `last_look` is what was on offer when the last pick was made."""
        if not last_look:
            return Explanation("There was nothing to choose from.")
        scores = [score for _, _, score in last_look]
        heat = self.temperature if self.temperature > 0 else 1.0
        probabilities = softmax([s / heat for s in (scores + [0.0] if may_stop else scores)])
        chosen = {option.id for option, _ in taken}
        passed_over = sorted(
            (
                (option, features, score, probability)
                for (option, features, score), probability in zip(last_look, probabilities, strict=False)
                if option.id not in chosen
            ),
            key=lambda item: -item[2],
        )
        alternatives = tuple(
            Alternative(option.text, round(score, 3), round(probability, 3))
            for option, _, score, probability in passed_over[:MAX_ALTERNATIVES]
        )
        summary = "; ".join(option.text for option, _ in taken) or "None of these"
        most = MAX_REASONS if len(taken) < 2 else MAX_REASONS // 2
        reasons = tuple(r for option, features in taken for r in self._reasons(option, features, most))
        if passed_over:
            closest, features, _, _ = passed_over[0]
            summary += f", over {closest.text}"
            if not reasons:
                # Passing and choosing nothing score 0, so the reason lies in what was turned down.
                reasons = self._reasons(closest, features, most)
        if not reasons and (passed_over or len(taken) > 1):
            summary += ". None of my rules say anything about this choice"
        return Explanation(f"{summary}.", reasons, alternatives)

    def _reasons(self, option: Option, features: Features, most: int) -> tuple[Reason, ...]:
        """The features that moved an option's score most, in words."""
        shares = [(name, value, self.weights.get(name, 0.0) * value) for name, value in features.items()]
        shares = [s for s in shares if abs(s[2]) > 1e-9]
        shares.sort(key=lambda s: -abs(s[2]))
        return tuple(
            Reason(option.text, self.phrases.get(name, name).format(value=value), round(share, 3))
            for name, value, share in shares[:most]
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {"policy": "linear", "name": self.name, "weights": dict(sorted(self.weights.items()))}
        path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")

    def load(self, path: Path) -> None:
        body = json.loads(path.read_text(encoding="utf-8"))
        if body.get("policy") != "linear":
            raise ValueError(f"{path} does not hold a linear policy")
        self.weights.update({name: float(value) for name, value in body["weights"].items()})
