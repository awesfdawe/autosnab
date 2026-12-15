from pathlib import Path
from typing import Any

from litestar import Litestar, MediaType, get, post
from litestar.config.cors import CORSConfig
from litestar.datastructures import State
from litestar.exceptions import ValidationException
from litestar.params import JSONBody
from litestar.response import File
from litestar.static_files import create_static_files_router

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

_STATIC_DIR = Path(__file__).resolve().parent / "static"


@get("/", media_type=MediaType.HTML)
async def index_page() -> File:
    return File(
        path=_STATIC_DIR / "index.html",
        media_type="text/html",
        content_disposition_type="inline",
    )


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
    static_router = create_static_files_router(
        path="/static",
        directories=[_STATIC_DIR],
    )
    return Litestar(
        route_handlers=[
            index_page,
            static_router,
            health_check,
            list_catalog,
            search_offer,
            evaluate_batch,
        ],
        cors_config=CORSConfig(allow_origins=["*"]),
        state=State({"service": active_service}),
    )
