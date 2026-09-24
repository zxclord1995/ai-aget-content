"""
opposition_candidates.py — П13 (SPEC-перестройка legalbet-text): "опровержение
ложного консенсуса" как источник Information Gain. Сильнейший дискриминант на
негативном контроле SPEC (3 из 4 лидеров против 1 из 8 у середины выдачи).

Метод — код, не LLM: для каждого ACTIVE-факта fact_library с locked=True либо
consensus_count>=min_consensus и числовым value ищем в ТЕЛАХ КОНКУРЕНТОВ
(не в нашем тексте — для этого есть fact_library/consistency.py) упоминания
predicate_label с числом, отличным от канона. Конкурент, который называет
устаревшую/неверную цифру, — готовый кандидат на явное опровержение в тексте
(П13: "Балтбет отменил бездепозитный фрибет 3000 ₽ — в списках других обзоров
он ещё встречается").

Код находит РАСХОЖДЕНИЕ (детерминированно), но не решает, стоит ли и как именно
формулировать опровержение — это остаётся passage_writer_agent (Block C),
получает список кандидатов как ещё один кусок контекста (см. pipeline.py
_opposition_candidates_from_block_a, тот же паттерн, что уже даёт
_planned_triplet_hints_from_block_a).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from schemas import fact_library as FL

_NUMBER_RE = re.compile(r"\d[\d\s]*(?:[.,]\d+)?")
_DEFAULT_WINDOW = 60

# Ф16 (SPEC-перестройка legalbet-text, 2.3 плана внедрения legalbet-skill):
# минимум 2 опровержения на страницу — не просто упоминание предиката канона,
# а явный contrast рядом с ним. Фразы из того же прямого хинта, который уже
# идёт писателю (см. _opposition_candidates_from_block_a в block_c/pipeline.py:
# "Х указывает Y ₽, но фактически Z ₽") плюс естественные синонимы.
_CONTRAST_MARKERS = (
    "но фактически", "на самом деле", "в действительности", "по факту", "но на деле",
)


@dataclass(frozen=True)
class OppositionCandidate:
    fact_id: str
    predicate_label: str
    canonical_value: str
    competitor_value: str
    context: str


def _numeric_token(value: str) -> str | None:
    m = _NUMBER_RE.search(value)
    return m.group(0).replace(" ", "") if m else None


def find_opposition_candidates(
    competitor_bodies: list[str],
    canonical_facts: "list[FL.Fact]",
    *,
    min_consensus: int = 2,
    window: int = _DEFAULT_WINDOW,
    max_candidates: int = 10,
) -> list[OppositionCandidate]:
    """Одна запись на факт (первое найденное расхождение у любого конкурента) —
    для явного опровержения в тексте достаточно знать, ЧТО опровергать, не
    собирать все встречи по всем конкурентам сразу."""
    candidates: list[OppositionCandidate] = []
    for fact in canonical_facts:
        if len(candidates) >= max_candidates:
            break
        if fact.status != FL.FactStatus.ACTIVE:
            continue
        if not (fact.locked or fact.consensus_count >= min_consensus):
            continue
        canonical = _numeric_token(fact.value)
        if canonical is None:
            continue
        label = (fact.predicate_label or fact.predicate).strip()
        if not label:
            continue

        found = False
        for body in competitor_bodies:
            if found:
                break
            for m in re.finditer(re.escape(label), body, re.IGNORECASE):
                start, end = max(0, m.start() - window), min(len(body), m.end() + window)
                window_text = body[start:end]
                nearby = {n.replace(" ", "") for n in _NUMBER_RE.findall(window_text)}
                mismatched = nearby - {canonical}
                if mismatched:
                    candidates.append(OppositionCandidate(
                        fact_id=fact.id, predicate_label=label, canonical_value=canonical,
                        competitor_value=sorted(mismatched)[0], context=window_text.strip(),
                    ))
                    found = True
                    break

    return candidates


def count_realized_oppositions(
    full_page_text: str, candidates: list[OppositionCandidate], *, window: int = 80,
) -> int:
    """
    Ф16 приёмки (SPEC-перестройка legalbet-text, 2.3 плана внедрения
    legalbet-skill): сколько из найденных кандидатов (find_opposition_candidates)
    реально дошли до готового текста как явное опровержение, а не просто
    затерялись в списке хинтов писателю. "Реально дошло" — предикат канона в
    тексте рядом (в пределах window символов) И с каноническим значением, И с
    хотя бы одним contrast-маркером — простое упоминание предиката без цифры и
    без контраста не считается (иначе любой абзац, где предикат встретился по
    другому поводу, ложно засчитывался бы как опровержение).

    Считает по КАНДИДАТАМ (максимум 1 засчёт на кандидата), не по маркерам
    странице целиком — иначе одно яркое "на самом деле" в вводном абзаце,
    не имеющее отношения ни к одному кандидату, засчитывалось бы как
    опровержение факта, которого текст вообще не касается.
    """
    text_lower = full_page_text.lower()
    count = 0
    for cand in candidates:
        label_lower = cand.predicate_label.lower()
        if not label_lower:
            continue
        for m in re.finditer(re.escape(label_lower), text_lower):
            start, end = max(0, m.start() - window), min(len(text_lower), m.end() + window)
            window_text = text_lower[start:end]
            if cand.canonical_value in window_text and any(marker in window_text for marker in _CONTRAST_MARKERS):
                count += 1
                break
    return count
