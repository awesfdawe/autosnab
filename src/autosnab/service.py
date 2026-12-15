import asyncio
import time

import msgspec

from autosnab.catalog import CatalogIndex, ScoredCandidate
from autosnab.llm import LLMClient
from autosnab.models import (
    BatchRequestItem,
    BatchResultItem,
    CandidateJudgment,
    ParsedQuery,
    SearchCandidateTrace,
    SearchResponse,
    SearchTrace,
)
from autosnab.selector import evaluate_offer, select_best_offers


def _build_trace(
    search_queries: list[str],
    scored_candidates: list[ScoredCandidate],
    parsed: ParsedQuery,
    decisions: list[CandidateJudgment],
    response: SearchResponse,
    timings_ms: dict[str, float],
) -> SearchTrace:
    decision_by_id = {decision.offer_id: decision for decision in decisions}
    selected_id = response.selected.offer.offer_id if response.selected else None
    alternative_ids = {item.offer.offer_id for item in response.alternatives}
    allow_analog = bool(parsed.allowed_substitutions)

    candidate_traces: list[SearchCandidateTrace] = []
    for item in scored_candidates:
        offer = item.offer
        decision = decision_by_id.get(offer.offer_id)
        judge_tier = decision.tier if decision else None
        judge_reason = decision.reason if decision else None
        packs_needed: int | None = None
        total_rub = None
        has_enough_stock: bool | None = None

        if decision is None:
            outcome = "not_evaluated"
        elif parsed.unit is None or offer.base_unit != parsed.unit:
            outcome = "unit_mismatch"
        elif decision.tier == "reject":
            outcome = "rejected"
        elif decision.tier == "analog" and not allow_analog:
            outcome = "analog_not_allowed"
        elif (
            parsed.quantity is not None
            and parsed.quantity > 0
            and offer.pack_quantity > 0
        ):
            evaluation = evaluate_offer(
                offer=offer,
                tier=decision.tier,
                needed_qty=parsed.quantity,
                reason=decision.reason,
            )
            packs_needed = evaluation.packs
            total_rub = evaluation.total_rub
            has_enough_stock = evaluation.has_enough_stock
            if not evaluation.has_enough_stock:
                outcome = "out_of_stock"
            elif offer.offer_id == selected_id:
                outcome = "selected"
            elif offer.offer_id in alternative_ids:
                outcome = "alternative"
            elif response.status == "exact" and decision.tier == "analog":
                outcome = "skipped_exact_exists"
            else:
                outcome = "alternative"
        else:
            outcome = "not_evaluated"

        candidate_traces.append(
            SearchCandidateTrace(
                offer=offer,
                fuzzy_score=item.score,
                matched_query=item.matched_query,
                judge_tier=judge_tier,
                judge_reason=judge_reason,
                packs_needed=packs_needed,
                total_rub=total_rub,
                has_enough_stock=has_enough_stock,
                outcome=outcome,
            )
        )

    return SearchTrace(
        search_queries=search_queries,
        fuzzy_candidates_count=len(scored_candidates),
        candidates=candidate_traces,
        timings_ms=timings_ms,
    )


class ProcurementService:
    def __init__(
        self,
        catalog: CatalogIndex,
        llm: LLMClient,
        fuzzy_limit: int = 15,
        fuzzy_score_cutoff: float = 40.0,
        max_batch_concurrency: int = 5,
    ) -> None:
        self._catalog = catalog
        self._llm = llm
        self._fuzzy_limit = fuzzy_limit
        self._fuzzy_score_cutoff = fuzzy_score_cutoff
        self._max_batch_concurrency = max(1, max_batch_concurrency)

    @property
    def catalog(self) -> CatalogIndex:
        return self._catalog

    async def process_query(self, query: str) -> SearchResponse:
        total_start = time.perf_counter()

        parse_start = time.perf_counter()
        parsed = await self._llm.parse_query(query)
        parse_ms = round((time.perf_counter() - parse_start) * 1000, 1)

        if parsed.quantity is None or parsed.quantity <= 0 or parsed.unit is None:
            response = select_best_offers(query, parsed, [], [])
            total_ms = round((time.perf_counter() - total_start) * 1000, 1)
            trace = _build_trace(
                search_queries=[],
                scored_candidates=[],
                parsed=parsed,
                decisions=[],
                response=response,
                timings_ms={
                    "parse": parse_ms,
                    "fuzzy": 0.0,
                    "judge": 0.0,
                    "select": 0.0,
                    "total": total_ms,
                },
            )
            return msgspec.structs.replace(response, trace=trace)

        search_queries = list(
            dict.fromkeys(
                item.strip()
                for item in [parsed.product_name, *parsed.search_variants]
                if item and item.strip()
            )
        )

        fuzzy_start = time.perf_counter()
        scored_candidates = self._catalog.search_candidates_scored(
            queries=search_queries,
            unit=parsed.unit,
            limit=self._fuzzy_limit,
            score_cutoff=self._fuzzy_score_cutoff,
        )
        fuzzy_ms = round((time.perf_counter() - fuzzy_start) * 1000, 1)

        if not scored_candidates:
            response = select_best_offers(query, parsed, [], [])
            total_ms = round((time.perf_counter() - total_start) * 1000, 1)
            trace = _build_trace(
                search_queries=search_queries,
                scored_candidates=[],
                parsed=parsed,
                decisions=[],
                response=response,
                timings_ms={
                    "parse": parse_ms,
                    "fuzzy": fuzzy_ms,
                    "judge": 0.0,
                    "select": 0.0,
                    "total": total_ms,
                },
            )
            return msgspec.structs.replace(response, trace=trace)

        candidates = [item.offer for item in scored_candidates]

        judge_start = time.perf_counter()
        judged = await self._llm.judge_candidates(query, parsed, candidates)
        judge_ms = round((time.perf_counter() - judge_start) * 1000, 1)

        select_start = time.perf_counter()
        response = select_best_offers(query, parsed, candidates, judged.decisions)
        select_ms = round((time.perf_counter() - select_start) * 1000, 1)
        total_ms = round((time.perf_counter() - total_start) * 1000, 1)

        trace = _build_trace(
            search_queries=search_queries,
            scored_candidates=scored_candidates,
            parsed=parsed,
            decisions=judged.decisions,
            response=response,
            timings_ms={
                "parse": parse_ms,
                "fuzzy": fuzzy_ms,
                "judge": judge_ms,
                "select": select_ms,
                "total": total_ms,
            },
        )
        return msgspec.structs.replace(response, trace=trace)

    async def evaluate_batch(
        self,
        items: list[BatchRequestItem],
    ) -> list[BatchResultItem]:
        semaphore = asyncio.Semaphore(self._max_batch_concurrency)

        async def _run_item(item: BatchRequestItem) -> BatchResultItem:
            async with semaphore:
                response = await self.process_query(item.text)
            if response.selected is None:
                return BatchResultItem(
                    request_id=item.request_id,
                    status="no_match",
                    offer_id=None,
                    packs=None,
                    quantity=None,
                    unit=response.parsed_need.unit,
                    total_rub=None,
                )
            return BatchResultItem(
                request_id=item.request_id,
                status=response.status,
                offer_id=response.selected.offer.offer_id,
                packs=response.selected.packs,
                quantity=response.selected.actual_quantity,
                unit=response.selected.offer.base_unit,
                total_rub=response.selected.total_rub,
            )

        return list(await asyncio.gather(*(_run_item(item) for item in items)))
