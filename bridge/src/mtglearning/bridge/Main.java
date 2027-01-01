// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonObject;

import forge.StaticData;
import forge.gui.GuiBase;
import forge.model.FModel;
import forge.util.MyRandom;

import java.io.EOFException;
import java.io.File;
import java.io.IOException;
import java.util.Random;

/**
 * Runs Forge without its interface and answers requests from the Python side, one at a time.
 *
 * Usage: java -cp forge.jar:bridge.jar mtglearning.bridge.Main FORGE_DIRECTORY FORGE_VERSION
 */
public final class Main {
    /** Raised whenever a message changes shape, so that an old bridge and new Python code do not half-work. */
    static final int PROTOCOL = 1;

    private Main() {
    }

    public static void main(final String[] args) throws IOException {
        System.setProperty("java.awt.headless", "true");
        final Wire wire = Wire.takeOverStandardStreams();
        GuiBase.setInterface(HeadlessGui.create(new File(args[0]).getAbsolutePath() + File.separator, args[1]));
        FModel.initialize(null, null);
        // Forge fills these lists on first use and draws random numbers while it does. Doing it now keeps the first
        // seeded draft the same as every later one.
        MyRandom.setRandom(new Random(0));
        StaticData.instance().getPrintSheets();
        StaticData.instance().getBoosters();

        final JsonObject ready = new JsonObject();
        ready.addProperty("protocol", PROTOCOL);
        ready.addProperty("forge", args[1]);
        wire.send("ready", ready);
        serve(wire);
        System.exit(0);
    }

    private static void serve(final Wire wire) throws IOException {
        while (true) {
            final JsonObject request;
            try {
                request = wire.receive();
            } catch (final EOFException e) {
                return;
            }
            try {
                wire.send("result", answer(request, wire));
            } catch (final RuntimeException | StackOverflowError e) {
                e.printStackTrace();
                final JsonObject error = new JsonObject();
                // Our own checks use this exception, and their messages are written for people.
                error.addProperty("message", e instanceof IllegalArgumentException ? e.getMessage() : e.toString());
                wire.send("error", error);
            }
        }
    }

    private static JsonObject answer(final JsonObject request, final Wire wire) {
        final String operation = request.get("type").getAsString();
        return switch (operation) {
            case "open_packs" -> Limited.openPacks(request);
            case "build_deck" -> Limited.buildDeck(request);
            case "play" -> Games.play(request, wire);
            default -> throw new IllegalArgumentException("unknown request " + operation);
        };
    }
}
