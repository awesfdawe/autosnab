import asyncio
from collections.abc import Awaitable
from decimal import Decimal

import pytest

from autosnab.core import nlu
from autosnab.core.matcher import evaluate
from autosnab.core.search import search


@pytest.mark.parametrize(
    ("query", "unit", "field", "excluded"),
    [
        ("молоко 1 л", "l", "origin_type", {"oat", "condensed"}),
        ("масло сливочное 1 кг", "kg", "origin_type", {"spread"}),
        ("сливки 1 л", "l", "origin_type", {"plant"}),
        ("моцарелла для пиццы 1 кг", "kg", "cheese_type", {"product"}),
    ],
)
def test_search_penalizes_unrequested_modifiers(
    query: str, unit: str, field: str, excluded: set[str]
) -> None:
    parsed = nlu.parse_rules(query)
    offers = search(parsed, unit)
    assert offers
    assert all(offer.attrs.get(field) not in excluded for offer in offers)
    if parsed.category_hint == "cheese":
        result, candidates = evaluate(parsed, "batch")
        assert result.selected is not None
        by_id = {offer.offer_id: offer for offer in offers}
        assert all(
            by_id[candidate.offer_id].attrs["usage"] == "pizza"
            for candidate in candidates
        )


@pytest.mark.parametrize(
    ("query", "core", "unit"),
    [("маслао 500г", "масло сливочное", "g"), ("молко 1л", "молоко", "l")],
)
def test_offline_typos(
    monkeypatch: pytest.MonkeyPatch, query: str, core: str, unit: str
) -> None:
    monkeypatch.setenv("LLM_API_KEY", "")
    requests, telemetry = asyncio.run(nlu.parse_batch([query]))
    parsed = requests[0]
    assert parsed.product_core == core
    assert parsed.unit == unit
    assert telemetry.tokens_used == 0
    assert telemetry.llm_error is None
    result, _ = evaluate(parsed, "batch")
    assert result.selected is not None
    assert result.selected.total_rub > Decimal(0)


def test_garbage_produces_no_match() -> None:
    result, _ = evaluate(nlu.parse_rules("айфон 1 шт"), "interactive")
    assert result.status == "no_match"
    assert result.selected is None
    assert not result.facets


def test_facet_distinguishes_single_value_from_multiple_values() -> None:
    result, _ = evaluate(nlu.parse_rules("молоко 1 л"), "interactive")
    assert result.status == "needs_clarification"
    assert len(result.facets[-1].options) > 1

    single, _ = evaluate(nlu.parse_rules("масло сливочное 82.5% 750 г"), "interactive")
    assert single.status == "exact"


def test_llm_failure_is_visible_and_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def unavailable(*args: object) -> Awaitable[None]:
        raise TimeoutError

    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setattr(nlu, "extract_batch", unavailable)
    requests, telemetry = asyncio.run(nlu.parse_batch(["молко 17 л"]))
    assert requests[0].product_core == "молоко"
    assert telemetry.llm_error == "TimeoutError"
    assert telemetry.tokens_used == 0
