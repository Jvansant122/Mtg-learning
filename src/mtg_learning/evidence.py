# SPDX-License-Identifier: GPL-3.0-or-later
"""Works out from results how far the weights should move, and no further than the results support.

Learning starts from what the bot already believes: its weights say how good each fact is. Results
then say how much better or worse things went than those beliefs predict, and the change of weights
that best explains the difference is found by least squares. These things keep that honest:

- Results are win chances and weights are points, so first comes what a point is worth. That is worked
  out for each kind of decision, because a point for an attack and a point for a mulligan are not worth
  the same.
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

#: Facts with this prefix help to explain results but are nothing a bot can choose, such as luck with lands.
#: They never get a weight.
CONTROL = "control:"
#: A change that only holds in one set has to be this much better supported than a general one.
SET_DOUBT = 4.0
NO_DOUBT = 0.01
#: The pulls to choose from: how large a change, in points per fact, is thought to be normal.
NORMAL_CHANGES = (0.25, 0.5, 1.0, 2.0, 4.0)
#: The win chance that a point is assumed to be worth until results say otherwise, and the least it can be.
USUAL_WORTH = 0.01
LEAST_WORTH = 0.001
#: With fewer rows than this, a kind of decision is thought to be about as full of luck as the others.
FEW_ROWS = 50


@dataclass(frozen=True)
class Scale:
    """What one kind of decision is like: how much hangs on a point, and how much on luck."""

    #: Win chance that one point of score stands for.
    worth: float
    #: The average squared result.
    luck: float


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

    def left_over(self, weights: Features, scale: Scale) -> Evidence:
        """What is left to explain once facts x weights is taken out of the results.

        It is on a scale on which evidence from different kinds of decision can be added up: a fact counts
        by what a point is worth there, and everything by how little luck there is in the results.
        """
        with_facts, with_result, with_itself = self.predicted(weights)
        worth, luck = scale.worth, scale.luck
        return Evidence(
            self.rows,
            (self.squares - 2 * worth * with_result + worth * worth * with_itself) / luck,
            {
                name: worth * (value - worth * with_facts[name]) / luck
                for name, value in self.with_result.items()
            },
            {
                name: {column: value * worth * worth / luck for column, value in row.items()}
                for name, row in self.together.items()
            },
        )


#: Evidence per set.
BySet = dict[str, Evidence]
#: Evidence per (set, kind of decision).
ByKind = dict[tuple[str, str], Evidence]
#: A change of weight in points, by (set code or "" for general, fact).
Changes = dict[tuple[str, str], float]


@dataclass(frozen=True)
class Finding:
    """What one look at the evidence led to."""

    rows: int
    #: By kind of decision.
    scales: dict[str, Scale]
    #: The share of what the old weights left unexplained that the changes explain in games they were not
    #: taken from. Zero means that nothing was worth changing. Results are mostly luck, so this is small.
    explained: float
    #: All changes since the starting weights.
    changes: Changes


class Learner:
    """Collects evidence and moves the weights to what it supports, starting from the given weights."""

    def __init__(self, weights: Weights, *, learn_general: bool) -> None:
        self.weights = weights
        self.learn_general = learn_general
        self.start = weights.copy()
        self.halves: tuple[ByKind, ByKind] = ({}, {})

    def add(self, set_code: str, facts: Features, result: float, half: int, kind: str = "") -> None:
        """`half` has to be the same for all rows that share their luck, such as those of one game.

        Every set needs games in both halves, or what it teaches cannot be judged.
        """
        self.halves[half % 2].setdefault((set_code, kind), Evidence()).add(facts, result)

    def update(self) -> Finding:
        """Sets the weights to the starting ones plus the changes that all evidence so far supports."""
        both = {
            key: self.halves[0].get(key, Evidence()).merged(self.halves[1].get(key, Evidence()))
            for key in sorted(self.halves[0].keys() | self.halves[1].keys())
        }
        if not both:
            return Finding(0, {}, 0.0, {})
        scales = self._scales(both)
        one, other, everything = (self._surprise(part, scales) for part in (*self.halves, both))
        best, gain = None, 0.0
        for normal in NORMAL_CHANGES:
            explained = explains(other, self._changes(one, normal)) + explains(
                one, self._changes(other, normal)
            )
            if explained > gain:
                best, gain = normal, explained
        changes = self._changes(everything, best) if best else {}
        changes = {key: change for key, change in changes.items() if not key[1].startswith(CONTROL)}
        self._apply(changes)
        unexplained = sum(s.squares for s in everything.values())
        rows = sum(part.rows for part in both.values())
        return Finding(rows, scales, gain / unexplained if unexplained else 0.0, changes)

    def _believed(self, set_code: str, evidence: Evidence) -> Features:
        return {
            name: 0.0 if name.startswith(CONTROL) else sum(self.start.parts(name, set_code))
            for name in evidence.together
        }

    def _scales(self, parts: ByKind) -> dict[str, Scale]:
        """How much win chance a point of score has stood for in these games, by kind of decision.

        With few games the answer for a kind stays close to the one for all kinds together, and that one
        to the usual worth.
        """
        sums: dict[str, list[float]] = {}
        for (code, kind), evidence in parts.items():
            _, with_result, with_itself = evidence.predicted(self._believed(code, evidence))
            of_kind = sums.setdefault(kind, [0.0] * 4)
            for index, value in enumerate((evidence.rows, evidence.squares, with_result, with_itself)):
                of_kind[index] += value
        rows, squares, agreement, spread = (sum(column) for column in zip(*sums.values(), strict=True))
        luck = squares / rows or 1.0

        def worth(agreement: float, spread: float, luck: float, guess: float) -> float:
            doubt = luck / guess**2
            return max(LEAST_WORTH, (agreement + doubt * guess) / (spread + doubt))

        overall = worth(agreement, spread, luck, USUAL_WORTH)
        scales = {}
        for kind, (rows, squares, agreement, spread) in sums.items():
            own_luck = (squares + FEW_ROWS * luck) / (rows + FEW_ROWS)
            scales[kind] = Scale(worth(agreement, spread, own_luck, overall), own_luck)
        return scales

    def _surprise(self, parts: ByKind, scales: dict[str, Scale]) -> BySet:
        """Per set, what the starting weights do not explain of the results."""
        out: BySet = {}
        for (code, kind), evidence in parts.items():
            rest = evidence.left_over(self._believed(code, evidence), scales[kind])
            out[code] = out[code].merged(rest) if code in out else rest
        return out

    def _changes(self, parts: BySet, normal: float) -> Changes:
        """The best changes if `normal` is a normal size for one."""
        keys = [(code, name) for code, part in parts.items() for name in part.together]
        if self.learn_general:
            shared = {name for _, name in keys if not name.startswith((CARD, CONTROL))}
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
        for index, (code, name) in enumerate(keys):
            doubt = (
                NO_DOUBT if name.startswith(CONTROL) else SET_DOUBT if code and self.learn_general else 1.0
            )
            matrix[index][index] += doubt / normal**2
        return dict(zip(keys, solve(matrix, target), strict=True))

    def _apply(self, changes: Changes) -> None:
        new = self.start.copy()
        for (code, name), change in changes.items():
            part = new.by_set.setdefault(code, {}) if code else new.general
            part[name] = part.get(name, 0.0) + change
        self.weights.general, self.weights.by_set = new.general, new.by_set


def explains(parts: BySet, changes: Changes) -> float:
    """How much of the squared surprise in this evidence goes away with the changes. Negative if they hurt."""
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
