"""
predicate_validator.py — код-валидатор контролируемого словаря предикатов (3.6).

Predicate в schemas/block_d.schema.py.TripletRow — НЕ Enum (осознанно, см. docstring
CONTROLLED_PREDICATES_RU: geo-overlay легитимно расширяет словарь без правки схемы).
Значит проверку членства в словаре не может сделать Pydantic — её обязан делать код
(ТЗ 2.5: "любая проверка, сводимая к словарю, реализуется в коде на этапе гейта, а
не как вопрос к модели"). triplet_generator_agent.py может вернуть predicate вне
словаря (например, синоним) — это не тихо принимается и не тихо отбрасывается,
а помечается invalid, чтобы pipeline.py мог залогировать и решить (оставить с
warning, заменить на ближайший каноничный, или исключить триплет).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_d as D

CONTROLLED_PREDICATES_RU = D.CONTROLLED_PREDICATES_RU
GEO_OVERLAY_PREDICATES_RU = D.GEO_OVERLAY_PREDICATES_RU


def normalize_predicate(raw: str) -> str:
    """LLM может вернуть 'не доступен для' вместо 'не_доступен_для' — нормализуем пробелы."""
    return raw.strip().lower().replace(" ", "_").replace("-", "_")


def validate_predicate(raw: str, *, allow_geo_overlay: bool = False) -> tuple[str, bool]:
    """Возвращает (нормализованный_предикат, является_ли_словарным)."""
    normalized = normalize_predicate(raw)
    vocabulary = CONTROLLED_PREDICATES_RU | (GEO_OVERLAY_PREDICATES_RU if allow_geo_overlay else frozenset())
    return normalized, normalized in vocabulary


def validate_predicates_batch(
    raw_predicates: list[str], *, allow_geo_overlay: bool = False
) -> list[tuple[str, str, bool]]:
    """Возвращает [(исходный, нормализованный, valid), ...] — для отчёта pipeline.py."""
    return [
        (raw, *validate_predicate(raw, allow_geo_overlay=allow_geo_overlay))
        for raw in raw_predicates
    ]
