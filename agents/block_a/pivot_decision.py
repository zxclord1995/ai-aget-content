"""
pivot_decision.py — Шаг 2 пайплайна 5.1 (Pivot decision): "Проверить, нужна ли
отдельная страница или это часть существующей pillar. Если fan-out осей <6, не
выделять отдельной страницей. Если >12 — дробить по pivot-оси (БК / тип бонуса /
триггер)." Чистый код (ТЗ 2.5) — счёт классифицированных осей и сравнение с
порогом, не вопрос к модели.

"Fan-out осей" здесь — количество осей A.1, классифицированных 1.4h в классы,
которые становятся отдельными H2 (V1_VALID_H2_CLASSES: MANDATORY_H2/MANDATORY_MID/
NICHE_DIFFERENTIATOR/KEEP_CONVERSION) — это ровно то множество осей, которое
Skeleton Matrix Validation (5.1e, Блок B) тоже трактует как H2-кандидатов, так что
использование того же критерия здесь не вводит новое, отдельное понятие "fan-out
оси" помимо уже посчитанного в пайплайне.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

_MIN_AXES_FOR_OWN_PAGE = 6
_MAX_AXES_BEFORE_SPLIT = 12

_H2_WORTHY_CLASSES = {"MANDATORY_H2", "MANDATORY_MID", "NICHE_DIFFERENTIATOR", "KEEP_CONVERSION"}


def count_fanout_axes(axes: list[dict]) -> int:
    return sum(1 for a in axes if isinstance(a, dict) and a.get("class_1_4h") in _H2_WORTHY_CLASSES)


def decide_pivot(axis_count: int) -> tuple[bool, list[str]]:
    """
    Возвращает (needs_own_page, warnings). Ниже 6 осей — страница не набирает
    достаточно самостоятельного контента, логичнее раздел существующей pillar.
    Больше 12 — сигнал дробить по pivot-оси, а не пытаться закрыть всё одной
    страницей (см. правило 1.2: "Одна pillar-страница с подразделами" — риск
    размытия сигнала при слишком широком fan-out).
    """
    needs_own_page = axis_count >= _MIN_AXES_FOR_OWN_PAGE
    warnings: list[str] = []
    if axis_count < _MIN_AXES_FOR_OWN_PAGE:
        warnings.append(
            f"Fan-out осей ({axis_count}) < {_MIN_AXES_FOR_OWN_PAGE} — по Шагу 2 (1.2) "
            "разумнее не выделять отдельную страницу, а сделать раздел существующей pillar."
        )
    elif axis_count > _MAX_AXES_BEFORE_SPLIT:
        warnings.append(
            f"Fan-out осей ({axis_count}) > {_MAX_AXES_BEFORE_SPLIT} — по Шагу 2 (1.2) "
            "стоит раздробить на несколько страниц по pivot-оси (БК/тип бонуса/триггер), "
            "а не закрывать всё одной страницей."
        )
    return needs_own_page, warnings
