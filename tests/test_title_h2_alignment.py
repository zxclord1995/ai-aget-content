"""
Тесты agents/block_e/title_h2_alignment.py — Ф28 (SPEC legalbet-text, план
"Внедрение приёмов из legalbet-skill", пункт 1.3): Title не должен сужать тему
словом, которого нет ни в H1, ни в составе content-H2.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e import title_h2_alignment as THA  # noqa: E402


def test_aligned_when_title_words_all_present_in_h1():
    check = THA.check_title_scope_alignment(
        title="Промокод бетбум 2026: фрибет 10000 рублей | Legalbet",
        h1="Промокод бетбум: фрибет 10000 рублей",
        content_headings=["Что такое промокод бетбум"],
    )
    assert check.is_aligned
    assert check.narrowing_markers == []
    assert check.uncovered_markers == []


def test_narrowing_marker_covered_by_content_h2_is_not_uncovered():
    check = THA.check_title_scope_alignment(
        title="Промокод бетбум без депозита: фрибет 10000 рублей",
        h1="Промокод бетбум: фрибет 10000 рублей",
        content_headings=["Промокод без депозита: условия получения"],
    )
    assert "депозита" in check.narrowing_markers
    assert check.is_aligned  # слово встречается в H2 -> не uncovered


def test_narrowing_marker_absent_everywhere_is_uncovered_and_blocks_alignment():
    check = THA.check_title_scope_alignment(
        title="Промокод бетбум для старых пользователей: фрибет 10000 рублей",
        h1="Промокод бетбум: фрибет 10000 рублей",
        content_headings=["Что такое промокод бетбум", "Как получить фрибет"],
    )
    assert "пользователей" in check.uncovered_markers
    assert not check.is_aligned


def test_brand_suffix_after_pipe_is_excluded_from_title_words():
    check = THA.check_title_scope_alignment(
        title="Промокод бетбум: фрибет 10000 рублей | Выберу Спорт",
        h1="Промокод бетбум: фрибет 10000 рублей",
        content_headings=[],
    )
    # "Выберу"/"Спорт" за pipe не должны попасть в narrowing_markers
    assert "выберу" not in check.narrowing_markers
    assert "спорт" not in check.narrowing_markers
    assert check.is_aligned


def test_short_words_and_stop_markers_are_not_treated_as_narrowing():
    check = THA.check_title_scope_alignment(
        title="Промокод бетбум года также для всех",
        h1="Промокод бетбум",
        content_headings=[],
    )
    assert check.narrowing_markers == []  # "года"/"также"/"всех" — стоп-слова; "для" короче 4 симв.


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
