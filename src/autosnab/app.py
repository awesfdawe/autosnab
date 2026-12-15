import csv
import os
import re
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO, StringIO
from mimetypes import guess_type
from pathlib import Path
from time import perf_counter
from typing import Annotated, Any, Literal
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import msgspec
from litestar import Litestar, Response, get, post, put
from litestar.config.cors import CORSConfig
from litestar.datastructures import State, UploadFile
from litestar.enums import RequestEncodingType
from litestar.exceptions import HTTPException, NotFoundException, ValidationException
from litestar.params import Body

from .core.cart_optimizer import CartResult, Tariff, optimize_cart
from .core.explanations import UNITS_RU, attribute_label
from .core.matcher import (
    CONVERSIONS,
    Candidate,
    MatchResult,
    match_requests,
    recalculate_item,
)
from .core.nlu import (
    DEFAULT_AMBIGUOUS,
    DEFAULT_UNAMBIGUOUS,
    Abbreviations,
    ParsedRequest,
    Telemetry,
    dict_hash,
    normalize_for_llm,
    parse_batch,
    parse_rules,
)
from .core.search import Offer, catalog, dense_index, lexical_index

STATIC_DIR = Path(__file__).with_name("static")
JSON_NUMBERS = msgspec.json.Encoder(decimal_format="number")


class AutocompleteEntry(msgspec.Struct):
    offer_id: str
    name: str
    search_name: str
    min_pack_price: Decimal


class AbbreviationConfig(msgspec.Struct):
    unambiguous: dict[str, str]
    ambiguous: dict[str, str]
    custom_overrides: dict[str, str]
    dict_hash: str


class AbbreviationUpdate(msgspec.Struct):
    custom_overrides: dict[str, str] = msgspec.field(default_factory=dict)
    reset: bool = False


class Health(msgspec.Struct):
    status: Literal["ok"]
    offers_count: int
    embedding_mode: str
    dict_hash: str


class MatchInput(msgspec.Struct):
    text: str


class RecalculateInput(msgspec.Struct):
    parsed_request: ParsedRequest


class UnitFix(msgspec.Struct):
    label: str
    parsed_request: ParsedRequest


class InteractiveResult(MatchResult):
    quick_fix: UnitFix | None = None
    attribute_labels: list[str] = msgspec.field(default_factory=list)


class MatchOutput(msgspec.Struct):
    results: list[InteractiveResult]
    telemetry: Telemetry
    total_rub: Decimal


class RecalculateOutput(InteractiveResult):
    telemetry: Telemetry = msgspec.field(default_factory=Telemetry)


class BatchInput(msgspec.Struct):
    request_id: str
    text: str


class BatchOutput(msgspec.Struct):
    request_id: str
    status: Literal["exact", "analog", "no_match"]
    offer_id: str | None
    packs: int | None
    quantity: Decimal | None
    unit: str
    total_rub: Decimal | None


class CartInput(msgspec.Struct):
    text: str
    tariffs: dict[str, Tariff] | None = None


class UploadedFile(msgspec.Struct):
    file: UploadFile


class UploadOutput(MatchOutput):
    rows: list[str] = msgspec.field(default_factory=list)


class ExportItem(msgspec.Struct):
    offer_id: str
    supplier_id: str
    name: str
    packs: int
    quantity: Decimal
    unit: str
    total_rub: Decimal


@dataclass
class Runtime:
    offers_count: int
    autocomplete: list[AutocompleteEntry]
    embedding_mode: str
    abbreviations: AbbreviationConfig

    @property
    def abbreviation_config(self) -> Abbreviations:
        return {
            "unambiguous": self.abbreviations.unambiguous,
            "ambiguous": self.abbreviations.ambiguous,
            "custom_overrides": self.abbreviations.custom_overrides,
        }


def abbreviations(overrides: dict[str, str]) -> AbbreviationConfig:
    config = {
        "unambiguous": DEFAULT_UNAMBIGUOUS,
        "ambiguous": DEFAULT_AMBIGUOUS,
        "custom_overrides": overrides,
    }
    return AbbreviationConfig(**config, dict_hash=dict_hash(config))


def autocomplete_entries(offers: list[Offer]) -> list[AutocompleteEntry]:
    entries: dict[str, AutocompleteEntry] = {}
    for offer in offers:
        if offer.stock_packs <= 0:
            continue
        name = offer.product_title
        key = normalize_for_llm(name)
        entry = entries.get(key)
        if entry is None or offer.pack_price_rub < entry.min_pack_price:
            entries[key] = AutocompleteEntry(
                offer.offer_id, name, key, offer.pack_price_rub
            )
    return list(entries.values())


@asynccontextmanager
async def lifespan(app: Litestar) -> AsyncIterator[None]:
    offers = catalog()
    lexical_index()
    dense = dense_index() if os.getenv("EMBEDDING_MODE") == "onnx" else None
    app.state.runtime = Runtime(
        len(offers),
        autocomplete_entries(offers),
        "onnx" if dense is not None else "lexical_only",
        abbreviations({}),
    )
    yield


class DecimalResponse(Response[Any]):
    def render(self, content: Any, media_type: str, enc_hook: Any = None) -> bytes:
        if media_type == "application/json":
            return JSON_NUMBERS.encode(content)
        return super().render(content, media_type, enc_hook)


def split_lines(text: str) -> list[str]:
    return [line for raw in text.splitlines() if (line := raw.strip())]


def unit_fix(result: MatchResult) -> UnitFix | None:
    if result.reason != "unit_mismatch":
        return None
    parsed = result.parsed_request
    preferred = {"g": "ml", "kg": "l", "ml": "g", "l": "kg"}.get(parsed.unit)
    for unit in dict.fromkeys((preferred, "kg", "l", "pcs")):
        if unit is None or CONVERSIONS[unit][0] == result.unit:
            continue
        corrected = msgspec.structs.replace(parsed, unit=unit)
        recalculated = recalculate_item(corrected)
        if (
            recalculated.selected is not None
            or recalculated.status == "needs_clarification"
        ):
            return UnitFix(
                f"Пересчитать как {parsed.quantity} {UNITS_RU[unit]}", corrected
            )
    return None


def interactive_result(result: MatchResult) -> InteractiveResult:
    return InteractiveResult(
        **msgspec.structs.asdict(result),
        quick_fix=unit_fix(result),
        attribute_labels=[
            label
            for field, value in result.parsed_request.hard_constraints.items()
            if (label := attribute_label(field, value))
        ],
    )


async def match_lines(lines: list[str], runtime: Runtime) -> MatchOutput:
    batch = await match_requests(lines, abbrev_config=runtime.abbreviation_config)
    results = [interactive_result(result) for result in batch.results]
    total = sum(
        (result.selected.total_rub for result in results if result.selected), Decimal(0)
    )
    return MatchOutput(results, batch.telemetry, total)


@get("/api/health", sync_to_thread=False)
def health(state: State) -> Health:
    runtime: Runtime = state.runtime
    return Health(
        "ok",
        runtime.offers_count,
        runtime.embedding_mode,
        runtime.abbreviations.dict_hash,
    )


@get("/api/autocomplete", sync_to_thread=False)
def autocomplete(state: State) -> list[AutocompleteEntry]:
    return state.runtime.autocomplete


@get("/api/abbreviations", sync_to_thread=False)
def get_abbreviations(state: State) -> AbbreviationConfig:
    return state.runtime.abbreviations


@put("/api/abbreviations", sync_to_thread=False)
def put_abbreviations(data: AbbreviationUpdate, state: State) -> AbbreviationConfig:
    overrides = {
        key.strip().lower().replace("ё", "е"): value.strip()
        for key, value in ({} if data.reset else data.custom_overrides).items()
    }
    if not all(key and value for key, value in overrides.items()):
        raise ValidationException("Заполните сокращение и его расшифровку.")
    updated = abbreviations(overrides)
    state.runtime.abbreviations = updated
    return updated


@post("/api/match", status_code=200)
async def match(data: MatchInput, state: State) -> MatchOutput:
    return await match_lines(split_lines(data.text), state.runtime)


@post("/api/recalculate", status_code=200, sync_to_thread=False)
def recalculate(data: RecalculateInput, state: State) -> RecalculateOutput:
    start = perf_counter()
    result = interactive_result(recalculate_item(data.parsed_request))
    telemetry = Telemetry(
        latency_ms=int((perf_counter() - start) * 1000),
        dict_hash=state.runtime.abbreviations.dict_hash,
    )
    return RecalculateOutput(**msgspec.structs.asdict(result), telemetry=telemetry)


@post("/api/batch", status_code=200, response_class=DecimalResponse)
async def batch(data: list[BatchInput], state: State) -> list[BatchOutput]:
    matched = await match_requests(
        [row.text for row in data],
        mode="batch",
        abbrev_config=state.runtime.abbreviation_config,
    )
    return [
        batch_result(row.request_id, result)
        for row, result in zip(data, matched.results, strict=True)
    ]


def batch_result(request_id: str, result: MatchResult) -> BatchOutput:
    candidate: Candidate | None = result.selected
    if candidate is None:
        return BatchOutput(request_id, "no_match", None, None, None, result.unit, None)
    return BatchOutput(
        request_id,
        candidate.status,
        candidate.offer_id,
        candidate.packs,
        candidate.quantity,
        candidate.unit,
        candidate.total_rub,
    )


def cart_lines(text: str, config: Abbreviations) -> list[str]:
    lines = []
    for line in split_lines(text):
        parts = re.split(r"\s+(?:и|\+)\s+", line, flags=re.IGNORECASE)
        if len(parts) > 1 and all(
            parse_rules(normalize_for_llm(part, config)).quantity is not None
            for part in parts
        ):
            lines.extend(parts)
        else:
            lines.append(line)
    return lines


@post("/api/cart", status_code=200)
async def cart(data: CartInput, state: State) -> CartResult:
    config = state.runtime.abbreviation_config
    requests, _ = await parse_batch(cart_lines(data.text, config), config)
    if any(
        not amount.is_finite() or amount < 0
        for tariff in (data.tariffs or {}).values()
        for amount in (tariff.min_order_rub, tariff.delivery_rub)
    ):
        raise ValidationException("Укажите неотрицательные суммы для условий доставки.")
    return optimize_cart(requests, data.tariffs)


def request_rows(rows: Iterable[Iterable[object]]) -> list[str]:
    lines: list[str] = []
    headers = {
        "text",
        "request",
        "запрос",
        "текст",
        "наименование",
        "товар",
        "name",
        "product",
    }
    text_column: int | None = None
    for row in rows:
        cells = [str(cell).strip() if cell is not None else "" for cell in row]
        if not any(cells):
            continue
        if not lines and text_column is None:
            labels = [cell.casefold() for cell in cells]
            for label in ("text", "request", "запрос", "текст"):
                if label in labels:
                    text_column = labels.index(label)
                    break
            if set(labels) & headers:
                continue
        if text_column is not None:
            if text_column < len(cells):
                lines.extend(split_lines(cells[text_column]))
        else:
            lines.append(" ".join(filter(None, cells)))
    return lines


def csv_rows(content: bytes) -> list[str]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1251")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        return request_rows([line] for line in text.splitlines())
    if dialect.delimiter == "," and all(
        re.search(r"\d,\d", line) for line in split_lines(text)
    ):
        return request_rows([line] for line in text.splitlines())
    return request_rows(csv.reader(StringIO(text, newline=""), dialect, strict=True))


def xlsx_rows(content: bytes) -> list[str]:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="XLSX uploads require openpyxl"
        ) from exc

    try:
        with BytesIO(content) as buffer:
            workbook = load_workbook(buffer, read_only=True, data_only=True)
            try:
                return request_rows(workbook.active.values)
            finally:
                workbook.close()
    except (
        InvalidFileException,
        BadZipFile,
        ParseError,
        KeyError,
        ValueError,
        OSError,
    ) as exc:
        raise ValidationException("Не удалось прочитать файл XLSX.") from exc


@post("/api/upload", status_code=200)
async def upload(
    data: Annotated[UploadedFile, Body(media_type=RequestEncodingType.MULTI_PART)],
    state: State,
) -> UploadOutput:
    extension = Path(data.file.filename or "").suffix.casefold()
    if extension not in {".csv", ".xlsx"}:
        raise HTTPException(
            status_code=415, detail="Загрузите файл в формате CSV или XLSX."
        )
    content = await data.file.read()
    try:
        rows = csv_rows(content) if extension == ".csv" else xlsx_rows(content)
    except (UnicodeError, csv.Error) as exc:
        raise ValidationException("Не удалось прочитать файл CSV.") from exc
    if not rows:
        raise ValidationException("В файле нет строк с заказами.")
    matched = await match_lines(rows, state.runtime)
    return UploadOutput(**msgspec.structs.asdict(matched), rows=rows)


@post("/api/export/csv", status_code=200, sync_to_thread=False)
def export_csv(data: list[ExportItem]) -> Response[bytes]:
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(field.name for field in msgspec.structs.fields(ExportItem))
    writer.writerows(msgspec.structs.astuple(item) for item in data)
    return Response(
        output.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="autosnab.csv"'},
    )


def static_response(file_path: str) -> Response[bytes]:
    directory = STATIC_DIR.resolve()
    file = (directory / file_path).resolve()
    if not file.is_relative_to(directory) or not file.is_file():
        raise NotFoundException()
    media_type, _ = guess_type(file.name)
    return Response(
        file.read_bytes(), media_type=media_type or "application/octet-stream"
    )


@get("/", sync_to_thread=False, include_in_schema=False)
def index() -> Response[bytes]:
    return static_response("index.html")


@get("/{file_path:path}", sync_to_thread=False, include_in_schema=False)
def static_file(file_path: str) -> Response[bytes]:
    file_path = file_path.lstrip("/")
    if file_path.split("/", 1)[0] in {"api", "schema"}:
        raise NotFoundException()
    return static_response(file_path)


app = Litestar(
    route_handlers=[
        health,
        autocomplete,
        get_abbreviations,
        put_abbreviations,
        match,
        recalculate,
        batch,
        cart,
        upload,
        export_csv,
        index,
        static_file,
    ],
    lifespan=[lifespan],
    cors_config=CORSConfig(
        allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
    ),
)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
