# Mtg-learning

Bots that draft and play limited Magic on the Forge engine and explain every choice. Start with
[docs/architecture.md](docs/architecture.md).

## Commands

```
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/mtgl setup            # downloads Forge (310 MB) and builds the bridge; run again after editing bridge/
.venv/bin/pytest -m "not forge" # seconds
.venv/bin/pytest -m forge       # under a minute, plays real games
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

## Rules

- **Licences.** Respect the licence of any code, data or asset you bring in. Check it first and record it in
  `THIRD_PARTY_NOTICES.md`. Never commit anything from `.forge/`: it is not ours to share.
- **Explanations are true.** Reasons come from the numbers that made the choice, never from text written afterwards.
- **Nothing hidden leaks.** Bots learn about a game only through `StateJson.java`.
- **Forge stays as released.** Extend it from `bridge/`; do not patch it.
- **No silent help.** When Forge's AI decides something for a bot, count it with `delegate(...)` (`CountedAi.java`).
- New files start with an `SPDX-License-Identifier: GPL-3.0-or-later` line.
- A feature in a bot needs a weight, a value of zero or more, and a phrase that states a fact, not whether it is good:
  training can turn the weight around.
- General knowledge and set knowledge stay apart. Nothing about one set or one card goes into the general weights.
