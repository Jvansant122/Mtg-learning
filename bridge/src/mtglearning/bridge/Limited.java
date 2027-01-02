// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import forge.StaticData;
import forge.card.ColorSet;
import forge.deck.CardPool;
import forge.deck.Deck;
import forge.gamemodes.limited.LimitedDeckBuilder;
import forge.item.PaperCard;
import forge.item.SealedTemplate;
import forge.item.generation.UnOpenedProduct;
import forge.util.MyRandom;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Random;

/** Boosters and decks. Passing packs around the table is done on the Python side. */
final class Limited {
    private Limited() {
    }

    /** Opens `count` boosters of one set: {"set", "count", "seed"} to {"packs": [[card, ...], ...]}. */
    static JsonObject openPacks(final JsonObject request) {
        final String set = request.get("set").getAsString();
        final SealedTemplate booster = StaticData.instance().getBoosters().get(set);
        if (booster == null) {
            throw new IllegalArgumentException("Forge has no booster for set " + set);
        }
        seed(request);
        final JsonArray packs = new JsonArray();
        for (int i = 0; i < request.get("count").getAsInt(); i++) {
            final JsonArray pack = new JsonArray();
            for (final PaperCard card : new UnOpenedProduct(booster).get()) {
                pack.add(CardJson.ofPaper(card));
            }
            packs.add(pack);
        }
        final JsonObject result = new JsonObject();
        result.add("packs", packs);
        return result;
    }

    /**
     * Lets Forge build a 40-card deck from a pool: {"pool": [{"name", "set"}], "colors": ["W", "U"], "set", "seed"} to
     * {"main": [{"name", "set", "count", ...}]}. Basic lands come from `set`.
     */
    static JsonObject buildDeck(final JsonObject request) {
        seed(request);
        final List<PaperCard> pool = new ArrayList<>();
        for (final JsonElement card : request.getAsJsonArray("pool")) {
            pool.add(find(card.getAsJsonObject()));
        }
        final List<String> colors = new ArrayList<>();
        request.getAsJsonArray("colors").forEach(color -> colors.add(color.getAsString()));
        final LimitedDeckBuilder builder = new LimitedDeckBuilder(pool);
        builder.setColors(ColorSet.fromNames(colors));
        final Deck deck = builder.buildDeck(request.get("set").getAsString());
        final JsonArray main = new JsonArray();
        for (final Map.Entry<PaperCard, Integer> entry : deck.getMain()) {
            final JsonObject line = CardJson.ofPaper(entry.getKey());
            line.addProperty("count", entry.getValue());
            main.add(line);
        }
        final JsonObject result = new JsonObject();
        result.add("main", main);
        return result;
    }

    /** Reads a deck in the shape that {@link #buildDeck} returns. */
    static Deck deckFrom(final String name, final JsonArray main) {
        final Deck deck = new Deck(name);
        final CardPool cards = deck.getMain();
        for (final JsonElement element : main) {
            final JsonObject line = element.getAsJsonObject();
            cards.add(find(line), line.get("count").getAsInt());
        }
        return deck;
    }

    static void seed(final JsonObject request) {
        MyRandom.setRandom(new Random(request.get("seed").getAsLong()));
    }

    private static PaperCard find(final JsonObject card) {
        final String name = card.get("name").getAsString();
        final PaperCard found = card.has("set")
                ? StaticData.instance().getCommonCards().getCard(name, card.get("set").getAsString())
                : StaticData.instance().getCommonCards().getCard(name);
        if (found == null) {
            throw new IllegalArgumentException("Forge does not know the card " + name);
        }
        return found;
    }
}
