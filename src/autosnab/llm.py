import re
from typing import Protocol

import msgspec
from openai import AsyncOpenAI, BadRequestError
from openai.types.chat import ChatCompletionMessageParam
from openai.types.responses import (
    ResponseFormatTextJSONSchemaConfigParam,
    ResponseTextConfigParam,
)
from openai.types.shared_params.response_format_json_schema import (
    JSONSchema,
    ResponseFormatJSONSchema,
)

from autosnab.models import CatalogOffer, JudgeResponse, LLMApiMode, ParsedQuery

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_PARSE_SYSTEM_PROMPT = """Ты — ИИ-модуль нормализации и разбора B2B-заявок ресторанов для каталога продуктов питания.
Твоя задача — извлечь структурированную потребность из запроса на русском языке.

Правила:
1. quantity и unit:
   - Пересчитай единицы в базовые:
     - г, гр, грамм -> kg (раздели на 1000, например 750 г -> 0.75, unit="kg")
     - кг -> kg
     - мл -> l (раздели на 1000, например 500 мл -> 0.5, unit="l")
     - л, литр -> l
     - шт, штук -> pcs; десяток/десятка/дес -> pcs (умножь на 10)
   - Никогда не пересчитывай массу в объем или штуки.
   - Если количество не указано или указаны абстрактные упаковки без веса/объема (например "3 упаковки масла"), поставь quantity=null и опиши проблему в unit_error.
2. product_name:
   - Нормализованное название товара БЕЗ количества, веса, объема и цены (например "масло сливочное 82.5%").
   - Заменяй десятичную запятую на точку (3,2% -> 3.2%, 82,5% -> 82.5%).
   - Для категорий яиц нормализуй латиницу/кириллицу к кириллице (C1 -> С1, C0 -> С0).
3. search_variants:
   - 4-6 коротких вариантов названия товара на русском языке для нечеткого поиска по каталогу (без количества заказа):
     - синонимы (например: томаты <-> помидоры, сливка <-> сливовидные);
     - частые торговые сокращения и корни (например: паст, охл, заморож, слив, кур, пшен, раф, нераф, в/с);
     - более общий вариант без второстепенных уточнений, чтобы подтянуть всю категорию.
4. required_attributes:
   - Список всех обязательных характеристик из запроса: жирность, сорт, категория яиц, способ обработки (пастеризованное, ультрапастеризованное, рафинированное, нерафинированное), термическое состояние (охлажденное, замороженное), сорт/вид (черри, сливка, круглозерный, длиннозерный, пропаренный, безлактозное и т.п.).
5. allowed_substitutions:
   - ТОЛЬКО замены, ЯВНО разрешенные пользователем в тексте (например "можно замороженное", "подойдет ультрапастеризованное").
   - Если пользователь не разрешал замену явно, верни пустой список [].

Отвечай строго JSON-объектом по схеме:
{
  "product_name": string,
  "search_variants": string[],
  "quantity": number | null,
  "unit": "l" | "kg" | "pcs" | null,
  "required_attributes": string[],
  "allowed_substitutions": string[],
  "unit_error": string | null
}"""

_JUDGE_SYSTEM_PROMPT = """Ты — ИИ-аудитор соответствия товаров B2B-каталога запросу ресторана.
Тебе дан исходный запрос, разобранная потребность и список кандидатов из каталога.
Для КАЖДОГО кандидата из списка верни решение в decisions с tier: "exact", "analog" или "reject" и кратким объяснением на русском.

Строгие правила классификации:
1. "exact" — товар полностью соответствует запрошенному продукту и ВСЕМ обязательным характеристикам.
   - Разные способы записи одного и того же (3,2% и 3.2%; С1 кириллица и C1 латиница; томаты и помидоры; сливка и сливовидные; сокращения паст.=пастеризованное, охл.=охлажденное, заморож.=замороженное, слив.=сливочное, кур.=куриное, пшен.=пшеничная, в/с=высший сорт, раф.=рафинированное, нераф.=нерафинированное) — это ТОЧНОЕ совпадение ("exact"), а не аналог.
   - Несоответствие ключевых свойств НЕ является "exact":
     - пастеризованное != ультрапастеризованное;
     - другая жирность (2.5% != 3.2%, 72.5% != 82.5%, 20% != 33%);
     - другая категория яиц (С0 != С1) или вид птицы (перепелиные != куриные);
     - другой продукт/заменитель (спред != сливочное масло, сырный продукт != сыр моцарелла, овсяный напиток != коровье молоко, растительные сливки != молочные сливки);
     - другой сорт/вид/часть (бедро != грудка, индейка != курица, черри != сливка/круглые, консервированные != свежие, 1 сорт != высший сорт, ржаная != пшеничная, нерафинированное != рафинированное, длиннозерный/пропаренный != круглозерный);
     - если запрошено "безлактозное", обычное коровье молоко — строго "reject".
2. "analog" — допустим ТОЛЬКО если в allowed_substitutions есть ЯВНОЕ разрешение от пользователя, и кандидат нарушает только то условие, которое явно разрешено заменить (например, при "можно замороженное" замороженное филе куриной грудки для запроса охлажденного филе куриной грудки -> "analog", но бедро или индейка при этом всё равно "reject").
   - Если allowed_substitutions пустой, НИКОГДА не ставь "analog" — используй только "exact" или "reject".
3. "reject" — все остальные кандидаты, включая несовпадение единицы измерения (base_unit != unit).
4. Не оценивай цену и достаточность остатка — их проверяет отдельный модуль. Верни решение для каждого offer_id из списка кандидатов.

Отвечай строго JSON-объектом по схеме:
{
  "decisions": [
    {"offer_id": string, "tier": "exact" | "analog" | "reject", "reason": string}
  ]
}"""

_PARSE_JSON_SCHEMA: JSONSchema = {
    "name": "parsed_query",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "product_name",
            "search_variants",
            "quantity",
            "unit",
            "required_attributes",
            "allowed_substitutions",
            "unit_error",
        ],
        "properties": {
            "product_name": {"type": "string"},
            "search_variants": {"type": "array", "items": {"type": "string"}},
            "quantity": {"type": ["number", "null"]},
            "unit": {"type": ["string", "null"], "enum": ["l", "kg", "pcs", None]},
            "required_attributes": {"type": "array", "items": {"type": "string"}},
            "allowed_substitutions": {"type": "array", "items": {"type": "string"}},
            "unit_error": {"type": ["string", "null"]},
        },
    },
}

_JUDGE_JSON_SCHEMA: JSONSchema = {
    "name": "judge_response",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["decisions"],
        "properties": {
            "decisions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["offer_id", "tier", "reason"],
                    "properties": {
                        "offer_id": {"type": "string"},
                        "tier": {
                            "type": "string",
                            "enum": ["exact", "analog", "reject"],
                        },
                        "reason": {"type": "string"},
                    },
                },
            }
        },
    },
}


class LLMClient(Protocol):
    async def parse_query(self, text: str) -> ParsedQuery: ...

    async def judge_candidates(
        self,
        original_query: str,
        parsed: ParsedQuery,
        candidates: list[CatalogOffer],
    ) -> JudgeResponse: ...


def _strip_code_fences(content: str) -> str:
    return _JSON_FENCE_RE.sub("", content.strip()).strip()


class OpenAILLMClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str | None = None,
        timeout_s: float = 30.0,
        api_mode: LLMApiMode = "chat_completions",
    ) -> None:
        self._client = AsyncOpenAI(
            api_key=api_key or "missing-api-key",
            base_url=base_url,
            timeout=timeout_s,
        )
        self._model = model
        self._api_mode: LLMApiMode = api_mode
        self._use_json_schema = True

    @property
    def api_mode(self) -> LLMApiMode:
        return self._api_mode

    async def _complete_chat_completions(
        self,
        system_prompt: str,
        user_payload: str,
        json_schema: JSONSchema,
    ) -> str:
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_payload},
        ]
        if self._use_json_schema:
            schema_format: ResponseFormatJSONSchema = {
                "type": "json_schema",
                "json_schema": json_schema,
            }
            try:
                response = await self._client.chat.completions.create(
                    model=self._model,
                    temperature=0,
                    messages=messages,
                    response_format=schema_format,
                )
                return _strip_code_fences(response.choices[0].message.content or "{}")
            except BadRequestError:
                self._use_json_schema = False

        response = await self._client.chat.completions.create(
            model=self._model,
            temperature=0,
            messages=messages,
            response_format={"type": "json_object"},
        )
        return _strip_code_fences(response.choices[0].message.content or "{}")

    async def _complete_responses(
        self,
        system_prompt: str,
        user_payload: str,
        json_schema: JSONSchema,
    ) -> str:
        if self._use_json_schema:
            schema_cfg: ResponseFormatTextJSONSchemaConfigParam = {
                "type": "json_schema",
                "name": json_schema["name"],
                "schema": dict(json_schema["schema"]),
                "strict": bool(json_schema.get("strict", True)),
            }
            text_cfg: ResponseTextConfigParam = {"format": schema_cfg}
            try:
                response = await self._client.responses.create(
                    model=self._model,
                    temperature=0,
                    instructions=system_prompt,
                    input=user_payload,
                    text=text_cfg,
                )
                return _strip_code_fences(response.output_text or "{}")
            except BadRequestError:
                self._use_json_schema = False

        fallback_cfg: ResponseTextConfigParam = {"format": {"type": "json_object"}}
        response = await self._client.responses.create(
            model=self._model,
            temperature=0,
            instructions=system_prompt,
            input=user_payload,
            text=fallback_cfg,
        )
        return _strip_code_fences(response.output_text or "{}")

    async def _complete_structured(
        self,
        system_prompt: str,
        user_payload: str,
        json_schema: JSONSchema,
    ) -> str:
        if self._api_mode == "responses":
            return await self._complete_responses(
                system_prompt=system_prompt,
                user_payload=user_payload,
                json_schema=json_schema,
            )
        return await self._complete_chat_completions(
            system_prompt=system_prompt,
            user_payload=user_payload,
            json_schema=json_schema,
        )

    async def parse_query(self, text: str) -> ParsedQuery:
        raw = await self._complete_structured(
            system_prompt=_PARSE_SYSTEM_PROMPT,
            user_payload=msgspec.json.encode({"query": text}).decode("utf-8"),
            json_schema=_PARSE_JSON_SCHEMA,
        )
        return msgspec.json.decode(raw, type=ParsedQuery)

    async def judge_candidates(
        self,
        original_query: str,
        parsed: ParsedQuery,
        candidates: list[CatalogOffer],
    ) -> JudgeResponse:
        if not candidates:
            return JudgeResponse(decisions=[])
        payload = {
            "original_query": original_query,
            "parsed_need": {
                "product_name": parsed.product_name,
                "quantity": parsed.quantity,
                "unit": parsed.unit,
                "required_attributes": parsed.required_attributes,
                "allowed_substitutions": parsed.allowed_substitutions,
            },
            "candidates": [
                {
                    "offer_id": offer.offer_id,
                    "category": offer.category,
                    "name": offer.name,
                    "base_unit": offer.base_unit,
                }
                for offer in candidates
            ],
        }
        raw = await self._complete_structured(
            system_prompt=_JUDGE_SYSTEM_PROMPT,
            user_payload=msgspec.json.encode(payload).decode("utf-8"),
            json_schema=_JUDGE_JSON_SCHEMA,
        )
        return msgspec.json.decode(raw, type=JudgeResponse)
