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
    pack_count: int | None = None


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


class ClarificationOption(msgspec.Struct, frozen=True):
    label: str
    pack_quantity: Number
    unit: BaseUnit
    follow_up_query: str
    offer_id: str
    offer_name: str
    pack_price_rub: Number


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
    previous_need: ParsedQuery | None = None


class SearchResponse(msgspec.Struct, frozen=True):
    query: str
    status: MatchStatus
    parsed_need: ParsedQuery
    selected: OfferEvaluation | None
    alternatives: list[OfferEvaluation]
    explanation: str
    trace: SearchTrace | None = None
    comparison_note: str | None = None
    needs_clarification: bool = False
    clarification_question: str | None = None
    clarification_options: list[ClarificationOption] = msgspec.field(
        default_factory=list
    )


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


class SupplierTariff(msgspec.Struct, frozen=True):
    supplier_id: str
    min_order_rub: Number
    delivery_rub: Number


class BasketItemSplit(msgspec.Struct, frozen=True):
    items: list[str]


class BasketRequest(msgspec.Struct, frozen=True):
    query: str | None = None
    items: list[str] | None = None
    tariffs: list[SupplierTariff] | None = None


class BasketLineResult(msgspec.Struct, frozen=True):
    item_query: str
    status: MatchStatus
    parsed_need: ParsedQuery
    selected: OfferEvaluation | None
    candidates_count: int
    error: str | None = None


class SupplierOrder(msgspec.Struct, frozen=True):
    supplier_id: str
    items: list[BasketLineResult]
    goods_rub: Number
    min_order_rub: Number
    delivery_rub: Number
    subtotal_rub: Number


class BasketResponse(msgspec.Struct, frozen=True):
    status: Literal["ok", "no_valid_basket"]
    items: list[BasketLineResult]
    supplier_orders: list[SupplierOrder]
    goods_total_rub: Number | None
    delivery_total_rub: Number | None
    grand_total_rub: Number | None
    explanation: str
    tariffs_used: list[SupplierTariff]


class ImportedRow(msgspec.Struct, frozen=True):
    row_number: int
    raw_text: str
    product_text: str
    quantity_raw: str
    unit_raw: str
    normalized_quantity: Number | None
    normalized_unit: BaseUnit | None
    query_text: str
    issues: list[str]
    is_valid: bool


class ImportParseResponse(msgspec.Struct, frozen=True):
    source_name: str
    total_rows: int
    valid_rows: int
    invalid_rows: int
    rows: list[ImportedRow]


class ImportTextRequest(msgspec.Struct, frozen=True):
    text: str


class ExportLine(msgspec.Struct, frozen=True):
    offer_id: str
    packs: int
    supplier_id: str | None = None
    name: str | None = None
    quantity: Number | None = None
    unit: BaseUnit | None = None
    total_rub: Number | None = None


class ExportRequest(msgspec.Struct, frozen=True):
    lines: list[ExportLine]
