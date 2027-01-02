# SPDX-License-Identifier: GPL-3.0-or-later
"""A linear policy: the first bot that can learn, and the one that explains itself exactly.

Every option gets named features. Each feature has a weight: a general one plus one for the set
being played (see `weights.py`). The score is the sum of weight * value. Options are then picked one
at a time with a softmax over the scores, together with a "stop" option (score 0) as soon as the
decision's minimum is met. Because the score is a plain sum, each feature's share of it is a true
reason for the choice, not a story told afterwards.

The starting weights are hand-set, so an untrained bot already plays sensibly. Training (see
`training.py`) moves the same weights. A neural policy can replace this class later: it only has to
offer `choose`.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .contract import Alternative, Choice, Decision, Explanation, Option, Reason
from .weights import CARD, Features, Weights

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
    set_code: str = ""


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
        weights: Weights,
        phrases: Mapping[str, str],
        *,
        temperature: float = 0.0,
        seed: int | None = None,
    ) -> None:
        self.name = name
        self.features = features
        #: May be shared: bots that play side by side can learn into the same weights.
        self.weights = weights
        self.phrases = phrases
        #: 0 always takes the best option; above 0 samples, which training needs.
        self.temperature = temperature
        self.random = random.Random(seed)
        #: Steps of the latest decision, for the trainer.
        self.last_steps: list[Step] = []

    def choose(self, decision: Decision) -> Choice:
        picks: tuple[int, ...] = ()
        #: Features of each pick at the moment it was taken, which is what the reasons are read from.
        taken: list[tuple[Option, Features]] = []
        steps: list[Step] = []
        last_look: list[tuple[Option, Features, float]] = []
        while open_options := decision.open_options(picks):
            may_stop = len(picks) >= decision.minimum
            offered = [self.features(decision, option, picks) for option in open_options]
            scores = [self.weights.score(f, decision.set_code) for f in offered]
            last_look = list(zip(open_options, offered, scores, strict=True))
            index = self._take(scores + [0.0] if may_stop else scores)
            steps.append(Step(tuple(offered), may_stop, index, decision.set_code))
            if index == len(open_options):
                break
            picks += (open_options[index].id,)
            taken.append((open_options[index], offered[index]))
        self.last_steps = steps
        return Choice(
            picks, self._explain(decision, taken, last_look, may_stop=bool(steps) and steps[-1].may_stop)
        )

    def _take(self, scores: list[float]) -> int:
        if self.temperature <= 0:
            return max(range(len(scores)), key=scores.__getitem__)
        probabilities = softmax([s / self.temperature for s in scores])
        return self.random.choices(range(len(scores)), probabilities)[0]

    def _explain(
        self,
        decision: Decision,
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
        reasons = tuple(
            r for option, features in taken for r in self._reasons(decision, option, features, most)
        )
        if passed_over:
            closest, features, _, _ = passed_over[0]
            summary += f", over {closest.text}"
            if not reasons:
                # Passing and choosing nothing score 0, so the reason lies in what was turned down.
                reasons = self._reasons(decision, closest, features, most)
        if not reasons and (passed_over or len(taken) > 1):
            summary += ". None of my rules say anything about this choice"
        return Explanation(f"{summary}.", reasons, alternatives)

    def _reasons(
        self, decision: Decision, option: Option, features: Features, most: int
    ) -> tuple[Reason, ...]:
        """The features that moved an option's score most, in words."""
        reasons = []
        for name, value in features.items():
            general, of_set = self.weights.parts(name, decision.set_code)
            share = (general + of_set) * value
            if abs(share) > 1e-9:
                text = self._phrase(name, value, decision.set_code)
                reasons.append(Reason(option.text, text, round(share, 3), round(of_set * value, 3)))
        return tuple(sorted(reasons, key=lambda r: -abs(r.weight))[:most])

    def _phrase(self, name: str, value: float, set_code: str) -> str:
        if name.startswith(CARD):
            return f"what I have learned about {name.removeprefix(CARD)} in {set_code}"
        return self.phrases[name].format(value=value)
