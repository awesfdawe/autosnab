from decimal import ROUND_CEILING, Decimal

from autosnab.models import (
    BaseUnit,
    CandidateJudgment,
    CatalogOffer,
    ClarificationOption,
    MatchTier,
    Number,
    OfferEvaluation,
    ParsedQuery,
    SearchResponse,
)

_UNIT_LABELS: dict[BaseUnit, str] = {
    "l": "л",
    "kg": "кг",
    "pcs": "шт",
}


def clean_number(value: Decimal | float) -> Number:
    rounded = round(float(value), 6)
    if abs(rounded - round(rounded)) < 1e-9:
        return int(round(rounded))
    return rounded


def _format_qty(value: Number, unit: BaseUnit) -> str:
    return f"{value} {_UNIT_LABELS[unit]}"


def evaluate_offer(
    offer: CatalogOffer,
    tier: MatchTier,
    needed_qty: float,
    reason: str,
) -> OfferEvaluation:
    needed_d = Decimal(str(needed_qty))
    pack_d = Decimal(str(offer.pack_quantity))
    packs = int((needed_d / pack_d).to_integral_value(rounding=ROUND_CEILING))
    actual_qty_d = pack_d * packs
    surplus_d = actual_qty_d - needed_d
    total_rub_d = Decimal(str(offer.pack_price_rub)) * packs
    return OfferEvaluation(
        offer=offer,
        tier=tier,
        packs=packs,
        actual_quantity=clean_number(actual_qty_d),
        surplus=clean_number(surplus_d),
        total_rub=clean_number(total_rub_d),
        has_enough_stock=packs <= offer.stock_packs,
        reason=reason,
    )


def _sort_key(item: OfferEvaluation) -> tuple[float, str]:
    return (float(item.total_rub), item.offer.offer_id)


def _build_match_explanation(best: OfferEvaluation, unit: BaseUnit) -> str:
    tier_label = "точное совпадение" if best.tier == "exact" else "разрешённый аналог"
    pack_size = clean_number(best.offer.pack_quantity)
    base = (
        f"Выбрано {tier_label}: {best.offer.offer_id} ({best.offer.name}, "
        f"поставщик {best.offer.supplier_id}) — {best.packs} уп. по "
        f"{_format_qty(pack_size, unit)} = {_format_qty(best.actual_quantity, unit)}, "
        f"итого {best.total_rub} ₽, излишек {_format_qty(best.surplus, unit)}."
    )
    if best.tier == "analog" and best.reason:
        return f"{base} Обоснование замены: {best.reason}"
    return base


def _build_comparison_note(
    alternatives: list[OfferEvaluation],
    unit: BaseUnit,
) -> str | None:
    if len(alternatives) < 2:
        return None
    best = alternatives[0]
    smaller_surplus = [
        alt for alt in alternatives[1:] if float(alt.surplus) < float(best.surplus)
    ]
    if not smaller_surplus:
        return None
    alt = min(
        smaller_surplus, key=lambda item: (float(item.surplus), float(item.total_rub))
    )
    diff_rub = clean_number(Decimal(str(alt.total_rub)) - Decimal(str(best.total_rub)))
    if float(diff_rub) <= 0:
        return None
    return (
        f"Вариант {alt.offer.offer_id} дороже на {diff_rub} ₽ "
        f"({alt.total_rub} ₽ вместо {best.total_rub} ₽), но даёт меньший излишек: "
        f"{_format_qty(alt.surplus, unit)} против {_format_qty(best.surplus, unit)}."
    )


def _build_no_match_explanation(
    parsed: ParsedQuery,
    insufficient_stock: list[OfferEvaluation],
) -> str:
    if parsed.quantity is None or parsed.quantity <= 0 or parsed.unit is None:
        if parsed.pack_count is not None and parsed.pack_count > 0:
            return (
                f"Указано {parsed.pack_count} уп., но не указан размер фасовки. "
                "Уточните фасовку (например: 1 кг или 500 г)."
            )
        return (
            parsed.unit_error
            or "Не удалось определить количество или единицу измерения."
        )
    if insufficient_stock:
        max_available = max(
            Decimal(str(item.offer.pack_quantity)) * item.offer.stock_packs
            for item in insufficient_stock
        )
        return (
            "Подходящее предложение отсутствует из-за недостаточного остатка: "
            f"требуется {_format_qty(clean_number(parsed.quantity), parsed.unit)}, "
            f"максимально доступно у одного поставщика — "
            f"{_format_qty(clean_number(max_available), parsed.unit)}."
        )
    return "Подходящий товар отсутствует в каталоге."


def build_clarification_options(
    parsed: ParsedQuery,
    candidates: list[CatalogOffer],
    decisions: list[CandidateJudgment],
) -> list[ClarificationOption]:
    candidates_by_id = {offer.offer_id: offer for offer in candidates}
    allow_analog = bool(parsed.allowed_substitutions)
    exact_offers: list[CatalogOffer] = []
    analog_offers: list[CatalogOffer] = []
    seen_ids: set[str] = set()

    for decision in decisions:
        if decision.offer_id in seen_ids:
            continue
        seen_ids.add(decision.offer_id)
        offer = candidates_by_id.get(decision.offer_id)
        if offer is None or offer.pack_quantity <= 0:
            continue
        if decision.tier == "reject":
            continue
        if decision.tier == "analog" and not allow_analog:
            continue
        if parsed.pack_count is not None and offer.stock_packs < parsed.pack_count:
            continue
        if decision.tier == "exact":
            exact_offers.append(offer)
        else:
            analog_offers.append(offer)

    chosen_pool = exact_offers if exact_offers else analog_offers
    chosen_pool.sort(
        key=lambda offer: (offer.pack_quantity, offer.pack_price_rub, offer.offer_id)
    )

    options: list[ClarificationOption] = []
    seen_sizes: set[tuple[float, BaseUnit]] = set()
    for offer in chosen_pool:
        size_key = (offer.pack_quantity, offer.base_unit)
        if size_key in seen_sizes:
            continue
        seen_sizes.add(size_key)
        pack_size = clean_number(offer.pack_quantity)
        label = _format_qty(pack_size, offer.base_unit)
        if parsed.pack_count is not None and parsed.pack_count > 0:
            follow_up = f"{parsed.pack_count} упаковок по {label}"
        else:
            follow_up = label
        options.append(
            ClarificationOption(
                label=label,
                pack_quantity=pack_size,
                unit=offer.base_unit,
                follow_up_query=follow_up,
                offer_id=offer.offer_id,
                offer_name=offer.name,
                pack_price_rub=clean_number(offer.pack_price_rub),
            )
        )
    return options


def collect_valid_evaluations(
    parsed: ParsedQuery,
    candidates: list[CatalogOffer],
    decisions: list[CandidateJudgment],
) -> tuple[list[OfferEvaluation], list[OfferEvaluation]]:
    if parsed.quantity is None or parsed.quantity <= 0 or parsed.unit is None:
        return [], []

    candidates_by_id = {offer.offer_id: offer for offer in candidates}
    allow_analog = bool(parsed.allowed_substitutions)

    exact_valid: list[OfferEvaluation] = []
    analog_valid: list[OfferEvaluation] = []
    insufficient_stock: list[OfferEvaluation] = []
    seen_ids: set[str] = set()

    for decision in decisions:
        if decision.offer_id in seen_ids:
            continue
        seen_ids.add(decision.offer_id)

        offer = candidates_by_id.get(decision.offer_id)
        if offer is None:
            continue
        if offer.base_unit != parsed.unit or offer.pack_quantity <= 0:
            continue
        if decision.tier == "reject":
            continue
        if decision.tier == "analog" and not allow_analog:
            continue

        evaluation = evaluate_offer(
            offer=offer,
            tier=decision.tier,
            needed_qty=parsed.quantity,
            reason=decision.reason,
        )
        if not evaluation.has_enough_stock:
            insufficient_stock.append(evaluation)
            continue

        if evaluation.tier == "exact":
            exact_valid.append(evaluation)
        else:
            analog_valid.append(evaluation)

    if exact_valid:
        return sorted(exact_valid, key=_sort_key), insufficient_stock
    if analog_valid:
        return sorted(analog_valid, key=_sort_key), insufficient_stock
    return [], insufficient_stock


def select_best_offers(
    query: str,
    parsed: ParsedQuery,
    candidates: list[CatalogOffer],
    decisions: list[CandidateJudgment],
) -> SearchResponse:
    if parsed.quantity is None or parsed.quantity <= 0 or parsed.unit is None:
        options = build_clarification_options(parsed, candidates, decisions)
        if parsed.pack_count is not None and parsed.pack_count > 0 and options:
            sizes_text = ", ".join(opt.label for opt in options)
            question = (
                f"Уточните размер одной упаковки для {parsed.pack_count} уп. "
                f"(доступные фасовки: {sizes_text})."
            )
        elif options:
            question = (
                "Укажите нужное количество и единицу измерения "
                "(или выберите подходящую фасовку ниже)."
            )
        else:
            question = (
                parsed.unit_error or "Укажите нужное количество и единицу измерения."
            )
        return SearchResponse(
            query=query,
            status="no_match",
            parsed_need=parsed,
            selected=None,
            alternatives=[],
            explanation=_build_no_match_explanation(parsed, []),
            needs_clarification=True,
            clarification_question=question,
            clarification_options=options,
        )

    ranked, insufficient_stock = collect_valid_evaluations(
        parsed, candidates, decisions
    )
    if ranked:
        best = ranked[0]
        top_three = ranked[:3]
        return SearchResponse(
            query=query,
            status=best.tier,
            parsed_need=parsed,
            selected=best,
            alternatives=top_three,
            explanation=_build_match_explanation(best, parsed.unit),
            comparison_note=_build_comparison_note(top_three, parsed.unit),
        )

    return SearchResponse(
        query=query,
        status="no_match",
        parsed_need=parsed,
        selected=None,
        alternatives=[],
        explanation=_build_no_match_explanation(parsed, insufficient_stock),
    )
