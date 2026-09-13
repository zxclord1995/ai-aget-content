"""
heading_taxonomy.py — код-классификация заголовков H2 по двум связанным
таксономиям: 9.1d Answer Type (12 типов, "на какой вопрос отвечает пассаж") и
1.4m IGS Function (8 функций, "какую роль блок играет в совокупности страницы").
Обе решаются ОДНИМ и тем же типом эвристики — ключевые слова в заголовке — что и
объясняет, почему они в одном файле, а не разнесены по блокам.

Честная оговорка: правило 9.1d/1.4m в источнике описывает это как решение автора
ДО написания текста (Шаг 1 из 9.1d: "для каждого H2 определить главный intent
заголовка"), то есть по-хорошему это задача Block B (skeleton_builder_agent),
не Block E. Но skeleton_builder_agent.py не собирает эту классификацию (не входит
в контракт LLM-агента на данном этапе, добавление поля означало бы менять промпт
и структуру Block B задним числом) — поэтому классификация здесь ПОСТФАКТУМ
восстанавливается кодом по финальным заголовкам Block C, тем же паттерном, что
vertex_audit.py/bold_anchor_checklist.py (Block E сверяет результат, не то, что
предполагалось изначально). Как и любая keyword-эвристика вместо LLM-понимания
intent'а, она грубее авторского решения "на этапе замысла" — но она детерминирована,
объяснима и не требует LLM-вызова (ТЗ 2.5: countable — код).
"""

from __future__ import annotations

from enum import Enum


class AnswerType(str, Enum):
    """9.1d — 12 типов answer intent."""

    DEFINITION = "definition"
    DESCRIPTION = "description"
    ENTITY_FACT = "entity_fact"
    NUMERICAL_FACT = "numerical_fact"
    DATE_TIME_FACT = "date_time_fact"
    LOCATION_FACT = "location_fact"
    CAUSE_EXPLANATION = "cause_explanation"
    COMPARISON = "comparison"
    PROCESS_STEP_MODAL = "process_step_modal"
    LIST_SET_MEMBERSHIP = "list_set_membership"
    ATTRIBUTE_PROPERTY = "attribute_property"
    UNSUPPORTED = "unsupported_insufficient_evidence"


class IgsFunction(str, Enum):
    """1.4m — 8 функций H2-блоков."""

    DEFINITION = "DEFINITION"
    MECHANICS = "MECHANICS"
    CONSTRAINTS = "CONSTRAINTS"
    SEGMENTATION = "SEGMENTATION"
    DIAGNOSTICS = "DIAGNOSTICS"
    COMPARISON = "COMPARISON"
    ACTUALITY = "ACTUALITY"
    PLURAL_BRIDGE = "PLURAL_BRIDGE"


# Порядок важен: первое совпадение побеждает, поэтому более специфичные паттерны
# идут раньше общих ("почему" раньше общего "что", и т.д.).
_ANSWER_TYPE_RULES: tuple[tuple[AnswerType, tuple[str, ...]], ...] = (
    (AnswerType.CAUSE_EXPLANATION, ("почему", "из-за чего", "не работает", "не сработал")),
    (AnswerType.COMPARISON, (" vs ", "сравнение", "отличие", "или ", "против")),
    (AnswerType.PROCESS_STEP_MODAL, ("как ", "инструкция", "шаги", "активировать", "получить", "оформить")),
    (AnswerType.NUMERICAL_FACT, ("сколько", "лимит", "процент", "сумма", "размер", "коэффициент")),
    (AnswerType.DATE_TIME_FACT, ("когда", "срок", "дата", "период", "на сегодня", "актуал")),
    (AnswerType.LOCATION_FACT, ("где", "адрес", "найти", "зон", "добраться")),
    (AnswerType.LIST_SET_MEMBERSHIP, ("список", "виды", "типы", "какие", "действующие")),
    (AnswerType.ATTRIBUTE_PROPERTY, ("преимущества", "недостатки", "особенности", "характеристики", "плюсы", "минусы")),
    (AnswerType.DEFINITION, ("что такое", "понятие", "определение", "что это")),
)

_IGS_FUNCTION_RULES: tuple[tuple[IgsFunction, tuple[str, ...]], ...] = (
    (IgsFunction.DIAGNOSTICS, ("почему", "не работает", "не сработал", "когда не стоит", "не подходит", "ошибк")),
    (IgsFunction.COMPARISON, (" vs ", "сравнение", "отличие", "или ")),
    (IgsFunction.CONSTRAINTS, ("услов", "ограничен", "нельзя", "требован", "правил")),
    (IgsFunction.SEGMENTATION, ("для новых", "для старых", "для кого", "аудитор")),
    (IgsFunction.ACTUALITY, ("на сегодня", "актуал", "202")),
    (IgsFunction.MECHANICS, ("как ", "активировать", "получить", "работает", "отыгр", "вывод")),
    (IgsFunction.DEFINITION, ("что такое", "понятие", "определение")),
)


def classify_answer_type(heading: str) -> AnswerType:
    heading_l = f" {heading.lower()} "
    for answer_type, keywords in _ANSWER_TYPE_RULES:
        if any(kw in heading_l for kw in keywords):
            return answer_type
    return AnswerType.DESCRIPTION


def classify_igs_function(heading: str, *, has_plural_bridge_marker: bool = False) -> IgsFunction:
    if has_plural_bridge_marker:
        return IgsFunction.PLURAL_BRIDGE
    heading_l = f" {heading.lower()} "
    for function, keywords in _IGS_FUNCTION_RULES:
        if any(kw in heading_l for kw in keywords):
            return function
    return IgsFunction.DEFINITION


def preferred_format_for(answer_type: "AnswerType") -> str:
    """Матрица type -> preferred_format из правила 9.1d, для рубрики list_preference_flag."""
    return {
        AnswerType.DEFINITION: "paragraph",
        AnswerType.DESCRIPTION: "paragraph",
        AnswerType.ENTITY_FACT: "factual_paragraph",
        AnswerType.NUMERICAL_FACT: "paragraph",
        AnswerType.DATE_TIME_FACT: "paragraph",
        AnswerType.LOCATION_FACT: "factual_paragraph",
        AnswerType.CAUSE_EXPLANATION: "paragraph",
        AnswerType.COMPARISON: "paragraph",
        AnswerType.PROCESS_STEP_MODAL: "list_favored",
        AnswerType.LIST_SET_MEMBERSHIP: "list_favored",
        AnswerType.ATTRIBUTE_PROPERTY: "factual_paragraph",
        AnswerType.UNSUPPORTED: "no_answer",
    }[answer_type]
