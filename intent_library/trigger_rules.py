"""
trigger_rules.py — универсальный интерпретатор TriggerRules (ТЗ: "Скрипт читает
этот объект и применяет к данным страницы. Никакой магии."). Ничего не знает про
конкретные имена сигналов (gsc_impr_pct/csr_coverage/...) — просто сравнивает
значения из переданного dict `signals` с condition.value по condition.operator,
комбинирует по logic (AND/OR), возвращает decision_if_triggered/decision_if_not.

value условия может быть дробью-строкой вида "2/3" (буквальный пример ТЗ) —
parse_number приводит и её, и сигнал, к float для сравнения.
"""

from __future__ import annotations

import operator as _operator
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from schemas import intent_library as IL

_OPERATORS = {
    ">=": _operator.ge,
    "<=": _operator.le,
    ">": _operator.gt,
    "<": _operator.lt,
    "==": _operator.eq,
    "!=": _operator.ne,
}


def parse_number(value: float | int | str) -> float:
    """'2/3' -> 0.666...; иначе float(value)."""
    if isinstance(value, str) and "/" in value:
        num, den = value.split("/", 1)
        return float(num) / float(den)
    return float(value)


class MissingSignalError(KeyError):
    """signals не содержит поля, которое требует condition.field — честная ошибка,
    не молчаливое False: отсутствие сигнала обычно значит ошибку вызывающего кода
    (недосчитанный сигнал), а не 'условие не выполнено'."""


def evaluate(signals: dict[str, float], trigger_rules: "IL.TriggerRules") -> str:
    results: list[bool] = []
    for cond in trigger_rules.conditions:
        if cond.field not in signals:
            raise MissingSignalError(
                f"trigger_rules ссылается на сигнал {cond.field!r}, которого нет в signals "
                f"({sorted(signals)!r}) — проверь coverage_matrix.compute_signals"
            )
        op = _OPERATORS[cond.operator]
        results.append(op(parse_number(signals[cond.field]), parse_number(cond.value)))

    triggered = all(results) if trigger_rules.logic == IL.TriggerLogic.AND else any(results)
    return trigger_rules.decision_if_triggered if triggered else trigger_rules.decision_if_not
