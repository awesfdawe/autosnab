import asyncio

from autosnab.core.nlu import dict_hash, normalize_for_llm, parse_batch


def test_normalizes_food_abbreviations_and_spelling() -> None:
    assert normalize_for_llm("слив.масло сливочное 82,5%, яйцо C1, филе с/м") == (
        "сливочное масло сливочное 82.5%, яйцо с1, филе свежемороженое"
    )
    assert normalize_for_llm("Охлаждённое") == "охлажденное"


def test_custom_override_takes_priority() -> None:
    config = {
        "ambiguous": {"мол.": "молоко или молочный"},
        "custom_overrides": {"мол.": "молоко козье"},
    }
    assert normalize_for_llm("мол. 1 л", config) == "молоко козье 1 л"


def test_dictionary_hash_invalidates_cache(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "")
    first = {"custom_overrides": {"тестовое мол.": "молоко"}}
    second = {**first, "unambiguous": {"я.": "яйцо"}}
    assert normalize_for_llm("тестовое мол. 7 л", first) == normalize_for_llm(
        "тестовое мол. 7 л", second
    )
    assert dict_hash(first) != dict_hash(second)
    _, initial = asyncio.run(parse_batch(["тестовое мол. 7 л"], first))
    _, cached = asyncio.run(parse_batch(["тестовое мол. 7 л"], first))
    _, changed = asyncio.run(parse_batch(["тестовое мол. 7 л"], second))
    assert not initial.cache_hit
    assert cached.cache_hit
    assert not changed.cache_hit
    assert changed.dict_hash == dict_hash(second)
