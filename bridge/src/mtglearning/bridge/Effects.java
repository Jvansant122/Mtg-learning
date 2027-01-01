// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonObject;

import forge.game.GameEntity;
import forge.game.ability.AbilityUtils;
import forge.game.ability.ApiType;
import forge.game.card.Card;
import forge.game.player.Player;
import forge.game.spellability.SpellAbility;
import forge.game.spellability.SpellAbilityStackInstance;
import forge.game.zone.ZoneType;

import java.util.EnumSet;
import java.util.Set;

/** Sums up what an ability does in the few terms a bot needs to judge it. Read from Forge's card scripts. */
final class Effects {
    /** Effects that are bad for whatever they hit. */
    private static final Set<ApiType> HARMFUL = EnumSet.of(ApiType.DealDamage, ApiType.DamageAll, ApiType.Destroy,
            ApiType.DestroyAll, ApiType.Counter, ApiType.Tap, ApiType.TapAll, ApiType.Fight, ApiType.Discard,
            ApiType.LoseLife, ApiType.Mill, ApiType.Sacrifice, ApiType.SacrificeAll, ApiType.GainControl,
            ApiType.Poison, ApiType.Debuff, ApiType.Goad, ApiType.MustBlock);
    private static final Set<String> HARMFUL_AURAS = Set.of("Curse", "GainControl", "KeepTapped");

    private Effects() {
    }

    /**
     * The part of a spell that says what it is for. Some card scripts open with a step that only picks a creature, and
     * do the real work in the next one ("target creature you control fights ..."), so that step is skipped.
     */
    static SpellAbility main(final SpellAbility ability) {
        final boolean onlyPicks = ability.getApi() == ApiType.Pump && ability.getSubAbility() != null
                && !ability.hasParam("NumAtt") && !ability.hasParam("NumDef") && !ability.hasParam("KW");
        return onlyPicks ? ability.getSubAbility() : ability;
    }

    static void describe(final JsonObject data, final SpellAbility ability, final Player viewer) {
        final ApiType api = ability.getApi();
        data.addProperty("source", ability.getHostCard().getName());
        data.addProperty("effect", api == null ? "" : api.name());
        data.addProperty("harmful", harmful(ability));
        if (api == ApiType.DealDamage && ability.hasParam("NumDmg")) {
            data.addProperty("damage",
                    AbilityUtils.calculateAmount(ability.getHostCard(), ability.getParam("NumDmg"), ability));
        }
        if (ability.usesTargeting()) {
            countTargets(data, ability, viewer);
        }
    }

    private static boolean harmful(final SpellAbility ability) {
        final ApiType api = ability.getApi();
        if (api == null) {
            return false;
        }
        if (ability.isCurse() || HARMFUL.contains(api)) {
            return true;
        }
        return switch (api) {
            case Attach -> HARMFUL_AURAS.contains(ability.getParamOrDefault("AILogic", ""));
            case Pump, PumpAll -> ability.getParamOrDefault("NumAtt", "").startsWith("-")
                    || ability.getParamOrDefault("NumDef", "").startsWith("-");
            case ChangeZone, ChangeZoneAll -> ability.getParamOrDefault("Origin", "").contains("Battlefield")
                    && !ability.getParamOrDefault("Destination", "").contains("Battlefield");
            case PutCounter, PutCounterAll ->
                    Set.of("M1M1", "STUN").contains(ability.getParamOrDefault("CounterType", ""));
            default -> false;
        };
    }

    private static void countTargets(final JsonObject data, final SpellAbility ability, final Player viewer) {
        int mine = 0;
        int theirs = 0;
        if (ability.getTargetRestrictions().getZone().contains(ZoneType.Stack)) {
            for (final SpellAbilityStackInstance item : viewer.getGame().getStack()) {
                if (ability.canTargetSpellAbility(item.getSpellAbility())) {
                    if (viewer.equals(item.getActivatingPlayer())) {
                        mine++;
                    } else {
                        theirs++;
                    }
                }
            }
        }
        for (final GameEntity candidate : ability.getTargetRestrictions().getAllCandidates(ability)) {
            if (viewer.equals(candidate instanceof Card card ? card.getController() : candidate)) {
                mine++;
            } else {
                theirs++;
            }
        }
        data.addProperty("targets_mine", mine);
        data.addProperty("targets_theirs", theirs);
    }
}
