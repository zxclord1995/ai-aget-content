"""
Тесты orchestrator/gates.scan_for_todo_markers — до этого ни один гейт не читал
текст block_c.json на предмет буквального маркера '[TODO: нужен реальный источник]'
(см. NOTE_HONESTY в scripts/run_end_to_end_legalbet_bookmakers_hub.py и аналогичных
скриптах) — маркер проверялся только человеком через grep после генерации.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_todo_gate.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from schemas import block_c as C

from orchestrator.gates import scan_for_todo_markers


def _minimal_block_c(*, lead_text: str, passage_text: str, faq_answer: str, baseline_text: str) -> "C.BlockCArtifact":
    # Тот же паттерн минимального валидного BlockCArtifact, что tests/test_publication_pipeline.py::_make_block_c.
    return C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/test/", block=C.PipelineBlock.C),
        title="Тестовый заголовок страницы для проверки TODO-сканера",
        meta_description="Тестовое мета-описание для проверки TODO-сканера, достаточно длинное для полей схемы.",
        h1="Тестовый H1",
        lead=C.LeadPassage(text=lead_text, contains_main_gsc_axis_anchor=True),
        passages=[
            C.Passage(
                h2_ref="Раздел 1", text=passage_text,
                audit=C.PassageAuditCriteria(
                    atomic_answer=C.AtomicAnswerCheck(text="x", word_count=10, has_number_or_fact=True, has_brand=True),
                    hook=C.HookCheck(is_required=False, present=False), bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="x"),
                    snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0),
                    antipattern=C.AntipatternCheck(),
                ),
            )
        ],
        faq=C.FaqBlock(
            questions=[
                C.FaqQuestion(question="Вопрос 1?", answer=faq_answer),
                C.FaqQuestion(question="Вопрос 2?", answer="Обычный ответ без маркера."),
                C.FaqQuestion(question="Вопрос 3?", answer="Ещё один обычный ответ без маркера."),
            ]
        ),
        baseline_sections=[C.BaselineSectionContent(section_type="Источники", text=baseline_text, word_count=5)],
        technical_markers=C.TechnicalMarkersCheck(is_clean=True),
        page_level_antipattern=C.AntipatternCheck(),
    )


def test_no_hits_on_clean_content():
    block_c = _minimal_block_c(
        lead_text="Обычный лид без маркеров, с фактом 42.",
        passage_text="Обычный текст пассажа без маркеров.",
        faq_answer="Обычный ответ без маркеров.",
        baseline_text="Обычный текст источников.",
    )
    assert scan_for_todo_markers(block_c) == []


def test_finds_hit_in_lead():
    block_c = _minimal_block_c(
        lead_text="Лид с незакрытым фактом [TODO: нужен реальный источник] и продолжением.",
        passage_text="Чистый пассаж.",
        faq_answer="Чистый ответ.",
        baseline_text="Чистые источники.",
    )
    hits = scan_for_todo_markers(block_c)
    assert len(hits) == 1
    assert hits[0].location == "lead"
    assert "TODO" in hits[0].context


def test_finds_hits_in_passage_faq_and_baseline():
    block_c = _minimal_block_c(
        lead_text="Чистый лид.",
        passage_text="Пассаж с [TODO: нужен реальный источник] маркером.",
        faq_answer="Ответ с [TODO: нужен реальный источник] маркером.",
        baseline_text="Источники с [TODO: нужен реальный источник] маркером.",
    )
    hits = scan_for_todo_markers(block_c)
    locations = {h.location for h in hits}
    assert len(hits) == 3
    assert any(loc.startswith("passage:") for loc in locations)
    assert any(loc.startswith("faq:") for loc in locations)
    assert any(loc.startswith("baseline:") for loc in locations)


def test_finds_multiple_hits_in_same_field():
    block_c = _minimal_block_c(
        lead_text="Первый [TODO: нужен реальный источник] и второй [TODO: нужен реальный источник] маркер.",
        passage_text="Чистый пассаж.",
        faq_answer="Чистый ответ.",
        baseline_text="Чистые источники.",
    )
    hits = scan_for_todo_markers(block_c)
    assert len(hits) == 2
    assert all(h.location == "lead" for h in hits)
