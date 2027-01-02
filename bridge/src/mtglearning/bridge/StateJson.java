// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import forge.ai.ComputerUtilMana;
import forge.game.Game;
import forge.game.GameEntity;
import forge.game.card.Card;
import forge.game.combat.Combat;
import forge.game.phase.PhaseHandler;
import forge.game.player.Player;
import forge.game.spellability.SpellAbilityStackInstance;
import forge.game.zone.ZoneType;

/**
 * The game as one player may see it.
 *
 * Everything a bot learns about the game goes through this class, so this is the one place that keeps hidden cards
 * hidden: an opponent's hand and both libraries appear as counts only, and face-down cards appear as such unless the
 * viewer may look at them.
 */
final class StateJson {
    private StateJson() {
    }

    static JsonObject of(final Player viewer) {
        final Game game = viewer.getGame();
        final PhaseHandler phases = game.getPhaseHandler();
        final JsonObject json = new JsonObject();
        json.addProperty("turn", phases.getTurn());
        json.addProperty("phase", phases.getPhase() == null ? "BEFORE_GAME" : phases.getPhase().name());
        json.addProperty("my_turn", viewer.equals(phases.getPlayerTurn()));
        json.add("me", side(viewer, viewer));
        json.add("opponent", side(opponentOf(viewer), viewer));
        json.add("stack", stack(game, viewer));
        if (game.getCombat() != null) {
            json.add("combat", combat(game.getCombat(), viewer));
        }
        return json;
    }

    static Player opponentOf(final Player player) {
        return player.getOpponents().get(0);
    }

    /** The card as the viewer sees it. */
    static JsonObject card(final Card card, final Player viewer) {
        final JsonObject json = hidden(card, viewer) ? CardJson.faceDown(card)
                : card.isFaceDown() ? CardJson.ownFaceDown(card) : CardJson.ofGame(card);
        json.addProperty("id", id(card, viewer));
        final GameEntity holder = card.getEntityAttachedTo();
        if (holder instanceof Card other) {
            json.addProperty("attached_to", id(other, viewer));
        }
        return json;
    }

    static String name(final Card card, final Player viewer) {
        return card(card, viewer).get("name").getAsString();
    }

    private static boolean hidden(final Card card, final Player viewer) {
        return card.isFaceDown() && !card.getView().canFaceDownBeShownTo(viewer.getView());
    }

    /**
     * What the viewer can call this card. Forge's own number stays with a card from zone to zone, so for a hidden card
     * it could give away which one it is. Those go by when they entered their zone, as a negative number.
     */
    static int id(final Card card, final Player viewer) {
        return hidden(card, viewer) ? (int) -card.getGameTimestamp() : card.getId();
    }

    private static JsonObject side(final Player player, final Player viewer) {
        final JsonObject json = new JsonObject();
        json.addProperty("life", player.getLife());
        json.addProperty("poison", player.getPoisonCounters());
        json.addProperty("hand_size", player.getCardsIn(ZoneType.Hand).size());
        json.addProperty("library_size", player.getCardsIn(ZoneType.Library).size());
        if (player.equals(viewer)) {
            json.add("hand", zone(player, ZoneType.Hand, viewer));
            json.addProperty("lands_played", player.getLandsPlayedThisTurn());
            json.addProperty("available_mana", ComputerUtilMana.getAvailableManaEstimate(player));
        }
        json.add("battlefield", zone(player, ZoneType.Battlefield, viewer));
        json.add("graveyard", zone(player, ZoneType.Graveyard, viewer));
        json.add("exile", zone(player, ZoneType.Exile, viewer));
        return json;
    }

    private static JsonArray zone(final Player player, final ZoneType zone, final Player viewer) {
        final JsonArray cards = new JsonArray();
        for (final Card card : player.getCardsIn(zone)) {
            cards.add(card(card, viewer));
        }
        return cards;
    }

    private static JsonArray stack(final Game game, final Player viewer) {
        final JsonArray items = new JsonArray();
        for (final SpellAbilityStackInstance item : game.getStack()) {
            final JsonObject json = new JsonObject();
            json.addProperty("mine", viewer.equals(item.getActivatingPlayer()));
            final Card source = item.getSourceCard();
            json.add("card", card(source, viewer));
            if (!source.isFaceDown() && !Effects.tellsHiddenCards(item.getSpellAbility())) {
                json.addProperty("text", item.getStackDescription());
            }
            items.add(json);
        }
        return items;
    }

    private static JsonArray combat(final Combat combat, final Player viewer) {
        final JsonArray attackers = new JsonArray();
        for (final Card attacker : combat.getAttackers()) {
            final JsonObject json = new JsonObject();
            json.addProperty("id", id(attacker, viewer));
            json.addProperty("mine", viewer.equals(attacker.getController()));
            json.addProperty("at_player", combat.getDefenderByAttacker(attacker) instanceof Player);
            final JsonArray blockers = new JsonArray();
            combat.getBlockers(attacker).forEach(blocker -> blockers.add(id(blocker, viewer)));
            json.add("blocked_by", blockers);
            attackers.add(json);
        }
        return attackers;
    }
}
