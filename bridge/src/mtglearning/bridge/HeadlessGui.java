// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import forge.gui.interfaces.IGuiBase;

import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.Set;

/**
 * Stands in for Forge's user interface so that the engine can run without one.
 *
 * Work that Forge wants done "on the interface thread" runs right away. Anything that would open a dialog and wait
 * for a person is an error here, because nobody is there to answer and a silent default would be a made-up decision.
 */
final class HeadlessGui implements InvocationHandler {
    private static final Set<String> RUN_NOW = Set.of("invokeInEdtNow", "invokeInEdtLater", "invokeInEdtAndWait");
    private static final Set<String> DIALOGS = Set.of("showOptionDialog", "showInputDialog", "showFileDialog",
            "getSaveFile", "order", "getChoices", "chooseCard", "showBoxedProduct", "hostMatch", "getNewGuiGame");

    private final String forgeHome;
    private final String version;

    private HeadlessGui(final String forgeHome, final String version) {
        this.forgeHome = forgeHome;
        this.version = version;
    }

    static IGuiBase create(final String forgeHome, final String version) {
        return (IGuiBase) Proxy.newProxyInstance(HeadlessGui.class.getClassLoader(), new Class<?>[] {IGuiBase.class},
                new HeadlessGui(forgeHome, version));
    }

    @Override
    public Object invoke(final Object proxy, final Method method, final Object[] args) throws Throwable {
        final String name = method.getName();
        if (method.getDeclaringClass() == Object.class) {
            return switch (name) {
                case "hashCode" -> System.identityHashCode(proxy);
                case "equals" -> proxy == args[0];
                default -> "HeadlessGui";
            };
        }
        if (RUN_NOW.contains(name)) {
            ((Runnable) args[0]).run();
            return null;
        }
        if (DIALOGS.contains(name)) {
            throw new IllegalStateException("Forge asked a person for input through " + name);
        }
        switch (name) {
            case "getAssetsDir":
                return forgeHome;
            case "getCurrentVersion":
                return version;
            case "runBackgroundTask":
                ((Runnable) args[1]).run();
                return null;
            case "encodeSymbols":
                return args[0];
            case "isRunningOnDesktop":
            case "isGuiThread":
                return true;
            case "showBugReportDialog":
                System.err.println("Forge reported a bug: " + args[0] + "\n" + args[1]);
                return null;
            default:
                return method.isDefault() ? InvocationHandler.invokeDefault(proxy, method, args)
                        : nothing(method.getReturnType());
        }
    }

    private static Object nothing(final Class<?> type) {
        if (type == boolean.class) {
            return false;
        }
        if (type == int.class) {
            return 0;
        }
        if (type == float.class) {
            return 1f;
        }
        return null;
    }
}
