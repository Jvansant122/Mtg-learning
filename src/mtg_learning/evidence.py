# SPDX-License-Identifier: GPL-3.0-or-later
"""Works out from results how far the weights should move, and no further than the results support.

Learning starts from what the bot already believes: its weights say how good each fact is. Results
then say how much better or worse things went than those beliefs predict, and the weights that best
explain the difference are found by least squares. Two things keep that honest:

- Every change is pulled towards zero (ridge regression), so a fact seen in a handful of games hardly
  moves. A change that is particular to one set is pulled harder than a change for all sets, which is
  what settles the split between general and set knowledge.
- How hard to pull is not guessed. One half of the games proposes changes, the other half judges them,
  and the other way round. If no change helps on games it was not taken from, nothing changes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from operator import mul

from .weights import CARD, Features, Weights

#: A change that only holds in one set has to be this much better supported than a general one.
SET_DOUBT = 4.0
#: The pulls to choose from: how large a change, in win chance per fact, is thought to be normal.
NORMAL_CHANGES = (0.002, 0.005, 0.01, 0.02, 0.04)
#: The least that a point of score may be worth in win chance. Keeps weak evidence from being blown up.
LEAST_WORTH = 0.002


@dataclass
class Evidence:
    """Sums over (facts, result) rows: everything that least squares needs to know about them."""

    rows: int = 0
    squares: float = 0.0
    with_result: Features = field(default_factory=dict)
    together: dict[str, Features] = field(default_factory=dict)

    def add(self, facts: Features, result: float) -> None:
        self.rows += 1
        self.squares += result * result
        items = [(name, value) for name, value in facts.items() if value]
        for name, value in items:
            self.with_result[name] = self.with_result.get(name, 0.0) + value * result
            row = self.together.setdefault(name, {})
            for other, other_value in items:
                row[other] = row.get(other, 0.0) + value * other_value

    def merged(self, other: Evidence) -> Evidence:
        out = Evidence(self.rows + other.rows, self.squares + other.squares)
        for part in (self, other):
            for name, value in part.with_result.items():
                out.with_result[name] = out.with_result.get(name, 0.0) + value
            for name, row in part.together.items():
                into = out.together.setdefault(name, {})
                for column, value in row.items():
                    into[column] = into.get(column, 0.0) + value
        return out

    def predicted(self, weights: Features) -> tuple[Features, float, float]:
        """For results predicted as facts x weights: their sums with each fact, the result and themselves."""
        with_facts = {
            name: sum(value * weights.get(column, 0.0) for column, value in row.items())
            for name, row in self.together.items()
        }
        with_result = sum(value * weights.get(name, 0.0) for name, value in self.with_result.items())
        with_itself = sum(value * weights.get(name, 0.0) for name, value in with_facts.items())
        return with_facts, with_result, with_itself


#: Evidence per set.
BySet = dict[str, Evidence]
#: A change of weight, by (set code or "" for general, fact).
Changes = dict[tuple[str, str], float]


@dataclass(frozen=True)
class Finding:
    """What one look at the evidence led to."""

    rows: int
    #: Win chance that one point of score stands for.
    worth: float
    #: The share of what the old weights left unexplained that the changes explain in games they were not
    #: taken from. Zero means that nothing was worth changing. Results are mostly luck, so this is small.
    explained: float
    changes: Changes


class Learner:
    """Collects evidence and moves the weights to what it supports, starting from the given weights."""

    def __init__(self, weights: Weights, *, learn_general: bool) -> None:
        self.weights = weights
        self.learn_general = learn_general
        self.start = weights.copy()
        self.halves: tuple[BySet, BySet] = ({}, {})

    def add(self, set_code: str, facts: Features, result: float, half: int) -> None:
        """`half` has to be the same for all rows that share their luck, such as those of one game."""
        self.halves[half % 2].setdefault(set_code, Evidence()).add(facts, result)

    def update(self) -> Finding:
        """Sets the weights to the starting ones plus the changes that all evidence so far supports."""
        both = {
            code: self.halves[0].get(code, Evidence()).merged(self.halves[1].get(code, Evidence()))
            for code in self.halves[0].keys() | self.halves[1].keys()
        }
        worth = self._worth(both)
        surprises = [self._surprise(part, worth) for part in (*self.halves, both)]
        unexplained = sum(s.squares for s in surprises[2].values())
        best, gain = None, 0.0
        for normal in NORMAL_CHANGES:
            explained = sum(
                explains(tested, self._changes(learned, normal))
                for learned, tested in ((surprises[0], surprises[1]), (surprises[1], surprises[0]))
            )
            if explained > gain:
                best, gain = normal, explained
        changes = self._changes(surprises[2], best) if best else {}
        self._apply(changes, worth)
        rows = sum(part.rows for part in both.values())
        return Finding(rows, worth, gain / unexplained if unexplained else 0.0, changes)

    def _believed(self, set_code: str, evidence: Evidence) -> Features:
        return {name: sum(self.start.parts(name, set_code)) for name in evidence.together}

    def _worth(self, parts: BySet) -> float:
        """How much win chance a point of score has stood for in these games."""
        agreement = spread = 0.0
        for code, evidence in parts.items():
            _, with_result, with_itself = evidence.predicted(self._believed(code, evidence))
            agreement += with_result
            spread += with_itself
        return max(LEAST_WORTH, agreement / spread) if spread else LEAST_WORTH

    def _surprise(self, parts: BySet, worth: float) -> BySet:
        """The same evidence, with the result replaced by what the starting weights do not explain of it."""
        out = {}
        for code, evidence in parts.items():
            with_facts, with_result, with_itself = evidence.predicted(self._believed(code, evidence))
            out[code] = Evidence(
                evidence.rows,
                evidence.squares - 2 * worth * with_result + worth * worth * with_itself,
                {name: value - worth * with_facts[name] for name, value in evidence.with_result.items()},
                evidence.together,
            )
        return out

    def _changes(self, parts: BySet, normal: float) -> Changes:
        """The best changes if `normal` is a normal size for one."""
        rows = sum(part.rows for part in parts.values())
        if not rows:
            return {}
        pull = sum(part.squares for part in parts.values()) / rows / normal**2
        keys = [(code, name) for code, part in parts.items() for name in part.together]
        if self.learn_general:
            shared = {name for _, name in keys if not name.startswith(CARD)}
            keys = [("", name) for name in sorted(shared)] + keys
        columns: dict[str, list[tuple[int, str, str]]] = {}
        for index, (code, name) in enumerate(keys):
            for each in [code] if code else parts:
                columns.setdefault(each, []).append((index, code, name))
        matrix = [[0.0] * (index + 1) for index in range(len(keys))]
        target = [0.0] * len(keys)
        for code, members in columns.items():
            evidence = parts[code]
            for index, _, name in members:
                target[index] += evidence.with_result.get(name, 0.0)
                row = evidence.together.get(name, {})
                for other, _, other_name in members:
                    if other <= index:
                        matrix[index][other] += row.get(other_name, 0.0)
        for index, (code, _) in enumerate(keys):
            matrix[index][index] += pull * (SET_DOUBT if code and self.learn_general else 1.0)
        return dict(zip(keys, solve(matrix, target), strict=True))

    def _apply(self, changes: Changes, worth: float) -> None:
        new = self.start.copy()
        for (code, name), change in changes.items():
            part = new.by_set.setdefault(code, {}) if code else new.general
            part[name] = part.get(name, 0.0) + change / worth
        self.weights.general, self.weights.by_set = new.general, new.by_set


def explains(parts: BySet, changes: Changes) -> float:
    """How much of the squared surprise in this evidence goes away with the changes. Can be negative."""
    total = 0.0
    for code, evidence in parts.items():
        merged = {
            name: changes.get((code, name), 0.0) + changes.get(("", name), 0.0) for name in evidence.together
        }
        _, with_result, with_itself = evidence.predicted(merged)
        total += 2 * with_result - with_itself
    return total


def solve(matrix: list[list[float]], target: list[float]) -> list[float]:
    """Solves matrix x = target for a symmetric positive definite matrix, given as its lower triangle."""
    lower: list[list[float]] = []
    halfway: list[float] = []
    for index, row in enumerate(matrix):
        new: list[float] = []
        for column in range(index):
            above = lower[column]
            new.append((row[column] - sum(map(mul, new, above))) / above[column])
        new.append(math.sqrt(row[index] - sum(map(mul, new, new))))
        lower.append(new)
        halfway.append((target[index] - sum(map(mul, new, halfway))) / new[index])
    out = [0.0] * len(matrix)
    for index in reversed(range(len(matrix))):
        out[index] = halfway[index] / lower[index][index]
        for column in range(index):
            halfway[column] -= lower[index][column] * out[index]
    return out
