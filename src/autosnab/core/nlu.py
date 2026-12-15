import hashlib
import json
import re
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from decimal import Decimal
from itertools import pairwise
from time import perf_counter_ns

import msgspec

type Abbreviations = Mapping[str, str | Mapping[str, str]]
UNITS = {
    "kg": r"кг|килограмм\w*|кило|kg",
    "g": r"г|гр|грамм\w*|g",
    "l": r"л|литр\w*|l",
    "ml": r"мл|миллилитр\w*|ml",
    "pcs": r"шт|штук\w*|pcs|яиц\w*|яйц\w*",
    "des": r"дес|десятк\w*|десяток|des",
}
AMOUNT = re.compile(
    r"(?<![\w.\-])(\d+(?:\.\d+)?)\s*(" + "|".join(UNITS.values()) + r")\b"
)
SUBSTITUTE = re.compile(r"\b(?:можно|допустим\w*|допуска\w+|или|подойдет|разреш\w+)\b")
CATEGORIES = {
    "egg": r"яйц|яиц",
    "tomato": r"томат|помидор|черри",
    "butter": r"спред|сливоч\w*\s+масл|масл\w*\s+сливоч",
    "oil": r"масл\w*\s+раст|подсолн|оливк|растительн\w*\s+масл|нераф|раф",
    "milk": r"молок|молочк|овсян\w*\s+напит|напит\w*\s+овсян|сгущен",
    "cream": r"слив(?:ки|ок|кам\w*|ках)",
    "flour": r"мук[аеиуой]",
    "poultry": r"филе|грудк|бедр|индей|куриц",
    "cheese": r"сыр|моц+арел|сулугун",
    "rice": r"рис\b|рис[ауе]\b",
}
FACETS = {
    "milk": ("fat_pct", "processing"),
    "butter": ("fat_pct",),
    "cream": ("fat_pct",),
    "egg": ("egg_category",),
    "flour": ("grain", "grade"),
    "poultry": ("cut", "state"),
    "tomato": ("variety",),
    "cheese": ("cheese_type", "usage"),
    "oil": ("oil_type", "refining"),
    "rice": ("rice_type",),
}
RULES = {
    "processing": {
        "uht": r"ультра|ультр\b|упт\b|у/?паст|uht",
        "pasteurized": "пастер|паст\\b",
        "sterilized": "стерил",
    },
    "grain": {"wheat": "пшен", "rye": "ржан", "corn": "кукуруз", "rice": "рисов"},
    "grade": {
        "highest": r"высш|в\s*/\s*с|вс\b|выс\.",
        "first": r"перв|1(?:-?[ыийяго]+)?\s*(?:сорт|с\b)|1/с",
        "second": r"втор|2\s*сорт",
    },
    "species": {
        "quail": "перепел",
        "turkey": "индей|индюш",
        "chicken": r"кур(?:ин|иц|\b)",
        "duck": "утк|утин",
    },
    "variety": {"plum": r"слив(?:овид|к)", "round": "кругл", "cherry": "черри"},
    "state": {
        "canned": "консерв|конс\\b",
        "frozen": r"замор|зам\b|морож|свежеморож",
        "fresh": "свеж",
        "chilled": r"охл|охлаж",
    },
    "cut": {"breast": "груд", "thigh": "бед", "wing": "крыл", "leg": "голен|окороч"},
    "cheese_type": {
        "product": r"сырн\w*\s+прод",
        "mozzarella": "моц+арел",
        "suluguni": "сулугун",
        "parmesan": "пармез",
        "cheddar": "чеддер",
    },
    "usage": {"pizza": "пицц", "brine": "рассол"},
    "oil_type": {
        "sunflower": "подсолн",
        "olive": "олив",
        "corn": "кукуруз",
        "rapeseed": "рапс",
    },
    "refining": {"unrefined": r"не\s*раф", "refined": "раф"},
    "rice_type": {
        "parboiled": "пропар",
        "long": "длинн",
        "round": "кругл",
        "basmati": "басмат",
        "jasmine": "жасмин",
    },
    "origin_type": {
        "spread": "спред",
        "condensed": "сгущен",
        "oat": "овсян",
        "plant": "растит|кокос|соев|миндал",
        "goat": "козь",
        "dairy": "коров|молочн|питьев|сливочн",
    },
}
FIELDS = {
    "milk": ("origin_type", "processing"),
    "butter": ("origin_type",),
    "cream": ("origin_type",),
    "egg": ("species",),
    "flour": ("grain", "grade"),
    "poultry": ("species", "cut", "state"),
    "tomato": ("variety", "state"),
    "cheese": ("cheese_type", "usage"),
    "oil": ("oil_type", "refining"),
    "rice": ("rice_type",),
}
DEFAULTS = {
    "egg": {"species": "chicken"},
    "poultry": {"species": "chicken"},
    "milk": {"origin_type": "dairy"},
    "cream": {"origin_type": "dairy"},
    "butter": {"origin_type": "dairy"},
    "tomato": {"state": "fresh"},
}


PRODUCT_NAMES = {
    "milk": "молоко",
    "butter": "масло сливочное",
    "oil": "масло растительное",
    "cream": "сливки",
    "flour": "мука пшеничная",
    "egg": "яйцо куриное",
    "tomato": "томаты",
    "poultry": "филе куриной грудки",
    "cheese": "сыр моцарелла",
    "rice": "рис",
}
DEFAULT_UNAMBIGUOUS = {
    "паст.": "пастеризованное",
    "пшен.": "пшеничная",
    "кур.": "куриное",
    "раст.": "растительное",
    "охл.": "охлаждённое",
    "зам.": "замороженное",
    "подс.": "подсолнечное",
    "раф.": "рафинированное",
    "нераф.": "нерафинированное",
}
DEFAULT_AMBIGUOUS = {
    "слив.": "сливочное / сливки",
    "мол.": "молочные / молоко",
    "с/м": "свежемороженое",
}


class ParsedRequest(msgspec.Struct, kw_only=True):
    product_core: str
    category_hint: str = ""
    quantity: Decimal | None = None
    unit: str = ""
    hard_constraints: dict[str, str] = msgspec.field(default_factory=dict)
    allow_substitutions: list[dict[str, str]] = msgspec.field(default_factory=list)
    missing_attrs: list[str] = msgspec.field(default_factory=list)


class Telemetry(msgspec.Struct):
    latency_ms: int = 0
    cache_hit: bool = False
    dict_hash: str = ""


def normalize_text(text: str, abbrev_config: Abbreviations | None = None) -> str:
    text = re.sub(r"(?<=\d),(?=\d)", ".", text.lower().replace("ё", "е"))
    text = re.sub(r"(?<=[а-я])\.(?=[а-я])", ". ", text)
    text = re.sub(r"\b[cс]([01оo])\b", lambda m: "с1" if m[1] == "1" else "с0", text)
    contextual = {
        "слив.": "сливочное" if "масл" in text else "сливки",
        "мол.": "молочные" if "сливк" in text else "молоко",
        "с/м": DEFAULT_AMBIGUOUS["с/м"],
    }
    config = abbrev_config or {}
    replacements = DEFAULT_UNAMBIGUOUS | contextual
    for tier in ("ambiguous", "unambiguous", "custom_overrides"):
        values = config.get(tier, {})
        if isinstance(values, Mapping):
            replacements.update(
                (key.lower(), f"{key} ({value})" if tier == "ambiguous" else value)
                for key, value in values.items()
                if tier != "ambiguous" or key.lower() not in contextual
            )
    replacements.update({k.lower(): v for k, v in config.items() if isinstance(v, str)})
    pattern = "|".join(map(re.escape, sorted(replacements, key=len, reverse=True)))
    text = re.sub(
        r"(?<!\w)(" + pattern + r")(?!\w)", lambda m: replacements[m[0]], text
    )
    return " ".join(text.lower().replace("ё", "е").split())


def dict_hash(config: Abbreviations | None) -> str:
    return hashlib.sha256(json.dumps(config or {}, sort_keys=True).encode()).hexdigest()


def make_nlu_cache_key(
    normalized_text: str, abbrev_config: Abbreviations | None
) -> str:
    return hashlib.sha256(
        f"{dict_hash(abbrev_config)}|{normalized_text}".encode()
    ).hexdigest()


def category_of(text: str, unit: str) -> str:
    for category, pattern in CATEGORIES.items():
        if re.search(r"\b(?:" + pattern + ")", text):
            return category
    if re.search(r"\bмасл", text):
        return "oil" if unit in ("l", "ml") else "butter"
    return ""


def attributes(text: str, category: str) -> dict[str, str]:
    attrs = {}
    for field in FIELDS.get(category, ()):
        for value, pattern in RULES[field].items():
            if re.search(r"\b(?:" + pattern + ")", text):
                attrs[field] = value
                break
    if category in ("butter", "cream", "milk"):
        fat = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*%", text) or re.search(
            r"\b(\d{1,2}\.\d+|[1-9]\d)\b(?!\.\d)", text
        )
        if fat:
            attrs["fat_pct"] = format(Decimal(fat[1]).normalize(), "f")
    if category == "egg" and (egg := re.search(r"\b[сc]([0-3ов])\b", text)):
        attrs["egg_category"] = "С" + egg[1].upper()
    if re.search(r"без\s*[- ]?лактоз|лактоз\w*\s+free|lactose[- ]?free", text):
        attrs["lactose_free"] = "true"
    return attrs


def normalize_product_core(core: str, unit: str) -> str:
    from .search import catalog, token_similarity

    category = category_of(core, unit)
    roots = {
        label.split()[0]: label
        for group, label in PRODUCT_NAMES.items()
        if not category or group == category
    }
    if not category or category == "cheese":
        roots["моцарелла"] = PRODUCT_NAMES["cheese"]
    if not category:
        roots["масло"] = PRODUCT_NAMES["oil" if unit in ("l", "ml") else "butter"]
    known_words = {word for offer in catalog() for word in offer.search_name.split()}

    def correct(match: re.Match[str]) -> str:
        word = match[0]
        if word in known_words or word in roots:
            return word
        ranked = sorted(
            (
                (
                    100 if root.startswith(word) else token_similarity(word, root),
                    root,
                    label,
                )
                for root, label in roots.items()
            ),
            reverse=True,
        )
        score, root, label = ranked[0]
        if score < 78 or (len(ranked) > 1 and score - ranked[1][0] < 8):
            return word
        remaining = core[: match.start()] + core[match.end() :]
        extra_fields = attributes(label, category)
        stated = attributes(remaining, category)
        if extra_fields.keys() & stated.keys() or (
            label.startswith("масло ") and re.search(r"сливоч|растительн", remaining)
        ):
            return root
        return label

    return re.sub(r"\b[а-я]{3,}\b", correct, core)


def parse_rules(normalized: str, hint: str = "") -> ParsedRequest:
    match = AMOUNT.search(normalized)
    if not match and re.search(r"\b(?:яйц|яиц)", normalized):
        match = re.search(r"\b(\d+)\b(?=.*\b(?:яйц|яиц))()", normalized)
    unit = next(
        (k for k, p in UNITS.items() if match and re.fullmatch(p, match[2])), ""
    )
    if match and not match[2]:
        unit = "pcs"
    quantity = Decimal(match[1]) if match else None
    clean = normalized
    if match:
        end = match.start(2) if match[2].startswith(("яйц", "яиц")) else match.end()
        clean = normalized[: match.start()] + " " + normalized[end:]
    clean = re.sub(r"^\s*можно\s+", "", clean)
    parts = SUBSTITUTE.split(clean)
    core = normalize_product_core(parts[0].strip(" .,;-"), unit)
    category = category_of(core, unit) or hint
    attrs = {**DEFAULTS.get(category, {}), **attributes(core, category)}
    variants = []
    for before, part in pairwise(parts):
        if re.search(r"\b(?:не|нельзя|запрещено)\s*$", before) or re.match(
            r"\s*не\s+", part
        ):
            continue
        alternative = attributes(part, category)
        if alternative:
            variants.append(alternative)
    return ParsedRequest(
        product_core=core,
        category_hint=category,
        quantity=quantity,
        unit=unit,
        hard_constraints=attrs,
        allow_substitutions=variants,
        missing_attrs=[name for name in FACETS.get(category, ()) if name not in attrs],
    )


_cache: OrderedDict[str, ParsedRequest] = OrderedDict()


async def parse_batch(
    texts: Sequence[str], abbrev_config: Abbreviations | None = None
) -> tuple[list[ParsedRequest], Telemetry]:
    start = perf_counter_ns()
    telemetry = Telemetry(dict_hash=dict_hash(abbrev_config))
    keys = []
    found = {}
    pending = {}
    for text in texts:
        normalized = normalize_text(text, abbrev_config)
        cache_key = make_nlu_cache_key(normalized, abbrev_config)
        keys.append(cache_key)
        if cache_key in _cache:
            _cache.move_to_end(cache_key)
            found[cache_key] = _cache[cache_key]
        else:
            pending[cache_key] = normalized
    telemetry.cache_hit = bool(keys) and not pending
    for cache_key, normalized in pending.items():
        request = parse_rules(normalized)
        found[cache_key] = request
        _cache[cache_key] = request
        if len(_cache) > 1024:
            _cache.popitem(last=False)
    telemetry.latency_ms = (perf_counter_ns() - start) // 1000000
    return [deepcopy(found[k]) for k in keys], telemetry
