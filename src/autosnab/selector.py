from decimal import ROUND_CEILING, Decimal

from autosnab.models import (
    BaseUnit,
    CandidateJudgment,
    CatalogOffer,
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


def _evaluate_offer(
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


def _build_no_match_explanation(
    parsed: ParsedQuery,
    insufficient_stock: list[OfferEvaluation],
) -> str:
    if parsed.quantity is None or parsed.quantity <= 0 or parsed.unit is None:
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


def select_best_offers(
    query: str,
    parsed: ParsedQuery,
    candidates: list[CatalogOffer],
    decisions: list[CandidateJudgment],
) -> SearchResponse:
    if parsed.quantity is None or parsed.quantity <= 0 or parsed.unit is None:
        return SearchResponse(
            query=query,
            status="no_match",
            parsed_need=parsed,
            selected=None,
            alternatives=[],
            explanation=_build_no_match_explanation(parsed, []),
        )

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

        evaluation = _evaluate_offer(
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
        ranked = sorted(exact_valid, key=_sort_key)
        best = ranked[0]
        return SearchResponse(
            query=query,
            status="exact",
            parsed_need=parsed,
            selected=best,
            alternatives=ranked[:3],
            explanation=_build_match_explanation(best, parsed.unit),
        )

    if analog_valid:
        ranked = sorted(analog_valid, key=_sort_key)
        best = ranked[0]
        return SearchResponse(
            query=query,
            status="analog",
            parsed_need=parsed,
            selected=best,
            alternatives=ranked[:3],
            explanation=_build_match_explanation(best, parsed.unit),
        )

    return SearchResponse(
        query=query,
        status="no_match",
        parsed_need=parsed,
        selected=None,
        alternatives=[],
        explanation=_build_no_match_explanation(parsed, insufficient_stock),
    )
