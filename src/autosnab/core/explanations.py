from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .matcher import Candidate


REASONS = {
    "unit_mismatch": "Единица запроса несовместима с единицей товара.",
    "insufficient_stock": "Ни у одного поставщика нет нужного количества целых упаковок.",
    "invalid_quantity": "Укажите положительное количество и единицу измерения.",
    "no_match": "В каталоге нет товара с указанными характеристиками.",
    "needs_clarification": "Уточните характеристику товара, чтобы рассчитать стоимость.",
}


def explain(candidates: list[Candidate], reason: str = "no_match") -> str:
    if not candidates:
        return REASONS[reason]
    best = candidates[0]
    label = (
        "Разрешённая замена, точного варианта в нужном количестве нет"
        if best.status == "analog"
        else "Точное совпадение"
    )
    result = f"{label}. {best.name} ({best.offer_id}), упаковок {best.packs} на сумму {best.total_rub:f} ₽."
    if len(candidates) > 1:
        other = candidates[1]
        result += f" Следующий вариант {other.name} ({other.offer_id}) стоит {other.total_rub:f} ₽."
        if other.surplus < best.surplus:
            result += f" У него меньше излишек на {best.surplus - other.surplus:f} {best.unit}."
    return result
