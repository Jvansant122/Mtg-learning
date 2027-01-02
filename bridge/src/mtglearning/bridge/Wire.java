// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.io.BufferedReader;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;

/**
 * The line-by-line JSON channel to the Python side, over this process's own standard input and output.
 *
 * Forge prints freely to System.out, so the real standard output is taken for the channel first and everything
 * Forge prints afterwards goes to standard error.
 */
final class Wire {
    private static final Gson GSON = new GsonBuilder().disableHtmlEscaping().create();

    private final PrintStream out;
    private final BufferedReader in;

    private Wire(final PrintStream out, final BufferedReader in) {
        this.out = out;
        this.in = in;
    }

    static Wire takeOverStandardStreams() {
        final PrintStream channel = new PrintStream(System.out, false, StandardCharsets.UTF_8);
        System.setOut(System.err);
        return new Wire(channel, new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8)));
    }

    synchronized void send(final String type, final JsonObject message) {
        message.addProperty("type", type);
        out.print(GSON.toJson(message));
        out.print('\n');
        out.flush();
    }

    /** The next message, or an EOFException once the Python side has gone. */
    JsonObject receive() throws IOException {
        final String line = in.readLine();
        if (line == null) {
            throw new EOFException("the other side closed the channel");
        }
        return JsonParser.parseString(line).getAsJsonObject();
    }
}
