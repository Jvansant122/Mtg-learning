// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import forge.LobbyPlayer;
import forge.ai.AiCardMemory;
import forge.ai.ComputerUtilAbility;
import forge.ai.ComputerUtilMana;
import forge.game.Game;
import forge.game.GameActionUtil;
import forge.game.GameEntity;
import forge.game.GameObject;
import forge.game.ability.ApiType;
import forge.game.ability.effects.CharmEffect;
import forge.game.card.Card;
import forge.game.card.CardCollection;
import forge.game.card.CardCollectionView;
import forge.game.card.CardState;
import forge.game.combat.Combat;
import forge.game.combat.CombatUtil;
import forge.game.cost.Cost;
import forge.game.cost.CostDecisionMakerBase;
import forge.game.cost.CostPayment;
import forge.game.player.PlaySpellAbility;
import forge.game.player.Player;
import forge.game.player.PlayerActionConfirmMode;
import forge.game.spellability.AbilitySub;
import forge.game.spellability.OptionalCostValue;
import forge.game.spellability.SpellAbility;
import forge.game.spellability.SpellAbilityStackInstance;
import forge.game.spellability.TargetRestrictions;
import forge.game.trigger.WrappedAbility;
import forge.game.zone.ZoneType;
import forge.util.ITriggerEvent;

import org.apache.commons.lang3.tuple.ImmutablePair;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * A seat whose decisions are made by a bot on the Python side.
 *
 * It extends Forge's own AI controller, so a decision that is not handed to the bot yet is made by Forge's AI. Those
 * are counted in {@link #delegated}, because a win rate means little if the AI made many of the bot's choices.
 * docs/protocol.md lists who decides what.
 */
final class ExternalController extends CountedAi {
    /** Uses per turn that are offered of an ability without mana or a tap in its cost, so that it cannot loop. */
    private static final int USES_PER_TURN = 4;
    /** Most values of X that are offered. */
    private static final int MOST_NUMBERS = 31;

    private final Wire wire;
    private final int seat;

    private int countedTurn = -1;
    private final Map<String, Integer> usesThisTurn = new HashMap<>();
    private final Set<String> failedThisTurn = new HashSet<>();

    ExternalController(final Game game, final Player player, final LobbyPlayer lobby, final Wire wire, final int seat,
                       final Map<String, Integer> delegated) {
        super(game, player, lobby, delegated);
        this.wire = wire;
        this.seat = seat;
    }

    private <T> Question<T> question(final String kind, final String prompt) {
        return new Question<>(wire, player, seat, kind, prompt);
    }

    /** Tells the Python side that what happened differs from what the bot chose, and why. */
    private void notice(final String text) {
        final JsonObject message = new JsonObject();
        message.addProperty("seat", seat);
        message.addProperty("text", text);
        wire.send("notice", message);
    }

    // ---- Opening hand ----

    @Override
    public Player chooseStartingPlayer(final boolean isFirstGame) {
        if (!botDecides()) {
            return super.chooseStartingPlayer(isFirstGame);
        }
        final Question<Player> question = question("play_or_draw", "Who goes first?");
        question.option(player, "play", "Go first", null, data -> { });
        question.option(StateJson.opponentOf(player), "draw", "Go second and draw a card more", null, data -> { });
        return question.askOne();
    }

    @Override
    public boolean mulliganKeepHand(final Player firstPlayer, final int cardsToReturn) {
        if (!botDecides()) {
            return super.mulliganKeepHand(firstPlayer, cardsToReturn);
        }
        final CardCollectionView hand = player.getCardsIn(ZoneType.Hand);
        if (hand.isEmpty()) {
            return true;
        }
        final Question<Boolean> question = question("mulligan", "Keep this opening hand?");
        question.option(true, "keep", "Keep this hand of " + hand.size(), null, data -> {
            data.addProperty("lands", hand.stream().filter(Card::isLand).count());
            data.addProperty("cards", hand.size());
            data.addProperty("play_first", player.equals(firstPlayer));
        });
        question.option(false, "mulligan", "Mulligan to " + (hand.size() - 1), null,
                data -> data.addProperty("cards", hand.size() - 1));
        return question.askOne();
    }

    @Override
    public CardCollectionView tuckCardsViaMulligan(final CardCollectionView hand, final int cardsToReturn) {
        if (!botDecides() || cardsToReturn == 0) {
            return super.tuckCardsViaMulligan(hand, cardsToReturn);
        }
        return chooseCards("bottom", "Which cards go to the bottom of the library?", null, hand, cardsToReturn,
                cardsToReturn);
    }

    // ---- Priority: lands, spells and abilities ----

    @Override
    public List<SpellAbility> chooseSpellAbilityToPlay() {
        if (!botDecides()) {
            return super.chooseSpellAbilityToPlay();
        }
        final Question<SpellAbility> question = question("priority", "What do you want to do?");
        question.option(null, "pass", "Pass", null, data -> { });
        for (final SpellAbility ability : withAi(this::playable)) {
            final Card card = ability.getHostCard();
            final String kind = ability.isLandAbility() ? "land" : ability.isSpell() ? "cast" : "activate";
            question.option(ability, kind, describe(ability, kind), null, data -> {
                final JsonObject shown = StateJson.card(card, player);
                if (ability.isSpell() && ability.getCardState() != null) {
                    CardJson.setFace(shown, ability.getCardState());
                }
                data.add("card", shown);
                Effects.describe(data, Effects.main(ability), player);
                data.addProperty("text", String.valueOf(ability));
                data.addProperty("cost", price(ability));
                data.addProperty("mana", mana(ability));
                data.addProperty("from", card.getZone() == null ? "" : card.getZone().getZoneType().name());
            });
        }
        if (question.size() == 1) {
            return null;
        }
        final SpellAbility chosen = question.askOne();
        return chosen == null ? null : List.of(chosen);
    }

    /** Everything the rules let this player do right now, each different play once. */
    private List<SpellAbility> playable() {
        final int turn = getGame().getPhaseHandler().getTurn();
        if (countedTurn != turn) {
            countedTurn = turn;
            usesThisTurn.clear();
            failedThisTurn.clear();
        }
        final Map<String, SpellAbility> plays = new LinkedHashMap<>();
        for (final Card card : ComputerUtilAbility.getAvailableCards(getGame(), player)) {
            for (final SpellAbility ability : card.getAllPossibleAbilities(player, true)) {
                final String use = useKey(ability);
                if (ability.isManaAbility() || failedThisTurn.contains(use)
                        || costsNothingLasting(ability) && usesThisTurn.getOrDefault(use, 0) >= USES_PER_TURN
                        || !ability.isLandAbility() && !affordableWithTargets(ability)) {
                    continue;
                }
                // Two copies of a card in hand are the same play; two creatures on the battlefield are not.
                final String where = card.isInZone(ZoneType.Hand) ? card.getName() : "#" + card.getId();
                plays.putIfAbsent(where + "|" + ability + "|" + ability.getPayCosts(), ability);
            }
        }
        return new ArrayList<>(plays.values());
    }

    private static boolean costsNothingLasting(final SpellAbility ability) {
        final Cost cost = ability.getPayCosts();
        return cost == null || !cost.hasTapCost() && cost.getTotalMana().getCMC() == 0;
    }

    /**
     * The rules checks that `canPlay` leaves out. ComputerUtilCost.canPayCost looks like the obvious call here, but it
     * also refuses plays that Forge's AI would not like, and would hide legal plays from the bot.
     */
    private boolean affordableWithTargets(final SpellAbility ability) {
        final Cost cost = ability.getPayCosts();
        if (!ability.checkRestrictions(player)
                || !CostPayment.canPayAdditionalCosts(cost, ability, false, player)
                || cost != null && cost.hasManaCost() && !ComputerUtilMana.canPayManaCost(ability, player, 0, false)
                || !canTargetWith(ability, null) && valuesOfX(ability, 1, Integer.MAX_VALUE).isEmpty()) {
            return false;
        }
        return ability.getApi() != ApiType.Charm || CharmEffect.makePossibleOptions(ability).stream()
                .anyMatch(mode -> canPayFor(ability, List.of(mode)));
    }

    /** The values of X that can be paid for and that leave something to target, for "with mana value X" and such. */
    private List<Integer> valuesOfX(final SpellAbility ability, final int min, final int max) {
        final Cost cost = ability.getPayCosts();
        final List<Integer> values = new ArrayList<>();
        if (cost == null || !cost.hasXInAnyCostPart()) {
            return values;
        }
        int most = max;
        if (cost.hasManaCost() && cost.getCostMana().getAmountOfX() > 0) {
            most = Math.min(most, withAi(() -> ComputerUtilMana.determineLeftoverMana(ability, player, false)));
        }
        final Integer other = cost.getMaxForNonManaX(ability, player, false);
        most = other == null ? most : Math.min(most, other);
        for (int value = min; value <= most && values.size() < MOST_NUMBERS; value++) {
            if (canTargetWith(ability, value)) {
                values.add(value);
            }
        }
        return values;
    }

    private static boolean canTargetWith(final SpellAbility ability, final Integer x) {
        final Integer before = ability.getXManaCostPaid();
        ability.setXManaCostPaid(x);
        try {
            return ComputerUtilAbility.isFullyTargetable(ability);
        } finally {
            ability.setXManaCostPaid(before);
        }
    }

    /** Whether there is mana for these modes together, for cards where each mode adds to the cost. */
    private boolean canPayFor(final SpellAbility ability, final List<AbilitySub> modes) {
        if (ability.isTrigger() || modes.size() < 2 && !modes.get(0).hasParam("ModeCost")) {
            return true;
        }
        ability.setSubAbility(null);
        CharmEffect.chainAbilities(ability, new ArrayList<>(modes));
        try {
            return withAi(() -> ComputerUtilMana.canPayManaCost(ability, player, 0, false));
        } finally {
            ability.setSubAbility(null);
        }
    }

    private static String useKey(final SpellAbility ability) {
        return ability.getHostCard().getId() + "|" + ability;
    }

    private static String describe(final SpellAbility ability, final String kind) {
        final CardState face = ability.getCardState();
        final String name = face == null ? ability.getHostCard().getName() : face.getName();
        return switch (kind) {
            case "land" -> "Play " + name;
            case "cast" -> {
                final String way = ability.isCastFaceDown() ? "face down"
                        : ability.hasParam("Prototype") ? "as a prototype"
                        : ability.getAlternativeCost() == null ? null : ability.getAlternativeCost().toString();
                yield "Cast " + name + (way == null ? "" : " (" + way + ", " + price(ability) + ")");
            }
            default -> name + ": " + ability;
        };
    }

    /** Everything that has to be paid. Unlike the cost's rules text, this names the mana too. */
    private static String price(final SpellAbility ability) {
        final Cost cost = ability.getPayCosts();
        final String text = cost == null ? "" : cost.toSimpleString().strip();
        return text.isEmpty() ? "nothing" : text;
    }

    /** The mana to pay after discounts and surcharges, with X counted as nothing. */
    private int mana(final SpellAbility ability) {
        return withAi(() -> ComputerUtilMana.calculateManaCost(ability.getPayCosts(), ability, player, true, 0, false)
                .getConvertedManaCost());
    }

    /**
     * Plays what the bot chose the way a person's play goes through Forge: the game asks for modes, X, targets and
     * extra costs in turn, and takes everything back if the play turns out to be illegal.
     */
    @Override
    public boolean playChosenSpellAbility(final SpellAbility ability) {
        if (!botDecides()) {
            return super.playChosenSpellAbility(ability);
        }
        final Card card = ability.getHostCard();
        final String name = card.getName();
        final String use = useKey(ability);
        usesThisTurn.merge(use, 1, Integer::sum);
        // Working out what is affordable leaves notes in the AI's memory that would limit how costs can be paid.
        AiCardMemory.clearMemorySet(player, AiCardMemory.MemorySet.PAYS_TAP_COST);
        final int illegalBefore = getGame().getStack().getIllegalAdditionCount(card);
        final boolean played = PlaySpellAbility.playSpellAbility(this, player, ability)
                && getGame().getStack().getIllegalAdditionCount(card) == illegalBefore;
        if (!played) {
            failedThisTurn.add(use);
            notice("Forge took back " + name + ", because not all of it could be paid for or chosen");
        }
        return played;
    }

    // ---- Choices made while playing something ----

    @Override
    public boolean chooseTargetsFor(final SpellAbility ability) {
        final TargetRestrictions rules = ability.getTargetRestrictions();
        if (!botDecides() || rules.isRandomTarget()) {
            return super.chooseTargetsFor(ability);
        }
        final boolean divided = ability.isDividedAsYouChoose();
        while (ability.getTargets().size() < ability.getMaxTargets()) {
            // Once something is being divided, all of it has to go somewhere.
            final boolean dividing = divided && !ability.getTargets().isEmpty();
            if (dividing && ability.getStillToDivide() == 0) {
                break;
            }
            final List<GameObject> candidates = Effects.candidates(ability);
            if (candidates.isEmpty()) {
                break;
            }
            final Question<GameObject> question = question("target",
                    "Choose a target for " + ability.getHostCard().getName() + ".");
            for (final GameObject candidate : candidates) {
                question.option(candidate, candidate instanceof Player ? "player"
                                : candidate instanceof Card ? "card" : "spell",
                        targetName(candidate), null, data -> describeTarget(data, ability, candidate));
            }
            final List<GameObject> picked = question.ask(ability.isMinTargetChosen() && !dividing ? 0 : 1, 1);
            if (picked.isEmpty()) {
                break;
            }
            ability.getTargets().add(picked.get(0));
            if (divided) {
                ability.addDividedAllocation(picked.get(0), share(ability, picked.get(0)));
            }
        }
        return ability.isTargetNumberValid();
    }

    /** How much of what is being divided, such as damage, goes to the target that was just chosen. */
    private int share(final SpellAbility ability, final GameObject target) {
        final int left = ability.getStillToDivide();
        final int chosen = ability.getTargets().size();
        final int more = Math.min(ability.getMaxTargets() - chosen, Effects.candidates(ability).size());
        final int most = left - Math.max(0, ability.getMinTargets() - chosen);
        if (more == 0 || most <= 1) {
            return more == 0 ? left : 1;
        }
        final Question<Integer> question = question("share", "How much of the " + left + " from "
                + ability.getHostCard().getName() + " goes to " + targetName(target) + "?");
        for (int value = 1; value <= most; value++) {
            final int amount = value;
            question.option(amount, "share", String.valueOf(amount), null, data -> {
                describeTarget(data, ability, target);
                data.addProperty("value", amount);
                data.addProperty("left", left);
                if (data.has("damage")) {
                    data.addProperty("damage", amount);
                }
            });
        }
        return question.askOne();
    }

    private String targetName(final GameObject target) {
        if (target instanceof Player) {
            return target.equals(player) ? "me" : "my opponent";
        }
        final Card card = target instanceof SpellAbility spell ? spell.getHostCard() : (Card) target;
        return nameAndSide(card, Effects.belongsTo(target, player));
    }

    private void describeTarget(final JsonObject data, final SpellAbility ability, final GameObject target) {
        if (!(target instanceof Player)) {
            data.add("card", StateJson.card(target instanceof SpellAbility spell ? spell.getHostCard() : (Card) target,
                    player));
        }
        data.addProperty("mine", Effects.belongsTo(target, player));
        Effects.describe(data, ability, player);
        data.addProperty("harmful", Effects.harmful(ability, target));
    }

    @Override
    public List<AbilitySub> chooseModeForAbility(final SpellAbility ability, final List<AbilitySub> possible,
                                                 final int min, final int num, final boolean allowRepeat) {
        if (!botDecides() || possible.isEmpty()) {
            return super.chooseModeForAbility(ability, possible, min, num, allowRepeat);
        }
        final boolean pawprints = ability.hasParam("Pawprint");
        final List<AbilitySub> chosen = new ArrayList<>();
        int left = num;
        while (left > 0) {
            final Question<AbilitySub> question = question("mode",
                    "Choose for " + StateJson.name(ability.getHostCard(), player) + ".");
            for (final AbilitySub mode : possible) {
                final List<AbilitySub> together = new ArrayList<>(chosen);
                together.add(mode);
                if (!allowRepeat && chosen.contains(mode) || pawprints && pawprints(mode) > left
                        || !canPayFor(ability, together)) {
                    continue;
                }
                final String cost = mode.hasParam("ModeCost")
                        ? new Cost(mode.getParam("ModeCost"), false).toSimpleString().strip() : "";
                question.option(mode, "mode", (cost.isEmpty() ? "" : cost + ": ") + mode, null, data -> {
                    Effects.describe(data, Effects.main(mode), player);
                    data.addProperty("cost", cost);
                });
            }
            if (question.size() == 0) {
                break;
            }
            final List<AbilitySub> picked = question.ask(pawprints || chosen.size() >= min ? 0 : 1, 1);
            if (picked.isEmpty()) {
                break;
            }
            chosen.add(picked.get(0));
            left -= pawprints ? pawprints(picked.get(0)) : 1;
        }
        return chosen;
    }

    private static int pawprints(final AbilitySub mode) {
        return Integer.parseInt(mode.getParam("Pawprint"));
    }

    @Override
    public Integer announceRequirements(final SpellAbility ability, final int min, final int max,
                                        final String announce) {
        if (!botDecides()) {
            return super.announceRequirements(ability, min, max, announce);
        }
        final List<Integer> values = "X".equals(announce) ? valuesOfX(ability, min, max) : new ArrayList<>();
        if (!"X".equals(announce)) {
            for (int value = min; value <= max && values.size() < MOST_NUMBERS; value++) {
                values.add(value);
            }
        }
        if (values.isEmpty()) {
            return null;
        }
        final Question<Integer> question = question("number",
                "Choose " + announce + " for " + ability.getHostCard().getName() + ".");
        for (final int value : values) {
            question.option(value, "number", announce + " = " + value, null, data -> {
                data.addProperty("value", value);
                Effects.describe(data, ability, player);
            });
        }
        return question.askOne();
    }

    /** One of several ways to pay, for cards like "discard a card or pay 2". */
    @Override
    public SpellAbility getAbilityToPlay(final Card card, final List<SpellAbility> abilities,
                                         final ITriggerEvent event) {
        if (!botDecides() || abilities.size() < 2) {
            return super.getAbilityToPlay(card, abilities, event);
        }
        final Question<SpellAbility> question = question("cost", "How do you want to pay for " + card.getName() + "?");
        for (final SpellAbility ability : abilities) {
            if (withAi(() -> affordableWithTargets(ability))) {
                question.option(ability, "cost", "Pay " + price(ability), null,
                        data -> Effects.describe(data, ability, player));
            }
        }
        return question.size() == 0 ? abilities.get(0) : question.askOne();
    }

    @Override
    public List<OptionalCostValue> chooseOptionalCosts(final SpellAbility ability,
                                                       final List<OptionalCostValue> costs) {
        if (!botDecides()) {
            return super.chooseOptionalCosts(ability, costs);
        }
        final Question<OptionalCostValue> question = question("optional_cost",
                "Pay extra for " + ability.getHostCard().getName() + "?");
        for (final OptionalCostValue cost : costs) {
            if (withAi(() -> affordableWithTargets(GameActionUtil.addOptionalCosts(ability, List.of(cost))))) {
                question.option(cost, "optional_cost", String.valueOf(cost), null, data -> {
                    Effects.describe(data, ability, player);
                    data.addProperty("cost", cost.getCost().toSimpleString().strip());
                });
            }
        }
        if (question.size() == 0) {
            return new ArrayList<>();
        }
        final List<OptionalCostValue> chosen = question.ask(0, question.size());
        while (chosen.size() > 1
                && !withAi(() -> affordableWithTargets(GameActionUtil.addOptionalCosts(ability, chosen)))) {
            notice("There was not enough mana for " + chosen.remove(chosen.size() - 1) + " as well");
        }
        return chosen;
    }

    /** Lets the bot choose which cards it discards or sacrifices to pay for something; see {@link BotCosts}. */
    @Override
    public CostDecisionMakerBase getCostDecisionMaker(final Player payer, final SpellAbility ability,
                                                      final boolean effect, final String prompt) {
        return botDecides() ? new BotCosts(this, payer, ability, effect)
                : super.getCostDecisionMaker(payer, ability, effect, prompt);
    }

    /** Carries out a trigger or a replacement effect, and pays its cost. The bot has already agreed to it. */
    @Override
    public void playSpellAbilityNoStack(final SpellAbility ability, final boolean mayChooseTargets) {
        if (botDecides()) {
            PlaySpellAbility.playSpellAbilityNoStack(this, player, ability, !mayChooseTargets);
        } else {
            super.playSpellAbilityNoStack(ability, mayChooseTargets);
        }
    }

    @Override
    public boolean playTrigger(final Card host, final WrappedAbility trigger, final boolean isMandatory) {
        return botDecides() ? PlaySpellAbility.playSpellAbilityNoStack(this, player, trigger, false)
                : super.playTrigger(host, trigger, isMandatory);
    }

    /** Puts this player's triggers on the stack. Forge's AI orders them; the bot chooses their modes and targets. */
    @Override
    public void orderAndPlaySimultaneousSa(final List<SpellAbility> abilities) {
        if (!botDecides()) {
            super.orderAndPlaySimultaneousSa(abilities);
            return;
        }
        final List<SpellAbility> ordered = abilities.size() < 2 ? abilities
                : delegate("trigger_order", () -> orderSimultaneousSa(abilities));
        for (final SpellAbility ability : ordered) {
            if (ability.isTrigger() && !ability.isCopied()) {
                PlaySpellAbility.playSpellAbility(this, player, ability);
            } else {
                delegate("copied_spell", () -> {
                    super.orderAndPlaySimultaneousSa(new ArrayList<>(List.of(ability)));
                    return null;
                });
            }
        }
    }

    // ---- Yes or no ----

    @Override
    public boolean confirmTrigger(final WrappedAbility trigger) {
        if (!botDecides() || trigger.isMandatory()) {
            return super.confirmTrigger(trigger);
        }
        return confirm("Use the optional ability of " + trigger.getHostCard().getName() + "?", trigger);
    }

    @Override
    public boolean confirmAction(final SpellAbility ability, final PlayerActionConfirmMode mode, final String message,
                                 final List<String> options, final Card shown, final Map<String, Object> params) {
        if (!botDecides() || ability == null) {
            return super.confirmAction(ability, mode, message, options, shown, params);
        }
        if (options != null && options.size() == 2) {
            // Not yes or no, but one or the other, such as the top or the bottom of a library.
            final Question<Boolean> question = question("either", message);
            for (final boolean answer : new boolean[] {true, false}) {
                question.option(answer, "either", options.get(answer ? 0 : 1), null, data -> {
                    data.addProperty("ability", String.valueOf(ability));
                    Effects.describe(data, ability, player);
                });
            }
            return question.askOne();
        }
        return confirm(message, ability);
    }

    private boolean confirm(final String prompt, final SpellAbility ability) {
        final Question<Boolean> question = question("confirm", prompt);
        for (final boolean answer : new boolean[] {true, false}) {
            question.option(answer, answer ? "yes" : "no", answer ? "Yes" : "No", null, data -> {
                data.addProperty("ability", String.valueOf(ability));
                Effects.describe(data, ability, player);
                Effects.describeChosenTargets(data, ability, player);
            });
        }
        return question.askOne();
    }

    // ---- Choosing cards ----

    /** Asks for cards from a list that this player may look at. */
    CardCollection chooseCards(final String kind, final String prompt, final SpellAbility ability,
                                       final Iterable<Card> from, final int min, final int max) {
        final Question<Card> question = question(kind, prompt);
        for (final Card card : from) {
            final boolean mine = player.equals(card.getController());
            question.option(card, "card", mine ? name(card) : nameAndSide(card, false), null, data -> {
                data.add("card", StateJson.card(card, player));
                data.addProperty("mine", mine);
                if (ability != null) {
                    data.addProperty("source", ability.getHostCard().getName());
                }
            });
        }
        final int most = Math.min(max, question.size());
        return most == 0 ? new CardCollection() : new CardCollection(question.ask(Math.min(min, most), most));
    }

    @Override
    public CardCollectionView chooseCardsToDiscardToMaximumHandSize(final int count) {
        if (!botDecides()) {
            return super.chooseCardsToDiscardToMaximumHandSize(count);
        }
        return chooseCards("discard", "Your hand is too big. Which cards do you discard?", null,
                player.getCardsIn(ZoneType.Hand), count, count);
    }

    @Override
    public CardCollection chooseCardsToDiscardFrom(final Player from, final SpellAbility ability,
                                                   final CardCollection valid, final int min, final int max,
                                                   final CardCollectionView visible) {
        if (!botDecides()) {
            return super.chooseCardsToDiscardFrom(from, ability, valid, min, max, visible);
        }
        return chooseCards("discard", player.equals(from) ? "Which cards do you discard?"
                : "Which cards does your opponent discard?", ability, valid, min, max);
    }

    @Override
    public CardCollectionView choosePermanentsToSacrifice(final SpellAbility ability, final int min, final int max,
                                                          final CardCollectionView valid, final String message) {
        if (!botDecides()) {
            return super.choosePermanentsToSacrifice(ability, min, max, valid, message);
        }
        return chooseCards("sacrifice", "What do you sacrifice?", ability, valid, min, max);
    }

    @Override
    public ImmutablePair<CardCollection, CardCollection> arrangeForScry(final CardCollection top) {
        return botDecides() ? moveFromTop("scry", "Which of these go to the bottom of your library?", top)
                : super.arrangeForScry(top);
    }

    @Override
    public ImmutablePair<CardCollection, CardCollection> arrangeForSurveil(final CardCollection top) {
        return botDecides() ? moveFromTop("surveil", "Which of these go to your graveyard?", top)
                : super.arrangeForSurveil(top);
    }

    /** Splits the looked-at cards into those that stay on top, in their current order, and those that leave. */
    private ImmutablePair<CardCollection, CardCollection> moveFromTop(final String kind, final String prompt,
                                                                      final CardCollection top) {
        final CardCollection leaving = chooseCards(kind, prompt, null, top, 0, top.size());
        final CardCollection staying = new CardCollection(top);
        staying.removeAll(leaving);
        return ImmutablePair.of(staying, leaving);
    }

    // ---- Combat ----

    @Override
    public void declareAttackers(final Player attacker, final Combat combat) {
        if (!botDecides()) {
            super.declareAttackers(attacker, combat);
            return;
        }
        // Forge asks again after an illegal attack without removing it first.
        combat.clearAttackers();
        final Question<Runnable> question = question("attack", "Which creatures attack?");
        final CardCollection able = CombatUtil.getPossibleAttackers(attacker);
        for (final Card creature : able) {
            for (final GameEntity defender : combat.getDefenders()) {
                if (!CombatUtil.canAttack(creature, defender)) {
                    continue;
                }
                final boolean atPlayer = defender instanceof Player;
                question.option(() -> combat.addAttacker(creature, defender), "attack",
                        name(creature) + (atPlayer ? " attacks" : " attacks " + defender.getName()),
                        "attacker-" + creature.getId(), data -> {
                            data.add("card", StateJson.card(creature, player));
                            data.addProperty("at_player", atPlayer);
                            data.add("can_be_blocked_by", ids(blockersFor(creature, attacker)));
                        });
            }
        }
        if (question.size() == 0) {
            return;
        }
        question.ask(0, able.size()).forEach(Runnable::run);
        if (!CombatUtil.validateAttackers(combat)) {
            combat.clearAttackers();
            notice("Forge's AI chose the attack, because the bot's broke a rule (a creature that must attack, say)");
            delegate("illegal_attack", () -> {
                super.declareAttackers(attacker, combat);
                return null;
            });
        }
    }

    private static List<Card> blockersFor(final Card attacker, final Player attacking) {
        final List<Card> blockers = new ArrayList<>();
        for (final Card creature : StateJson.opponentOf(attacking).getCreaturesInPlay()) {
            if (CombatUtil.canBlock(attacker, creature)) {
                blockers.add(creature);
            }
        }
        return blockers;
    }

    private JsonArray ids(final List<Card> cards) {
        final JsonArray ids = new JsonArray();
        cards.forEach(card -> ids.add(StateJson.id(card, player)));
        return ids;
    }

    /** With two players Forge does not check blocks itself, so an illegal one has to be caught here. */
    @Override
    public void declareBlockers(final Player defender, final Combat combat) {
        if (!botDecides()) {
            super.declareBlockers(defender, combat);
            return;
        }
        final Question<Runnable> question = question("block", "Which creatures block?");
        final Set<Card> able = new HashSet<>();
        for (final Card blocker : defender.getCreaturesInPlay()) {
            for (final Card attacker : combat.getAttackers()) {
                if (!CombatUtil.canBlock(attacker, blocker, combat)) {
                    continue;
                }
                able.add(blocker);
                question.option(() -> combat.addBlocker(attacker, blocker), "block",
                        name(blocker) + " blocks " + name(attacker), "blocker-" + blocker.getId(), data -> {
                            data.add("card", StateJson.card(blocker, player));
                            data.add("attacker", StateJson.card(attacker, player));
                            data.addProperty("blockers_needed",
                                    CombatUtil.getMinNumBlockersForAttacker(attacker, defender));
                        });
            }
        }
        if (question.size() == 0) {
            return;
        }
        question.ask(0, able.size()).forEach(Runnable::run);
        final String problem = CombatUtil.validateBlocks(combat, defender);
        if (problem != null) {
            able.forEach(combat::undoBlockingAssignment);
            notice("Forge's AI chose the blocks, because the bot's broke a rule: " + problem);
            delegate("illegal_block", () -> {
                super.declareBlockers(defender, combat);
                return null;
            });
        }
    }

    // ---- Words ----

    private String name(final Card card) {
        return StateJson.name(card, player);
    }

    private String nameAndSide(final Card card, final boolean mine) {
        return name(card) + (mine ? " (mine)" : " (opponent's)");
    }
}
