"""
Code-validator V1-V4 (правило 5.1e). Чистый код (ТЗ 2.5) — заполняет
SkeletonMatrixValidation ДО того, как гейт B->C (orchestrator/gates.py,
gate_b_to_c) её проверит. Разделение по ТЗ репо-структуре: skeleton_builder_agent.py
(LLM) строит сырой Skeleton, этот файл — только счёт/сравнение по готовым данным,
не вопрос к модели.

Вход:
  axes     — list[dict], оси A.1 из block_a.json (FlexibleSection.data['axes']),
             уже с полем class_1_4h (см. agents/block_a/axis_matrix.py).
  skeleton — list[SkeletonRow], типизированный Pydantic-объект (строит
             skeleton_builder_agent.py), не dict — Block B, в отличие от Block A,
             не нуждается в гибком формате: это уже НАШ артефакт, не сырой экспорт
             стороннего инструмента (см. обсуждение гибкости в Этапе 1).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_b as B


def validate_v1(skeleton: list) -> list:
    """V1: класс оси допустим для роли H2 — только для content-строк с заданным axis_class."""
    results = []
    for row in skeleton:
        if row.role != B.SkeletonSectionRole.CONTENT or row.axis_class is None:
            continue
        is_valid = row.axis_class in B.V1_VALID_H2_CLASSES
        results.append(B.V1RowResult(heading=row.heading, axis_class=row.axis_class, is_valid=is_valid))
    return results


def validate_v2(axes: list[dict], skeleton: list) -> list:
    """V2: каждая ось A.1 с impr>=2% имеет точку входа (H2/H3/FAQ) в Skeleton."""
    results = []
    for axis in axes:
        impr_pct = axis.get("impr_pct", 0.0)
        if impr_pct < 2:
            continue
        covered_by = next(
            (row.heading for row in skeleton if row.gsc_axis_ref == axis.get("axis_name")), None
        )
        results.append(B.V2AxisCoverage(axis_name=axis["axis_name"], impr_pct=impr_pct, covered_by=covered_by))
    return results


def validate_v3(axes: list[dict], skeleton: list) -> list:
    """V3: все KEEP_CONVERSION-оси имеют H2/H3, несмотря на низкий impr."""
    results = []
    for axis in axes:
        if axis.get("class_1_4h") != "KEEP_CONVERSION":
            continue
        covered_by = next(
            (row.heading for row in skeleton if row.gsc_axis_ref == axis.get("axis_name")), None
        )
        results.append(B.V3KeepConversionCoverage(axis_name=axis["axis_name"], covered_by=covered_by))
    return results


def validate_v4(skeleton: list) -> "B.V4StructuralBalance":
    """
    V4: структурный баланс без учёта baseline/5.1f/5.1h строк (роль CONTENT только).
    DEFINITIONAL/PROCEDURAL/CONDITIONAL считаются по SkeletonRow.fanout_axis_type
    (правило 1.6) — полю, добавленному на Этапе 4 специально для этой проверки.
    "Каталог инстансов с F7-таблицей" считается по formula=F7, т.к. этот сигнал
    уже был в схеме и однозначно определяет табличный каталог без доп. поля.
    """
    content_rows = [r for r in skeleton if r.role == B.SkeletonSectionRole.CONTENT]

    definitional = sum(1 for r in content_rows if r.fanout_axis_type == B.FanOutAxisType.DEFINITIONAL)
    procedural = sum(1 for r in content_rows if r.fanout_axis_type == B.FanOutAxisType.PROCEDURAL)
    conditional = sum(1 for r in content_rows if r.fanout_axis_type == B.FanOutAxisType.CONDITIONAL)
    catalog_with_f7 = sum(1 for r in content_rows if r.formula == B.PassageFormula.F7)
    keep_conversion = sum(1 for r in content_rows if r.axis_class == B.AxisClass1_4h.KEEP_CONVERSION)
    niche_differentiator = sum(
        1 for r in content_rows if r.axis_class == B.AxisClass1_4h.NICHE_DIFFERENTIATOR
    )

    return B.V4StructuralBalance(
        definitional_count=definitional,
        catalog_with_f7_table_count=catalog_with_f7,
        procedural_count=procedural,
        conditional_count=conditional,
        keep_conversion_count=keep_conversion,
        niche_differentiator_count=niche_differentiator,
    )


def build_validation(axes: list[dict], skeleton: list) -> "B.SkeletonMatrixValidation":
    """Собирает все 4 проверки — то, что напрямую пишется в block_b.json.validation."""
    return B.SkeletonMatrixValidation(
        v1_results=validate_v1(skeleton),
        v2_axis_coverage=validate_v2(axes, skeleton),
        v3_keep_conversion_coverage=validate_v3(axes, skeleton),
        v4_structural_balance=validate_v4(skeleton),
    )
