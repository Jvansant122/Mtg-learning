# SPDX-License-Identifier: GPL-3.0-or-later
"""Stands in for the Java bridge: speaks the protocol of docs/protocol.md without Forge."""

import json
import sys
import time


def send(kind, **fields):
    print(json.dumps({"type": kind, **fields}), flush=True)


def ask(minimum=1, maximum=1):
    options = [
        {"id": 0, "kind": "pass", "text": "Pass", "data": {}},
        {"id": 1, "kind": "cast", "text": "Cast Bear", "data": {"cost": "G", "card": {"mana_value": 1}}},
    ]
    state = {
        "turn": 1,
        "phase": "MAIN1",
        "my_turn": True,
        "me": {"life": 20, "hand": [], "battlefield": [], "available_mana": 1},
        "opponent": {"life": 20, "battlefield": []},
    }
    decision = {"kind": "priority", "seat": 0, "prompt": "What do you want to do?", "options": options}
    send("decision", decision=decision | {"minimum": minimum, "maximum": maximum, "state": state})
    return json.loads(sys.stdin.readline())["picks"]


send("ready", protocol=int(sys.argv[1]), forge="fake")
for line in sys.stdin:
    request = json.loads(line)
    if request["type"] == "open_packs":
        send("error", message="Forge has no booster for set " + request["set"])
    elif request["type"] == "build_deck":
        time.sleep(60)
    elif request["max_turns"] == 0:
        sys.exit(3)
    else:
        picks = ask()
        send("notice", seat=0, text="something was overruled")
        send(
            "result",
            winner=picks[0],
            turns=7,
            reason="test",
            life=[20, 0],
            log=["a line"],
            delegated=[{"search": 2}, {}],
        )
