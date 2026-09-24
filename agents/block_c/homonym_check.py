"""
homonym_check.py — П21 (SPEC-перестройка legalbet-text, 2.4 плана внедрения
legalbet-skill): параметры-омонимы (депозит/срок/коэффициент и т.п.) должны
быть явно разведены в тексте, а не смешаны под одним словом.

Таблица омонимов — library/<vertical>/homonyms.yaml, ручная, по аналогии с
taxonomy.yaml в той же директории (не в rules/ — это структурированные данные
ниши, не текст промпта, тот же принцип, что уже у facts.jsonl/taxonomy.yaml).

Метод — код, не LLM: термин считается потенциально смешанным, если он
встречается в тексте >=2 раз с РАЗНЫМИ числами в непосредственном окружении.
Если рядом с этими вхождениями встречается хотя бы 2 разные формулировки
значений термина из таблицы (частичное текстовое совпадение начала
формулировки) — считаем, что текст сам себя разводит, не нарушение.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from fact_library.store import LIBRARY_ROOT

_NUMBER_RE = re.compile(r"\d[\d\s]*(?:[.,]\d+)?")
_DEFAULT_WINDOW = 40
_MEANING_PREFIX_LEN = 20  # частичное совпадение начала формулировки, не всей фразы целиком


@dataclass(frozen=True)
class HomonymAmbiguity:
    term: str
    numbers_found: list[str]
    context: str


def homonyms_path(vertical: str) -> Path:
    return LIBRARY_ROOT / vertical / "homonyms.yaml"


def load_homonym_table(vertical: str) -> dict[str, list[str]]:
    path = homonyms_path(vertical)
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {k: list(v) for k, v in data.items() if isinstance(v, list)}


def check_homonym_disambiguation(
    text: str, homonym_table: dict[str, list[str]], *, window: int = _DEFAULT_WINDOW,
) -> list[HomonymAmbiguity]:
    text_lower = text.lower()
    ambiguities: list[HomonymAmbiguity] = []

    for term, meanings in homonym_table.items():
        occurrences = list(re.finditer(re.escape(term), text, re.IGNORECASE))
        if len(occurrences) < 2:
            continue

        numbers_and_context: list[tuple[str, str]] = []
        for i, m in enumerate(occurrences):
            # Окно НЕ должно заходить за середину расстояния до соседнего
            # вхождения того же термина — иначе на двух близких вхождениях
            # (частая ситуация в плотном EAV-тексте) окна перекрываются и
            # находят ЧУЖОЕ число только потому что оно ближе по символам
            # (реальный баг, пойманный на тесте: "просто ближайшее число"
            # без учёта соседних вхождений давало то же число для обоих).
            left_bound = 0 if i == 0 else (occurrences[i - 1].end() + m.start()) // 2
            right_bound = len(text) if i == len(occurrences) - 1 else (m.end() + occurrences[i + 1].start()) // 2
            start = max(m.start() - window, left_bound)
            end = min(m.end() + window, right_bound)
            window_text = text[start:end]
            nums = _NUMBER_RE.findall(window_text)
            if nums:
                numbers_and_context.append((nums[0].replace(" ", ""), window_text.strip()))

        distinct_numbers = {n for n, _ in numbers_and_context}
        if len(distinct_numbers) < 2:
            continue  # не смешаны или числа не найдены рядом вообще

        meaning_hits = sum(
            1 for meaning in meanings if meaning[:_MEANING_PREFIX_LEN].lower() in text_lower
        )
        if meaning_hits >= 2:
            continue  # текст сам разводит значения — не нарушение

        ambiguities.append(HomonymAmbiguity(
            term=term, numbers_found=sorted(distinct_numbers),
            context=numbers_and_context[0][1],
        ))

    return ambiguities
