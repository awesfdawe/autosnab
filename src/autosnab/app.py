from pathlib import Path
from typing import Annotated, Any

from litestar import Litestar, MediaType, Response, get, post
from litestar.config.cors import CORSConfig
from litestar.datastructures import State, UploadFile
from litestar.enums import RequestEncodingType
from litestar.exceptions import ValidationException
from litestar.params import Body, JSONBody
from litestar.response import File
from litestar.static_files import create_static_files_router

from autosnab.basket import DEFAULT_SUPPLIER_TARIFFS
from autosnab.catalog import CatalogIndex
from autosnab.config import load_settings
from autosnab.importer import (
    build_export_csv,
    parse_tabular_text,
    parse_uploaded_file,
)
from autosnab.llm import OpenAILLMClient
from autosnab.models import (
    BasketRequest,
    BasketResponse,
    BatchRequestItem,
    BatchResultItem,
    CatalogOffer,
    ExportRequest,
    ImportParseResponse,
    ImportTextRequest,
    SearchRequest,
    SearchResponse,
    SupplierTariff,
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


@get("/tariffs")
async def list_tariffs() -> list[SupplierTariff]:
    return list(DEFAULT_SUPPLIER_TARIFFS)


@post("/search")
async def search_offer(data: JSONBody[SearchRequest], state: State) -> SearchResponse:
    query = data.query.strip()
    if not query:
        raise ValidationException("Поисковый запрос не может быть пустым.")
    service: ProcurementService = state.service
    return await service.process_query(query, previous_need=data.previous_need)


@post("/basket")
async def optimize_basket_order(
    data: JSONBody[BasketRequest],
    state: State,
) -> BasketResponse:
    has_query = bool(data.query and data.query.strip())
    has_items = bool(data.items and any(item.strip() for item in data.items))
    if not has_query and not has_items:
        raise ValidationException("Укажите текст заявки или список позиций.")
    service: ProcurementService = state.service
    return await service.process_basket(
        query=data.query,
        items=data.items,
        tariffs=data.tariffs,
    )


@post("/import/parse")
async def import_parse_file(
    data: Annotated[UploadFile, Body(media_type=RequestEncodingType.MULTI_PART)],
) -> ImportParseResponse:
    content = await data.read()
    filename = data.filename or "upload.csv"
    try:
        return parse_uploaded_file(filename, content)
    except Exception as exc:
        raise ValidationException(f"Не удалось разобрать файл: {exc}") from exc


@post("/import/parse-text")
async def import_parse_text(
    data: JSONBody[ImportTextRequest],
) -> ImportParseResponse:
    if not data.text.strip():
        raise ValidationException("Вставьте табличный текст для разбора.")
    return parse_tabular_text(data.text)


@post("/export/csv")
async def export_csv(data: JSONBody[ExportRequest]) -> Response[bytes]:
    if not data.lines:
        raise ValidationException("Нет позиций для экспорта.")
    payload = build_export_csv(data.lines)
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="autosnab_order.csv"'},
    )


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
            list_tariffs,
            search_offer,
            optimize_basket_order,
            import_parse_file,
            import_parse_text,
            export_csv,
            evaluate_batch,
        ],
        cors_config=CORSConfig(allow_origins=["*"]),
        state=State({"service": active_service}),
    )
