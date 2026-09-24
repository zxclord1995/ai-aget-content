"""
Тесты agents/block_e/style_antipatterns.py::compute_density_metrics — EAV-плотность
(SPEC legalbet-text П22, план "Внедрение приёмов из legalbet-skill", пункт 1.1).

Три новые метрики (h2_with_number_ratio, table_cells_per_1000, definitions_per_1000)
добавлены рядом с уже существующими 4 (distinct_entities/numbers/named/h2 per_1000) —
эти тесты покрывают только новые поля; существующие 4 уже косвенно проверяются через
tests/test_block_e_pipeline.py на полном артефакте.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e import style_antipatterns as SA  # noqa: E402
from schemas import block_c as C  # noqa: E402


def _table(rows: list[list[str]]) -> "C.TableBlock":
    return C.TableBlock(
        table_type=C.TableType.COMPARISON,
        heading="Сравнение",
        row_count=len(rows),
        col_count=max(len(r) for r in rows),
        rows=[C.TableRow(cells=[C.TableCell(text=v) for v in row]) for row in rows],
    )


def test_h2_with_number_ratio_counts_headings_containing_digit():
    metrics = SA.compute_density_metrics(
        full_text="слово " * 1000,
        triplet_subjects_objects=[],
        h2_count=4,
        skeleton_headings=["Фрибет 10000 рублей", "Как получить бонус", "Маржа 2-6%", "Условия отыгрыша"],
        tables=None,
    )
    assert metrics.h2_with_number_ratio == 0.5  # 2 из 4
    assert metrics.h2_with_number_ok is True  # порог 0.40, 0.5 >= 0.40


def test_h2_with_number_ratio_below_040_threshold_fails():
    metrics = SA.compute_density_metrics(
        full_text="слово " * 1000, triplet_subjects_objects=[], h2_count=4,
        skeleton_headings=["Фрибет 10000 рублей", "Условия", "Как получить", "Вывод средств"],
    )
    assert metrics.h2_with_number_ratio == 0.25  # 1 из 4
    assert metrics.h2_with_number_ok is False


def test_h2_with_number_ratio_zero_when_no_headings_given():
    metrics = SA.compute_density_metrics(full_text="слово " * 1000, triplet_subjects_objects=[], h2_count=0)
    assert metrics.h2_with_number_ratio == 0.0
    assert metrics.h2_with_number_ok is False


def test_table_cells_per_1000_counts_actual_ragged_cells_not_row_times_col():
    tables = [_table([["a", "b", "c"], ["d", "e"]])]  # 3+2=5 ячеек, не 2*3=6
    metrics = SA.compute_density_metrics(
        full_text="слово " * 1000, triplet_subjects_objects=[], h2_count=0, tables=tables,
    )
    assert metrics.table_cells_per_1000 == 5.0


def test_definitions_per_1000_matches_this_is_and_oznachaet_and_nazyvayut():
    text = (
        "Промокод — это код для активации бонуса. "
        "Термин обычно означает право на бесплатную ставку. "
        "Такую акцию называют фрибетом. " + "слово " * 997
    )
    metrics = SA.compute_density_metrics(full_text=text, triplet_subjects_objects=[], h2_count=0)
    expected = round(3 * 1000.0 / metrics.word_count, 2)
    assert metrics.definitions_per_1000 == expected

    # плотный короткий текст: 1 дефиниция на ~14 слов далеко перекрывает порог 3/1000
    short = "Промокод — это код для активации бонуса при регистрации в БК."
    m2 = SA.compute_density_metrics(full_text=short, triplet_subjects_objects=[], h2_count=0)
    assert m2.definitions_per_1000 == round(1 * 1000.0 / m2.word_count, 2)
    assert m2.definitions_ok is True


def test_zero_word_count_returns_all_zero_metrics_including_new_fields():
    metrics = SA.compute_density_metrics(full_text="", triplet_subjects_objects=[], h2_count=0)
    assert metrics.word_count == 0
    assert metrics.h2_with_number_ratio == 0.0
    assert metrics.table_cells_per_1000 == 0.0
    assert metrics.definitions_per_1000 == 0.0


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
