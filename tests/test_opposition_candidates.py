"""
Тесты agents/block_c/opposition_candidates.py — П13 "опровержение ложного
консенсуса" (SPEC legalbet-text, план "Внедрение приёмов из legalbet-skill",
пункт 2.3). Сильнейший дискриминант из SPEC — код находит расхождение
конкурент/канон, формулировку опровержения пишет уже LLM (passage_writer_agent).
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_c import opposition_candidates as OC  # noqa: E402
from schemas import fact_library as FL  # noqa: E402


def _fact(
    predicate: str, predicate_label: str, value: str, *,
    locked: bool = False, consensus_count: int = 1, status: "FL.FactStatus" = FL.FactStatus.ACTIVE,
) -> "FL.Fact":
    return FL.Fact(
        id=f"fonbet/APP_BONUS/{predicate}", vertical="betting", entity="Fonbet",
        category="APP_BONUS", predicate=predicate, predicate_label=predicate_label,
        value=value, statement_ru=f"{predicate_label}: {value}",
        verification="OSL", consensus_count=consensus_count, status=status,
        locked=locked, first_seen=date(2026, 9, 1), last_seen=date(2026, 9, 1),
    )


def test_no_candidates_when_competitor_value_matches_canonical():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=True)]
    bodies = ["Минимальный депозит в Фонбет составляет 100 рублей."]
    assert OC.find_opposition_candidates(bodies, facts) == []


def test_candidate_when_competitor_value_differs_from_canonical():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=True)]
    bodies = ["Минимальный депозит в Фонбет составляет 500 рублей — очень выгодно."]
    candidates = OC.find_opposition_candidates(bodies, facts)
    assert len(candidates) == 1
    assert candidates[0].canonical_value == "100"
    assert candidates[0].competitor_value == "500"
    assert candidates[0].fact_id == facts[0].id


def test_stops_at_first_matching_competitor_not_all():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=True)]
    bodies = [
        "Минимальный депозит в Фонбет составляет 500 рублей.",
        "Минимальный депозит в Фонбет составляет 700 рублей.",
    ]
    candidates = OC.find_opposition_candidates(bodies, facts)
    assert len(candidates) == 1  # один пример на факт достаточен


def test_unlocked_low_consensus_fact_is_skipped():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=False, consensus_count=1)]
    bodies = ["Минимальный депозит в Фонбет составляет 500 рублей."]
    assert OC.find_opposition_candidates(bodies, facts, min_consensus=2) == []


def test_non_active_fact_is_skipped():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=True, status=FL.FactStatus.STALE)]
    bodies = ["Минимальный депозит в Фонбет составляет 500 рублей."]
    assert OC.find_opposition_candidates(bodies, facts) == []


def test_max_candidates_caps_result_length():
    facts = [
        _fact(f"param{i}", f"параметр{i}", "100", locked=True)
        for i in range(5)
    ]
    bodies = [f"параметр{i} составляет 999 рублей." for i in range(5)]
    candidates = OC.find_opposition_candidates(bodies, facts, max_candidates=2)
    assert len(candidates) == 2


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
