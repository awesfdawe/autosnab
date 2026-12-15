from collections.abc import Sequence
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from math import ceil
from typing import Literal

import msgspec

from .clarifier import Resolution, resolve_attribute_from_catalog
from .explanations import explain
from .nlu import FACETS, Abbreviations, ParsedRequest, Telemetry, parse_batch
from .search import Offer, search

CONVERSIONS = {
    "kg": ("kg", Decimal(1)),
    "g": ("kg", Decimal("0.001")),
    "l": ("l", Decimal(1)),
    "ml": ("l", Decimal("0.001")),
    "pcs": ("pcs", Decimal(1)),
    "des": ("pcs", Decimal(10)),
}
type Mode = Literal["interactive", "batch"]
type MatchStatus = Literal["exact", "analog"]


class Candidate(msgspec.Struct):
    status: MatchStatus
    offer_id: str
    supplier_id: str
    name: str
    packs: int
    quantity: Decimal
    unit: str
    total_rub: Decimal
    surplus: Decimal


class MatchResult(msgspec.Struct):
    parsed_request: ParsedRequest
    status: Literal["exact", "analog", "no_match", "needs_clarification"]
    unit: str
    selected: Candidate | None
    alternatives: list[Candidate]
    explanation: str
    reason: str | None
    facets: list[Resolution]


class MatchBatch(msgspec.Struct):
    results: list[MatchResult]
    telemetry: Telemetry


def price(offer: Offer, required: Decimal, status: MatchStatus) -> Candidate | None:
    packs = ceil(Fraction(required) / Fraction(offer.pack_quantity))
    if packs > offer.stock_packs:
        return None
    quantity = packs * offer.pack_quantity
    return Candidate(
        status,
        offer.offer_id,
        offer.supplier_id,
        offer.product_title,
        packs,
        quantity,
        offer.base_unit,
        packs * offer.pack_price_rub,
        quantity - required,
    )


def evaluate(request: ParsedRequest, mode: Mode) -> tuple[MatchResult, list[Candidate]]:
    parsed = deepcopy(request)
    unit, factor = CONVERSIONS.get(parsed.unit, ("", Decimal(0)))
    facets: list[Resolution] = []

    def failure(reason: str) -> tuple[MatchResult, list[Candidate]]:
        return MatchResult(
            parsed, "no_match", unit, None, [], explain([], reason), reason, facets
        ), []

    minimum_pack = mode == "interactive" and parsed.quantity is None
    if not minimum_pack and (
        not unit
        or parsed.quantity is None
        or not parsed.quantity.is_finite()
        or parsed.quantity <= 0
    ):
        return failure("invalid_quantity")
    required = None if parsed.quantity is None else parsed.quantity * factor
    offers = search(parsed, unit)
    constraints = parsed.hard_constraints
    if constraints.get("lactose_free") == "true":
        return failure("no_match")
    reason = "no_match"
    phases: list[tuple[MatchStatus, list[dict[str, str]]]] = [
        ("exact", [constraints]),
        (
            "analog",
            [
                constraints | allowed
                for allowed in parsed.allow_substitutions
                if allowed
            ],
        ),
    ]
    for status, variants in phases:
        valid = []
        available = []
        for offer in offers:
            if not any(attrs.items() <= offer.attrs.items() for attrs in variants):
                continue
            if unit and offer.base_unit != unit:
                if reason == "no_match":
                    reason = "unit_mismatch"
                continue
            candidate = price(
                offer, offer.pack_quantity if required is None else required, status
            )
            if candidate is None:
                reason = "insufficient_stock"
                continue
            available.append(offer)
            valid.append(candidate)
        if not valid:
            continue
        if mode == "interactive" and not minimum_pack:
            parsed.missing_attrs = []
            for field in FACETS.get(parsed.category_hint, ()):
                if field in constraints:
                    continue
                facet = resolve_attribute_from_catalog(available, field)
                if facet.status == "no_attr_data":
                    continue
                if facet.status == "needs_clarification":
                    facets.append(facet)
                    parsed.missing_attrs.append(field)
                    reason = "needs_clarification"
                    return MatchResult(
                        parsed,
                        reason,
                        unit,
                        None,
                        [],
                        explain([], reason),
                        reason,
                        facets,
                    ), []
                if all(field in offer.attrs for offer in available):
                    facets.append(facet)
            parsed.hard_constraints = constraints | {
                facet.attr_name: facet.options[0].value for facet in facets
            }
        valid.sort(key=lambda c: (c.status == "analog", c.total_rub, c.offer_id))
        return MatchResult(
            parsed,
            status,
            valid[0].unit,
            valid[0],
            valid[1:3],
            explain(valid, minimum_pack=minimum_pack),
            None,
            facets,
        ), valid
    return failure(reason)


def recalculate_item(parsed_request: ParsedRequest) -> MatchResult:
    return evaluate(parsed_request, "interactive")[0]


async def match_requests(
    texts: Sequence[str],
    mode: Mode = "interactive",
    abbrev_config: Abbreviations | None = None,
) -> MatchBatch:
    requests, telemetry = await parse_batch(texts, abbrev_config)
    return MatchBatch([evaluate(request, mode)[0] for request in requests], telemetry)
