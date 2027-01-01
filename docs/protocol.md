# What Python and the bridge say to each other

One JSON object per line, in UTF-8. Python writes to the bridge's standard input and reads its standard output.
Forge's own messages go to `.forge/bridge.log`. When a message changes shape, raise `PROTOCOL` in both `forge.py` and
`Main.java`.

## Requests

The bridge starts with `{"type": "ready", "protocol": 1, "forge": "2.0.16"}`. Each request then gets one `result` or
`error` (`{"type": "error", "message": ...}`).

| Request | Fields | Result |
| --- | --- | --- |
| `open_packs` | `set`, `count`, `seed` | `packs`: a list of lists of cards |
| `build_deck` | `pool` (`name`, `set`), `colors` (`"white"`, ...), `set`, `seed` | `main`: cards with a `count` |
| `play` | `seats`, `seed`, `max_turns` | see below |

A seat in `play` is `{"name", "controller": "bot" or "forge-ai", "deck": [{"name", "set", "count"}]}`. The two names
must differ. The result holds `winner` (a seat number, absent for a draw), `turns`, `reason`, `life`, `log` (Forge's
own game log, which can name hidden cards, so never show it to a bot) and `delegated` (per seat, the decisions that
Forge's AI made for the bot).

## During a game

- `{"type": "decision", "decision": {...}}` waits for `{"type": "choice", "picks": [ids]}`.
- `{"type": "notice", "seat", "text"}` says that the engine did something else than the bot chose. It needs no answer.

## Decisions

`kind`, `seat`, `prompt`, `minimum`, `maximum`, `state` and `options`. An option has `id`, `kind`, `text`, `data` and
sometimes `group`; at most one option may be picked from each group.

| Kind | Asks | Option data |
| --- | --- | --- |
| `mulligan` | keep or mulligan | `lands`, `cards`, `play_first` |
| `bottom` | cards to put back after a mulligan | `card`, `mine` |
| `priority` | pass, or play something | `card`, `text`, `cost`, `from`, *effect* |
| `target` | one target at a time | `card` (absent for players), `mine`, *effect* |
| `mode` | "choose one" | *effect* |
| `number` | X | `value`, *effect* |
| `cost`, `optional_cost` | how to pay, and extras such as kicker | *effect* |
| `confirm` | yes or no | `ability`, *effect* |
| `discard`, `sacrifice` | cards to lose | `card`, `mine`, `source` |
| `scry`, `surveil` | cards to move off the top | `card`, `mine` |
| `attack` | attackers, in groups by creature | `card`, `at_player`, `can_be_blocked_by` (ids) |
| `block` | blockers, in groups by blocker | `card`, `attacker`, `blockers_needed` |
| `draft_pick` | made in Python, not by the bridge | `card` |

*Effect* stands for `source`, `effect` (Forge's name for it, such as `DealDamage`), `harmful` (bad for whatever it
hits), and where they apply `damage`, `targets_mine` and `targets_theirs`.

## Game state

`turn`, `phase`, `my_turn`, `me`, `opponent`, `stack` and, in combat, `combat`. Both sides have `life`, `poison`,
`hand_size`, `library_size`, `battlefield`, `graveyard` and `exile`. Only `me` has `hand`, `lands_played` and
`available_mana`.

## Cards

Everywhere: `name`, `mana_cost`, `mana_value`, `colors`, `type_line`, `is_creature`, `is_land`, `is_basic`,
`keywords`, and `power` and `toughness` for creatures. In packs and decks also `set`, `rarity`, `text` and `rating`
(0 to 100, from Forge's card rankings; absent if Forge has none). In a game also `id`, `tapped`, `counters`,
`attached_to`, `token`, and `damage` and `summoning_sick` for creatures. A hidden face-down card has `face_down` and
no name.
