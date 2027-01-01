// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import forge.ai.LobbyPlayerAi;
import forge.game.Game;
import forge.game.player.Player;

import java.util.Map;
import java.util.TreeMap;

/** The player account behind an {@link ExternalController}; Forge asks it for a new in-game player each game. */
final class ExternalPlayer extends LobbyPlayerAi {
    private final Wire wire;
    private final int seat;
    private final int maxTurns;
    /** Decisions that Forge's AI made for this seat; see {@link ExternalController}. */
    final Map<String, Integer> delegated = new TreeMap<>();

    ExternalPlayer(final String name, final Wire wire, final int seat, final int maxTurns) {
        super(name, null);
        this.wire = wire;
        this.seat = seat;
        this.maxTurns = maxTurns;
        setAiProfile(Games.AI_PROFILE);
    }

    @Override
    public Player createIngamePlayer(final Game game, final int id) {
        final Player player = new Player(getName(), game, id);
        player.setFirstController(new ExternalController(game, player, this, wire, seat, maxTurns, delegated));
        return player;
    }
}
