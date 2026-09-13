"""
attribute_coverage.py — код-валидатор E.8 (правило 3.12, добавлено Этап 7): для
каждого A.12-атрибута (Block A, планируемое значение) буквальный поиск value в
финальном тексте Block C. Если A.12 недоступна на проекте (available=False) —
rows остаётся пустым, blocks_publication всегда False (см. docstring схемы
AttributeCoverageCheck) — нечего аудировать без источника, не наша выдумка.

location — какой content-H2/FAQ содержит значение, если найдено (для отчёта, не
для блокирующей логики).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_e as E


def build_attribute_coverage(
    *, is_ymyl: bool, attribute_rows: list[dict], located_texts: dict[str, str]
) -> "E.AttributeCoverageCheck":
    """located_texts: {label -> text}, напр. {"H2: Что такое X": "...", "FAQ: ...": "..."}."""
    rows = []
    for row in attribute_rows:
        if not isinstance(row, dict) or "value" not in row or "attribute_class" not in row:
            continue
        value_l = str(row["value"]).lower()
        location = next((label for label, text in located_texts.items() if value_l in text.lower()), None)
        status = E.AttributeCoverageStatus.COVERED if location else E.AttributeCoverageStatus.MISSING
        rows.append(
            E.AttributeCoverageRow(
                attribute_class=int(row["attribute_class"]), value=row["value"], location=location, status=status,
            )
        )
    return E.AttributeCoverageCheck(is_ymyl=is_ymyl, rows=rows)
