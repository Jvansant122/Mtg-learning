// Copyright (C) 2027 the Mtg-learning contributors
// SPDX-License-Identifier: GPL-3.0-or-later

package mtglearning.bridge;

import forge.ai.AiCostDecision;
import forge.game.card.CardCollection;
import forge.game.card.CardCollectionView;
import forge.game.card.CardLists;
import forge.game.card.CardPredicates;
import forge.game.cost.CostBehold;
import forge.game.cost.CostBeholdExile;
import forge.game.cost.CostBlight;
import forge.game.cost.CostCollectEvidence;
import forge.game.cost.CostDiscard;
import forge.game.cost.CostEnlist;
import forge.game.cost.CostExert;
import forge.game.cost.CostExile;
import forge.game.cost.CostForage;
import forge.game.cost.CostGainControl;
import forge.game.cost.CostPutCardToLib;
import forge.game.cost.CostPutCounter;
import forge.game.cost.CostRemoveAnyCounter;
import forge.game.cost.CostRemoveCounter;
import forge.game.cost.CostReturn;
import forge.game.cost.CostReveal;
import forge.game.cost.CostSacrifice;
import forge.game.cost.CostTapType;
import forge.game.cost.CostUntapType;
import forge.game.cost.PaymentDecision;
import forge.game.player.Player;
import forge.game.spellability.SpellAbility;
import forge.game.zone.ZoneType;

import java.util.Set;
import java.util.function.Supplier;

/**
 * Chooses the cards that a cost takes. The bot picks what it discards, sacrifices and taps. Forge's AI still picks for
 * the other costs, such as cards to exile or counters to remove, and those are counted.
 */
final class BotCosts extends AiCostDecision {
    /** Discards that leave nothing to choose, and ones with a rule of their own. */
    private static final Set<String> SPECIAL_DISCARDS = Set.of("Hand", "Random", "LastDrawn");

    private final ExternalController controller;
    /** Cards already promised to an earlier part of the same cost. */
    private final CardCollection spent = new CardCollection();

    BotCosts(final ExternalController controller, final Player payer, final SpellAbility ability,
             final boolean effect) {
        super(payer, ability, effect);
        this.controller = controller;
    }

    @Override
    public PaymentDecision visit(final CostDiscard cost) {
        final String type = cost.getType();
        if (cost.payCostFromSource() || SPECIAL_DISCARDS.contains(type)) {
            return super.visit(cost);
        }
        if (type.contains("+")) {
            return delegate(() -> super.visit(cost));
        }
        return choose("discard", "Which cards do you discard to pay for " + source.getName() + "?",
                CardLists.getValidCards(player.getCardsIn(ZoneType.Hand), type.split(";"), player, source, ability),
                cost.getAbilityAmount(ability));
    }

    @Override
    public PaymentDecision visit(final CostSacrifice cost) {
        final String type = cost.getType();
        if (cost.payCostFromSource() || type.equals("OriginalHost")) {
            return super.visit(cost);
        }
        if (type.contains("+With") || cost.getAmount().equals("All")) {
            return delegate(() -> super.visit(cost));
        }
        final CardCollectionView able = CardLists.filter(player.getCardsIn(ZoneType.Battlefield),
                CardPredicates.canBeSacrificedBy(ability, isEffect()));
        return choose("sacrifice", "What do you sacrifice to pay for " + source.getName() + "?",
                CardLists.getValidCards(able, type.split(";"), player, source, ability),
                cost.getAbilityAmount(ability));
    }

    /** Creatures tapped as a cost, one at a time for costs such as crew that ask for a total power. */
    @Override
    public PaymentDecision visit(final CostTapType cost) {
        final String[] type = cost.getType().split("\\+withTotalPowerGE");
        if (type[0].equals("OriginalHost")) {
            return PaymentDecision.card(ability.getOriginalHost());
        }
        if (type[0].contains("sharesCreatureTypeWith")) {
            return delegate(() -> super.visit(cost));
        }
        final CardCollection able = CardLists.filter(
                CardLists.getValidCards(player.getCardsIn(ZoneType.Battlefield), type[0].split(";"), player, source,
                        ability),
                ability.isCrew() ? CardPredicates.CAN_CREW : CardPredicates.CAN_TAP);
        if (!cost.canTapSource) {
            able.remove(source);
        }
        final String prompt = "What do you tap to pay for " + source.getName() + "?";
        if (type.length == 1) {
            return choose("tap", prompt, able, cost.getAbilityAmount(ability));
        }
        able.removeAll(spent);
        final CardCollection chosen = new CardCollection();
        while (CardLists.getTotalPower(chosen, ability) < Integer.parseInt(type[1])) {
            final CardCollection more = controller.chooseCards("tap", prompt, ability, able, 1, 1);
            if (more.isEmpty()) {
                return null;
            }
            able.removeAll(more);
            chosen.addAll(more);
        }
        spent.addAll(chosen);
        return PaymentDecision.card(chosen);
    }

    private PaymentDecision choose(final String kind, final String prompt, final CardCollection from,
                                   final int amount) {
        from.removeAll(spent);
        if (from.size() < amount) {
            return null;
        }
        final CardCollection chosen = from.size() == amount ? from
                : controller.chooseCards(kind, prompt, ability, from, amount, amount);
        spent.addAll(chosen);
        return PaymentDecision.card(chosen);
    }

    /** Lets Forge's AI choose, and counts it if there was a card to choose. */
    private PaymentDecision delegate(final Supplier<PaymentDecision> decision) {
        final PaymentDecision made = controller.withAi(decision);
        if (made != null && made.cards != null && made.cards.stream().anyMatch(card -> !card.equals(source))) {
            controller.delegate("cost_cards", () -> null);
        }
        return made;
    }

    @Override
    public PaymentDecision visit(final CostBehold cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostBeholdExile cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostBlight cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostCollectEvidence cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostEnlist cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostExert cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostExile cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostForage cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostGainControl cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostPutCardToLib cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostPutCounter cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostRemoveAnyCounter cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostRemoveCounter cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostReturn cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostReveal cost) {
        return delegate(() -> super.visit(cost));
    }

    @Override
    public PaymentDecision visit(final CostUntapType cost) {
        return delegate(() -> super.visit(cost));
    }
}
