// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import com.google.common.collect.ListMultimap;

import forge.LobbyPlayer;
import forge.ai.AiCache;
import forge.ai.PlayerControllerAi;
import forge.card.ColorSet;
import forge.card.ICardFace;
import forge.card.mana.ManaCost;
import forge.card.mana.ManaCostShard;
import forge.game.Game;
import forge.game.GameEntity;
import forge.game.GameObject;
import forge.game.card.Card;
import forge.game.card.CardCollection;
import forge.game.card.CardCollectionView;
import forge.game.card.CardState;
import forge.game.card.CounterType;
import forge.game.cost.Cost;
import forge.game.keyword.Keyword;
import forge.game.keyword.KeywordInterface;
import forge.game.player.DelayedReveal;
import forge.game.player.Player;
import forge.game.replacement.ReplacementEffect;
import forge.game.spellability.SpellAbility;
import forge.game.spellability.TargetChoices;
import forge.game.zone.ZoneType;
import forge.util.collect.FCollectionView;

import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.function.Predicate;
import java.util.function.Supplier;

/**
 * Forge's AI, sitting in for the bot and keeping count.
 *
 * Forge asks a player dozens of kinds of questions. {@link ExternalController} passes the ones that matter most to the
 * bot. The rest end up here, where the AI answers them and each answer is counted in `delegated`, because a win rate
 * means little if the AI made many of the bot's choices. A question with only one possible answer is not counted.
 * To hand a question to the bot, override it in ExternalController. docs/architecture.md lists the counts.
 */
abstract class CountedAi extends PlayerControllerAi {
    /** Decisions that Forge's AI made for the bot, by kind. */
    private final Map<String, Integer> delegated;
    private final Thread gameThread = Thread.currentThread();
    /** Above zero while Forge's AI is thinking; whatever it asks this controller then is its own business. */
    private int aiDepth;

    CountedAi(final Game game, final Player player, final LobbyPlayer lobby, final Map<String, Integer> delegated) {
        super(game, player, lobby);
        this.delegated = delegated;
    }

    /**
     * Whether a question is for the bot. Forge's AI copies games to look ahead and thinks on threads of its own; those
     * copies and threads must never reach the bot.
     */
    final boolean botDecides() {
        return aiDepth == 0 && !getGame().isSimulationCopy() && Thread.currentThread() == gameThread;
    }

    final <T> T withAi(final Supplier<T> decision) {
        if (aiDepth == 0) {
            // Forge keeps what its AI works out in one global cache, and empties that only when the AI looks for a
            // play. Without this, answers would be out of date, and every game would stay in memory.
            AiCache.clear();
        }
        aiDepth++;
        try {
            return decision.get();
        } finally {
            aiDepth--;
        }
    }

    /** Lets Forge's AI decide something that the bot is not asked yet, and counts it. */
    final <T> T delegate(final String kind, final Supplier<T> decision) {
        return delegate(kind, true, decision);
    }

    /** The same, for questions that do not always leave something to choose. */
    final <T> T delegate(final String kind, final boolean realChoice, final Supplier<T> decision) {
        if (realChoice && botDecides()) {
            delegated.merge(kind, 1, Integer::sum);
        }
        return withAi(decision);
    }

    // ---- Cards and players for an effect ----

    @Override
    public <T extends GameEntity> T chooseSingleEntityForEffect(final FCollectionView<T> options,
            final DelayedReveal reveal, final SpellAbility ability, final String title, final boolean optional,
            final Player related, final Map<String, Object> params) {
        return delegate("choose_for_effect", options.size() > 1 || optional && !options.isEmpty(),
                () -> super.chooseSingleEntityForEffect(options, reveal, ability, title, optional, related, params));
    }

    @Override
    public <T extends GameEntity> List<T> chooseEntitiesForEffect(final FCollectionView<T> options, final int min,
            final int max, final DelayedReveal reveal, final SpellAbility ability, final String title,
            final Player related, final Map<String, Object> params) {
        return delegate("choose_for_effect", options.size() > min && max > 0,
                () -> super.chooseEntitiesForEffect(options, min, max, reveal, ability, title, related, params));
    }

    @Override
    public CardCollectionView chooseCardsForEffect(final CardCollectionView options, final SpellAbility ability,
            final String title, final int min, final int max, final boolean optional,
            final Map<String, Object> params) {
        return delegate("choose_for_effect", (optional || options.size() > min) && !options.isEmpty() && max > 0,
                () -> super.chooseCardsForEffect(options, ability, title, min, max, optional, params));
    }

    @Override
    public CardCollection chooseCardsForEffectMultiple(final Map<String, CardCollection> options,
            final SpellAbility ability, final String title, final boolean optional) {
        return delegate("choose_for_effect",
                () -> super.chooseCardsForEffectMultiple(options, ability, title, optional));
    }

    @Override
    public CardCollectionView choosePermanentsToDestroy(final SpellAbility ability, final int min, final int max,
            final CardCollectionView valid, final String message) {
        return delegate("choose_for_effect", valid.size() > min,
                () -> super.choosePermanentsToDestroy(ability, min, max, valid, message));
    }

    @Override
    public CardCollectionView chooseCardsToDiscardUnlessType(final int count, final CardCollectionView hand,
            final String[] types, final SpellAbility ability) {
        return delegate("choose_for_effect", hand.size() > count,
                () -> super.chooseCardsToDiscardUnlessType(count, hand, types, ability));
    }

    @Override
    public CardCollectionView chooseCardsToRevealFromHand(final int min, final int max,
                                                          final CardCollectionView valid) {
        return delegate("choose_for_effect", !valid.isEmpty(),
                () -> super.chooseCardsToRevealFromHand(min, max, valid));
    }

    @Override
    public SpellAbility chooseSingleSpellForEffect(final List<SpellAbility> spells, final SpellAbility ability,
            final String title, final Map<String, Object> params) {
        return delegate("choose_for_effect", spells.size() > 1,
                () -> super.chooseSingleSpellForEffect(spells, ability, title, params));
    }

    @Override
    public TargetChoices chooseNewTargetsFor(final SpellAbility ability, final Predicate<GameObject> filter,
                                             final boolean optional) {
        return delegate("choose_for_effect", () -> super.chooseNewTargetsFor(ability, filter, optional));
    }

    @Override
    public Card chooseSingleCardForZoneChange(final ZoneType destination, final List<ZoneType> origin,
            final SpellAbility ability, final CardCollection options, final DelayedReveal reveal, final String prompt,
            final boolean optional, final Player decider) {
        return delegate("search", options.size() > 1 || optional && !options.isEmpty(),
                () -> super.chooseSingleCardForZoneChange(destination, origin, ability, options, reveal, prompt,
                        optional, decider));
    }

    @Override
    public List<Card> chooseCardsForZoneChange(final ZoneType destination, final List<ZoneType> origin,
            final SpellAbility ability, final CardCollection options, final int min, final int max,
            final DelayedReveal reveal, final String prompt, final Player decider) {
        return delegate("search", options.size() > min && max > 0,
                () -> super.chooseCardsForZoneChange(destination, origin, ability, options, min, max, reveal, prompt,
                        decider));
    }

    // ---- Costs ----

    @Override
    public CardCollectionView chooseCardsToDelve(final int generic, final CardCollection graveyard) {
        return delegate("cost_cards", !graveyard.isEmpty(), () -> super.chooseCardsToDelve(generic, graveyard));
    }

    @Override
    public Map<Card, ManaCostShard> chooseCardsForConvokeOrImprovise(final SpellAbility ability, final ManaCost cost,
            final CardCollectionView untapped, final boolean artifacts, final boolean creatures, final Integer most) {
        return delegate("cost_cards", !untapped.isEmpty(),
                () -> super.chooseCardsForConvokeOrImprovise(ability, cost, untapped, artifacts, creatures, most));
    }

    @Override
    public int chooseNumberForKeywordCost(final SpellAbility ability, final Cost cost, final KeywordInterface keyword,
                                          final String prompt, final int max) {
        return delegate("keyword_cost", max > 0,
                () -> super.chooseNumberForKeywordCost(ability, cost, keyword, prompt, max));
    }

    @Override
    public boolean payCostToPreventEffect(final Cost cost, final SpellAbility ability, final boolean alreadyPaid,
            final FCollectionView<Player> payers) {
        return delegate("pay_to_prevent", () -> super.payCostToPreventEffect(cost, ability, alreadyPaid, payers));
    }

    @Override
    public boolean payCombatCost(final Card card, final Cost cost, final SpellAbility ability, final String prompt) {
        return delegate("pay_to_prevent", () -> super.payCombatCost(card, cost, ability, prompt));
    }

    @Override
    public boolean payCostDuringRoll(final Cost cost, final SpellAbility ability) {
        return delegate("pay_to_prevent", () -> super.payCostDuringRoll(cost, ability));
    }

    // ---- Combat ----

    @Override
    public Map<Card, Integer> assignCombatDamage(final Card attacker, final CardCollectionView blockers,
            final CardCollectionView remaining, final int damage, final GameEntity defender, final boolean override) {
        return delegate("combat_damage", blockers.size() > 1 || attacker.hasKeyword(Keyword.TRAMPLE),
                () -> super.assignCombatDamage(attacker, blockers, remaining, damage, defender, override));
    }

    @Override
    public List<Card> exertAttackers(final List<Card> attackers) {
        return delegate("other_choice", !attackers.isEmpty(), () -> super.exertAttackers(attackers));
    }

    @Override
    public List<Card> enlistAttackers(final List<Card> attackers) {
        return delegate("other_choice", !attackers.isEmpty(), () -> super.enlistAttackers(attackers));
    }

    // ---- Everything else ----

    @Override
    public boolean playSaFromPlayEffect(final SpellAbility ability) {
        return delegate("free_cast", () -> super.playSaFromPlayEffect(ability));
    }

    @Override
    public boolean confirmReplacementEffect(final ReplacementEffect effect, final SpellAbility ability,
            final GameEntity affected, final String prompt) {
        return delegate("replacement_effect",
                () -> super.confirmReplacementEffect(effect, ability, affected, prompt));
    }

    @Override
    public ReplacementEffect chooseSingleReplacementEffect(final List<ReplacementEffect> effects) {
        return delegate("replacement_effect", effects.size() > 1,
                () -> super.chooseSingleReplacementEffect(effects));
    }

    @Override
    public int chooseNumber(final SpellAbility ability, final String title, final int min, final int max) {
        return delegate("other_choice", max > min, () -> super.chooseNumber(ability, title, min, max));
    }

    @Override
    public boolean chooseBinary(final SpellAbility ability, final String prompt, final BinaryChoiceType kind,
            final Boolean standard) {
        return delegate("other_choice", () -> super.chooseBinary(ability, prompt, kind, standard));
    }

    @Override
    public boolean willPutCardOnTop(final Card card) {
        return delegate("other_choice", () -> super.willPutCardOnTop(card));
    }

    @Override
    public CardCollectionView orderMoveToZoneList(final CardCollectionView cards, final ZoneType destination,
                                                  final SpellAbility source) {
        return delegate("other_choice", cards.size() > 1 && destination == ZoneType.Library,
                () -> super.orderMoveToZoneList(cards, destination, source));
    }

    @Override
    public byte chooseColor(final String message, final SpellAbility ability, final ColorSet colors) {
        return delegate("other_choice", colors.countColors() > 1, () -> super.chooseColor(message, ability, colors));
    }

    @Override
    public ColorSet chooseColors(final String message, final SpellAbility ability, final int min, final int max,
                                 final ColorSet options) {
        return delegate("other_choice", () -> super.chooseColors(message, ability, min, max, options));
    }

    @Override
    public CounterType chooseCounterType(final List<CounterType> options, final SpellAbility ability,
                                         final String prompt, final Map<String, Object> params) {
        return delegate("other_choice", options.size() > 1,
                () -> super.chooseCounterType(options, ability, prompt, params));
    }

    @Override
    public String chooseKeywordForPump(final List<String> options, final SpellAbility ability, final String prompt,
                                       final Card target) {
        return delegate("other_choice", options.size() > 1,
                () -> super.chooseKeywordForPump(options, ability, prompt, target));
    }

    @Override
    public String chooseProtectionType(final SpellAbility ability, final List<String> choices) {
        return delegate("other_choice", choices.size() > 1, () -> super.chooseProtectionType(ability, choices));
    }

    @Override
    public String chooseSomeType(final String kind, final SpellAbility ability, final Collection<String> types,
                                 final boolean optional) {
        return delegate("other_choice", () -> super.chooseSomeType(kind, ability, types, optional));
    }

    @Override
    public String chooseCardName(final SpellAbility ability, final Predicate<ICardFace> filter, final String valid,
                                 final String message) {
        return delegate("other_choice", () -> super.chooseCardName(ability, filter, valid, message));
    }

    @Override
    public CardState chooseSingleCardState(final SpellAbility ability, final List<CardState> states,
                                           final String message, final Map<String, Object> params) {
        return delegate("other_choice", states.size() > 1,
                () -> super.chooseSingleCardState(ability, states, message, params));
    }

    @Override
    public boolean chooseCardsPile(final SpellAbility ability, final CardCollectionView one,
                                   final CardCollectionView other, final String faceUp) {
        return delegate("other_choice", () -> super.chooseCardsPile(ability, one, other, faceUp));
    }

    @Override
    public Object vote(final SpellAbility ability, final String prompt, final List<Object> options,
                       final ListMultimap<Object, Player> votes, final Player forPlayer, final boolean optional) {
        return delegate("other_choice", options.size() > 1,
                () -> super.vote(ability, prompt, options, votes, forPlayer, optional));
    }
}
