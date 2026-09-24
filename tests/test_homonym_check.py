"""
Тесты agents/block_c/homonym_check.py — П21 разведение омонимов (SPEC
legalbet-text, план "Внедрение приёмов из legalbet-skill", пункт 2.4).
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_c import homonym_check as HC  # noqa: E402


def test_load_homonym_table_reads_real_betting_yaml():
    table = HC.load_homonym_table("betting")
    assert "депозит" in table
    assert len(table["депозит"]) >= 2


def test_load_homonym_table_missing_vertical_returns_empty():
    assert HC.load_homonym_table("несуществующая-ниша-xyz") == {}


def test_no_ambiguity_when_term_appears_once():
    table = {"депозит": ["минимальное пополнение счёта", "депозит под фрибет"]}
    text = "Минимальный депозит составляет 100 рублей."
    assert HC.check_homonym_disambiguation(text, table) == []


def test_no_ambiguity_when_same_number_both_times():
    table = {"депозит": ["минимальное пополнение счёта", "депозит под фрибет"]}
    text = "Минимальный депозит 100 рублей. Для вывода депозит от 100 рублей."
    assert HC.check_homonym_disambiguation(text, table) == []


def test_ambiguity_flagged_when_different_numbers_and_no_disambiguation():
    table = {"депозит": ["минимальное пополнение счёта", "депозит под фрибет"]}
    text = "Минимальный депозит 100 рублей на счёте. Депозит для фрибета — от 1000 рублей."
    ambiguities = HC.check_homonym_disambiguation(text, table)
    assert len(ambiguities) == 1
    assert ambiguities[0].term == "депозит"
    assert set(ambiguities[0].numbers_found) == {"100", "1000"}


def test_ambiguity_not_flagged_when_text_disambiguates_itself():
    table = {"депозит": ["минимальное пополнение счёта", "депозит под фрибет"]}
    text = (
        "Минимальное пополнение счёта составляет 100 рублей. "
        "Депозит под фрибет — от 1000 рублей одним платежом."
    )
    assert HC.check_homonym_disambiguation(text, table) == []


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
