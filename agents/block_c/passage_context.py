"""
passage_context.py — обогащённый вход для passage_writer_agent (пункты 1-7
обсуждения «врайтер пассажа получает мало контекста»).

Собирает по каждому content-H2 / FAQ-вопросу из block_a + block_b:

  1. competitor_excerpts   — 2-3 реальных фрагмента конкурентов по ЭТОЙ же оси
                             (a6_csm) — калибровка регистра/длины/концентрации
                             фактов, НЕ материал для копирования.
  2. passage_format        — целевой формат вывода (PassageFormat) — решается
                             эвристикой decide_passage_format; разнообразие
                             формата — главный рычаг против «сплошной прозы».
  3. attribute_rows        — релевантные строки A.12 (класс + значение + источник)
                             вместо плоских строк key_facts.
  4. must_answer_questions — дословные вопросы из A.13/A.4, на которые H2 обязан
                             ответить (atomic answer отвечает на реальный запрос).
  5. reader_position       — early/mid/late + какие разделы читатель уже прошёл
                             (убирает повторные объяснения и «разобрано ниже»).
  6. target_len_band       — диапазон длины (слов) по impr-весу/роли.
  7. do_not_say            — чужие промокоды (T20), темы соседних H2, числа без
                             источника.

Всё — чистый код (эвристики), кроме будущего LLM-вызова выбора формата по всему
outline разом (см. обсуждение) — здесь v1-эвристика, вынесенная в одну функцию,
чтобы её потом заменить одним вызовом.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_a as A
from schemas.common import PassageFormat, PassageFormula

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)

# Порог impr% content-H2, выше которого пассаж считается «крупным» (широкий
# диапазон длины). Ниже — «второстепенный» (узкий, короткий). ~медиана типичного
# распределения impr по осям на реальных проектах.
_MAJOR_IMPR_PCT = 8.0

_LEN_BAND_MAJOR = (110, 180)
_LEN_BAND_MID = (70, 130)
_LEN_BAND_MINOR = (45, 90)


def _tokens(text: str) -> set[str]:
    return set(_WORD_RE.findall((text or "").lower()))


# ---------------------------------------------------------------------------
# 2. Выбор формата вывода
# ---------------------------------------------------------------------------

# Маркеры в заголовке H2 -> формат. Проверяются по подстроке, порядок = приоритет.
_HEADING_FORMAT_MARKERS: tuple[tuple[tuple[str, ...], PassageFormat], ...] = (
    (("пошагов", "инструкц", "как ввести", "как активировать", "как получить", "как оформить",
      "куда ввод", "куда вводить", "куда вписать", "порядок действий"), PassageFormat.PROCEDURE),
    (("где взять", "где найти", "источник", "официальные источники", "каналы", "откуда"), PassageFormat.OPTIONS_LIST),
    (("сравнен", "отличия", "разниц", " vs ", "чем отлич", "или "), PassageFormat.COMPARISON_TABLE),
    (("когда не", "кому подойдёт", "кому подойдет", "в каких случаях", "стоит ли", "если "), PassageFormat.SCENARIO),
    (("что такое", "что это", "что даёт", "что дает", "почему", "зачем"), PassageFormat.SHORT_DEFINITION),
)

_FORMULA_FORMAT: dict[PassageFormula, PassageFormat] = {
    PassageFormula.F1: PassageFormat.PROCEDURE,
    PassageFormula.F3: PassageFormat.PROCEDURE,
    PassageFormula.F4: PassageFormat.OPTIONS_LIST,
    PassageFormula.F6: PassageFormat.OPTIONS_LIST,
    PassageFormula.F8: PassageFormat.OPTIONS_LIST,
    PassageFormula.F7: PassageFormat.COMPARISON_TABLE,
    PassageFormula.F5: PassageFormat.SCENARIO,
}


def decide_passage_format(
    *, heading: str, formula: "PassageFormula | None", is_faq: bool = False
) -> PassageFormat:
    """
    v1-эвристика: заголовок важнее формулы (он ближе к интенту читателя), формула —
    запасной сигнал, NARRATIVE — дефолт. Заменяется одним LLM-вызовом по всему
    outline, когда дойдут руки (см. обсуждение «кто решает формат»).
    """
    h = (heading or "").lower()
    for markers, fmt in _HEADING_FORMAT_MARKERS:
        if any(m in h for m in markers):
            return fmt
    if formula is not None and formula in _FORMULA_FORMAT:
        return _FORMULA_FORMAT[formula]
    if is_faq:
        # FAQ-ответ по умолчанию — короткая дефиниция (2-3 фразы), не проза на абзац.
        return PassageFormat.SHORT_DEFINITION
    return PassageFormat.NARRATIVE


# ---------------------------------------------------------------------------
# 1. Фрагменты конкурентов по оси
# ---------------------------------------------------------------------------


def _competitors_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a6_csm.available or not isinstance(block_a.a6_csm.data, dict):
        return []
    return [c for c in (block_a.a6_csm.data.get("competitors") or []) if isinstance(c, dict)]


def _excerpt_around(body_text: str, anchor: str, *, window: int = 700) -> str | None:
    if not body_text:
        return None
    idx = body_text.lower().find(anchor.lower()) if anchor else -1
    if idx < 0:
        return None
    start = idx
    chunk = body_text[start : start + window].strip()
    return re.sub(r"\s+", " ", chunk) or None


def build_competitor_excerpts(
    block_a: "A.BlockAArtifact", *, gsc_axis_ref: str | None, heading: str, limit: int = 3, fallback_window: int = 550
) -> list[tuple[str, str]]:
    """
    (competitor_name, excerpt) — до `limit` штук. Сперва фрагменты вокруг
    заголовков конкурентов, размеченных на ЭТУ ось (mapped_axis == gsc_axis_ref);
    если по оси ничего — берётся начало body_text 1-2 конкурентов как калибровка
    регистра (это всё равно «как об этой теме пишут люди»).
    """
    competitors = _competitors_from_block_a(block_a)
    out: list[tuple[str, str]] = []
    head_tokens = _tokens(heading)

    for comp in competitors:
        if len(out) >= limit:
            break
        name = comp.get("competitor_name") or comp.get("main_url") or "конкурент"
        body = comp.get("body_text") or ""
        headings = [h for h in (comp.get("headings") or []) if isinstance(h, dict)]
        # заголовок конкурента по той же оси, либо просто пересекающийся по словам
        cand = None
        for h in headings:
            if gsc_axis_ref and h.get("mapped_axis") == gsc_axis_ref:
                cand = h.get("heading_text")
                break
        if cand is None:
            for h in headings:
                if head_tokens & _tokens(h.get("heading_text", "")):
                    cand = h.get("heading_text")
                    break
        excerpt = _excerpt_around(body, cand) if cand else None
        if excerpt:
            out.append((name, excerpt))

    if not out:
        for comp in competitors[:2]:
            body = comp.get("body_text") or ""
            if not body:
                continue
            name = comp.get("competitor_name") or comp.get("main_url") or "конкурент"
            out.append((name, re.sub(r"\s+", " ", body[:fallback_window]).strip()))

    return out[:limit]


# ---------------------------------------------------------------------------
# 3. Релевантные атрибуты A.12
# ---------------------------------------------------------------------------


def format_attribute_rows(attribute_rows: list[dict] | None) -> list[str]:
    """A.12-строки -> человекочитаемые 'Класс — значение (источник)' для промпта."""
    if not attribute_rows:
        return []
    out: list[str] = []
    for row in attribute_rows:
        if not isinstance(row, dict) or "value" not in row:
            continue
        try:
            cls = A.AttributeClass(int(row["attribute_class"]))
            cls_name = A.ATTRIBUTE_CLASS_NAMES[cls]
        except (KeyError, ValueError, TypeError):
            cls_name = f"класс {row.get('attribute_class', '?')}"
        src = row.get("source")
        out.append(f"{cls_name} — {row['value']}" + (f" (источник: {src})" if src else ""))
    return out


# ---------------------------------------------------------------------------
# 4. Вопросы, на которые H2 обязан ответить
# ---------------------------------------------------------------------------


def build_must_answer_questions(
    block_a: "A.BlockAArtifact", *, heading: str, axis_keywords: list[str], limit: int = 3
) -> list[str]:
    match_tokens = _tokens(heading) | {w.lower() for w in (axis_keywords or [])}
    scored: list[tuple[int, int, str]] = []  # (overlap, impr, text)

    if block_a.a4_paa_map.available and isinstance(block_a.a4_paa_map.data, dict):
        for q in block_a.a4_paa_map.data.get("questions", []) or []:
            if isinstance(q, dict) and q.get("question"):
                text = q["question"]
                scored.append((len(match_tokens & _tokens(text)), 10_000, text))  # PAA — высший приоритет

    if block_a.a13_question_map.available and isinstance(block_a.a13_question_map.data, dict):
        for q in block_a.a13_question_map.data.get("questions", []) or []:
            if not isinstance(q, dict):
                continue
            text = q.get("question_normalized") or q.get("question")
            if not text:
                continue
            scored.append((len(match_tokens & _tokens(text)), int(q.get("impr_gsc", 0) or 0), text))

    scored = [s for s in scored if s[0] > 0]
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    seen: set[str] = set()
    out: list[str] = []
    for _, _, text in scored:
        key = text.strip().rstrip("?").lower()
        if key not in seen:
            seen.add(key)
            out.append(text if text.strip().endswith("?") else text.strip() + "?")
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# 6. Диапазон длины
# ---------------------------------------------------------------------------


def target_len_band(*, role: str, impr_pct: float | None, is_top3: bool) -> tuple[int, int]:
    if role != "content":
        return _LEN_BAND_MINOR
    if is_top3 or (impr_pct or 0) >= _MAJOR_IMPR_PCT:
        return _LEN_BAND_MAJOR
    if (impr_pct or 0) >= _MAJOR_IMPR_PCT / 2:
        return _LEN_BAND_MID
    return _LEN_BAND_MINOR


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------


_COVERAGE_FORMATS = {f.value for f in PassageFormat}


@dataclass(frozen=True)
class PassageContext:
    passage_format: PassageFormat
    competitor_excerpts: list[tuple[str, str]] = field(default_factory=list)
    coverage_brief_text: str = ""  # LLM-разбор покрытия темы конкурентами (competitor_coverage_agent); заменяет срез
    format_source: str = "heuristic"  # 'heuristic' | 'coverage_llm' | 'outline_llm' — откуда взят passage_format
    attribute_lines: list[str] = field(default_factory=list)
    must_answer_questions: list[str] = field(default_factory=list)
    reader_position: str = "mid"
    already_covered_headings: list[str] = field(default_factory=list)
    len_band: tuple[int, int] = _LEN_BAND_MID
    do_not_say: list[str] = field(default_factory=list)


def build_passage_context(
    *,
    block_a: "A.BlockAArtifact",
    heading: str,
    gsc_axis_ref: str | None,
    axis_keywords: list[str],
    formula: "PassageFormula | None",
    role: str,
    impr_pct: float | None,
    is_top3: bool,
    position_index: int,
    total_sections: int,
    prior_headings: list[str],
    sibling_headings: list[str],
    attribute_rows: list[dict] | None,
    competitor_codes: list[str],
    is_faq: bool = False,
    coverage_brief_text: str | None = None,
    coverage_format: str | None = None,
    table_headings: "list[str] | None" = None,
    extra_do_not_say: "list[str] | None" = None,
) -> PassageContext:
    """
    coverage_brief_text / coverage_format — от competitor_coverage_agent (LLM,
    один вызов на страницу, см. agents/block_c/competitor_coverage_agent.py).
    Если переданы: бриф заменяет строковый срез конкурентов, а формат из брифа
    (если валиден) перебивает эвристику decide_passage_format. Не переданы —
    поведение как раньше: срез build_competitor_excerpts + эвристика формата.

    table_headings (2026-09-26, block_b.table_headings — outline_builder решает
    РАЗОМ по всему Skeleton, с явным бюджетом таблиц на страницу, см. его
    докстринг) — высший приоритет из всех источников формата: если heading в
    этом списке, формат COMPARISON_TABLE безусловно, даже когда coverage_format
    предлагает что-то другое. Раньше единственным источником comparison_table
    была keyword-эвристика decide_passage_format ниже — без общего бюджета на
    страницу и без гарантии, что таблица реально появится (см. agents/block_e/
    aggregator.py::_headings_missing_promised_table). Пусто/None — поведение
    как раньше, эвристика/coverage_format решают как обычно.
    """
    if total_sections > 0:
        frac = position_index / max(total_sections - 1, 1)
        reader_position = "early" if frac < 0.34 else ("mid" if frac < 0.67 else "late")
    else:
        reader_position = "mid"

    # extra_do_not_say (2026-09-27) — сущности, прекратившие работу/приём ставок
    # (see _discontinued_entities_from_block_a в pipeline.py): не должны всплывать
    # как живой вариант в разделах, которым этот факт не назначен явно, иначе
    # получается прямое противоречие с тем единственным разделом, где статус
    # честно объяснён.
    do_not_say = list(dict.fromkeys([*competitor_codes, *sibling_headings, *(extra_do_not_say or [])]))

    if table_headings and heading in table_headings:
        passage_format = PassageFormat.COMPARISON_TABLE
        format_source = "outline_llm"
    elif coverage_format in _COVERAGE_FORMATS:
        passage_format = PassageFormat(coverage_format)
        format_source = "coverage_llm"
    else:
        passage_format = decide_passage_format(heading=heading, formula=formula, is_faq=is_faq)
        format_source = "heuristic"

    brief = (coverage_brief_text or "").strip()
    excerpts = (
        [] if brief else build_competitor_excerpts(block_a, gsc_axis_ref=gsc_axis_ref, heading=heading)
    )

    return PassageContext(
        passage_format=passage_format,
        competitor_excerpts=excerpts,
        coverage_brief_text=brief,
        format_source=format_source,
        attribute_lines=format_attribute_rows(attribute_rows),
        must_answer_questions=build_must_answer_questions(block_a, heading=heading, axis_keywords=axis_keywords),
        reader_position=reader_position,
        already_covered_headings=list(prior_headings),
        len_band=target_len_band(role=role, impr_pct=impr_pct, is_top3=is_top3),
        do_not_say=do_not_say,
    )
