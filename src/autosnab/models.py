from typing import Literal

import msgspec

BaseUnit = Literal["l", "kg", "pcs"]
MatchTier = Literal["exact", "analog"]
JudgmentTier = Literal["exact", "analog", "reject"]
MatchStatus = Literal["exact", "analog", "no_match"]
LLMApiMode = Literal["responses", "chat_completions"]
Number = int | float


class CatalogOffer(msgspec.Struct, frozen=True):
    offer_id: str
    supplier_id: str
    category: str
    name: str
    base_unit: BaseUnit
    pack_quantity: float
    pack_price_rub: float
    stock_packs: int


class ParsedQuery(msgspec.Struct, frozen=True):
    product_name: str
    search_variants: list[str]
    quantity: float | None
    unit: BaseUnit | None
    required_attributes: list[str]
    allowed_substitutions: list[str]
    unit_error: str | None = None


class CandidateJudgment(msgspec.Struct, frozen=True):
    offer_id: str
    tier: JudgmentTier
    reason: str


class JudgeResponse(msgspec.Struct, frozen=True):
    decisions: list[CandidateJudgment]


class OfferEvaluation(msgspec.Struct, frozen=True):
    offer: CatalogOffer
    tier: MatchTier
    packs: int
    actual_quantity: Number
    surplus: Number
    total_rub: Number
    has_enough_stock: bool
    reason: str


class SearchCandidateTrace(msgspec.Struct, frozen=True):
    offer: CatalogOffer
    fuzzy_score: float
    matched_query: str
    judge_tier: JudgmentTier | None
    judge_reason: str | None
    packs_needed: int | None
    total_rub: Number | None
    has_enough_stock: bool | None
    outcome: str


class SearchTrace(msgspec.Struct, frozen=True):
    search_queries: list[str]
    fuzzy_candidates_count: int
    candidates: list[SearchCandidateTrace]
    timings_ms: dict[str, float]


class SearchRequest(msgspec.Struct, frozen=True):
    query: str


class SearchResponse(msgspec.Struct, frozen=True):
    query: str
    status: MatchStatus
    parsed_need: ParsedQuery
    selected: OfferEvaluation | None
    alternatives: list[OfferEvaluation]
    explanation: str
    trace: SearchTrace | None = None


class BatchRequestItem(msgspec.Struct, frozen=True):
    request_id: str
    text: str


class BatchResultItem(msgspec.Struct, frozen=True):
    request_id: str
    status: MatchStatus
    offer_id: str | None
    packs: int | None
    quantity: Number | None
    unit: BaseUnit | None
    total_rub: Number | None
