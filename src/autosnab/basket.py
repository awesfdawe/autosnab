from decimal import Decimal

from autosnab.models import (
    BasketLineResult,
    BasketResponse,
    OfferEvaluation,
    ParsedQuery,
    SupplierOrder,
    SupplierTariff,
)
from autosnab.selector import clean_number

DEFAULT_SUPPLIER_TARIFFS: tuple[SupplierTariff, ...] = (
    SupplierTariff(supplier_id="S1", min_order_rub=600, delivery_rub=200),
    SupplierTariff(supplier_id="S2", min_order_rub=600, delivery_rub=350),
    SupplierTariff(supplier_id="S3", min_order_rub=1000, delivery_rub=0),
    SupplierTariff(supplier_id="S4", min_order_rub=1000, delivery_rub=300),
    SupplierTariff(supplier_id="S5", min_order_rub=0, delivery_rub=0),
)


def resolve_tariffs(custom: list[SupplierTariff] | None) -> list[SupplierTariff]:
    by_id = {item.supplier_id: item for item in DEFAULT_SUPPLIER_TARIFFS}
    if custom:
        for item in custom:
            by_id[item.supplier_id] = item
    return sorted(by_id.values(), key=lambda item: item.supplier_id)


def _solve_exact(
    candidates_per_item: list[list[OfferEvaluation]],
    tariff_map: dict[str, SupplierTariff],
) -> list[OfferEvaluation] | None:
    count = len(candidates_per_item)
    if count == 0:
        return None

    sorted_lists = [
        sorted(cands, key=lambda c: (float(c.total_rub), c.offer.offer_id))
        for cands in candidates_per_item
    ]
    suffix_min_goods: list[Decimal] = [Decimal("0")] * (count + 1)
    for idx in range(count - 1, -1, -1):
        cheapest = Decimal(str(sorted_lists[idx][0].total_rub))
        suffix_min_goods[idx] = suffix_min_goods[idx + 1] + cheapest

    all_suppliers = {cand.offer.supplier_id for cands in sorted_lists for cand in cands}
    suffix_max_supplier: dict[str, list[Decimal]] = {}
    for supplier_id in all_suppliers:
        arr = [Decimal("0")] * (count + 1)
        for idx in range(count - 1, -1, -1):
            best_for_s = max(
                (
                    Decimal(str(cand.total_rub))
                    for cand in sorted_lists[idx]
                    if cand.offer.supplier_id == supplier_id
                ),
                default=Decimal("0"),
            )
            arr[idx] = arr[idx + 1] + best_for_s
        suffix_max_supplier[supplier_id] = arr

    best_key: tuple[Decimal, Decimal, tuple[str, ...]] | None = None
    best_choice: list[OfferEvaluation] | None = None
    goods_by_supplier: dict[str, Decimal] = {}
    chosen: list[OfferEvaluation] = []

    def _search(idx: int, goods_sum: Decimal, delivery_so_far: Decimal) -> None:
        nonlocal best_key, best_choice

        if best_key is not None:
            lower_bound = goods_sum + suffix_min_goods[idx] + delivery_so_far
            if lower_bound > best_key[0]:
                return

        for supplier_id, current_amount in goods_by_supplier.items():
            if current_amount <= 0:
                continue
            tariff = tariff_map.get(supplier_id)
            min_order = Decimal(str(tariff.min_order_rub)) if tariff else Decimal("0")
            if current_amount < min_order:
                max_possible = current_amount + suffix_max_supplier[supplier_id][idx]
                if max_possible < min_order:
                    return

        if idx == count:
            grand_total = goods_sum + delivery_so_far
            key = (
                grand_total,
                delivery_so_far,
                tuple(item.offer.offer_id for item in chosen),
            )
            if best_key is None or key < best_key:
                best_key = key
                best_choice = list(chosen)
            return

        for cand in sorted_lists[idx]:
            supplier_id = cand.offer.supplier_id
            prev_amount = goods_by_supplier.get(supplier_id, Decimal("0"))
            added_delivery = Decimal("0")
            if prev_amount == 0:
                tariff = tariff_map.get(supplier_id)
                added_delivery = (
                    Decimal(str(tariff.delivery_rub)) if tariff else Decimal("0")
                )
            amount = Decimal(str(cand.total_rub))
            goods_by_supplier[supplier_id] = prev_amount + amount
            chosen.append(cand)
            _search(idx + 1, goods_sum + amount, delivery_so_far + added_delivery)
            chosen.pop()
            if prev_amount == 0:
                del goods_by_supplier[supplier_id]
            else:
                goods_by_supplier[supplier_id] = prev_amount

    _search(0, Decimal("0"), Decimal("0"))
    return best_choice


def optimize_basket(
    item_entries: list[tuple[str, ParsedQuery, list[OfferEvaluation], str | None]],
    tariffs: list[SupplierTariff] | None = None,
) -> BasketResponse:
    tariffs_used = resolve_tariffs(tariffs)
    tariff_map = {item.supplier_id: item for item in tariffs_used}

    if not item_entries:
        return BasketResponse(
            status="no_valid_basket",
            items=[],
            supplier_orders=[],
            goods_total_rub=None,
            delivery_total_rub=None,
            grand_total_rub=None,
            explanation="Список позиций для корзины пуст.",
            tariffs_used=tariffs_used,
        )

    missing_items: list[BasketLineResult] = []
    for item_query, parsed, evaluations, error_text in item_entries:
        if not evaluations:
            missing_items.append(
                BasketLineResult(
                    item_query=item_query,
                    status="no_match",
                    parsed_need=parsed,
                    selected=None,
                    candidates_count=0,
                    error=error_text or "Подходящее предложение не найдено.",
                )
            )

    if missing_items:
        all_lines: list[BasketLineResult] = []
        for item_query, parsed, evaluations, error_text in item_entries:
            best = evaluations[0] if evaluations else None
            all_lines.append(
                BasketLineResult(
                    item_query=item_query,
                    status=best.tier if best else "no_match",
                    parsed_need=parsed,
                    selected=None,
                    candidates_count=len(evaluations),
                    error=None if evaluations else (error_text or "Не найдено."),
                )
            )
        reasons = "; ".join(
            f"«{item.item_query}»: {item.error}" for item in missing_items
        )
        return BasketResponse(
            status="no_valid_basket",
            items=all_lines,
            supplier_orders=[],
            goods_total_rub=None,
            delivery_total_rub=None,
            grand_total_rub=None,
            explanation=(
                "Невозможно собрать полный заказ (частичная корзина не допускается): "
                f"{reasons}"
            ),
            tariffs_used=tariffs_used,
        )

    candidates_per_item = [entry[2] for entry in item_entries]
    best_choice = _solve_exact(candidates_per_item, tariff_map)

    if best_choice is None:
        lines_no_min = [
            BasketLineResult(
                item_query=item_query,
                status=evaluations[0].tier,
                parsed_need=parsed,
                selected=None,
                candidates_count=len(evaluations),
                error="Не удалось пройти минимальную сумму заказа у поставщиков.",
            )
            for item_query, parsed, evaluations, _ in item_entries
        ]
        cheapest_warnings = []
        for item_query, _, evaluations, _ in item_entries:
            cheapest = evaluations[0]
            tariff = tariff_map.get(cheapest.offer.supplier_id)
            if tariff and float(cheapest.total_rub) < float(tariff.min_order_rub):
                cheapest_warnings.append(
                    f"«{item_query}» ({cheapest.offer.offer_id} у "
                    f"{cheapest.offer.supplier_id}: {cheapest.total_rub} ₽ < "
                    f"минимум {tariff.min_order_rub} ₽)"
                )
        detail = (
            f" Самые дешёвые варианты не проходят минимум: {'; '.join(cheapest_warnings)}."
            if cheapest_warnings
            else ""
        )
        return BasketResponse(
            status="no_valid_basket",
            items=lines_no_min,
            supplier_orders=[],
            goods_total_rub=None,
            delivery_total_rub=None,
            grand_total_rub=None,
            explanation=(
                "Ни одна комбинация поставщиков не удовлетворяет минимальным суммам "
                f"заказа.{detail}"
            ),
            tariffs_used=tariffs_used,
        )

    line_results: list[BasketLineResult] = []
    grouped: dict[str, list[BasketLineResult]] = {}
    for (item_query, parsed, evaluations, _), chosen in zip(
        item_entries, best_choice, strict=True
    ):
        line = BasketLineResult(
            item_query=item_query,
            status=chosen.tier,
            parsed_need=parsed,
            selected=chosen,
            candidates_count=len(evaluations),
            error=None,
        )
        line_results.append(line)
        grouped.setdefault(chosen.offer.supplier_id, []).append(line)

    supplier_orders: list[SupplierOrder] = []
    goods_total_d = Decimal("0")
    delivery_total_d = Decimal("0")

    for supplier_id in sorted(grouped):
        supplier_lines = grouped[supplier_id]
        goods_d = sum(
            (
                Decimal(str(line.selected.total_rub))
                for line in supplier_lines
                if line.selected
            ),
            Decimal("0"),
        )
        tariff = tariff_map.get(supplier_id)
        min_order_rub = tariff.min_order_rub if tariff else 0
        delivery_d = Decimal(str(tariff.delivery_rub)) if tariff else Decimal("0")
        subtotal_d = goods_d + delivery_d
        goods_total_d += goods_d
        delivery_total_d += delivery_d
        supplier_orders.append(
            SupplierOrder(
                supplier_id=supplier_id,
                items=supplier_lines,
                goods_rub=clean_number(goods_d),
                min_order_rub=min_order_rub,
                delivery_rub=clean_number(delivery_d),
                subtotal_rub=clean_number(subtotal_d),
            )
        )

    grand_total_d = goods_total_d + delivery_total_d
    suppliers_summary = ", ".join(
        f"{order.supplier_id}: товары {order.goods_rub} ₽ + доставка {order.delivery_rub} ₽"
        for order in supplier_orders
    )
    explanation = (
        f"Найден самый дешёвый полный заказ ({suppliers_summary}). "
        f"Товары: {clean_number(goods_total_d)} ₽, "
        f"доставка: {clean_number(delivery_total_d)} ₽, "
        f"итого: {clean_number(grand_total_d)} ₽."
    )
    return BasketResponse(
        status="ok",
        items=line_results,
        supplier_orders=supplier_orders,
        goods_total_rub=clean_number(goods_total_d),
        delivery_total_rub=clean_number(delivery_total_d),
        grand_total_rub=clean_number(grand_total_d),
        explanation=explanation,
        tariffs_used=tariffs_used,
    )
