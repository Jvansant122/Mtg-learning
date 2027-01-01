# SPDX-License-Identifier: GPL-3.0-or-later
"""Learning from results: REINFORCE on the linear policies, for drafting and for playing.

One episode is one game for the playing bot, and one draft for the drafting bot. Every pick in an
episode shares the episode's reward, minus a running average, so weights move towards what was done
in better-than-usual episodes. This is the simplest thing that learns, and it is noisy; it is here
so that the loop from Forge to updated weights exists and can be measured. See docs/roadmap.md for
what should replace it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .contract import Bot, Choice, Decision
from .policy import Features, LinearPolicy, Step, softmax


def log_probability_gradient(policy: LinearPolicy, step: Step) -> Features:
    """How each weight would have to move to make the pick in this step more likely."""
    offered = step.offered + (({},) if step.may_stop else ())
    if len(offered) < 2:
        return {}
    chances = softmax([policy.score(f) / policy.temperature for f in offered])
    gradient: Features = {}
    for index, (features, chance) in enumerate(zip(offered, chances, strict=True)):
        share = (1.0 if index == step.taken else 0.0) - chance
        for name, value in features.items():
            gradient[name] = gradient.get(name, 0.0) + share * value / policy.temperature
    return gradient


@dataclass
class Reinforce:
    """Collects one policy's steps, and updates its weights when the episode's reward is known."""

    policy: LinearPolicy
    learning_rate: float = 0.1
    #: The longest step the weights may take after one episode, so that one odd game cannot wreck them.
    largest_step: float = 0.2
    #: How slowly the running average of rewards follows new ones.
    memory: float = 0.95
    average_reward: float | None = None
    _gradient: Features = field(default_factory=dict)
    _steps: int = 0

    def __post_init__(self) -> None:
        if self.policy.temperature <= 0:
            raise ValueError("training needs a policy that samples; set its temperature above 0")

    def watch(self, bot: Bot, decision: Decision, choice: Choice) -> None:
        """Call after every decision; decisions by other bots are ignored."""
        if bot is not self.policy:
            return
        for step in self.policy.last_steps:
            for name, value in log_probability_gradient(self.policy, step).items():
                self._gradient[name] = self._gradient.get(name, 0.0) + value
            self._steps += 1

    def finish(self, reward: float) -> None:
        """Ends the episode: moves the weights, then forgets the episode."""
        baseline = reward if self.average_reward is None else self.average_reward
        if self._steps:
            scale = self.learning_rate * (reward - baseline) / math.sqrt(self._steps)
            change = {name: scale * value for name, value in self._gradient.items()}
            length = math.sqrt(sum(v * v for v in change.values()))
            shrink = min(1.0, self.largest_step / length) if length else 1.0
            for name, value in change.items():
                self.policy.weights[name] = self.policy.weights.get(name, 0.0) + shrink * value
        self.average_reward = self.memory * baseline + (1 - self.memory) * reward
        self._gradient, self._steps = {}, 0
