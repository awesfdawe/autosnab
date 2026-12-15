from decimal import Decimal

from msgspec.structs import replace

from autosnab.core import matcher
from autosnab.core.nlu import parse_rules
from autosnab.core.search import catalog


def test_pack_count_uses_exact_arithmetic() -> None:
    offer = replace(catalog()[0], pack_quantity=Decimal("0.1"), stock_packs=3)
    result = matcher.price(offer, Decimal("0.1") + Decimal("0.2"), "exact")
    assert result is not None
    assert result.packs == 3
    assert result.surplus == 0


def test_butter_chooses_lowest_total_price() -> None:
    result, candidates = matcher.evaluate(
        parse_rules("масло сливочное 82.5% 750 г"), "batch"
    )
    assert result.selected is not None
    assert result.selected.offer_id == "P022"
    prices = {offer.offer_id: offer.total_rub for offer in candidates}
    assert prices["P022"] == Decimal(920)
    assert prices["P021"] == Decimal(945)


def test_equal_price_prefers_smallest_offer_id(monkeypatch) -> None:
    offer = next(offer for offer in catalog() if offer.offer_id == "P022")
    monkeypatch.setattr(
        matcher, "search", lambda *_: [offer, replace(offer, offer_id="P021")]
    )
    result, _ = matcher.evaluate(parse_rules("масло сливочное 82.5% 750 г"), "batch")
    assert result.selected is not None
    assert result.selected.offer_id == "P021"


def test_milk_with_incompatible_unit() -> None:
    result, _ = matcher.evaluate(parse_rules("молоко 200 г"), "interactive")
    assert result.status == "no_match"
    assert result.reason == "unit_mismatch"


def test_insufficient_stock_does_not_trigger_clarification() -> None:
    result, _ = matcher.evaluate(parse_rules("молоко 100000 л"), "interactive")
    assert result.status == "no_match"
    assert result.reason == "insufficient_stock"
    assert not result.facets
