"""
Тесты question_map_builder.py — A.13 Question Map (правило 1.4j, Question Phrase
Extraction). Синтетические GscQueryRow/CompetitorHeading, без реальных файлов —
чистая логика extraction/normalize/dedup/classify.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_question_map_builder.py -v
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "agents" / "block_a") not in sys.path:
    sys.path.insert(0, str(_ROOT / "agents" / "block_a"))

import question_map_builder as QM  # noqa: E402
from schemas import block_a as A  # noqa: E402


@dataclass(frozen=True)
class _FakeGscRow:
    query: str
    impressions: int


# ---------------------------------------------------------------------------
# normalize_question
# ---------------------------------------------------------------------------


def test_normalize_question_capitalizes_and_adds_question_mark():
    assert QM.normalize_question("как взять займ") == "Как взять займ?"


def test_normalize_question_strips_existing_trailing_punctuation():
    assert QM.normalize_question("Где найти код???") == "Где найти код?"


def test_normalize_question_empty_string_returns_bare_mark():
    assert QM.normalize_question("") == "?"


# ---------------------------------------------------------------------------
# build_question_map — GSC source
# ---------------------------------------------------------------------------


def test_build_question_map_picks_up_gsc_question_words():
    rows = [_FakeGscRow("как получить промокод", 50), _FakeGscRow("промокод без вопроса", 10)]
    questions = QM.build_question_map(gsc_rows=rows, competitor_headings=[])
    assert len(questions) == 1
    assert questions[0].source == A.QuestionSource.GSC
    assert questions[0].question_normalized == "Как получить промокод?"
    assert questions[0].impr_gsc == 50


def test_build_question_map_sorted_by_impr_descending():
    rows = [_FakeGscRow("что такое промокод", 5), _FakeGscRow("как получить промокод", 50)]
    questions = QM.build_question_map(gsc_rows=rows, competitor_headings=[])
    assert [q.question_normalized for q in questions] == ["Как получить промокод?", "Что такое промокод?"]
    assert [q.question_id for q in questions] == ["Q1", "Q2"]


def test_build_question_map_assigns_answer_intent_via_heading_taxonomy():
    rows = [_FakeGscRow("почему промокод не работает", 20)]
    questions = QM.build_question_map(gsc_rows=rows, competitor_headings=[])
    assert questions[0].answer_intent == "cause_explanation"


# ---------------------------------------------------------------------------
# build_question_map — Competitor H2 source
# ---------------------------------------------------------------------------


def test_build_question_map_picks_up_competitor_heading_ending_in_question_mark():
    headings = [(2, "Как получить фрибет?"), (2, "Обычный заголовок без вопроса")]
    questions = QM.build_question_map(gsc_rows=[], competitor_headings=headings)
    assert len(questions) == 1
    assert questions[0].source == A.QuestionSource.COMPETITOR_H2


def test_build_question_map_picks_up_competitor_heading_starting_with_question_word():
    headings = [(2, "Где найти промокод")]
    questions = QM.build_question_map(gsc_rows=[], competitor_headings=headings)
    assert len(questions) == 1
    assert questions[0].question_normalized == "Где найти промокод?"


# ---------------------------------------------------------------------------
# dedup
# ---------------------------------------------------------------------------


def test_build_question_map_deduplicates_same_question_from_both_sources():
    rows = [_FakeGscRow("как получить промокод", 30)]
    headings = [(2, "Как получить промокод?")]
    questions = QM.build_question_map(gsc_rows=rows, competitor_headings=headings)
    assert len(questions) == 1
    assert questions[0].source == A.QuestionSource.GSC  # GSC добавлен первым, побеждает
    assert questions[0].impr_gsc == 30


def test_build_question_map_dedup_keeps_higher_impr_on_repeat_gsc_query():
    rows = [_FakeGscRow("как получить промокод", 5), _FakeGscRow("Как получить промокод", 40)]
    questions = QM.build_question_map(gsc_rows=rows, competitor_headings=[])
    assert len(questions) == 1
    assert questions[0].impr_gsc == 40


# ---------------------------------------------------------------------------
# top_questions_by_impr
# ---------------------------------------------------------------------------


def test_top_questions_by_impr_returns_n_highest():
    rows = [_FakeGscRow(f"как получить промокод {i}", i) for i in range(1, 15)]
    questions = QM.build_question_map(gsc_rows=rows, competitor_headings=[])
    top = QM.top_questions_by_impr(questions, n=5)
    assert len(top) == 5
    assert [q.impr_gsc for q in top] == [14, 13, 12, 11, 10]
