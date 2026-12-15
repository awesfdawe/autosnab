import csv
from collections.abc import Iterator
from decimal import Decimal
from io import StringIO

import pytest
from litestar.testing import TestClient

from autosnab.app import app


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("LLM_API_KEY", "")
    with TestClient(app) as test_client:
        yield test_client


def test_home(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "AutoSnab" in response.text


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["offers_count"] == 50


def test_autocomplete(client: TestClient) -> None:
    response = client.get("/api/autocomplete")
    assert response.status_code == 200
    assert any("молоко" in entry["search_name"] for entry in response.json())


def test_abbreviations_can_be_updated(client: TestClient) -> None:
    response = client.get("/api/abbreviations")
    assert response.status_code == 200
    original = response.json()
    overrides = {**original["custom_overrides"], "автотест.": "молоко"}
    try:
        updated = client.put("/api/abbreviations", json={"custom_overrides": overrides})
        assert updated.is_success
        assert updated.json()["custom_overrides"] == overrides
        assert updated.json()["dict_hash"] != original["dict_hash"]
        assert client.get("/api/abbreviations").json() == updated.json()
    finally:
        restored = client.put(
            "/api/abbreviations",
            json={"custom_overrides": original["custom_overrides"]},
        )
        assert restored.is_success


def test_match_prices_butter(client: TestClient) -> None:
    response = client.post("/api/match", json={"text": "масло сливочное 82,5% 750 г"})
    assert response.is_success
    assert response.json()["results"][0]["selected"]["offer_id"] == "P022"
    assert Decimal(response.json()["total_rub"]) == Decimal(920)


def choose_facet(client: TestClient, result: dict, value: str) -> dict:
    facet = next(
        facet for facet in result["facets"] if facet["status"] == "needs_clarification"
    )
    assert value in {option["value"] for option in facet["options"]}
    parsed = result["parsed_request"]
    field = facet["attr_name"]
    parsed["hard_constraints"][field] = value
    parsed["missing_attrs"].remove(field)
    response = client.post("/api/recalculate", json={"parsed_request": parsed})
    assert response.is_success
    recalculated = response.json()
    assert recalculated["telemetry"]["tokens_used"] == 0
    assert not recalculated["telemetry"]["used_llm"]
    return recalculated


@pytest.mark.parametrize(
    ("text", "fat", "offer_id", "total"),
    [("маслао 500г", "82.5", "P023", 480), ("молко 1л", "2.5", "P014", 82)],
)
def test_recalculate_prices_typo_after_clarification(
    client: TestClient, text: str, fat: str, offer_id: str, total: int
) -> None:
    response = client.post("/api/match", json={"text": text})
    assert response.is_success
    initial = response.json()["results"][0]
    assert initial["status"] == "needs_clarification"
    recalculated = choose_facet(client, initial, fat)
    assert recalculated["status"] == "exact"
    assert recalculated["selected"]["offer_id"] == offer_id
    assert Decimal(recalculated["selected"]["total_rub"]) == Decimal(total)
    if offer_id == "P014":
        assert recalculated["facets"][0]["status"] == "resolved_single"


def test_recalculate_supports_consecutive_clarifications(client: TestClient) -> None:
    initial = client.post("/api/match", json={"text": "молко 1л"}).json()["results"][0]
    second = choose_facet(client, initial, "3.2")
    assert second["status"] == "needs_clarification"
    assert second["facets"][-1]["attr_name"] == "processing"
    priced = choose_facet(client, second, "pasteurized")
    assert priced["status"] == "exact"
    assert priced["selected"]["offer_id"] == "P011"


def test_batch_preserves_request_ids(client: TestClient) -> None:
    response = client.post(
        "/api/batch",
        json=[
            {"request_id": "milk", "text": "молко 1л"},
            {"request_id": "unknown", "text": "айфон 1 шт"},
        ],
    )
    assert response.is_success
    rows = response.json()
    assert [row["request_id"] for row in rows] == ["milk", "unknown"]
    assert rows[0]["status"] == "exact"
    assert rows[1]["status"] == "no_match"


def test_cart_endpoint(client: TestClient) -> None:
    response = client.post(
        "/api/cart",
        json={
            "text": "12 л пастеризованного молока 3,2% и 45 куриных яиц С1",
        },
    )
    assert response.is_success
    assert response.json()["valid"]
    assert Decimal(response.json()["total_rub"]) == Decimal(1980)


def test_csv_export(client: TestClient) -> None:
    row = {
        "offer_id": "P023",
        "supplier_id": "S1",
        "name": "Масло сливочное",
        "packs": 1,
        "quantity": "0.5",
        "unit": "kg",
        "total_rub": "480",
    }
    response = client.post("/api/export/csv", json=[row])
    assert response.is_success
    assert response.headers["content-type"].startswith("text/csv")
    content = response.content.decode("utf-8-sig")
    dialect = csv.Sniffer().sniff(content, delimiters=",;")
    assert list(csv.DictReader(StringIO(content), dialect=dialect)) == [
        {key: str(value) for key, value in row.items()}
    ]


@pytest.mark.parametrize(
    ("text", "core", "unit"),
    [
        ("моло 3,2%", "молоко 3.2%", "l"),
        ("масло сливочное 82,5%", "масло сливочное 82.5%", "kg"),
    ],
)
def test_missing_quantity_selects_one_pack(
    client: TestClient, text: str, core: str, unit: str
) -> None:
    response = client.post("/api/match", json={"text": text})
    assert response.is_success
    assert "needs_approval" not in response.json()
    result = response.json()["results"][0]
    assert result["status"] == "exact"
    assert result["parsed_request"]["product_core"] == core
    assert result["parsed_request"]["quantity"] is None
    assert result["selected"]["packs"] == 1
    assert result["selected"]["unit"] == unit
    assert "Количество не указано" in result["explanation"]
    assert Decimal(result["selected"]["surplus"]) == 0
    assert result["selected"]["name"] in {
        entry["name"] for entry in client.get("/api/autocomplete").json()
    }
    assert all(offer["packs"] == 1 for offer in result["alternatives"])

    batch = client.post("/api/batch", json=[{"request_id": "missing", "text": text}])
    assert batch.json()[0]["status"] == "no_match"


def test_invalid_quantity_still_fails_interactively(client: TestClient) -> None:
    result = client.post("/api/match", json={"text": "молоко 0 л"}).json()["results"][0]
    assert result["status"] == "no_match"
    assert result["reason"] == "invalid_quantity"


def test_autocomplete_groups_pack_variants_and_shows_minimum_price(
    client: TestClient,
) -> None:
    entries = client.get("/api/autocomplete").json()
    butter = [entry for entry in entries if entry["name"] == "Масло сливочное 82,5%"]
    assert len(butter) == 1
    assert Decimal(butter[0]["min_pack_price"]) == Decimal(189)


def test_dictionary_base_entries_can_be_overridden_and_reset(
    client: TestClient,
) -> None:
    defaults = client.get("/api/abbreviations").json()
    assert "с/м" in defaults["ambiguous"]
    overrides = {"паст.": "ультрапастеризованное", "слив.": "молоко", "с/м": "молоко"}
    try:
        updated = client.put("/api/abbreviations", json={"custom_overrides": overrides})
        assert updated.is_success
        assert updated.json()["custom_overrides"] == overrides
        result = client.post("/api/match", json={"text": "слив. паст. 3,2%"}).json()[
            "results"
        ][0]
        assert result["parsed_request"]["hard_constraints"]["processing"] == "uht"
        assert "ультрапастеризованное" in result["attribute_labels"]
        result = client.post("/api/match", json={"text": "с/м 3,2%"}).json()["results"][
            0
        ]
        assert result["parsed_request"]["category_hint"] == "milk"
        reset = client.put("/api/abbreviations", json={"reset": True})
        assert reset.json() == defaults
        frozen = client.post(
            "/api/match", json={"text": "филе куриной грудки с/м 1 кг"}
        ).json()["results"][0]
        assert frozen["parsed_request"]["hard_constraints"]["state"] == "frozen"
        assert "замороженное" in frozen["attribute_labels"]
    finally:
        client.put(
            "/api/abbreviations",
            json={"custom_overrides": defaults["custom_overrides"]},
        )


def test_processing_facet_options_have_russian_labels(client: TestClient) -> None:
    result = client.post("/api/match", json={"text": "молоко 3,2% 1 л"}).json()[
        "results"
    ][0]
    assert result["status"] == "needs_clarification"
    options = result["facets"][-1]["options"]
    assert {option["label"] for option in options} == {
        "пастеризованное",
        "ультрапастеризованное",
    }
