# SPDX-License-Identifier: GPL-3.0-or-later
"""The first playing bot: a linear policy over simple facts about each option.

Every kind of decision has one function below that turns an option into named features. All feature
values are zero or positive, and the sign lives in the weight, so the phrases that explain a choice
stay true after training moves the weights. The starting weights are hand-set to play sensible,
unexciting Magic: hit land drops, use mana, attack when it is safe, and do not block badly.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

from .contract import Decision, Option
from .policy import LinearPolicy
from .weights import CARD, Features, Weights

Card = dict[str, Any]

#: Lands a limited deck wants to reach. Above this, an extra land is spare.
ENOUGH_LANDS = 6

CARDS = {"Draw", "Dig", "DigUntil", "Scry", "Surveil"}
GROWTH = {"PutCounter", "PutCounterAll", "Token", "Animate", "CopyPermanent", "SetState"}
TRICKS = {"Pump", "PumpAll", "Regenerate"}
LOSES_LIFE = {"DealDamage", "LoseLife"}

WEIGHTS = {
    # Opening hand. Mulliganing scores 0, so keeping has to earn more than that.
    "good_lands": 2.5,
    "missing_lands": -2.0,
    "too_many_lands": -2.0,
    "early_plays": 0.3,
    "small_hand": 1.0,
    "goes_first": 1.0,
    # Cards to let go of: bottoming, discarding, scrying away, sacrificing.
    "spare_land": 3.0,
    "needed_land": -3.0,
    "too_expensive": 0.5,
    "card_worth": -0.3,
    "their_card_worth": 0.3,
    # Playing things. Passing scores 0.
    "land_drop": 6.0,
    "creature": 2.5,
    "other_permanent": 1.0,
    "mana_used": 1.0,
    "ability_cost": -1.2,
    "gives_up_card": -3.0,
    "uses_itself_up": -0.5,
    "removal": 2.0,
    "only_scratches": -1.5,
    "sweeper": 1.5,
    "even_sweeper": -3.0,
    "cards": 1.5,
    "finds_land": 3.0,
    "growth": 1.5,
    "strengthens": 3.0,
    "gain_life": 0.5,
    "counter_theirs": 3.0,
    "trick_in_combat": 1.5,
    "trick_before_attack": 0.5,
    "trick_before_blocks": -2.0,
    "trick_outside_combat": -4.0,
    "hits_nothing": -6.0,
    "only_hits_me": -8.0,
    "only_helps_them": -8.0,
    "small_x": -4.0,
    "before_main": -4.0,
    # Choices while playing something.
    "hurts_them": 2.0,
    "hurts_me": -8.0,
    "helps_me": 2.0,
    "helps_them": -8.0,
    "target_worth": 0.3,
    "kills_target": 2.0,
    "wins_game": 20.0,
    "hits_face": 0.5,
    "bigger_number": 2.0,
    "bigger_share": 1.5,
    "left_over": 0.5,
    "pays_extra": 1.5,
    "say_yes": 1.0,
    # Attacking. Staying home scores 0.
    "attack_safe": 2.0,
    "attack_trade": 0.5,
    "attack_loses_creature": -3.5,
    "attack_gang_block": -0.8,
    "attack_damage": 2.0,
    "attack_wins_game": 8.0,
    "attack_leaves_me_open": -5.0,
    # Blocking. Not blocking scores 0.
    "block_kills_and_lives": 3.5,
    "block_trades": 1.0,
    "block_trade_value": 0.4,
    "block_holds_off": 2.0,
    "block_loses_creature": -3.0,
    "block_saves_life": 1.5,
    "block_saves_game": 8.0,
    "block_already_covered": -3.0,
    "block_needs_partner": -10.0,
    "block_completes_team": 10.0,
}

PHRASES = {
    "good_lands": "the hand has a workable number of lands",
    "missing_lands": "the hand is {value:g} short on lands",
    "too_many_lands": "the hand has {value:g} lands too many",
    "early_plays": "I can cast {value:g} of these cards early",
    "small_hand": "another mulligan would leave me with even fewer cards",
    "goes_first": "going first puts me a turn ahead",
    "spare_land": "I have enough lands",
    "needed_land": "I still need lands",
    "too_expensive": "it costs {value:g} more mana than I have lands for",
    "card_worth": "it is worth about {value:g} to me",
    "their_card_worth": "it is worth about {value:g} to my opponent",
    "land_drop": "playing a land each turn lets me cast more",
    "creature": "it adds a creature to my board",
    "other_permanent": "it stays on the battlefield",
    "mana_used": "it uses {value:.0%} of my available mana",
    "ability_cost": "using an ability costs resources",
    "gives_up_card": "it makes me sacrifice or discard something",
    "uses_itself_up": "it can only be used once",
    "removal": "it can hit something on my opponent's side",
    "only_scratches": "its damage is not enough to kill anything right now",
    "sweeper": "it hits more on my opponent's side than on mine",
    "even_sweeper": "it hits at least as much on my side as on my opponent's",
    "cards": "it finds me more cards",
    "finds_land": "it gets me another land",
    "growth": "it grows my board",
    "strengthens": "it makes one of my creatures stronger",
    "gain_life": "it gains life",
    "counter_theirs": "it stops what my opponent is casting",
    "trick_in_combat": "it can change this combat",
    "trick_before_attack": "I can still attack with it this turn",
    "trick_before_blocks": "it is a trick, and the blocks are not known yet",
    "trick_outside_combat": "it is a trick, and there is no combat right now",
    "hits_nothing": "there is nothing for it to hit right now",
    "only_hits_me": "it could only hurt my own side right now",
    "only_helps_them": "it could only help my opponent right now",
    "small_x": "X would be less than 3",
    "before_main": "my main phase is still to come",
    "hurts_them": "it hurts my opponent's side",
    "hurts_me": "it would hurt my own side",
    "helps_me": "it helps my own side",
    "helps_them": "it would help my opponent's side",
    "target_worth": "the target is worth about {value:g}",
    "kills_target": "the damage is enough to kill it",
    "wins_game": "it is enough damage to win the game",
    "hits_face": "it lowers my opponent's life",
    "bigger_number": "a bigger number does more",
    "bigger_share": "it gets {value:.0%} of what there is to give",
    "left_over": "that leaves {value:g} for something else",
    "pays_extra": "I can pay for the extra effect",
    "say_yes": "it is an optional effect of my own",
    "attack_safe": "no single blocker can kill the attacker",
    "attack_trade": "a block would at worst trade creatures",
    "attack_loses_creature": "a blocker could kill it and live",
    "attack_gang_block": "two blockers together could kill it",
    "attack_damage": "unblocked, it takes {value:.0%} of my opponent's life",
    "attack_wins_game": "attacking with everything gets enough damage past the blockers to win",
    "attack_leaves_me_open": "without it at home, the attack back could kill me",
    "block_kills_and_lives": "the blocker kills the attacker and lives",
    "block_trades": "the blocker and the attacker both die",
    "block_trade_value": "the attacker is worth {value:g} more than the blocker",
    "block_holds_off": "the blocker survives",
    "block_loses_creature": "the blocker dies without killing the attacker",
    "block_saves_life": "it stops {value:.0%} of my life in damage",
    "block_saves_game": "I have to block to live through this turn, and this block makes that possible",
    "block_already_covered": "that attacker is already blocked",
    "block_needs_partner": "one blocker is not allowed to block it alone, and I have no second",
    "block_completes_team": "that attacker needs more than one blocker",
}


# ---- Facts about cards ----


def has(card: Card, keyword: str) -> bool:
    return any(k.lower().startswith(keyword.lower()) for k in card.get("keywords", []))


def worth(card: Card) -> float:
    """A rough value for any card: about its mana value, and about its body for creatures."""
    if card.get("is_land"):
        return 1.0
    if not card.get("is_creature"):
        return float(card.get("mana_value", 0)) + 1
    body = (max(0, card.get("power", 0)) + max(0, card.get("toughness", 0))) / 2
    abilities = 0.5 * len(card.get("keywords", []))
    return round((body + card.get("mana_value", 0)) / 2 + abilities + (0 if card.get("token") else 0.5), 1)


def fight(one: Card, other: Card) -> tuple[bool, bool]:
    """Who dies in combat between two creatures, without tricks: (first dies, second dies)."""
    hurt = [one.get("damage", 0), other.get("damage", 0)]
    dead = [False, False]
    for quick in (True, False):
        fallen = list(dead)
        for hitter, victim, struck in ((one, other, 1), (other, one, 0)):
            strikes = (
                has(hitter, "Double Strike") or has(hitter, "First Strike")
                if quick
                else has(hitter, "Double Strike") or not has(hitter, "First Strike")
            )
            amount = max(0, hitter.get("power", 0))
            if not strikes or not amount or dead[1 - struck]:
                continue
            hurt[struck] += amount
            deadly = has(hitter, "Deathtouch") or hurt[struck] >= victim.get("toughness", 0)
            fallen[struck] = deadly and not has(victim, "Indestructible")
        dead = fallen
    return dead[0], dead[1]


def combat_damage(attacker: Card) -> int:
    """What an attacker deals if nothing blocks it."""
    return max(0, attacker.get("power", 0)) * (2 if has(attacker, "Double Strike") else 1)


def soaked_up(attacker: Card, blockers: list[Card]) -> int:
    """How much of that damage these blockers keep away from the player."""
    if not blockers:
        return 0
    if not has(attacker, "Trample"):
        return combat_damage(attacker)
    needed = (1 if has(attacker, "Deathtouch") else b["toughness"] - b.get("damage", 0) for b in blockers)
    return min(combat_damage(attacker), sum(max(0, n) for n in needed))


def creatures(cards: Iterable[Card]) -> list[Card]:
    return [c for c in cards if c.get("is_creature")]


# ---- One function per kind of decision ----


def mulligan(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    if option.kind != "keep":
        return {}
    hand = decision.state["me"]["hand"]
    lands = option.data["lands"]
    out: Features = {}
    if 2 <= lands <= 5:
        out["good_lands"] = 1.0
    elif lands < 2:
        out["missing_lands"] = 2.0 - lands
    else:
        out["too_many_lands"] = lands - 5.0
    out["early_plays"] = float(min(3, sum(1 for c in hand if not c["is_land"] and c["mana_value"] <= 3)))
    out["small_hand"] = float(7 - len(hand))
    return out


def let_go(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    """For choices where the picked card is lost: how little I would miss it."""
    card = option.card
    if not option.data.get("mine", True):
        return {"their_card_worth": worth(card)}
    me = decision.state["me"]
    in_play = sum(1 for c in me["battlefield"] if c.get("is_land"))
    still_in_hand = [c for c in me["hand"] if c.get("is_land")]
    gone = sum(1 for i in picked if decision.option(i).card.get("is_land"))
    if card.get("is_land"):
        spare = in_play + len(still_in_hand) - gone > ENOUGH_LANDS
        return {"spare_land": 1.0} if spare else {"needed_land": 1.0}
    short = max(0, card.get("mana_value", 0) - in_play - len(still_in_hand))
    return {"card_worth": worth(card)} | ({"too_expensive": float(short)} if short else {})


def sacrifice(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    return {"card_worth" if option.data.get("mine", True) else "their_card_worth": worth(option.card)}


def effect(decision: Decision, option: Option) -> Features:
    """What an ability would do for me at this moment."""
    data, state = option.data, decision.state
    kind, harmful, targeted = data.get("effect", ""), data.get("harmful", False), "targets_mine" in data
    # Without targets, `hits` says what it affects. If neither is there, nobody can tell yet.
    mine = data.get("targets_mine", data.get("hits_mine"))
    theirs = data.get("targets_theirs", data.get("hits_theirs"))
    if harmful:
        if mine is None or theirs is None:
            return {}
        if kind == "Counter" and theirs:
            return {"counter_theirs": 1.0}
        if targeted and theirs:
            again = option.kind == "activate" and not gives_up(decision, option)
            return {"removal" if again or not scratches(decision, option) else "only_scratches": 1.0}
        if theirs > mine:
            return {"sweeper" if kind.endswith("All") else "removal": 1.0}
        if theirs:
            return {"even_sweeper": 1.0}
        if not mine:
            return {"hits_nothing": 1.0}
        # "Mill three cards" and "sacrifice this" are a step on the way to something else.
        return {"only_hits_me": 1.0} if targeted or kind.endswith("All") else {}
    if mine == 0 and theirs:
        return {"only_helps_them": 1.0}
    if data.get("finds_land"):
        return {"finds_land": 1.0}
    if kind in CARDS:
        return {"cards": 1.0}
    if kind in GROWTH:
        return {"growth": 1.0}
    if kind == "Attach":
        # Moving equipment from one creature to another gains nothing.
        return {} if "attached_to" in option.card else {"strengthens": 1.0}
    if kind == "GainLife":
        return {"gain_life": 1.0}
    if kind in TRICKS:
        return {trick_timing(state, option.card): 1.0}
    return {}


def scratches(decision: Decision, option: Option) -> bool:
    """Whether this is damage that kills nothing on the other side, neither a creature nor the player."""
    damage = option.data.get("damage", 0)
    if not damage or option.data.get("effect") != "DealDamage":
        return False
    opponent = decision.state["opponent"]
    return damage < opponent["life"] and not any(
        "Planeswalker" in c.get("type_line", "") or dies_from(damage, c) for c in opponent["battlefield"]
    )


def trick_timing(state: dict[str, Any], card: Card) -> str:
    """How good the moment is for an effect that only lasts this turn."""
    if state.get("combat"):
        blocked = state["phase"] == "COMBAT_DECLARE_BLOCKERS"
        return "trick_in_combat" if blocked else "trick_before_blocks"
    slow = "Sorcery" in card.get("type_line", "")
    can_attack = any(
        not c.get("tapped") and not c.get("summoning_sick") for c in creatures(state["me"]["battlefield"])
    )
    if slow and can_attack and state["my_turn"] and state["phase"] == "MAIN1":
        return "trick_before_attack"
    return "trick_outside_combat"


def gives_up(decision: Decision, option: Option) -> Features:
    """The price besides mana. Something like a potion is made to be used up; a creature is not."""
    cost = option.data.get("cost", "")
    if "discard" in cost.lower():
        return {"gives_up_card": 1.0}
    sacrificed = re.search(r"sacrifice (?:an? )?([^,]+)", cost, re.IGNORECASE)
    if not sacrificed:
        return {}
    name = option.card.get("name") if sacrificed[1] == "CARDNAME" else sacrificed[1]
    mine = decision.state["me"]["battlefield"]
    used_up = any(c["name"] == name and not c.get("is_creature") for c in mine)
    return {"uses_itself_up" if used_up else "gives_up_card": 1.0}


def priority(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    if option.kind == "pass":
        return {}
    if option.kind == "land":
        return {"land_drop": 1.0}
    state, card = decision.state, option.card
    out = effect(decision, option)
    if state["my_turn"] and state["phase"] in {"UPKEEP", "DRAW"}:
        out["before_main"] = 1.0
    out |= gives_up(decision, option)
    if option.kind == "activate":
        out["ability_cost"] = 1.0
        return out
    if "name" in card:
        out[CARD + card["name"]] = 1.0
    available = max(1, state["me"].get("available_mana", 1))
    mana = option.data.get("mana", card.get("mana_value", 0))
    if "X" not in card.get("mana_cost", ""):
        out["mana_used"] = round(min(1.0, mana / available), 2)
    elif available - mana < 3:
        out["small_x"] = 1.0
    if card.get("is_creature"):
        out["creature"] = 1.0
    elif not any(t in card.get("type_line", "") for t in ("Instant", "Sorcery")):
        out["other_permanent"] = 1.0
    return out


def target(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    data, card = option.data, option.card
    harmful, mine = data.get("harmful", False), data["mine"]
    if harmful and mine:
        return {"hurts_me": 1.0}
    if not harmful and not mine:
        return {"helps_them": 1.0}
    out: Features = {"hurts_them" if harmful else "helps_me": 1.0}
    if card:
        out["target_worth"] = worth(card)
    elif harmful and data.get("effect") in LOSES_LIFE:
        out["hits_face"] = 1.0
    return out | lethal(decision, option)


def lethal(decision: Decision, option: Option) -> Features:
    """Whether the damage takes out what it hits."""
    card, damage = option.card, option.data.get("damage", 0)
    if not damage:
        return {}
    if not card:
        return {"wins_game": 1.0} if damage >= decision.state["opponent"]["life"] else {}
    return {"kills_target": 1.0} if dies_from(damage, card) else {}


def dies_from(damage: int, card: Card) -> bool:
    enough = damage >= card.get("toughness", 0) - card.get("damage", 0)
    return bool(card.get("is_creature")) and enough and not has(card, "Indestructible")


def share(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    """How much of divided damage, or of counters, one target gets. What is enough is better than more."""
    value, left = option.data["value"], option.data["left"]
    enough = lethal(decision, option) if option.data.get("harmful") else {}
    if not enough:
        return {"bigger_share": round(value / left, 2)}
    return enough | ({"left_over": float(left - value)} if left > value else {})


def mode(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    return effect(decision, option)


def number(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    most = max(o.data["value"] for o in decision.options)
    return {"bigger_number": round(option.data["value"] / most, 2)} if most else {}


def optional_cost(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    return {"pays_extra": 1.0} | gives_up(decision, option)


def play_or_draw(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    return {"goes_first": 1.0} if option.kind == "play" else {}


def confirm(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    if option.kind != "yes":
        return {}
    harmful, mine, theirs = (option.data.get(k, 0) for k in ("harmful", "targets_mine", "targets_theirs"))
    out: Features = {"say_yes": 1.0}
    if harmful and mine and not theirs:
        out["only_hits_me"] = 1.0
    elif not harmful and theirs and not mine:
        out["only_helps_them"] = 1.0
    return out


def attack(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    me, opponent = decision.state["me"], decision.state["opponent"]
    card = option.card
    blockers = [c for c in opponent["battlefield"] if c.get("id") in option.data["can_be_blocked_by"]]
    results = [fight(card, blocker) for blocker in blockers]
    out: Features = {}
    if any(dies and not takes for dies, takes in results):
        out["attack_loses_creature"] = 1.0
    elif any(dies for dies, _ in results):
        out["attack_trade"] = 1.0
    else:
        out["attack_safe"] = 1.0
        strongest_two = sum(sorted((max(0, b["power"]) for b in blockers), reverse=True)[:2])
        if strongest_two >= card["toughness"] - card["damage"] and not has(card, "Indestructible"):
            out["attack_gang_block"] = 1.0
    if option.data.get("at_player", True):
        out["attack_damage"] = round(min(1.0, combat_damage(card) / max(1, opponent["life"])), 2)

    # If everyone attacks, each possible blocker stops at most one attacker: the strongest ones.
    able = {o.card["id"]: o for o in decision.options if o.data.get("at_player", True)}
    free = sorted((combat_damage(o.card) for o in able.values() if o.data["can_be_blocked_by"]), reverse=True)
    evasive = sum(combat_damage(o.card) for o in able.values() if not o.data["can_be_blocked_by"])
    all_blockers = {i for o in able.values() for i in o.data["can_be_blocked_by"]}
    if evasive + sum(free[len(all_blockers) :]) >= opponent["life"]:
        out["attack_wins_game"] = 1.0
    elif not has(card, "Vigilance"):
        away = {decision.option(i).card["id"] for i in picked} | {card["id"]}
        home = [c for c in creatures(me["battlefield"]) if c["id"] not in away and not c.get("tapped")]
        threats = sorted((combat_damage(c) for c in creatures(opponent["battlefield"])), reverse=True)
        if sum(threats[len(home) :]) >= me["life"]:
            out["attack_leaves_me_open"] = 1.0
    return out


def block(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    me, state = decision.state["me"], decision.state
    blocker, attacker = option.card, option.data["attacker"]
    chosen = [decision.option(i) for i in picked]
    team = [o for o in chosen if o.data["attacker"]["id"] == attacker["id"]]
    needed = option.data.get("blockers_needed", 1)
    if team and len(team) < needed:
        return {"block_completes_team": 1.0}
    if team:
        return {"block_already_covered": 1.0}

    out: Features = {}
    busy = {o.card["id"] for o in chosen} | {blocker["id"]}
    partners = {
        o.card["id"]
        for o in decision.options
        if o.data["attacker"]["id"] == attacker["id"] and o.card["id"] not in busy
    }
    if 1 + len(partners) < needed:
        return {"block_needs_partner": 1.0}
    blocker_dies, attacker_dies = fight(blocker, attacker)
    if attacker_dies and not blocker_dies:
        out["block_kills_and_lives"] = 1.0
    elif attacker_dies:
        out["block_trades"] = 1.0
        out["block_trade_value"] = max(0.0, round(worth(attacker) - worth(blocker), 1))
    elif not blocker_dies:
        out["block_holds_off"] = 1.0
    else:
        out["block_loses_creature"] = 1.0
    aimed_at_me = {c["id"] for c in state.get("combat", []) if not c["mine"] and c.get("at_player", True)}
    if attacker["id"] not in aimed_at_me:
        return out
    stopped = soaked_up(attacker, [blocker])
    out["block_saves_life"] = round(min(1.0, stopped / max(1, me["life"])), 2)
    still_coming = {}
    for card in state["opponent"]["battlefield"]:
        if card["id"] in aimed_at_me:
            in_the_way = [o.card for o in chosen if o.data["attacker"]["id"] == card["id"]]
            still_coming[card["id"]] = combat_damage(card) - soaked_up(card, in_the_way)
    incoming = sum(still_coming.values())
    # At best, each creature that is still free stops one of the other attackers it can block.
    others = [
        o for o in decision.options if o.card["id"] not in busy and o.data["attacker"]["id"] != attacker["id"]
    ]
    stoppable = {o.data["attacker"]["id"] for o in others} & aimed_at_me
    free = len({o.card["id"] for o in others})
    best_case = sum(sorted((still_coming[i] for i in stoppable), reverse=True)[:free])
    if incoming >= me["life"] > incoming - stopped - best_case:
        out["block_saves_game"] = 1.0
    return out


FEATURES: dict[str, Callable[[Decision, Option, tuple[int, ...]], Features]] = {
    "play_or_draw": play_or_draw,
    "mulligan": mulligan,
    "bottom": let_go,
    "discard": let_go,
    "scry": let_go,
    "surveil": let_go,
    "sacrifice": sacrifice,
    "tap": sacrifice,
    "priority": priority,
    "target": target,
    "mode": mode,
    "number": number,
    "share": share,
    "optional_cost": optional_cost,
    "confirm": confirm,
    "attack": attack,
    "block": block,
}


def features(decision: Decision, option: Option, picked: tuple[int, ...]) -> Features:
    """Named facts about an option. A kind without a function gets none, and the bot says so."""
    of_kind = FEATURES.get(decision.kind)
    return of_kind(decision, option, picked) if of_kind else {}


def play_bot(
    weights: Weights | None = None,
    *,
    name: str = "play-linear",
    temperature: float = 0.0,
    seed: int | None = None,
) -> LinearPolicy:
    """The playing bot, with the hand-set weights unless it is given others."""
    weights = weights or Weights(WEIGHTS)
    return LinearPolicy(name, features, weights, PHRASES, temperature=temperature, seed=seed)
