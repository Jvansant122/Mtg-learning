# How it fits together

```
 Python (src/mtg_learning)                     Java (bridge/)               Forge 2.0.16
 ┌───────────────────────────────┐   JSON     ┌──────────────────┐  calls  ┌─────────────┐
 │ draft.py   passes packs round │   lines    │ Main             │────────>│ boosters    │
 │ arena.py   many games         │<──────────>│ Games, Limited   │         │ deck builder│
 │ forge.py   runs the process   │  over      │ ExternalController│<───────│ rules engine│
 │ bots       answer decisions   │  stdin/out │ StateJson        │  asks   │ Forge's AI  │
 └───────────────────────────────┘            └──────────────────┘         └─────────────┘
```

Forge knows the rules and every card. The bridge runs it without a window and turns each of its questions into a
**decision**. Python holds everything that learns.

## One contract for everything

[`contract.py`](../src/mtg_learning/contract.py) is the centre of the project. A bot gets a `Decision` (what it may
see, and the legal options) and returns a `Choice` (the options it picks, and an `Explanation`). Draft picks,
mulligans, plays, targets, attacks and blocks all have this one shape, so a new bot, a new kind of decision or a new
way to train needs no changes elsewhere.

Decisions that pick several options, such as attacks, are answered one option at a time with a "stop" choice. That
keeps the number of things to score small, which matters for learning.

## Explanations are the arithmetic, not a story

Both bots are a `LinearPolicy`: each option gets named facts, each fact has a weight, and the best total wins. The
reasons you read are the largest parts of that total, taken at the moment of the pick. So an explanation can be
unwise, but it cannot be made up. Any stronger bot that replaces this one has to keep that property.

## General Magic and one set

What a bot learns is split in two ([`weights.py`](../src/mtg_learning/weights.py)):

```
score of an option = sum over its facts of (general weight + this set's weight) x value
```

The general part is shared by all sets. Each set has its own small part, which says how that set differs, and which is
the only place for knowledge about single cards. In a set the bot has never trained on, the general part works alone.

It is the same idea as splitting a value into a state part and an advantage part, and it has the same catch: the split
is not unique, because anything could be moved from one part to the other. Training settles it by asking for four
times as much evidence before it changes a set's part as before it changes the general part. So what helps everywhere
ends up in the general part, and only what really differs stays with a set. That takes training on several sets at
once. From one set alone nobody can tell general Magic from that set, so then only the set's own part moves, and the
bot cannot get worse at other sets.

Explanations keep the two apart. A reason says how much of it was learned in the set being played, and `mtgl weights
FILE` lists how far each part has moved from the hand-set weights.

## Learning from games

A game has one result and more than a hundred choices, and the result is mostly luck. Moving every choice by the result
would take a huge number of games. Three things make a small number go further:

- **Credit goes where it belongs** ([`training.py`](../src/mtg_learning/training.py)).
  The playing bot has an estimate of who is ahead, fitted to life totals, boards, hands and lands
  ([`win_chance.py`](../src/mtg_learning/win_chance.py)). A choice was good if the bot's chances rose in the next turn
  or so, and not because the game was won ten turns later. What counts is how the choice differs from what the bot
  would have done on average. Everything that happens in the same turn counts in full. When credit faded with every
  choice instead, the bot learned to do first whatever does most, such as casting a creature before playing its land.
  For the drafting bot, the eight decks of a draft all play each other, and a win is credited to the cards that the
  winner saw and the loser did not. So it learns how good cards are, and that decides its picks, its colors and which
  cards make the deck ([`deck.py`](../src/mtg_learning/deck.py)). Its rules about curve and creature count stay as they
  were set by hand.
- **The starting weights are believed until games say otherwise** ([`evidence.py`](../src/mtg_learning/evidence.py)).
  All games are added up, and least squares finds the change of weights that best explains what the old weights did not.
  A point of score is worth a different amount of win chance in an attack than in a mulligan, so that is worked out
  first.
- **Changes have to hold up.** They are pulled towards zero, and how hard is settled by testing what one half of the
  games teaches on the other half. If nothing holds up there, nothing changes.

The playing bot learns by playing itself, with a little randomness in its choices so that there is something to compare.

## Hidden information

`StateJson.java` is the only place that describes a game to a bot. An opponent's hand and both libraries are counts,
and face-down cards are shown as face-down. Numbers can leak as well: a spell that deals damage equal to the mana value
of your top card would give that card away before it is revealed, so such amounts are left out. Tests play games and look
for both.

## Who decides what

Forge asks a player dozens of kinds of questions. `ExternalController.java` passes the ones that matter most to the
bot: who goes first, mulligans, all plays, modes, targets, how to divide damage, X, extra costs, what to sacrifice,
discard or tap for a cost, attacks, blocks, scry, surveil, and optional effects. It offers only what can be paid for
and completed.

`CountedAi.java` lets Forge's AI answer the rest. Each answer is counted and reported next to the win rate, because a
bot that lets Forge decide would only look good:

| Count | What it covers |
| --- | --- |
| `choose_for_effect`, `search` | picking cards or players for an effect, such as searching a library |
| `combat_damage` | splitting damage between several blockers |
| `trigger_order` | the order of abilities that trigger together |
| `cost_cards`, `keyword_cost`, `pay_to_prevent` | other costs: cards to exile, counters to remove, "unless you pay" |
| `replacement_effect`, `free_cast`, `copied_spell` | rarer moments |
| `other_choice` | naming a color, type or card, a counter to add, piles, votes, the order of cards on a library |
| `illegal_attack`, `illegal_block` | the bot's answer broke a rule, so Forge chose instead |

Not counted: which lands to tap for mana, and a few very rare questions. Forge's AI makes those too.

## Things to know before you change something

- **Forge keeps its random numbers in one global place.** One process plays one game at a time. To go faster, run
  several processes, as `mtgl evaluate --workers` does.
- **Seeds repeat drafts exactly, but games only mostly.** Forge's AI stops thinking after a few seconds, so a busy
  computer can change its mind.
- **Forge's AI copies games and thinks on other threads.** `botDecides()` keeps those away from the bot.
- **With two players, Forge does not check whether blocks are legal.** The bridge does.
- **Long games are draws.** By default a game ends after 50 turns, counting both players' turns (`TurnLimit.java`).
- **Forge's AI plays without look-ahead here.** In Forge's own app the AI also tries out its plays with simulated
  games, and that is on by default. Here it is off, because it is much slower. So a win rate against `forge` is not a
  win rate against the opponent you know from the app. `mtgl evaluate` says so too.
