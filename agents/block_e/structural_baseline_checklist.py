"""
structural_baseline_checklist.py — код-валидатор: присутствие baseline-секций
(5.1d), product-YMYL H2 (5.1f) и Decision Support H2 (5.1h) в финальном Block B
Skeleton + Block C baseline_sections. Прямое чтение уже посчитанных структур,
без нового текстового поиска — эти секции типизированы с самого Block B.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_b as B
from schemas import block_e as E


def build_structural_baseline_checklist(
    *, is_ymyl: bool, block_b: "B.BlockBArtifact"
) -> "E.StructuralBaselineChecklist":
    baseline_present = {
        entry.section_type.value: entry.is_present for entry in block_b.baseline_sections
    }
    product_ymyl_present = {
        key: True for key in block_b.product_ymyl_5_1f
    }
    decision_support_present = {
        "when_not_to_take": block_b.decision_support_5_1h.when_not_to_take is not None,
        "scenario_table": block_b.decision_support_5_1h.scenario_table is not None,
    }
    return E.StructuralBaselineChecklist(
        is_ymyl=is_ymyl,
        baseline_4_sections_present=baseline_present,
        product_ymyl_3_h2_present=product_ymyl_present,
        decision_support_2_h2_present=decision_support_present,
    )
