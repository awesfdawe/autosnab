import json
import math
import os
import re
from collections import Counter
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from typing import Any

import msgspec

from .nlu import DEFAULTS, ParsedRequest, attributes, category_of, normalize_for_llm

try:
    fuzz = import_module("rapidfuzz.fuzz")
except ImportError:
    fuzz = None


def token_similarity(left: str, right: str) -> float:
    if fuzz is not None:
        return fuzz.ratio(left, right)
    return 100 * SequenceMatcher(None, left, right).ratio()


def partial_similarity(token: str, title: str) -> float:
    if fuzz is not None:
        return fuzz.partial_ratio(token, title)
    if token in title:
        return 100
    matcher = SequenceMatcher(None, token, title)
    starts = {max(0, block.b - block.a) for block in matcher.get_matching_blocks()}
    return max(
        token_similarity(token, title[start : start + len(token)]) for start in starts
    )


ROOT = Path(__file__).resolve().parents[3]
STOP_MODIFIERS = {
    "condensed",
    "oat",
    "spread",
    "plant",
    "product",
    "canned",
    "unrefined",
    "quail",
    "turkey",
}
LABELS = {
    "egg": "яйцо",
    "milk": "молоко",
    "cream": "сливки",
    "butter": "масло сливочное",
    "flour": "мука",
    "poultry": "филе",
    "tomato": "томат",
    "cheese": "сыр",
    "oil": "масло растительное",
    "rice": "рис",
}


class Offer(msgspec.Struct):
    offer_id: str
    supplier_id: str
    name: str
    category: str
    base_unit: str
    pack_quantity: Decimal
    pack_price_rub: Decimal
    stock_packs: int
    attrs: dict[str, str]
    search_name: str
    lemmas: list[str]

    @property
    def product_title(self) -> str:
        title = normalize_for_llm(self.name)
        title = re.sub(
            r"\b(?:(?:в\s+)?(?:короб(?:ка)?|лоток|монолит|упаковка)\s+)?"
            r"(?:\d+\s*[×xх]\s*)?\d+(?:\.\d+)?\s*(?:кг|г|л|мл|шт)\b\.?",
            "",
            title,
        ).strip(" ,.")
        title = re.sub(r"(?<=\d)\.(?=\d)", ",", title)
        title = re.sub(r"\bс([0-3ов])\b", lambda match: match[0].upper(), title)
        return title[:1].upper() + title[1:]


def fuzzy_score(query: set[str], offer: Offer) -> float:
    words = set(offer.lemmas) | set(re.findall(r"\w+", offer.search_name))
    if not query or not words:
        return 0
    scores = []
    for token in query:
        score = max(token_similarity(token, word) for word in words)
        if len(token) >= 4 and score >= 65:
            score = 0.9 * score + 0.1 * partial_similarity(token, offer.search_name)
        scores.append(score if score >= 76 else 0)
    return sum(scores) / len(scores)


@lru_cache(maxsize=1)
def morphology() -> Any:
    try:
        analyzer = import_module("pymorphy3").MorphAnalyzer
    except ImportError:
        return None
    return analyzer()


@lru_cache(maxsize=8192)
def lemma(token: str) -> str:
    morph = morphology()
    return morph.parse(token)[0].normal_form.replace("ё", "е") if morph else token


def tokenize(text: str, category: str) -> list[str]:
    words = re.findall(r"\w+", text.replace("ё", "е") + " " + LABELS.get(category, ""))
    return list(dict.fromkeys(map(lemma, words)))


@lru_cache(maxsize=1)
def catalog() -> list[Offer]:
    rows = json.loads(
        (ROOT / "assets/catalog.json").read_text(encoding="utf-8"), parse_float=Decimal
    )
    offers = []
    for row in rows:
        name = normalize_for_llm(row["name"])
        name = re.sub(
            r"(?:\d+\s*[×xх]\s*)?\d+(?:\.\d+)?\s*(?:кг|г|л|мл|шт)\b", "", name
        ).strip(" ,.")
        category = category_of(name, row["base_unit"])
        attrs = {**DEFAULTS.get(category, {}), **attributes(name, category)}
        offers.append(
            Offer(
                row["offer_id"],
                row["supplier_id"],
                row["name"],
                category,
                row["base_unit"],
                Decimal(row["pack_quantity"]),
                Decimal(row["pack_price_rub"]),
                row["stock_packs"],
                attrs,
                name,
                tokenize(name, category),
            )
        )
    return offers


@lru_cache(maxsize=1)
def lexical_index() -> tuple[dict[str, float], float]:
    docs = catalog()
    counts = Counter(word for doc in docs for word in set(doc.lemmas))
    return (
        {
            word: math.log(1 + (len(docs) - df + 0.5) / (df + 0.5))
            for word, df in counts.items()
        },
        sum(len(doc.lemmas) for doc in docs) / len(docs),
    )


def bm25(query: set[str], doc: list[str]) -> float:
    idf, avg = lexical_index()
    frequencies = Counter(doc)
    return sum(
        idf[word] * freq * 2.5 / (freq + 1.5 * (0.25 + 0.75 * len(doc) / avg))
        for word, freq in frequencies.items()
        if word in query
    )


@lru_cache(maxsize=1)
def dense_index() -> tuple[Any, Any] | None:
    path = ROOT / "data/catalog_embeddings.npy"
    if not path.exists():
        return None
    try:
        np = import_module("numpy")
        TextEmbedding = import_module("fastembed").TextEmbedding

        matrix = np.load(path).astype(np.float32)
        if len(matrix) != len(catalog()):
            return None
        matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
        return TextEmbedding(
            model_name=os.getenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-small")
        ), matrix
    except ImportError, OSError, ValueError, RuntimeError:
        return None


def cosine_scores(query: str) -> list[float] | None:
    if os.getenv("EMBEDDING_MODE") != "onnx" or not (index := dense_index()):
        return None
    np = import_module("numpy")

    model, matrix = index
    vector = next(iter(model.embed(["query: " + query])))
    return (matrix @ vector / max(np.linalg.norm(vector), 1e-12)).tolist()


def fuse_gated_rrf(
    bm25_scores: list[float],
    fuzzy_scores: list[float],
    dense_scores: list[float] | None,
    modifiers: list[set[str]],
    query_tokens: set[str],
    dimension_matches: list[bool],
    weights: tuple[float, float, float] = (1, 1, 1),
) -> list[float]:
    channels = [
        (bm25_scores, 0.01, 0.5, weights[0]),
        (fuzzy_scores, 55, 76, weights[1]),
    ]
    if dense_scores is not None:
        channels.append((dense_scores, 0.35, 0.50, weights[2]))
    maximum = sum(w for _, _, _, w in channels) / 61
    scores = [0.0] * len(bm25_scores)
    for channel, entry, _, weight in channels:
        eligible = (i for i, value in enumerate(channel) if value >= entry)
        for rank, i in enumerate(
            sorted(eligible, key=channel.__getitem__, reverse=True), 1
        ):
            scores[i] += weight / (60 + rank)
    for i, score in enumerate(scores):
        if not any(channel[i] >= strong for channel, _, strong, _ in channels):
            scores[i] = 0
            continue
        score /= maximum
        if (modifiers[i] & STOP_MODIFIERS) - query_tokens:
            score *= 0.15
        if dimension_matches[i]:
            score = min(1.0, score * 1.08)
        scores[i] = score if score >= 0.25 else 0
    return scores


def search(request: ParsedRequest, base_unit: str) -> list[Offer]:
    docs = catalog()
    product_tokens = set(tokenize(request.product_core, ""))
    query = product_tokens | set(tokenize("", request.category_hint))
    tokens = query.union(request.hard_constraints.values())
    for allowed in request.allow_substitutions:
        tokens.update(allowed.values())
    scores = fuse_gated_rrf(
        [bm25(query, d.lemmas) for d in docs],
        [fuzzy_score(product_tokens, d) for d in docs],
        cosine_scores(request.product_core),
        [set(d.attrs.values()) for d in docs],
        tokens,
        [d.base_unit == base_unit for d in docs],
    )
    return [
        docs[i]
        for i in sorted(range(len(docs)), key=scores.__getitem__, reverse=True)
        if scores[i] and docs[i].category == request.category_hint
    ]
