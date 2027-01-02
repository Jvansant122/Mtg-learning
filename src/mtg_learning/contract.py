# SPDX-License-Identifier: GPL-3.0-or-later
"""The one contract every bot works against, for drafting and for playing.

A bot gets a `Decision`: what it may see, and a list of legal options. It answers with a `Choice`:
the options it picks and an `Explanation` of why. Draft picks, mulligans, attacks, blocks, targets
and plays at priority all have this shape, so bots, records, explanations and training never need
to know which kind of decision they are looking at.

Rules for a legal choice:
- pick at least `minimum` and at most `maximum` options, each at most once;
- pick at most one option from each `group` (a blocker can block only one attacker, for example).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol


class IllegalChoice(ValueError):
    """A bot picked something the decision does not allow."""


@dataclass(frozen=True)
class Option:
    """One thing the bot may pick. `data` holds the details features are built from."""

    id: int
    kind: str
    text: str
    group: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def card(self) -> dict[str, Any]:
        return self.data.get("card") or {}


@dataclass(frozen=True)
class Decision:
    """A question for one seat. `state` holds only what that seat is allowed to see."""

    kind: str
    seat: int
    prompt: str
    options: tuple[Option, ...]
    state: dict[str, Any]
    minimum: int = 1
    maximum: int = 1
    #: The set being drafted or played, or "" when there is no single one.
    set_code: str = ""

    def option(self, option_id: int) -> Option:
        for option in self.options:
            if option.id == option_id:
                return option
        raise IllegalChoice(f"no option {option_id} in this {self.kind} decision")

    def open_options(self, picked: tuple[int, ...]) -> list[Option]:
        """Options that are still legal once `picked` has been chosen."""
        if len(picked) >= self.maximum:
            return []
        used_groups = {self.option(i).group for i in picked} - {None}
        return [o for o in self.options if o.id not in picked and o.group not in used_groups]

    def check(self, picks: tuple[int, ...]) -> None:
        chosen = [self.option(i) for i in picks]
        if len(set(picks)) != len(picks):
            raise IllegalChoice("the same option was picked twice")
        if not self.minimum <= len(picks) <= self.maximum:
            raise IllegalChoice(f"picked {len(picks)}, allowed {self.minimum} to {self.maximum}")
        groups = [o.group for o in chosen if o.group is not None]
        if len(set(groups)) != len(groups):
            raise IllegalChoice("two options from the same group were picked")

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, raw: dict[str, Any], set_code: str = "") -> Decision:
        options = tuple(
            Option(
                id=o["id"],
                kind=o["kind"],
                text=o["text"],
                group=o.get("group"),
                data=o.get("data") or {},
            )
            for o in raw["options"]
        )
        return cls(
            kind=raw["kind"],
            seat=raw["seat"],
            prompt=raw["prompt"],
            options=options,
            state=raw["state"],
            minimum=raw.get("minimum", 1),
            maximum=raw.get("maximum", 1),
            set_code=raw.get("set_code", set_code),
        )


@dataclass(frozen=True)
class Reason:
    """One thing that spoke for (positive) or against (negative) an option."""

    #: The option it is about: one the bot took, or the best one it turned down.
    about: str
    text: str
    weight: float
    #: How much of `weight` was learned for this set only. The rest is the general part.
    from_set: float = 0.0


@dataclass(frozen=True)
class Alternative:
    """An option the bot looked at, with the score and probability it gave it."""

    text: str
    score: float
    probability: float


@dataclass(frozen=True)
class Explanation:
    """Why a bot chose what it chose.

    Reasons must come from the numbers that made the decision, never from a story told afterwards.
    A bot that cannot say why (a random bot, for example) says so in `summary` and leaves the rest
    empty.
    """

    summary: str
    reasons: tuple[Reason, ...] = ()
    alternatives: tuple[Alternative, ...] = ()


@dataclass(frozen=True)
class Choice:
    picks: tuple[int, ...]
    explanation: Explanation


class Bot(Protocol):
    """Anything that can answer a decision."""

    name: str

    def choose(self, decision: Decision) -> Choice: ...
