import asyncio

from autosnab.catalog import CatalogIndex
from autosnab.llm import LLMClient
from autosnab.models import BatchRequestItem, BatchResultItem, SearchResponse
from autosnab.selector import select_best_offers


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
        parsed = await self._llm.parse_query(query)
        if parsed.quantity is None or parsed.quantity <= 0 or parsed.unit is None:
            return select_best_offers(query, parsed, [], [])

        search_queries = list(
            dict.fromkeys(
                item.strip()
                for item in [parsed.product_name, *parsed.search_variants]
                if item and item.strip()
            )
        )
        candidates = self._catalog.search_candidates(
            queries=search_queries,
            unit=parsed.unit,
            limit=self._fuzzy_limit,
            score_cutoff=self._fuzzy_score_cutoff,
        )
        if not candidates:
            return select_best_offers(query, parsed, [], [])

        judged = await self._llm.judge_candidates(query, parsed, candidates)
        return select_best_offers(query, parsed, candidates, judged.decisions)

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
