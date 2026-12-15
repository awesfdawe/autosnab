import re
from pathlib import Path
from typing import Self

import msgspec
from rapidfuzz import fuzz

from autosnab.models import BaseUnit, CatalogOffer

_LATIN_TO_CYRILLIC = str.maketrans(
    {
        "a": "а",
        "b": "в",
        "c": "с",
        "e": "е",
        "h": "н",
        "k": "к",
        "m": "м",
        "o": "о",
        "p": "р",
        "t": "т",
        "x": "х",
        "y": "у",
    }
)
_CYRILLIC_OR_DIGIT_RE = re.compile(r"[а-я0-9]")
_PACK_INFO_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:[×x*]\s*\d+(?:[.,]\d+)?\s*)?(?:кг|г|гр|л|мл|шт|уп)\b",
    re.IGNORECASE,
)
_DECIMAL_COMMA_RE = re.compile(r"(\d),(\d)")
_CLEAN_PUNCT_RE = re.compile(r"[^\w\s.%]+")
_MULTI_SPACE_RE = re.compile(r"\s+")


def _replace_homoglyphs(token: str) -> str:
    if _CYRILLIC_OR_DIGIT_RE.search(token):
        return token.translate(_LATIN_TO_CYRILLIC)
    return token


def normalize_text(text: str) -> str:
    value = text.lower().replace("ё", "е")
    value = _DECIMAL_COMMA_RE.sub(r"\1.\2", value)
    value = _CLEAN_PUNCT_RE.sub(" ", value)
    tokens = [_replace_homoglyphs(token) for token in value.split()]
    return _MULTI_SPACE_RE.sub(" ", " ".join(tokens)).strip()


def strip_pack_info(text: str) -> str:
    return _MULTI_SPACE_RE.sub(" ", _PACK_INFO_RE.sub(" ", text)).strip()


class CatalogEntry(msgspec.Struct, frozen=True):
    offer: CatalogOffer
    search_name: str
    search_category: str
    search_full: str


class ScoredCandidate(msgspec.Struct, frozen=True):
    offer: CatalogOffer
    score: float
    matched_query: str


class CatalogIndex:
    def __init__(self, offers: list[CatalogOffer]) -> None:
        self._offers = list(offers)
        self._entries = [
            CatalogEntry(
                offer=offer,
                search_name=normalize_text(strip_pack_info(offer.name)),
                search_category=normalize_text(offer.category),
                search_full=normalize_text(
                    f"{offer.category} {strip_pack_info(offer.name)}"
                ),
            )
            for offer in self._offers
        ]
        self._by_id = {offer.offer_id: offer for offer in self._offers}

    @classmethod
    def from_json_file(cls, path: Path) -> Self:
        raw = path.read_bytes()
        offers = msgspec.json.decode(raw, type=list[CatalogOffer])
        return cls(offers)

    @property
    def offers(self) -> list[CatalogOffer]:
        return list(self._offers)

    def get_offer(self, offer_id: str) -> CatalogOffer | None:
        return self._by_id.get(offer_id)

    def search_candidates_scored(
        self,
        queries: list[str],
        unit: BaseUnit | None = None,
        limit: int = 15,
        score_cutoff: float = 40.0,
    ) -> list[ScoredCandidate]:
        query_pairs: list[tuple[str, str]] = []
        for raw_query in queries:
            stripped = raw_query.strip()
            if not stripped:
                continue
            normalized = normalize_text(strip_pack_info(stripped))
            if normalized:
                query_pairs.append((stripped, normalized))

        pool = [
            entry
            for entry in self._entries
            if unit is None or entry.offer.base_unit == unit
        ]
        if not pool:
            return []
        if not query_pairs:
            return [
                ScoredCandidate(offer=entry.offer, score=0.0, matched_query="")
                for entry in pool[:limit]
            ]

        scored: list[tuple[float, str, CatalogEntry]] = []
        scored_by_id: dict[str, tuple[float, str]] = {}
        for entry in pool:
            best_score = 0.0
            best_query = query_pairs[0][0]
            for raw_query, query in query_pairs:
                name_w = fuzz.WRatio(query, entry.search_name)
                name_set = fuzz.token_set_ratio(query, entry.search_name)
                full_set = fuzz.token_set_ratio(query, entry.search_full)
                cat_score = fuzz.partial_ratio(query, entry.search_category)
                score = max(
                    0.55 * name_w + 0.45 * name_set,
                    0.9 * full_set,
                    0.85 * cat_score,
                )
                if score > best_score:
                    best_score = score
                    best_query = raw_query
            scored.append((best_score, best_query, entry))
            scored_by_id[entry.offer.offer_id] = (best_score, best_query)

        scored.sort(key=lambda item: (-item[0], item[2].offer.offer_id))

        selected_items: list[ScoredCandidate] = []
        seen_ids: set[str] = set()
        for score, matched_query, entry in scored:
            if score < score_cutoff and selected_items:
                break
            if entry.offer.offer_id not in seen_ids:
                selected_items.append(
                    ScoredCandidate(
                        offer=entry.offer,
                        score=round(score, 1),
                        matched_query=matched_query,
                    )
                )
                seen_ids.add(entry.offer.offer_id)
            if len(selected_items) >= limit:
                break

        if len(selected_items) < limit and selected_items:
            top_categories = list(
                dict.fromkeys(item.offer.category for item in selected_items[:2])
            )
            for category in top_categories:
                for entry in pool:
                    if (
                        entry.offer.category == category
                        and entry.offer.offer_id not in seen_ids
                    ):
                        score, matched_query = scored_by_id[entry.offer.offer_id]
                        selected_items.append(
                            ScoredCandidate(
                                offer=entry.offer,
                                score=round(score, 1),
                                matched_query=matched_query,
                            )
                        )
                        seen_ids.add(entry.offer.offer_id)
                        if len(selected_items) >= limit:
                            break
                if len(selected_items) >= limit:
                    break

        return selected_items

    def search_candidates(
        self,
        queries: list[str],
        unit: BaseUnit | None = None,
        limit: int = 15,
        score_cutoff: float = 40.0,
    ) -> list[CatalogOffer]:
        return [
            item.offer
            for item in self.search_candidates_scored(
                queries=queries,
                unit=unit,
                limit=limit,
                score_cutoff=score_cutoff,
            )
        ]
