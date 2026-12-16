import os
from pathlib import Path

import msgspec
from dotenv import load_dotenv

from autosnab.models import LLMApiMode


class Settings(msgspec.Struct, frozen=True):
    catalog_path: Path
    llm_api_key: str
    llm_base_url: str | None
    llm_model: str
    llm_api_mode: LLMApiMode
    llm_timeout_s: float
    fuzzy_limit: int
    fuzzy_score_cutoff: float
    max_batch_concurrency: int


def _parse_api_mode(raw: str | None) -> LLMApiMode:
    value = (raw or "chat_completions").strip().lower()
    if value in {"chat", "chat_completions", "chat-completions"}:
        return "chat_completions"
    if value == "responses":
        return "responses"
    raise ValueError(f"Unsupported LLM_API_MODE: {raw}")


def load_settings() -> Settings:
    load_dotenv()
    api_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    base_url = os.getenv("LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or None
    model = os.getenv("LLM_MODEL") or os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
    api_mode = _parse_api_mode(
        os.getenv("LLM_API_MODE") or os.getenv("OPENAI_API_MODE")
    )
    return Settings(
        catalog_path=Path(os.getenv("AUTOSNAB_CATALOG_PATH", "catalog.json")),
        llm_api_key=api_key,
        llm_base_url=base_url,
        llm_model=model,
        llm_api_mode=api_mode,
        llm_timeout_s=float(os.getenv("LLM_TIMEOUT_S", "30.0")),
        fuzzy_limit=int(os.getenv("AUTOSNAB_FUZZY_LIMIT", "10")),
        fuzzy_score_cutoff=float(os.getenv("AUTOSNAB_FUZZY_SCORE_CUTOFF", "70.0")),
        max_batch_concurrency=int(os.getenv("AUTOSNAB_MAX_BATCH_CONCURRENCY", "5")),
    )
