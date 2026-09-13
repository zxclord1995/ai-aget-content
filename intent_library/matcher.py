"""
matcher.py — сопоставление сырого текста (GSC-запрос / заголовок конкурента /
PAA-вопрос / bold-фраза) с intent_id по query_patterns. Keyword matching с
нормализацией (lowercase), НЕ regex — так задано явно в ТЗ ("Маппинг запросов
на интенты использует keyword matching с нормализацией, а не regex"). Чистый
код, детерминированно, без LLM.

Правило группы (QueryPattern): match_type=AND — все слова must_contain должны
встретиться в тексте; match_type=OR — достаточно одного. Правило всего
query_patterns (список групп): группы между собой всегда OR — совпадение любой
одной группы значит "кандидат матчится на этот интент" (буквальный пример ТЗ:
"Если запрос содержит все слова из одной группы — маппится на diagnostic").
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from schemas import intent_library as IL


def normalize(text: str) -> str:
    """lowercase + ё->е нормализация (частый источник ложных промахов: "пришёл"
    vs "пришел"). Полной лемматизации не подключена (нет лемматизатора в стеке
    проекта) — честное ограничение, не имитация; см. докстринг модуля. Частично
    компенсируется тем, что must_contain обычно задают КОРЕНЬ слова ("отказ",
    "начисл"), а не полную словоформу — совпадение по подстроке само по себе
    покрывает падежи/окончания."""
    return text.strip().lower().replace("ё", "е")


def _group_matches(text_normalized: str, pattern: "IL.QueryPattern") -> bool:
    hits = [w for w in pattern.must_contain if normalize(w) in text_normalized]
    if pattern.match_type == IL.MatchType.AND:
        return len(hits) == len(pattern.must_contain)
    return len(hits) > 0


def text_matches_patterns(text: str, patterns: list["IL.QueryPattern"]) -> bool:
    """True, если text подходит под ХОТЯ БЫ ОДНУ группу query_patterns."""
    text_normalized = normalize(text)
    return any(_group_matches(text_normalized, p) for p in patterns)


def match_texts(texts: list[str], patterns: list["IL.QueryPattern"]) -> list[str]:
    """Подмножество texts, подошедшее хотя бы под одну группу — сохраняет исходные
    (не нормализованные) строки, порядок входа."""
    return [t for t in texts if t and text_matches_patterns(t, patterns)]
