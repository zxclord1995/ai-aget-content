"""
Тесты fact_library/consistency.py — "site-wide fact confidence" (SPEC
legalbet-text, план "Внедрение приёмов из legalbet-skill", пункт 1.8).
Только check_facts_against_text (чистое ядро) — check_page_against_library
обёртка над store.load_facts() читает library/<vertical>/ с диска, не
параметризуема без монкипатча store.LIBRARY_ROOT, отдельным тестом не
покрывается (пустая библиотека -> [] уже тривиально проверяется самим кодом).
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fact_library import consistency as CONS  # noqa: E402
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


def test_no_mismatch_when_page_number_matches_canonical():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=True)]
    text = "Минимальный депозит в Фонбет составляет 100 рублей для новых игроков."
    assert CONS.check_facts_against_text(facts, text) == []


def test_mismatch_when_page_number_differs_from_locked_fact():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=True)]
    text = "Минимальный депозит в Фонбет составляет 500 рублей для новых игроков."
    mismatches = CONS.check_facts_against_text(facts, text)
    assert len(mismatches) == 1
    assert mismatches[0].canonical_value == "100"
    assert "500" in mismatches[0].found_values


def test_unlocked_low_consensus_fact_is_skipped():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=False, consensus_count=1)]
    text = "Минимальный депозит в Фонбет составляет 500 рублей."
    assert CONS.check_facts_against_text(facts, text, min_consensus=2) == []


def test_high_consensus_unlocked_fact_is_checked():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=False, consensus_count=5)]
    text = "Минимальный депозит в Фонбет составляет 500 рублей."
    mismatches = CONS.check_facts_against_text(facts, text, min_consensus=2)
    assert len(mismatches) == 1


def test_non_active_status_fact_is_skipped():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=True, status=FL.FactStatus.STALE)]
    text = "Минимальный депозит в Фонбет составляет 500 рублей."
    assert CONS.check_facts_against_text(facts, text) == []


def test_non_numeric_fact_value_is_skipped():
    facts = [_fact("freebet_availability", "наличие фрибета", "есть", locked=True)]
    text = "Фрибет в Фонбет есть, но условия другие."
    assert CONS.check_facts_against_text(facts, text) == []


def test_predicate_label_absent_from_text_is_no_op():
    facts = [_fact("min_deposit", "минимальный депозит", "100", locked=True)]
    text = "Страница вообще не про депозиты, а про коэффициенты."
    assert CONS.check_facts_against_text(facts, text) == []


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
