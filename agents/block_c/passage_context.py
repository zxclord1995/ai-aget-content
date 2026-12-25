"""
passage_context.py — обогащённый вход для passage_writer_agent (пункты 1-7
обсуждения «врайтер пассажа получает мало контекста»).

Собирает по каждому content-H2 / FAQ-вопросу из block_a + block_b:

  1. passage_format        — целевой формат вывода (PassageFormat) — решается
                             эвристикой decide_passage_format; разнообразие
                             формата — главный рычаг против «сплошной прозы».
  2. attribute_rows        — релевантные строки A.12 (класс + значение + источник)
                             вместо плоских строк key_facts.
  3. must_answer_questions — дословные вопросы из A.13/A.4, на которые H2 обязан
                             ответить (atomic answer отвечает на реальный запрос).
  4. reader_position       — early/mid/late + какие разделы читатель уже прошёл
                             (убирает повторные объяснения и «разобрано ниже»).
  5. target_len_band       — диапазон длины (слов) по impr-весу/роли.
  6. do_not_say            — чужие промокоды (T20), числа без источника.

build_competitor_excerpts() ниже больше НЕ используется для промпта writer'а
напрямую (2026-09-29, по прямому запросу оператора — сырой срез с чужих страниц
нёс мусор фильтров/дат-байлайнов и обрубался посреди слова, coverage_brief_text
от competitor_coverage_agent остался единственным источником "как пишут
конкуренты" в промпте). Функция остаётся — её единственный настоящий потребитель
теперь agents/block_c/pipeline.py::_plan_real_triplets_by_heading (реальные
триплеты с фрагментов конкурентов ДО письма, не текст для промпта).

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
      "как скачать", "как установить", "как настроить", "как зарегистрироваться",
      "куда ввод", "куда вводить", "куда вписать", "порядок действий"), PassageFormat.PROCEDURE),
    (("где взять", "где найти", "источник", "официальные источники", "каналы", "откуда"), PassageFormat.OPTIONS_LIST),
    (("сравнен", "отличия", "разниц", " vs ", "чем отлич", "или "), PassageFormat.COMPARISON_TABLE),
    # Спецификация ОДНОГО субъекта (условия/лимиты/параметры одного бонуса или
    # продукта) — не набор альтернатив для выбора, поэтому не COMPARISON_TABLE
    # (2026-09-30, по прямому запросу оператора: "разные типы таблиц на
    # странице, не одна переиспользуемая форма" — у конкурентов 2-3 разных
    # структуры таблиц, у нас ВСЕ табличные разделы были одной и той же формой
    # "варианты x критерии"). MARKET_TABLE — вертикальная форма "Показатель |
    # Значение" для одного объекта.
    (("услов", "лимит", "параметр", "характеристик", "тариф"), PassageFormat.MARKET_TABLE),
    # "Почему X не работает/не начислил/не сработал" — content-H2 версия 5.1j
    # (см. schemas.common.PassageFormat.DIAGNOSTIC_TABLE): та же форма, что
    # структурная роль FAILURE_DIAGNOSIS, но для органически возникшего H2, а
    # не гарантированного кодом раздела.
    (("не работает", "не начисля", "не начислил", "не сработал", "не пришёл", "не пришел"), PassageFormat.DIAGNOSTIC_TABLE),
    (("когда не", "кому подойдёт", "кому подойдет", "в каких случаях", "стоит ли", "если "), PassageFormat.SCENARIO),
    (("что такое", "что это", "что даёт", "что дает", "почему", "зачем"), PassageFormat.SHORT_DEFINITION),
)

_FORMULA_FORMAT: dict[PassageFormula, PassageFormat] = {
    # F1 ("Императив+Бренд+Промокод+Сумма+Условие") НЕ маппится на PROCEDURE
    # (2026-09-29, реальный кейс — страница промокода Балтбет): F1-F9 описывают
    # синтаксис ОДНОГО atomic-answer предложения (см. докстринг PassageFormat
    # ниже — формула и формат сознательно ортогональны), а не признак
    # многошаговой процедуры. F1 назначается почти каждому третьему разделу
    # страницы (это самый частый паттерн предложения в ТЗ), включая чисто
    # описательные разделы без единого шага ("какой бонус получают новые
    # игроки") — маппинг заставлял писателя открывать их нумерованным списком
    # императивных шагов там, где нет шагов вообще. Без heading-маркера такие
    # разделы теперь падают на NARRATIVE (дефолт ниже), не PROCEDURE.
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
    block_a: "A.BlockAArtifact", *, heading: str, axis_keywords: list[str], limit: int = 1,
    passage_format: "PassageFormat | None" = None,
) -> list[str]:
    # limit=1 (2026-09-29, прямой запрос оператора): 1 пассаж — 1 атомарный ответ
    # на 1 вопрос (принцип atomic answer, rules/block_c_rules.md) — 3 вопроса на
    # один пассаж требовали от писателя размазывать ответ по нескольким запросам
    # сразу, что и давало многотемные, перегруженные первые предложения.
    #
    # passage_format (тот же день, реальный кейс): чистое пересечение слов
    # заголовка с вопросом путает темы, а не только формулировки — заголовок
    # "Промокод Балтбет при регистрации: КАКОЙ БОНУС получают новые игроки"
    # (описание бонуса) получал вопрос "Как ВВЕСТИ промокод ПРИ РЕГИСТРАЦИИ?"
    # (это другая ось, процедура ввода — у неё свой H2), потому что оба текста
    # делят слова "промокод"/"балтбет"/"регистрации". A.13 question_map размечен
    # по answer_intent (agents/block_e/heading_taxonomy.AnswerType) — вопросы с
    # intent="process_step_modal" (процедурные "как сделать X") допускаются сюда,
    # только если у ЭТОГО раздела и так процедурный формат (PassageFormat.PROCEDURE);
    # иначе они предназначены для отдельного H2-инструкции, не для описательного.
    match_tokens = _tokens(heading) | {w.lower() for w in (axis_keywords or [])}
    is_procedure_section = passage_format == PassageFormat.PROCEDURE
    scored: list[tuple[int, int, str]] = []  # (overlap, impr, text)
    scored_non_procedural: list[tuple[int, int, str]] = []

    if block_a.a4_paa_map.available and isinstance(block_a.a4_paa_map.data, dict):
        for q in block_a.a4_paa_map.data.get("questions", []) or []:
            if isinstance(q, dict) and q.get("question"):
                text = q["question"]
                entry = (len(match_tokens & _tokens(text)), 10_000, text)  # PAA — высший приоритет
                scored.append(entry)
                scored_non_procedural.append(entry)

    if block_a.a13_question_map.available and isinstance(block_a.a13_question_map.data, dict):
        for q in block_a.a13_question_map.data.get("questions", []) or []:
            if not isinstance(q, dict):
                continue
            text = q.get("question_normalized") or q.get("question")
            if not text:
                continue
            entry = (len(match_tokens & _tokens(text)), int(q.get("impr_gsc", 0) or 0), text)
            scored.append(entry)
            if is_procedure_section or q.get("answer_intent") != "process_step_modal":
                scored_non_procedural.append(entry)

    # Предпочитаем тематически чистый список; если он пуст (страница без
    # процедурного H2 вообще) — откатываемся на общий, чтобы не терять покрытие.
    scored = [s for s in scored_non_procedural if s[0] > 0] or [s for s in scored if s[0] > 0]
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


# Потолок длины по ФОРМАТУ (2026-09-30, по прямому запросу оператора: реальный
# прогон дал short_definition — формат с жёстким потолком "максимум 3
# предложения" (_FORMAT_INSTRUCTION в passage_writer_agent.py) — целевой объём
# 110-180 слов из target_len_band(), посчитанный ТОЛЬКО по impr/top-3, без
# учёта формата. 110-180 на 3 предложения — по 35-60 слов каждое, прямое
# противоречие духу 2.11 ("простое предложение на одном вдохе"). Импортанс темы
# должен расти вширь (больше строк в таблице, больше шагов в процедуре), не
# длиннее единственный абзац текста — только "narrative" ничем не ограничен и
# использует impr-диапазон как есть.
_NON_NARRATIVE_LEN_CAP: dict[PassageFormat, tuple[int, int]] = {
    PassageFormat.SHORT_DEFINITION: _LEN_BAND_MINOR,
    PassageFormat.COMPARISON_TABLE: _LEN_BAND_MINOR,
    PassageFormat.MARKET_TABLE: _LEN_BAND_MINOR,
    PassageFormat.DIAGNOSTIC_TABLE: _LEN_BAND_MINOR,
    PassageFormat.PROCEDURE: _LEN_BAND_MID,
    PassageFormat.OPTIONS_LIST: _LEN_BAND_MID,
    PassageFormat.SCENARIO: _LEN_BAND_MID,
}


def _apply_format_len_cap(len_band: tuple[int, int], passage_format: PassageFormat) -> tuple[int, int]:
    cap = _NON_NARRATIVE_LEN_CAP.get(passage_format)
    if cap is None:
        return len_band
    return (min(len_band[0], cap[0]), min(len_band[1], cap[1]))


# ---------------------------------------------------------------------------
# Сборка
# ---------------------------------------------------------------------------


_COVERAGE_FORMATS = {f.value for f in PassageFormat}


@dataclass(frozen=True)
class PassageContext:
    passage_format: PassageFormat
    coverage_brief_text: str = ""  # LLM-разбор покрытия темы конкурентами (competitor_coverage_agent)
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
    axis_keywords: list[str],
    formula: "PassageFormula | None",
    role: str,
    impr_pct: float | None,
    is_top3: bool,
    position_index: int,
    total_sections: int,
    prior_headings: list[str],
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
    Если переданы: формат из брифа (если валиден) перебивает эвристику
    decide_passage_format. Не переданы — эвристика решает format сама.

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
    #
    # Раньше сюда же подмешивались sibling_headings (заголовки соседних разделов)
    # — убрано 2026-09-29 по прямому запросу оператора: это дублировало
    # _sibling_block в passage_writer_agent.py (тот же список, но с брифами —
    # больше пользы), только под другим, промокод-специфичным хардкодом текста.
    # do_not_say теперь только про то, что нельзя упоминать как живой/актуальный
    # вариант — чужие коды и мёртвые сущности, а не "о чём не писать" вообще.
    do_not_say = list(dict.fromkeys([*competitor_codes, *(extra_do_not_say or [])]))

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

    return PassageContext(
        passage_format=passage_format,
        coverage_brief_text=brief,
        format_source=format_source,
        attribute_lines=format_attribute_rows(attribute_rows),
        must_answer_questions=build_must_answer_questions(
            block_a, heading=heading, axis_keywords=axis_keywords, passage_format=passage_format,
        ),
        reader_position=reader_position,
        already_covered_headings=list(prior_headings),
        len_band=_apply_format_len_cap(
            target_len_band(role=role, impr_pct=impr_pct, is_top3=is_top3), passage_format
        ),
        do_not_say=do_not_say,
    )
