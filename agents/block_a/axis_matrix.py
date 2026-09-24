"""
Матрица классификации осей (правило 1.4h) — чистая числовая lookup-таблица, код
(ТЗ 2.5: "любая проверка, сводимая к счёту/сравнению, реализуется в коде, а не
как вопрос к модели"). classifier_agent.py явно исключает эту задачу из LLM-
вызовов (см. его докстринг) — это был осознанный пробел Этапа 3, закрываемый
здесь, потому что Block B (skeleton_builder_agent.py) не может строить Skeleton
без класса каждой оси.

Известная неоднозначность источника: в таблице правила 1.4h условия классов
GLOBAL_TOPIC/NICHE_DIFFERENTIATOR ("coverage<=2/4") и OPTIONAL ("coverage=2/4")
пересекаются на границе impr 2-3% + coverage ровно 2/4 — это реальное
пересечение в самом мастер-промпте, не ошибка реализации. Разрешается порядком
проверки условий БУКВАЛЬНО в порядке строк таблицы документа (сверху вниз);
первое совпавшее условие побеждает.

Найденный и исправленный здесь баг (2026-09-16, реальный прогон): high_coverage
изначально было ">=0.75" (буквально "3/4"), low_coverage — "<=0.5" ("2/4") — это
оставляло НЕОПИСАННУЮ дыру (0.5, 0.75): ни low, ни mid (ровно 0.5), ни high.
Реальный кейс — 5 из 7 конкурентов (coverage_ratio≈0.714), ось impr=3.48%: не
попадала НИ В ОДНО явное условие таблицы, проваливалась в fallback OPTIONAL —
а OPTIONAL по этой же таблице означает "H3 или FAQ", не полноценный H2 (см.
AxisClass1_4h.OPTIONAL в schemas/common.py), из-за чего валидатор V1 Block B
(axis_class OPTIONAL недопустим для H2) и валидатор V2 (ось с impr>=2% обязана
получить точку входа) требовали друг от друга взаимоисключающего — с этой осью
Block B гейт математически не мог пройти, сколько бы раз модель ни
перегенерировала Skeleton. high_coverage теперь ">0.5" (буквально "больше
половины конкурентов"), делает low/high дополняющими друг друга без разрыва;
mid_coverage (ровно 0.5) остаётся отдельным для 2-3% overlap выше.
"""

from __future__ import annotations

AxisClassName = str  # значения совпадают со schemas.common.AxisClass1_4h


def classify_axis_1_4h(
    impr_pct: float, competitor_coverage_n: int, competitor_count: int
) -> AxisClassName:
    """
    Правило 1.4h: 7 классов по пересечению impr-веса (наш ядро-вес) и
    competitor_coverage (покрытие конкурентов из CSM, правило 1.4f).
    coverage_ratio = competitor_coverage_n / competitor_count (0.0-1.0).
    """
    coverage_ratio = competitor_coverage_n / competitor_count if competitor_count > 0 else 0.0

    low_coverage = coverage_ratio <= 0.5  # "<=2/4"
    # ">0.5" (не ">=0.75"): закрывает дыру (0.5, 0.75) — см. докстринг модуля.
    high_coverage = coverage_ratio > 0.5
    mid_coverage = abs(coverage_ratio - 0.5) < 1e-9  # "=2/4" ровно

    if impr_pct >= 5 and low_coverage:
        return "GLOBAL_TOPIC"
    if impr_pct >= 5 and high_coverage:
        return "MANDATORY_H2"
    if 1 <= impr_pct <= 5 and high_coverage:
        return "MANDATORY_MID"
    if impr_pct >= 2 and low_coverage:
        return "NICHE_DIFFERENTIATOR"
    if impr_pct < 2 and high_coverage:
        return "KEEP_CONVERSION"
    if 1 <= impr_pct <= 3 and mid_coverage:
        return "OPTIONAL"
    if impr_pct < 1 and not high_coverage:
        return "FAQ_ONLY"

    # Ни одно условие таблицы не сработало буквально (напр. impr<1% и high_coverage,
    # что таблица не описывает явно) — ближайший по духу класс, не блокирующая ошибка.
    return "OPTIONAL"


def classify_axes_batch(
    axes: list[dict], competitor_count: int
) -> list[dict]:
    """
    Принимает список словарей-осей (как в block_a.json a1_gsc_axes.data['axes']),
    добавляет/обновляет 'class_1_4h' и возвращает новый список (не мутирует вход).
    """
    result = []
    for axis in axes:
        updated = dict(axis)
        updated["class_1_4h"] = classify_axis_1_4h(
            impr_pct=axis.get("impr_pct", 0.0),
            competitor_coverage_n=axis.get("competitor_coverage_n", 0),
            competitor_count=competitor_count,
        )
        result.append(updated)
    return result
