from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .matcher import Candidate


UNITS_RU = {"kg": "кг", "g": "г", "l": "л", "ml": "мл", "pcs": "шт", "des": "дес"}

VALUES_RU = {
    "processing": {
        "pasteurized": "пастеризованное",
        "uht": "ультрапастеризованное",
        "sterilized": "стерилизованное",
    },
    "state": {
        "chilled": "охлаждённое",
        "frozen": "замороженное",
        "fresh": "свежие",
        "canned": "консервированные",
    },
    "grain": {
        "wheat": "пшеничная",
        "rye": "ржаная",
        "corn": "кукурузная",
        "rice": "рисовая",
    },
    "grade": {
        "highest": "высший сорт",
        "first": "первый сорт",
        "second": "второй сорт",
    },
    "species": {
        "chicken": "куриное",
        "quail": "перепелиное",
        "turkey": "индейка",
        "duck": "утка",
    },
    "variety": {"plum": "сливовидные", "round": "круглые", "cherry": "черри"},
    "cut": {"breast": "грудка", "thigh": "бедро", "wing": "крыло", "leg": "голень"},
    "cheese_type": {
        "product": "сырный продукт",
        "cheese_product": "сырный продукт",
        "mozzarella": "моцарелла",
        "suluguni": "сулугуни",
        "parmesan": "пармезан",
        "cheddar": "чеддер",
    },
    "usage": {"pizza": "для пиццы", "brine": "в рассоле"},
    "oil_type": {
        "sunflower": "подсолнечное",
        "olive": "оливковое",
        "corn": "кукурузное",
        "rapeseed": "рапсовое",
    },
    "refining": {"refined": "рафинированное", "unrefined": "нерафинированное"},
    "rice_type": {
        "round": "круглозёрный",
        "round_grain": "круглозёрный",
        "long": "длиннозёрный",
        "long_grain": "длиннозёрный",
        "parboiled": "пропаренный",
        "basmati": "басмати",
        "jasmine": "жасмин",
    },
    "origin_type": {
        "dairy": "молочные",
        "plant": "растительные",
        "spread": "спред",
        "oat": "овсяное",
        "goat": "козье",
        "condensed": "сгущённое",
    },
    "lactose_free": {"true": "без лактозы", "false": "с лактозой"},
}

REASONS = {
    "unit_mismatch": "Единица запроса несовместима с единицей товара.",
    "insufficient_stock": "Ни у одного поставщика нет нужного количества целых упаковок.",
    "invalid_quantity": "Укажите положительное количество и единицу измерения.",
    "no_match": "В каталоге нет товара с указанными характеристиками.",
    "needs_clarification": "Уточните характеристику товара, чтобы рассчитать стоимость.",
}


def attribute_label(field: str, value: str) -> str:
    if field == "fat_pct":
        return f"{value.replace('.', ',')}%"
    if field == "egg_category":
        return value.replace("C", "С").replace("c", "С")
    return VALUES_RU.get(field, {}).get(value, "")


def explain(
    candidates: list[Candidate], reason: str = "no_match", *, minimum_pack: bool = False
) -> str:
    if not candidates:
        return REASONS[reason]
    best = candidates[0]
    label = (
        "Разрешённая замена, точного варианта в нужном количестве нет"
        if best.status == "analog"
        else "Точное совпадение"
    )
    result = (
        f"{label}. {best.name}, упаковок {best.packs} на сумму {best.total_rub:f} ₽."
    )
    if minimum_pack:
        result += (
            " Количество не указано, поэтому выбрана одна упаковка по минимальной цене."
        )
    if len(candidates) > 1:
        other = candidates[1]
        result += f" Следующий вариант {other.name} стоит {other.total_rub:f} ₽."
        if other.surplus < best.surplus:
            result += (
                f" У него меньше излишек на {best.surplus - other.surplus:f} "
                f"{UNITS_RU[best.unit]}."
            )
    return result
