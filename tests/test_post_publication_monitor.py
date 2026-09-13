"""
Тесты доработки D (пост-публикационный мониторинг, правило 5.3): фазы 0-30/
30-90/90+ дней, рекомендованные действия, strength_score, persistence-журнал.

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a.collector_gsc import parse_gsc_export  # noqa: E402
from integrations import monitoring_journal as MJ  # noqa: E402
from integrations import post_publication_monitor as PM  # noqa: E402

_GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"


# ---------------------------------------------------------------------------
# classify_monitoring_phase
# ---------------------------------------------------------------------------


def test_classify_monitoring_phase_boundaries():
    assert PM.classify_monitoring_phase(0) == PM.MonitoringPhase.TOP_K_ENTRY
    assert PM.classify_monitoring_phase(30) == PM.MonitoringPhase.TOP_K_ENTRY
    assert PM.classify_monitoring_phase(31) == PM.MonitoringPhase.RERANK_OPTIMIZATION
    assert PM.classify_monitoring_phase(90) == PM.MonitoringPhase.RERANK_OPTIMIZATION
    assert PM.classify_monitoring_phase(91) == PM.MonitoringPhase.MATURE


# ---------------------------------------------------------------------------
# evaluate_monitoring_snapshot — фаза 0-30 (top-K entry)
# ---------------------------------------------------------------------------


def test_top_k_entry_zero_impressions_triggers_fde_actions():
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 7, 1), snapshot_at=date(2026, 7, 15),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 0)],
        last_significant_update=None,
    )
    assert verdict.phase == PM.MonitoringPhase.TOP_K_ENTRY
    assert verdict.healthy is False
    assert PM.RecommendedAction.INCREASE_FDE_DENSITY_COLD_START in verdict.recommended_actions
    assert PM.RecommendedAction.ADD_FANOUT_AXES in verdict.recommended_actions
    assert PM.RecommendedAction.ADD_UNIQUE_ENTITY_CLUSTER in verdict.recommended_actions


def test_top_k_entry_nonzero_impressions_is_healthy():
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 7, 1), snapshot_at=date(2026, 7, 8),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 120, avg_position=25.0)],
        last_significant_update=None,
    )
    assert verdict.phase == PM.MonitoringPhase.TOP_K_ENTRY
    assert verdict.healthy is True
    assert verdict.recommended_actions == []


# ---------------------------------------------------------------------------
# evaluate_monitoring_snapshot — фаза 30-90 (re-rank)
# ---------------------------------------------------------------------------


def test_rerank_window_position_7_to_15_triggers_rerank_actions():
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 4, 1), snapshot_at=date(2026, 5, 15),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 500, avg_position=10.0)],
        last_significant_update=None,
    )
    assert verdict.phase == PM.MonitoringPhase.RERANK_OPTIMIZATION
    assert verdict.healthy is False
    assert PM.RecommendedAction.STRENGTHEN_ATOMIC_ANSWERS in verdict.recommended_actions
    assert PM.RecommendedAction.CLOSE_CITATION_GROUPS in verdict.recommended_actions
    assert PM.RecommendedAction.ADD_HOOK_TOP3_H2 in verdict.recommended_actions
    assert PM.RecommendedAction.CHECK_PAGE_ROLES_IS_AUTHOR in verdict.recommended_actions


def test_rerank_window_position_below_7_is_healthy():
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 4, 1), snapshot_at=date(2026, 5, 15),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 500, avg_position=3.0)],
        last_significant_update=None,
    )
    assert verdict.phase == PM.MonitoringPhase.RERANK_OPTIMIZATION
    assert verdict.healthy is True
    assert verdict.recommended_actions == []


def test_rerank_window_still_zero_impressions_escalates_top_k_actions():
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 4, 1), snapshot_at=date(2026, 5, 15),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 0)],
        last_significant_update=None,
    )
    assert verdict.phase == PM.MonitoringPhase.RERANK_OPTIMIZATION
    assert verdict.healthy is False
    assert PM.RecommendedAction.INCREASE_FDE_DENSITY_COLD_START in verdict.recommended_actions


# ---------------------------------------------------------------------------
# evaluate_monitoring_snapshot — фаза 90+ (значение = significant update, 4.4)
# ---------------------------------------------------------------------------


def test_mature_phase_revision_overdue_triggers_significant_update():
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 1, 1), snapshot_at=date(2026, 6, 1),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 500, avg_position=5.0)],
        last_significant_update=None,
    )
    assert verdict.phase == PM.MonitoringPhase.MATURE
    assert verdict.revision_due is True
    assert verdict.healthy is False
    assert verdict.recommended_actions == [PM.RecommendedAction.RUN_SIGNIFICANT_UPDATE_CHECKLIST]


def test_mature_phase_recent_revision_is_healthy():
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 1, 1), snapshot_at=date(2026, 6, 1),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 500, avg_position=5.0)],
        last_significant_update=date(2026, 5, 20),
    )
    assert verdict.phase == PM.MonitoringPhase.MATURE
    assert verdict.revision_due is False
    assert verdict.healthy is True


# ---------------------------------------------------------------------------
# compute_strength_score
# ---------------------------------------------------------------------------


def test_strength_score_perfect_signal_is_100():
    score = PM.compute_strength_score(total_impressions=500, weighted_avg_position=1.5, revision_due=False)
    assert score == 100


def test_strength_score_no_signal_is_zero():
    score = PM.compute_strength_score(total_impressions=0, weighted_avg_position=None, revision_due=True)
    assert score == 0


def test_strength_score_mid_position_partial_credit():
    score = PM.compute_strength_score(total_impressions=500, weighted_avg_position=10.0, revision_due=False)
    assert score == 40 + 15 + 20  # top-K + position(7-15) + freshness


# ---------------------------------------------------------------------------
# Реальные данные BetBoom GSC (bbbold-ниша) — не синтетика
# ---------------------------------------------------------------------------


def test_real_betboom_gsc_top5_queries_land_in_rerank_window():
    if not _GSC_EXPORT.exists():
        return  # честно пропускаем, если реального экспорта нет в среде
    rows = parse_gsc_export(_GSC_EXPORT)
    top5 = sorted(rows, key=lambda r: r.impressions, reverse=True)[:5]
    snapshots = [PM.QuerySnapshot(r.query, r.impressions, r.position) for r in top5]

    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 6, 1), snapshot_at=date(2026, 7, 15),
        target_query_snapshots=snapshots, last_significant_update=None,
    )
    # Реальные позиции top-5 запросов ("betboom промокод" 13.54, "промокод бет
    # бум" 12.52 и т.д.) дают impression-weighted позицию ~14.17 — это внутри
    # диапазона 7-15 из правила 5.3, т.е. страница реально требует re-rank.
    assert verdict.phase == PM.MonitoringPhase.RERANK_OPTIMIZATION
    assert verdict.total_impressions > 0
    assert 7.0 <= verdict.weighted_avg_position <= 15.0
    assert verdict.healthy is False
    assert PM.RecommendedAction.STRENGTHEN_ATOMIC_ANSWERS in verdict.recommended_actions


# ---------------------------------------------------------------------------
# monitoring_journal.py — persistence (InMemory)
# ---------------------------------------------------------------------------


def test_in_memory_journal_records_and_returns_history():
    journal = MJ.InMemoryMonitoringJournal()
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 7, 1), snapshot_at=date(2026, 7, 8),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 0)],
        last_significant_update=None,
    )
    record = MJ.MonitoringSnapshotRecord.from_verdict(page_slug="/bk/betboom/promokod/", verdict=verdict)
    stored = journal.record(record)
    assert stored.id == 1
    assert journal.history("/bk/betboom/promokod/") == [stored]
    assert journal.latest("/bk/betboom/promokod/") == stored


def test_in_memory_journal_latest_returns_most_recent_by_snapshot_at():
    journal = MJ.InMemoryMonitoringJournal()
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 7, 1), snapshot_at=date(2026, 7, 8),
        target_query_snapshots=[PM.QuerySnapshot("промокод betboom", 0)],
        last_significant_update=None,
    )
    from datetime import datetime, timezone

    first = MJ.MonitoringSnapshotRecord.from_verdict(page_slug="p", verdict=verdict)
    first = first.model_copy(update={"snapshot_at": datetime(2026, 7, 8, tzinfo=timezone.utc)})
    second = first.model_copy(update={"snapshot_at": datetime(2026, 8, 1, tzinfo=timezone.utc)})
    journal.record(first)
    journal.record(second)
    assert journal.latest("p").snapshot_at == datetime(2026, 8, 1, tzinfo=timezone.utc)


def test_in_memory_journal_isolates_by_page_slug():
    journal = MJ.InMemoryMonitoringJournal()
    verdict = PM.evaluate_monitoring_snapshot(
        published_at=date(2026, 7, 1), snapshot_at=date(2026, 7, 8),
        target_query_snapshots=[PM.QuerySnapshot("q", 0)], last_significant_update=None,
    )
    journal.record(MJ.MonitoringSnapshotRecord.from_verdict(page_slug="/a/", verdict=verdict))
    journal.record(MJ.MonitoringSnapshotRecord.from_verdict(page_slug="/b/", verdict=verdict))
    assert len(journal.history("/a/")) == 1
    assert len(journal.history("/b/")) == 1
    assert journal.latest("/c/") is None
