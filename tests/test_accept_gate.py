"""
Тесты agents/block_e/accept_gate.py — Ф12 Accept(p) (SPEC-перестройка
legalbet-text §8, таблица приёмов #13 — единственный пункт без своей фазы в
плане внедрения legalbet-skill, добавлен отдельным заходом 2026-09-25).
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e import accept_gate as AG  # noqa: E402
from schemas import block_c as C  # noqa: E402


def test_first_passage_always_accepted_when_it_has_any_number_or_entity():
    """Ничего не написано раньше -> любая новая сущность/число — уже прирост."""
    results = AG.compute_passage_accept([("LEAD", "Фонбет даёт фрибет 10000 рублей за регистрацию.")])
    assert results[0].accepted is True
    assert results[0].delta_fact >= 1


def test_passage_rejected_when_it_only_repeats_prior_numbers_and_entities():
    ordered = [
        ("LEAD", "Фонбет даёт фрибет 10000 рублей за регистрацию новым игрокам."),
        ("H2-1", "Фонбет даёт фрибет 10000 рублей за регистрацию — это выгодно и удобно для всех."),
    ]
    results = AG.compute_passage_accept(ordered)
    assert results[0].accepted is True
    assert results[1].accepted is False  # ни новой сущности, ни нового числа
    assert results[1].delta_entity == 0
    assert results[1].delta_fact == 0


def test_passage_accepted_via_new_number_even_without_new_entities():
    ordered = [
        ("LEAD", "Фонбет даёт фрибет 10000 рублей за регистрацию."),
        ("H2-1", "Фонбет начисляет фрибет уже через 5 минут после регистрации."),
    ]
    results = AG.compute_passage_accept(ordered)
    assert results[1].accepted is True  # новое число "5" -> delta_fact=1
    assert results[1].delta_fact == 1


def test_passage_accepted_via_two_new_entities_even_without_new_numbers():
    ordered = [
        ("LEAD", "Фонбет даёт фрибет 10000 рублей за регистрацию."),
        ("H2-1", "Винлайн и Лига Ставок тоже дают похожие условия для новых игроков."),
    ]
    results = AG.compute_passage_accept(ordered)
    assert results[1].delta_entity >= 2
    assert results[1].accepted is True


def test_passage_rejected_with_single_new_entity_and_no_new_number():
    """
    Ровно 1 новая сущность (< порога 2) и ни одного нового числа -> reject.
    Имена намеренно НЕ в начале предложения — эвристика (унаследована от
    style_antipatterns._count_named_entities) не ловит заглавные буквы в
    начале предложения, только внутри — та же логика, что уже используется
    в остальном пайплайне для entity-плотности.
    """
    ordered = [
        ("LEAD", "Букмекер Фонбет даёт фрибет 10000 рублей за регистрацию."),
        ("H2-1", "Похожий бонус даёт и контора Винлайн — тоже фрибет 10000 рублей за регистрацию."),
    ]
    results = AG.compute_passage_accept(ordered)
    assert results[1].delta_entity == 1  # только "Винлайн" новая сущность
    assert results[1].delta_fact == 0  # то же число 10000, уже встречалось
    assert results[1].accepted is False


def test_delta_is_cumulative_across_more_than_two_passages():
    """Δ считается относительно ВСЕХ предыдущих записей, не только соседней."""
    ordered = [
        ("LEAD", "Букмекер Фонбет даёт фрибет 10000 рублей."),
        ("H2-1", "Похожий бонус у Винлайн — 5000 рублей."),
        ("H2-2", "И Фонбет и Винлайн работают одинаково хорошо для новых игроков сегодня."),
    ]
    results = AG.compute_passage_accept(ordered)
    assert results[2].delta_entity == 0  # обе сущности уже встречались
    assert results[2].delta_fact == 0  # новых чисел нет
    assert results[2].accepted is False


def test_ordered_passages_from_block_c_preserves_page_order():
    block_c = C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/x/", block=C.PipelineBlock.C),
        title="t", meta_description="md", h1="h1",
        lead=C.LeadPassage(text="Лид-текст.", contains_main_gsc_axis_anchor=False, numbers_count=0, brands_count=0),
        passages=[C.Passage(
            h2_ref="H2-1", text="Пассаж-текст.",
            audit=C.PassageAuditCriteria(
                atomic_answer=C.AtomicAnswerCheck(text="x", word_count=5, has_number_or_fact=False, has_brand=False),
                hook=C.HookCheck(is_required=False, present=False),
                bm25tp_anchor=C.Bm25TpAnchorCheck(gsc_axis_ref="H2-1", anchor_sentence="x", thematic_words_in_10w=1),
                snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=0.5, phrase_bonus=0.0),
                antipattern=C.AntipatternCheck(),
            ),
        )],
        faq=C.FaqBlock(questions=[
            C.FaqQuestion(question="Вопрос 1?", answer="Ответ 1."),
            C.FaqQuestion(question="Вопрос 2?", answer="Ответ 2."),
            C.FaqQuestion(question="Вопрос 3?", answer="Ответ 3."),
        ]),
        baseline_sections=[
            C.BaselineSectionContent(section_type="Методология", text="Baseline-текст.", word_count=2),
        ],
        technical_markers=C.TechnicalMarkersCheck(is_clean=True), page_level_antipattern=C.AntipatternCheck(),
    )
    ordered = AG.ordered_passages_from_block_c(block_c)
    assert [label for label, _ in ordered] == [
        "LEAD", "H2-1", "FAQ: Вопрос 1?", "FAQ: Вопрос 2?", "FAQ: Вопрос 3?", "Методология",
    ]


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
