# What comes next

The bones are in place: drafts and games run, bots plug in, choices are explained, results can change the weights.
None of the bots is strong yet. In the order we expect to do them:

1. **A drafter that learned from people.** [17Lands](https://www.17lands.com/public_datasets) publishes millions of
   human draft picks. Published work that imitates them reports matching the human pick about two times in three,
   which is a far better start than hand-set weights. Before using the data, read the licence on the page itself: we
   understand it to be CC BY 4.0, which asks for credit, a link to the licence and a note of changes, also next to
   published weights. Use the bulk files only, never the live site, and add them to `THIRD_PARTY_NOTICES.md`.
   The data covers many sets, which is what the split between general and set knowledge needs: fit both parts on
   several sets, then check the general part alone on a set that was left out.
2. **Our own deck builder.** Forge builds the decks now. The drafter only swaps in cards that it has learned are better
   ([`deck.py`](../src/mtg_learning/deck.py)), and does not explain the deck yet.
3. **The remaining decisions.** Move the questions in the "Forge's AI still decides" table in
   [architecture.md](architecture.md) to the bot, the most frequent ones first.
4. **More games, more sets.** Games are what limits learning: one Forge process plays about 50 a minute. Most of
   the bot's rules are about things that are the same in every set, and only training on several sets at once can teach
   those.
5. **A stronger player.** Replace the linear policy with a small network over the same options, trained by self-play
   and measured against Forge's AI and older versions of itself. It has to keep explanations true: for example by
   reporting how much its expected result drops without the chosen option, and which facts change its mind.
6. **A place to read and ask.** Show a game or draft with the bot's thoughts beside it, and let people ask "why not
   this card?".

## Measuring honestly

- Play each pair of decks twice with the same shuffles and the players swapped (`mtgl evaluate` does).
- Report the number of games and the interval, not only the percentage.
- Report the share of decisions that Forge's AI made for the bot.
- Once a bot beats Forge's AI without look-ahead, measure it against the one with look-ahead, which is the AI that
  people meet in Forge.
- A new bot has to beat the random bot, the hand-set weights it started from, and Forge's AI, on drafts it was not
  trained on.
