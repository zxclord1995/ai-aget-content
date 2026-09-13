"""
plural_bridge.py — код-проверка правила 9.9b (T_plural_context, 14-й тип
триплета): шаблон "[ЕД] — один из N [МН] ..." в LEAD/Intro, мостик между формами
числа главной сущности. Чистый regex-поиск шаблона (ТЗ 2.5), не вопрос к модели.

Честная оговорка: полноценная классификация SINGULAR/PLURAL/AMBIGUOUS/NEUTRAL по
всем GSC-запросам (правило 1.4k, Plural Symmetry) требует знать, какая форма —
множественное число главной сущности на русском (морфология), которой у нас нет
без справочника словоформ. Здесь проверяется только САМ ФАКТ наличия мостика в
LEAD по шаблону "[ЕД] — один из ... [МН]", а не полная норма 1.4k (доля PLURAL/
BOTH H2 пропорционально impr) — это отдельное, более крупное правило, не
реализованное на этом проходе.
"""

from __future__ import annotations

import re

# "[ЕД] — один из N [МН]..." — вариации тире и связки "один из"/"одна из"/"одно из"
_PLURAL_BRIDGE_RE = re.compile(
    r"[а-яё]+\s*[—-]\s*(?:один|одна|одно)\s+из\s+(?:\d+\+?\s+)?[а-яё]+", re.IGNORECASE
)


def find_plural_bridge(text: str) -> str | None:
    """Возвращает найденный фрагмент шаблона T_plural_context, если есть, иначе None."""
    match = _PLURAL_BRIDGE_RE.search(text)
    return match.group(0) if match else None


def has_plural_bridge(text: str) -> bool:
    return find_plural_bridge(text) is not None
