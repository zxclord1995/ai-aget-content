"""
Тесты Stage 1 библиотеки интентов (ТЗ пользователя, сессия 2026-09-13):
matcher (query_patterns keyword matching), trigger_rules (универсальный
интерпретатор condition/logic), coverage_matrix (сигналы + Page Intent Set),
store (чтение реального library/betting/intents.json).

Запуск: cd "AI agent content" && python3 -m pytest tests/test_intent_library.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from schemas import intent_library as IL
from intent_library import matcher as M
from intent_library import trigger_rules as TR
from intent_library import coverage_matrix as CM
from intent_library import store as ST

from agents.block_a.collector_gsc import GscQueryRow


# ---------------------------------------------------------------------------
# matcher.py
# ---------------------------------------------------------------------------


def test_and_group_requires_all_words():
    pattern = IL.QueryPattern(must_contain=["почему", "не работает"], match_type=IL.MatchType.AND)
    assert M.text_matches_patterns("Почему промокод не работает у Фонбет", [pattern])
    assert not M.text_matches_patterns("Почему промокод не активируется", [pattern])  # нет "не работает" целиком


def test_or_group_requires_any_word():
    pattern = IL.QueryPattern(must_contain=["почему", "зачем"], match_type=IL.MatchType.OR)
    assert M.text_matches_patterns("зачем нужен цупис", [pattern])
    assert not M.text_matches_patterns("что такое цупис", [pattern])


def test_multiple_groups_are_ored_together():
    """ТЗ: 'Если запрос содержит все слова из одной группы — маппится на diagnostic'."""
    patterns = [
        IL.QueryPattern(must_contain=["почему", "не работает"], match_type=IL.MatchType.AND),
        IL.QueryPattern(must_contain=["не активируется"], match_type=IL.MatchType.AND),
    ]
    assert M.text_matches_patterns("промокод не активируется", patterns)  # вторая группа
    assert M.text_matches_patterns("почему бонус не работает", patterns)  # первая группа
    assert not M.text_matches_patterns("как получить промокод", patterns)  # ни одна


def test_normalize_is_case_insensitive():
    pattern = IL.QueryPattern(must_contain=["ПОЧЕМУ"], match_type=IL.MatchType.OR)
    assert M.text_matches_patterns("почему так", [pattern])


def test_match_texts_preserves_original_strings_and_order():
    pattern = IL.QueryPattern(must_contain=["почему"], match_type=IL.MatchType.OR)
    texts = ["Почему не работает?", "Как получить бонус", "почему бонус сгорел"]
    assert M.match_texts(texts, [pattern]) == ["Почему не работает?", "почему бонус сгорел"]


# ---------------------------------------------------------------------------
# trigger_rules.py
# ---------------------------------------------------------------------------


def test_parse_number_handles_fractions_and_plain_numbers():
    assert TR.parse_number("2/3") == pytest.approx(0.6667, abs=1e-3)
    assert TR.parse_number(0.5) == 0.5
    assert TR.parse_number("50") == 50.0


def test_evaluate_or_logic_triggers_on_any_condition():
    rules = IL.TriggerRules(
        conditions=[
            IL.TriggerCondition(field="gsc_impr_pct", operator=">=", value=0.3),
            IL.TriggerCondition(field="csr_coverage", operator=">=", value="2/3"),
        ],
        logic=IL.TriggerLogic.OR,
        decision_if_triggered="MANDATORY_MID",
        decision_if_not="SKIP",
    )
    # gsc не проходит (0.1 < 0.3), но csr_coverage проходит (1.0 >= 2/3) -> OR триггерит
    assert TR.evaluate({"gsc_impr_pct": 0.1, "csr_coverage": 1.0}, rules) == "MANDATORY_MID"
    # ни одно условие не проходит
    assert TR.evaluate({"gsc_impr_pct": 0.0, "csr_coverage": 0.0}, rules) == "SKIP"


def test_evaluate_and_logic_requires_all_conditions():
    rules = IL.TriggerRules(
        conditions=[
            IL.TriggerCondition(field="gsc_impr_pct", operator=">=", value=0.3),
            IL.TriggerCondition(field="csr_coverage", operator=">=", value="2/3"),
        ],
        logic=IL.TriggerLogic.AND,
        decision_if_triggered="MANDATORY_H2",
        decision_if_not="SKIP",
    )
    assert TR.evaluate({"gsc_impr_pct": 0.5, "csr_coverage": 1.0}, rules) == "MANDATORY_H2"
    assert TR.evaluate({"gsc_impr_pct": 0.5, "csr_coverage": 0.1}, rules) == "SKIP"


def test_evaluate_raises_on_missing_signal():
    rules = IL.TriggerRules(
        conditions=[IL.TriggerCondition(field="unknown_signal", operator=">=", value=1)],
        decision_if_triggered="MANDATORY_H2", decision_if_not="SKIP",
    )
    with pytest.raises(TR.MissingSignalError):
        TR.evaluate({"gsc_impr_pct": 1.0}, rules)


# ---------------------------------------------------------------------------
# store.py — реальный library/betting/intents.json
# ---------------------------------------------------------------------------


def test_store_loads_real_betting_intents_json():
    intents = ST.load_intents("betting")
    ids = {i.intent_id for i in intents}
    assert "diagnostic" in ids
    assert "definitional" in ids


def test_store_returns_empty_for_unknown_vertical():
    assert ST.load_intents("no_such_vertical_xyz") == []


# ---------------------------------------------------------------------------
# coverage_matrix.py — сигналы + Page Intent Set, на реальном intents.json
# ---------------------------------------------------------------------------


def _diagnostic_intent() -> "IL.IntentDefinition":
    return next(i for i in ST.load_intents("betting") if i.intent_id == "diagnostic")


def test_build_coverage_matrix_triggers_via_csr_signal():
    intent = _diagnostic_intent()
    gsc_rows = [GscQueryRow(query="промокод фонбет", impressions=1000)]  # не матчится
    matrix = CM.build_coverage_matrix(
        [intent],
        gsc_rows=gsc_rows, total_impr=1000,
        csr_headings_by_competitor={
            "a.ru": ["Почему промокод не работает"],
            "b.ru": ["Как получить промокод"],
            "c.ru": ["Условия отыгрыша"],
        },
        paa_questions=[], bold_phrases=[],
    )
    entry = matrix[0]
    assert entry.intent_id == "diagnostic"
    assert entry.signals["gsc_impr_pct"] == 0.0
    assert entry.signals["csr_coverage"] == pytest.approx(1 / 3, abs=1e-3)
    assert entry.signals["csr_coverage_count"] == 1.0
    # csr_coverage_count=1 < 2, gsc=0 < 0.3, paa=0 < 50 -> ни одно условие не выполнено
    assert entry.decision == "SKIP"
    assert entry.matched_csr_headings == ["Почему промокод не работает"]


def test_build_coverage_matrix_triggers_when_csr_coverage_meets_threshold():
    intent = _diagnostic_intent()
    matrix = CM.build_coverage_matrix(
        [intent],
        gsc_rows=[], total_impr=0,
        csr_headings_by_competitor={
            "a.ru": ["Почему промокод не работает"],
            "b.ru": ["Промокод не активируется у нас"],
            "c.ru": ["Условия отыгрыша"],
        },
        paa_questions=[], bold_phrases=[],
    )
    entry = matrix[0]
    assert entry.signals["csr_coverage"] == pytest.approx(2 / 3, abs=1e-3)
    assert entry.signals["csr_coverage_count"] == 2.0
    assert entry.decision == "MANDATORY_MID"


def test_page_intent_set_excludes_skip_decisions():
    intent = _diagnostic_intent()
    matrix = CM.build_coverage_matrix(
        [intent], gsc_rows=[], total_impr=0,
        csr_headings_by_competitor={}, paa_questions=[], bold_phrases=[],
    )
    assert matrix[0].decision == "SKIP"
    assert CM.page_intent_set(matrix) == {}

    matrix2 = CM.build_coverage_matrix(
        [intent], gsc_rows=[], total_impr=0,
        csr_headings_by_competitor={"a.ru": ["Почему не работает"], "b.ru": ["Почему не сработал код"]},
        paa_questions=[], bold_phrases=[],
    )
    assert CM.page_intent_set(matrix2) == {"diagnostic": "MANDATORY_MID"}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
