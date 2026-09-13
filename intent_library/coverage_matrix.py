"""
coverage_matrix.py — Stage 1 (ТЗ пользователя, сессия 2026-09-13): для каждого
intent_id библиотеки считает 4 сигнала (GSC/CSR/PAA/Bolds) по уже существующим
данным Block A, прогоняет через intent.trigger_rules -> decision, отдаёт матрицу
покрытия и Page Intent Set (интенты с decision != "SKIP").

Формулы сигналов — НЕ часть ТЗ буквально (пользователь дал только имена полей и
пороговые примеры, не формулу вычисления) — это мои формализованные допущения,
явно как таковые:
  gsc_impr_pct  = 100 * sum(impr совпавших GSC-запросов) / total_impr
  csr_coverage  = (число конкурентов с >=1 совпавшим заголовком) / (всего конкурентов)
  paa_triggers  = число совпавших PAA-вопросов (простой счёт, не impr-взвешенно)
  bolds_matches = число совпавших bold-фраз (простой счёт)
Пороги в примерах ТЗ (paa_triggers_min=50, csr_coverage>=2/3) предполагают другой
масштаб для paa_triggers, чем "число вопросов на одной странице" (обычно их 3-10)
— возможно, имелась в виду impr-взвешенная агрегация по нише, не по одной
странице. Это открытый вопрос, формула ниже — временная, легко заменяемая
(единственное место, которое её считает).

Дальше НЕ реализовано (Stage 2+, нужен отдельный ввод): сборка Skeleton из Page
Intent Set, полный H2Contract (rules_subset, state.json-блэклисты не существуют
в проекте), Block E order-проверка (правило 5.1j не существует).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from intent_library import matcher as matcher_mod
from intent_library import trigger_rules as trigger_rules_mod
from schemas import intent_library as IL


def compute_signals(
    intent: "IL.IntentDefinition",
    *,
    gsc_rows: list,  # collector_gsc.GscQueryRow: .query, .impressions
    total_impr: int,
    csr_headings_by_competitor: dict[str, list[str]],
    paa_questions: list[str],
    bold_phrases: list[str],
) -> tuple[dict[str, float], dict[str, list[str]]]:
    """Возвращает (signals, matched) — matched несёт сырые совпавшие тексты по
    каждому источнику, для аудита/отладки (IntentCoverageEntry.matched_*)."""
    patterns = intent.query_patterns

    matched_gsc = [r.query for r in gsc_rows if matcher_mod.text_matches_patterns(r.query, patterns)]
    matched_impr = sum(r.impressions for r in gsc_rows if r.query in set(matched_gsc))
    gsc_impr_pct = round(100 * matched_impr / total_impr, 4) if total_impr else 0.0

    matched_competitors = [
        name for name, headings in csr_headings_by_competitor.items()
        if matcher_mod.match_texts(headings, patterns)
    ]
    matched_headings = [
        h for headings in csr_headings_by_competitor.values()
        for h in matcher_mod.match_texts(headings, patterns)
    ]
    csr_coverage = (
        round(len(matched_competitors) / len(csr_headings_by_competitor), 4)
        if csr_headings_by_competitor else 0.0
    )

    matched_paa = matcher_mod.match_texts(paa_questions, patterns)
    matched_bolds = matcher_mod.match_texts(bold_phrases, patterns)

    signals = {
        "gsc_impr_pct": gsc_impr_pct,
        "csr_coverage": csr_coverage,
        # Абсолютное число конкурентов, а не доля — для правил вида "минимум у
        # двух конкурентов", где важен именно счёт, а не пропорция от общего
        # числа источников (доля "2 из 4" и "2 из 20" по сути разные сигналы).
        "csr_coverage_count": float(len(matched_competitors)),
        "paa_triggers": float(len(matched_paa)),
        "bolds_matches": float(len(matched_bolds)),
    }
    matched = {
        "matched_gsc_queries": matched_gsc,
        "matched_csr_headings": matched_headings,
        "matched_paa_questions": matched_paa,
        "matched_bold_phrases": matched_bolds,
    }
    return signals, matched


def build_coverage_matrix(
    intents: list["IL.IntentDefinition"],
    *,
    gsc_rows: list,
    total_impr: int,
    csr_headings_by_competitor: dict[str, list[str]],
    paa_questions: list[str],
    bold_phrases: list[str],
) -> list["IL.IntentCoverageEntry"]:
    entries: list[IL.IntentCoverageEntry] = []
    for intent in intents:
        signals, matched = compute_signals(
            intent,
            gsc_rows=gsc_rows, total_impr=total_impr,
            csr_headings_by_competitor=csr_headings_by_competitor,
            paa_questions=paa_questions, bold_phrases=bold_phrases,
        )
        decision = trigger_rules_mod.evaluate(signals, intent.trigger_rules)
        entries.append(
            IL.IntentCoverageEntry(
                intent_id=intent.intent_id, description=intent.description,
                default_formula=intent.default_formula, signals=signals, decision=decision,
                matched_gsc_queries=matched["matched_gsc_queries"],
                matched_csr_headings=matched["matched_csr_headings"],
                matched_paa_questions=matched["matched_paa_questions"],
                matched_bold_phrases=matched["matched_bold_phrases"],
            )
        )
    return entries


def page_intent_set(matrix: list["IL.IntentCoverageEntry"]) -> dict[str, str]:
    """intent_id -> decision, только для decision != 'SKIP' (ТЗ: 'Если ни одно
    [условие] — интент не попадает в Page Intent Set')."""
    return {e.intent_id: e.decision for e in matrix if e.decision != "SKIP"}
