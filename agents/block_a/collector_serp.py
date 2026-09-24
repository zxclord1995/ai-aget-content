"""
Коллектор SERP/bold-выгрузки (Часть 1.4b, 1.4b-EXT). Чистый код, без LLM.

Реальный формат — bbbold.xlsx пользователя: лист 'results' с колонками
query/pos/url/domain/base_domain/title_bolds/text_bolds/is_featured/... Другие
инструменты называют колонки иначе, поэтому парсер, как и collector_gsc.py, ищет
по ключевым словам, а не по фиксированному порядку.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import openpyxl


@dataclass(frozen=True)
class SerpSnippetRow:
    query: str
    position: int | None
    url: str
    domain: str
    base_domain: str
    title_bold: str | None
    text_bold: str | None
    is_featured: bool
    # Полный текст сниппета (passages/passage целиком, не только <hlword>-фрагменты)
    # — доступен только из живого xmlriver-сбора (integrations/serp_client.py);
    # bbbold.xlsx исторически этого не содержит, поэтому по умолчанию None и
    # офлайн-парсинг ничего не теряет (см. докстринг parse_serp_bold_export).
    text_full: str | None = None
    # Харвест-паспорт (SPEC-перестройка legalbet-text, П1): класс источника
    # bold-фрагмента внутри сниппета — эвристика classify_source_class() ниже,
    # НЕ реальная зона страницы донора (её у нас нет — только SERP-выдача, не
    # DOM конкурента). Пока не используется family-builder'ом (bold_family_
    # builder.py трогать рискованно — реализует правило 9.10 дословно), но
    # доступно как данные для будущего потребителя без ещё одного прохода
    # парсинга. source_class="unknown", если не удалось классифицировать.
    source_class: str = "unknown"
    # Дата харвеста (П1 "паспорт съёма"). None для офлайн-парсинга bbbold.xlsx —
    # выгрузка могла быть сделана недели назад, честнее не проставлять дату вовсе,
    # чем выдать дату парсинга файла за дату наблюдения в выдаче (см. docstring
    # parse_serp_bold_export — тот же принцип не выдумывать, что и у text_full).
    # Заполняется по-настоящему только на живом пути — integrations/serp_client.py
    # (fetch_google_serp), вызываемом из live_serp_collector.py.
    harvested_at: date | None = None


_QUERY_HEADERS = ("query", "запрос")
_POS_HEADERS = ("pos",)
_URL_HEADERS = ("url",)
_DOMAIN_HEADERS = ("domain",)
_BASE_DOMAIN_HEADERS = ("base_domain",)
_TITLE_BOLD_HEADERS = ("title_bold",)
_TEXT_BOLD_HEADERS = ("text_bold",)
_TEXT_FULL_HEADERS = ("text_full",)
_FEATURED_HEADERS = ("is_featured", "featured")


def classify_source_class(
    *, title_bold: str | None, text_bold: str | None, is_featured: bool
) -> str:
    """
    Эвристика "класса источника" bold-фрагмента внутри сниппета (П1 паспорт
    съёма) — не зона страницы донора (у нас нет её DOM, только выдача), а грубая
    классификация по тому, ИЗ ЧЕГО собран сниппет:
      - featured snippet почти всегда собирается из definitional-абзаца страницы
        (первый экран/лид) -> "lead";
      - подсветка есть только в title, текста нет -> "meta" (заголовок/сниппет
        сгенерирован из title+meta, не из тела);
      - текст с маркерами списка/нумерации -> "list" (переиспользует те же
        regex, что classify_fs_format ниже — тот же сигнал, другая цель);
      - иначе -> "body".
    Честная неопределённость, не скрытый дефолт (тот же принцип, что у
    classify_fs_format) — но "body" как терминальный случай, не None, потому что
    отсутствие подсветки уже отфильтровано выше по стеку (bold_text_corpus).
    """
    if is_featured:
        return "lead"
    if title_bold and not text_bold:
        return "meta"
    if text_bold and (_FS_BULLET_RE.search(text_bold) or _FS_NUMBERED_STEP_RE.search(text_bold)):
        return "list"
    if text_bold:
        return "body"
    return "unknown"


def _find_column(header_row: tuple, keywords: tuple[str, ...]) -> int | None:
    for idx, cell in enumerate(header_row):
        if cell is None:
            continue
        name = str(cell).strip().lower()
        if any(kw in name for kw in keywords):
            return idx
    return None


def _cell(row: tuple, idx: int | None):
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def parse_serp_bold_export(path: str | Path, sheet_name: str | None = None) -> list[SerpSnippetRow]:
    """Разбирает лист вида bbbold.xlsx 'results': один SERP-сниппет на строку."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheets_to_try = [sheet_name] if sheet_name else wb.sheetnames

    for name in sheets_to_try:
        if name not in wb.sheetnames:
            continue
        ws = wb[name]
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header = tuple(next(rows_iter))
        except StopIteration:
            continue

        query_col = _find_column(header, _QUERY_HEADERS)
        url_col = _find_column(header, _URL_HEADERS)
        domain_col = _find_column(header, _DOMAIN_HEADERS)
        if query_col is None or url_col is None or domain_col is None:
            continue  # не тот лист (напр. 'main' или '*_x_top' сводки)

        pos_col = _find_column(header, _POS_HEADERS)
        base_domain_col = _find_column(header, _BASE_DOMAIN_HEADERS)
        title_bold_col = _find_column(header, _TITLE_BOLD_HEADERS)
        text_bold_col = _find_column(header, _TEXT_BOLD_HEADERS)
        text_full_col = _find_column(header, _TEXT_FULL_HEADERS)
        featured_col = _find_column(header, _FEATURED_HEADERS)

        results: list[SerpSnippetRow] = []
        for row in rows_iter:
            query = _cell(row, query_col)
            url = _cell(row, url_col)
            domain = _cell(row, domain_col)
            if not query or not url or not domain:
                continue
            pos_val = _cell(row, pos_col)
            title_bold_val = str(v) if (v := _cell(row, title_bold_col)) else None
            text_bold_val = str(v) if (v := _cell(row, text_bold_col)) else None
            is_featured_val = bool(_cell(row, featured_col) or 0)
            results.append(
                SerpSnippetRow(
                    query=str(query).strip(),
                    position=int(pos_val) if pos_val is not None else None,
                    url=str(url),
                    domain=str(domain),
                    base_domain=str(_cell(row, base_domain_col) or domain),
                    title_bold=title_bold_val,
                    text_bold=text_bold_val,
                    is_featured=is_featured_val,
                    text_full=(str(v) if (v := _cell(row, text_full_col)) else None),
                    source_class=classify_source_class(
                        title_bold=title_bold_val, text_bold=text_bold_val, is_featured=is_featured_val,
                    ),
                )
            )
        if results:
            return results

    raise ValueError(
        f"Не найден лист с колонками query/url/domain в {path!s}. Проверенные листы: {sheets_to_try}"
    )


def top_competitor_domains(
    rows: list[SerpSnippetRow], *, top_n_positions: int = 10, min_appearances: int = 1
) -> list[tuple[str, int]]:
    """
    Правило 1.4f, Шаг 1: конкуренты — домены с наибольшим числом запросов кластера,
    где домен ранжируется в топ-N позиций. Возвращает (base_domain, n_queries),
    отсортировано по убыванию. Порог "средний pos <= 7" — это гейт/классификатор,
    не коллектор: здесь фиксируется только сырое покрытие по позициям.
    """
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        if row.position is not None and row.position <= top_n_positions:
            counts[row.base_domain] += 1
    filtered = [(d, n) for d, n in counts.items() if n >= min_appearances]
    return sorted(filtered, key=lambda item: item[1], reverse=True)


def bold_text_corpus(rows: list[SerpSnippetRow]) -> list[str]:
    """Все непустые text_bolds — вход для vertex/predicate/bold-family экстракторов."""
    return [r.text_bold for r in rows if r.text_bold]


def full_text_corpus(rows: list[SerpSnippetRow]) -> list[str]:
    """
    Все непустые text_full — полный текст сниппета (не только подсвеченные слова).
    Только живой xmlriver-сбор (integrations/serp_client.py) заполняет text_full;
    bbbold.xlsx-офлайн — никогда. Использовать там, где раньше был bold_text_corpus
    как единственный источник (напр. GAP detection) и полный текст даёт больше
    контекста, чем вырезанные bold-фрагменты.
    """
    return [r.text_full for r in rows if r.text_full]


_PAA_QUERY_HEADERS = ("query", "запрос")
_PAA_QUESTION_HEADERS = ("question", "вопрос")


def parse_paa_sheet(path: str | Path, sheet_name: str = "paa") -> list[str]:
    """
    Читает опциональный лист 'paa' (колонки query/question) из того же workbook,
    что и SERP-выгрузка — вход A.13/A.11 (PAA как источник интентов). Лист
    заполняется только живым xmlriver-сбором (see integrations/serp_client.py:
    GoogleSerpResult.related_questions); если листа нет — честный пустой список,
    не ошибка (тот же паттерн 'нет источника', что у остальных секций Block A).
    Дедуплицирует по нормализованному тексту вопроса, порядок первого вхождения.
    """
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if sheet_name not in wb.sheetnames:
        return []
    ws = wb[sheet_name]
    rows_iter = ws.iter_rows(values_only=True)
    try:
        header = tuple(next(rows_iter))
    except StopIteration:
        return []

    question_col = _find_column(header, _PAA_QUESTION_HEADERS)
    if question_col is None:
        return []

    seen: set[str] = set()
    questions: list[str] = []
    for row in rows_iter:
        q = _cell(row, question_col)
        if not q:
            continue
        text = str(q).strip()
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        questions.append(text)
    return questions


# ---------------------------------------------------------------------------
# A.13 — Featured Snippets (правило 9.5c/9.12 FSM.1), чистая эвристика формата
# ---------------------------------------------------------------------------

# Порядок важен (как в heading_taxonomy.py): более специфичный паттерн раньше
# общего. TABLE/LIST детектируются по буквальным маркерам-разделителям, которые
# SERP-парсер обычно сохраняет в text_bold (переносы строк, псевдо-табуляция,
# нумерация) — ALGORITHM/QA_PAGE/DEFINITION по ключевым словам самого текста.
_FS_NUMBERED_STEP_RE = re.compile(r"(?:^|\n)\s*\d+[.)]\s+\S")
_FS_BULLET_RE = re.compile(r"(?:^|\n)\s*[-•*]\s+\S")
_FS_TABLE_SEP_RE = re.compile(r"[|\t]|\s{3,}")

_FS_ALGORITHM_KEYWORDS = ("шаг ", "шаги", "инструкция", "как ", "чтобы")
_FS_QA_KEYWORDS = ("вопрос", "ответ", "часто задава")
_FS_DEFINITION_KEYWORDS = ("это ", "— это", "-это", "означает", "представляет собой")


def classify_fs_format(snippet_text: str) -> str | None:
    """
    Эвристика формата FS-блока (правило 9.5c, Шаг 2 алгоритма FS-зеркалирования):
    таблица / список / определение / алгоритм / QAPage. Возвращает строковое
    значение FeaturedSnippetFormat или None, если ни один паттерн не подошёл —
    честная неопределённость (та же природа, что heading_taxonomy fallback), не
    скрывается за случайным дефолтом.
    """
    if not snippet_text:
        return None
    text_l = snippet_text.lower()
    if _FS_TABLE_SEP_RE.search(snippet_text):
        return "table"
    if _FS_BULLET_RE.search(snippet_text) or _FS_NUMBERED_STEP_RE.search(snippet_text):
        return "list"
    if any(kw in text_l for kw in _FS_QA_KEYWORDS):
        return "qa_page"
    if any(kw in text_l for kw in _FS_ALGORITHM_KEYWORDS):
        return "algorithm"
    if any(kw in text_l for kw in _FS_DEFINITION_KEYWORDS):
        return "definition"
    return None


def featured_snippet_rows(rows: list[SerpSnippetRow]) -> list[dict]:
    """
    A.13: строки SERP-выгрузки с is_featured=True -> сырые dict-записи (та же
    FlexibleSection-форма, что остальные секции Block A). impr здесь не
    агрегирован по запросу (это делает collector_gsc через GSC-выгрузку) —
    оставлен 0 по умолчанию, pipeline.py досчитывает его через gsc_rows, если
    GSC-выгрузка доступна.
    """
    return [
        {
            "query": r.query,
            "domain": r.domain,
            "snippet_text": r.text_full or r.text_bold or r.title_bold or "",
            "fs_format": classify_fs_format(r.text_full or r.text_bold or ""),
            "impr": 0,
        }
        for r in rows
        if r.is_featured and (r.text_bold or r.title_bold)
    ]
