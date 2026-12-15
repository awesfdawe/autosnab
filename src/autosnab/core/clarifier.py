from collections.abc import Iterable
from decimal import Decimal
from typing import Literal

import msgspec

from .explanations import attribute_label
from .search import Offer


class Option(msgspec.Struct):
    value: str
    min_pack_price: Decimal
    label: str = ""


class Resolution(msgspec.Struct):
    attr_name: str
    status: Literal["resolved_single", "needs_clarification", "no_attr_data"]
    options: list[Option]


def resolve_attribute_from_catalog(
    in_stock_candidates: Iterable[Offer], attr_name: str
) -> Resolution:
    prices: dict[str, Decimal] = {}
    for offer in in_stock_candidates:
        if offer.stock_packs > 0 and (value := offer.attrs.get(attr_name)):
            prices[value] = min(
                prices.get(value, offer.pack_price_rub), offer.pack_price_rub
            )
    options = sorted(
        (
            Option(value, price, attribute_label(attr_name, value))
            for value, price in prices.items()
        ),
        key=lambda x: (x.min_pack_price, x.value),
    )
    if not options:
        return Resolution(attr_name, "no_attr_data", [])
    return Resolution(
        attr_name,
        "resolved_single" if len(options) == 1 else "needs_clarification",
        options,
    )
