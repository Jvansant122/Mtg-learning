// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonObject;

import forge.game.GameObject;
import forge.game.ability.AbilityUtils;
import forge.game.ability.ApiType;
import forge.game.card.Card;
import forge.game.player.Player;
import forge.game.replacement.ReplacementLayer;
import forge.game.replacement.ReplacementType;
import forge.game.spellability.SpellAbility;
import forge.game.spellability.SpellAbilityStackInstance;
import forge.game.zone.ZoneType;
import forge.util.collect.FCollection;

import java.util.ArrayList;
import java.util.EnumSet;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Pattern;

/** Sums up what an ability does in the few terms a bot needs to judge it. Read from Forge's card scripts. */
final class Effects {
    /** Effects that are bad for whatever they hit. */
    private static final Set<ApiType> HARMFUL = EnumSet.of(ApiType.DealDamage, ApiType.DamageAll, ApiType.Destroy,
            ApiType.DestroyAll, ApiType.Counter, ApiType.Tap, ApiType.TapAll, ApiType.Fight, ApiType.Discard,
            ApiType.LoseLife, ApiType.Mill, ApiType.Sacrifice, ApiType.SacrificeAll, ApiType.GainControl,
            ApiType.Poison, ApiType.Debuff, ApiType.Goad, ApiType.MustBlock);
    private static final Set<String> HARMFUL_AURAS = Set.of("Curse", "GainControl", "KeepTapped");
    /** Names the kind of creature that an aura is good for. It is bad for all others, as with Bonds of Faith. */
    private static final String GOOD_FOR = "AIValid";
    /** What a search is for, if it can only be a land. */
    private static final Pattern A_LAND = Pattern.compile("(Land|Plains|Island|Swamp|Mountain|Forest)\\b.*");
    /** Formulas with these words count cards that a player may not be able to see. */
    private static final Pattern HIDDEN_ZONES = Pattern.compile("Library|Hand");
    private static final Set<String> AMOUNTS =
            Set.of("NumDmg", "LifeAmount", "NumCards", "NumAtt", "NumDef", "CounterNum", "TokenAmount", "Amount");
    private static final Pattern NOT_A_NAME = Pattern.compile("[^A-Za-z0-9]+");

    private Effects() {
    }

    /**
     * The part of a spell that says what it is for. Some card scripts open with a step that only picks a creature or
     * sets a rule ("target creature you control fights ...", "damage can't be prevented this turn"), and do the real
     * work in the next one, so that step is skipped.
     */
    static SpellAbility main(final SpellAbility ability) {
        final boolean onlyPrepares = ability.getApi() == ApiType.Effect || ability.getApi() == ApiType.Pump
                && !ability.hasParam("NumAtt") && !ability.hasParam("NumDef") && !ability.hasParam("KW");
        return onlyPrepares && ability.getSubAbility() != null ? ability.getSubAbility() : ability;
    }

    static void describe(final JsonObject data, final SpellAbility ability, final Player viewer) {
        final ApiType api = ability.getApi();
        data.addProperty("source", StateJson.name(ability.getHostCard(), viewer));
        data.addProperty("effect", api == null ? "" : api.name());
        data.addProperty("harmful", harmful(ability));
        if (api == ApiType.DealDamage && ability.hasParam("NumDmg")
                && !countsHiddenCards(ability, ability.getParam("NumDmg"), new HashSet<>())) {
            data.addProperty("damage", ability.isDividedAsYouChoose() && ability.getStillToDivide() > 0
                    ? ability.getStillToDivide()
                    : AbilityUtils.calculateAmount(ability.getHostCard(), ability.getParam("NumDmg"), ability));
        }
        if (findsLand(ability)) {
            data.addProperty("finds_land", true);
        }
        if (ability.usesTargeting()) {
            countTargets(data, ability, viewer);
        } else if (api != null) {
            countHits(data, ability, viewer);
        }
    }

    /** Whether Forge's description of this ability on the stack works out a number from hidden cards. */
    static boolean tellsHiddenCards(final SpellAbility ability) {
        for (SpellAbility step = ability; step != null; step = step.getSubAbility()) {
            for (final String amount : AMOUNTS) {
                if (step.hasParam(amount) && countsHiddenCards(step, step.getParam(amount), new HashSet<>())) {
                    return true;
                }
            }
        }
        return false;
    }

    /**
     * Whether an amount depends on cards in a hand or library. "Damage equal to the mana value of the top card of your
     * library" can be worked out before anyone has seen that card, and the answer would give it away.
     */
    private static boolean countsHiddenCards(final SpellAbility ability, final String amount, final Set<String> seen) {
        for (final String name : NOT_A_NAME.split(amount)) {
            final String formula = ability.getSVar(name);
            if (!formula.isEmpty() && seen.add(name) && (HIDDEN_ZONES.matcher(formula).find()
                    || countsHiddenCards(ability, formula, seen))) {
                return true;
            }
        }
        return HIDDEN_ZONES.matcher(amount).find();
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
            case Attach -> HARMFUL_AURAS.contains(ability.getParamOrDefault("AILogic", ""))
                    || ability.hasParam(GOOD_FOR) || keepsTapped(ability.getHostCard());
            case Pump, PumpAll -> ability.getParamOrDefault("NumAtt", "").startsWith("-")
                    || ability.getParamOrDefault("NumDef", "").startsWith("-");
            case ChangeZone, ChangeZoneAll -> ability.getParamOrDefault("Origin", "").contains("Battlefield")
                    && !ability.getParamOrDefault("Destination", "").contains("Battlefield")
                    && !comesBack(ability);
            case PutCounter, PutCounterAll ->
                    Set.of("M1M1", "STUN").contains(ability.getParamOrDefault("CounterType", ""));
            default -> false;
        };
    }

    /** Whether an ability is bad for this target in particular. */
    static boolean harmful(final SpellAbility ability, final GameObject target) {
        if (ability.getApi() == ApiType.Attach && ability.hasParam(GOOD_FOR) && target instanceof Card card) {
            return !card.isValid(ability.getParam(GOOD_FOR), ability.getActivatingPlayer(), ability.getHostCard(),
                    ability);
        }
        return harmful(ability);
    }

    /** Whether an aura keeps its creature from untapping. Forge's scripts do not mark those as harmful. */
    private static boolean keepsTapped(final Card aura) {
        return aura.isAura() && aura.getReplacementEffects().anyMatch(effect ->
                effect.getMode() == ReplacementType.Untap && effect.getLayer() == ReplacementLayer.CantHappen);
    }

    /** Whether its owner gets to search for a land, as with Evolving Wilds. */
    private static boolean findsLand(final SpellAbility ability) {
        return ability.getApi() == ApiType.ChangeZone && !ability.hasParam("DefinedPlayer")
                && "Library".equals(ability.getParam("Origin"))
                && A_LAND.matcher(ability.getParamOrDefault("ChangeType", "")).matches();
    }

    /** Whether a later step returns what this one took off the battlefield, as with "exile it, then return it". */
    private static boolean comesBack(final SpellAbility ability) {
        for (SpellAbility next = ability.getSubAbility(); next != null; next = next.getSubAbility()) {
            if (next.getApi() == ApiType.ChangeZone
                    && "Battlefield".equals(next.getParam("Destination"))
                    && next.getParamOrDefault("Defined", "").startsWith("Remembered")) {
                return true;
            }
        }
        return false;
    }

    /** Counts what an ability without targets affects on each side. Without a word about it, that is its owner. */
    private static void countHits(final JsonObject data, final SpellAbility ability, final Player viewer) {
        final Card host = ability.getHostCard();
        final FCollection<GameObject> hits = new FCollection<>();
        final String cards = ability.getApi() == ApiType.ChangeZoneAll ? ability.getParam("ChangeType")
                : ability.getParam("ValidCards");
        if (cards != null || ability.hasParam("ValidPlayers")) {
            if (cards != null) {
                hits.addAll(AbilityUtils.filterListByType(viewer.getGame().getCardsIn(ZoneType.Battlefield), cards,
                        ability));
            }
            if (ability.hasParam("ValidPlayers")) {
                hits.addAll(AbilityUtils.getDefinedPlayers(host, ability.getParam("ValidPlayers"), ability));
            }
        } else if (ability.hasParam("Defined")) {
            hits.addAll(AbilityUtils.getDefinedObjects(host, ability.getParam("Defined"), ability));
            if (hits.isEmpty()) {
                // Depends on something that has not happened yet, so nobody knows.
                return;
            }
        } else {
            hits.add(ability.getActivatingPlayer());
        }
        count(data, "hits", hits, viewer);
    }

    private static void countTargets(final JsonObject data, final SpellAbility ability, final Player viewer) {
        count(data, "targets", candidates(ability), viewer);
    }

    /** "You may" is asked after the targets are chosen, so by then only those count. */
    static void describeChosenTargets(final JsonObject data, final SpellAbility ability, final Player viewer) {
        if (ability.usesTargeting() && !ability.getTargets().isEmpty()) {
            count(data, "targets", ability.getTargets(), viewer);
        }
    }

    private static void count(final JsonObject data, final String what, final List<GameObject> things,
                              final Player viewer) {
        final int mine = (int) things.stream().filter(thing -> belongsTo(thing, viewer)).count();
        data.addProperty(what + "_mine", mine);
        data.addProperty(what + "_theirs", things.size() - mine);
    }

    /** Whether a player, a card in play or a spell on the stack is on this player's side. */
    static boolean belongsTo(final GameObject thing, final Player player) {
        return player.equals(thing instanceof SpellAbility spell ? spell.getActivatingPlayer()
                : thing instanceof Card card ? card.getController() : thing);
    }

    /** Everything that can still be added to the targets of an ability. */
    static List<GameObject> candidates(final SpellAbility ability) {
        final List<GameObject> candidates = new ArrayList<>();
        if (ability.getTargetRestrictions().getZone().contains(ZoneType.Stack)) {
            for (final SpellAbilityStackInstance item : ability.getHostCard().getGame().getStack()) {
                if (ability.canTargetSpellAbility(item.getSpellAbility())) {
                    candidates.add(item.getSpellAbility());
                }
            }
        }
        candidates.addAll(ability.getTargetRestrictions().getAllCandidates(ability));
        candidates.removeIf(ability.getTargets()::contains);
        return candidates;
    }
}
