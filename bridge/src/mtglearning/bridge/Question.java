// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import forge.game.player.Player;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.function.Consumer;

/** One decision on its way to a bot: legal options, each tied to the Forge object it stands for. */
final class Question<T> {
    private final Wire wire;
    private final Player player;
    private final int seat;
    private final String kind;
    private final String prompt;
    private final List<T> meanings = new ArrayList<>();
    private final List<String> groups = new ArrayList<>();
    private final JsonArray options = new JsonArray();

    Question(final Wire wire, final Player player, final int seat, final String kind, final String prompt) {
        this.wire = wire;
        this.player = player;
        this.seat = seat;
        this.kind = kind;
        this.prompt = prompt;
    }

    /** Adds an option. `fill` adds the details a bot may want; see docs/protocol.md. */
    Question<T> option(final T meaning, final String optionKind, final String text, final String group,
                       final Consumer<JsonObject> fill) {
        final JsonObject option = new JsonObject();
        option.addProperty("id", meanings.size());
        option.addProperty("kind", optionKind);
        // Forge's rules texts end in a full stop, sometimes more than one; an option's text is used inside a sentence.
        option.addProperty("text", text.replaceAll("[.\\s]+$", ""));
        if (group != null) {
            option.addProperty("group", group);
        }
        final JsonObject data = new JsonObject();
        fill.accept(data);
        option.add("data", data);
        options.add(option);
        meanings.add(meaning);
        groups.add(group);
        return this;
    }

    int size() {
        return meanings.size();
    }

    /** Asks for exactly one option. */
    T askOne() {
        return ask(1, 1).get(0);
    }

    /** Asks for between minimum and maximum options, at most one from each group, and checks the answer. */
    List<T> ask(final int minimum, final int maximum) {
        final JsonObject decision = new JsonObject();
        decision.addProperty("kind", kind);
        decision.addProperty("seat", seat);
        decision.addProperty("prompt", prompt);
        decision.addProperty("minimum", minimum);
        decision.addProperty("maximum", Math.min(maximum, size()));
        decision.add("options", options);
        decision.add("state", StateJson.of(player));
        final JsonObject message = new JsonObject();
        message.add("decision", decision);
        wire.send("decision", message);

        final JsonObject answer;
        try {
            answer = wire.receive();
        } catch (final IOException e) {
            throw new UncheckedIOException(e);
        }
        if (!"choice".equals(answer.get("type").getAsString())) {
            throw new IllegalStateException("expected a choice, got " + answer.get("type"));
        }
        final List<T> picked = new ArrayList<>();
        final Set<Integer> seen = new HashSet<>();
        final Set<String> usedGroups = new HashSet<>();
        for (final JsonElement element : answer.getAsJsonArray("picks")) {
            final int id = element.getAsInt();
            if (id < 0 || id >= size() || !seen.add(id)
                    || groups.get(id) != null && !usedGroups.add(groups.get(id))) {
                throw new IllegalArgumentException("illegal pick " + id + " for a " + kind + " decision");
            }
            picked.add(meanings.get(id));
        }
        if (picked.size() < minimum || picked.size() > maximum) {
            throw new IllegalArgumentException("picked " + picked.size() + " options for a " + kind + " decision");
        }
        return picked;
    }
}
