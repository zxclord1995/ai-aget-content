"""
Google Knowledge Graph Search — заполнение MID/KG Category (колонки 4-5, 9.3)
триплет-таблицы. Полностью алгоритмический код, без LLM (ТЗ 2.5): сопоставление
canonical_entity с KG-сущностью — счётная задача (сравнение resultScore), не
семантическое суждение.

Дизайн под принцип "не сырое в контекст": наружу отдаётся только KgLookupResult
(mid, kg_category, confidence) — сырой JSON-ответ API (description, images,
detailedDescription и т.д.) нигде дальше не передаётся и не логируется целиком.

Если топ-кандидат явно лучше второго (score_ratio >= _CONFIDENT_RATIO или
единственный результат) — назначаем автоматически. Если кандидаты близки по
score — оставляем None и confidence="ambiguous": разрешение неоднозначности
(если понадобится) — отдельный, более узкий LLM-вызов над coротким шорт-листом
кандидатов, не над этим модулем.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

import requests

_ENDPOINT = "https://kgsearch.googleapis.com/v1/entities:search"
_CONFIDENT_RATIO = 1.5  # топ-score должен быть минимум в 1.5 раза выше второго
_GENERIC_TYPES = frozenset({"Thing"})  # схема.org тип-заглушка, не несёт категории


@dataclass(frozen=True)
class KgCandidate:
    mid: str | None
    name: str
    types: tuple[str, ...]
    score: float


@dataclass(frozen=True)
class KgLookupResult:
    mid: str | None
    kg_category: str | None
    confidence: str  # "high" | "ambiguous" | "none" | "error"
    candidates: tuple[KgCandidate, ...] = field(default_factory=tuple)


def _extract_candidate(item: dict) -> KgCandidate | None:
    result = item.get("result")
    if not isinstance(result, dict):
        return None
    raw_id = result.get("@id")  # напр. "kg:/m/0hn95nk"
    mid = raw_id.split(":", 1)[1] if isinstance(raw_id, str) and ":" in raw_id else raw_id
    types = tuple(t for t in result.get("@type", []) if t not in _GENERIC_TYPES)
    name = result.get("name", "")
    score = float(item.get("resultScore", 0.0))
    return KgCandidate(mid=mid, name=name, types=types, score=score)


@lru_cache(maxsize=512)
def lookup_entity(
    name: str,
    *,
    api_key: str | None = None,
    languages: str = "ru",
    limit: int = 5,
    timeout_s: float = 10.0,
) -> KgLookupResult:
    """
    Ищет сущность в Google Knowledge Graph. Кэшируется по имени — один и тот же
    canonical_entity в разных триплетах не тратит отдельный запрос к API.
    """
    key = api_key or os.environ.get("GOOGLE_KNOWLEDGE_GRAPH_API_KEY")
    if not key:
        return KgLookupResult(mid=None, kg_category=None, confidence="error")

    try:
        response = requests.get(
            _ENDPOINT,
            params={"query": name, "key": key, "languages": languages, "limit": limit, "indent": "false"},
            timeout=timeout_s,
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError):
        return KgLookupResult(mid=None, kg_category=None, confidence="error")

    items = payload.get("itemListElement", [])
    candidates = tuple(c for c in (_extract_candidate(item) for item in items) if c is not None)
    if not candidates:
        return KgLookupResult(mid=None, kg_category=None, confidence="none", candidates=candidates)

    top = candidates[0]
    is_confident = len(candidates) == 1 or (
        candidates[1].score <= 0 or top.score / candidates[1].score >= _CONFIDENT_RATIO
    )
    if not is_confident:
        return KgLookupResult(mid=None, kg_category=None, confidence="ambiguous", candidates=candidates)

    kg_category = top.types[0] if top.types else None
    return KgLookupResult(mid=top.mid, kg_category=kg_category, confidence="high", candidates=candidates)
