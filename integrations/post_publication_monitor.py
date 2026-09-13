"""
post_publication_monitor.py — код-логика правила 5.3 ("Что делать после
публикации", Часть 5 мастер-промпта v6.6): три временных окна мониторинга
опубликованной страницы по сигналу GSC (impressions/position на целевые
запросы страницы), с конкретными действиями для каждого окна. Полностью
countable (ТЗ 2.5): сравнение чисел с порогами, не вопрос к модели.

Буквальные окна и сигналы из источника (5.3):
  0-30 дней   — "мониторинг попадания в top-K". Сигнал: impressions на целевые
                запросы. impressions=0 -> FDE-шлюз не пройден -> плотность/
                fan-out/entity-кластер (три конкретных действия).
  30-90 дней  — "оптимизация позиции" (re-rank). Сигнал: impressions>0, но
                pos 7-15. Действия: atomic answers, citation groups, hook у
                top-3 H2, Page Roles/isAuthor (четыре конкретных действия).
  90+ дней    — "significant update". Это ПРАВИЛО 4.4, уже реализовано
                отдельно в significant_update.py (is_revision_due,
                classify_update_significance) — здесь модуль его переиспользует,
                не дублирует логику.

Честные оговорки (ограничения этой реализации):
  1. Источник сравнивает impressions=0 страницы с "наличием трафика на соседние
     страницы" — это требует сайт-вайд GSC-данных (не только по целевым
     запросам ЭТОЙ страницы), которых на входе этого модуля нет. Здесь сигнал
     проверяется буквально по своим impressions=0, без сравнения с соседями —
     более узкая, но честная версия правила.
  2. "Позиция страницы" в GSC технически считается ПО ЗАПРОСУ (impression-
     weighted), а не по странице в целом. Здесь агрегированная позиция по
     набору целевых запросов считается как impression-weighted среднее по
     переданным QuerySnapshot — разумное приближение "позиции страницы",
     не буквальная формула из источника (там она не формализована).
  3. strength_score (0-100) — составной индикатор для отчётности/дашборда,
     СОБСТВЕННАЯ операционализация поверх правила 5.3 (в источнике нет единого
     числового score для этой части) — компоненты: top-K вхождение (40),
     позиция (40), актуальность significant update (20).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from integrations.significant_update import REVISION_THRESHOLD_DAYS, is_revision_due

_TOP_K_ENTRY_WINDOW_DAYS = 30
_RERANK_WINDOW_DAYS = 90
_RERANK_POSITION_LO = 7.0
_RERANK_POSITION_HI = 15.0


class MonitoringPhase(str, Enum):
    TOP_K_ENTRY = "top_k_entry"  # 0-30 дней
    RERANK_OPTIMIZATION = "rerank_optimization"  # 30-90 дней
    MATURE = "mature"  # 90+ дней — см. significant_update.py


class RecommendedAction(str, Enum):
    # Часть 5.3, окно 0-30 дней (impressions=0)
    INCREASE_FDE_DENSITY_COLD_START = "increase_fde_density_cold_start"  # 8 entities/1000 слов
    ADD_FANOUT_AXES = "add_fanout_axes"  # 10 закрытых fan-out осей для новой страницы
    ADD_UNIQUE_ENTITY_CLUSTER = "add_unique_entity_cluster"
    # Часть 5.3, окно 30-90 дней (pos 7-15)
    STRENGTHEN_ATOMIC_ANSWERS = "strengthen_atomic_answers"  # числа/бренды в проблемных H3
    CLOSE_CITATION_GROUPS = "close_citation_groups"  # для главных запросов через H2/таблицы
    ADD_HOOK_TOP3_H2 = "add_hook_top3_h2"
    CHECK_PAGE_ROLES_IS_AUTHOR = "check_page_roles_is_author"
    # Часть 5.3, окно 90+ дней (правило 4.4, значение только как маркер)
    RUN_SIGNIFICANT_UPDATE_CHECKLIST = "run_significant_update_checklist"


@dataclass(frozen=True)
class QuerySnapshot:
    query: str
    impressions: int
    avg_position: float | None = None


@dataclass(frozen=True)
class MonitoringVerdict:
    phase: MonitoringPhase
    healthy: bool
    days_since_publication: int
    total_impressions: int
    weighted_avg_position: float | None
    strength_score: int
    revision_due: bool
    recommended_actions: list[RecommendedAction] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def classify_monitoring_phase(days_since_publication: int) -> MonitoringPhase:
    """Буквальные окна 5.3: 0-30 / 30-90 / 90+ дней с момента публикации."""
    if days_since_publication <= _TOP_K_ENTRY_WINDOW_DAYS:
        return MonitoringPhase.TOP_K_ENTRY
    if days_since_publication <= _RERANK_WINDOW_DAYS:
        return MonitoringPhase.RERANK_OPTIMIZATION
    return MonitoringPhase.MATURE


def _weighted_avg_position(queries: list[QuerySnapshot]) -> float | None:
    """Impression-weighted среднее по запросам с impressions>0 и известной позицией."""
    weighted = [(q.impressions, q.avg_position) for q in queries if q.impressions > 0 and q.avg_position is not None]
    total_impr = sum(impr for impr, _ in weighted)
    if total_impr == 0:
        return None
    return round(sum(impr * pos for impr, pos in weighted) / total_impr, 2)


def _position_component(position: float | None) -> int:
    if position is None:
        return 0
    if position <= 3:
        return 40
    if position <= 6:
        return 30
    if position <= 15:
        return 15
    return 0


def compute_strength_score(*, total_impressions: int, weighted_avg_position: float | None, revision_due: bool) -> int:
    top_k_component = 40 if total_impressions > 0 else 0
    position_component = _position_component(weighted_avg_position)
    freshness_component = 0 if revision_due else 20
    return top_k_component + position_component + freshness_component


def evaluate_monitoring_snapshot(
    *,
    published_at: date,
    snapshot_at: date,
    target_query_snapshots: list[QuerySnapshot],
    last_significant_update: date | None,
) -> MonitoringVerdict:
    days = (snapshot_at - published_at).days
    phase = classify_monitoring_phase(days)

    total_impressions = sum(q.impressions for q in target_query_snapshots)
    weighted_position = _weighted_avg_position(target_query_snapshots)

    # Правило 4.4 (значение считается независимо от фазы — используется и как
    # компонент strength_score, и как основной триггер в фазе MATURE).
    baseline_date = last_significant_update if last_significant_update is not None else published_at
    revision_due = is_revision_due(baseline_date, snapshot_at, REVISION_THRESHOLD_DAYS)

    healthy = True
    reasons: list[str] = []
    actions: list[RecommendedAction] = []

    if phase == MonitoringPhase.TOP_K_ENTRY:
        if total_impressions == 0:
            healthy = False
            reasons.append("impressions=0 на целевые запросы — страница не вошла в кандидатный пул (FDE-шлюз)")
            actions = [
                RecommendedAction.INCREASE_FDE_DENSITY_COLD_START,
                RecommendedAction.ADD_FANOUT_AXES,
                RecommendedAction.ADD_UNIQUE_ENTITY_CLUSTER,
            ]
    elif phase == MonitoringPhase.RERANK_OPTIMIZATION:
        if total_impressions == 0:
            # Всё ещё не вошла в top-K даже после 30 дней — тот же корень проблемы, что в 0-30.
            healthy = False
            reasons.append("impressions=0 на целевые запросы даже после 30 дней — страница так и не вошла в кандидатный пул")
            actions = [
                RecommendedAction.INCREASE_FDE_DENSITY_COLD_START,
                RecommendedAction.ADD_FANOUT_AXES,
                RecommendedAction.ADD_UNIQUE_ENTITY_CLUSTER,
            ]
        elif weighted_position is not None and _RERANK_POSITION_LO <= weighted_position <= _RERANK_POSITION_HI:
            healthy = False
            reasons.append(f"impression-weighted позиция {weighted_position} в диапазоне {_RERANK_POSITION_LO}-{_RERANK_POSITION_HI} — нужен re-rank")
            actions = [
                RecommendedAction.STRENGTHEN_ATOMIC_ANSWERS,
                RecommendedAction.CLOSE_CITATION_GROUPS,
                RecommendedAction.ADD_HOOK_TOP3_H2,
                RecommendedAction.CHECK_PAGE_ROLES_IS_AUTHOR,
            ]
    else:  # MATURE
        if revision_due:
            healthy = False
            reasons.append(f"Significant update просрочен (>={REVISION_THRESHOLD_DAYS} дней с последнего, правило 4.4)")
            actions = [RecommendedAction.RUN_SIGNIFICANT_UPDATE_CHECKLIST]

    strength_score = compute_strength_score(
        total_impressions=total_impressions, weighted_avg_position=weighted_position, revision_due=revision_due,
    )

    return MonitoringVerdict(
        phase=phase, healthy=healthy, days_since_publication=days, total_impressions=total_impressions,
        weighted_avg_position=weighted_position, strength_score=strength_score, revision_due=revision_due,
        recommended_actions=actions, reasons=reasons,
    )
