# SPDX-License-Identifier: GPL-3.0-or-later
"""Learning from results: REINFORCE on the linear policies, for drafting and for playing.

One episode is one game for the playing bot, and one draft for the drafting bot. Every pick in an
episode shares the episode's reward, minus the set's running average, so weights move towards what
was done in better-than-usual episodes. This is the simplest thing that learns, and it is noisy; it
is here so that the loop from Forge to updated weights exists and can be measured. See
docs/roadmap.md for what should replace it.

Each episode moves the general weights and the weights of its set together, and then shrinks the
set's weights a little. What helps in every set therefore adds up in the general part, where it
does not shrink, and a set keeps only what sets it apart. That takes episodes from several sets.
From one set alone nobody can tell general Magic from that set, so then only the set's part moves,
and training on one set can never make the bot worse at another.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .contract import Bot, Choice, Decision
from .policy import LinearPolicy, Step, softmax
from .weights import Features, Weights


def log_probability_gradient(policy: LinearPolicy, step: Step) -> Features:
    """How each weight would have to move to make the pick in this step more likely."""
    offered = step.offered + (({},) if step.may_stop else ())
    if len(offered) < 2:
        return {}
    chances = softmax([policy.weights.score(f, step.set_code) / policy.temperature for f in offered])
    gradient: Features = {}
    for index, (features, chance) in enumerate(zip(offered, chances, strict=True)):
        share = (1.0 if index == step.taken else 0.0) - chance
        for name, value in features.items():
            gradient[name] = gradient.get(name, 0.0) + share * value / policy.temperature
    return gradient


@dataclass
class Episode:
    """Collects what one bot's picks in one episode say about its weights."""

    policy: LinearPolicy
    set_code: str
    gradient: Features = field(default_factory=dict)
    steps: int = 0

    def __post_init__(self) -> None:
        if self.policy.temperature <= 0:
            raise ValueError("training needs a policy that samples; set its temperature above 0")

    def watch(self, bot: Bot, decision: Decision, choice: Choice) -> None:
        """Call after every decision; decisions by other bots are ignored."""
        if bot is not self.policy:
            return
        for step in self.policy.last_steps:
            for name, value in log_probability_gradient(self.policy, step).items():
                self.gradient[name] = self.gradient.get(name, 0.0) + value
            self.steps += 1


@dataclass
class Reinforce:
    """Moves the weights after each episode."""

    weights: Weights
    #: Whether the general part may move as well. Only sensible with episodes from several sets.
    learn_general: bool = True
    learning_rate: float = 0.1
    #: How much of a set's own weights fades after each of its episodes.
    set_fade: float = 0.02
    #: The longest step the weights may take after one episode, so that one odd game cannot wreck them.
    largest_step: float = 0.2
    #: How slowly the running average of rewards follows new ones.
    memory: float = 0.95
    #: Average reward per set: some sets are easier to win in than others.
    average_reward: dict[str, float] = field(default_factory=dict)

    def learn(self, episode: Episode, reward: float) -> None:
        set_code = episode.set_code
        baseline = self.average_reward.get(set_code, reward)
        general = self.weights.general
        of_set = self.weights.by_set.setdefault(set_code, {})
        if episode.steps:
            scale = self.learning_rate * (reward - baseline) / math.sqrt(episode.steps)
            length = abs(scale) * math.sqrt(sum(v * v for v in episode.gradient.values()))
            scale *= min(1.0, self.largest_step / length) if length else 1.0
            for name, value in episode.gradient.items():
                if self.learn_general and name in general:
                    general[name] += scale * value
                of_set[name] = of_set.get(name, 0.0) + scale * value
        for name in of_set:
            of_set[name] *= 1 - self.set_fade
        self.average_reward[set_code] = self.memory * baseline + (1 - self.memory) * reward
