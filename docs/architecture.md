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

## Hidden information

`StateJson.java` is the only place that describes a game to a bot. An opponent's hand and both libraries are counts,
and face-down cards are shown as face-down. A test plays a game and looks for leaked names.

## Who decides what

`ExternalController.java` extends Forge's AI player. Questions the bot is not asked yet fall through to Forge's AI,
and each one is counted and reported next to the win rate, because a bot that lets Forge decide would only look good.
The bot decides: mulligans, all plays, modes, targets, X, extra costs, attacks, blocks, scry, surveil, discards,
sacrifices and optional effects. Forge's AI still decides:

| Count | What it covers |
| --- | --- |
| `combat_damage` | splitting damage between several blockers |
| `trigger_order` | the order of abilities that trigger together |
| `choose_for_effect`, `search` | picking cards for an effect, such as searching a library |
| `pay_to_prevent`, `keyword_cost` | paying a cost that an effect asks for |
| `replacement_effect`, `number_for_effect`, `binary_for_effect`, `repeatable_modes`, `free_cast`, `copied_spell` | rarer questions |
| `illegal_attack`, `illegal_block` | the bot's answer broke a rule, so Forge chose instead |

Not counted: which lands to tap for mana, and a few rare questions such as naming a card. Forge's AI makes those too.

## Things to know before you change something

- **Forge keeps its random numbers in one global place.** One process plays one game at a time. To go faster, run
  several processes, as `mtgl evaluate --workers` does.
- **Seeds repeat drafts exactly, but games only mostly.** Forge's AI stops thinking after a few seconds, so a busy
  computer can change its mind.
- **Forge's AI copies games and thinks on other threads.** `botDecides()` keeps those away from the bot.
- **With two players, Forge does not check whether blocks are legal.** The bridge does.
- **Long games are draws.** By default a game ends after 50 turns, counting both players' turns.
- **Forge's AI is the plain one.** Its optional look-ahead modes are off. Say so next to any win rate.
