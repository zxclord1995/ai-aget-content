"""
schemas/intent_library.schema.py — контракты библиотеки интентов по нише.

Форма и точки подключения — ТЗ пользователя (сессия 2026-09-13), не мастер-промпт:
библиотека интентов используется в Block A (маппинг CSR/PAA на intent_id), Block B
(матрица покрытия -> Page Intent Set -> Skeleton -> контракт H2), опционально
Block C (example_passage), Block E (проверка покрытия). Block D её не использует.

Канон хранения — library/<vertical>/intents.json (JSON, не YAML — так задано
явно), по нише, как fact_library. Один Intent = один объект в "intents": {...}.

Реализовано этой правкой — ТОЛЬКО Stage 1 (см. intent_library/coverage_matrix.py):
матчинг сырых кандидатов (GSC-запросы/CSR-заголовки/PAA-вопросы/bold-фразы) на
intent_id через query_patterns (keyword matching, код, БЕЗ LLM) + вычисление
сигналов (gsc_impr_pct/csr_coverage/paa_triggers/bolds_matches) + применение
trigger_rules -> decision -> Page Intent Set. Дальнейшие стадии (Skeleton из
Page Intent Set, полный H2Contract со state.json-блэклистами и rules_subset-
роутером, Block E order-проверка 5.1j) НЕ реализованы — эти механизмы (state.json,
rules router, правило 5.1j) в проекте пока не существуют вообще, не только для
интентов, и требуют отдельного ТЗ, прежде чем строить.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MatchType(str, Enum):
    AND = "and"
    OR = "or"


class QueryPattern(BaseModel):
    """Одна группа keyword-условий. Группа матчится, если must_contain выполнено
    целиком (match_type=and) или хотя бы одно слово присутствует (match_type=or)."""

    model_config = ConfigDict(extra="forbid")

    must_contain: list[str] = Field(..., min_length=1)
    match_type: MatchType = MatchType.AND


ComparisonOperator = Literal[">=", "<=", ">", "<", "==", "!="]


class TriggerCondition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(..., description="Имя сигнала из вычисленной матрицы, напр. 'gsc_impr_pct'")
    operator: ComparisonOperator
    value: float | str = Field(..., description="Число или дробь-строка вида '2/3'")


class TriggerLogic(str, Enum):
    AND = "AND"
    OR = "OR"


class TriggerRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conditions: list[TriggerCondition] = Field(..., min_length=1)
    logic: TriggerLogic = TriggerLogic.OR
    decision_if_triggered: str = Field(..., description="Класс 1.4h: MANDATORY_H2/MANDATORY_MID/KEEP_CONVERSION/...")
    decision_if_not: str = "SKIP"


class IntentDefinition(BaseModel):
    """Один интент в каноне library/<vertical>/intents.json."""

    model_config = ConfigDict(extra="forbid")

    intent_id: str = Field(..., description="snake_case, стабильный")
    description: str
    query_patterns: list[QueryPattern] = Field(..., min_length=1)
    answer_type: str = Field(..., description="Значение AnswerType из agents/block_e/heading_taxonomy.py")
    default_formula: str = Field(..., description="F1-F9 (rules/block_b_rules.md, 9.1)")
    default_structure: str | None = None
    required_terms: list[str] = Field(default_factory=list)
    trigger_rules: TriggerRules


class IntentCoverageEntry(BaseModel):
    """Одна строка матрицы покрытия (выход Stage 1) — сигналы + decision по одному intent_id."""

    model_config = ConfigDict(extra="forbid")

    intent_id: str
    description: str = Field(..., description="Скопировано из IntentDefinition.description — для downstream (Block B) без повторной загрузки каталога")
    default_formula: str = Field(..., description="Скопировано из IntentDefinition.default_formula")
    signals: dict[str, float] = Field(default_factory=dict)
    decision: str
    matched_gsc_queries: list[str] = Field(default_factory=list)
    matched_csr_headings: list[str] = Field(default_factory=list)
    matched_paa_questions: list[str] = Field(default_factory=list)
    matched_bold_phrases: list[str] = Field(default_factory=list)
