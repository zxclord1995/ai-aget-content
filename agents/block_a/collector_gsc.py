"""
Коллектор GSC-выгрузки (Часть 1.4c, Шаг 5 раздела 5.1). Чистый код, без LLM —
разбор табличного экспорта в структуру данных — счётная операция (ТЗ 2.5),
семантическая кластеризация хвостов в оси — это уже classifier_agent.py.

Формат входа НЕ фиксирован (см. решение по гибкости block_a.json, Этап 1): реальный
файл пользователя (GSC UI export "Performance on Search", лист "Queries") и
условный Wordstat-экспорт по-разному называют колонки. Парсер ищет колонки по
ключевым словам регистронезависимо, а не по жёсткому порядку — это то самое
"защитное чтение" по FlexibleSection, о котором предупреждает docstring block_a.schema.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import openpyxl


@dataclass(frozen=True)
class GscQueryRow:
    query: str
    impressions: int
    clicks: int = 0
    ctr: float | None = None
    position: float | None = None


_QUERY_HEADERS = ("query", "queries", "запрос", "keyword")
# "число запросов"/"частот*" — колонки Wordstat-экспорта (частотность фразы, не
# показы), "volume" — колонка Ahrefs Keywords Explorer. Один и тот же "запрос +
# частотный вес" контракт для функции ниже, источник таблицы ей не важен (см.
# докстринг модуля) — используется как fallback-источник частотности запросов,
# когда GSC-выгрузки нет (см. agents/block_a/live_serp_collector.py).
_IMPR_HEADERS = ("impressions", "показы", "число запросов", "частот", "volume")
_CLICKS_HEADERS = ("clicks", "клики")
_CTR_HEADERS = ("ctr",)
_POS_HEADERS = ("position", "позиция", "avg. pos")


def _find_column(header_row: tuple, keywords: tuple[str, ...]) -> int | None:
    for idx, cell in enumerate(header_row):
        if cell is None:
            continue
        name = str(cell).strip().lower()
        if any(kw in name for kw in keywords):
            return idx
    return None


def parse_gsc_export(path: str | Path, sheet_name: str | None = None) -> list[GscQueryRow]:
    """
    Разбирает query-level таблицу (GSC UI export "Performance on Search" -> лист
    "Queries", или любую таблицу с колонками запрос+показы). Перебирает листы книги,
    пока не найдёт подходящий по заголовкам — конкретное имя листа не жёстко задано.
    """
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
        impr_col = _find_column(header, _IMPR_HEADERS)
        if query_col is None or impr_col is None:
            continue

        clicks_col = _find_column(header, _CLICKS_HEADERS)
        ctr_col = _find_column(header, _CTR_HEADERS)
        pos_col = _find_column(header, _POS_HEADERS)

        results: list[GscQueryRow] = []
        for row in rows_iter:
            if query_col >= len(row) or row[query_col] is None:
                continue
            query = str(row[query_col]).strip()
            if not query:
                continue
            impressions = int(row[impr_col] or 0) if impr_col < len(row) else 0
            clicks = int(row[clicks_col] or 0) if clicks_col is not None and clicks_col < len(row) and row[clicks_col] is not None else 0
            ctr = (
                float(row[ctr_col])
                if ctr_col is not None and ctr_col < len(row) and row[ctr_col] is not None
                else None
            )
            position = (
                float(row[pos_col])
                if pos_col is not None and pos_col < len(row) and row[pos_col] is not None
                else None
            )
            results.append(
                GscQueryRow(query=query, impressions=impressions, clicks=clicks, ctr=ctr, position=position)
            )

        if results:
            return results

    raise ValueError(
        f"Не найден лист с колонками запрос+показы в {path!s}. "
        f"Проверенные листы: {sheets_to_try}"
    )


def total_impressions(rows: list[GscQueryRow]) -> int:
    return sum(r.impressions for r in rows)


def find_core_vertex(rows: list[GscQueryRow]) -> GscQueryRow | None:
    """
    Эвристика для Шага 5 (1.4c): вершина — запрос с максимальным impr, слова которого
    являются подмножеством слов у наибольшего числа других запросов. Возвращает
    кандидата по impr-весу; финальное решение — за classifier_agent.py/человеком.
    """
    if not rows:
        return None
    return max(rows, key=lambda r: r.impressions)
