// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.common.collect.Multiset;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import forge.card.CardRules;
import forge.card.CardStateName;
import forge.card.CardTypeView;
import forge.card.ColorSet;
import forge.card.MagicColor;
import forge.card.mana.ManaCost;
import forge.game.card.Card;
import forge.game.card.CardState;
import forge.game.card.CounterType;
import forge.game.keyword.KeywordInterface;
import forge.gamemodes.limited.DraftRankCache;
import forge.item.PaperCard;

/** Turns Forge cards into the card JSON described in docs/protocol.md. */
final class CardJson {
    private CardJson() {
    }

    /** A card outside a game: in a booster, a draft pool or a deck list. */
    static JsonObject ofPaper(final PaperCard card) {
        final CardRules rules = card.getRules();
        final JsonObject json = new JsonObject();
        json.addProperty("name", card.getName());
        json.addProperty("set", card.getEdition());
        json.addProperty("rarity", card.getRarity().name());
        describe(json, rules.getManaCost(), rules.getColor(), rules.getType());
        if (rules.getType().isCreature()) {
            json.addProperty("power", rules.getIntPower());
            json.addProperty("toughness", rules.getIntToughness());
        }
        final JsonArray keywords = new JsonArray();
        rules.getMainPart().getKeywords().forEach(keywords::add);
        json.add("keywords", keywords);
        json.addProperty("text", rules.getOracleText());
        // Forge ranks each card between 0 (best) and 1 (worst); we turn that into 0 (worst) to 100 (best).
        final Double rank = DraftRankCache.getRanking(card.getName(), card.getEdition());
        if (rank != null) {
            json.addProperty("rating", Math.round(1000 * (1 - rank)) / 10.0);
        }
        return json;
    }

    /** A card in a game that the viewer is allowed to see. Callers check that; see {@link StateJson}. */
    static JsonObject ofGame(final Card card) {
        final JsonObject json = new JsonObject();
        json.addProperty("name", card.getName());
        describe(json, card.getManaCost(), card.getColor(), card.getType());
        if (card.isCreature()) {
            json.addProperty("power", card.getNetPower());
            json.addProperty("toughness", card.getNetToughness());
            json.addProperty("damage", card.getDamage());
            json.addProperty("summoning_sick", card.isSick());
        }
        final JsonArray keywords = new JsonArray();
        for (final KeywordInterface keyword : card.getKeywords()) {
            keywords.add(keyword.getOriginal());
        }
        json.add("keywords", keywords);
        json.addProperty("tapped", card.isTapped());
        if (card.isToken()) {
            json.addProperty("token", true);
        }
        final JsonObject counters = new JsonObject();
        for (final Multiset.Entry<CounterType> counter : card.getCounters().entrySet()) {
            counters.addProperty(counter.getElement().getName(), counter.getCount());
        }
        if (!counters.isEmpty()) {
            json.add("counters", counters);
        }
        return json;
    }

    /** Describes one face of a card, such as the half of an Adventure that is being cast. */
    static void setFace(final JsonObject json, final CardState face) {
        json.addProperty("name", face.getName());
        describe(json, face.getManaCost(), face.getColor(), face.getType());
        if (face.getType().isCreature()) {
            json.addProperty("power", face.getBasePower());
            json.addProperty("toughness", face.getBaseToughness());
        } else {
            json.remove("power");
            json.remove("toughness");
        }
    }

    /** A face-down card that the viewer may look at: what it really is, and in play the body it has for now. */
    static JsonObject ownFaceDown(final Card card) {
        final JsonObject json = ofGame(card);
        final CardState face = card.getState(CardStateName.Original);
        if (card.isInPlay()) {
            json.addProperty("name", face.getName());
            describe(json, face.getManaCost(), card.getColor(), card.getType());
        } else {
            setFace(json, face);
        }
        json.addProperty("face_down", true);
        return json;
    }

    /** What anyone can tell about a face-down card: that it is there. */
    static JsonObject faceDown(final Card card) {
        final JsonObject json = new JsonObject();
        json.addProperty("name", "face-down card");
        json.addProperty("face_down", true);
        json.add("keywords", new JsonArray());
        if (card.isCreature() && card.isInPlay()) {
            describe(json, ManaCost.NO_COST, ColorSet.C, card.getType());
            json.addProperty("power", card.getNetPower());
            json.addProperty("toughness", card.getNetToughness());
            json.addProperty("damage", card.getDamage());
            json.addProperty("tapped", card.isTapped());
            json.addProperty("summoning_sick", card.isSick());
        }
        return json;
    }

    private static void describe(final JsonObject json, final ManaCost cost, final ColorSet color,
                                 final CardTypeView type) {
        json.addProperty("mana_cost", cost.isNoCost() ? "" : cost.getSimpleString());
        json.addProperty("mana_value", cost.isNoCost() ? 0 : cost.getCMC());
        final JsonArray colors = new JsonArray();
        for (final byte one : MagicColor.WUBRG) {
            if (color.hasAnyColor(one)) {
                colors.add(MagicColor.toShortString(one));
            }
        }
        json.add("colors", colors);
        json.addProperty("type_line", type.toString());
        json.addProperty("is_creature", type.isCreature());
        json.addProperty("is_land", type.isLand());
        json.addProperty("is_basic", type.isBasicLand());
    }
}
