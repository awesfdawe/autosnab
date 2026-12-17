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

from autosnab.models import (
    BasketItemSplit,
    CatalogOffer,
    JudgeResponse,
    LLMApiMode,
    ParsedQuery,
)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_PARSE_SYSTEM_PROMPT = """Извлеки структурированную потребность из B2B-заявки на русском языке.
Отвечай строго JSON-объектом: {"product_name": string, "search_variants": string[], "quantity": number|null, "unit": "l"|"kg"|"pcs"|null, "required_attributes": string[], "allowed_substitutions": string[], "unit_error": string|null, "pack_count": integer|null}.

Правила:
- product_name: нормализованное название товара без количества и фасовки (десятичную запятую заменяй на точку, латинские буквы в маркировках вроде C1 приводи к кириллице С1).
- search_variants: 5-7 разнообразных коротких вариантов (массив строк) для нечеткого поиска по B2B-прайсу. Включай:
  1) настоящие лексические синонимы и другие корни/разговорные названия (например: "томаты" <-> "помидоры", "сливовидные" <-> "сливка", "курица" <-> "цыпленок");
  2) частые сокращения из прайсов ("охл", "зам", "паст", "слив", "пшен", "в/с", "раф", "нераф", "кур");
  3) широкое базовое название товара/категории без уточняющих признаков (например: "помидоры", "масло растительное");
  4) если allowed_substitutions не пуст — варианты с разрешенной заменой, в том числе через синонимы базового товара (например: "помидоры черри").
  НЕ повторяй product_name (даже в другом регистре) и НЕ дублируй те же самые слова в другом порядке ("масло подсолнечное" и "подсолнечное масло" — дубль).
- quantity, unit: пересчитай в базовые единицы: г/гр -> kg (/1000), кг -> kg, мл -> l (/1000), л -> l, шт -> pcs, дес -> pcs (*10). Не пересчитывай массу в объем или штуки. Если количество не задано или указаны упаковки без размера фасовки ("три упаковки масла"), верни quantity=null, unit=null, pack_count=число упаковок (или null если не задано) и причину в unit_error.
- required_attributes: массив строк только со свойствами самого продукта (жирность, сорт, категория, обработка, термическое состояние, вид и т.п.), без количества и фасовки заказа.
- allowed_substitutions: массив строк только с заменами, явно разрешенными в тексте запроса (иначе []).
- unit_error: строка с причиной ошибки количества/единиц или null.
- pack_count: целое число упаковок/пачек/лотков/коробок, если в запросе указано число упаковок без размера фасовки, иначе null."""

_REFINE_SYSTEM_PROMPT = """Обнови структурированную B2B-потребность по уточняющей реплике пользователя на русском языке.
Отвечай строго JSON-объектом: {"product_name": string, "search_variants": string[], "quantity": number|null, "unit": "l"|"kg"|"pcs"|null, "required_attributes": string[], "allowed_substitutions": string[], "unit_error": string|null, "pack_count": integer|null}.

Правила:
- Если пользователь меняет только количество или единицу (например "давай 900 г вместо 750"), СОХРАНИ product_name, search_variants, required_attributes и allowed_substitutions из previous_need, обнови только quantity/unit и сбрось pack_count=null, unit_error=null.
- Если в previous_need был pack_count (например 3 упаковки) и пользователь уточняет размер одной упаковки (например "1 кг" или "по 500 г"), вычисли quantity = pack_count * размер_упаковки в базовых единицах (kg/l/pcs), задай unit, сбрось pack_count=null и unit_error=null, сохранив остальные поля.
- Если пользователь добавляет/меняет разрешение замены ("можно замороженное") или признак, обнови соответствующее поле и при необходимости дополни search_variants, сохранив остальное.
- Если пользователь называет совершенно другой товар, разбери запрос с нуля."""

_BASKET_SPLIT_SYSTEM_PROMPT = """Разбей многопозиционную B2B-заявку на русском языке на отдельные самодостаточные товарные позиции.
Отвечай строго JSON-объектом: {"items": string[]}.
Каждая строка в items должна сохранять товар, его количество, единицу измерения, обязательные характеристики и разрешенные для него замены."""

_JUDGE_SYSTEM_PROMPT = """Оцени соответствие кандидатов из B2B-каталога запросу ресторана. Для каждого offer_id верни tier ("exact" | "analog" | "reject") и краткую reason на русском. Отвечай строго JSON: {"decisions": [{"offer_id": string, "tier": "exact" | "analog" | "reject", "reason": string}]}.

Правила:
- exact: совпадает сам продукт и все обязательные характеристики. Синонимы, торговые сокращения и разная запись одного значения (3,2%/3.2%, С1/C1) — это exact. Размер фасовки и тип тары (монолит, короб, лоток, мешок, ящик) не являются несоответствием. Любое отличие в жирности, сорте, категории, обработке, термическом состоянии, виде/части продукта или замена на имитационный/растительный аналог — НЕ exact.
- analog: допустим только при непустом allowed_substitutions, когда кандидат отличается исключительно по явно разрешенному условию, сохраняя все прочие обязательные свойства. Если allowed_substitutions пуст, используй только exact или reject.
- reject: все остальные случаи, включая несовпадение base_unit с unit (если unit не null).
- Цену, фасовку и достаточность остатка не оценивай — их проверяет код."""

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
            "pack_count",
        ],
        "properties": {
            "product_name": {"type": "string"},
            "search_variants": {"type": "array", "items": {"type": "string"}},
            "quantity": {"type": ["number", "null"]},
            "unit": {"type": ["string", "null"], "enum": ["l", "kg", "pcs", None]},
            "required_attributes": {"type": "array", "items": {"type": "string"}},
            "allowed_substitutions": {"type": "array", "items": {"type": "string"}},
            "unit_error": {"type": ["string", "null"]},
            "pack_count": {"type": ["integer", "null"]},
        },
    },
}

_BASKET_SPLIT_JSON_SCHEMA: JSONSchema = {
    "name": "basket_split",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {
            "items": {"type": "array", "items": {"type": "string"}},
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

    async def refine_query(
        self, previous_need: ParsedQuery, follow_up: str
    ) -> ParsedQuery: ...

    async def split_basket_items(self, text: str) -> list[str]: ...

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

    async def refine_query(
        self,
        previous_need: ParsedQuery,
        follow_up: str,
    ) -> ParsedQuery:
        payload = {
            "previous_need": msgspec.to_builtins(previous_need),
            "follow_up": follow_up,
        }
        raw = await self._complete_structured(
            system_prompt=_REFINE_SYSTEM_PROMPT,
            user_payload=msgspec.json.encode(payload).decode("utf-8"),
            json_schema=_PARSE_JSON_SCHEMA,
        )
        return msgspec.json.decode(raw, type=ParsedQuery)

    async def split_basket_items(self, text: str) -> list[str]:
        raw = await self._complete_structured(
            system_prompt=_BASKET_SPLIT_SYSTEM_PROMPT,
            user_payload=msgspec.json.encode({"query": text}).decode("utf-8"),
            json_schema=_BASKET_SPLIT_JSON_SCHEMA,
        )
        split = msgspec.json.decode(raw, type=BasketItemSplit)
        return [item.strip() for item in split.items if item and item.strip()]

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
