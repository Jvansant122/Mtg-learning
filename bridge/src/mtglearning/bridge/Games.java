// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import forge.LobbyPlayer;
import forge.ai.LobbyPlayerAi;
import forge.game.Game;
import forge.game.GameLogEntry;
import forge.game.GameOutcome;
import forge.game.GameRules;
import forge.game.GameType;
import forge.game.Match;
import forge.game.player.Player;
import forge.game.player.RegisteredPlayer;

import java.util.ArrayList;
import java.util.EnumSet;
import java.util.List;

/** Plays single games of limited. */
final class Games {
    static final String AI_PROFILE = "Default";

    private Games() {
    }

    /**
     * Plays one game between two seats. Request: {"seats": [{"name", "controller": "bot" or "forge-ai", "deck": [...]},
     * ...], "seed", "max_turns"}. Sends decisions to the bots while it runs.
     */
    static JsonObject play(final JsonObject request, final Wire wire) {
        final int maxTurns = request.get("max_turns").getAsInt();
        final JsonArray seats = request.getAsJsonArray("seats");
        final List<RegisteredPlayer> players = new ArrayList<>();
        for (int seat = 0; seat < seats.size(); seat++) {
            final JsonObject setup = seats.get(seat).getAsJsonObject();
            final String name = setup.get("name").getAsString();
            final RegisteredPlayer player =
                    new RegisteredPlayer(Limited.deckFrom(name, setup.getAsJsonArray("deck")));
            player.setPlayer(account(setup.get("controller").getAsString(), name, seat, maxTurns, wire));
            players.add(player);
        }
        final GameRules rules = new GameRules(GameType.Draft);
        rules.setAppliedVariants(EnumSet.of(GameType.Draft));
        rules.setGamesPerMatch(1);
        // Some of Forge's AI profiles may stack their own deck while shuffling; that is off for every seat.
        rules.setAllowCheatShuffle(false);
        final Match match = new Match(rules, players, "Mtg-learning");
        Limited.seed(request);
        final Game game = match.createGame();
        game.setNoGUIUser();
        match.startGame(game);
        return result(game, players);
    }

    private static LobbyPlayer account(final String controller, final String name, final int seat, final int maxTurns,
                                       final Wire wire) {
        return switch (controller) {
            case "bot" -> new ExternalPlayer(name, wire, seat, maxTurns);
            case "forge-ai" -> {
                final LobbyPlayerAi ai = new LobbyPlayerAi(name, null);
                ai.setAiProfile(AI_PROFILE);
                yield ai;
            }
            default -> throw new IllegalArgumentException("unknown controller " + controller);
        };
    }

    private static JsonObject result(final Game game, final List<RegisteredPlayer> players) {
        final GameOutcome outcome = game.getOutcome();
        final JsonObject json = new JsonObject();
        if (!outcome.isDraw()) {
            json.addProperty("winner", players.indexOf(outcome.getWinningPlayer()));
        }
        json.addProperty("turns", outcome.getLastTurnNumber());
        json.addProperty("reason", String.valueOf(outcome.getWinCondition()));
        final JsonArray life = new JsonArray();
        for (final RegisteredPlayer registered : players) {
            for (final Player player : game.getRegisteredPlayers()) {
                if (registered.equals(player.getRegisteredPlayer())) {
                    life.add(player.getLife());
                }
            }
        }
        json.add("life", life);
        final JsonArray delegated = new JsonArray();
        for (final RegisteredPlayer registered : players) {
            final JsonObject counts = new JsonObject();
            if (registered.getPlayer() instanceof ExternalPlayer bot) {
                bot.delegated.forEach(counts::addProperty);
            }
            delegated.add(counts);
        }
        json.add("delegated", delegated);
        final JsonArray log = new JsonArray();
        final List<GameLogEntry> entries = new ArrayList<>(game.getGameLog().getAllEntries());
        entries.forEach(entry -> log.add(entry.toString()));
        json.add("log", log);
        return json;
    }
}
