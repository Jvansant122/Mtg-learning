// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

import forge.LobbyPlayer;
import forge.ai.AiCardMemory;
import forge.ai.ComputerUtilAbility;
import forge.ai.ComputerUtilMana;
import forge.ai.PlayerControllerAi;
import forge.game.Game;
import forge.game.GameActionUtil;
import forge.game.GameEndReason;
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
import forge.game.keyword.Keyword;
import forge.game.keyword.KeywordInterface;
import forge.game.player.DelayedReveal;
import forge.game.player.PlaySpellAbility;
import forge.game.player.Player;
import forge.game.player.PlayerActionConfirmMode;
import forge.game.replacement.ReplacementEffect;
import forge.game.spellability.AbilitySub;
import forge.game.spellability.OptionalCostValue;
import forge.game.spellability.SpellAbility;
import forge.game.spellability.SpellAbilityStackInstance;
import forge.game.spellability.TargetRestrictions;
import forge.game.trigger.WrappedAbility;
import forge.game.zone.ZoneType;
import forge.util.ITriggerEvent;
import forge.util.collect.FCollectionView;

import org.apache.commons.lang3.tuple.ImmutablePair;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Supplier;

/**
 * A seat whose decisions are made by a bot on the Python side.
 *
 * It extends Forge's own AI controller, so a decision that is not handed to the bot yet is made by Forge's AI. Those
 * are counted in {@link #delegated}, because a win rate means little if the AI made many of the bot's choices.
 * docs/protocol.md lists who decides what.
 */
final class ExternalController extends PlayerControllerAi {
    /** Uses of one ability per turn that are offered, so that a free ability cannot loop forever. */
    private static final int USES_PER_TURN = 4;
    /** Most values of X that are offered. */
    private static final int MOST_NUMBERS = 31;

    private final Wire wire;
    private final int seat;
    private final int maxTurns;
    /** Decisions that Forge's AI made for the bot, by kind. */
    private final Map<String, Integer> delegated;
    private final Thread gameThread = Thread.currentThread();
    /** Above zero while Forge's AI is thinking; whatever it asks this controller then is its own business. */
    private int aiDepth;

    private int countedTurn = -1;
    private final Map<String, Integer> usesThisTurn = new HashMap<>();
    private final Set<String> failedThisTurn = new HashSet<>();

    ExternalController(final Game game, final Player player, final LobbyPlayer lobby, final Wire wire, final int seat,
                       final int maxTurns, final Map<String, Integer> delegated) {
        super(game, player, lobby);
        this.wire = wire;
        this.seat = seat;
        this.maxTurns = maxTurns;
        this.delegated = delegated;
    }

    // ---- Who decides ----

    /**
     * Whether a question is for the bot. Forge's AI copies games to look ahead and thinks on threads of its own; those
     * copies and threads must never reach the bot.
     */
    private boolean botDecides() {
        return aiDepth == 0 && !getGame().isSimulationCopy() && Thread.currentThread() == gameThread;
    }

    private <T> T withAi(final Supplier<T> decision) {
        aiDepth++;
        try {
            return decision.get();
        } finally {
            aiDepth--;
        }
    }

    /** Lets Forge's AI decide something that the bot is not asked yet, and counts it. */
    private <T> T delegate(final String kind, final Supplier<T> decision) {
        if (botDecides()) {
            delegated.merge(kind, 1, Integer::sum);
        }
        return withAi(decision);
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
    public boolean mulliganKeepHand(final Player firstPlayer, final int cardsToReturn) {
        if (!botDecides()) {
            return super.mulliganKeepHand(firstPlayer, cardsToReturn);
        }
        final CardCollectionView hand = player.getCardsIn(ZoneType.Hand);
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
        final Game game = getGame();
        if (game.getPhaseHandler().getTurn() > maxTurns) {
            // Every player has to have drawn as well, or Forge counts them all as winners.
            game.getPlayers().forEach(Player::intentionalDraw);
            game.setGameOver(GameEndReason.Draw);
            return null;
        }
        final Question<SpellAbility> question = question("priority", "What do you want to do?");
        question.option(null, "pass", "Pass", null, data -> { });
        for (final SpellAbility ability : withAi(this::playable)) {
            final Card card = ability.getHostCard();
            final String kind = ability.isLandAbility() ? "land" : ability.isSpell() ? "cast" : "activate";
            question.option(ability, kind, describe(ability, kind), null, data -> {
                data.add("card", StateJson.card(card, player));
                Effects.describe(data, Effects.main(ability), player);
                data.addProperty("text", String.valueOf(ability));
                data.addProperty("cost", String.valueOf(ability.getPayCosts()));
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
                        || usesThisTurn.getOrDefault(use, 0) >= USES_PER_TURN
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

    /**
     * The rules checks that `canPlay` leaves out. ComputerUtilCost.canPayCost looks like the obvious call here, but it
     * also refuses plays that Forge's AI would not like, and would hide legal plays from the bot.
     */
    private boolean affordableWithTargets(final SpellAbility ability) {
        final Cost cost = ability.getPayCosts();
        if (!ability.checkRestrictions(player)
                || cost != null && cost.hasManaCost() && !ComputerUtilMana.canPayManaCost(ability, player, 0, false)
                || !ComputerUtilAbility.isFullyTargetable(ability)) {
            return false;
        }
        return ability.getApi() != ApiType.Charm || !CharmEffect.makePossibleOptions(ability).isEmpty();
    }

    private static String useKey(final SpellAbility ability) {
        return ability.getHostCard().getId() + "|" + ability;
    }

    private static String describe(final SpellAbility ability, final String kind) {
        final CardState face = ability.getCardState();
        final String name = face == null ? ability.getHostCard().getName() : face.getName();
        return switch (kind) {
            case "land" -> "Play " + name;
            case "cast" -> ability.getAlternativeCost() == null ? "Cast " + name
                    : "Cast " + name + " (" + ability.getAlternativeCost() + ", " + ability.getPayCosts() + ")";
            default -> name + ": " + ability;
        };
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
            notice("Forge took back " + name + ", because it could not be completed legally");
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
        final int most = divided ? Math.min(ability.getMaxTargets(), ability.getStillToDivide())
                : ability.getMaxTargets();
        while (ability.getTargets().size() < most) {
            final boolean mayStop = ability.isMinTargetChosen();
            final Question<GameObject> question = question("target",
                    "Choose a target for " + ability.getHostCard().getName() + ".");
            if (rules.getZone().contains(ZoneType.Stack)) {
                for (final SpellAbilityStackInstance item : getGame().getStack()) {
                    final SpellAbility spell = item.getSpellAbility();
                    if (ability.canTargetSpellAbility(spell) && !ability.getTargets().contains(spell)) {
                        targetOption(question, ability, spell, spell.getHostCard(), spell.getActivatingPlayer(),
                                "spell");
                    }
                }
            }
            for (final GameEntity candidate : rules.getAllCandidates(ability)) {
                if (ability.getTargets().contains(candidate)) {
                    continue;
                }
                if (candidate instanceof Card card) {
                    targetOption(question, ability, card, card, card.getController(), "card");
                } else if (candidate instanceof Player other) {
                    targetOption(question, ability, other, null, other, "player");
                }
            }
            if (question.size() == 0) {
                break;
            }
            final List<GameObject> picked = question.ask(mayStop ? 0 : 1, 1);
            if (picked.isEmpty()) {
                break;
            }
            ability.getTargets().add(picked.get(0));
        }
        if (divided) {
            divideEvenly(ability);
        }
        return ability.isTargetNumberValid();
    }

    private static void divideEvenly(final SpellAbility ability) {
        final List<GameObject> targets = new ArrayList<>(ability.getTargets());
        for (int i = 0; i < targets.size(); i++) {
            final int left = targets.size() - i;
            ability.addDividedAllocation(targets.get(i), (ability.getStillToDivide() + left - 1) / left);
        }
    }

    private void targetOption(final Question<GameObject> question, final SpellAbility ability, final GameObject target,
                              final Card card, final Player owner, final String kind) {
        final boolean mine = player.equals(owner);
        final String text = card == null ? (mine ? "me" : "my opponent") : nameAndSide(card, mine);
        question.option(target, kind, text, null, data -> {
            if (card != null) {
                data.add("card", StateJson.card(card, player));
            }
            data.addProperty("mine", mine);
            Effects.describe(data, ability, player);
        });
    }

    @Override
    public List<AbilitySub> chooseModeForAbility(final SpellAbility ability, final List<AbilitySub> possible,
                                                 final int min, final int num, final boolean allowRepeat) {
        if (!botDecides() || possible.isEmpty()) {
            return super.chooseModeForAbility(ability, possible, min, num, allowRepeat);
        }
        if (allowRepeat) {
            return delegate("repeatable_modes",
                    () -> super.chooseModeForAbility(ability, possible, min, num, true));
        }
        final Question<AbilitySub> question = question("mode", "Choose for " + ability.getHostCard().getName() + ".");
        for (final AbilitySub mode : possible) {
            question.option(mode, "mode", mode.toString(), null, data -> {
                Effects.describe(data, Effects.main(mode), player);
            });
        }
        return question.ask(Math.min(min, possible.size()), num);
    }

    @Override
    public Integer announceRequirements(final SpellAbility ability, final int min, final int max,
                                        final String announce) {
        if (!botDecides()) {
            return super.announceRequirements(ability, min, max, announce);
        }
        int most = max;
        if ("X".equals(announce)) {
            final Cost cost = ability.getPayCosts();
            if (cost.hasManaCost() && cost.getCostMana().getAmountOfX() > 0) {
                most = Math.min(most, withAi(() -> ComputerUtilMana.determineLeftoverMana(ability, player, false)));
            }
            final Integer other = cost.getMaxForNonManaX(ability, player, false);
            most = other == null ? most : Math.min(most, other);
        }
        if (most < min) {
            return null;
        }
        final Question<Integer> question = question("number",
                "Choose " + announce + " for " + ability.getHostCard().getName() + ".");
        for (int value = min; value <= most && question.size() < MOST_NUMBERS; value++) {
            final int number = value;
            question.option(number, "number", announce + " = " + number, null, data -> {
                data.addProperty("value", number);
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
                question.option(ability, "cost", String.valueOf(ability.getPayCosts()), null,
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
                question.option(cost, "optional_cost", String.valueOf(cost), null,
                        data -> Effects.describe(data, ability, player));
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

    @Override
    public int chooseNumberForKeywordCost(final SpellAbility ability, final Cost cost, final KeywordInterface keyword,
                                          final String prompt, final int max) {
        return delegate("keyword_cost", () -> super.chooseNumberForKeywordCost(ability, cost, keyword, prompt, max));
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
        return confirm(message, ability);
    }

    private boolean confirm(final String prompt, final SpellAbility ability) {
        final Question<Boolean> question = question("confirm", prompt);
        for (final boolean answer : new boolean[] {true, false}) {
            question.option(answer, answer ? "yes" : "no", answer ? "Yes" : "No", null, data -> {
                data.addProperty("ability", String.valueOf(ability));
                Effects.describe(data, ability, player);
            });
        }
        return question.askOne();
    }

    // ---- Choosing cards ----

    /** Asks for cards from a list that this player may look at. */
    private CardCollection chooseCards(final String kind, final String prompt, final SpellAbility ability,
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

    private static JsonArray ids(final List<Card> cards) {
        final JsonArray ids = new JsonArray();
        cards.forEach(card -> ids.add(card.getId()));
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

    // ---- Still made by Forge's AI, and counted ----

    @Override
    public <T extends GameEntity> T chooseSingleEntityForEffect(final FCollectionView<T> options,
            final DelayedReveal reveal, final SpellAbility ability, final String title, final boolean optional,
            final Player related, final Map<String, Object> params) {
        return delegate("choose_for_effect",
                () -> super.chooseSingleEntityForEffect(options, reveal, ability, title, optional, related, params));
    }

    @Override
    public <T extends GameEntity> List<T> chooseEntitiesForEffect(final FCollectionView<T> options, final int min,
            final int max, final DelayedReveal reveal, final SpellAbility ability, final String title,
            final Player related, final Map<String, Object> params) {
        return delegate("choose_for_effect",
                () -> super.chooseEntitiesForEffect(options, min, max, reveal, ability, title, related, params));
    }

    @Override
    public CardCollectionView chooseCardsForEffect(final CardCollectionView options, final SpellAbility ability,
            final String title, final int min, final int max, final boolean optional,
            final Map<String, Object> params) {
        return delegate("choose_for_effect",
                () -> super.chooseCardsForEffect(options, ability, title, min, max, optional, params));
    }

    @Override
    public Card chooseSingleCardForZoneChange(final ZoneType destination, final List<ZoneType> origin,
            final SpellAbility ability, final CardCollection options, final DelayedReveal reveal, final String prompt,
            final boolean optional, final Player decider) {
        return delegate("search", () -> super.chooseSingleCardForZoneChange(destination, origin, ability, options,
                reveal, prompt, optional, decider));
    }

    @Override
    public boolean playSaFromPlayEffect(final SpellAbility ability) {
        return delegate("free_cast", () -> super.playSaFromPlayEffect(ability));
    }

    @Override
    public boolean payCostToPreventEffect(final Cost cost, final SpellAbility ability, final boolean alreadyPaid,
            final FCollectionView<Player> payers) {
        return delegate("pay_to_prevent", () -> super.payCostToPreventEffect(cost, ability, alreadyPaid, payers));
    }

    @Override
    public boolean confirmReplacementEffect(final ReplacementEffect effect, final SpellAbility ability,
            final GameEntity affected, final String prompt) {
        return delegate("replacement_effect",
                () -> super.confirmReplacementEffect(effect, ability, affected, prompt));
    }

    @Override
    public int chooseNumber(final SpellAbility ability, final String title, final int min, final int max) {
        return delegate("number_for_effect", () -> super.chooseNumber(ability, title, min, max));
    }

    @Override
    public boolean chooseBinary(final SpellAbility ability, final String prompt, final BinaryChoiceType kind,
            final Boolean standard) {
        return delegate("binary_for_effect", () -> super.chooseBinary(ability, prompt, kind, standard));
    }

    @Override
    public Map<Card, Integer> assignCombatDamage(final Card attacker, final CardCollectionView blockers,
            final CardCollectionView remaining, final int damage, final GameEntity defender, final boolean override) {
        if (blockers.size() < 2 && !attacker.hasKeyword(Keyword.TRAMPLE)) {
            return super.assignCombatDamage(attacker, blockers, remaining, damage, defender, override);
        }
        return delegate("combat_damage",
                () -> super.assignCombatDamage(attacker, blockers, remaining, damage, defender, override));
    }

    // ---- Words ----

    private String name(final Card card) {
        return StateJson.card(card, player).get("name").getAsString();
    }

    private String nameAndSide(final Card card, final boolean mine) {
        return name(card) + (mine ? " (mine)" : " (opponent's)");
    }
}
