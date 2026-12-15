from typing import Any

from litestar import Litestar, get, post
from litestar.config.cors import CORSConfig
from litestar.datastructures import State
from litestar.exceptions import ValidationException
from litestar.params import JSONBody

from autosnab.catalog import CatalogIndex
from autosnab.config import load_settings
from autosnab.llm import OpenAILLMClient
from autosnab.models import (
    BatchRequestItem,
    BatchResultItem,
    CatalogOffer,
    SearchRequest,
    SearchResponse,
)
from autosnab.service import ProcurementService


@get("/health")
async def health_check(state: State) -> dict[str, Any]:
    service: ProcurementService = state.service
    return {
        "status": "ok",
        "offers_count": len(service.catalog.offers),
    }


@get("/catalog")
async def list_catalog(state: State) -> list[CatalogOffer]:
    service: ProcurementService = state.service
    return service.catalog.offers


@post("/search")
async def search_offer(data: JSONBody[SearchRequest], state: State) -> SearchResponse:
    query = data.query.strip()
    if not query:
        raise ValidationException("Поисковый запрос не может быть пустым.")
    service: ProcurementService = state.service
    return await service.process_query(query)


@post("/evaluate")
async def evaluate_batch(
    data: JSONBody[list[BatchRequestItem]],
    state: State,
) -> list[BatchResultItem]:
    seen_ids: set[str] = set()
    for item in data:
        if item.request_id in seen_ids:
            raise ValidationException(f"Дублирующийся request_id: {item.request_id}")
        seen_ids.add(item.request_id)
    service: ProcurementService = state.service
    return await service.evaluate_batch(data)


def _build_default_service() -> ProcurementService:
    settings = load_settings()
    catalog = CatalogIndex.from_json_file(settings.catalog_path)
    llm = OpenAILLMClient(
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        base_url=settings.llm_base_url,
        timeout_s=settings.llm_timeout_s,
        api_mode=settings.llm_api_mode,
    )
    return ProcurementService(
        catalog=catalog,
        llm=llm,
        fuzzy_limit=settings.fuzzy_limit,
        fuzzy_score_cutoff=settings.fuzzy_score_cutoff,
        max_batch_concurrency=settings.max_batch_concurrency,
    )


def create_app(service: ProcurementService | None = None) -> Litestar:
    active_service = service if service is not None else _build_default_service()
    return Litestar(
        route_handlers=[health_check, list_catalog, search_offer, evaluate_batch],
        cors_config=CORSConfig(allow_origins=["*"]),
        state=State({"service": active_service}),
    )
