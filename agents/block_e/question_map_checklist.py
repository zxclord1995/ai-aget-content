"""
question_map_checklist.py — код-валидатор E.12 (правило 1.4j): чек-лист покрытия
A.13 Question Map финальным Skeleton/FAQ Block C. Три пункта буквально по правилу:

  1. A.13 содержит >=30 question phrases (предупреждение, informational)
  2. Все PAA-вопросы (impr>=100) закрыты в FAQ (блокирующее) — здесь адаптировано:
     "PAA" в этом пайплайне заменён A.13-строками с source=GSC (см. докстринг
     schemas/block_a.schema.py про честное сужение источника — настоящего
     PAA-блока SERP нет, только GSC-вопросы и вопросы конкурентов).
  3. Top-10 question phrases по impr имеют H3 или H2 (блокирующее) — здесь H3
     Block C реализован только как FAQ (плоский список вопрос-ответ, без
     вложенных H3 внутри H2), поэтому "H3" проверяется как вхождение в FAQ, "H2"
     — как вхождение в skeleton_headings, буквально по тексту правила ("H2 или FAQ").
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_e as E

_PAA_LIKE_IMPR_THRESHOLD = 100
_MIN_QUESTION_PHRASES = 30
_TOP_N = 10


def _dedup_key(text: str) -> str:
    return text.strip().rstrip("?").lower()


def build_question_map_checklist(
    *, question_rows: list[dict], skeleton_headings: list[str], faq_questions: list[str]
) -> list["E.ChecklistItem"]:
    coverage_targets = {_dedup_key(h) for h in skeleton_headings} | {_dedup_key(q) for q in faq_questions}

    items: list["E.ChecklistItem"] = []

    items.append(
        E.ChecklistItem(
            item_id="1.4j-question-map-volume", category="question-map",
            description=f"A.13 содержит >={_MIN_QUESTION_PHRASES} question phrases",
            item_type=E.ChecklistItemType.WARNING, passed=len(question_rows) >= _MIN_QUESTION_PHRASES,
            notes=f"Найдено: {len(question_rows)}",
        )
    )

    gsc_source_questions = [
        q for q in question_rows
        if isinstance(q, dict) and q.get("source") == "GSC" and q.get("impr_gsc", 0) >= _PAA_LIKE_IMPR_THRESHOLD
    ]
    if gsc_source_questions:
        uncovered = [
            q["question_normalized"] for q in gsc_source_questions
            if _dedup_key(q.get("question_normalized", "")) not in coverage_targets
        ]
        items.append(
            E.ChecklistItem(
                item_id="1.4j-paa-like-coverage", category="question-map",
                description=f"Все GSC-вопросы с impr>={_PAA_LIKE_IMPR_THRESHOLD} (proxy PAA) закрыты в FAQ/H2",
                item_type=E.ChecklistItemType.BLOCKING, passed=len(uncovered) == 0,
                notes=f"Не закрыто: {uncovered}" if uncovered else None,
            )
        )

    top_questions = sorted(
        (q for q in question_rows if isinstance(q, dict)),
        key=lambda q: q.get("impr_gsc", 0), reverse=True,
    )[:_TOP_N]
    if top_questions:
        uncovered_top = [
            q["question_normalized"] for q in top_questions
            if _dedup_key(q.get("question_normalized", "")) not in coverage_targets
        ]
        items.append(
            E.ChecklistItem(
                item_id="1.4j-top10-question-coverage", category="question-map",
                description="Top-10 question phrases по impr имеют H2 или закрыты в FAQ",
                item_type=E.ChecklistItemType.BLOCKING, passed=len(uncovered_top) == 0,
                notes=f"Не закрыто: {uncovered_top}" if uncovered_top else None,
            )
        )

    return items
