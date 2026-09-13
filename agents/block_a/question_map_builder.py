"""
question_map_builder.py — код-экстракция A.13 Question Map (правило 1.4j, Question
Phrase Extraction). Полностью алгоритмический — regex по вопросительным словам +
normalize + классификация через heading_taxonomy.classify_answer_type (та же
keyword-эвристика, что уже используется в Block E, ТЗ 2.5: countable — код).

Два источника из четырёх, названных правилом (см. докстринг схемы, class
QuestionRow, про PAA и "имплицитные вопросы" — честно не реализованы):
  1. GSC — строки collector_gsc.GscQueryRow, начинающиеся с вопросительного слова.
  2. Competitor H2 — заголовки collector_competitors.CompetitorHeading, уже
     оформленные как вопрос (оканчиваются на "?" или начинаются с вопросительного
     слова).

Дедупликация по нормализованному тексту (lower, без концевого "?") — один и тот
же вопрос не должен попадать дважды только потому, что встретился и в GSC, и в
заголовке конкурента; первое найденное вхождение выигрывает impr, если оно из GSC.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agents.block_e.heading_taxonomy import classify_answer_type

from schemas import block_a as A

_QUESTION_WORDS = (
    "как", "почему", "зачем", "где", "куда", "откуда", "когда", "что", "чем",
    "какой", "какая", "какое", "какие", "сколько", "можно ли", "нужно ли",
    "стоит ли", "есть ли",
)
_QUESTION_WORD_RE = re.compile(
    r"^\s*(?:" + "|".join(re.escape(w) for w in _QUESTION_WORDS) + r")\b",
    re.IGNORECASE,
)
_TRAILING_PUNCT_RE = re.compile(r"[?!.]+$")


def _looks_like_question(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    return stripped.endswith("?") or bool(_QUESTION_WORD_RE.match(stripped))


def normalize_question(text: str) -> str:
    """'как взять займ' -> 'Как взять займ?' (правило 1.4j, буквальный пример)."""
    body = _TRAILING_PUNCT_RE.sub("", text.strip())
    if not body:
        return "?"
    return body[0].upper() + body[1:] + "?"


def _dedup_key(normalized: str) -> str:
    return _TRAILING_PUNCT_RE.sub("", normalized.strip()).lower()


def build_question_map(
    *,
    gsc_rows: list,
    competitor_headings: list[tuple[int, str]],
    paa_questions: list[str] | None = None,
    top_n_for_h2_or_h3: int = 10,
) -> list["A.QuestionRow"]:
    """
    competitor_headings: [(level, text), ...] по всем сохранённым конкурентам,
    уже сплющенные вызывающим кодом (pipeline.py) — этот модуль не читает файлы.

    paa_questions: сырые тексты вопросов "Похожие вопросы" (People Also Ask) из
    живого SERP-сбора (integrations/serp_client.py -> GoogleSerpResult.related_
    questions, см. collector_serp.parse_paa_sheet для офлайн round-trip). Раньше
    этот канал (правило 1.4j называет его одним из четырёх источников) был честно
    не реализован — offline bbbold.xlsx его не содержит вообще. impr неизвестен
    (SERP, не GSC) — 0, как и у competitor_headings.

    target_h2_or_faq здесь не заполняется (см. докстринг схемы про план vs факт,
    тот же паттерн, что VertexRow.primary_h2) — Block C сам решает, куда именно
    поместить вопрос (свой H2 или FAQ), когда строит FAQ/skeleton.
    """
    seen: dict[str, "A.QuestionRow"] = {}
    order: list[str] = []

    def _add(question_text: str, source: "A.QuestionSource", impr: int) -> None:
        if not _looks_like_question(question_text):
            return
        normalized = normalize_question(question_text)
        key = _dedup_key(normalized)
        if key in seen:
            existing = seen[key]
            if impr > existing.impr_gsc:
                seen[key] = existing.model_copy(update={"impr_gsc": impr})
            return
        seen[key] = A.QuestionRow(
            question_id="Q0",  # переприсваивается после сортировки, ниже
            question_normalized=normalized,
            source=source,
            impr_gsc=impr,
            answer_intent=classify_answer_type(normalized).value,
        )
        order.append(key)

    for row in gsc_rows:
        _add(row.query, A.QuestionSource.GSC, row.impressions)

    for _level, text in competitor_headings:
        _add(text, A.QuestionSource.COMPETITOR_H2, 0)

    for question_text in paa_questions or []:
        _add(question_text, A.QuestionSource.PAA, 0)

    rows = [seen[k] for k in order]
    rows.sort(key=lambda r: r.impr_gsc, reverse=True)
    return [r.model_copy(update={"question_id": f"Q{i + 1}"}) for i, r in enumerate(rows)]


def top_questions_by_impr(questions: list["A.QuestionRow"], n: int = 10) -> list["A.QuestionRow"]:
    """Правило 1.4j: 'Top-10 question phrases по impr -> обязательно H3 или H2'."""
    return sorted(questions, key=lambda q: q.impr_gsc, reverse=True)[:n]
