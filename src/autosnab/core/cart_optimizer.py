from collections.abc import Mapping, Sequence
from decimal import Decimal

import msgspec

from .matcher import Candidate, evaluate
from .nlu import ParsedRequest


class Tariff(msgspec.Struct, frozen=True):
    min_order_rub: Decimal
    delivery_rub: Decimal


DEFAULT_TARIFFS = {
    "S1": Tariff(Decimal(600), Decimal(200)),
    "S2": Tariff(Decimal(600), Decimal(350)),
    "S3": Tariff(Decimal(1000), Decimal(0)),
    "S4": Tariff(Decimal(1000), Decimal(300)),
    "S5": Tariff(Decimal(0), Decimal(0)),
}


class CartResult(msgspec.Struct):
    valid: bool
    items: list[Candidate]
    subtotals: dict[str, Decimal]
    delivery_rub: Decimal | None
    total_rub: Decimal | None
    reason: str | None


def optimize_cart(
    requests: Sequence[ParsedRequest], tariffs: Mapping[str, Tariff] | None = None
) -> CartResult:
    rates = DEFAULT_TARIFFS | dict(tariffs or {})
    if any(t.min_order_rub < 0 or t.delivery_rub < 0 for t in rates.values()):
        raise ValueError("Тарифы должны быть неотрицательными.")
    choices = [evaluate(request, "batch")[1] for request in requests]
    if not choices or not all(choices):
        return CartResult(
            False,
            [],
            {},
            None,
            None,
            "Не для всех позиций найдены доступные предложения.",
        )
    remaining = [Decimal(0)] * (len(choices) + 1)
    capacity = [{} for _ in range(len(choices) + 1)]
    for i in reversed(range(len(choices))):
        remaining[i] = remaining[i + 1] + min(c.total_rub for c in choices[i])
        for supplier in rates:
            maximum = max(
                (c.total_rub for c in choices[i] if c.supplier_id == supplier),
                default=Decimal(0),
            )
            capacity[i][supplier] = capacity[i + 1].get(supplier, 0) + maximum
    subtotals: dict[str, Decimal] = {}
    items: list[Candidate] = []
    best: tuple[Decimal, Decimal, tuple[str, ...]] | None = None
    result = CartResult(
        False,
        [],
        {},
        None,
        None,
        "Полная корзина не удовлетворяет минимальным суммам заказов поставщиков.",
    )

    def visit(i: int, total: Decimal, delivery: Decimal) -> None:
        nonlocal best, result
        if best and total + remaining[i] > best[0]:
            return
        if any(
            value + capacity[i].get(s, 0) < rates[s].min_order_rub
            for s, value in subtotals.items()
        ):
            return
        if i == len(choices):
            key = (total, delivery, tuple(c.offer_id for c in items))
            if best is None or key < best:
                best = key
                result = CartResult(
                    True, items.copy(), subtotals.copy(), delivery, total, None
                )
            return
        for candidate in choices[i]:
            supplier = candidate.supplier_id
            previous = subtotals.get(supplier)
            fee = rates[supplier].delivery_rub if previous is None else Decimal(0)
            subtotals[supplier] = (previous or Decimal(0)) + candidate.total_rub
            items.append(candidate)
            visit(i + 1, total + candidate.total_rub + fee, delivery + fee)
            items.pop()
            if previous is None:
                del subtotals[supplier]
            else:
                subtotals[supplier] = previous

    visit(0, Decimal(0), Decimal(0))
    return result
