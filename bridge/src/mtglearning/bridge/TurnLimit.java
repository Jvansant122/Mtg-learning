// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.common.eventbus.Subscribe;

import forge.game.Game;
import forge.game.GameEndReason;
import forge.game.event.GameEventTurnBegan;
import forge.game.player.Player;

/** Ends a game as a draw when it takes too many turns, whoever is playing. */
final class TurnLimit {
    private final Game game;
    private final int maxTurns;

    TurnLimit(final Game game, final int maxTurns) {
        this.game = game;
        this.maxTurns = maxTurns;
    }

    @Subscribe
    public void turnBegan(final GameEventTurnBegan event) {
        if (event.turnNumber() > maxTurns) {
            // Every player has to have drawn as well, or Forge counts them all as winners.
            game.getPlayers().forEach(Player::intentionalDraw);
            game.setGameOver(GameEndReason.Draw);
        }
    }
}
