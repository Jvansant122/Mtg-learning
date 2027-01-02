# Third-party notices

Last reviewed: 2027-01-01. The code in this repository is licensed under GPL-3.0-or-later; see [LICENSE](LICENSE).

Every dependency, dataset and piece of borrowed code belongs in this file. Check its licence before you add it.

## Used, but not included in this repository

### Forge

- https://github.com/Card-Forge/forge, release `forge-2.0.16`
- Copyright (C) the Forge Team and contributors, GNU General Public License version 3
- Source code: https://github.com/Card-Forge/forge/tree/forge-2.0.16

`mtgl setup` downloads Forge from its own GitHub release to your computer. Nothing of Forge is copied into this
repository, and Forge itself is not changed. The code in `bridge/` compiles against Forge and extends its classes
`PlayerControllerAi` and `LobbyPlayerAi`, which is why this whole repository uses a GPL licence.

Forge's download holds other things under their own terms: libraries (one of them, jUPnP, under CDDL-1.0), card
rankings, pictures and music. So do not commit or share the Forge download, a jar that contains it, or its card
rankings and card scripts.

### Java libraries

The bridge uses the copies of these that come with Forge:

- Gson 2.13.2, https://github.com/google/gson, Apache License 2.0
- Guava 33.3.1, https://github.com/google/guava, Apache License 2.0
- Apache Commons Lang 3.18.0, https://commons.apache.org/proper/commons-lang/, Apache License 2.0

### Development tools

- pytest (MIT), ruff (MIT) and setuptools (MIT), installed by you or by CI.

The Python package itself needs nothing but Python.

## Copied or adapted code

None.

## Datasets

None yet. [docs/roadmap.md](docs/roadmap.md) names one that we want to use, with its licence terms.

## Magic: The Gathering

Mtg-learning is unofficial Fan Content permitted under the Fan Content Policy. Not approved/endorsed by Wizards.
Portions of the materials used are property of Wizards of the Coast. ©Wizards of the Coast LLC.

This repository holds no card images, set symbols or logos.
