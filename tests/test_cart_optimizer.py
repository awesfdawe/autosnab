from decimal import Decimal

from autosnab.core.cart_optimizer import Tariff, optimize_cart
from autosnab.core.nlu import normalize_for_llm, parse_rules


def test_bonus_cart_uses_one_supplier() -> None:
    result = optimize_cart(
        [
            parse_rules(normalize_for_llm("12 л пастеризованного молока 3,2%")),
            parse_rules("45 куриных яиц с1"),
        ]
    )
    assert result.valid
    assert {item.supplier_id for item in result.items} == {"S3"}
    assert [(item.offer_id, item.packs, item.total_rub) for item in result.items] == [
        ("P011", 12, Decimal(1140)),
        ("P043", 1, Decimal(840)),
    ]
    assert result.subtotals == {"S3": Decimal(1980)}
    assert result.delivery_rub == 0
    assert result.total_rub == Decimal(1980)


def test_minimum_order_failure_returns_no_partial_cart() -> None:
    tariffs = {
        f"S{supplier}": Tariff(Decimal(100000), Decimal(0)) for supplier in range(1, 6)
    }
    result = optimize_cart(
        [parse_rules("молоко 1 л"), parse_rules("яйцо с1 1 шт")], tariffs
    )
    assert not result.valid
    assert not result.items
    assert not result.subtotals
    assert result.total_rub is None
