"""
Тесты question_map_checklist.py — E.12 (правило 1.4j): покрытие A.13 Question Map
финальным Skeleton/FAQ.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_question_map_checklist.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e import question_map_checklist as QMC  # noqa: E402
from schemas import block_e as E  # noqa: E402


def _question(question_normalized: str, *, source: str = "GSC", impr_gsc: int = 0) -> dict:
    return {"question_id": "Q1", "question_normalized": question_normalized, "source": source, "impr_gsc": impr_gsc}


def test_volume_check_passes_at_30_questions():
    rows = [_question(f"Как получить промокод {i}?") for i in range(30)]
    items = QMC.build_question_map_checklist(question_rows=rows, skeleton_headings=[], faq_questions=[])
    volume_item = next(i for i in items if i.item_id == "1.4j-question-map-volume")
    assert volume_item.passed is True
    assert volume_item.item_type == E.ChecklistItemType.WARNING


def test_volume_check_fails_below_30():
    rows = [_question("Как получить промокод?")]
    items = QMC.build_question_map_checklist(question_rows=rows, skeleton_headings=[], faq_questions=[])
    volume_item = next(i for i in items if i.item_id == "1.4j-question-map-volume")
    assert volume_item.passed is False


def test_paa_like_coverage_blocking_when_high_impr_gsc_question_missing_from_faq():
    rows = [_question("Как получить промокод бетбум?", impr_gsc=150)]
    items = QMC.build_question_map_checklist(question_rows=rows, skeleton_headings=[], faq_questions=[])
    item = next(i for i in items if i.item_id == "1.4j-paa-like-coverage")
    assert item.item_type == E.ChecklistItemType.BLOCKING
    assert item.passed is False
    assert "Как получить промокод бетбум?" in item.notes


def test_paa_like_coverage_passes_when_question_in_faq():
    rows = [_question("Как получить промокод бетбум?", impr_gsc=150)]
    items = QMC.build_question_map_checklist(
        question_rows=rows, skeleton_headings=[], faq_questions=["Как получить промокод бетбум?"],
    )
    item = next(i for i in items if i.item_id == "1.4j-paa-like-coverage")
    assert item.passed is True


def test_paa_like_coverage_ignores_low_impr_and_competitor_source():
    rows = [
        _question("Малозначимый вопрос?", source="GSC", impr_gsc=50),
        _question("Вопрос конкурента?", source="Competitor H2", impr_gsc=500),
    ]
    items = QMC.build_question_map_checklist(question_rows=rows, skeleton_headings=[], faq_questions=[])
    assert not any(i.item_id == "1.4j-paa-like-coverage" for i in items)  # нет ни одного GSC>=100 -> пункт не создаётся


def test_top10_coverage_blocking_when_top_question_missing():
    rows = [_question(f"Вопрос {i}?", impr_gsc=100 - i) for i in range(12)]
    items = QMC.build_question_map_checklist(question_rows=rows, skeleton_headings=[], faq_questions=[])
    item = next(i for i in items if i.item_id == "1.4j-top10-question-coverage")
    assert item.item_type == E.ChecklistItemType.BLOCKING
    assert item.passed is False
    # Топ-10 по impr (100..91) не в FAQ/skeleton -> провал; вопросы 10,11 (impr 90,89) не входят в топ-10
    assert "Вопрос 10?" not in (item.notes or "")


def test_top10_coverage_passes_when_covered_via_skeleton_h2():
    rows = [_question("Как получить промокод?", impr_gsc=200)]
    items = QMC.build_question_map_checklist(
        question_rows=rows, skeleton_headings=["Как получить промокод?"], faq_questions=[],
    )
    item = next(i for i in items if i.item_id == "1.4j-top10-question-coverage")
    assert item.passed is True


def test_dedup_key_ignores_question_mark_and_case():
    rows = [_question("Как получить промокод бетбум?", impr_gsc=200)]
    items = QMC.build_question_map_checklist(
        question_rows=rows, skeleton_headings=[], faq_questions=["как получить промокод бетбум"],
    )
    item = next(i for i in items if i.item_id == "1.4j-top10-question-coverage")
    assert item.passed is True


def test_no_gsc_or_top_items_when_question_rows_empty():
    items = QMC.build_question_map_checklist(question_rows=[], skeleton_headings=[], faq_questions=[])
    ids = {i.item_id for i in items}
    assert ids == {"1.4j-question-map-volume"}
    volume_item = items[0]
    assert volume_item.passed is False
