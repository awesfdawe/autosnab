import asyncio
import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from litestar.testing import TestClient
from openpyxl import Workbook

from autosnab.app import create_app
from autosnab.catalog import CatalogIndex, normalize_text, strip_pack_info
from autosnab.check import evaluate_submission
from autosnab.check import main as check_main
from autosnab.config import load_settings
from autosnab.importer import build_export_csv, parse_tabular_text, parse_uploaded_file
from autosnab.llm import OpenAILLMClient
from autosnab.models import (
    CandidateJudgment,
    CatalogOffer,
    ExportLine,
    JudgeResponse,
    ParsedQuery,
)
from autosnab.selector import select_best_offers
from autosnab.service import ProcurementService, _build_search_queries

CATALOG_PATH = Path(__file__).resolve().parent.parent / "catalog.json"


class FakeLLMClient:
    def __init__(
        self,
        parsed_by_text: dict[str, ParsedQuery],
        judgments_by_text: dict[str, JudgeResponse],
        refined_by_text: dict[str, ParsedQuery] | None = None,
        splits_by_text: dict[str, list[str]] | None = None,
    ) -> None:
        self._parsed_by_text = parsed_by_text
        self._judgments_by_text = judgments_by_text
        self._refined_by_text = refined_by_text or {}
        self._splits_by_text = splits_by_text or {}

    async def parse_query(self, text: str) -> ParsedQuery:
        return self._parsed_by_text[text]

    async def refine_query(
        self,
        previous_need: ParsedQuery,
        follow_up: str,
    ) -> ParsedQuery:
        return self._refined_by_text[follow_up]

    async def split_basket_items(self, text: str) -> list[str]:
        return self._splits_by_text[text]

    async def judge_candidates(
        self,
        original_query: str,
        parsed: ParsedQuery,
        candidates: list[CatalogOffer],
    ) -> JudgeResponse:
        response = self._judgments_by_text[original_query]
        candidate_ids = {offer.offer_id for offer in candidates}
        filtered = [d for d in response.decisions if d.offer_id in candidate_ids]
        return JudgeResponse(decisions=filtered)


def test_normalize_and_strip_pack_info() -> None:
    assert normalize_text("Яйцо кур. C1 лоток 30 шт") == "яйцо кур. с1 лоток 30 шт"
    assert (
        normalize_text(strip_pack_info("Масло слив. 82,5% монолит 1 кг"))
        == "масло слив. 82.5% монолит"
    )
    assert (
        normalize_text(strip_pack_info("Молоко 3.2% паст. 6×1 л"))
        == "молоко 3.2% паст."
    )


def test_catalog_fuzzy_recall_synonyms_and_homoglyphs() -> None:
    catalog = CatalogIndex.from_json_file(CATALOG_PATH)
    assert len(catalog.offers) == 50

    tomato_hits = catalog.search_candidates(
        ["помидоры сливка свежие", "томаты сливовидные"],
        unit="kg",
        limit=10,
    )
    tomato_ids = {offer.offer_id for offer in tomato_hits}
    assert "P051" in tomato_ids
    assert "P052" in tomato_ids

    egg_hits = catalog.search_candidates(["яйца куриные C1"], unit="pcs", limit=10)
    egg_ids = {offer.offer_id for offer in egg_hits}
    assert {"P041", "P042", "P043"}.issubset(egg_ids)


def test_selector_decimal_precision_and_tie_break() -> None:
    offers = [
        CatalogOffer(
            offer_id="P200",
            supplier_id="S2",
            category="Тест",
            name="Товар 100 г",
            base_unit="kg",
            pack_quantity=0.1,
            pack_price_rub=100,
            stock_packs=10,
        ),
        CatalogOffer(
            offer_id="P100",
            supplier_id="S1",
            category="Тест",
            name="Товар 100 г",
            base_unit="kg",
            pack_quantity=0.1,
            pack_price_rub=100,
            stock_packs=10,
        ),
    ]
    parsed = ParsedQuery(
        product_name="товар",
        search_variants=["товар"],
        quantity=0.3,
        unit="kg",
        required_attributes=[],
        allowed_substitutions=[],
    )
    decisions = [
        CandidateJudgment(offer_id="P200", tier="exact", reason="ok"),
        CandidateJudgment(offer_id="P100", tier="exact", reason="ok"),
    ]
    result = select_best_offers("300 г товара", parsed, offers, decisions)
    assert result.status == "exact"
    assert result.selected is not None
    assert result.selected.offer.offer_id == "P100"
    assert result.selected.packs == 3
    assert result.selected.actual_quantity == 0.3
    assert result.selected.surplus == 0
    assert result.selected.total_rub == 300


def test_selector_blocks_unpermitted_analog_and_unit_mismatch() -> None:
    offers = [
        CatalogOffer(
            offer_id="P063",
            supplier_id="S5",
            category="Курица",
            name="Грудка куриная филе заморож. 5 кг",
            base_unit="kg",
            pack_quantity=5,
            pack_price_rub=1500,
            stock_packs=10,
        ),
        CatalogOffer(
            offer_id="P011",
            supplier_id="S3",
            category="Молоко",
            name="Молоко коровье пастеризованное 3,2%, 1 л",
            base_unit="l",
            pack_quantity=1,
            pack_price_rub=95,
            stock_packs=20,
        ),
    ]
    parsed = ParsedQuery(
        product_name="филе куриной грудки охлажденное",
        search_variants=["филе куриной грудки"],
        quantity=5.0,
        unit="kg",
        required_attributes=["охлажденное"],
        allowed_substitutions=[],
    )
    decisions = [
        CandidateJudgment(offer_id="P063", tier="analog", reason="замороженное"),
        CandidateJudgment(offer_id="P011", tier="exact", reason="ошибка единицы"),
    ]
    result = select_best_offers("5 кг охлажденного филе", parsed, offers, decisions)
    assert result.status == "no_match"
    assert result.selected is None


def test_control_examples_and_api_endpoints() -> None:
    catalog = CatalogIndex.from_json_file(CATALOG_PATH)
    queries = {
        "D002": "12 л молока 3.2 пастеризованного",
        "D003": "Масло сливочное 82,5%, 750 г",
        "D012": "Филе куриной грудки охлажденное 25 кг, можно замороженное",
        "D021": "Молоко коровье безлактозное 3,2%, 2 л",
        "D022": "Филе грудки куриное охлажденное, 50 кг",
    }
    parsed_map = {
        queries["D002"]: ParsedQuery(
            product_name="молоко коровье пастеризованное 3.2%",
            search_variants=["молоко пастеризованное 3.2%", "молоко 3.2% паст"],
            quantity=12.0,
            unit="l",
            required_attributes=["3.2%", "пастеризованное"],
            allowed_substitutions=[],
        ),
        queries["D003"]: ParsedQuery(
            product_name="масло сливочное 82.5%",
            search_variants=["масло сливочное 82.5%", "масло слив 82.5%"],
            quantity=0.75,
            unit="kg",
            required_attributes=["82.5%"],
            allowed_substitutions=[],
        ),
        queries["D012"]: ParsedQuery(
            product_name="филе куриной грудки охлажденное",
            search_variants=["филе куриной грудки", "грудка куриная филе"],
            quantity=25.0,
            unit="kg",
            required_attributes=["филе куриной грудки", "охлажденное"],
            allowed_substitutions=["можно замороженное"],
        ),
        queries["D021"]: ParsedQuery(
            product_name="молоко коровье безлактозное 3.2%",
            search_variants=["молоко безлактозное 3.2%", "молоко коровье 3.2%"],
            quantity=2.0,
            unit="l",
            required_attributes=["безлактозное", "3.2%"],
            allowed_substitutions=[],
        ),
        queries["D022"]: ParsedQuery(
            product_name="филе грудки куриное охлажденное",
            search_variants=["филе грудки куриное охлажденное", "филе куриной грудки"],
            quantity=50.0,
            unit="kg",
            required_attributes=["филе куриной грудки", "охлажденное"],
            allowed_substitutions=[],
        ),
    }
    judgments_map = {
        queries["D002"]: JudgeResponse(
            decisions=[
                CandidateJudgment(offer_id="P011", tier="exact", reason="совпадает"),
                CandidateJudgment(offer_id="P012", tier="exact", reason="совпадает"),
                CandidateJudgment(
                    offer_id="P013", tier="reject", reason="ультрапастеризованное"
                ),
            ]
        ),
        queries["D003"]: JudgeResponse(
            decisions=[
                CandidateJudgment(offer_id="P021", tier="exact", reason="совпадает"),
                CandidateJudgment(offer_id="P022", tier="exact", reason="совпадает"),
                CandidateJudgment(offer_id="P023", tier="exact", reason="совпадает"),
                CandidateJudgment(
                    offer_id="P024", tier="reject", reason="жирность 72.5%"
                ),
            ]
        ),
        queries["D012"]: JudgeResponse(
            decisions=[
                CandidateJudgment(offer_id="P061", tier="exact", reason="совпадает"),
                CandidateJudgment(offer_id="P062", tier="exact", reason="совпадает"),
                CandidateJudgment(
                    offer_id="P063",
                    tier="analog",
                    reason="замороженное вместо охлажденного по разрешению",
                ),
                CandidateJudgment(
                    offer_id="P064", tier="reject", reason="бедро вместо грудки"
                ),
            ]
        ),
        queries["D021"]: JudgeResponse(
            decisions=[
                CandidateJudgment(
                    offer_id="P011", tier="reject", reason="содержит лактозу"
                ),
                CandidateJudgment(
                    offer_id="P012", tier="reject", reason="содержит лактозу"
                ),
            ]
        ),
        queries["D022"]: JudgeResponse(
            decisions=[
                CandidateJudgment(offer_id="P061", tier="exact", reason="совпадает"),
                CandidateJudgment(offer_id="P062", tier="exact", reason="совпадает"),
                CandidateJudgment(
                    offer_id="P063", tier="reject", reason="замороженное не разрешено"
                ),
            ]
        ),
    }

    service = ProcurementService(
        catalog=catalog,
        llm=FakeLLMClient(parsed_map, judgments_map),
    )
    app = create_app(service=service)

    with TestClient(app=app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "text/html" in index_resp.headers["content-type"]
        assert "attachment" not in index_resp.headers.get("content-disposition", "")
        assert "АвтоСнаб" in index_resp.text

        css_resp = client.get("/static/styles.css")
        assert css_resp.status_code == 200
        assert "attachment" not in css_resp.headers.get("content-disposition", "")

        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200
        assert "attachment" not in js_resp.headers.get("content-disposition", "")

        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "offers_count": 50}

        catalog_resp = client.get("/catalog")
        assert catalog_resp.status_code == 200
        assert len(catalog_resp.json()) == 50

        search_d003 = client.post("/search", json={"query": queries["D003"]})
        assert search_d003.status_code == 201
        d003_body = search_d003.json()
        assert d003_body["status"] == "exact"
        assert d003_body["selected"]["offer"]["offer_id"] == "P022"
        assert d003_body["selected"]["packs"] == 1
        assert d003_body["selected"]["actual_quantity"] == 1
        assert d003_body["selected"]["surplus"] == 0.25
        assert d003_body["selected"]["total_rub"] == 920
        assert len(d003_body["alternatives"]) == 3
        assert d003_body["trace"] is not None
        assert d003_body["trace"]["fuzzy_candidates_count"] >= 3
        assert any(
            item["offer"]["offer_id"] == "P022" and item["outcome"] == "selected"
            for item in d003_body["trace"]["candidates"]
        )
        assert "total" in d003_body["trace"]["timings_ms"]

        batch_payload = [
            {"request_id": req_id, "text": text} for req_id, text in queries.items()
        ]
        batch_resp = client.post("/evaluate", json=batch_payload)
        assert batch_resp.status_code == 201
        by_id = {item["request_id"]: item for item in batch_resp.json()}

        assert by_id["D002"] == {
            "request_id": "D002",
            "status": "exact",
            "offer_id": "P012",
            "packs": 2,
            "quantity": 12,
            "unit": "l",
            "total_rub": 1056,
        }
        assert by_id["D003"] == {
            "request_id": "D003",
            "status": "exact",
            "offer_id": "P022",
            "packs": 1,
            "quantity": 1,
            "unit": "kg",
            "total_rub": 920,
        }
        assert by_id["D012"] == {
            "request_id": "D012",
            "status": "analog",
            "offer_id": "P063",
            "packs": 5,
            "quantity": 25,
            "unit": "kg",
            "total_rub": 7500,
        }
        assert by_id["D021"] == {
            "request_id": "D021",
            "status": "no_match",
            "offer_id": None,
            "packs": None,
            "quantity": None,
            "unit": "l",
            "total_rub": None,
        }
        assert by_id["D022"] == {
            "request_id": "D022",
            "status": "no_match",
            "offer_id": None,
            "packs": None,
            "quantity": None,
            "unit": "kg",
            "total_rub": None,
        }

        dup_resp = client.post(
            "/evaluate",
            json=[
                {"request_id": "D002", "text": queries["D002"]},
                {"request_id": "D002", "text": queries["D002"]},
            ],
        )
        assert dup_resp.status_code == 400


def test_settings_api_mode_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("autosnab.config.load_dotenv", lambda: False)
    monkeypatch.delenv("LLM_API_MODE", raising=False)
    monkeypatch.delenv("OPENAI_API_MODE", raising=False)
    assert load_settings().llm_api_mode == "chat_completions"

    monkeypatch.setenv("LLM_API_MODE", "responses")
    assert load_settings().llm_api_mode == "responses"

    monkeypatch.setenv("LLM_API_MODE", "chat")
    assert load_settings().llm_api_mode == "chat_completions"

    monkeypatch.setenv("LLM_API_MODE", "invalid_mode")
    with pytest.raises(ValueError, match="Unsupported LLM_API_MODE"):
        load_settings()


def test_openai_client_switches_between_responses_and_chat_completions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample_json = (
        '{"product_name":"молоко","search_variants":["молоко"],'
        '"quantity":2,"unit":"l","required_attributes":[],"allowed_substitutions":[],'
        '"unit_error":null}'
    )

    chat_calls: list[dict[str, Any]] = []
    responses_calls: list[dict[str, Any]] = []

    async def fake_chat_create(**kwargs: Any) -> Any:
        chat_calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=sample_json))]
        )

    async def fake_responses_create(**kwargs: Any) -> Any:
        responses_calls.append(kwargs)
        return SimpleNamespace(output_text=sample_json)

    chat_client = OpenAILLMClient(
        api_key="test",
        model="gpt-4o-mini",
        api_mode="chat_completions",
    )
    monkeypatch.setattr(
        chat_client._client.chat.completions, "create", fake_chat_create
    )
    monkeypatch.setattr(chat_client._client.responses, "create", fake_responses_create)

    parsed_chat = asyncio.run(chat_client.parse_query("2 л молока"))
    assert parsed_chat.quantity == 2
    assert len(chat_calls) == 1
    assert len(responses_calls) == 0
    assert chat_calls[0]["response_format"]["type"] == "json_schema"

    resp_client = OpenAILLMClient(
        api_key="test",
        model="gpt-4o-mini",
        api_mode="responses",
    )
    monkeypatch.setattr(
        resp_client._client.chat.completions, "create", fake_chat_create
    )
    monkeypatch.setattr(resp_client._client.responses, "create", fake_responses_create)

    parsed_resp = asyncio.run(resp_client.parse_query("2 л молока"))
    assert parsed_resp.unit == "l"
    assert len(chat_calls) == 1
    assert len(responses_calls) == 1
    assert responses_calls[0]["text"]["format"]["type"] == "json_schema"


def test_check_cli_compares_against_expected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    examples_file = tmp_path / "examples.json"
    examples_file.write_text(
        '[{"request_id":"D002","text":"12 л молока 3.2 пастеризованного"}]',
        encoding="utf-8",
    )
    expected_file = tmp_path / "example_answers.json"
    expected_file.write_text(
        '[{"request_id":"D002","status":"exact","offer_id":"P012","packs":2,"quantity":12.0,"unit":"l","total_rub":1056}]',
        encoding="utf-8",
    )
    catalog = CatalogIndex.from_json_file(CATALOG_PATH)
    fake_llm = FakeLLMClient(
        {
            "12 л молока 3.2 пастеризованного": ParsedQuery(
                product_name="молоко пастеризованное 3.2%",
                search_variants=["молоко пастеризованное 3.2%"],
                quantity=12.0,
                unit="l",
                required_attributes=["3.2%", "пастеризованное"],
                allowed_substitutions=[],
            )
        },
        {
            "12 л молока 3.2 пастеризованного": JudgeResponse(
                decisions=[
                    CandidateJudgment(offer_id="P012", tier="exact", reason="ok")
                ]
            )
        },
    )
    monkeypatch.setattr(
        "autosnab.check._build_default_service",
        lambda: ProcurementService(catalog=catalog, llm=fake_llm),
    )

    exit_code = check_main(
        ["--input", str(examples_file), "--expected", str(expected_file)]
    )
    assert exit_code == 0
    captured = capsys.readouterr().out
    assert "[OK  ] D002" in captured
    assert "automated_score_out_of_60=60.0" in captured

    wrong = [
        {
            "request_id": "D002",
            "status": "exact",
            "offer_id": "P012",
            "packs": 3,
            "quantity": 18,
            "unit": "l",
            "total_rub": 1584,
        }
    ]
    expected_data = [
        {
            "request_id": "D002",
            "status": "exact",
            "offer_id": "P012",
            "packs": 2,
            "quantity": 12.0,
            "unit": "l",
            "total_rub": 1056,
        }
    ]
    partial = evaluate_submission(expected_data, wrong)
    assert partial["automated_score_out_of_60"] == 35.0


def test_bonus1_dialogue_and_bonus2_comparison() -> None:
    catalog = CatalogIndex.from_json_file(CATALOG_PATH)
    pack_query = "три упаковки масла сливочного 82,5%"
    followup_query = "давай 900 г вместо 750"

    parsed_packs = ParsedQuery(
        product_name="масло сливочное 82.5%",
        search_variants=["масло сливочное 82.5%", "масло слив 82.5%"],
        quantity=None,
        unit=None,
        required_attributes=["82.5%"],
        allowed_substitutions=[],
        pack_count=3,
    )
    refined_900 = ParsedQuery(
        product_name="масло сливочное 82.5%",
        search_variants=["масло сливочное 82.5%", "масло слив 82.5%"],
        quantity=0.9,
        unit="kg",
        required_attributes=["82.5%"],
        allowed_substitutions=[],
        pack_count=None,
    )
    butter_judgments = JudgeResponse(
        decisions=[
            CandidateJudgment(offer_id="P021", tier="exact", reason="совпадает"),
            CandidateJudgment(offer_id="P022", tier="exact", reason="совпадает"),
            CandidateJudgment(offer_id="P023", tier="exact", reason="совпадает"),
            CandidateJudgment(offer_id="P024", tier="reject", reason="72.5%"),
        ]
    )

    service = ProcurementService(
        catalog=catalog,
        llm=FakeLLMClient(
            parsed_by_text={pack_query: parsed_packs},
            judgments_by_text={
                pack_query: butter_judgments,
                followup_query: butter_judgments,
            },
            refined_by_text={followup_query: refined_900},
        ),
    )

    clarify_resp = asyncio.run(service.process_query(pack_query))
    assert clarify_resp.needs_clarification is True
    assert clarify_resp.selected is None
    assert len(clarify_resp.clarification_options) == 3
    assert [opt.pack_quantity for opt in clarify_resp.clarification_options] == [
        0.18,
        0.5,
        1,
    ]

    app = create_app(service=service)
    with TestClient(app=app) as client:
        recalc = client.post(
            "/search",
            json={
                "query": followup_query,
                "previous_need": {
                    "product_name": "масло сливочное 82.5%",
                    "search_variants": ["масло сливочное 82.5%"],
                    "quantity": 0.75,
                    "unit": "kg",
                    "required_attributes": ["82.5%"],
                    "allowed_substitutions": [],
                },
            },
        )
        assert recalc.status_code == 201
        body = recalc.json()
        assert body["status"] == "exact"
        assert body["selected"]["offer"]["offer_id"] == "P022"
        assert body["selected"]["total_rub"] == 920
        assert body["selected"]["surplus"] == 0.1
        assert len(body["alternatives"]) == 3
        assert body["comparison_note"] is not None
        assert "P021" in body["comparison_note"]


def test_bonus3_basket_control_example_and_invalid_basket() -> None:
    catalog = CatalogIndex.from_json_file(CATALOG_PATH)
    basket_text = "12 л пастеризованного молока 3,2% и 45 куриных яиц С1"
    milk_item = "12 л пастеризованного молока 3,2%"
    eggs_item = "45 куриных яиц С1"

    parsed_map = {
        milk_item: ParsedQuery(
            product_name="молоко коровье пастеризованное 3.2%",
            search_variants=["молоко пастеризованное 3.2%", "молоко 3.2% паст"],
            quantity=12.0,
            unit="l",
            required_attributes=["3.2%", "пастеризованное"],
            allowed_substitutions=[],
        ),
        eggs_item: ParsedQuery(
            product_name="яйцо куриное С1",
            search_variants=["яйцо куриное С1", "яйца кур С1"],
            quantity=45.0,
            unit="pcs",
            required_attributes=["С1", "куриное"],
            allowed_substitutions=[],
        ),
    }
    judgments_map = {
        milk_item: JudgeResponse(
            decisions=[
                CandidateJudgment(offer_id="P011", tier="exact", reason="совпадает"),
                CandidateJudgment(offer_id="P012", tier="exact", reason="совпадает"),
            ]
        ),
        eggs_item: JudgeResponse(
            decisions=[
                CandidateJudgment(offer_id="P041", tier="exact", reason="совпадает"),
                CandidateJudgment(offer_id="P042", tier="exact", reason="совпадает"),
                CandidateJudgment(offer_id="P043", tier="exact", reason="совпадает"),
            ]
        ),
    }

    service = ProcurementService(
        catalog=catalog,
        llm=FakeLLMClient(
            parsed_by_text=parsed_map,
            judgments_by_text=judgments_map,
            splits_by_text={basket_text: [milk_item, eggs_item]},
        ),
    )
    app = create_app(service=service)

    with TestClient(app=app) as client:
        resp = client.post("/basket", json={"query": basket_text})
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "ok"
        assert data["goods_total_rub"] == 1980
        assert data["delivery_total_rub"] == 0
        assert data["grand_total_rub"] == 1980
        assert len(data["supplier_orders"]) == 1
        assert data["supplier_orders"][0]["supplier_id"] == "S3"
        chosen_ids = {line["selected"]["offer"]["offer_id"] for line in data["items"]}
        assert chosen_ids == {"P011", "P043"}

        failed_min = client.post(
            "/basket",
            json={
                "items": [eggs_item],
                "tariffs": [
                    {"supplier_id": "S1", "min_order_rub": 600, "delivery_rub": 200},
                    {"supplier_id": "S2", "min_order_rub": 900, "delivery_rub": 350},
                    {"supplier_id": "S3", "min_order_rub": 1000, "delivery_rub": 0},
                ],
            },
        )
        assert failed_min.status_code == 201
        failed_data = failed_min.json()
        assert failed_data["status"] == "no_valid_basket"
        assert failed_data["supplier_orders"] == []
        assert failed_data["grand_total_rub"] is None


def test_bonus4_import_csv_xlsx_and_export_csv() -> None:
    pasted = (
        "Товар\tКоличество\tЕдиница\tПримечание\n"
        "Молоко пастеризованное 3,2%\t12\tл\t\n"
        "Масло сливочное 82,5%\t3\tуп\t\n"
        "Яйцо куриное С1\t\tшт\t\n"
    )
    parsed_text = parse_tabular_text(pasted)
    assert parsed_text.total_rows == 3
    assert parsed_text.valid_rows == 1
    assert parsed_text.invalid_rows == 2
    assert parsed_text.rows[0].is_valid is True
    assert parsed_text.rows[0].normalized_quantity == 12
    assert parsed_text.rows[0].normalized_unit == "l"
    assert parsed_text.rows[1].is_valid is False
    assert "упаковки" in parsed_text.rows[1].issues[0]
    assert parsed_text.rows[2].is_valid is False

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Товар", "Кол-во", "Ед"])
    ws.append(["Масло сливочное 82,5%", 750, "г"])
    buf = io.BytesIO()
    wb.save(buf)

    parsed_xlsx = parse_uploaded_file("order.xlsx", buf.getvalue())
    assert parsed_xlsx.total_rows == 1
    assert parsed_xlsx.valid_rows == 1
    assert parsed_xlsx.rows[0].normalized_quantity == 0.75
    assert parsed_xlsx.rows[0].normalized_unit == "kg"

    csv_bytes = build_export_csv(
        [
            ExportLine(
                offer_id="P011",
                packs=12,
                supplier_id="S3",
                name="Молоко коровье пастеризованное 3,2%, 1 л",
                quantity=12,
                unit="l",
                total_rub=1140,
            )
        ]
    )
    csv_text = csv_bytes.decode("utf-8-sig")
    assert csv_text.startswith("offer_id,packs,")
    assert "P011,12,S3," in csv_text

    catalog = CatalogIndex.from_json_file(CATALOG_PATH)
    app = create_app(
        service=ProcurementService(catalog=catalog, llm=FakeLLMClient({}, {}))
    )
    with TestClient(app=app) as client:
        upload_resp = client.post(
            "/import/parse",
            files={"data": ("order.xlsx", buf.getvalue(), "application/octet-stream")},
        )
        assert upload_resp.status_code == 201
        assert upload_resp.json()["valid_rows"] == 1

        export_resp = client.post(
            "/export/csv",
            json={"lines": [{"offer_id": "P011", "packs": 12}]},
        )
        assert export_resp.status_code == 201
        assert "text/csv" in export_resp.headers["content-type"]
        assert "P011,12," in export_resp.text


def test_build_search_queries_deduplication() -> None:
    parsed = ParsedQuery(
        product_name="Томаты сливовидные",
        search_variants=[
            "томаты сливовидные",
            "Томаты черри",
            "черри томаты",
            "помидоры сливка",
            "помидоры черри",
        ],
        quantity=0.5,
        unit="kg",
        required_attributes=["сливовидные"],
        allowed_substitutions=["черри"],
    )
    assert _build_search_queries(parsed) == [
        "Томаты сливовидные",
        "Томаты черри",
        "помидоры сливка",
        "помидоры черри",
    ]
