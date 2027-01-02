# Mtg-learning

Bots that draft and play limited Magic: The Gathering on the [Forge](https://github.com/Card-Forge/forge) rules
engine, and tell you why they chose what they chose.

This is the foundation: whole drafts and games run, two first bots draft and play, and every decision is recorded with
its reasons. The bots follow simple hand-set rules of thumb. Making them strong is the
[next step](docs/roadmap.md).

```
== Turn 12, main1 ==
[seat 1, play-linear] Choose a target for Sower of Chaos.
  Gleaming Barrier (opponent's), over Diregraf Ghoul (opponent's).
    +2.0  it hurts my opponent's side
    +0.9  the target is worth about 3
    Scores of the others: Diregraf Ghoul (opponent's) (+2.6), Axgard Cavalry (mine) (-8.0)
```

The numbers are not decoration. They are what the bot added up to make its choice.

## Try it

You need Python 3.11 or newer, a Java development kit (JDK) 17 or newer, and about 1 GB of free disk space.

```
git clone https://github.com/Jvansant122/Mtg-learning
cd Mtg-learning
python -m venv .venv
.venv/bin/pip install -e .
.venv/bin/mtgl setup
.venv/bin/mtgl run
.venv/bin/mtgl show
```

On Windows, write `.venv\Scripts\` instead of `.venv/bin/`.

- `setup` downloads Forge (310 MB) from its GitHub release into `.forge/` in this folder. A Forge that you already
  have is left alone.
- `run` drafts Foundations with eight seats, builds decks and plays a game against Forge's own AI. Add `--set EOE` for
  another set, `--seed 2` for another draft, or `--opponent handset` to let the bot play itself.
- `show` prints what the bot did and why. Add `--seat 0` for everyone's decisions.

Three more commands measure and train the bots and show what they have learned:

```
.venv/bin/mtgl evaluate play --games 40
.venv/bin/mtgl train play --set FDN EOE --games 1000
.venv/bin/mtgl weights data/weights/play.json
.venv/bin/mtgl evaluate play --games 40 --weights data/weights/play.json
```

`play` stands for the playing bot. For the drafting bot write `draft`, and count in drafts of 28 games each: `mtgl train
draft --set FDN EOE --drafts 100`. ([How they learn](docs/architecture.md#learning-from-games))

What a bot learns is kept in two parts: general Magic knowledge that every set shares, and a small part for each set.
Training on several sets at once teaches it to tell the two apart.
([How](docs/architecture.md#general-magic-and-one-set))

## Read more

- [How it fits together](docs/architecture.md)
- [The messages between Python and Java](docs/protocol.md)
- [What comes next](docs/roadmap.md)

## Licence

GPL-3.0-or-later; see [LICENSE](LICENSE). The bridge in `bridge/` extends classes of Forge, which is GPL version 3.
Forge is downloaded by `mtgl setup` and not included here. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) lists
everything this project uses and on what terms.

Mtg-learning is unofficial Fan Content permitted under the Fan Content Policy. Not approved/endorsed by Wizards.
Portions of the materials used are property of Wizards of the Coast. ©Wizards of the Coast LLC.
