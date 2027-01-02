# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns a run record into something a person can read: what each bot did, and why."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from itertools import groupby
from textwrap import shorten
from typing import Any

Event = dict[str, Any]

#: Rules text can be long, and a list of alternatives only has to say which card is meant.
LONGEST_NAME = 70


def transcript(
    events: Iterable[Event], *, seat: int | None = None, everything: bool = False
) -> Iterator[str]:
    """Lines of text for a record. Plain passes are left out unless `everything` is set."""
    heading = None
    for event in events:
        kind = event["event"]
        if kind == "game_over":
            yield ""
            yield game_over(event)
        elif seat is not None and event.get("decision", event).get("seat") != seat:
            continue
        elif kind == "notice":
            yield f"  Note for seat {event['seat'] + 1}: {event['text']}."
        elif kind == "decision":
            if not everything and passed(event):
                continue
            decision = event["decision"]
            where = place(decision["state"])
            if where and where != heading:
                heading = where
                yield ""
                yield f"== {where} =="
            yield from explain(event)


def passed(event: Event) -> bool:
    decision, picks = event["decision"], event["choice"]["picks"]
    return decision["kind"] == "priority" and decision["options"][picks[0]]["kind"] == "pass"


def place(state: dict[str, Any]) -> str | None:
    """Where in the game a decision falls. Draft prompts already say which pick it is."""
    if "round" in state:
        return None
    if not state.get("turn"):
        return "Before the game"
    return f"Turn {state['turn']}, {state['phase'].replace('_', ' ').lower()}"


def explain(event: Event) -> Iterator[str]:
    decision, choice = event["decision"], event["choice"]
    why = choice["explanation"]
    taken = {o["text"] for o in decision["options"] if o["id"] in choice["picks"]}
    yield f"[seat {decision['seat'] + 1}, {event['bot']}] {decision['prompt']}"
    yield f"  {why['summary']}"
    for about, reasons in groupby(why["reasons"], key=lambda reason: reason["about"]):
        if len(taken) > 1 or about not in taken:
            yield f"    About {shorten(about, LONGEST_NAME)}:"
        for reason in reasons:
            yield f"    {reason['weight']:+.1f}  {reason['text']}{set_part(reason, decision['set_code'])}"
    if why["alternatives"]:
        others = ", ".join(
            f"{shorten(a['text'], LONGEST_NAME)} ({a['score']:+.1f})" for a in why["alternatives"]
        )
        yield f"    Scores of the others: {others}"


def set_part(reason: dict[str, Any], set_code: str) -> str:
    """How much of a reason was learned for this set only, unless the reason is about the set anyway."""
    if abs(reason["from_set"]) < 0.05 or reason["from_set"] == reason["weight"]:
        return ""
    general = reason["weight"] - reason["from_set"]
    return f" ({general:+.1f} in general, {reason['from_set']:+.1f} learned in {set_code})"


def game_over(event: Event) -> str:
    players = event["players"]
    life = ", ".join(f"{name} on {total}" for name, total in zip(players, event["life"], strict=True))
    won = "Nobody" if event["winner"] is None else players[event["winner"]]
    return f"{won} won on turn {event['turns']} ({life})."
