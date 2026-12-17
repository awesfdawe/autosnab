import asyncio
import time

import msgspec

from autosnab.basket import optimize_basket
from autosnab.catalog import CatalogIndex, ScoredCandidate, normalize_text
from autosnab.llm import LLMClient
from autosnab.models import (
    BasketResponse,
    BatchRequestItem,
    BatchResultItem,
    CandidateJudgment,
    OfferEvaluation,
    ParsedQuery,
    SearchCandidateTrace,
    SearchResponse,
    SearchTrace,
    SupplierTariff,
)
from autosnab.selector import (
    collect_valid_evaluations,
    evaluate_offer,
    select_best_offers,
)


def _build_search_queries(parsed: ParsedQuery) -> list[str]:
    result: list[str] = []
    seen_norms: set[str] = set()
    seen_token_sets: set[tuple[str, ...]] = set()
    for raw in [parsed.product_name, *parsed.search_variants]:
        cleaned = raw.strip()
        if not cleaned:
            continue
        norm = normalize_text(cleaned)
        if not norm:
            continue
        token_sig = tuple(sorted(norm.split()))
        if norm in seen_norms or token_sig in seen_token_sets:
            continue
        seen_norms.add(norm)
        seen_token_sets.add(token_sig)
        result.append(cleaned)
    return result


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
        elif parsed.unit is not None and offer.base_unit != parsed.unit:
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
        elif response.needs_clarification:
            outcome = "clarification_option"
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

    async def _analyze_query(
        self,
        query: str,
        previous_need: ParsedQuery | None = None,
        skip_clarification: bool = False,
    ) -> tuple[
        ParsedQuery,
        list[str],
        list[ScoredCandidate],
        list[CandidateJudgment],
        dict[str, float],
    ]:
        total_start = time.perf_counter()

        parse_start = time.perf_counter()
        if previous_need is not None:
            parsed = await self._llm.refine_query(previous_need, query)
        else:
            parsed = await self._llm.parse_query(query)
        parse_ms = round((time.perf_counter() - parse_start) * 1000, 1)

        missing_qty = (
            parsed.quantity is None or parsed.quantity <= 0 or parsed.unit is None
        )
        if missing_qty and skip_clarification:
            total_ms = round((time.perf_counter() - total_start) * 1000, 1)
            return (
                parsed,
                [],
                [],
                [],
                {"parse": parse_ms, "fuzzy": 0.0, "judge": 0.0, "total": total_ms},
            )

        search_queries = _build_search_queries(parsed)
        if not search_queries:
            total_ms = round((time.perf_counter() - total_start) * 1000, 1)
            return (
                parsed,
                [],
                [],
                [],
                {"parse": parse_ms, "fuzzy": 0.0, "judge": 0.0, "total": total_ms},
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
            total_ms = round((time.perf_counter() - total_start) * 1000, 1)
            return (
                parsed,
                search_queries,
                [],
                [],
                {
                    "parse": parse_ms,
                    "fuzzy": fuzzy_ms,
                    "judge": 0.0,
                    "total": total_ms,
                },
            )

        candidates = [item.offer for item in scored_candidates]
        judge_start = time.perf_counter()
        judged = await self._llm.judge_candidates(query, parsed, candidates)
        judge_ms = round((time.perf_counter() - judge_start) * 1000, 1)
        total_ms = round((time.perf_counter() - total_start) * 1000, 1)

        return (
            parsed,
            search_queries,
            scored_candidates,
            judged.decisions,
            {
                "parse": parse_ms,
                "fuzzy": fuzzy_ms,
                "judge": judge_ms,
                "total": total_ms,
            },
        )

    async def process_query(
        self,
        query: str,
        previous_need: ParsedQuery | None = None,
        skip_clarification: bool = False,
    ) -> SearchResponse:
        total_start = time.perf_counter()
        (
            parsed,
            search_queries,
            scored_candidates,
            decisions,
            timings,
        ) = await self._analyze_query(
            query=query,
            previous_need=previous_need,
            skip_clarification=skip_clarification,
        )
        candidates = [item.offer for item in scored_candidates]
        select_start = time.perf_counter()
        response = select_best_offers(query, parsed, candidates, decisions)
        select_ms = round((time.perf_counter() - select_start) * 1000, 1)
        total_ms = round((time.perf_counter() - total_start) * 1000, 1)
        timings["select"] = select_ms
        timings["total"] = total_ms

        trace = _build_trace(
            search_queries=search_queries,
            scored_candidates=scored_candidates,
            parsed=parsed,
            decisions=decisions,
            response=response,
            timings_ms=timings,
        )
        return msgspec.structs.replace(response, trace=trace)

    async def evaluate_batch(
        self,
        items: list[BatchRequestItem],
    ) -> list[BatchResultItem]:
        semaphore = asyncio.Semaphore(self._max_batch_concurrency)

        async def _run_item(item: BatchRequestItem) -> BatchResultItem:
            async with semaphore:
                response = await self.process_query(item.text, skip_clarification=True)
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

    async def process_basket(
        self,
        query: str | None = None,
        items: list[str] | None = None,
        tariffs: list[SupplierTariff] | None = None,
    ) -> BasketResponse:
        if items is not None:
            raw_items = [item.strip() for item in items if item and item.strip()]
        elif query and query.strip():
            raw_items = await self._llm.split_basket_items(query.strip())
        else:
            raw_items = []

        semaphore = asyncio.Semaphore(self._max_batch_concurrency)

        async def _resolve_item(
            item_text: str,
        ) -> tuple[str, ParsedQuery, list[OfferEvaluation], str | None]:
            async with semaphore:
                parsed, _, scored_candidates, decisions, _ = await self._analyze_query(
                    query=item_text,
                    skip_clarification=True,
                )
            candidates = [item.offer for item in scored_candidates]
            evaluations, insufficient_stock = collect_valid_evaluations(
                parsed, candidates, decisions
            )
            error_text: str | None = None
            if not evaluations:
                resp = select_best_offers(item_text, parsed, candidates, decisions)
                error_text = resp.explanation
                if not error_text and insufficient_stock:
                    error_text = "Недостаточный остаток."
            return item_text, parsed, evaluations, error_text

        resolved = list(
            await asyncio.gather(*(_resolve_item(item_text) for item_text in raw_items))
        )
        return optimize_basket(resolved, tariffs=tariffs)
